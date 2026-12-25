"""The conversion helper with real users: needs Linux, root and the image's programs. Skipped anywhere else.

The helper is the real one, on a socket of the test's; what asks is a process of the gateway's user (10001) or of another.
A job is the gateway's own (the last tests) or a program of the test's that does what a hostile file might make a converter do.
"""
from __future__ import annotations

import json
import os
import pathlib
import pickle
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile

import pytest

if not sys.platform.startswith("linux") or os.geteuid() != 0:
    pytest.skip("needs Linux and root", allow_module_level=True)

import conversion_helper as ch
import media_plane
import office_pdf

PRODUCT, SESSION, FIRST = 10001, 20001, 18001


def as_user(uid: int, fn, groups=()):
    """`fn()` in a process of this user: its answer, or its exception raised here."""
    r, w = os.pipe()
    pid = os.fork()
    if not pid:
        try:
            os.setgroups(list(groups))
            os.setresgid(uid, uid, uid)
            os.setresuid(uid, uid, uid)
            try:
                got = (True, fn())
            except Exception as e:  # noqa: BLE001
                got = (False, e)
            with os.fdopen(w, "wb") as f:
                pickle.dump(got, f)
        except BaseException:  # noqa: BLE001
            traceback.print_exc()
        finally:
            os._exit(0)
    os.close(w)
    with os.fdopen(r, "rb") as f:
        ok, got = pickle.load(f)                                       # noqa: S301 - this test's own bytes
    os.waitpid(pid, 0)
    if not ok:
        raise got
    return got


@pytest.fixture
def helper(monkeypatch):
    d = tempfile.mkdtemp(prefix="hu", dir="/var/lib")
    os.chmod(d, 0o755)
    h = ch.Helper(PRODUCT, PRODUCT, f"{d}/s/ask", f"{d}/w", range(FIRST, FIRST + 2))
    monkeypatch.setattr(ch, "SOCKET", h.sock)
    s = h.prepare()
    threading.Thread(target=h.serve, args=(s,), daemon=True).start()

    def job(code: str) -> None:
        pathlib.Path(d, "job.py").write_text("import json,os,socket,subprocess,sys,threading,time\nos.chdir(sys.argv[1])\n"
                                             "def say(d): open('said.json','w').write(json.dumps(d))\n" + code)
        os.chmod(f"{d}/job.py", 0o644)
        monkeypatch.setattr(ch, "JOB", f"{d}/job.py")
    h.job, h.dir = job, d
    theirs = pathlib.Path(d, "theirs")                                 # the gateway's: its files, and what it converts
    theirs.mkdir(mode=0o700)
    (theirs / "clip.mp4").write_bytes(b"a clip")
    for p in (theirs, theirs / "clip.mp4"):
        os.chown(p, PRODUCT, PRODUCT)
    h.theirs, h.clip = theirs, str(theirs / "clip.mp4")
    yield h
    s.close()
    for uid in h.uids:
        h.clean(uid)
    shutil.rmtree(d, ignore_errors=True)


def tell(helper, code: str) -> dict:
    """What a job's program finds: `code` fills the dictionary t."""
    helper.job(f"t={{}}\ndef can(f,*a):\n  try: f(*a); return 'yes'\n  except OSError as e: return type(e).__name__\n{code}\n"
               "open('frame.jpg','w').write(json.dumps(t)); say({})")
    out = str(helper.theirs / "out")
    as_user(PRODUCT, lambda: ch.ask("frame", [helper.clip], {}, out))
    return json.loads(pathlib.Path(out).read_text())


def test_a_job_is_a_user_that_owns_nothing(helper):
    secret = helper.theirs / "settings"
    secret.write_text("x")
    os.chown(secret, PRODUCT, PRODUCT)
    os.chmod(secret, 0o600)
    os.environ["MADE_UP_KEY"] = "x"
    try:
        t = tell(helper, f"""
of=dict(l.rstrip().split(':\\t',1) for l in open('/proc/self/status') if ':\\t' in l)
t.update(uid=of['Uid'].split(),gid=of['Gid'].split(),groups=of.get('Groups','').split(),caps=[of['CapPrm'],of['CapEff'],of['CapBnd'][:0]],nnp=of['NoNewPrivs'])
t['env']=sorted(os.environ); t['fds']=[f for f in os.listdir('/proc/self/fd') if int(f)>2 and os.path.exists('/proc/self/fd/'+f)]
t['theirs']=can(os.listdir,{str(helper.theirs)!r}); t['settings']=can(open,{str(secret)!r}); t['work']=can(os.listdir,{helper.work!r})
t['socket']=can(lambda: socket.socket(socket.AF_UNIX).connect({helper.sock!r})); t['up']=can(os.setuid,0); t['kill']=can(os.kill,{os.getpid()},0)
import resource as r
t['limits']=[r.getrlimit(getattr(r,'RLIMIT_'+n))[1] for n in ('CORE','NOFILE','NPROC','FSIZE')]""")
    finally:
        del os.environ["MADE_UP_KEY"]
    assert t["uid"] == [str(FIRST)] * 4 == t["gid"] and t["groups"] == [] and t["caps"][:2] == ["0" * 16] * 2 and t["nnp"] == "1"
    assert "MADE_UP_KEY" not in t["env"] and set(t["env"]) <= {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "HR_MEDIA_FFMPEG_MAX_BYTES",
                                                               "HR_MEDIA_FFMPEG_THREADS", "HR_MEDIA_EXPORT_TIMEOUT_S"} and t["fds"] == []
    assert {t[k] for k in ("theirs", "settings", "work", "socket", "up", "kill")} == {"PermissionError"}
    assert t["limits"][0] == 0 and t["limits"][1] <= 4096 and t["limits"][2] <= 2048 and t["limits"][3] <= 1 << 28


@pytest.mark.parametrize("folder_open", [False, True])
def test_the_gateways_user_is_served_and_nobody_else(helper, folder_open):
    helper.job("say({'info':{'seconds':1}})")
    if folder_open:                                                    # then only the check of the user is left
        os.chmod(os.path.dirname(helper.sock), 0o777)
        os.chmod(helper.sock, 0o777)
    copy = pathlib.Path(helper.dir, "clip.mp4")
    copy.write_bytes(b"x")
    os.chmod(copy, 0o644)
    for uid in (0, SESSION, FIRST + 1, 65534):
        with pytest.raises(ch.NotRunning):
            as_user(uid, lambda: ch.ask("measure", [str(copy)], {}))
    assert as_user(PRODUCT, lambda: ch.ask("measure", [str(copy)], {})) == {"seconds": 1}


def test_an_answer_that_is_not_roots_is_not_believed(helper, monkeypatch):
    """The gateway's user serves a socket of its own; the socket's file is made to look like root's."""
    at = f"{helper.dir}/theirs/ask"
    got = f"{helper.dir}/theirs/got"

    def serve():
        s = socket.socket(socket.AF_UNIX)
        s.bind(at)
        s.listen(1)
        pathlib.Path(at + ".up").write_text("")
        c, _ = s.accept()
        c.settimeout(5)
        data = c.recv(100)
        pathlib.Path(got).write_bytes(data)
        ch.send(c, {"why": "", "info": {"seconds": 9}})
    t = threading.Thread(target=lambda: as_user(PRODUCT, serve))
    t.start()
    while not os.path.exists(at + ".up"):
        time.sleep(0.02)
    os.chown(at, 0, PRODUCT)
    os.chmod(at, 0o660)
    monkeypatch.setattr(ch, "SOCKET", at)
    with pytest.raises(ch.NotRunning):
        as_user(PRODUCT, lambda: ch.ask("measure", [helper.clip], {}))
    t.join(10)
    assert pathlib.Path(got).read_bytes() == b""


def test_its_work_may_be_on_the_data_volume(helper, monkeypatch):
    """A read-only system: the work folder is root's in the gateway's data folder, which the entrypoint makes root:agent 1771."""
    data = pathlib.Path(helper.dir, "data")
    data.mkdir()
    os.chown(data, 0, PRODUCT)
    os.chmod(data, 0o1771)
    h = ch.Helper(PRODUCT, PRODUCT, f"{helper.dir}/s2/ask", str(data / "conversions"), [FIRST + 3])
    monkeypatch.setattr(ch, "SOCKET", h.sock)
    s = h.prepare()
    try:
        threading.Thread(target=h.serve, args=(s,), daemon=True).start()
        helper.job("say({'info':{'seconds':os.getuid()}})")
        assert as_user(PRODUCT, lambda: ch.ask("measure", [helper.clip], {})) == {"seconds": FIRST + 3}
        for uid in (PRODUCT, SESSION):
            with pytest.raises(PermissionError):
                as_user(uid, lambda: os.listdir(h.work), (PRODUCT,) if uid == PRODUCT else ())
            with pytest.raises(PermissionError):
                as_user(uid, lambda: os.rename(h.work, str(data / "mine")), (PRODUCT,) if uid == PRODUCT else ())
    finally:
        s.close()
        h.clean(FIRST + 3)


KEEPS_WRITING = """
def write():
  while 1:
    for p in ('frame.jpg','/tmp/left-behind','/dev/shm/left-behind'):
      try: open(p,'w').write('later')
      except OSError: pass
    time.sleep(.005)
"""
STAYS = {
    "a daemon": KEEPS_WRITING + "if not os.fork():\n  os.setsid()\n  if not os.fork():\n    write()\n  os._exit(0)\ntime.sleep(.4)\nassert os.path.exists('/tmp/left-behind')",
    "a thread that outlives its process's first": KEEPS_WRITING + "import ctypes\nif not os.fork():\n  threading.Thread(target=write).start()\n"
                                                                  f"  ctypes.CDLL(None).syscall({93 if platform.machine() == 'aarch64' else 60}, 0)\ntime.sleep(.4)\nassert os.path.exists('/tmp/left-behind')",
    "one that starts others": KEEPS_WRITING + "if not os.fork():\n  while 1:\n    if not os.fork(): os.setsid()\n    else: time.sleep(.01); os._exit(0)\ntime.sleep(.2)",
}


@pytest.mark.parametrize("how", STAYS)
def test_nothing_of_a_job_is_left_when_its_result_is_taken(helper, how):
    helper.job(STAYS[how] + "\nopen('frame.jpg','w').write('its own'); say({})")
    left, real = [], helper.plain
    helper.plain = lambda at, uid, name, limit: (left.append(_alive(uid)), real(at, uid, name, limit))[1]
    out = str(helper.theirs / "out")
    as_user(PRODUCT, lambda: ch.ask("frame", [helper.clip], {}, out))
    assert left == [0, 0] and _alive(FIRST) == 0
    assert not os.path.exists("/tmp/left-behind") and not os.path.exists("/dev/shm/left-behind") and os.listdir(helper.work) == []
    assert helper.free.qsize() == 2


def _alive(uid: int) -> int:
    """This test's own count: every thread of that user that is not over, whatever its process's first thread is."""
    n = 0
    for p in filter(str.isdigit, os.listdir("/proc")):
        try:
            for t in os.listdir(f"/proc/{p}/task"):
                s = pathlib.Path(f"/proc/{p}/task/{t}/status").read_text()
                n += f"\nUid:\t{uid}\t" in s and "\nState:\tZ" not in s
        except OSError:
            pass
    return n


def test_two_jobs_at_once_do_not_see_each_other(helper):
    helper.job(f"""
others=[]
for _ in range(100):
  for u in range({FIRST},{FIRST + 2}):
    if u!=os.getuid():
      try: others+=os.listdir({helper.work!r}+'/'+str(u))
      except OSError as e: others.append(type(e).__name__)
  time.sleep(.01)
say({{'info':{{'seconds':os.getuid(),'width':others.count('PermissionError'),'height':len([o for o in others if o not in ('PermissionError','FileNotFoundError')])}}}})""")
    got = []
    ts = [threading.Thread(target=lambda: got.append(as_user(PRODUCT, lambda: ch.ask("measure", [helper.clip], {})))) for _ in range(2)]
    [t.start() for t in ts], [t.join(60) for t in ts]
    assert {g["seconds"] for g in got} == {FIRST, FIRST + 1} and all(g["width"] and not g["height"] for g in got)


@pytest.mark.parametrize("block", [True, False])
def test_no_network_with_the_block_and_without_it_still_a_user_of_its_own(helper, block):
    if block and not helper.filter:
        pytest.skip("this system has no network block")
    helper.filter = block
    srv = socket.create_server(("127.0.0.1", 0))
    try:
        t = tell(helper, f"t['net']=can(lambda: socket.create_connection(('127.0.0.1',{srv.getsockname()[1]}),5)); t['uid']=os.getuid(); "
                         f"t['theirs']=can(os.listdir,{str(helper.theirs)!r})")
    finally:
        srv.close()
    assert t == {"net": "PermissionError" if block else "yes", "uid": FIRST, "theirs": "PermissionError"}


# ── the real conversions, asked by the gateway's user ─────────────────────────────────────────────────────────────────
@pytest.fixture
def real(helper, monkeypatch, tmp_path):
    if not (media_plane.have_ffmpeg() and office_pdf.SOFFICE):
        pytest.skip("the converters are not installed")
    (tmp_path / "there").write_text("")
    monkeypatch.setattr(media_plane, "_IMAGE", tmp_path / "there")
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "testsrc=s=320x240:r=24:d=2", "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", helper.clip], capture_output=True, check=True)
    return helper


def test_a_clip_is_measured_a_frame_read_and_a_film_cut(real):
    def go():
        probed, frame = media_plane.probe_file(real.clip), media_plane.grab_frame(real.clip)
        out = str(real.theirs / "film.mp4")
        film = media_plane.assemble([{"path": real.clip, "in_s": 0.5, "out_s": 1.5}], [], fps=24, resolution="320x240", out_path=out,
                                    overlays=[{"text": "words", "in_s": 0, "out_s": 1, "start_s": 0, "pos": "tl"}])
        return probed, frame[:3], film, os.path.getsize(out)
    probed, frame, film, size = as_user(PRODUCT, go)
    assert (probed["width"], probed["height"], probed["has_audio"]) == (320, 240, True) and abs(probed["seconds"] - 2) < 0.2
    assert frame == b"\xff\xd8\xff" and abs(film["seconds"] - 1) < 0.2 and film["bytes"] == size > 1000
    assert real.free.qsize() == 2 and _alive(FIRST) == 0


def test_a_document_becomes_a_pdf(real):
    src = real.theirs / "in.docx"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:body></w:document>')
    os.chown(src, PRODUCT, PRODUCT)
    out = str(real.theirs / "out.pdf")
    as_user(PRODUCT, lambda: media_plane.ask_helper("office_pdf", [str(src)], {}, out))
    assert pathlib.Path(out).read_bytes()[:5] == b"%PDF-" and _alive(FIRST) == 0
