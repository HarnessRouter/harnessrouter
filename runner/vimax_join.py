"""ViMax's clips made into a film, with one clip open and one encoder thread at a time.

ViMax joins a scene from its shots and a film from its scenes with moviepy: every clip is opened at once,
each with a decoder of its own, and the frames of all of them pass through Python to an encoder that
starts a thread for every processor. A film of 1080p clips then takes more memory than a task may
have. So the two places ViMax joins clips are given this instead (`connect`), under
the names they already call, and nothing of ViMax's is changed:

  one ffmpeg at a time, each with THREADS threads for reading, for filtering and for encoding;
  each clip is written on its own at the film's size and frame rate, its sound exactly as long as its
      picture, and the parts are then put end to end without encoding the picture a second time;
  a picture is encoded only where it has to be. Clips that are alike in all that a film's stream has one of
      (`_stream`) are copied, which takes a second and loses nothing; where some are not, those are encoded,
      and what this process encoded before (a scene, when the film is made of scenes) is copied beside them.
      Copied clips keep the size their model gave them, so clips that come to more than FILM_MOST are encoded
      too, each held to its share of FILM_MOST (`_rate`). A film too long for that to look like anything keeps
      its size, and one that is then too large to be handed over is said, with where it lies;
  a turn has an end. The join runs in the turn's own thread and nothing else of the turn does meanwhile, so it
      watches the time and a stop itself (`stop` is for one in another thread when the process leaves). The
      first encoded clip shows how fast this machine is, and when the rest would not be done in time the join
      ends there in a sentence. The clips are files of the task, so the next message goes on with the join
      alone. While it encodes, the turn shows how far it is;
  the film goes to its place whole. ViMax skips a join whose file is there, so half a film left by a
      join that was stopped would have been taken for the film.

A clip is never stretched: a shape close to the film's is cropped to it, a farther one is put on black
(`film_size` and its limit are vimax_media's). A clip with no sound among others that have it is silent
for its length; a film whose clips have none has no sound.

THREADS and what is open at once are fixed here, not settings.
"""
from __future__ import annotations

import contextlib
import importlib
import math
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from fractions import Fraction

import session_files
import vimax_media

THREADS = 1
FPS_MAX = 60
SAMPLE_RATE = 48_000


def _handed_over() -> int:
    """The largest file a reply carries, which is the gateway's to say (RESP_MAX_FILE_BYTES in gateway/app.py, the same
    setting and default). A larger one stays in the task's files and is named."""
    try:
        most = int(os.environ.get("HARNESS_RESP_MAX_FILE_BYTES") or 0)
    except ValueError:
        most = 0
    return most if most > 0 else 64 * 1024 * 1024


# A film is made to stay well under that: clips are copied while they come to no more than FILM_MOST, and encoded to fit it
# if not.
HANDED_OVER = _handed_over()
FILM_MOST = HANDED_OVER * 25 // 32
# How a picture is encoded. Against ViMax's medium at crf 23, on two clips of 1080p like a video model's: 1.9 to 2.4 times
# as fast, no further from the source (VMAF 97.0 and 97.1 for 96.8 and 95.6), and 1.7 times the size.
PRESET, CRF = "veryfast", 18
LEAST_BITS = 0.03                   # for each pixel of picture: a film is not squeezed below it (1.5 Mbit/s at 1080p24)
SOUND_BITS = 192_000                # of a film's sound, a second
KEPT_BACK_S = 60.0                  # of the turn, for the answer after the join; a tenth of a turn shorter than that x 10
SHOWN_EVERY_S, SHOWN_MOST = 60.0, 40        # how often a long join shows how far it is, and how many times at most
JOINS = ("pipelines.script2video_pipeline", "utils.video")      # a scene from its shots, a film from its scenes
SPLITS = "agents.camera_image_generator"                        # where a transition video is cut in two

OUT_OF_MEMORY = ("The film was not put together: joining its clips was stopped by the system, most likely because it "
                 "needed more memory than this task has. Every clip already made is kept, and rendering again goes on "
                 "from them.")
NOT_JOINED = "The film was not put together: one of its clips could not be read or joined. Every clip already made is kept."
NOT_SAVED = ("The film was put together but could not be saved where it belongs in this task's files. Every clip already "
             "made is kept.")
LATER = ("The film was not put together yet: joining its clips would take longer than this turn has left. Every clip "
         "already made is kept. Ask to continue, and the next reply only has to put them together.")
TOO_LONG = ("The film was not put together: its clips differ in size or format, so each has to be converted first, and for "
            "a film this long that takes longer than one turn may. Every clip already made is kept. A shorter film can "
            "be put together.")
STOPPED = ("The film was not put together, because the turn was stopped. Every clip already made is kept, and rendering "
           "again goes on from them.")
TOO_LARGE = ("The film is {mb} MB, which is more than can be attached to a reply. It is whole, in this task's files: {at}")

# the join that runs: its ffmpeg, the folder of its parts, when it has to be done (time.monotonic), whether the turn was
# stopped meanwhile, and whether the process is about to leave (stop): then nothing is started any more
_OPEN: dict = {"proc": None, "work": None, "until": None, "stopped": False, "leaving": False}
LEAVES_AFTER_S = 2.0                # what `stop` gives a join to take its own parts away
# what this process has encoded: how many clips, how many pixels, in how many seconds
_DONE: dict = {"clips": 0, "pixels": 0, "s": 0.0}
SURE_AFTER = 3                      # clips: before that, only a rest three times too long is taken at its word
# what this process encoded: {path: the file as it was written}
_MADE: dict = {}
# of the last join: how many parts were copied, how many encoded
LAST: dict = {"copied": 0, "encoded": 0}


class JoinError(RuntimeError):
    """Said to the model, and by it to the person, as it is."""


class _Late(JoinError):
    """The clips cannot all be encoded in the time there is."""


def _first_to_go(pid: int) -> None:
    """When memory runs out, the encoder is what the system stops: not the turn, and not what runs it. Best effort."""
    try:
        with open(f"/proc/{pid}/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass


def _ffmpeg(*args: str, out=subprocess.DEVNULL) -> tuple[bytes, bytes]:
    import imageio_ffmpeg
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
           "-filter_threads", str(THREADS), "-filter_complex_threads", str(THREADS), *args]
    left = _left()
    if left is not None and left <= 0:
        raise _Late(LATER)
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.PIPE)
    _OPEN["proc"] = proc
    try:
        if _OPEN["stopped"]:                # in the moment before it was there to be ended
            proc.kill()
        _first_to_go(proc.pid)
        wrote, said = proc.communicate(timeout=left)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise _Late(LATER) from None
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    finally:
        _OPEN["proc"] = None
    if _OPEN["stopped"]:
        raise JoinError(STOPPED)
    if proc.returncode == 0:
        return wrote or b"", said
    print(f"[vimax] ffmpeg ended with {proc.returncode}: {said[-400:].decode('utf-8', 'replace').strip()}",
          file=sys.__stderr__, flush=True)
    raise JoinError(OUT_OF_MEMORY if proc.returncode in (-9, 137) or b"Cannot allocate memory" in said else NOT_JOINED)


def _left() -> float | None:
    return None if _OPEN["until"] is None else _OPEN["until"] - time.monotonic()


@contextlib.contextmanager
def _watched(film):
    """The time a join has, from the turn it runs in, and a stop of that turn. Nothing else of the turn runs while clips are
    joined, so the turn's own timer and its own look at SIGTERM come only after. The signal is still the turn's: it is
    told of it as soon as the join has ended."""
    left = film.time_left() if film is not None and callable(getattr(film, "time_left", None)) else None
    whole = getattr(film, "turn_seconds", None)
    back = min(KEPT_BACK_S, whole / 10) if whole else KEPT_BACK_S
    _OPEN.update(stopped=_OPEN["leaving"], until=None if left is None else time.monotonic() + left - back)

    def on_term(_sig, _frame) -> None:
        _OPEN["stopped"] = True
        if _OPEN["proc"] is not None:
            _OPEN["proc"].kill()
    before = signal.getsignal(signal.SIGTERM) if threading.current_thread() is threading.main_thread() else None
    if callable(before):
        signal.signal(signal.SIGTERM, on_term)
    try:
        # whether this is as much time as a join can get: put off to the next turn, it would end no better
        yield bool(whole) and left is not None and left - back >= 0.9 * (whole - back)
    finally:
        if callable(before):
            signal.signal(signal.SIGTERM, before)
        _OPEN.update(stopped=_OPEN["leaving"], until=None)


def stop() -> None:
    """End the join that is under way, if there is one, and see its parts gone. For a process that is about to leave
    without waiting for its threads: a join in the turn's own thread has ended by then (_watched), and one in another
    thread hears of no signal, so its encoder would go on alone and its parts would stay."""
    _OPEN.update(leaving=True, stopped=True)
    proc = _OPEN["proc"]
    if proc is not None:
        proc.kill()
    until = time.monotonic() + LEAVES_AFTER_S
    while _OPEN["work"] and time.monotonic() < until:
        time.sleep(0.02)
    if _OPEN["work"]:
        shutil.rmtree(_OPEN["work"], ignore_errors=True)


class _Shown:
    """The join as the turn shows it: one call, and while clips are encoded one more for every minute or so."""

    def __init__(self, film, clips: int):
        self.film, self.clips, self.every, self.row, self.since = film, clips, SHOWN_EVERY_S, None, 0.0
        self._open(1)

    def _open(self, first: int) -> None:
        self.since = time.monotonic()
        if self.film is not None:
            self.row = vimax_media.Row(self.film, "join_clips", {"clips": self.clips, "from_clip": first})
            self.row.open()

    def ready(self, clips: int, seconds_left: float) -> None:
        """`clips` of them are ready, and the rest will take about that long."""
        self.every = max(self.every, seconds_left / SHOWN_MOST)
        if clips < self.clips and time.monotonic() - self.since >= self.every:
            self.close({"status": "working", "clips_ready": clips, "of": self.clips})
            self._open(clips + 1)

    def close(self, said, failed: bool = False) -> None:
        if self.row is not None:
            self.row.close(said, failed)


class Clip:
    """What stands in for moviepy's VideoFileClip where clips are joined: a file, and nothing open."""

    def __init__(self, path, *_args, **_kwargs):
        self.path = os.fspath(path)
        if not os.path.isfile(self.path):
            raise OSError(f"there is no clip at {self.path}")

    def close(self) -> None:
        return


def _about(path: str) -> dict:
    """{"size", "fps", "seconds", "sound"} of a clip, as moviepy reads them."""
    from moviepy.video.io.ffmpeg_reader import ffmpeg_parse_infos
    try:
        info = ffmpeg_parse_infos(path)
        w, h = (int(v) for v in info["video_size"])
        if abs(int(info.get("video_rotation") or 0)) in (90, 270):
            w, h = h, w                         # ffmpeg turns the picture before the filters see it
        fps = Fraction(float(info.get("video_fps") or 0)).limit_denominator(1001)
        seconds = float(info.get("video_duration") or info.get("duration") or 0)
    except (OSError, KeyError, TypeError, ValueError) as e:
        raise JoinError(NOT_JOINED) from e
    if w <= 0 or h <= 0 or seconds <= 0:
        raise JoinError(NOT_JOINED)
    return {"size": (w, h), "fps": fps if fps > 0 else Fraction(24), "seconds": seconds,
            "sound": bool(info.get("audio_found"))}


def _picture(size: tuple[int, int], film: tuple[int, int], fps: Fraction) -> str:
    """The filters that bring a clip to the film's size and rate."""
    (cw, ch), (w, h) = size, film
    fit = []
    if (cw, ch) != (w, h):
        near = abs((cw / ch) / (w / h) - 1) <= vimax_media._CROP_WITHIN
        fit = ([f"scale={w}:{h}:force_original_aspect_ratio=increase:out_range=tv", f"crop={w}:{h}"] if near else
               [f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:out_range=tv",
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black"])
    # the same words about colour on every part: they sit in the stream's head, and a film has one
    return ",".join([f"fps={fps}", *(fit or ["scale=out_range=tv"]), "setsar=1", "format=yuv420p",
                     "setparams=range=tv:color_primaries=unknown:color_trc=unknown:colorspace=unknown",
                     "tpad=stop=-1:stop_mode=clone"])


def _file(path: str) -> tuple | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns


def _encoded_here(path: str) -> bool:
    return _MADE.get(path) is not None and _MADE[path] == _file(path)


def _stream(path: str, about: dict) -> tuple[tuple | None, int]:
    """(what must be equal for two pictures to stand in one film without being encoded, the frames there are), read
    from the clip's packets with nothing decoded. (None, 0) for a clip that can't be copied: not plain 8-bit H.264 with
    square pixels, turned, not one frame at every step of its rate, or a picture shorter than the clip is."""
    try:
        listed, said = _ffmpeg("-loglevel", "info", "-i", path, "-map", "0:v:0", "-c:v", "copy", "-f", "framehash",
                               "-hash", "sha256", "-", out=subprocess.PIPE)
    except JoinError as e:
        if str(e) == OUT_OF_MEMORY:
            raise
        return None, 0                      # encoding it says what is wrong with it
    head, shown = {}, []
    for line in listed.decode("ascii", "replace").splitlines():
        if line.startswith("#"):
            name, _, value = line[1:].replace(",", ":", 1).partition(":")
            head[name.strip()] = "".join(value.split())
        elif line.count(",") >= 5:
            shown.append(int(line.split(",")[2]))
    w, h = about["size"]
    if (not re.search(rb"Video: h264 .*\byuv420p\b(?!\(pc)", said) or b"rotation of" in said
            or not head.get("extradata 0") or not shown or head.get("dimensions 0") != f"{w}x{h}"
            or head.get("sar 0") not in ("0/1", "1/1")):
        return None, 0
    step = 1 / (about["fps"] * Fraction(head.get("tb 0") or 0)) if head.get("tb 0") else 0
    if sorted(shown) != [n * step for n in range(len(shown))]:
        return None, 0
    if abs(about["seconds"] * about["fps"] - len(shown)) > 2:
        return None, 0
    return (head["extradata 0"], (w, h), about["fps"]), len(shown)


def _level(film: tuple[int, int], fps: Fraction) -> str:
    """The H.264 level of a film of this size and rate. Named, so that it is the same for every part whatever its rate."""
    blocks = math.ceil(film[0] / 16) * math.ceil(film[1] / 16)
    return next((name for name, most, a_second in (("3.1", 3600, 108_000), ("4.0", 8192, 245_760), ("4.2", 8704, 522_240),
                                                   ("5.1", 36_864, 983_040), ("5.2", 36_864, 2_073_600))
                 if blocks <= most and blocks * fps <= a_second), "6.2")


def _frames(about: dict, fps: Fraction) -> int:
    return max(1, round(about["seconds"] * fps))


def _rate(clips: list[dict], film: tuple[int, int], fps: Fraction, sound: bool, taken: int = 0) -> int | None:
    """The most bits a second a clip's picture may have for the film to stay within FILM_MOST, `taken` of whose bytes are
    spoken for. Half a second of it may come at once (_part), at the start of every clip, which is counted here. None when
    a film held to it would not be worth looking at."""
    seconds = sum(float(_frames(a, fps) / fps) for a in clips)
    bits = (FILM_MOST * 0.98 - taken) * 8 - (SOUND_BITS * seconds if sound else 0)
    rate = bits / (seconds + len(clips) / 2)
    return int(rate) if rate >= LEAST_BITS * film[0] * film[1] * float(fps) else None


def _part(clip: str, about: dict, film: tuple[int, int], fps: Fraction, sound: bool, codec: str,
          out: pathlib.Path, copied: int = 0, rate: int | None = None) -> None:
    """One clip as a part of the film. `copied`: its frames, when its picture is copied and not encoded. `rate`: _rate."""
    frames = copied or _frames(about, fps)
    samples = round(frames / fps * SAMPLE_RATE)
    read = ["-threads", str(THREADS), "-i", clip]
    hear = []
    if sound:
        if not about["sound"]:
            read += ["-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo"]
        hear = ["-map", "0:a:0" if about["sound"] else "1:a:0", "-c:a", "pcm_s16le",
                "-af", f"aresample={SAMPLE_RATE},aformat=sample_fmts=s16:channel_layouts=stereo,apad,"
                       f"atrim=end_sample={samples}"]
    see = (["-c:v", "copy"] if copied else
           ["-vf", _picture(about["size"], film, fps), "-frames:v", str(frames), "-c:v", codec, "-preset", PRESET,
            "-crf", str(CRF), "-level", _level(film, fps),
            # the stream's head must not depend on what is in the picture: a film has one for all its parts
            "-x264-params", "stitchable=1",
            *(["-maxrate", str(rate), "-bufsize", str(rate // 2)] if rate else [])])
    _ffmpeg(*read, "-map", "0:v:0", *see, "-threads", str(THREADS), *hear,
            "-map_metadata", "-1", "-video_track_timescale", str(fps.numerator * 256), "-f", "mov", str(out))


def _encode(clips: list[int], paths, about, film, fps, sound, codec, names, work, rate, shown, ready: int, later: int) -> None:
    """These clips as encoded parts, one after another, as long as the rest can still be done in the time there is.
    `ready`: the parts there are already; `later`: the frames that are to be encoded after these."""
    pixels = film[0] * film[1]
    for at, n in enumerate(clips):
        pace = _DONE["s"] / _DONE["pixels"] if _DONE["pixels"] else 0.0
        rest = (sum(_frames(about[m], fps) for m in clips[at:]) + later) * pixels * pace
        left = _left()
        if left is not None and rest > left * (1 if _DONE["clips"] >= SURE_AFTER else 3):
            raise _Late(LATER)
        shown.ready(ready + at, rest)
        began = time.monotonic()
        _part(paths[n], about[n], film, fps, sound, codec, work / names[n], rate=rate)
        _DONE.update(clips=_DONE["clips"] + 1, pixels=_DONE["pixels"] + _frames(about[n], fps) * pixels,
                     s=_DONE["s"] + time.monotonic() - began)
        LAST["encoded"] += 1


def _parts(paths: list[str], about: list[dict], film: tuple[int, int], fps: Fraction, sound: bool, codec: str,
           work: pathlib.Path, shown: "_Shown") -> list[str]:
    """Every clip as a part of one and the same stream, in order; the parts' names."""
    names = [f"{n:04d}.mov" for n in range(len(paths))]
    streams = [_stream(p, a) for p, a in zip(paths, about)]
    sizes = [os.path.getsize(p) for p in paths]
    alike = len({kind for kind, _ in streams}) == 1 and streams[0][0] is not None

    def copy(clips) -> None:
        for n in clips:
            _part(paths[n], about[n], film, fps, sound, codec, work / names[n], streams[n][1])
            LAST["copied"] += 1

    everything = range(len(paths))
    if alike and sum(sizes) <= FILM_MOST:
        copy(everything)
        return names
    # what was encoded here before stays as it is, when the others can still be made to fit beside it
    made = [] if alike else [n for n in everything if _encoded_here(paths[n])]
    others = [n for n in everything if n not in made]
    rate = _rate([about[n] for n in others], film, fps, sound, sum(sizes[n] for n in made)) if others else None
    if rate is None:
        made, rate = [], _rate(about, film, fps, sound)
    if alike and rate is None:
        copy(everything)
        return names

    def encode(clips, ready: int, later: int = 0) -> None:
        _encode(clips, paths, about, film, fps, sound, codec, names, work, rate, shown, ready, later)
    try:
        # one that has to be encoded in any case goes first: its stream is what the others are held against
        first = next((n for n in everything if n not in made), 0)
        encode([first], 0, sum(_frames(about[n], fps) for n in everything if n != first and n not in made))
        ours = (_stream(str(work / names[first]), {"size": film, "fps": fps, "seconds": about[first]["seconds"]})[0]
                if made else None)
        as_it_is = [n for n in made if ours is not None and streams[n][0] == ours]
        copy(as_it_is)
        encode([n for n in everything if n != first and n not in as_it_is], 1 + len(as_it_is))
    except _Late:
        if not alike or (_left() or 0) <= 0:
            raise
        LAST.update(copied=0, encoded=0)        # they are too large together, and that is better than no film
        copy(everything)
    return names


def join(paths: list[str], out: str, codec: str = "libx264", root=None, film=None) -> None:
    """The clips, in order, as one film at `out`. `root` is the session's folder, which `out` is reached from, and `film`
    the turn's media (vimax_media.Film): its time, and where it shows and says what it does."""
    if not paths:
        raise JoinError(NOT_JOINED)
    LAST.update(copied=0, encoded=0)
    shown = _Shown(film, len(paths))
    try:
        with _watched(film) as a_whole_turn:
            try:
                size = _joined(paths, os.path.abspath(out), codec, root, shown)
            except _Late as e:
                raise JoinError(TOO_LONG if a_whole_turn else str(e)) from None
    except BaseException as e:
        shown.close(str(e) if isinstance(e, JoinError) else NOT_JOINED, failed=True)
        raise
    shown.close({"status": "done", "clips": len(paths), "bytes": size})
    if size > HANDED_OVER and film is not None and not pathlib.Path(out).parent.name.startswith("scene_"):
        try:
            at = session_files.under(root, out)
        except (OSError, TypeError):
            return
        # where the person finds it (vimax_products.publish)
        film._say(TOO_LARGE.format(mb=round(size / 1_000_000), at=at.replace(".working_dir/", "films/", 1)))


def _joined(paths: list[str], out: str, codec: str, root, shown: "_Shown") -> int:
    paths = [os.path.abspath(p) for p in paths]
    about = [_about(p) for p in paths]
    film = vimax_media.film_size([a["size"] for a in about])
    fps = min(max(a["fps"] for a in about), Fraction(FPS_MAX))
    sound = any(a["sound"] for a in about)
    try:
        with tempfile.TemporaryDirectory(prefix="hr-film-") as tmp:
            _OPEN["work"] = tmp
            work = pathlib.Path(tmp)
            parts = _parts(paths, about, film, fps, sound, codec, work, shown)
            (work / "parts.txt").write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
            made = work / "film.mp4"
            _ffmpeg("-f", "concat", "-safe", "0", "-i", str(work / "parts.txt"), "-map", "0:v:0", "-c:v", "copy",
                    *(["-map", "0:a:0", "-c:a", "aac", "-b:a", str(SOUND_BITS)] if sound else []), "-threads", str(THREADS),
                    "-movflags", "+faststart", str(made))
            for p in parts:
                os.unlink(work / p)                 # before the film's second copy is written
            size = os.path.getsize(made)
            base = os.path.abspath(root) if root else os.path.dirname(out)
            try:
                with open(made, "rb") as f:
                    session_files.put(base, session_files.under(base, out), f)
            except OSError as e:
                session_files.skipped("saving a joined film", e)
                raise JoinError(NOT_SAVED) from e
            if LAST["encoded"]:
                _MADE[out] = _file(out)
    finally:
        _OPEN["work"] = None
    return size


class Film:
    """What stands in for the clip moviepy's concatenate_videoclips returns."""

    def __init__(self, clips, root=None, film=None):
        self.paths, self.root, self.film = [c.path for c in clips], root, film

    def write_videofile(self, filename, codec: str = "libx264", **_kwargs) -> None:
        join(self.paths, os.fspath(filename), codec or "libx264", self.root, self.film)

    def close(self) -> None:
        return


def connect(root=None, film=None) -> None:
    """Put the join in the two places ViMax joins clips, and keep the cutting of a transition video to THREADS. `film` is
    the turn's media (join)."""
    os.environ["OPENCV_FFMPEG_THREADS"] = str(THREADS)          # read when a video is opened to look for its cut

    def joined(clips, *_args, **_kwargs):
        return Film(list(clips), root, film)

    for name in JOINS:
        module = importlib.import_module(name)
        for theirs, ours in (("VideoFileClip", Clip), ("concatenate_videoclips", joined)):
            if not callable(getattr(module, theirs, None)):
                raise RuntimeError(f"ViMax's {name} has no {theirs}: this driver was written for another version")
            setattr(module, theirs, ours)
    module = importlib.import_module(SPLITS)
    split = getattr(module, "split_video_ffmpeg", None)
    if not callable(split):
        raise RuntimeError(f"ViMax's {SPLITS} has no split_video_ffmpeg: this driver was written for another version")
    if not getattr(split, "one_thread", False):
        module.split_video_ffmpeg = _one_thread(split)


def _one_thread(split):
    def cut(*args, **kwargs):
        if "arg_override" not in kwargs:
            from scenedetect.video_splitter import DEFAULT_FFMPEG_ARGS
            kwargs["arg_override"] = f"{DEFAULT_FFMPEG_ARGS} -threads {THREADS}"
        return split(*args, **kwargs)
    cut.one_thread = True
    return cut
