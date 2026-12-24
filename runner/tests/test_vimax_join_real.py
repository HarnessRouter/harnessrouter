"""The join with a real encoder, and in a real turn of ViMax's loop: a film whose clips cannot be joined in the time the
turn has is said to the person in a sentence, and the next message makes it from the clips that are there."""
import asyncio
import json
import os
import pathlib
import signal
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import vimax_driver as drv  # noqa: E402
import vimax_join as vj  # noqa: E402

imageio_ffmpeg = pytest.importorskip("imageio_ffmpeg", reason="ViMax's dependencies are installed in a venv of its own, not here")
SRC = os.environ.get("HR_VIMAX_SRC", "") or drv.source_dir()
if not SRC or not (pathlib.Path(SRC) / "agent_runtime" / "loop.py").is_file():
    pytest.skip("ViMax is not here: it is installed in a venv of its own (or name a tree in HR_VIMAX_SRC)",
                allow_module_level=True)
sys.path.insert(0, SRC)

from agent_runtime.llm import AssistantMessage  # noqa: E402
from agent_runtime.models import ToolCall  # noqa: E402
from agent_runtime.session_index import SessionIndex  # noqa: E402

MEDIA = {"url": "https://gateway.example/v1/mcp/media", "headers": {"Authorization": "Bearer hrs_turn"}}


def clip(path, size="320x180", seconds=1, picture="testsrc2", crf=20, seed=1):
    noise = f",noise=alls=40:allf=t:all_seed={seed}" if picture == "noise" else ""
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=24:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=d={seconds}", "-vf", f"format=yuv420p{noise}", "-c:v", "libx264", "-preset", "ultrafast",
                    "-crf", str(crf), "-threads", "1", "-c:a", "aac", str(path)], check=True, stdin=subprocess.DEVNULL)
    return str(path)


class Script:
    def __init__(self, *steps):
        self.steps = list(steps)

    async def complete(self, messages, tools):
        await asyncio.sleep(0.2)                # a model takes a moment, in which the turn hears of a stop
        step = self.steps.pop(0)
        if isinstance(step, tuple):
            return AssistantMessage(text="", tool_calls=[ToolCall(name=step[0], arguments=step[1], id="call_1")])
        return AssistantMessage(text=step)


def planned(ws: pathlib.Path, shots: int) -> pathlib.Path:
    """A film ViMax has planned and drawn the first frames of; no clip is made yet."""
    index = SessionIndex(ws)
    film = index.working_dir(index.create(idea="a kerb")["session_id"]) / "script2video"
    film.mkdir(parents=True, exist_ok=True)
    (film / "script.txt").write_text("INT. KERB")
    (film / "characters.json").write_text("[]")
    (film / "character_portraits_registry.json").write_text("{}")
    return scene(film, shots)


def scene(film: pathlib.Path, shots: int) -> pathlib.Path:
    (film / "shots").mkdir(parents=True, exist_ok=True)
    board = [{"idx": n, "is_last": n == shots - 1, "cam_idx": 0, "visual_desc": f"shot {n}", "audio_desc": ""} for n in range(shots)]
    (film / "storyboard.json").write_text(json.dumps(board))
    (film / "camera_tree.json").write_text(json.dumps([{"idx": 0, "active_shot_idxs": list(range(shots))}]))
    for b in board:
        at = film / "shots" / str(b["idx"])
        at.mkdir(exist_ok=True)
        (at / "first_frame.png").write_bytes(b"\x89PNG\r\n\x1a\n frame %d" % b["idx"])
        (at / "shot_description.json").write_text(json.dumps({**b, "variation_type": "small", "variation_reason": "", "ff_desc": "",
                                                              "ff_vis_char_idxs": [], "lf_desc": "", "lf_vis_char_idxs": [], "motion_desc": "it moves"}))
    return film


def test_a_join_longer_than_the_turn_is_said_and_the_next_message_goes_on_from_the_clips(tmp_path, monkeypatch):
    monkeypatch.setenv("VIMAX_LLM_API_KEY", "placeholder")
    monkeypatch.setenv("VIMAX_LLM_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setattr(vj, "_DONE", {"clips": 0, "pixels": 0, "s": 0.0})
    (tmp_path / "made").mkdir()
    ws = tmp_path / "ws"
    ws.mkdir()
    film = planned(ws, 5)
    # clips of two models, so each has to be encoded; and an encoder that takes a second and a half for each
    files = [pathlib.Path(clip(tmp_path / "made" / f"{n}.mp4", "320x180" if n % 2 else "200x116")).read_bytes() for n in range(5)]
    real = vj._part
    monkeypatch.setattr(vj, "_part", lambda *a, **k: (time.sleep(1.5), real(*a, **k))[1])
    asked = []

    def send(method, url, headers, body, timeout):
        if url.endswith("/files"):
            return 200, {}, b'{"media_id": "med_00000000000000ff"}'
        if method == "GET":
            return 200, {}, files[int(url[-16:], 16)]
        name = json.loads(body)["params"]["name"]
        asked.append(name)
        said = {"job_id": "j", "status": "succeeded", "media_id": f"med_{asked.count(name) - 1:016x}", "own_key": True}
        return 200, {}, json.dumps({"result": {"content": [{"type": "text", "text": json.dumps(said)}]}}).encode()

    def turn(prompt, llm, seconds, **more):
        events = []
        job = {"cwd": str(ws), "src": SRC, "model": "m", "prompt": prompt, "media": MEDIA, "timeout_seconds": seconds, **more}
        return events, drv.run_turn(job, emit=events.append, llm=llm, started=time.monotonic(), send=send)

    said = "Your clips are ready. The film is put together in the next reply."
    events, first = turn("make the film", Script(("vimax_render_video", {}), said), 11)
    assert first["subtype"] == "success" and first["result"] == said            # the turn ended itself, with an answer
    results = {b["tool_use_id"]: b for e in events if e["type"] == "user" for b in e["message"]["content"]}
    assert results["call_1"]["is_error"] is True and vj.LATER in results["call_1"]["content"]
    joins = [b for e in events if e["type"] == "assistant" for b in e["message"]["content"] if b.get("name") == "mcp__media__join_clips"]
    assert len(joins) == 1 and results[joins[0]["id"]]["content"] == vj.LATER
    assert asked.count("generate_video") == 5 and not (film / "final_video.mp4").exists()
    clips = {n: (film / "shots" / str(n) / "video.mp4").read_bytes() for n in range(5)}
    assert sorted(clips.values()) == sorted(files)

    del asked[:]
    events, second = turn("continue", Script(("vimax_render_video", {}), "Here is your film."), 120, resume_session_id=first["session_id"])
    assert second["subtype"] == "success" and asked == [], "nothing is asked for again, so nothing is paid for again"
    assert abs(vj._about(str(film / "final_video.mp4"))["seconds"] - 5) < 0.15
    assert clips == {n: (film / "shots" / str(n) / "video.mp4").read_bytes() for n in range(5)}
    assert len(list((ws / "films").glob("*/script2video/final_video.mp4"))) == 1            # and the person has it


def test_clips_too_large_together_come_out_as_a_film_that_fits_whatever_is_in_them(tmp_path, monkeypatch):
    clips = [clip(tmp_path / f"{n}.mp4", picture="noise" if n else "testsrc2", seconds=2, crf=12, seed=n) for n in range(4)]
    assert sum(os.path.getsize(c) for c in clips) > 1_500_000
    monkeypatch.setattr(vj, "FILM_MOST", 1_000_000)
    vj.join(clips, str(tmp_path / "film.mp4"), root=tmp_path)
    assert vj.LAST == {"copied": 0, "encoded": 4}
    assert 500_000 < os.path.getsize(tmp_path / "film.mp4") <= 1_000_000
    seen = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-xerror", "-i", str(tmp_path / "film.mp4"), "-map", "0:v", "-f", "framehash", "-"],
                          capture_output=True, check=True)
    assert seen.stderr == b"" and sum(not x.startswith(b"#") for x in seen.stdout.splitlines()) == 4 * 48


def test_parts_of_different_pictures_and_rates_have_one_head(tmp_path):
    heads = set()
    for n, rate in enumerate((None, 300_000, 4_000_000)):
        path = clip(tmp_path / f"{n}.mp4", picture="noise" if n else "testsrc2", seed=n)
        about = vj._about(path)
        vj._part(path, about, (320, 180), about["fps"], True, "libx264", tmp_path / f"p{n}.mov", rate=rate)
        heads.add(vj._stream(str(tmp_path / f"p{n}.mov"), {**about, "seconds": 1.0})[0])
    assert len(heads) == 1 and None not in heads


# ── a stop in the middle of an encoding, in a process of its own ───────────────────────────────
CHILD = """
import json, sys
sys.path[:0] = json.loads(sys.argv[1])
import test_vimax_join_real as t
real = t.drv.runtime_for
llm = t.Script(("vimax_render_video", {}), "Here is your film.") if len(sys.argv) < 4 else t.Elsewhere(*sys.argv[3:])
t.drv.runtime_for = lambda job, cwd, _llm, *a, **k: real(job, cwd, llm, *a, **k)
sys.exit(t.drv.main([sys.argv[2]]))
"""


class Elsewhere:
    """A turn in which clips are joined in another thread than its own, while it waits for its model."""

    def __init__(self, out, *clips):
        self.out, self.clips = out, list(clips)

    async def complete(self, messages, tools):
        threading.Thread(target=vj.join, args=(self.clips, self.out), daemon=True).start()
        await asyncio.sleep(600)


def encoders(folder: pathlib.Path) -> list[str]:
    """The ffmpegs of this machine that write into `folder`."""
    seen = subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True, text=True, check=True).stdout.splitlines()
    return [x for x in seen if "-preset" in x and str(folder) in x]


@pytest.mark.parametrize("joins", ["a scene from its shots", "a film from its scenes", "in another thread"])
def test_a_stop_in_the_middle_of_an_encoding_leaves_no_encoder_and_no_parts_and_the_conversation(tmp_path, joins):
    ws, tmp, more = tmp_path / "ws", tmp_path / "tmp", []
    ws.mkdir()
    tmp.mkdir()
    # two sizes, so each has to be encoded, and long enough that a stop finds the encoder at work
    long = [pathlib.Path(clip(tmp_path / f"{n}.mp4", size, 20, "noise", 34, n)).read_bytes() for n, size in enumerate(("1280x720", "960x540"))]
    if not joins.startswith("a film"):
        film = planned(ws, 2)
        if joins == "in another thread":
            more = [str(film / "final_video.mp4"), *(str(tmp_path / f"{n}.mp4") for n in range(2))]
        for n in range(2):
            (film / "shots" / str(n) / "video.mp4").write_bytes(long[n])
    else:
        index = SessionIndex(ws)
        film = index.working_dir(index.create(idea="a kerb")["session_id"]) / "idea2video"
        film.mkdir(parents=True, exist_ok=True)
        for name, holds in (("story.txt", "A kerb."), ("characters.json", "[]"), ("character_portraits_registry.json", "{}"),
                            ("script.json", json.dumps(["INT. KERB", "EXT. ROAD"]))):
            (film / name).write_text(holds)
        for n in range(2):
            made = scene(film / f"scene_{n}", 1)
            (made / "shots" / "0" / "video.mp4").write_bytes(long[n])
            (made / "final_video.mp4").write_bytes(long[n])
    job = {"cwd": str(ws), "src": SRC, "model": "m", "prompt": "make the film", "media": MEDIA, "timeout_seconds": 600}
    env = {**os.environ, "TMPDIR": str(tmp), "VIMAX_LLM_API_KEY": "placeholder", "VIMAX_LLM_BASE_URL": "http://127.0.0.1:9/v1"}
    here = pathlib.Path(__file__).resolve().parent
    child = subprocess.Popen([sys.executable, "-c", CHILD, json.dumps([str(here), str(here.parent)]), json.dumps(job), *more], env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        until = time.monotonic() + 60
        while not encoders(tmp) and child.poll() is None and time.monotonic() < until:
            time.sleep(0.05)
        assert encoders(tmp) and [p.name.startswith("hr-film-") for p in tmp.iterdir() if p.is_dir()] == [True]
        began = time.monotonic()
        child.send_signal(signal.SIGTERM)
        out, err = child.communicate(timeout=20)
    finally:
        child.kill()
    assert time.monotonic() - began < 5, "well inside what the runner gives a turn to end"
    assert encoders(tmp) == [] and [p.name for p in tmp.iterdir() if p.name.startswith("hr-film-")] == []
    events = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
    assert (events[-1]["type"], events[-1]["subtype"], events[-1]["reason"]) == ("result", "incomplete", "cancelled"), err[-500:]
    kept = json.loads((ws / ".harness" / "vimax" / events[-1]["session_id"] / "history.json").read_text())
    assert kept == [{"role": "user", "content": "make the film"}, {"role": "assistant", "content": drv.STOPPED_NOTE}]
    assert not (film / "final_video.mp4").exists() and len(list(film.rglob("video.mp4"))) == 2
