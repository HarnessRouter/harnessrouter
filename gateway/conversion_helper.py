"""The conversion helper: the one place in the image that starts LibreOffice, ffmpeg and ffprobe.

A converter reads files other people made. The gateway used to start it as itself, so whatever a file could make a converter
do, it did with the gateway's own rights to its data and settings. In the image it asks this program instead: started by
docker/entrypoint.sh as root, with clean settings and before the gateway, it does four fixed jobs, each as a user that owns
nothing, in a folder of its own.

  - WHO MAY ASK: the gateway's user, read from the connection itself (SO_PEERCRED). The console runs as the same user.
    The socket's folder is root's, so nobody else can put a socket in its place, and the gateway checks in turn that root answers.
  - WHAT: a job's name (JOBS), numbers and words checked here (PARAMS), and the files as open files, never as paths. No
    program name, option or path crosses the socket. The command is built by the gateway's own code (conversion_job.py).
  - AS WHOM: users 18001 to 18008, one per job. Nothing else in the container is one of them: the gateway is 10001, the
    installs 19001 on, sessions 20000 on, environments (their builds too) 60000 on. When a job is over every process of
    its user is ended, and only when none is left is the result taken: a plain file with one name, opened without following
    a link. What the user left in the shared folders goes, then its folder, and then the user is free again.
  - NO NETWORK: on top of that user, runner/no_network.py. Whether its filter holds here is found out once, at the start.
    Where it clearly doesn't (a kernel without it, an emulated processor) conversions run under their own user without it,
    and one line says so. Where it held at the start and then fails, that conversion fails.

The gateway's half is ask(), below. Standard library only: the half that runs as root imports nothing else.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import pathlib
import queue
import re
import resource
import shutil
import socket
import stat
import struct
import subprocess
import sys
import threading
import time

HERE = pathlib.Path(__file__).resolve().parent
SOCKET = "/run/harnessrouter-convert/ask"
WORK = "/var/lib/harnessrouter-convert"          # not /run, which is memory on some systems, and a film is large. On a
                                                 # read-only system docker/entrypoint.sh names a folder on the data volume
LAUNCHER = str(HERE.parent / "runner" / "no_network.py")
JOB = str(HERE / "conversion_job.py")
UIDS = range(18001, 18009)
SPAN = 40000                                     # users the runner takes from a first one: server.py, _SESSION_UID_SPAN; environments.py, GID_SPAN
SHARED = ("/tmp", "/var/tmp", "/dev/shm", "/run/lock")
FILMS_AT_ONCE = 6                                # films take minutes: two users stay free for previews and measuring
REFUSED_BY_LAUNCHER = 126
CANT_WORK_HERE = 78                              # this program's exit when starting it again would not help
STOPPED = "stopped-for-good"                     # the file docker/entrypoint.sh then leaves beside the socket
DEEPEST = 32                                     # folders within folders a job may make
NAMES = 20_000                                   # files and folders a job may make: they are counted four times a second
NO_FILTER_LINE = "Conversions run without the network block on this system."
MESSAGE_MAX, FILES_MAX, INPUT_MAX = 1 << 20, 512, 16 << 30


def _film_seconds() -> int:
    """The time one cut may take (media_plane.assemble reads the same setting)."""
    try:
        return max(1, int(float(os.environ.get("HR_MEDIA_EXPORT_TIMEOUT_S") or 1800)))
    except (ValueError, OverflowError):
        return 1800


def _ffmpeg_memory(least: int) -> int:
    """The memory a job of ffmpeg's may use: `least`, or what the owner lets one ffmpeg take (HR_MEDIA_FFMPEG_MAX_BYTES) where
    that is more."""
    raw = os.environ.get("HR_MEDIA_FFMPEG_MAX_BYTES", "").strip()
    return max(least, int(raw)) if raw.isascii() and raw.isdigit() else least


# A job: the time it may take as a whole (each program in it has its own, shorter one), the largest file it may write,
# and the file it leaves. `folder`: bytes it may add to its folder in all, beside the files it was given: room for one result
# at its largest and for what LibreOffice puts there. `memory`: bytes all its processes may use together, or 0 for no limit. It is
# looked at four times a second, so it ends a job that keeps growing and is no wall. Measured with two threads: a 100 MB presentation
# 322 MB, measuring 16 MB, a 1080p frame 76 MB; 4K has four times the pixels. A film has no limit here: its ffmpeg reads all its shots at
# once, so what it needs grows with their number (1080p: 584 MB for four, 882 MB for six), and the owner's setting for one ffmpeg holds.
JOBS = {
    "office_pdf": {"seconds": 150, "file": 1 << 30, "folder": 2 << 30, "result": "in0.pdf", "memory": 4 << 30},
    "measure": {"seconds": 90, "file": 1 << 20, "folder": 1 << 26, "result": None, "memory": 1 << 30},
    "frame": {"seconds": 210, "file": 1 << 28, "folder": 1 << 29, "result": "frame.jpg", "memory": _ffmpeg_memory(2 << 30)},
    "film": {"seconds": _film_seconds() + 900, "file": 8 << 30, "folder": 9 << 30, "result": "film.mp4", "memory": 0},
}
WORD = re.compile(r"[a-z0-9]{1,8}")
SIZE = re.compile(r"[1-9][0-9]{0,4}x[1-9][0-9]{0,4}")
POSITIONS = ("full", "tl", "tr", "bl", "br", "center")
_TIME = (-1e7, 1e7)
_CUT = {"in_s": _TIME, "out_s": _TIME, "still": bool}
PARAMS = {
    "office_pdf": {}, "measure": {}, "frame": {"seconds": _TIME},
    "film": {"fps": (1, 240), "resolution": SIZE,
             "shots": [{"file": int, **_CUT}],
             "audio": [{"file": int, "start_s": _TIME, "gain_db": (-1e4, 1e4)}],
             "overlays": [{"file": int, "text": str, "start_s": _TIME, "layer": (0, 1e6), "pos": POSITIONS,
                           "scale": (-1e6, 1e6), "has_audio": bool, "gain_db": (-1e4, 1e4), **_CUT}]},
}
INFO = ("seconds", "width", "height", "has_audio", "bytes", "planned_seconds")      # what a job may say of what it made


class NotAsked(ValueError):
    """A request this program does not take, and why, for its log."""


def checked(spec, value, files: int, name: str = "params"):
    """`value` if it is what `spec` allows, or NotAsked. A part left out, or None, is left out."""
    if isinstance(spec, dict):
        if not isinstance(value, dict) or set(value) - set(spec):
            raise NotAsked(f"{name} has a part that isn't known")
        return {k: checked(spec[k], v, files, k) for k, v in value.items() if v is not None}
    if isinstance(spec, list):
        if not isinstance(value, list) or len(value) > FILES_MAX:
            raise NotAsked(f"{name} is not a list, or too long")
        return [checked(spec[0], v, files, name) for v in value]
    if spec is bool:
        ok = isinstance(value, bool)
    elif spec is int:
        ok = type(value) is int and 0 <= value < files
    elif spec is str:
        ok = isinstance(value, str) and len(value) <= 20_000 and "\0" not in value
    elif isinstance(spec, re.Pattern):
        ok = isinstance(value, str) and bool(spec.fullmatch(value))
    elif isinstance(spec[0], str):
        ok = isinstance(value, str) and value in spec
    else:
        ok = type(value) in (int, float) and math.isfinite(value) and spec[0] <= value <= spec[1]
    if not ok:
        raise NotAsked(f"{name} is not allowed")
    return value


def checked_request(req) -> tuple[str, list[str], dict]:
    if not isinstance(req, dict) or set(req) != {"job", "files", "params"}:
        raise NotAsked("not a request")
    job, files = req["job"], req["files"]
    if not isinstance(job, str) or job not in JOBS:
        raise NotAsked("no such job")
    if not isinstance(files, list) or not 1 <= len(files) <= (FILES_MAX if job == "film" else 1) \
            or not all(isinstance(x, str) and WORD.fullmatch(x) for x in files):
        raise NotAsked("files are not allowed")
    return job, files, checked(PARAMS[job], req["params"], len(files))


# ── the socket: a length and JSON, then one message per open file ─────────────────────────────────────────────────────
def _read(s: socket.socket, n: int) -> bytes:
    got = b""
    while len(got) < n:
        part = s.recv(n - len(got))
        if not part:
            raise ConnectionError("the other side closed")
        got += part
    return got


def send(s: socket.socket, doc: dict, fds=()) -> None:
    data = json.dumps(doc).encode()
    s.sendall(struct.pack("!I", len(data)) + data)
    for fd in fds:
        socket.send_fds(s, [b"f"], [fd])


def receive(s: socket.socket):
    (n,) = struct.unpack("!I", _read(s, 4))
    if n > MESSAGE_MAX:
        raise NotAsked("too long")
    try:
        return json.loads(_read(s, n))
    except (ValueError, RecursionError) as e:
        raise NotAsked("not JSON") from e


def receive_file(s: socket.socket) -> int:
    data, fds, _flags, _addr = socket.recv_fds(s, 1, 4)
    if data != b"f" or len(fds) != 1:
        for fd in fds:
            os.close(fd)
        raise NotAsked("a file was missing")
    return fds[0]


def peer_uid(s: socket.socket) -> int:
    """The user on the other side of this connection, as the kernel wrote it down when it was made."""
    return struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def copy(src: int, dst: int, limit: int) -> None:
    """All of a plain open file into another, from its start, whatever its position is."""
    st = os.fstat(src)
    if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
        raise NotAsked("not a plain file, or too large")
    at = 0
    while part := os.pread(src, min(1 << 20, limit + 1 - at), at):
        at += len(part)
        if at > limit:
            raise NotAsked("too large")
        view = memoryview(part)
        while view:
            view = view[os.write(dst, view):]


def held(at: int, size: float = math.inf, names: float = math.inf, deep: int = 0) -> tuple[int, int]:
    """The bytes and the number of names in an open folder and all below it; counting ends past `size` or `names`. No link
    is followed. Folders deeper than DEEPEST count as past it: no converter makes them."""
    total = n = 0
    with os.scandir(at) as entries:
        for e in entries:
            n += 1
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:                                      # gone meanwhile
                continue
            total += st.st_size
            if stat.S_ISDIR(st.st_mode) and total <= size and n <= names:
                if deep >= DEEPEST:
                    return total, n + (1 << 40)
                try:
                    below = os.open(e.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=at)
                except OSError:
                    continue
                try:
                    more = held(below, size - total, names - n, deep + 1)
                finally:
                    os.close(below)
                total, n = total + more[0], n + more[1]
            if total > size or n > names:
                break
    return total, n


def log(words: str) -> None:
    print(f"[conversion] {words}", flush=True)


# ── the root half ─────────────────────────────────────────────────────────────────────────────────────────────────────
class Helper:
    def __init__(self, product_uid: int, product_gid: int, sock: str = SOCKET, work: str = WORK, uids=UIDS):
        self.product_uid, self.product_gid, self.sock, self.work, self.uids = product_uid, product_gid, sock, work, list(uids)
        self.free: queue.SimpleQueue = queue.SimpleQueue()
        self.films = threading.BoundedSemaphore(FILMS_AT_ONCE)
        self.connections = threading.BoundedSemaphore(128)
        self.filter, self.left = True, 0

    # what needs root and Linux, apart, so that the rest can be tested anywhere
    def as_user(self, uid: int, limits: dict | None = None) -> list[str]:
        cap = ["/usr/bin/prlimit", *(f"--{k}={v}:{v}" for k, v in limits.items())] if limits else []
        return [*cap, "/usr/bin/setpriv", f"--reuid={uid}", f"--regid={uid}", "--clear-groups", "--no-new-privs"]

    @staticmethod
    def status(of: str) -> dict:
        with open(f"{of}/status", encoding="utf-8", errors="replace") as f:
            return dict(line.rstrip("\n").split(":\t", 1) for line in f if ":\t" in line)

    def processes(self, uid: int) -> tuple[int, int]:
        """How many processes this user has (a dead one not yet collected counts for nothing), and their memory in bytes."""
        n = used = 0
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                of = self.status(f"/proc/{pid}")
                if str(uid) not in of.get("Uid", "").split():
                    continue
                if of.get("State", "").startswith("Z"):          # its first thread is over; it lives on while another runs
                    others = [t for t in os.listdir(f"/proc/{pid}/task") if t != pid]
                    of = self.status(f"/proc/{pid}/task/{others[0]}") if others else of
            except OSError:
                continue
            if not of.get("State", "").startswith("Z"):
                n += 1
                # its own pages and shared memory; a library's pages, shared by all of them, count for none
                used += sum(int(of.get(k, "0 kB").split()[0]) for k in ("RssAnon", "RssShmem")) * 1024
        return n, used

    def end_all(self, uid: int) -> bool:
        """Whether no process of this user is left. A signal to -1, sent as that user, reaches all it owns and nothing else."""
        for _ in range(40):
            if not self.processes(uid)[0]:
                return True
            self.quietly(uid, "/bin/bash", "-c", "kill -KILL -1")
            time.sleep(0.05)
        return False

    def quietly(self, uid: int, *argv: str) -> int:
        try:
            return subprocess.run([*self.as_user(uid), *argv], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin"}, cwd="/", timeout=60,
                                  check=False).returncode
        except (OSError, subprocess.SubprocessError):
            return -1

    def give(self, fd: int, uid: int) -> None:
        os.fchown(fd, uid, uid)

    # ── the start ────────────────────────────────────────────────────────────────────────────────────────────────────
    def filter_holds(self) -> bool:
        """Whether the network block holds here. Only its own clear "no" turns it off: a check that was late, was killed or
        could not start says nothing, and then every conversion starts through it, and fails where it doesn't hold."""
        for _ in range(3):
            try:
                p = subprocess.run([*self.as_user(self.uids[0]), sys.executable, "-I", LAUNCHER, "--check"], cwd="/",
                                   stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False, env={"PATH": "/usr/bin:/bin"})
            except (OSError, subprocess.SubprocessError):
                continue
            if p.returncode == 0:
                return True
            if p.returncode == 1 and (not p.stderr.strip() or p.stderr.startswith(b"no_network: ")):
                return False
        return True

    def clean(self, uid: int) -> bool:
        """This user as good as new: no process, nothing in the shared folders, no folder. False when it can't be had."""
        if not self.end_all(uid):
            return False
        self.quietly(uid, "/usr/bin/ipcrm", "--all")             # shared memory no file names; only its own can go
        self.quietly(uid, "/usr/bin/find", *(d for d in SHARED if os.path.isdir(d)), "-xdev", "-depth", "-uid", str(uid), "-delete")
        folder = os.path.join(self.work, str(uid))
        with contextlib.suppress(FileNotFoundError):
            if stat.S_ISDIR(os.lstat(folder).st_mode):
                shutil.rmtree(folder)
            else:                                                # put there before the work folder was root's
                os.unlink(folder)
        return self.end_all(uid)

    def prepare(self) -> socket.socket:
        for path, mode, gid in ((self.work, 0o711, os.getegid()), (os.path.dirname(self.sock), 0o750, self.product_gid)):
            os.makedirs(path, exist_ok=True)
            st = os.lstat(path)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid():
                raise OSError(f"{path} is not this program's own folder")
            os.chmod(path, 0o700)
            os.chown(path, -1, gid)
            os.chmod(path, mode)
        for uid in self.uids:
            if self.clean(uid):
                self.free.put(uid)
        self.left = self.free.qsize()
        if not self.left:
            raise OSError("no user to convert as")
        self.filter = self.filter_holds()
        if not self.filter:
            log(NO_FILTER_LINE)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.sock)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(self.sock)
        os.chown(self.sock, -1, self.product_gid)
        os.chmod(self.sock, 0o660)
        s.listen(64)
        return s

    def serve(self, s: socket.socket) -> None:
        while True:
            self.connections.acquire()
            try:
                conn, _ = s.accept()
            except OSError:
                self.connections.release()
                if s.fileno() < 0:
                    return
                time.sleep(0.2)
                continue
            threading.Thread(target=self.one, args=(conn,), daemon=True).start()

    # ── one request ──────────────────────────────────────────────────────────────────────────────────────────────────
    def one(self, conn: socket.socket) -> None:
        fds: list[int] = []
        try:
            with conn:
                if peer_uid(conn) != self.product_uid:
                    log("refused a request from another user")
                    return
                conn.settimeout(60)
                try:
                    job, files, params = checked_request(receive(conn))
                    for _ in files:
                        fds.append(receive_file(conn))
                    reply, out = self.convert(job, files, params, fds)
                except NotAsked as e:
                    log(f"refused a request: {e}")
                    reply, out = {"why": "refused"}, None
                if out is not None:
                    fds.append(out)
                send(conn, reply, () if out is None else (out,))
        except Exception as e:  # noqa: BLE001 - one request never ends the helper; the gateway sees the connection close
            log(f"a request ended early: {type(e).__name__}")
        finally:
            for fd in fds:
                with contextlib.suppress(OSError):
                    os.close(fd)
            self.connections.release()

    def convert(self, job: str, files: list[str], params: dict, fds: list[int]) -> tuple[dict, int | None]:
        with self.films if job == "film" else contextlib.nullcontext():
            uid = self.free.get()
            usable, out = False, None
            try:
                reply, out = self.as_one_user(uid, job, files, params, fds)
                return reply, out
            except BaseException:
                if out is not None:
                    os.close(out)
                raise
            finally:
                with contextlib.suppress(Exception):
                    usable = self.clean(uid)
                if usable:
                    self.free.put(uid)
                else:
                    log(f"user {uid} is not used again: it could not be cleaned up")
                    self.left -= 1
                    if self.left <= 0:
                        log("no user is left to convert as")
                        os._exit(1)                              # started again, it cleans them all first

    def as_one_user(self, uid: int, job: str, files: list[str], params: dict, fds: list[int]) -> tuple[dict, int | None]:
        spec, folder, began = JOBS[job], os.path.join(self.work, str(uid)), time.monotonic()
        os.mkdir(folder, 0o700)
        names = [f"in{i}.{ext}" for i, ext in enumerate(files)]
        room = INPUT_MAX
        for name, fd in zip(names, fds, strict=True):
            self.put(folder, name, uid, lambda dst, fd=fd: copy(fd, dst, room))
            room -= os.fstat(fd).st_size
        doc = json.dumps({"job": job, "files": names, "params": params}).encode()
        self.put(folder, "job.json", uid, lambda dst: os.write(dst, doc))
        at = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            given = held(at)
            self.give(at, uid)
            limits = {k: self.at_most(k, v) for k, v in (("core", 0), ("nofile", 4096), ("nproc", 2048), ("fsize", spec["file"]))}
            kept = {k: os.environ[k] for k in ("LANG", "LC_ALL", "LC_CTYPE", "HR_MEDIA_FFMPEG_MAX_BYTES", "HR_MEDIA_FFMPEG_THREADS",
                                               "HR_MEDIA_EXPORT_TIMEOUT_S") if k in os.environ}
            p = subprocess.Popen([*self.as_user(uid, limits), *([sys.executable, "-I", LAUNCHER, "--"] if self.filter else []),
                                  sys.executable, "-I", JOB, folder],
                                 env={**kept, "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": folder, "TMPDIR": folder}, cwd="/",
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                                 umask=0o077)
            why, peak, added, names_added = "", 0, 0, 0
            while p.poll() is None:
                peak = max(peak, self.processes(uid)[1])
                size, count = held(at, given[0] + spec["folder"], given[1] + NAMES)
                added, names_added = max(added, size - given[0]), max(names_added, count - given[1])
                if spec["memory"] and peak > spec["memory"]:
                    why = "too_much_memory"
                elif added > spec["folder"] or names_added > NAMES:
                    why = "too_large"
                elif time.monotonic() - began > spec["seconds"]:
                    why = "too_long"
                if why:
                    break
                with contextlib.suppress(subprocess.TimeoutExpired):
                    p.wait(0.25)
            # Nothing it made is looked at while one of its processes could still change it.
            if not self.end_all(uid):
                raise RuntimeError("a process would not end")
            code = p.wait()
            log(f"{job}: {time.monotonic() - began:.1f}s, up to {peak >> 20} MB, up to {min(added, spec['folder']) >> 20} MB on disk "
                f"in {min(names_added, NAMES)} files, "
                f"{why or ('done' if code == 0 else f'exit {code}')}")
            if why or code:
                return {"why": why or ("no_network_block" if code == REFUSED_BY_LAUNCHER else "failed")}, None
            return self.taken(at, uid, spec)
        finally:
            os.close(at)

    @staticmethod
    def at_most(name: str, value: int) -> int:
        """`value`, or this program's own hard limit where that is lower: it may not be raised in a container."""
        hard = resource.getrlimit(getattr(resource, f"RLIMIT_{name.upper()}"))[1]
        return value if hard == resource.RLIM_INFINITY else min(value, hard)

    def put(self, folder: str, name: str, uid: int, fill) -> None:
        fd = os.open(os.path.join(folder, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            fill(fd)
            self.give(fd, uid)
        finally:
            os.close(fd)

    @staticmethod
    def plain(at: int, uid: int, name: str, limit: int) -> int | None:
        """The file of that name in a job's folder, open, when it is a plain one of the job's own with no second name."""
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=at)
        except OSError:
            return None
        st = os.fstat(fd)
        if stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == uid and st.st_size <= limit:
            return fd
        os.close(fd)
        return None

    def taken(self, at: int, uid: int, spec: dict) -> tuple[dict, int | None]:
        fd = self.plain(at, uid, "said.json", 1 << 18)
        if fd is None:
            return {"why": "failed"}, None
        try:
            said = json.loads(os.pread(fd, 1 << 18, 0))
            if not isinstance(said, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return {"why": "failed"}, None
        finally:
            os.close(fd)
        if said.get("why"):
            words = said.get("words")
            return {"why": "too_large" if said["why"] == "too_large" else "failed",
                    "words": "".join(c for c in words if c.isprintable())[:20_000] if isinstance(words, str) else ""}, None
        info = {k: v for k, v in (said.get("info") or {}).items() if k in INFO and type(v) in (int, float, bool) and math.isfinite(v)} \
            if isinstance(said.get("info") or {}, dict) else {}
        out = None
        if spec["result"]:
            out = self.plain(at, uid, spec["result"], spec["file"])
            if out is None:
                return {"why": "failed"}, None
        return {"why": "", "info": info}, out


# ── the gateway's half ────────────────────────────────────────────────────────────────────────────────────────────────
class NotRunning(Exception):
    """Nobody converted: the helper isn't there, went away, or something other than root answered."""


class NotDone(Exception):
    """The helper was asked and there is no result. `why`: failed, too_large, too_much_memory, too_long,
    no_network_block or refused."""

    def __init__(self, why: str, words: str = ""):
        super().__init__(words or why)
        self.why, self.words = why, words


def ask(job: str, paths: list[str], params: dict, out: str | None = None) -> dict:
    """Have the helper do one job on these files; its result is written to `out`. A blocking call, off the event loop."""
    fds: list[int] = []
    try:
        try:
            for p in paths:
                fds.append(os.open(p, os.O_RDONLY | os.O_CLOEXEC))
        except OSError as e:
            raise NotDone("failed") from e                       # what a converter says of a file that isn't there
        exts = [os.path.splitext(p)[1].lstrip(".").lower() or "bin" for p in paths]
        got = None
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(10)
                s.connect(SOCKET)
                if peer_uid(s) != 0:
                    raise NotRunning("not root's")
                s.settimeout(JOBS[job]["seconds"] + 3600)            # it may wait for a user to be free
                send(s, {"job": job, "files": exts, "params": params}, fds)
                reply = receive(s)
                why = reply["why"]
                if not why and out is not None:
                    got = receive_file(s)
                    fds.append(got)
        except (OSError, NotAsked, KeyError, TypeError) as e:
            raise NotRunning(type(e).__name__) from e
        if why:
            raise NotDone(str(why), str(reply.get("words") or ""))
        if got is not None:
            with open(out, "wb") as f:
                copy(got, f.fileno(), JOBS[job]["file"])
        return dict(reply.get("info") or {})
    finally:
        for fd in fds:
            os.close(fd)


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--product-uid", type=int, required=True)
    a.add_argument("--product-gid", type=int, required=True)
    a.add_argument("--sessions-from", type=int, required=True)
    a.add_argument("--environments-from", type=int, required=True)
    a.add_argument("--work", default=WORK)
    given = a.parse_args()
    os.umask(0o077)
    for name, first in (("HR_SESSION_UID_BASE", given.sessions_from), ("HR_ENV_GID_BASE", given.environments_from)):
        if first <= UIDS[-1] and UIDS[0] < first + SPAN:
            log(f"files can't be converted: {name}={first} gives out the users {UIDS[0]} to {UIDS[-1]}, which conversions run as")
            return CANT_WORK_HERE
    h = Helper(given.product_uid, given.product_gid, work=given.work)
    if os.geteuid() != 0 or h.quietly(UIDS[0], "/bin/true") != 0:
        log("files can't be converted: this container may not start a program as another user")
        return CANT_WORK_HERE
    try:
        s = h.prepare()
    except OSError as e:
        log(f"could not start: {e.strerror or e}{f' ({e.filename})' if e.filename else ''}")
        return 1
    log(f"ready, {h.free.qsize()} at once")
    h.serve(s)
    return 1


if __name__ == "__main__":
    sys.exit(main())
