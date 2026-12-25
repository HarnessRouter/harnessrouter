"""A film's files are never held whole in the gateway's memory, and every ffmpeg it starts is bounded.

An export read every shot whole into memory, ran one ffmpeg that chose its threads from the machine's CPUs, then read the
film whole and checked it on the event loop: in a small container that was enough memory to have the container killed.

What these pin:
  - every ffmpeg the gateway starts runs with its threads held to the container's CPU quota (-threads before each input
    and the output, -filter_threads / -filter_complex_threads), read from the cgroup (2 when none is stated), and under
    an address-space cap (RLIMIT_AS, set by a preexec_fn), as every ffprobe does;
  - an export's inputs, and a clip a frame is read from, stream from the store to disk a chunk at a time, never whole;
  - the finished film is stored from its file, streamed, never read whole;
  - the check of a landed file (ffprobe) runs off the event loop;
  - an ffmpeg stopped by the cap fails the export with one clear sentence, and nothing is charged;
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import resource
import signal
import subprocess
import threading
import time
import tracemalloc

import pytest

import app
import backing
import media_plane

SID = "hsess" + "ef56" * 8
MB = 1024 * 1024
MP4_HEAD = b"\x00\x00\x00\x18ftypmp42"
TOO_LARGE = "This film is too large to assemble in one go; use fewer or shorter shots."
MED = "med_" + "a" * 16


@pytest.fixture(autouse=True)
def _fresh_threads():
    """ffmpeg_threads is read once a process; each test reads it fresh."""
    clear = getattr(getattr(media_plane, "ffmpeg_threads", None), "cache_clear", None)
    if clear:
        clear()
    yield
    if clear:
        clear()


@pytest.fixture
def charged(monkeypatch):
    """Every usage report recorded."""
    seen: list = []
    monkeypatch.setattr(app, "_report_usage", lambda *a, **k: seen.append((a, k)))
    return seen


def _fake_ff(monkeypatch, *, ffmpeg_rc: int = 0, ffmpeg_err: bytes = b"", seconds: float = 2.0) -> list:
    """subprocess.run as ffmpeg and ffprobe answer it: ffprobe reads `seconds` of 320x240 video, ffmpeg writes its output
    (the last argument) or ends with `ffmpeg_rc` and `ffmpeg_err`. Every call is recorded with its keywords."""
    calls: list = []

    def run(cmd, *a, **kw):
        calls.append((list(cmd), kw))
        if os.path.basename(cmd[0]) == "ffprobe":
            doc = {"format": {"duration": str(seconds)},
                   "streams": [{"codec_type": "video", "width": 320, "height": 240}]}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(doc).encode(), b"")
        if ffmpeg_rc == 0:
            with open(cmd[-1], "wb") as f:
                f.write(MP4_HEAD + b"\x00" * 64)
        return subprocess.CompletedProcess(cmd, ffmpeg_rc, b"", ffmpeg_err)
    monkeypatch.setattr(media_plane.subprocess, "run", run)
    monkeypatch.setattr(media_plane, "off_network", list)       # its own tests: test_converters_off_network.py
    monkeypatch.setattr(media_plane, "have_ffmpeg", lambda: True)
    return calls


class _Store:
    """This instance's own file store in a folder of the test's: what is in it, and a digest of any object."""

    def __init__(self, monkeypatch, root, objects: dict[str, bytes]):
        self.blob = backing.FileBlobStore(root)
        for key, data in objects.items():
            assert asyncio.run(self.blob.put(app.BLOB_KB, key, data))
        monkeypatch.setattr(app.BACKING, "blob", self.blob)

    def sha(self, key: str) -> str:
        return _sha_file(str(self.blob._p(app.BLOB_KB, key)))


def _export_job() -> dict:
    return {"id": "mjob_" + "1" * 16, "org": "org.a", "harness": "h1", "session": SID, "entry": "mcp.media",
            "capability": "export", "params": {}, "status": "running", "model": "", "usd": 0.0, "element_id": ""}


def _export_world(monkeypatch, film_bytes: int = 1024) -> dict:
    """An export's surroundings: each media record says mp4, jobs are saved nowhere, the landed film swaps no
    placeholder; the cut (assemble) records each input's size on disk and writes a `film_bytes` film."""
    seen: dict = {"inputs": {}}

    async def meta(sid, med):
        return {"ext": "mp4", "mime": "video/mp4"}

    async def nothing(*a, **k):
        return None

    def assemble(shots, audio, *, fps, resolution, out_path, overlays=None, on_progress=None):
        for s in shots:
            seen["inputs"][os.path.basename(s["path"])] = _sha_file(s["path"])
        with open(out_path, "wb") as f:                  # written 64 KiB at a time, as ffmpeg writes it
            f.write(MP4_HEAD)
            left = film_bytes - len(MP4_HEAD)
            while left > 0:
                f.write(b"\x01" * min(64 * 1024, left))
                left -= 64 * 1024
        return {"seconds": 1.0, "width": 320, "height": 240, "bytes": film_bytes}
    monkeypatch.setattr(app, "_media_meta", meta)
    monkeypatch.setattr(app, "_media_job_save", nothing)
    monkeypatch.setattr(app, "_media_element_ready", nothing)
    monkeypatch.setattr(media_plane, "assemble", assemble)
    monkeypatch.setattr(media_plane, "probe_file",
                        lambda p: {"seconds": 1.0, "width": 320, "height": 240, "has_audio": False})
    return seen


def _sha_file(path: str) -> str:
    """A file's digest, read 64 KiB at a time: the test's own reads must not be what holds the file whole."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while piece := f.read(64 * 1024):
            h.update(piece)
    return h.hexdigest()


def _traced(coro_fn):
    """(result, the peak of Python memory held at once while `coro_fn()` ran)."""
    async def go():
        tracemalloc.start()
        try:
            out = await coro_fn()
            return out, tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    return asyncio.run(go())


# ── 1. every ffmpeg bounded ─────────────────────────────────────────────────────────────────────────────────────────────
def test_every_ffmpeg_runs_with_threads_from_the_cpu_quota_under_an_address_space_cap(monkeypatch, tmp_path):
    cpu_max = tmp_path / "cpu.max"
    cpu_max.write_text("300000 100000\n")                      # a 3-CPU container on a 64-CPU host
    monkeypatch.setattr(media_plane, "_CGROUP_CPU_MAX", str(cpu_max), raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: 64)
    monkeypatch.delenv("HR_MEDIA_FFMPEG_THREADS", raising=False)
    monkeypatch.setattr(media_plane, "FFMPEG_MAX_BYTES", 1536 * MB, raising=False)
    calls = _fake_ff(monkeypatch)
    a, b, s = tmp_path / "a.mp4", tmp_path / "b.mp4", tmp_path / "s.wav"
    for p in (a, b, s):
        p.write_bytes(MP4_HEAD)
    media_plane.assemble([{"path": str(a), "in_s": 0.0, "out_s": 1.0}, {"path": str(b), "in_s": 0.0, "out_s": 1.0}],
                         [{"path": str(s), "start_s": 0.0, "gain_db": 0.0}], fps=24, resolution="320x240",
                         out_path=str(tmp_path / "film.mp4"))
    media_plane.grab_frame(str(a))

    ff = [(c, kw) for c, kw in calls if os.path.basename(c[0]) == "ffmpeg"]
    probes = [(c, kw) for c, kw in calls if os.path.basename(c[0]) == "ffprobe"]
    assert len(ff) == 2 and probes, [c for c, _ in calls]
    for cmd, _kw in ff:
        inputs = [i for i, arg in enumerate(cmd) if arg == "-i"]
        assert inputs, cmd
        for i in inputs:
            assert cmd[i - 2:i] == ["-threads", "3"], f"input {cmd[i + 1]} is decoded with unbounded threads: {cmd}"
        assert cmd[-3:-1] == ["-threads", "3"], f"the encoder's threads are unbounded: {cmd}"
        assert cmd[cmd.index("-filter_threads") + 1] == "3", cmd
        assert cmd[cmd.index("-filter_complex_threads") + 1] == "3", cmd
    assert ff[0][0].count("-i") == 3, "the export's three inputs (two shots and a sound) are each bounded"
    for cmd, kw in ff + probes:
        cap = kw.get("preexec_fn")
        assert cap is not None, f"{cmd[0]} runs with no memory cap"
        assert (kw.get("env") or {}).get("MALLOC_ARENA_MAX") == "2", cmd[0]
        seen: list = []
        monkeypatch.setattr(resource, "setrlimit", lambda which, lim: seen.append((which, lim)))
        cap()                                            # run here, with setrlimit recorded: what the child would do
        assert seen == [(resource.RLIMIT_AS, (1536 * MB, 1536 * MB))], seen


def test_ffmpeg_is_given_none_of_the_gateways_keys_or_settings(monkeypatch, tmp_path):
    for name in ("HR_SECRET_KEY", "HR_AUTH_PASSWORD", "AI_GATEWAY_API_KEY", "DATABASE_URL"):
        monkeypatch.setenv(name, "a-secret")
    monkeypatch.setenv("FONTCONFIG_PATH", "/etc/fonts")
    monkeypatch.setenv("LANG", "C.UTF-8")
    calls = _fake_ff(monkeypatch)
    clip = tmp_path / "a.mp4"
    clip.write_bytes(MP4_HEAD)
    media_plane.grab_frame(str(clip))
    assert {os.path.basename(c[0]) for c, _ in calls} == {"ffmpeg", "ffprobe"}
    for cmd, kw in calls:
        env = kw["env"]
        assert "a-secret" not in env.values() and not [n for n in env if n.startswith("HR_")], cmd[0]
        assert env["PATH"] == os.environ["PATH"] and env["LANG"] == "C.UTF-8"
        assert env["FONTCONFIG_PATH"] == "/etc/fonts", "a title finds its fonts"


@pytest.mark.parametrize("raw,want,said", [
    (None, 0, 0), ("", 0, 0), ("  ", 0, 0), ("0", 0, 0), ("2147483648", 2147483648, 0), (" 2147483648 ", 2147483648, 0),
    ("2GB", 0, 1), ("2e9", 0, 1), ("-1", 0, 1), ("\u0662", 0, 1)])
def test_a_memory_cap_left_empty_or_unreadable_is_no_cap_and_the_gateway_starts(monkeypatch, capsys, raw, want, said):
    """A compose file's ${HR_MEDIA_FFMPEG_MAX_BYTES:-} sets it to nothing, and it is read as the module loads."""
    monkeypatch.delenv("HR_MEDIA_FFMPEG_MAX_BYTES", raising=False)
    if raw is not None:
        monkeypatch.setenv("HR_MEDIA_FFMPEG_MAX_BYTES", raw)
    assert media_plane.ffmpeg_max_bytes() == want
    assert capsys.readouterr().out.count("HR_MEDIA_FFMPEG_MAX_BYTES") == said


@pytest.mark.parametrize("cpu_max,want", [("200000 100000", 2), ("150000 100000", 2), ("400000 100000", 4),
                                          ("50000 100000", 1), ("max 100000", 2), (None, 2)])
def test_the_thread_count_is_the_containers_cpu_quota_and_two_when_none_is_stated(tmp_path, cpu_max, want):
    f = tmp_path / "cpu.max"
    if cpu_max is not None:
        f.write_text(cpu_max + "\n")
    none = (str(tmp_path / "no-quota"), str(tmp_path / "no-period"))
    assert media_plane.cpu_quota(str(f), none) == want


def test_a_cgroup_v1_quota_is_read_when_there_is_no_cpu_max(tmp_path):
    (tmp_path / "q").write_text("600000\n")
    (tmp_path / "p").write_text("100000\n")
    assert media_plane.cpu_quota(str(tmp_path / "absent"), (str(tmp_path / "q"), str(tmp_path / "p"))) == 6


# ── 1b. a film stopped by the cap: one clear sentence, nothing charged ──────────────────────────────────────────────────
@pytest.mark.parametrize("rc,err", [
    (1, b"[libx264 @ 0x55d0] malloc of size 3110400 failed\nError while filtering: Cannot allocate memory\n"),
    (-int(signal.SIGSEGV), b""),
    (-int(signal.SIGKILL), b""),
])
def test_an_ffmpeg_stopped_by_the_memory_cap_fails_the_export_clearly_and_charges_nothing(monkeypatch, charged, rc, err):
    asyncio.run(app._blob_put(app._media_blob(SID, MED, "mp4"), MP4_HEAD + b"\x00" * 1024, kb=app.BLOB_KB))

    async def meta(sid, med):
        return {"ext": "mp4", "mime": "video/mp4"}

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(app, "_media_meta", meta)
    monkeypatch.setattr(app, "_media_job_save", nothing)
    plan = [{"media_id": MED, "in_s": 0.0, "out_s": 1.0, "still": False}]

    _fake_ff(monkeypatch, ffmpeg_rc=rc, ffmpeg_err=err)
    job = _export_job()
    asyncio.run(app._media_export_run(job, plan, [], [], 24, "320x240"))
    assert job["status"] == "failed" and job["error"] == TOO_LARGE, job.get("error")
    assert not job.get("media_id") and float(job.get("usd") or 0.0) == 0.0
    assert charged == [], "nothing was charged"

    # an ordinary failure still says what ffmpeg said, and is not taken for the cap
    _fake_ff(monkeypatch, ffmpeg_rc=1, ffmpeg_err=b"shot0.mp4: Invalid data found when processing input\n")
    other = _export_job()
    asyncio.run(app._media_export_run(other, plan, [], [], 24, "320x240"))
    assert other["status"] == "failed" and other["error"].startswith("The assembly failed"), other.get("error")
    assert "Invalid data found" in other["error"]


# ── 2. stream, don't hold ───────────────────────────────────────────────────────────────────────────────────────────────
def test_an_exports_inputs_stream_from_the_store_to_disk_never_read_whole(monkeypatch, tmp_path):
    shot = MP4_HEAD + bytes(range(256)) * (64 * 1024)                    # 16 MiB
    _Store(monkeypatch, tmp_path, {app._media_blob(SID, MED, "mp4"): shot})
    seen = _export_world(monkeypatch)
    job = _export_job()
    plan = [{"media_id": MED, "in_s": 0.0, "out_s": 1.0, "still": False}]

    async def run():
        await app._media_export_run(job, plan, [], [], 24, "320x240")
    _, peak = _traced(run)
    assert job["status"] == "succeeded", job.get("error")
    assert seen["inputs"] == {"shot0.mp4": hashlib.sha256(shot).hexdigest()}, "the shot on disk is the whole object"
    assert peak < 4 * MB, f"{peak} bytes were held at once for a {len(shot)}-byte shot: it was read whole"


def test_the_film_is_stored_from_its_file_streamed_never_read_whole(monkeypatch, tmp_path):
    film_bytes = 8 * MB
    store = _Store(monkeypatch, tmp_path, {app._media_blob(SID, MED, "mp4"): MP4_HEAD + b"\x00" * 1024})
    _export_world(monkeypatch, film_bytes=film_bytes)
    job = _export_job()
    plan = [{"media_id": MED, "in_s": 0.0, "out_s": 1.0, "still": False}]
    landed: list = []
    real_land = app._media_job_land

    async def land(job, *a, **kw):
        landed.append((a, kw))
        return await real_land(job, *a, **kw)
    monkeypatch.setattr(app, "_media_job_land", land)

    async def run():
        await app._media_export_run(job, plan, [], [], 24, "320x240")
    _, peak = _traced(run)
    assert job["status"] == "succeeded", job.get("error")
    assert len(landed) == 1 and not landed[0][0] and str(landed[0][1].get("path") or "").endswith("film.mp4"), \
        f"the film was handed over as bytes, not as its file: {[(len(a), sorted(k)) for a, k in landed]}"
    want = hashlib.sha256(MP4_HEAD + b"\x01" * (film_bytes - len(MP4_HEAD))).hexdigest()
    assert store.sha(app._media_blob(SID, job["media_id"], "mp4")) == want
    assert peak < 4 * MB, f"{peak} bytes were held at once for a {film_bytes}-byte film: it was read whole"


def test_a_frame_read_streams_the_clip_to_disk_never_whole(monkeypatch, charged, tmp_path):
    clip = MP4_HEAD + bytes(range(256)) * (64 * 1024)                    # 16 MiB
    _Store(monkeypatch, tmp_path, {app._media_blob(SID, MED, "mp4"): clip})
    on_disk: list = []

    async def meta(sid, med):
        return {"ext": "mp4", "mime": "video/mp4"}

    def grab_frame(path, seconds=None):
        on_disk.append(_sha_file(path))
        return b"\xff\xd8\xff\xe0frame"
    monkeypatch.setattr(app, "_media_meta", meta)
    monkeypatch.setattr(media_plane, "grab_frame", grab_frame)

    async def run():
        return await app._media_resolve_input_image(SID, MED)
    (med, _b64, mime), peak = _traced(run)
    assert (med, mime) == (MED, "image/jpeg")
    assert on_disk == [hashlib.sha256(clip).hexdigest()], "the frame was read from the whole clip on disk"
    assert peak < 4 * MB, f"{peak} bytes were held at once for a {len(clip)}-byte clip: it was read whole"
    assert charged == []


def test_the_check_of_a_landed_file_runs_off_the_event_loop(monkeypatch):
    threads: list = []

    def probe_file(path):
        threads.append(threading.get_ident())
        time.sleep(0.3)                                  # ffprobe on a large file takes a while
        return {"seconds": 1.0, "width": 320, "height": 240, "has_audio": False}
    monkeypatch.setattr(media_plane, "probe_file", probe_file)

    async def go():
        ticks = {"n": 0}

        async def heartbeat():
            while True:
                ticks["n"] += 1
                await asyncio.sleep(0.01)
        hb = asyncio.create_task(heartbeat())
        await asyncio.sleep(0.05)
        before = ticks["n"]
        rec = await app._media_store(SID, "video", MP4_HEAD + b"\x00" * 1024, {})
        gained = ticks["n"] - before
        hb.cancel()
        return threading.get_ident(), gained, rec
    loop_thread, gained, rec = asyncio.run(go())
    assert rec["kind"] == "video" and rec["seconds"] == 1.0
    assert threads and loop_thread not in threads, "ffprobe ran on the event loop's own thread"
    assert gained >= 10, f"the event loop ticked {gained} times in the 0.3 s the check ran: it was blocked"


# ── the store's streamed read and write ─────────────────────────────────────────────────────────────────────────────────
def test_the_file_store_answers_a_missing_object_and_an_empty_file_as_get_and_put_do(monkeypatch, tmp_path):
    store = _Store(monkeypatch, tmp_path / "store", {"media/a.mp4": b"clip"})
    out, empty = tmp_path / "out.mp4", tmp_path / "empty"
    empty.write_bytes(b"")
    assert asyncio.run(app._blob_to_file("media/a.mp4", str(out))) == 4 and out.read_bytes() == b"clip"
    assert asyncio.run(app._blob_to_file("media/none.mp4", str(tmp_path / "x"))) == 0
    assert asyncio.run(app._blob_to_file("../../etc/passwd", str(tmp_path / "y"))) == 0, "never outside the store"
    assert asyncio.run(app._blob_put_file("media/b.mp4", str(out))) and asyncio.run(app._blob_get("media/b.mp4")) == b"clip"
    assert asyncio.run(app._blob_put_file("media/c.mp4", str(empty))) is False
    assert asyncio.run(app._blob_put_file("media/c.mp4", str(tmp_path / "no such file"))) is False
    assert [p.name for p in (tmp_path / "store").rglob("*.tmp")] == [], "no half-written file is left"
    assert store.sha("media/b.mp4") == hashlib.sha256(b"clip").hexdigest()


def test_a_copy_that_fails_leaves_nothing_on_the_disk_and_the_stored_file_as_it_was(monkeypatch, tmp_path):
    store = backing.FileBlobStore(str(tmp_path / "blobs"))
    film = tmp_path / "film.mp4"
    film.write_bytes(MP4_HEAD + b"1" * 100)
    assert asyncio.run(store.put_file("kb", "media/film.mp4", str(film))) is True
    before = film.read_bytes()

    def full(src, dst, **_k):
        with open(dst, "wb") as f:
            f.write(b"half a film")
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(backing.shutil, "copyfile", full)
    film.write_bytes(MP4_HEAD + b"2" * 200)
    assert asyncio.run(store.put_file("kb", "media/film.mp4", str(film))) is False
    left = [p for p in (tmp_path / "blobs").rglob("*") if p.is_file()]
    assert len(left) == 1 and left[0].read_bytes() == before, left


def test_a_store_with_no_streamed_read_or_write_is_read_and_written_whole(monkeypatch, tmp_path):
    kept: dict = {"a": b"clip"}

    class Plain:
        async def get(self, kb, file_id):
            return kept.get(file_id)

        async def put(self, kb, file_id, data):
            kept[file_id] = data
            return True
    monkeypatch.setattr(app.BACKING, "blob", Plain())
    out = tmp_path / "out"
    assert asyncio.run(app._blob_to_file("a", str(out))) == 4 and out.read_bytes() == b"clip"
    assert asyncio.run(app._blob_to_file("none", str(out))) == 0
    assert asyncio.run(app._blob_put_file("b", str(out))) and kept["b"] == b"clip"
