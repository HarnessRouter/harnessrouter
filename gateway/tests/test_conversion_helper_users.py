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
                                             "def say(d): open('said.json','w').write(json.dumps(d))\n"
                                             "def red(t,v,_): say({'why':'failed','words':f'the test\\'s own program: {t.__name__}: {v}'}); os._exit(0)\n"
                                             "sys.excepthook=red\n" + code)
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
of=dict(l.rstrip('\\n').split(':\\t',1) for l in open('/proc/self/status') if ':\\t' in l)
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


@pytest.mark.parametrize("block", [True, False])
def test_a_job_gains_no_rights_from_a_setuid_program(helper, block):
    """The network block sets the same bit, so only without the block is it as_user's own that is measured."""
    if block and not helper.filter:
        pytest.skip("this system has no network block")
    of_test = pathlib.Path("/proc/self/status").read_text()
    if "\nNoNewPrivs:\t0\n" not in of_test:
        pytest.skip("this container already denies it to everyone: nothing of ours could be measured")
    roots = f"{helper.dir}/id"                                          # root's, and it runs as root whoever starts it
    shutil.copy("/usr/bin/id", roots)
    os.chmod(roots, 0o4755)

    def who(): return subprocess.run([roots, "-u"], capture_output=True, text=True, check=True).stdout.strip()
    assert as_user(FIRST, who) == "0"                                  # without our line that user does become root
    helper.filter = block
    t = tell(helper, "t.update(l.split()[:2] for l in open('/proc/self/status') if l.startswith(('NoNewPrivs','Cap')))\n"
                     f"t['who']=subprocess.run([{roots!r},'-u'],capture_output=True,text=True).stdout.strip()")
    assert t["NoNewPrivs:"] == "1"
    assert [t[f"Cap{k}:"] for k in ("Inh", "Prm", "Eff", "Amb")] == ["0" * 16] * 4
    assert t["who"] == str(FIRST)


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


@pytest.fixture
def volume(helper, monkeypatch):
    """A read-only system: the work folder is root's in the gateway's data folder, which the entrypoint makes root:agent 1771."""
    data = pathlib.Path(helper.dir, "data")
    data.mkdir()
    os.chown(data, 0, PRODUCT)
    os.chmod(data, 0o1771)
    for name in ("control.db", "graph.db", "secrets/key", "blobs/uploads/a file"):
        p = data / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("theirs")
    for p in data.rglob("*"):
        os.chown(p, PRODUCT, PRODUCT)
        os.chmod(p, 0o700 if p.is_dir() else 0o600)
    return data


def test_with_its_work_on_the_data_volume_a_job_reaches_only_its_own_folder(helper, volume, monkeypatch):
    h = ch.Helper(PRODUCT, PRODUCT, f"{helper.dir}/s2/ask", str(volume / "conversions"), [FIRST + 3])
    monkeypatch.setattr(ch, "SOCKET", h.sock)
    s = h.prepare()
    try:
        threading.Thread(target=h.serve, args=(s,), daemon=True).start()
        other = volume / "conversions" / str(FIRST + 4)
        other.mkdir(mode=0o700)
        os.chown(other, FIRST + 4, FIRST + 4)
        t = tell(helper, f"""
d={str(volume)!r}
for n in ('','secrets','blobs','blobs/uploads','conversions','conversions/{FIRST + 4}'): t['list '+n]=can(os.listdir,d+'/'+n)
for n in ('control.db','graph.db','secrets/key','blobs/uploads/a file'): t['read '+n]=can(open,d+'/'+n); t['write '+n]=can(open,d+'/'+n,'a')
for n in ('','conversions/'): t['make '+n]=can(open,d+'/'+n+'new','w')
t['move']=can(os.rename,d+'/conversions',d+'/mine')
own=(can(os.listdir,'.'),os.path.realpath('.'))""" + "\nt['own']=list(own)")
        assert t.pop("own") == ["yes", f"{volume}/conversions/{FIRST + 3}"] and set(t.values()) == {"PermissionError"} and len(t) == 17
    finally:
        s.close()
        h.clean(FIRST + 3)


def test_a_work_folder_the_gateways_user_made_first_is_closed_and_emptied(volume):
    text = (pathlib.Path(ch.__file__).resolve().parents[1] / "docker" / "entrypoint.sh").read_text(encoding="utf-8")
    root_dir = text[text.index("root_dir() {\n"):]
    root_dir = root_dir[:root_dir.index("\n}\n") + 3]
    lines = text[text.index('  CONVERT_WORK="$DATA_DIR/conversions"\n'):]
    lines = lines[:lines.index("\nfi\n")]
    at = volume / "conversions"

    def plant():
        os.umask(0)
        os.makedirs(at / str(FIRST), 0o777)
        (at / str(FIRST) / "x").write_text("theirs")
    as_user(PRODUCT, plant, (PRODUCT,))
    assert at.stat().st_mode & 0o7777 == 0o777 and at.stat().st_uid == PRODUCT
    subprocess.run(["/bin/bash", "-c", f"set -e\nDATA_DIR={volume}\n{root_dir}{lines}"], check=True)
    assert at.stat().st_mode & 0o7777 == 0o711 and at.stat().st_uid == 0
    with pytest.raises(PermissionError):
        as_user(PRODUCT, lambda: os.mkdir(at / "new"), (PRODUCT,))
    h = ch.Helper(PRODUCT, PRODUCT, f"{volume.parent}/s3/ask", str(at), [FIRST])
    h.prepare().close()
    assert os.listdir(at) == []


def test_the_gateways_user_cannot_put_its_own_in_the_work_folders_place(volume):
    text = (pathlib.Path(ch.__file__).resolve().parents[1] / "docker" / "entrypoint.sh").read_text(encoding="utf-8")
    root_dir = text[text.index("root_dir() {\n"):]
    root_dir = root_dir[:root_dir.index("\n}\n") + 3]
    at, theirs = volume / "conversions", volume / "blobs"

    def start(): subprocess.run(["/bin/bash", "-c", f"set -e\n{root_dir}root_dir {at}"], check=True)

    def asked(fn): return as_user(PRODUCT, fn, (PRODUCT,))
    asked(lambda: os.symlink(theirs, at))                              # before the first start with it, the name is free
    start()
    assert not at.is_symlink() and (at.stat().st_uid, theirs.stat().st_uid) == (0, PRODUCT) and (theirs / "uploads" / "a file").exists()
    for tried in (lambda: os.rename(at, volume / "mine"), lambda: os.rmdir(at), lambda: os.symlink(theirs, at / str(FIRST)), lambda: os.chmod(at, 0o777)):
        with pytest.raises(PermissionError):
            asked(tried)
    with pytest.raises(FileExistsError):
        asked(lambda: os.symlink(theirs, at))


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


@pytest.mark.parametrize("how", ["its own", "shared", "in two processes"])
def test_a_job_over_its_memory_is_ended(helper, monkeypatch, how):
    monkeypatch.setitem(ch.JOBS, "measure", {**ch.JOBS["measure"], "memory": 200 << 20, "seconds": 20})
    take = {"its own": "x=b'1'*(300<<20)", "shared": "import mmap;x=mmap.mmap(-1,300<<20);[x.write(b'1'*(1<<20)) for _ in range(300)]",
            "in two processes": "os.fork();x=b'1'*(150<<20)"}[how]      # shared: in pieces, or its source alone is over
    helper.job(f"{take}\nsay({{'info':{{'seconds':1}}}});time.sleep(60)")
    with pytest.raises(ch.NotDone) as e:
        as_user(PRODUCT, lambda: ch.ask("measure", [helper.clip], {}))
    assert e.value.args[0] == "too_much_memory" and _alive(FIRST) == 0 and helper.free.qsize() == 2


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
