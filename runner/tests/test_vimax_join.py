"""How ViMax's clips are made into a film (vimax_join.py), without a film: ffmpeg is a stand-in that writes a file.
The join with a real encoder is test_vimax_join_real.py's."""
import asyncio
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
from fractions import Fraction

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import vimax_join as vj  # noqa: E402

KLING, WAN, VEO, GROK, SEEDANCE = (1268, 724), (1270, 724), (1280, 720), (720, 416), (854, 480)


class Ffmpeg:
    """Popen's stand-in: each command is kept, its last argument written, one at a time."""

    def __init__(self, codes=(), said=b"", probes=False):
        self.probes = probes
        self.cmds, self.codes, self.said, self.open, self.parts = [], list(codes), said, 0, []

    def __call__(self, cmd, **_kw):
        assert self.open == 0, "one ffmpeg at a time"
        if "framehash" in cmd and cmd[-1] == "-" and not self.probes:
            return types.SimpleNamespace(pid=2**22 + 7, returncode=0, communicate=lambda timeout=None: (b"", b""), poll=lambda: 0)
        self.open += 1
        self.cmds.append(cmd)
        code = self.codes.pop(0) if self.codes else 0
        if "concat" in cmd:
            listed = pathlib.Path(cmd[cmd.index("-i") + 1])
            self.parts.append((listed.read_text(), sorted(p.name for p in listed.parent.iterdir())))
        if code == 0:
            pathlib.Path(cmd[-1]).write_bytes(b"film %d" % len(self.cmds))

        def communicate(timeout=None):
            self.open -= 1
            return b"", self.said
        return types.SimpleNamespace(pid=2**22 + 7, returncode=code, communicate=communicate, poll=lambda: code,
                                     kill=lambda: None, wait=lambda: code)


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", types.SimpleNamespace(get_ffmpeg_exe=lambda: "ffmpeg"))
    monkeypatch.setattr(vj.tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    (tmp_path / "ws").mkdir()
    monkeypatch.setattr(vj, "_DONE", {"clips": 0, "pixels": 0, "s": 0.0})
    return tmp_path / "ws"


def clips(monkeypatch, ws, *about):
    """Clips by what a probe says of them: (size, fps, seconds, sound)."""
    rows = {}
    for i, (size, fps, seconds, sound) in enumerate(about):
        path = ws / f"clip{i}.mp4"
        path.write_bytes(b"clip")
        rows[str(path)] = {"size": size, "fps": Fraction(fps).limit_denominator(1001), "seconds": seconds, "sound": sound}
    monkeypatch.setattr(vj, "_about", lambda p: rows[p])
    return list(rows)


def arg(cmd, name):
    return cmd[cmd.index(name) + 1]


def test_one_clip_at_a_time_with_one_thread_each_and_the_film_put_whole(ws, monkeypatch):
    run = Ffmpeg()
    monkeypatch.setattr(vj.subprocess, "Popen", run)
    paths = clips(monkeypatch, ws, (VEO, 24, 5.0, True), (GROK, 24, 5.02, False), (VEO, 24, 4.02, True))
    out = ws / ".working_dir" / "s" / "final_video.mp4"
    vj.join(paths, str(out), root=ws)
    assert out.read_bytes() == b"film 4" and len(run.cmds) == 4
    for i, cmd in enumerate(run.cmds):
        assert (arg(cmd, "-filter_threads"), arg(cmd, "-filter_complex_threads")) == ("1", "1")
        # before the input for the decoder, after it for the encoder
        at = [n for n, a in enumerate(cmd) if a == "-threads"]
        assert at and all(cmd[n + 1] == "1" for n in at) and at[-1] > cmd.index("-i")
        if i < 3:
            assert at[0] < cmd.index("-i") and cmd.count("-i") == (2 if i == 1 else 1) and paths[i] in cmd
            assert (arg(cmd, "-c:v"), arg(cmd, "-preset"), arg(cmd, "-crf")) == ("libx264", "veryfast", "18")
    assert [arg(c, "-frames:v") for c in run.cmds[:3]] == ["120", "120", "96"]
    # sound exactly as long as the picture, silence where a clip has none
    assert "atrim=end_sample=240000" in arg(run.cmds[0], "-af") and "atrim=end_sample=192000" in arg(run.cmds[2], "-af")
    assert "anullsrc=r=48000:cl=stereo" in run.cmds[1]
    # one stream head for all the parts, which are then put end to end without encoding the picture again
    assert len({arg(c, "-video_track_timescale") for c in run.cmds[:3]}) == 1
    listed, there = run.parts[0]
    assert listed == "file '0000.mov'\nfile '0001.mov'\nfile '0002.mov'\n" and there == ["0000.mov", "0001.mov", "0002.mov", "parts.txt"]
    assert arg(run.cmds[3], "-c:v") == "copy" and arg(run.cmds[3], "-c:a") == "aac" and "+faststart" in run.cmds[3]
    assert os.listdir(ws.parent / "tmp") == []


def told(size=VEO, frames=24, extra="aa11", tb="1/12288", step=512, sar="1/1", pix="yuv420p(tv, bt709)", codec="h264 (High)",
         order=None, more=""):
    """What ffmpeg says of a clip's packets: (the list, what it prints beside it)."""
    head = (f"#format: frame checksums\n#hash: SHA256\n#extradata 0,      46, {extra}\n#tb 0: {tb}\n#media_type 0: video\n"
            f"#dimensions 0: {size[0]}x{size[1]}\n" + (f"#sar 0: {sar}\n" if sar else ""))
    at = order or [n * step for n in range(frames)]
    return ((head + "".join(f"0, {p - step}, {p}, {step}, 746, 9bc7\n" for p in at)).encode(),
            f"  Stream #0:0(und): Video: {codec} (avc1 / 0x31637661), {pix}, {size[0]}x{size[1]} [SAR 1:1], 24 fps\n{more}".encode())


@pytest.fixture()
def films(ws, monkeypatch):
    """A join whose probes are answered from `saying` (by path), and by what a part was made of for a part."""
    run, saying = Ffmpeg(), {}
    monkeypatch.setattr(vj.subprocess, "Popen", lambda cmd, **kw: probe(cmd) if "framehash" in cmd else run(cmd, **kw))
    monkeypatch.setattr(vj, "_MADE", {})

    def probe(cmd):
        listed, said = saying.get(cmd[cmd.index("-i") + 1], told(extra="ours"))
        return types.SimpleNamespace(pid=2**22 + 7, returncode=0, communicate=lambda timeout=None: (listed, said), poll=lambda: 0)
    return types.SimpleNamespace(run=run, saying=saying)


def how(run):
    """The parts, in the order they were made: (part, how its picture got there)."""
    return [(pathlib.Path(c[-1]).name, arg(c, "-c:v")) for c in run.cmds if c[-1].endswith(".mov")]


def test_clips_that_are_alike_are_copied_and_none_is_encoded(ws, monkeypatch, films):
    paths = clips(monkeypatch, ws, (VEO, 24, 1.03, True), (VEO, 24, 1.0, False))
    films.saying.update({paths[0]: told(), paths[1]: told()})
    vj.join(paths, str(ws / "film.mp4"), root=ws)
    assert how(films.run) == [("0000.mov", "copy"), ("0001.mov", "copy")] and vj.LAST == {"copied": 2, "encoded": 0}
    assert not any("-vf" in c for c in films.run.cmds) and vj._MADE == {}
    # the sound is still made as long as the picture, by the frames there are, and silence where there is none
    assert "atrim=end_sample=48000" in arg(films.run.cmds[0], "-af") and "anullsrc=r=48000:cl=stereo" in films.run.cmds[1]


@pytest.mark.parametrize("other", [dict(extra="bb22"), dict(size=GROK), dict(tb="1/600", step=20), dict(step=511), dict(sar="4/3"),
                                   dict(pix="yuv420p10le(tv)"), dict(pix="yuv420p(pc, bt709)"), dict(pix="yuv444p"),
                                   dict(codec="hevc (Main)"), dict(frames=20), dict(more="displaymatrix: rotation of -180.00 degrees"),
                                   dict(order=[0, 512, 1536] + [n * 512 for n in range(4, 25)])])
def test_one_clip_that_is_not_like_the_others_and_every_clip_is_encoded_once(ws, monkeypatch, films, other):
    paths = clips(monkeypatch, ws, (VEO, 24, 1.0, True), (VEO, 24, 1.0, True))
    films.saying.update({paths[0]: told(), paths[1]: told(**other)})
    vj.join(paths, str(ws / "film.mp4"), root=ws)
    assert how(films.run) == [("0000.mov", "libx264"), ("0001.mov", "libx264")] and vj.LAST == {"copied": 0, "encoded": 2}


def test_clips_too_large_together_are_encoded_to_fit(ws, monkeypatch, films):
    paths = clips(monkeypatch, ws, (GROK, 24, 1.0, True), (GROK, 24, 1.0, True))
    films.saying.update({p: told(GROK) for p in paths})
    for p in paths:
        with open(p, "wb") as f:
            f.truncate(500_000)
    monkeypatch.setattr(vj, "FILM_MOST", 1_000_000)         # just within it
    vj.join(paths, str(ws / "film.mp4"), root=ws)
    assert vj.LAST == {"copied": 2, "encoded": 0} and not any("-maxrate" in c for c in films.run.cmds)
    monkeypatch.setattr(vj, "FILM_MOST", 999_999)
    films.run.cmds.clear()
    vj.join(paths, str(ws / "film.mp4"), root=ws)
    assert vj.LAST == {"copied": 0, "encoded": 2}
    # what the clips may have together, half a second of it at once at the start of each, and the sound beside it
    rate = int(arg(films.run.cmds[0], "-maxrate"))
    assert arg(films.run.cmds[1], "-maxrate") == str(rate) and arg(films.run.cmds[0], "-bufsize") == str(rate // 2)
    assert 0.97 * 999_999 * 8 < rate * (2 + 2 / 2) + 2 * 192_000 <= 0.98 * 999_999 * 8


def test_a_film_too_long_to_be_made_to_fit_keeps_its_clips_as_they_are(ws, monkeypatch, films):
    paths = clips(monkeypatch, ws, (VEO, 24, 1.0, True), (VEO, 24, 1.0, True))
    films.saying.update({p: told() for p in paths})
    least = int(vj.LEAST_BITS * 1280 * 720 * 24)
    monkeypatch.setattr(vj, "FILM_MOST", 7)
    vj.join(paths, str(ws / "film.mp4"), root=ws)
    assert vj.LAST == {"copied": 2, "encoded": 0}
    about = [vj._about(p) for p in paths]
    monkeypatch.setattr(vj, "FILM_MOST", (least * 3 + 100) / 8 / 0.98)
    assert vj._rate(about, VEO, Fraction(24), False) in (least, least + 33) and vj._rate(about, VEO, Fraction(24), True) is None
    assert vj._rate(about, VEO, Fraction(24), False, 100) is None
    # clips that are not alike have to be encoded all the same, and then to no limit
    films.saying[paths[1]] = told(extra="other")
    films.run.cmds.clear()
    monkeypatch.setattr(vj, "FILM_MOST", 7)
    vj.join(paths, str(ws / "film.mp4"), root=ws)
    assert vj.LAST == {"copied": 0, "encoded": 2} and not any("-maxrate" in c for c in films.run.cmds)


def test_a_scene_encoded_here_is_encoded_again_only_when_the_film_would_not_fit(ws, monkeypatch, films):
    paths = clips(monkeypatch, ws, (VEO, 24, 1.0, False), (VEO, 24, 1.0, False))
    films.saying.update({paths[0]: told(extra="ours"), paths[1]: told(extra="theirs")})
    pathlib.Path(paths[0]).write_bytes(b"x" * 600_000)
    monkeypatch.setitem(vj._MADE, paths[0], vj._file(paths[0]))
    monkeypatch.setattr(vj, "FILM_MOST", 1_000_000)
    vj.join(paths, str(ws / "film.mp4"), root=ws)
    assert vj.LAST == {"copied": 1, "encoded": 1}
    assert int(arg(films.run.cmds[0], "-maxrate")) == int((980_000 - 600_000) * 8 / 1.5)
    monkeypatch.setattr(vj, "FILM_MOST", 640_000)
    vj.join(paths, str(ws / "film.mp4"), root=ws)
    assert vj.LAST == {"copied": 0, "encoded": 2}


@pytest.mark.parametrize("size,fps,level", [(VEO, 24, "3.1"), (VEO, 60, "4.0"), ((1920, 1080), 30, "4.0"), ((1080, 1920), 24, "4.0"),
                                            ((1920, 1080), 60, "4.2"), ((3840, 2160), 24, "5.1"), ((3840, 2160), 60, "5.2"), ((7680, 4320), 24, "6.2")])
def test_every_part_names_the_level_of_the_film(size, fps, level):
    assert vj._level(size, Fraction(fps)) == level


class Turn:
    """What a join needs of the turn it runs in (vimax_media.Film)."""

    def __init__(self, left=None, whole=None):
        self.left, self.turn_seconds, self.rows, self.said, self._rows, self.open_rows = left, whole, [], [], 0, []
        self.time_left = (lambda: self.left) if left is not None else None

    def trace(self, ev):
        self.rows.append(ev["message"]["content"][0])

    def _say(self, text):
        self.said.append(text)


@pytest.fixture()
def clock(monkeypatch):
    """A clock that only an encoder moves: `takes` seconds for each clip encoded."""
    at = types.SimpleNamespace(now=1000.0, takes=10.0)
    monkeypatch.setattr(vj.time, "monotonic", lambda: at.now)
    real = vj._part

    def part(*a, **k):
        if not (len(a) > 7 and a[7]):                       # not one that is copied
            at.now += at.takes
        real(*a, **k)
    monkeypatch.setattr(vj, "_part", part)
    return at


def unlike(monkeypatch, ws, films, n, size=VEO):
    paths = clips(monkeypatch, ws, *[(size, 24, 1.0, True)] * n)
    films.saying.update({p: told(size, extra=f"e{i}") for i, p in enumerate(paths)})
    return paths


def test_a_join_that_would_not_be_done_in_time_ends_early_in_a_sentence(ws, monkeypatch, films, clock):
    paths = unlike(monkeypatch, ws, films, 10)
    turn = Turn(left=60 + 95, whole=7200)                   # a minute is kept back, and the ten need a hundred seconds
    with pytest.raises(vj.JoinError) as e:
        vj.join(paths, str(ws / "film.mp4"), root=ws, film=turn)
    assert str(e.value) == vj.LATER and len(how(films.run)) == 3            # seen after the third, not at the end
    assert sorted(os.listdir(ws)) == sorted(pathlib.Path(p).name for p in paths) and os.listdir(ws.parent / "tmp") == []
    assert turn.rows[-1]["is_error"] is True and turn.rows[-1]["content"] == vj.LATER and turn.open_rows == []
    # asked again in the same turn, it is known at once
    films.run.cmds.clear()
    with pytest.raises(vj.JoinError):
        vj.join(paths, str(ws / "film.mp4"), root=ws, film=turn)
    assert films.run.cmds == []
    # and with the time it needs it is made, from the same clips
    vj.join(paths, str(ws / "film.mp4"), root=ws, film=Turn(left=60 + 101, whole=7200))
    assert (ws / "film.mp4").is_file()


def test_a_first_clip_that_took_long_is_not_yet_taken_for_all(ws, monkeypatch, films, clock):
    paths = unlike(monkeypatch, ws, films, 4)
    real, clock.takes = vj._part, 40.0

    def slow_first(*a, **k):
        real(*a, **k)
        clock.takes = 5.0
    monkeypatch.setattr(vj, "_part", slow_first)
    vj.join(paths, str(ws / "film.mp4"), root=ws, film=Turn(left=60 + 90, whole=7200))
    assert vj.LAST == {"copied": 0, "encoded": 4}
    clock.takes, vj._DONE["clips"], vj._DONE["pixels"], vj._DONE["s"] = 40.0, 0, 0, 0.0
    with pytest.raises(vj.JoinError):                       # three times over is over
        vj.join(paths, str(ws / "film.mp4"), root=ws, film=Turn(left=60 + 75, whole=7200))


def test_a_film_no_turn_is_long_enough_for_is_said_so(ws, monkeypatch, films, clock):
    paths, clock.takes = unlike(monkeypatch, ws, films, 10), 25.0
    for left, said in ((190, vj.TOO_LONG), (150, vj.LATER)):
        with pytest.raises(vj.JoinError) as e:
            vj.join(paths, str(ws / "film.mp4"), root=ws, film=Turn(left=left, whole=200))
        assert str(e.value) == said
    with pytest.raises(vj.JoinError) as e:                  # nothing left at all: nothing is started
        vj.join(paths, str(ws / "film.mp4"), root=ws, film=Turn(left=5, whole=7200))
    assert str(e.value) == vj.LATER


def test_clips_too_large_together_are_copied_when_there_is_no_time_to_encode_them(ws, monkeypatch, films, clock):
    paths = clips(monkeypatch, ws, *[(GROK, 24, 1.0, True)] * 6)
    films.saying.update({p: told(GROK) for p in paths})
    for p in paths:
        with open(p, "wb") as f:
            f.truncate(500_000)
    monkeypatch.setattr(vj, "FILM_MOST", 2_900_000)
    vj.join(paths, str(ws / "film.mp4"), root=ws, film=Turn(left=60 + 50, whole=7200))
    assert vj.LAST == {"copied": 6, "encoded": 0} and (ws / "film.mp4").is_file()


def test_an_encoder_that_runs_past_the_time_is_ended(ws, monkeypatch):
    monkeypatch.setitem(vj._OPEN, "until", vj.time.monotonic() + 0.4)
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", types.SimpleNamespace(get_ffmpeg_exe=lambda: sys.executable))
    real, open_ = subprocess.Popen, []
    monkeypatch.setattr(vj.subprocess, "Popen", lambda cmd, **kw: open_.append(real([sys.executable, "-c", "import time; time.sleep(60)"], **kw)) or open_[-1])
    with pytest.raises(vj.JoinError) as e:
        vj._ffmpeg("x")
    assert str(e.value) == vj.LATER and open_[0].returncode == -9 and vj._OPEN["proc"] is None


def test_a_stop_of_the_turn_ends_the_encoder_at_once_and_the_turn_still_hears_of_it(ws, monkeypatch):
    """In the driver's own shape: the join holds the loop's thread, and SIGTERM is the loop's to answer."""
    real, open_, heard = subprocess.Popen, [], []
    monkeypatch.setattr(vj.subprocess, "Popen", lambda cmd, **kw: open_.append(real([sys.executable, "-c", "import time; time.sleep(60)"], **kw)) or open_[-1])
    paths = clips(monkeypatch, ws, (VEO, 24, 1.0, True))
    monkeypatch.setattr(vj, "_stream", lambda p, a: (None, 0))

    async def turn():
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, heard.append, "stopped")
        threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGTERM)).start()
        began = vj.time.monotonic()
        with pytest.raises(vj.JoinError) as e:
            vj.join(paths, str(ws / "film.mp4"), root=ws)
        assert str(e.value) == vj.STOPPED and vj.time.monotonic() - began < 5 and open_[0].returncode == -9 and len(open_) == 1
        await asyncio.sleep(0.05)
        asyncio.get_running_loop().remove_signal_handler(signal.SIGTERM)
    asyncio.run(turn())
    assert heard == ["stopped"] and vj._OPEN == {"proc": None, "work": None, "until": None, "stopped": False, "leaving": False} and os.listdir(ws.parent / "tmp") == []


def test_a_long_join_shows_how_far_it_is_in_few_calls(ws, monkeypatch, films, clock):
    paths, turn, clock.takes = unlike(monkeypatch, ws, films, 48), Turn(), 25.0
    vj.join(paths, str(ws / "film.mp4"), root=ws, film=turn)
    opened = [b for b in turn.rows if b["type"] == "tool_use"]
    closed = [json.loads(b["content"]) for b in turn.rows if b["type"] == "tool_result"]
    assert len(opened) == len(closed) == 16 and opened[0]["input"] == {"clips": 48, "from_clip": 1}
    assert closed[0] == {"status": "working", "clips_ready": 3, "of": 48} and opened[1]["input"]["from_clip"] == 4
    assert closed[-1]["status"] == "done" and closed[-1]["bytes"] == (ws / "film.mp4").stat().st_size and turn.open_rows == []
    # however long it takes, there are no more than about SHOWN_MOST of them
    turn, clock.takes = Turn(), 300.0
    vj._DONE.update(clips=0, pixels=0, s=0.0)
    vj.join(paths, str(ws / "film.mp4"), root=ws, film=turn)
    assert 10 < sum(b["type"] == "tool_use" for b in turn.rows) <= vj.SHOWN_MOST + 2


def test_a_film_too_large_to_be_handed_over_is_said_with_where_it_is(ws, monkeypatch, films):
    paths = clips(monkeypatch, ws, (VEO, 24, 1.0, True))
    films.saying.update({p: told() for p in paths})
    turn, whole = Turn(), ws / ".working_dir" / "s1" / "idea2video"
    vj.join(paths, str(whole / "final_video.mp4"), root=ws, film=turn)
    assert turn.said == []
    monkeypatch.setattr(vj, "HANDED_OVER", 3)
    vj.join(paths, str(whole / "scene_0" / "final_video.mp4"), root=ws, film=turn)      # a scene of it is not the film
    assert turn.said == []
    vj.join(paths, str(whole / "final_video.mp4"), root=ws, film=turn)
    assert turn.said == [vj.TOO_LARGE.format(mb=0, at="films/s1/idea2video/final_video.mp4")]


def test_two_clips_that_cannot_be_copied_are_not_alike(ws, monkeypatch, films):
    paths = clips(monkeypatch, ws, (VEO, 24, 1.0, True), (VEO, 24, 1.0, True))
    films.saying.update({p: told(codec="hevc (Main)") for p in paths})
    vj.join(paths, str(ws / "film.mp4"), root=ws)
    assert how(films.run) == [("0000.mov", "libx264"), ("0001.mov", "libx264")]


def test_a_scene_encoded_here_is_not_encoded_again_for_the_film(ws, monkeypatch, films):
    paths = clips(monkeypatch, ws, (GROK, 24, 1.0, True), (VEO, 24, 1.0, True))
    films.saying.update({paths[0]: told(GROK), paths[1]: told(extra="theirs")})
    scene, known = str(ws / "scene.mp4"), vj._about
    vj.join(paths, scene, root=ws)
    assert vj._encoded_here(scene)
    films.run.cmds.clear()
    monkeypatch.setattr(vj, "_about", lambda p: known(paths[1]) if p == scene else known(p))
    # the scene stands first, and a clip that has to be encoded is encoded before it: in the film each is in its place
    vj.join([scene, paths[1], scene], str(ws / "film.mp4"), root=ws)
    assert how(films.run) == [("0001.mov", "libx264"), ("0000.mov", "copy"), ("0002.mov", "copy")]
    assert films.run.parts[-1][0] == "file '0000.mov'\nfile '0001.mov'\nfile '0002.mov'\n"
    # changed since by somebody else: it is a clip like any other, and one that is gone is nobody's
    pathlib.Path(scene).write_bytes(b"revised by hand")
    assert not vj._encoded_here(scene) and not vj._encoded_here(str(ws / "missing.mp4"))
    vj._MADE[str(ws / "missing.mp4")] = None
    assert not vj._encoded_here(str(ws / "missing.mp4"))


def test_a_clip_whose_packets_cannot_be_read_is_encoded_and_want_of_memory_is_said(ws, monkeypatch):
    monkeypatch.setattr(vj.subprocess, "Popen", Ffmpeg([1], probes=True))
    paths = clips(monkeypatch, ws, (VEO, 24, 1.0, True))
    assert vj._stream(paths[0], vj._about(paths[0])) == (None, 0)
    monkeypatch.setattr(vj.subprocess, "Popen", Ffmpeg([-9], probes=True))
    with pytest.raises(vj.JoinError) as e:
        vj._stream(paths[0], vj._about(paths[0]))
    assert str(e.value) == vj.OUT_OF_MEMORY


def test_the_rate_of_a_film_in_thousandths_is_read_exactly(monkeypatch):
    about = {"size": VEO, "fps": Fraction(24000, 1001), "seconds": 1.0}
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", types.SimpleNamespace(get_ffmpeg_exe=lambda: "ffmpeg"))
    for step, want in ((1001, (("46,aa11", VEO, Fraction(24000, 1001)), 24)), (1000, (None, 0))):
        monkeypatch.setattr(vj.subprocess, "Popen", lambda *a, step=step, **k: types.SimpleNamespace(
            pid=2**22 + 7, returncode=0, communicate=lambda timeout=None: told(tb="1/24000", step=step)))
        assert vj._stream("x", about) == want


def test_a_film_whose_clips_have_no_sound_has_none(ws, monkeypatch):
    run = Ffmpeg()
    monkeypatch.setattr(vj.subprocess, "Popen", run)
    vj.join(clips(monkeypatch, ws, (VEO, 24, 1.0, False), (VEO, 24, 1.0, False)), str(ws / "f.mp4"))
    assert not any(a in cmd for cmd in run.cmds for a in ("-af", "-c:a", "anullsrc=r=48000:cl=stereo", "0:a:0"))


@pytest.mark.parametrize("rates,fps,frames", [((24, 30), "30", ["30", "30"]), ((24000 / 1001, 23.976), "24000/1001", ["24", "24"]),
                                              ((25, 240), "60", ["60", "60"])])
def test_the_film_has_the_fastest_clips_rate_up_to_sixty(ws, monkeypatch, rates, fps, frames):
    run = Ffmpeg()
    monkeypatch.setattr(vj.subprocess, "Popen", run)
    vj.join(clips(monkeypatch, ws, *((VEO, r, 1.0, False) for r in rates)), str(ws / "f.mp4"))
    assert [arg(c, "-vf").split(",")[0] for c in run.cmds[:2]] == [f"fps={fps}"] * 2
    assert [arg(c, "-frames:v") for c in run.cmds[:2]] == frames


@pytest.mark.parametrize("a", [KLING, WAN, VEO, GROK, SEEDANCE])
@pytest.mark.parametrize("b", [KLING, WAN, VEO, GROK, SEEDANCE])
def test_a_clip_of_nearly_the_films_shape_fills_it_with_no_bars(a, b):
    how = vj._picture(a, b, Fraction(24))
    assert ",pad=" not in how
    assert ("force_original_aspect_ratio=increase" in how and f"crop={b[0]}:{b[1]}" in how) is (a != b)


@pytest.mark.parametrize("size", [(720, 1280), (1080, 1080), (1216, 768)])
def test_a_clip_of_another_shape_is_put_whole_on_black_never_stretched(size):
    how = vj._picture(size, VEO, Fraction(24))
    assert "force_original_aspect_ratio=decrease" in how and "pad=1280:720:(ow-iw)/2:(oh-ih)/2:black" in how and "crop=" not in how


def test_every_part_says_the_same_of_its_picture():
    tails = {re.sub(r"^fps=24,(scale=[^,]*,(crop|pad)=[^,]*|scale=out_range=tv),", "", vj._picture(s, VEO, Fraction(24)))
             for s in (KLING, VEO, (720, 1280))}
    assert len(tails) == 1 and "setsar=1,format=yuv420p" in tails.pop()


@pytest.mark.parametrize("code,said,words", [(-9, b"", vj.OUT_OF_MEMORY), (137, b"", vj.OUT_OF_MEMORY),
                                             (1, b"x: Cannot allocate memory", vj.OUT_OF_MEMORY), (1, b"bad data", vj.NOT_JOINED)])
@pytest.mark.parametrize("at", [0, 1, 2])
def test_a_join_that_fails_says_so_and_leaves_the_clips_and_no_film(ws, monkeypatch, code, said, words, at):
    monkeypatch.setattr(vj.subprocess, "Popen", Ffmpeg([0] * at + [code], said))
    paths = clips(monkeypatch, ws, (VEO, 24, 1.0, True), (VEO, 24, 1.0, True))
    with pytest.raises(vj.JoinError) as e:
        vj.join(paths, str(ws / "film.mp4"))
    assert str(e.value) == words
    assert sorted(os.listdir(ws)) == ["clip0.mp4", "clip1.mp4"] and os.listdir(ws.parent / "tmp") == []


def test_a_film_that_cannot_be_put_in_its_place_is_said(ws, monkeypatch):
    monkeypatch.setattr(vj.subprocess, "Popen", Ffmpeg())
    (ws.parent / "other").mkdir()
    os.symlink(ws.parent / "other", ws / "out", target_is_directory=True)
    with pytest.raises(vj.JoinError) as e:
        vj.join(clips(monkeypatch, ws, (VEO, 24, 1.0, True)), str(ws / "out" / "film.mp4"), root=ws)
    assert str(e.value) == vj.NOT_SAVED and os.listdir(ws.parent / "other") == []


def test_what_the_probe_says_is_checked(monkeypatch):
    name = "moviepy.video.io.ffmpeg_reader"
    for part in ("moviepy", "moviepy.video", "moviepy.video.io"):
        monkeypatch.setitem(sys.modules, part, sys.modules.get(part) or types.ModuleType(part))
    reader = types.ModuleType(name)
    monkeypatch.setitem(sys.modules, name, reader)
    info = {"video_size": [1080, 1920], "video_fps": 30 * 1000 / 1001, "video_duration": 5.0, "audio_found": True, "video_rotation": 90}
    reader.ffmpeg_parse_infos = lambda p: info
    got = vj._about("x")
    assert got == {"size": (1920, 1080), "fps": Fraction(30000, 1001), "seconds": 5.0, "sound": True}
    info.update(video_rotation=None, video_fps=0)
    assert vj._about("x")["size"] == (1080, 1920) and vj._about("x")["fps"] == 24
    for bad in ({"video_size": None}, {"video_size": [0, 5]}, {"video_duration": 0, "duration": 0}):
        reader.ffmpeg_parse_infos = lambda p, bad=bad: {**info, **bad}
        with pytest.raises(vj.JoinError):
            vj._about("x")

    def unread(p):
        raise OSError("no such codec")
    reader.ffmpeg_parse_infos = unread
    with pytest.raises(vj.JoinError):
        vj._about("x")


def _vimax(monkeypatch):
    """ViMax's three modules, with the names this module puts its own in place of."""
    for name in (*vj.JOINS, vj.SPLITS):
        parent = name.partition(".")[0]
        monkeypatch.setitem(sys.modules, parent, types.ModuleType(parent))
        mod = types.ModuleType(name)
        monkeypatch.setitem(sys.modules, name, mod)
        if name == vj.SPLITS:
            mod.asked = []
            mod.split_video_ffmpeg = lambda *a, **k: mod.asked.append((a, k))
        else:
            mod.VideoFileClip = mod.concatenate_videoclips = lambda *a, **k: None
    monkeypatch.setitem(sys.modules, "scenedetect", types.ModuleType("scenedetect"))
    splitter = types.ModuleType("scenedetect.video_splitter")
    splitter.DEFAULT_FFMPEG_ARGS = "-map 0:v:0 -c:v libx264"
    monkeypatch.setitem(sys.modules, "scenedetect.video_splitter", splitter)
    monkeypatch.delenv("OPENCV_FFMPEG_THREADS", raising=False)


def test_vimaxs_own_calls_come_here(ws, monkeypatch):
    _vimax(monkeypatch)
    got = []
    monkeypatch.setattr(vj, "join", lambda *a: got.append(a))
    vj.connect(ws, "the turn")
    split = sys.modules[vj.SPLITS].split_video_ffmpeg
    vj.connect(ws, "the turn")
    assert sys.modules[vj.SPLITS].split_video_ffmpeg is split, "wrapped once"
    (ws / "a.mp4").write_bytes(b"x")
    for name in vj.JOINS:
        m = sys.modules[name]
        film = m.concatenate_videoclips([m.VideoFileClip(str(ws / "a.mp4"))] * 2, method="chain")
        film.write_videofile(str(ws / "f.mp4"), codec="libx264", preset="medium", logger=None)
        film.close()
        with pytest.raises(OSError):
            m.VideoFileClip(str(ws / "missing.mp4"))
    assert got == [([str(ws / "a.mp4")] * 2, str(ws / "f.mp4"), "libx264", ws, "the turn")] * 2
    split("v.mp4", [1], output_dir="d", show_progress=True)
    split("v.mp4", [1], arg_override="mine")
    assert [k.get("arg_override") for _a, k in sys.modules[vj.SPLITS].asked] == ["-map 0:v:0 -c:v libx264 -threads 1", "mine"]
    assert os.environ["OPENCV_FFMPEG_THREADS"] == "1"


@pytest.mark.parametrize("name,gone", [(vj.JOINS[0], "VideoFileClip"), (vj.JOINS[1], "concatenate_videoclips"), (vj.SPLITS, "split_video_ffmpeg")])
def test_another_vimax_is_said_and_not_half_connected(monkeypatch, name, gone):
    _vimax(monkeypatch)
    delattr(sys.modules[name], gone)
    with pytest.raises(RuntimeError, match=gone):
        vj.connect()


def test_a_join_in_another_thread_is_ended_before_the_process_leaves(tmp_path, monkeypatch):
    """No signal reaches it there (_watched), so the process ends its encoder, and nothing is started after that."""

    monkeypatch.setattr(vj, "_OPEN", {**vj._OPEN})
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(vj, "_about", lambda p: {"size": (320, 180), "fps": Fraction(24), "seconds": 1.0, "sound": False})
    ran, said = [], []

    def parts(*_a):
        ran.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]))
        vj._OPEN["proc"] = ran[0]
        try:
            ran[0].wait()
        finally:
            vj._OPEN["proc"] = None
        vj._ffmpeg("-version")
    monkeypatch.setattr(vj, "_parts", parts)

    def joins():
        try:
            vj.join([str(tmp_path / "a.mp4")], str(tmp_path / "film.mp4"), root=tmp_path)
        except vj.JoinError as e:
            said.append(str(e))
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", types.SimpleNamespace(get_ffmpeg_exe=lambda: "/bin/echo"))
    t = threading.Thread(target=joins)
    t.start()
    until = time.monotonic() + 10
    while vj._OPEN["proc"] is None and time.monotonic() < until:
        time.sleep(0.01)
    assert [p.name.startswith("hr-film-") for p in (tmp_path / "tmp").iterdir()] == [True]
    vj.stop()
    assert ran[0].wait(timeout=10) == -9 and list((tmp_path / "tmp").iterdir()) == []
    t.join(10)
    assert not t.is_alive() and said == [vj.STOPPED]
    with pytest.raises(vj.JoinError, match="the turn was stopped"):     # one that would begin in the moment before the end
        vj.join([str(tmp_path / "a.mp4")], str(tmp_path / "film.mp4"), root=tmp_path)
    assert len(ran) == 2 and not (tmp_path / "film.mp4").exists()


def test_the_parts_of_a_join_that_does_not_end_are_taken_away_and_with_no_join_nothing_happens(tmp_path, monkeypatch):
    monkeypatch.setattr(vj, "_OPEN", {**vj._OPEN})
    vj.stop()
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "0000.mov").write_bytes(b"x")
    monkeypatch.setattr(vj, "LEAVES_AFTER_S", 0.1)
    vj._OPEN["work"] = str(tmp_path / "work")
    vj.stop()
    assert not (tmp_path / "work").exists()


@pytest.mark.parametrize("said,most", [(None, 64), ("", 64), ("0", 64), ("many", 64), (str(200 * 1024 * 1024), 200)])
def test_a_film_is_made_for_what_this_instance_hands_over(said, most):
    env = {k: v for k, v in os.environ.items() if k != "HARNESS_RESP_MAX_FILE_BYTES"} | ({} if said is None else {"HARNESS_RESP_MAX_FILE_BYTES": said})
    got = subprocess.run([sys.executable, "-c", "import vimax_join as j; print(j.HANDED_OVER, j.FILM_MOST)"], env=env, check=True, capture_output=True,
                         text=True, cwd=pathlib.Path(vj.__file__).parent).stdout.split()
    assert int(got[0]) == most * 1024 * 1024 and int(got[1]) < int(got[0]) * 0.8


def test_the_gateway_reads_the_same_setting_with_the_same_default():
    said = (pathlib.Path(vj.__file__).resolve().parents[1] / "gateway" / "app.py").read_text(encoding="utf-8")
    assert 'RESP_MAX_FILE_BYTES = int(os.environ.get("HARNESS_RESP_MAX_FILE_BYTES", str(64 * 1024 * 1024)))' in said
