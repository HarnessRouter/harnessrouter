"""The conversion helper (conversion_helper.py), with what needs root and Linux replaced: the same process does both halves
over a real socket, and a job is a small program of the test's. What needs two users is in test_conversion_helper_users.py.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import pathlib
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

import pytest

import app as gw
import conversion_helper as ch
import media_plane

UID = os.getuid()


class Here(ch.Helper):
    """The helper with one user, this one: `processes` counts what the job started, by its process group."""
    group = 0

    def as_user(self, uid, limits=None): return []
    def give(self, fd, uid): pass
    def quietly(self, uid, *argv): return 0

    def processes(self, uid):
        if not self.group:
            return 0, 0
        if os.path.isdir("/proc/self"):                                # the image has no ps
            mine = []
            for p in filter(str.isdigit, os.listdir("/proc")):
                with contextlib.suppress(OSError):
                    of = pathlib.Path(f"/proc/{p}/stat").read_text().rsplit(")", 1)[1].split()
                    if int(of[2]) == self.group and of[0] != "Z":
                        mine.append(int(of[21]) * os.sysconf("SC_PAGE_SIZE"))
            return len(mine), sum(mine)
        out = subprocess.run(["ps", "-axo", "pgid=,stat=,rss="], capture_output=True, text=True, check=True).stdout
        rows = [r.split() for r in out.splitlines()]
        mine = [int(kb) for pg, st, kb in rows if int(pg) == self.group and not st.startswith("Z")]
        return len(mine), sum(mine) * 1024

    def end_all(self, uid):
        for _ in range(50):
            if not self.processes(uid)[0]:
                return True
            try:
                os.killpg(self.group, signal.SIGKILL)
            except OSError:
                pass
            time.sleep(0.05)
        return False

    def plain(self, at, uid, name, limit): return ch.Helper.plain(at, UID, name, limit)


@pytest.fixture
def helper(monkeypatch):
    """A running helper, asked as the gateway asks it. `job(code)`: the program a job runs."""
    d = tempfile.mkdtemp(prefix="hc", dir="/tmp")                      # a socket's path has to be short
    h = Here(UID, os.getgid(), f"{d}/s/ask", f"{d}/w", [18001])
    peers = {"asks": UID, "answers": 0}
    here = threading.get_ident()
    monkeypatch.setattr(ch, "peer_uid", lambda s: peers["answers"] if threading.get_ident() == here else peers["asks"])
    monkeypatch.setattr(Here, "filter_holds", lambda self: False)
    monkeypatch.setattr(ch, "SOCKET", h.sock)
    real = subprocess.Popen

    def popen(*a, **kw):
        p = real(*a, **kw)
        if kw.get("start_new_session"):
            h.group = p.pid
        return p
    monkeypatch.setattr(ch.subprocess, "Popen", popen)
    s = h.prepare()
    threading.Thread(target=h.serve, args=(s,), daemon=True).start()

    def job(code: str) -> None:
        pathlib.Path(d, "job.py").write_text("import json,os,subprocess,sys,time\nos.chdir(sys.argv[1])\n"
                                             "def say(d): open('said.json','w').write(json.dumps(d))\n" + code)
        monkeypatch.setattr(ch, "JOB", f"{d}/job.py")
    h.job, h.peers, h.dir = job, peers, pathlib.Path(d)
    yield h
    s.close()
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def image(monkeypatch, tmp_path):
    (tmp_path / "there").write_text("")
    monkeypatch.setattr(media_plane, "_IMAGE", tmp_path / "there")


@pytest.fixture
def clip(tmp_path):
    p = tmp_path / "shot0.mp4"
    p.write_bytes(b"a clip")
    return str(p)


# ── what may be asked ─────────────────────────────────────────────────────────────────────────────────────────────────
SHOT = {"file": 0, "in_s": 0, "out_s": 1.5, "still": False}
FILM = {"fps": 24, "resolution": "320x240", "shots": [SHOT], "audio": [], "overlays": []}


def _req(job="film", files=("mp4",), params=FILM):
    return {"job": job, "files": list(files), "params": params}


def test_the_four_jobs_are_taken():
    assert set(ch.JOBS) == set(ch.PARAMS) == {"office_pdf", "measure", "frame", "film"}
    assert ch.checked_request(_req())[2] == FILM
    assert ch.checked_request(_req("frame", params={"seconds": 1.25}))[2] == {"seconds": 1.25}
    for job in ("office_pdf", "measure"):
        assert ch.checked_request(_req(job, params={})) == (job, ["mp4"], {})


@pytest.mark.parametrize("bad", [
    [], None, {}, {**_req(), "argv": ["sh"]}, _req("shell"), _req(["film"]), _req(files=()), _req(files=("../x",)), _req(files=("mp4\n",)),
    _req(files=("MP4",)), _req("measure", ("mp4", "mp4"), {}), _req("measure", params={"path": "/etc/passwd"}), _req(params={**FILM, "out": "x"}),
    _req(params={**FILM, "resolution": "320x240,movie=/etc/passwd"}), _req(params={**FILM, "resolution": "320x240\n"}),
    _req(params={**FILM, "fps": True}), _req(params={**FILM, "fps": "24"}), _req(params={**FILM, "fps": float("nan")}),
    _req(params={**FILM, "shots": [{**SHOT, "file": 1}]}), _req(params={**FILM, "shots": [{**SHOT, "file": -1}]}),
    _req(params={**FILM, "shots": [{**SHOT, "path": "/x"}]}), _req(params={**FILM, "shots": [{**SHOT, "in_s": float("inf")}]}),
    _req(params={**FILM, "shots": [SHOT] * 513}), _req(params={**FILM, "overlays": [{"file": 0, "pos": "tl:x=1"}]}),
    _req(params={**FILM, "overlays": [{"text": "a\0b"}]}), _req("frame", params={"seconds": "1"}),
], ids=lambda b: None)
def test_anything_else_is_not(bad):
    with pytest.raises(ch.NotAsked):
        ch.checked_request(bad)


# ── one job, over the socket ──────────────────────────────────────────────────────────────────────────────────────────
def test_a_job_gets_copies_and_its_result_comes_back(helper, clip, tmp_path):
    helper.job("a=json.load(open('job.json'));open('frame.jpg','wb').write(open(a['files'][0],'rb').read()+b' seen');"
               "say({'info':{'seconds':a['params']['seconds'],'other':1,'width':'x'}})")
    out = tmp_path / "out"
    assert ch.ask("frame", [clip], {"seconds": 2.5}, str(out)) == {"seconds": 2.5}
    assert out.read_bytes() == b"a clip seen" and pathlib.Path(clip).read_bytes() == b"a clip"
    assert os.listdir(helper.work) == []                               # its folder is gone


def test_only_the_gateways_user_is_served(helper, clip):
    helper.job("say({'info':{'seconds':1}})")
    helper.peers["asks"] = UID + 1
    with pytest.raises(ch.NotRunning):
        ch.ask("measure", [clip], {})
    helper.peers["asks"] = UID
    assert ch.ask("measure", [clip], {}) == {"seconds": 1}


def test_only_root_is_believed_and_nothing_is_sent_to_another(helper, clip, monkeypatch):
    helper.job("say({'info':{'seconds':1}})")
    sent = []
    monkeypatch.setattr(ch, "send", lambda *a: sent.append(a))
    helper.peers["answers"] = UID or 501
    with pytest.raises(ch.NotRunning):
        ch.ask("measure", [clip], {})
    assert sent == []


@pytest.mark.parametrize("code", [
    "os.symlink('/etc/hosts','frame.jpg');say({})", "open('x','w').write('x');os.symlink('x','frame.jpg');say({})", "os.mkdir('frame.jpg');say({})", "os.mkfifo('frame.jpg');say({})", "say({})",
    "open('x','w').write('x');os.link('x','frame.jpg');say({})", "open('frame.jpg','w').write('x')",
    "open('frame.jpg','w').write('x');os.symlink('/etc/hosts','said.json')", "open('frame.jpg','w').write('x');open('said.json','w').write('['*200000)",
    "open('frame.jpg','w').write('x');say([1])", "open('frame.jpg','w').write('x');say({});sys.exit(3)",
], ids=["link", "link to its own", "folder", "pipe", "none", "second name", "said nothing", "said through a link", "said nonsense", "said a list", "failed"])
def test_only_a_plain_file_of_its_own_is_a_result(helper, clip, tmp_path, code):
    helper.job(code)
    with pytest.raises(ch.NotDone) as e:
        ch.ask("frame", [clip], {}, str(tmp_path / "out"))
    assert e.value.why == "failed" and not (tmp_path / "out").exists()


def test_what_a_job_left_running_is_ended_before_its_result_is_taken(helper, clip, tmp_path):
    helper.job("open('frame.jpg','w').write('first');say({});"
               "subprocess.Popen([sys.executable,'-c','import time\\nwhile 1:\\n open(\"frame.jpg\",\"w\").write(\"later\");time.sleep(.01)'])")
    seen, real = [], ch.Helper.plain
    helper.plain = lambda at, uid, name, limit: (seen.append(helper.processes(uid)[0]), real(at, UID, name, limit))[1]
    ch.ask("frame", [clip], {}, str(tmp_path / "out"))
    assert seen == [0, 0] and helper.processes(18001)[0] == 0


def test_a_job_that_takes_too_long_is_ended(helper, clip, monkeypatch):
    monkeypatch.setitem(ch.JOBS, "measure", {**ch.JOBS["measure"], "seconds": 1})
    helper.job("time.sleep(60)")
    began = time.monotonic()
    with pytest.raises(ch.NotDone) as e:
        ch.ask("measure", [clip], {})
    assert e.value.why == "too_long" and time.monotonic() - began < 20 and helper.processes(18001)[0] == 0


def test_a_job_that_uses_too_much_memory_is_ended_where_a_limit_is_set(helper, clip, monkeypatch):
    monkeypatch.setitem(ch.JOBS, "measure", {**ch.JOBS["measure"], "memory": 100 << 20})
    helper.job("x=b'1'*(300<<20);time.sleep(60)")
    with pytest.raises(ch.NotDone) as e:
        ch.ask("measure", [clip], {})
    assert e.value.why == "too_much_memory"


@pytest.mark.parametrize("code", [
    "[open(f'part{i}','wb').write(b'1'*(1<<20)) for i in range(4)]", "os.makedirs('a/b');[open(f'a/b/{i}','wb').write(b'1'*(1<<20)) for i in range(4)]",
    "[open(f'n{i}','w').close() for i in range(900)]", "os.makedirs('/'.join('d'*40))"], ids=["files", "files below", "many names", "too deep"])
def test_a_job_that_fills_its_folder_is_ended(helper, clip, monkeypatch, code):
    monkeypatch.setitem(ch.JOBS, "measure", {**ch.JOBS["measure"], "folder": 3 << 20, "seconds": 20})
    monkeypatch.setattr(ch, "NAMES", 500)
    helper.job(code + "\nsay({'info':{'seconds':1}});time.sleep(60)")
    with pytest.raises(ch.NotDone) as e:
        ch.ask("measure", [clip], {})
    assert e.value.why == "too_large" and helper.processes(18001)[0] == 0 and os.listdir(helper.work) == []


def test_what_it_was_given_does_not_count_and_no_link_is_followed(helper, clip, monkeypatch, capfd):
    monkeypatch.setitem(ch.JOBS, "measure", {**ch.JOBS["measure"], "folder": 3 << 20})
    pathlib.Path(clip).write_bytes(b"1" * (5 << 20))
    helper.job(f"os.symlink('/','all');os.symlink({clip!r},'large');os.mkdir('d');open('d/x','wb').write(b'1'*(2<<20));time.sleep(1);say({{'info':{{'seconds':1}}}})")
    assert ch.ask("measure", [clip], {}) == {"seconds": 1}
    assert re.search(r"measure: \S+s, up to \d+ MB, up to 2 MB on disk in \d files, done", capfd.readouterr().out)


def test_names_below_count_as_well(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    for i in range(5):
        (tmp_path / "a" / "b" / str(i)).write_text("1234")
    at = os.open(tmp_path, os.O_RDONLY)
    try:
        size, names = ch.held(at)
        assert names == 7 and size >= 20 and ch.held(at) == (size, names) and ch.held(at, names=3)[1] == 4
    finally:
        os.close(at)


def test_every_job_has_room_for_its_result():
    assert all(j["folder"] > j["file"] for j in ch.JOBS.values())


def test_a_memory_limit_is_well_over_what_the_job_was_measured_to_use_and_a_film_has_none():
    measured = {"office_pdf": 322, "measure": 16, "frame": 4 * 76}                       # MB; a frame's for 4K
    assert {k for k, j in ch.JOBS.items() if j["memory"]} == set(measured)               # a film's need grows with its shots
    assert all(ch.JOBS[k]["memory"] > 3 * (mb << 20) for k, mb in measured.items())


@pytest.mark.parametrize("owner, is_", [(None, 100), ("", 100), ("50", 100), ("200", 200), (" 200 ", 200), ("2 GiB", 100), ("-5", 100)])
def test_what_the_owner_lets_one_ffmpeg_take_is_never_cut_short(monkeypatch, owner, is_):
    monkeypatch.delenv("HR_MEDIA_FFMPEG_MAX_BYTES", raising=False)
    if owner is not None:
        monkeypatch.setenv("HR_MEDIA_FFMPEG_MAX_BYTES", owner)
    assert ch._ffmpeg_memory(100) == is_


def test_a_file_that_is_not_plain_or_too_large_is_not_taken(helper, clip, tmp_path, monkeypatch):
    helper.job("say({'info':{'seconds':1}})")
    r, w = os.pipe()
    try:
        monkeypatch.setattr(ch.os, "open", lambda p, *a, _o=os.open, **k: os.dup(r) if p == "a pipe" else _o(p, *a, **k))
        with pytest.raises(ch.NotDone) as e:
            ch.ask("measure", ["a pipe"], {})
        assert e.value.why == "refused"
    finally:
        os.close(r), os.close(w)
    monkeypatch.setattr(ch, "INPUT_MAX", 3)
    with pytest.raises(ch.NotDone) as e:
        ch.ask("measure", [clip], {})
    assert e.value.why == "refused"


def test_when_every_user_is_busy_a_job_waits(helper, clip):
    helper.job("time.sleep(.6);say({'info':{'seconds':time.time()}})")
    said = []
    ts = [threading.Thread(target=lambda: said.append(helper.convert("measure", ["mp4"], {}, [os.open(clip, os.O_RDONLY)])[0])) for _ in range(2)]
    [t.start() for t in ts], [t.join(30) for t in ts]
    a, b = sorted(x["info"]["seconds"] for x in said)
    assert b - a > 0.5


def test_a_user_that_cannot_be_cleaned_is_not_used_again(helper, clip, monkeypatch):
    helper.job("say({'info':{'seconds':1}})")
    ended = []
    monkeypatch.setattr(ch.os, "_exit", lambda n: ended.append(n))
    helper.clean = lambda uid: False
    helper.left = 2
    ch.ask("measure", [clip], {})
    assert helper.free.empty() and helper.left == 1 and ended == []
    shutil.rmtree(helper.work)
    os.mkdir(helper.work)
    helper.free.put(18001)
    ch.ask("measure", [clip], {})
    assert ended == [1]                                                # none left: started again, it cleans them all


# ── the network block, on top of the user ─────────────────────────────────────────────────────────────────────────────
def _answers(monkeypatch, *answers):
    left = list(answers)

    def run(*_a, **_k):
        a = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(a, Exception):
            raise a
        return subprocess.CompletedProcess([], a[0], b"", a[1])
    monkeypatch.setattr(ch.subprocess, "run", run)


@pytest.mark.parametrize("answers,holds", [
    ([(0, b"")], True), ([(1, b"no_network: the filter could not be installed: Invalid argument")], False), ([(1, b"")], False),
    ([subprocess.TimeoutExpired("x", 1)], True), ([OSError("no process")], True), ([(-9, b"")], True), ([(2, b"can't open file")], True),
    ([(1, b"setpriv: setresuid failed")], True), ([(1, b"Traceback")], True), ([(-9, b""), (1, b"no_network: not here")], False),
], ids=["holds", "not here", "not refused", "late", "not started", "killed", "launcher missing", "no user", "broken", "clear at the second try"])
def test_only_a_clear_no_turns_the_network_block_off(monkeypatch, answers, holds):
    _answers(monkeypatch, *answers)
    assert ch.Helper.filter_holds(ch.Helper(1, 1)) is holds


def test_without_it_one_line_says_so_at_the_start_and_conversions_run(helper, clip, capfd):
    helper.job("say({'info':{'seconds':1}})")
    h = Here(UID, os.getgid(), f"{helper.dir}/s2/ask", f"{helper.dir}/w2", [18001])
    h.prepare().close()
    assert capfd.readouterr().out.count(ch.NO_FILTER_LINE) == 1
    assert ch.ask("measure", [clip], {}) == {"seconds": 1} and ch.ask("measure", [clip], {}) == {"seconds": 1}
    assert ch.NO_FILTER_LINE not in capfd.readouterr().out


def test_where_it_held_and_then_fails_the_conversion_fails(helper, clip, monkeypatch, tmp_path):
    helper.job("open('ran','w');say({'info':{'seconds':1}})")
    helper.filter = True
    launcher = tmp_path / "launcher.py"
    launcher.write_text("import sys; sys.exit(126)")
    monkeypatch.setattr(ch, "LAUNCHER", str(launcher))
    monkeypatch.setattr(Here, "filter_holds", lambda self: pytest.fail("decided once, at the start"))
    with pytest.raises(ch.NotDone) as e:
        ch.ask("measure", [clip], {})
    assert e.value.why == "no_network_block" and helper.filter
    launcher.write_text("import os,sys; os.environ['THROUGH']='1'; os.execv(sys.argv[2], sys.argv[2:])")
    helper.job("say({'info':{'seconds':int(os.environ['THROUGH'])}})")
    assert ch.ask("measure", [clip], {}) == {"seconds": 1}


# ── the gateway's side ────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def through(image, monkeypatch):
    """What the gateway asks, answered by the test."""
    state = {"asked": [], "says": {}, "raises": None}

    def ask(job, paths, params, out=None):
        ch.checked_request({"job": job, "files": [os.path.splitext(p)[1][1:] for p in paths], "params": params})
        state["asked"].append((job, [os.path.basename(p) for p in paths], params))
        if state["raises"]:
            raise state["raises"]
        if out:
            pathlib.Path(out).write_bytes(b"made")
        return dict(state["says"])
    monkeypatch.setattr(ch, "ask", ask)
    monkeypatch.setattr(media_plane, "have_ffmpeg", lambda: True)
    monkeypatch.setattr(gw.office_pdf, "SOFFICE", "/usr/bin/soffice")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("the gateway started a program"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("the gateway started a program"))
    return state


def test_in_the_image_every_conversion_is_asked_of_the_helper(through, clip, tmp_path):
    through["says"] = {"seconds": 2.0, "width": 4, "height": 3, "has_audio": True}
    assert media_plane.probe_file(clip) == through["says"]
    assert media_plane.verify("video", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)["seconds"] == 2.0
    assert media_plane.grab_frame(clip) == b"made" == media_plane.grab_frame(clip, 1)
    assert gw._convert_to_pdf(b"an office file", "docx") == b"made"
    media_plane.assemble([{"path": clip, "in_s": 0, "out_s": 1, "still": False}], [{"path": clip, "start_s": 1, "gain_db": -6}], fps=24,
                         resolution="320x240", out_path=str(tmp_path / "film.mp4"), overlays=[
        {"path": clip, "in_s": 0, "out_s": 1, "still": 0, "start_s": 0, "layer": 2, "pos": "odd", "scale": 0.5, "has_audio": True},
        {"text": "words: %{x}", "in_s": 0, "out_s": 1, "still": True, "start_s": 0, "layer": 1, "pos": "tl", "scale": 1.0}])
    assert [a[0] for a in through["asked"]] == ["measure", "measure", "frame", "frame", "office_pdf", "film"]
    assert through["asked"][2][2] == {} and through["asked"][3][2] == {"seconds": 1.0}
    _, files, film = through["asked"][5]
    assert len(files) == 3 and film == {
        "fps": 24, "resolution": "320x240", "shots": [{"file": 0, "in_s": 0.0, "out_s": 1.0, "still": False}],
        "audio": [{"file": 1, "start_s": 1.0, "gain_db": -6.0}], "overlays": [
            {"file": 2, "in_s": 0.0, "out_s": 1.0, "still": False, "start_s": 0.0, "layer": 2.0, "pos": "center", "scale": 0.5, "has_audio": True},
            {"text": "words: %{x}", "in_s": 0.0, "out_s": 1.0, "still": True, "start_s": 0.0, "layer": 1.0, "pos": "tl", "scale": 1.0}]}


@pytest.mark.parametrize("why,words", [("too_large", media_plane.FILM_TOO_LARGE), ("too_much_memory", media_plane.FILM_TOO_LARGE), ("too_long", "too long"), ("failed", "Shot 1 has no length")])
def test_a_film_that_failed_says_why(through, clip, tmp_path, why, words):
    through["raises"] = ch.NotDone(why, "Shot 1 has no length" if why == "failed" else "")
    with pytest.raises(media_plane.ExportRefused, match=words) as e:
        media_plane.assemble([{"path": clip, "in_s": 0, "out_s": 1}], [], fps=24, resolution="320x240", out_path=str(tmp_path / "f.mp4"))
    assert isinstance(e.value, media_plane.FilmTooLarge) == (why in ("too_large", "too_much_memory"))


def test_a_file_a_converter_cannot_read_is_as_before(through, clip):
    through["raises"] = ch.NotDone("failed")
    assert media_plane.probe_file(clip) == {} and gw._convert_to_pdf(b"x", "docx") is None
    with pytest.raises(media_plane.ExportRefused, match="could not be read"):
        media_plane.grab_frame(clip)


@pytest.mark.parametrize("raises,sentence", [
    (ch.NotRunning("gone"), media_plane.NOT_RUNNING), (ch.NotDone("refused"), media_plane.NOT_RUNNING), (ch.NotDone("no_network_block"), media_plane.NOT_CONVERTED)])
def test_nothing_was_started_is_said_as_such(through, clip, raises, sentence):
    through["raises"] = raises
    for start in (lambda: media_plane.probe_file(clip), lambda: media_plane.grab_frame(clip), lambda: gw._convert_to_pdf(b"x", "docx")):
        with pytest.raises(media_plane.ConversionRefused) as e:
            start()
        assert str(e.value) == sentence


def test_a_document_stopped_at_its_memory_limit_is_said_as_such(through, monkeypatch):
    async def owned(_r, _c): return "org", {}
    async def file_bytes(_c, _f): return b"an office file", "", "plan.docx"
    async def no_blob(_k, kb=None): return None
    for name, v in (("_owned_session", owned), ("_container_file_bytes", file_bytes), ("_blob_get", no_blob)):
        monkeypatch.setattr(gw, name, v)

    def answer(why):
        through["raises"] = ch.NotDone(why)
        with pytest.raises(gw.HTTPException) as e:
            asyncio.run(gw.container_file_pdf("s", "f", request=None))
        return e.value.status_code, e.value.detail
    assert answer("too_much_memory") == (422, "This document needs too much memory to preview.")
    assert answer("too_large") == (502, "This document could not be turned into a preview. Download it to open it.")      # its disk or its files


def test_a_clip_stopped_at_its_memory_limit_is_said_as_such_and_a_picture_is_kept(through, clip):
    through["raises"] = ch.NotDone("too_much_memory")
    with pytest.raises(media_plane.MediaError) as e:
        media_plane.grab_frame(clip)
    assert str(e.value) == "This clip needs too much memory to read a frame from it."
    with pytest.raises(media_plane.MediaError) as e:
        media_plane.verify("video", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
    assert str(e.value) == "This file needs too much memory to be checked."
    assert media_plane.verify("image", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)["width"] == 0


def test_every_kind_with_a_memory_limit_has_its_sentence():
    assert {k for k, j in ch.JOBS.items() if j["memory"]} == set(media_plane.TOO_MUCH_MEMORY)


def test_the_helper_going_away_midway_is_not_running(helper, clip, monkeypatch):
    monkeypatch.setattr(helper, "convert", lambda *a: (_ for _ in ()).throw(RuntimeError("gone")))
    with pytest.raises(ch.NotRunning):
        ch.ask("measure", [clip], {})


def test_the_job_program_is_the_gateways_own_code(tmp_path):
    """The real conversion_job.py: with no converter that can read this, it says so in said.json and ends well."""
    (tmp_path / "in0.mp4").write_bytes(b"not a clip")
    (tmp_path / "job.json").write_text(json.dumps({"job": "film", "files": ["in0.mp4"], "params": {**FILM, "resolution": "320x240", "shots": []}}))
    p = subprocess.run([sys.executable, "-I", ch.JOB, str(tmp_path)], capture_output=True, timeout=60, env={"PATH": os.environ["PATH"]}, check=False)
    said = json.loads((tmp_path / "said.json").read_text())
    assert p.returncode == 0 and said["why"] == "failed" and said["words"]


# ── the start ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_users_given_to_something_else_stop_it(monkeypatch, capfd):
    def main(sessions=20000, environments=60000):
        monkeypatch.setattr(sys, "argv", ["x", "--product-uid", "10001", "--product-gid", "10001", "--sessions-from", str(sessions),
                                          "--environments-from", str(environments)])
        monkeypatch.setattr(ch.os, "geteuid", lambda: 0)
        monkeypatch.setattr(ch.Helper, "quietly", lambda *a: 1)        # stops right after, for another reason
        assert ch.main() == ch.CANT_WORK_HERE
        said = capfd.readouterr().out
        return [n for n in ("HR_SESSION_UID_BASE", "HR_ENV_GID_BASE") if n in said]
    assert main() == main(18009) == main(environments=18009) == []
    assert main(18008) == main(10000) == ["HR_SESSION_UID_BASE"] and main(environments=18008) == ["HR_ENV_GID_BASE"]


def test_its_users_are_nobody_elses():
    """The ranges as the image has them: the gateway's user, the installs', the sessions' and the environments'."""
    root = pathlib.Path(ch.__file__).resolve().parents[1]
    first = lambda pattern, f: int(re.search(pattern, (root / f).read_text(encoding="utf-8")).group(1))      # noqa: E731
    taken = [range(first(r"useradd -m -u (\d+) agent", "Dockerfile"), 10002),
             range(first(r"INSTALL_UID_BASE=(\d+)", "docker/entrypoint.sh"), 19101)]
    for name, span, f in (("HR_SESSION_UID_BASE", "_SESSION_UID_SPAN", "runner/server.py"), ("HR_ENV_GID_BASE", "GID_SPAN", "runner/environments.py")):
        lo = first(name + r'", "(\d+)"', f)
        assert first(span + r" = (\d+)", f) == ch.SPAN
        taken.append(range(lo, lo + ch.SPAN))
    assert [r.start for r in taken] == [10001, 19000, 20000, 60000]
    assert not [u for u in ch.UIDS if any(u in r for r in taken)]


def test_the_sockets_folder_must_be_its_own(monkeypatch, tmp_path):
    h = Here(UID, os.getgid(), str(tmp_path / "s" / "ask"), str(tmp_path / "w"), [18001])
    monkeypatch.setattr(ch.os, "geteuid", lambda: UID + 1)
    with pytest.raises(OSError, match="own folder"):
        h.prepare()


def test_the_entrypoint_starts_it_as_root_before_the_gateway_with_clean_settings():
    text = (pathlib.Path(ch.__file__).resolve().parents[1] / "docker" / "entrypoint.sh").read_text(encoding="utf-8")
    at = text.index("/app/gateway/conversion_helper.py")
    block = text[text.rindex("\n(\n", 0, at):text.index("\n) &", at)]
    assert "env -i " in block and "AS_PRODUCT" not in block and at < text.index("-m uvicorn app:app")
    assert f'= {ch.CANT_WORK_HERE} ]; then : > "$CONVERT_DIR/{ch.STOPPED}"; break; fi' in block and '--work "$CONVERT_WORK"' in block
    assert not any(w in block for w in ("KEY", "SECRET", "TOKEN", "PASSWORD"))


ROOT_DIR = re.search(r"^root_dir\(\) \{\n.*?^\}\n", (pathlib.Path(ch.__file__).resolve().parents[1] / "docker" / "entrypoint.sh").read_text(encoding="utf-8"),
                     re.M | re.S).group(0)


@pytest.mark.parametrize("there", ["a link", "a link to nothing", "a file", "a folder"])
def test_what_stands_in_the_work_folders_place_is_not_followed(tmp_path, there):
    """The volume's folder, when somebody else made the name first: the entrypoint's own root_dir."""
    at, theirs = tmp_path / "conversions", tmp_path / "theirs"
    theirs.mkdir()
    (theirs / "kept").write_text("kept")
    was = theirs.stat().st_mode
    if there == "a file":
        at.write_text("x")
    elif there == "a folder":
        at.mkdir()
    else:
        at.symlink_to(theirs if there == "a link" else tmp_path / "nothing")
    said = subprocess.run(["/bin/bash", "-c", f"set -e; chown() {{ echo chown \"$@\"; }}\n{ROOT_DIR}root_dir {at}"], capture_output=True, text=True, check=True).stdout
    assert said == f"chown root:root {at}\n" and at.is_dir() and not at.is_symlink() and os.listdir(at) == []
    assert (theirs / "kept").read_text() == "kept" and theirs.stat().st_mode == was and not (tmp_path / "nothing").exists()


def test_a_link_in_place_of_a_jobs_folder_goes_and_what_it_names_stays(tmp_path):
    (tmp_path / "w").mkdir()
    (tmp_path / "theirs").mkdir()
    (tmp_path / "theirs" / "kept").write_text("kept")
    (tmp_path / "w" / "18001").symlink_to(tmp_path / "theirs")
    (tmp_path / "w" / "18002").write_text("a file")
    h = Here(UID, os.getgid(), str(tmp_path / "s"), str(tmp_path / "w"), [18001, 18002])
    assert h.clean(18001) and h.clean(18002) and os.listdir(tmp_path / "w") == [] and (tmp_path / "theirs" / "kept").exists()


@pytest.mark.parametrize("system", ["writable", "read-only", "read-only, with a folder open to all", "there and read-only"])
def test_the_entrypoint_makes_its_folders_before_either_starts(tmp_path, system):
    """The block itself, with this test's folders for the image's and nothing given to root."""
    text = (pathlib.Path(ch.__file__).resolve().parents[1] / "docker" / "entrypoint.sh").read_text(encoding="utf-8")
    at = text.index(f"CONVERT_DIR={os.path.dirname(ch.SOCKET)}\n")
    end = text.index("\nfi\n", at) + 4
    assert end < text.index("-m uvicorn app:app") and end < text.index("/app/gateway/conversion_helper.py") and f"CONVERT_WORK={ch.WORK}\n" in text[at:end]
    assert end < text.index("root_dir \"$TOOLS\""), "before anything of another user's runs: root_dir asks for that"
    run, lib, data = tmp_path / "run", tmp_path / "lib", tmp_path / "data"
    for d in (run, lib, data):
        d.mkdir()
    (run / "c").mkdir()
    (run / "c" / ch.STOPPED).write_text("")                            # from the last start
    if system == "there and read-only":
        (lib / "w").mkdir(mode=0o500)
    if system.startswith("read-only"):
        if "open" in system:
            (data / "conversions").mkdir()
            (data / "conversions").chmod(0o777)
        lib.rmdir()
        lib.write_text("")                                             # nothing can be made below a file, root or not
    block = text[at:end].replace(os.path.dirname(ch.SOCKET), str(run / "c")).replace(ch.WORK, str(lib / "w"))
    head = f"set -e; PRODUCT=x; DATA_DIR={data}; install() {{ mkdir -p \"${{@: -1}}\"; echo \"$@\"; }}; chown() {{ echo chown \"$@\"; }}\n" + ROOT_DIR
    if system == "there and read-only" and os.geteuid() == 0:
        pytest.skip("root can write there")
    said = subprocess.run(["/bin/bash", "-c", head + block + '\necho "$CONVERT_WORK"'], capture_output=True, text=True, check=True).stdout.split("\n")
    assert said[0] == f"-d -m 750 -o root -g x {run / 'c'}" and not (run / "c" / ch.STOPPED).exists()
    want = lib / "w" if system == "writable" else data / "conversions"
    assert said[-2] == str(want) and want.is_dir() and (f"chown root:root {want}" in said) == (system != "writable")
    assert system == "writable" or want.stat().st_mode & 0o7777 == 0o711


def test_the_work_folder_is_the_one_it_is_told(monkeypatch):
    made = []
    monkeypatch.setattr(sys, "argv", ["x", "--product-uid", "1", "--product-gid", "1", "--sessions-from", "20000", "--environments-from", "60000", "--work", "/d/c"])
    monkeypatch.setattr(ch.os, "geteuid", lambda: 0)
    monkeypatch.setattr(ch.Helper, "quietly", lambda *a: 0)
    monkeypatch.setattr(ch.Helper, "prepare", lambda self: made.append(self.work) or (_ for _ in ()).throw(OSError("stops here")))
    assert ch.main() == 1 and made == ["/d/c"]


def test_the_time_a_socket_may_be_named_fits(): assert len(ch.SOCKET) < 100 and socket.AF_UNIX
