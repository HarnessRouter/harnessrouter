"""Environments: a project's files and its installed dependencies, built once and read by every
session that names it.

The contract a session sees (UHP 2026-09-28, Environments chapter):

    /env/<slug>                 the environment, READ-ONLY, shared by every session that uses it
    <cwd>                       the session's own workspace: writable, private, where artifacts land
    PROJECT_ROOT=/env/<slug>    plus the environment's venv and node_modules on PATH/PYTHONPATH/NODE_PATH

Why a layer beside the workspace and not a copy into it: the workspace is checkpointed after every
turn and restored before the next one, and dependency directories are excluded from that tarball
because they are large and reinstallable (CHECKPOINT_EXCLUDE). An environment is the opposite
kind of thing: installed once, never checkpointed, never reinstalled, read by many sessions at
once. Putting it beside the workspace keeps both facts true at zero copy per session.

Layout on disk (ENV_ROOT, on the data volume):

    <ENV_ROOT>/<id>/source/           the editable project: what the console's file tree shows
    <ENV_ROOT>/<id>/versions/<n>/     one build: the source copied, then .venv and node_modules
                                      installed into it, then made read-only (root-owned, a+rX)
    <ENV_ROOT>/<id>/versions/<n>/.hr-build.json   the build's record: status, log, packages, size
    <ENV_ROOT>/<id>/active            symlink -> versions/<n>: the version sessions see
    <ENV_MOUNT>/<slug>                symlink -> <ENV_ROOT>/<id>/active: the path the agent is told

A build is a snapshot: editing the source after it changes nothing a session sees until the next
build. Rolling back is pointing `active` at an older version. Behind the write-wall
(HR_SESSION_UIDS) a session runs as its own uid and the layer is root's, so a write into it fails
with EACCES; that is the enforcement, not an instruction.
"""
from __future__ import annotations

import asyncio
import base64
import errno
import grp
import hashlib
import json
import lzma
import mimetypes
import platform
import pwd
import ipaddress
import re
import secrets
import uuid
import sys
import os
import pathlib
import shutil
import signal
import stat
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

ENV_ROOT = os.environ.get("HR_ENV_ROOT") or os.path.join(
    os.path.dirname(os.environ.get("HARNESS_WORKSPACE", "/data/workspaces").rstrip("/")) or "/data", "environments")
ENV_MOUNT = os.environ.get("HR_ENV_MOUNT", "/env")
BUILD_TIMEOUT = int(os.environ.get("HR_ENV_BUILD_TIMEOUT", "1800"))     # the whole build, seconds
LOG_MAX = 200_000                                                        # characters of build log kept
TREE_MAX = 20_000                                                        # entries a tree listing returns
# What one archive import may unpack to. The upload's own size says little (a zip of zeros is ~1000:1),
# and extraction stages under /tmp, which on a shared runner is every organization's disk.
ARCHIVE_MAX_BYTES = int(os.environ.get("HR_ENV_ARCHIVE_MAX_BYTES", str(2 * 1024 ** 3)))   # unpacked bytes
ARCHIVE_MAX_MEMBERS = int(os.environ.get("HR_ENV_ARCHIVE_MAX_MEMBERS", "100000"))          # entries
# What one environment's source may hold in all, across every write, merge and import: each of those
# is capped on its own, and without a total, repeated ones grow the source without limit.
SOURCE_MAX_BYTES = int(os.environ.get("HR_ENV_SOURCE_MAX_BYTES", str(2 * 1024 ** 3)))     # file bytes
SOURCE_MAX_ENTRIES = int(os.environ.get("HR_ENV_SOURCE_MAX_ENTRIES", "100000"))            # files + dirs
# What a git import may download (its .git, under /tmp). The tree it checks out is one import, held
# to ARCHIVE_MAX_BYTES and ARCHIVE_MAX_MEMBERS as an archive is.
GIT_MAX_BYTES = int(os.environ.get("HR_ENV_GIT_MAX_BYTES", str(2 * 1024 ** 3)))
GIT_TIMEOUT = 600                                                        # the whole git import, seconds
# A skill is instructions, not a data set: the per-file cap the image's built-in catalogue uses,
# and a total one so a repository cannot balloon a harness prop through a fetched folder.
SKILL_FETCH_FILE_MAX = int(os.environ.get("HR_SKILL_FETCH_FILE_MAX", str(2 * 1024 * 1024)))
SKILL_FETCH_TOTAL_MAX = int(os.environ.get("HR_SKILL_FETCH_TOTAL_MAX", str(16 * 1024 * 1024)))
# Dependency and cache directories never copied from the source into a build: the build installs
# its own, from the manifests, in the image's own toolchain (a venv copied from a laptop is the
# thing SPI-001 says not to trust).
NOT_COPIED = {".venv", "venv", "node_modules", "__pycache__", ".pnpm-store", ".cache", ".hr-build.json"}
_ID_SAFE = set("abcdefghijklmnopqrstuvwxyz0123456789_-")
# One declared package. A version may carry apt's epoch — digits and a colon before the upstream
# version, as in `ffmpeg=7:4.4.2-0ubuntu0.22.04.1`: the form apt itself prints as the candidate and
# the one check_package tells an owner to declare. The colon is admitted only in that position
# (`[0-9]{1,4}:`), so nothing else a colon introduces — npm's `pkg@npm:other`, a `pkg@https:` direct
# reference — becomes a spec for pip or npm, which share this pattern and have no epoch.
_SPEC_RE = re.compile(r"^@?[A-Za-z0-9][A-Za-z0-9._/+-]{0,99}(?:(?:==|>=|<=|~=|!=|@|=)(?:[0-9]{1,4}:)?[A-Za-z0-9._*+^~<>-]{0,60})?$")
_ARCH_DIRS = {"amd64": "x86_64-linux-gnu", "arm64": "aarch64-linux-gnu"}

# ── who may read an environment ─────────────────────────────────────────────────────────────────
# One group per environment, and the environment directory's group IS the record (as a session's
# uid is its workspace's owner: nothing to keep in sync, and it survives a restart because it lives
# on the volume). The runner alone reads the source (0700). A built version is the group's to read
# (0750 / 0640), and an agent process joins that group only for a turn whose harness names the
# environment, so a session reads the one environment it was given and no other. The store root
# and the mount directory are traversable, not listable: a session cannot enumerate the rest.
# Package installs run the packages' own code, so they run as the environment's build identity
# (uid = gid = the environment's number), never as root. Ownership needs root: a runner that is not
# root (a dev box, the per-session sandbox, the tests) applies the modes and nothing else.
GID_BASE = int(os.environ.get("HR_ENV_GID_BASE", "60000") or 60000)
GID_SPAN = 40000
_gid_lock = threading.Lock()

router = APIRouter()
_builds_lock = threading.Lock()
_builds: dict[str, threading.Thread] = {}   # "<id>:<n>" -> the thread building it
_source_locks: dict[str, threading.Lock] = {}
_source_locks_guard = threading.Lock()
# Exact (entries, bytes) totals by source path, guarded by that environment's _source_lock.
# Recounted after restart, import, or a failed change.
_source_totals: dict[str, tuple[int, int]] = {}


def _source_lock(env_id: str) -> threading.Lock:
    """Orders every change to an environment's source against the snapshot a build takes of it, so
    a version is one whole state of the source and never a mix of two. The runner serves
    environments from this one process, which is why a threading.Lock per environment id is enough;
    a runner that served them from several processes would need the same ordering across them."""
    with _source_locks_guard:
        return _source_locks.setdefault(str(env_id), threading.Lock())


# ── paths ───────────────────────────────────────────────────────────────────────────────────────
def _check_id(env_id: str) -> str:
    s = str(env_id or "").strip()
    if not s or len(s) > 80 or any(c not in _ID_SAFE for c in s.lower()):
        raise HTTPException(400, "environment id must be a short [a-z0-9_-] token")
    return s


def slug_ok(slug: str) -> bool:
    s = str(slug or "")
    return bool(s) and len(s) <= 64 and s[0].isalnum() and all(c.isalnum() or c in "-_." for c in s) and ".." not in s


def env_dir(env_id: str) -> pathlib.Path:
    return pathlib.Path(ENV_ROOT) / _check_id(env_id)


def source_dir(env_id: str) -> pathlib.Path:
    return env_dir(env_id) / "source"


def version_dir(env_id: str, n: int) -> pathlib.Path:
    return env_dir(env_id) / "versions" / str(int(n))


def active_link(env_id: str) -> pathlib.Path:
    return env_dir(env_id) / "active"


def mount_path(slug: str) -> str:
    return os.path.join(ENV_MOUNT, slug)


def _root() -> bool:
    return os.geteuid() == 0


def _in_range(gid: int) -> int | None:
    return gid if GID_BASE <= gid < GID_BASE + GID_SPAN else None


def env_gid(env_id: str) -> int | None:
    """The group that reads this environment's builds, from its directory; None when the
    directory is not there or predates groups (secure_store gives it one)."""
    try:
        return _in_range(os.stat(env_dir(env_id)).st_gid)
    except OSError:
        return None


def reader_gid(mount: str | None) -> int | None:
    """The group a turn's process joins for the environment at `mount` (the link the agent is
    told), read from the active version the link points at; None when there is none."""
    if not mount:
        return None
    try:
        return _in_range(os.stat(mount).st_gid)
    except OSError:
        return None


def _account(n: int) -> None:
    """A group and passwd entry for an environment's number, so a tool that looks itself up (npm
    does) finds one. Best effort: nothing here needs the entry to exist."""
    try:
        grp.getgrgid(n)
    except KeyError:
        subprocess.run(["groupadd", "-g", str(n), f"henv{n}"], capture_output=True)
    try:
        pwd.getpwuid(n)
    except KeyError:
        subprocess.run(["useradd", "-M", "-u", str(n), "-g", str(n), "-s", "/usr/sbin/nologin", "-d", "/nonexistent", f"henv{n}"],
                       capture_output=True)


def _claim(env_id: str) -> pathlib.Path:
    """The environment's directory with a group of its own: made on first use, its group derived
    from the id and bumped past any sibling that already holds it, traversable by that group only."""
    d = env_dir(env_id)
    if env_gid(env_id) is not None:
        return d
    d.mkdir(parents=True, exist_ok=True)
    if not _root():
        return d
    with _gid_lock:
        taken = set()
        for sib in pathlib.Path(ENV_ROOT).iterdir():
            try:
                taken.add(os.stat(sib).st_gid)
            except OSError:
                pass
        gid = GID_BASE + int(hashlib.sha256(env_id.encode()).hexdigest()[:8], 16) % GID_SPAN
        while gid in taken:
            gid = GID_BASE + (gid - GID_BASE + 1) % GID_SPAN
        os.chown(d, 0, gid)
        os.chmod(d, 0o750)
        _account(gid)
    return d


def _source(env_id: str) -> pathlib.Path:
    """The source directory, the runner's alone."""
    _claim(env_id)
    src = source_dir(env_id)
    src.mkdir(exist_ok=True)
    os.chmod(src, 0o700)
    return src


def _build_as(env_id: str) -> dict:
    """The identity a build step runs as, the environment's own; empty off root, so every step reads
    the same with or without it. _as_identity turns it into the command line that does it."""
    gid = env_gid(env_id)
    return {"user": gid, "group": gid, "extra_groups": []} if gid is not None and _root() else {}


_SETPRIV = shutil.which("setpriv") or "/usr/bin/setpriv"


def _as_identity(argv: list[str], run_as: dict | None, env: dict | None = None) -> list[str]:
    """`argv` run as `run_as`'s identity, through setpriv: root execs it with the step's own environment,
    and setpriv then takes the build's identity. Never Popen's user=/group= (runner/server.py _in_session
    does the same for sessions)."""
    uid = (run_as or {}).get("user")
    if uid is None:
        return list(argv)
    if not (os.path.isfile(_SETPRIV) and os.access(_SETPRIV, os.X_OK)):
        raise RuntimeError(f"setpriv is not available ({_SETPRIV}); a build step cannot start without it")
    if not argv or not shutil.which(argv[0], path=(env if env is not None else os.environ).get("PATH")):
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), argv[0] if argv else "")
    gid = (run_as or {}).get("group", uid)
    extra = (run_as or {}).get("extra_groups") or []
    groups = f"--groups={','.join(str(g) for g in extra)}" if extra else "--clear-groups"
    return [_SETPRIV, f"--reuid={uid}", f"--regid={gid}", groups, "--inh-caps=-all", "--", *argv]


def _own(path: pathlib.Path, uid: int, gid: int) -> None:
    """chown -R, a link as itself rather than what it points at."""
    try:
        os.lchown(path, uid, gid)
    except OSError:
        pass
    for dirpath, dirnames, filenames in os.walk(path):
        for name in dirnames + filenames:
            try:
                os.lchown(os.path.join(dirpath, name), uid, gid)
            except OSError:
                pass


def secure_store() -> int:
    """Every environment made before groups existed (its directory has no group of its own) gets
    one, its source the runner's alone, its versions the group's: the migration a restart on a box
    with older environments runs once. Returns how many it changed."""
    if not _root():
        return 0
    root = pathlib.Path(ENV_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o751)
    n = 0
    for d in root.iterdir():
        try:
            if not d.is_dir() or env_gid(d.name) is not None:
                continue
            _claim(d.name)
            gid = env_gid(d.name)
            if gid is None:
                continue
            if source_dir(d.name).is_dir():
                os.chmod(source_dir(d.name), 0o700)
            vers = d / "versions"
            if vers.is_dir():
                os.chown(vers, 0, gid)
                os.chmod(vers, 0o750)
                for v in vers.iterdir():
                    _read_only(v, gid, builder=0)     # built as root, before an environment had an identity
            n += 1
        except Exception:  # noqa: BLE001 — one odd directory must not stop the rest
            continue
    return n


def _safe_rel(root: pathlib.Path, rel: str) -> pathlib.Path:
    """A path under root, or 400. Symlinks inside the source are followed for the containment check
    so a link that points out of the tree cannot be read or written through."""
    raw = str(rel or "").replace("\\", "/")
    if raw.startswith("/") or (len(raw) > 1 and raw[1] == ":"):
        raise HTTPException(400, "path must be relative to the environment, not absolute")
    rel = raw.strip("/")
    if not rel or any(part in ("", ".", "..") for part in rel.split("/")):
        raise HTTPException(400, "path must be relative, without . or .. segments")
    base = root.resolve()
    p = (base / rel).resolve()
    try:
        p.relative_to(base)
    except ValueError:
        raise HTTPException(400, "path escapes the environment")
    return p


# ── the source: files a person edits ─────────────────────────────────────────────────────────────
def tree(env_id: str, whole: bool = False) -> list[dict]:
    """Every entry under the source, deepest last within a directory, as the console's tree wants
    it: path, dir flag, bytes, mtime. Symlinks are listed as what they are and never followed.
    It stops at TREE_MAX entries, unless `whole`."""
    src = source_dir(env_id)
    out: list[dict] = []
    if not src.is_dir():
        return out
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames.sort()
        rel_dir = os.path.relpath(dirpath, src)
        for d in dirnames:
            out.append({"path": os.path.normpath(os.path.join(rel_dir, d)), "dir": True, "bytes": 0, "mtime": 0})
        for f in sorted(filenames):
            full = os.path.join(dirpath, f)
            try:
                st = os.lstat(full)
            except OSError:
                continue
            out.append({"path": os.path.normpath(os.path.join(rel_dir, f)), "dir": False,
                        "bytes": int(st.st_size), "mtime": int(st.st_mtime),
                        **({"link": True} if stat.S_ISLNK(st.st_mode) else {})})
        if not whole and len(out) >= TREE_MAX:
            break
    return out if whole else out[:TREE_MAX]


def source_stat(env_id: str) -> dict:
    """How many files the source holds and their bytes: the whole project, also past TREE_MAX."""
    n = b = 0
    for e in tree(env_id, whole=True):
        if not e["dir"]:
            n += 1
            b += e["bytes"]
    return {"count": n, "bytes": b}


def _usage(root: pathlib.Path | str) -> tuple[int, int]:
    """(entries, bytes) under root: every file, directory and other entry, and the bytes of the
    regular files. Not tree(): that stops at TREE_MAX, and a quota must count everything. Links
    are counted as entries and never followed."""
    n = b = 0
    for dirpath, dirnames, filenames in os.walk(root):
        n += len(dirnames)
        for f in filenames:
            n += 1
            try:
                st = os.lstat(os.path.join(dirpath, f))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                b += st.st_size
    return n, b


def _source_usage(src: pathlib.Path | str) -> tuple[int, int]:
    key = str(src)
    if key not in _source_totals:
        _source_totals[key] = _usage(src)
    return _source_totals[key]


def _merged_usage(src: pathlib.Path, staged: str, replace: bool) -> tuple[int, int]:
    """What the source holds once `staged` is copied in: the staged tree alone on a replace, else
    the source plus every staged entry it does not have yet, with a file it does have counted at
    its new size. A staged link is not counted: _copy_without_links leaves it behind."""
    merge = not replace and src.is_dir()
    n, b = _usage(src) if merge else (0, 0)
    for dirpath, dirnames, filenames in os.walk(staged):
        rel = os.path.relpath(dirpath, staged)
        for name in dirnames:
            if not os.path.islink(os.path.join(dirpath, name)) and not (merge and os.path.lexists(src / rel / name)):
                n += 1
        for name in filenames:
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue                                  # a link, a fifo: left behind by the copy
            try:
                ost = os.lstat(src / rel / name) if merge else None
            except OSError:
                ost = None
            if ost is None:
                n, b = n + 1, b + st.st_size
            else:
                b += st.st_size - (ost.st_size if stat.S_ISREG(ost.st_mode) else 0)
    return n, b


def _check_quota(before: tuple[int, int], after: tuple[int, int]) -> None:
    """413 when the change takes the source past a cap and grows it. A source that is already
    past one (the cap was lowered) can still shrink and be overwritten; it only cannot grow."""
    if after[1] > SOURCE_MAX_BYTES and after[1] > before[1]:
        raise HTTPException(413, f"the environment's source would hold more than {SOURCE_MAX_BYTES} bytes")
    if after[0] > SOURCE_MAX_ENTRIES and after[0] > before[0]:
        raise HTTPException(413, f"the environment's source would hold more than {SOURCE_MAX_ENTRIES} entries")


def _missing_dirs(src: pathlib.Path, p: pathlib.Path) -> int:
    """How many directories from src down to p (p included) do not exist yet. p is resolved
    (_safe_rel), so src is too: under a linked ENV_ROOT the two never compare equal otherwise."""
    src, n = src.resolve(), 0
    while p != src and p != p.parent and not os.path.lexists(p):
        n += 1
        p = p.parent
    return n


def _refuse_file_conflict(src: pathlib.Path, p: pathlib.Path, target: pathlib.Path) -> None:
    """Make a file blocking mkdir a 400 instead of an OSError becoming a 500."""
    root = src.resolve()
    q = p
    while q != root and not os.path.lexists(q):
        q = q.parent
    if q != root and not q.is_dir():
        conflict = q.relative_to(root)
        target_rel = target.relative_to(root)
        detail = f"a file is at `{conflict}`"
        if conflict != target_rel:
            detail += f", so `{target_rel}` cannot be made"
        raise HTTPException(400, detail)


def read_file(env_id: str, rel: str) -> tuple[bytes, str]:
    p = _safe_rel(source_dir(env_id), rel)
    if not p.is_file():
        raise HTTPException(404, "no such file in the environment")
    return p.read_bytes(), (mimetypes.guess_type(p.name)[0] or "application/octet-stream")


def write_file(env_id: str, rel: str, data: bytes) -> dict:
    with _source_lock(env_id):
        src = _source(env_id)
        key = str(src)
        p = _safe_rel(src, rel)
        if p.is_dir():
            raise HTTPException(409, "a directory is at that path")
        _refuse_file_conflict(src, p.parent, p)
        before = _source_usage(src)
        try:
            ost = os.lstat(p)
            n, old = before[0], (ost.st_size if stat.S_ISREG(ost.st_mode) else 0)
        except OSError:
            n, old = before[0] + 1 + _missing_dirs(src, p.parent), 0
        after = (n, before[1] - old + len(data))
        _check_quota(before, after)
        # A failed write may have made parents, so recount it.
        _source_totals.pop(key, None)
        p.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(8):
            tmp = p.parent / f".hr-tmp-{secrets.token_hex(8)}"
            try:
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
                break
            except FileExistsError:
                if attempt == 7:
                    raise
        try:
            f = os.fdopen(fd, "wb")
            fd = None
            with f:
                f.write(data)
            os.replace(tmp, p)
        except BaseException:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        _source_totals[key] = after
    return {"path": rel.strip("/"), "bytes": len(data)}


def make_dir(env_id: str, rel: str) -> dict:
    with _source_lock(env_id):
        src = _source(env_id)
        key = str(src)
        p = _safe_rel(src, rel)
        _refuse_file_conflict(src, p, p)
        before = _source_usage(src)
        after = (before[0] + _missing_dirs(src, p), before[1])
        _check_quota(before, after)
        # mkdir can fail after making some parents, so only keep a count after it succeeds.
        _source_totals.pop(key, None)
        p.mkdir(parents=True, exist_ok=True)
        _source_totals[key] = after
    return {"path": rel.strip("/"), "dir": True}


def delete_path(env_id: str, rel: str) -> dict:
    with _source_lock(env_id):
        src = source_dir(env_id)
        key = str(src)
        p = _safe_rel(src, rel)
        directory = p.is_dir() and not p.is_symlink()
        if not directory and not (p.exists() or p.is_symlink()):
            raise HTTPException(404, "nothing at that path")
        below_source = p != src.resolve()

        # A failed removal can leave part of a directory tree behind, so recount it next time.
        kept = _source_totals.pop(key, None)
        if kept is not None and below_source:
            if directory:
                inside = _usage(p)
                removed = (inside[0] + 1, inside[1])
            else:
                st = os.lstat(p)
                removed = (1, st.st_size if stat.S_ISREG(st.st_mode) else 0)
        if directory:
            shutil.rmtree(p)
        else:
            p.unlink()
        if kept is not None and below_source:
            _source_totals[key] = (kept[0] - removed[0], kept[1] - removed[1])
    return {"path": rel.strip("/"), "deleted": True}


def _members_zip(zf: zipfile.ZipFile) -> list[tuple[str, bool, int]]:
    return [(i.filename, i.is_dir(), i.file_size) for i in zf.infolist()]


def _strip_common_root(names: list[str]) -> str:
    """GitHub's archives and most folder zips wrap everything in one directory; the project is
    what is inside it. The common first segment, when EVERY entry has the same one and nothing sits
    beside it, is stripped."""
    cleaned = [rel for n in names if (rel := _member_ok(n))]
    firsts = {n.split("/", 1)[0] for n in cleaned}
    if len(firsts) == 1:
        root = next(iter(firsts))
        if any(n.startswith(root + "/") for n in cleaned):
            return root + "/"
    return ""


def _mac_extra(name: str) -> bool:
    """macOS's own data in a zip made in Finder: a __MACOSX folder beside the project, with a ._ file for each of its
    files. Not the project's, and beside its one folder it kept that folder from being stripped."""
    return name.replace("\\", "/").split("/", 1)[0] == "__MACOSX"


def _member_ok(name: str) -> str | None:
    """The relative path a member may land at, or None for one that must not land at all."""
    n = name.replace("\\", "/")
    if n.startswith("/"):
        return None
    stripped = n.strip("/")
    if not stripped:
        return ""
    raw_parts = stripped.split("/")
    if any(part in ("..", "") for part in raw_parts):
        return None
    return "/".join(part for part in raw_parts if part != ".")


_ARCHIVE_ERRORS = (zipfile.BadZipFile, tarfile.TarError, EOFError, zlib.error, lzma.LZMAError)


class _Budget:
    """The bytes an archive may still unpack to, counted as they are written: a member's declared size
    is the archive's own claim and is not trusted."""

    def __init__(self) -> None:
        self.left = ARCHIVE_MAX_BYTES

    def copy(self, fin, fout) -> None:
        while True:
            chunk = fin.read(1024 * 1024)
            if not chunk:
                return
            self.left -= len(chunk)
            if self.left < 0:
                raise HTTPException(413, f"the archive unpacks to more than {ARCHIVE_MAX_BYTES} bytes")
            fout.write(chunk)


def _too_many_members() -> HTTPException:
    return HTTPException(413, f"the archive holds more than {ARCHIVE_MAX_MEMBERS} entries")


def _tar_members(tf: tarfile.TarFile) -> list[tarfile.TarInfo]:
    """The members, read one header at a time and stopped past the cap: getmembers() reads every
    header first, and a small compressed tar can hold millions."""
    out = []
    while (m := tf.next()) is not None:
        out.append(m)
        if len(out) > ARCHIVE_MAX_MEMBERS:
            raise _too_many_members()
    return out


def _extract_archive(data_path: str, dst: pathlib.Path) -> tuple[int, int]:
    """Extract a zip or tar archive into a private staging directory, at most ARCHIVE_MAX_MEMBERS
    entries and ARCHIVE_MAX_BYTES unpacked."""
    written = skipped = 0
    budget = _Budget()
    if zipfile.is_zipfile(data_path):
        with zipfile.ZipFile(data_path) as zf:
            if len(zf.infolist()) > ARCHIVE_MAX_MEMBERS:
                raise _too_many_members()
            infos = [i for i in zf.infolist() if not _mac_extra(i.filename)]
            root = _strip_common_root([i.filename for i in infos])
            for info in infos:
                rel = _member_ok(info.filename)
                if rel is None:
                    skipped += 1
                    continue
                if not rel:
                    continue
                if root and not (rel + "/").startswith(root):
                    skipped += 1
                    continue
                rel = rel[len(root):] if root else rel
                if not rel:
                    continue
                mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    skipped += 1
                    continue
                dest = _safe_rel(dst, rel)
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                if info.flag_bits & 0x1:
                    raise HTTPException(400, "encrypted zip archives are not supported")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as fin, open(dest, "wb") as fout:
                    budget.copy(fin, fout)
                if mode & 0o111:
                    os.chmod(dest, 0o755)
                written += 1
    elif tarfile.is_tarfile(data_path):
        with tarfile.open(data_path) as tf:
            members = _tar_members(tf)
            root = _strip_common_root([m.name for m in members])
            for m in members:
                rel = _member_ok(m.name)
                if rel is None:
                    skipped += 1
                    continue
                if not rel:
                    continue
                if root and not (rel + "/").startswith(root):
                    skipped += 1
                    continue
                rel = rel[len(root):] if root else rel
                if not rel:
                    continue
                if not (m.isreg() or m.isdir()):
                    skipped += 1
                    continue
                dest = _safe_rel(dst, rel)
                if m.isdir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                fin = tf.extractfile(m)
                if fin is None:
                    skipped += 1
                    continue
                with fin, open(dest, "wb") as fout:
                    budget.copy(fin, fout)
                if m.mode & 0o111:
                    os.chmod(dest, 0o755)
                written += 1
    else:
        raise HTTPException(400, "the upload is neither a zip nor a tar archive")
    return written, skipped


def import_archive(env_id: str, data_path: str, *, replace: bool = False) -> dict:
    """Extract a zip or tar archive into the source. Only regular files and directories land:
    symlinks, hard links, devices and any member that names a path outside the source are
    dropped and counted, never written. A single wrapping directory is stripped.

    Extraction runs in a private staging directory outside the source lock so an invalid,
    corrupt or self-conflicting upload fails with 400 without touching the existing source and a
    build snapshot never waits on decompression."""
    _check_id(env_id)
    with tempfile.TemporaryDirectory(prefix="hr-env-archive-") as tmp:
        stage = pathlib.Path(tmp) / "stage"
        stage.mkdir(mode=0o700)
        try:
            written, skipped = _extract_archive(data_path, stage)
        except (*_ARCHIVE_ERRORS, NotImplementedError) as e:
            raise HTTPException(400, f"the archive is corrupt or unreadable: {e}")
        except (FileExistsError, IsADirectoryError, NotADirectoryError):
            raise HTTPException(400, "the archive contains conflicting file and directory paths")
        except OSError as e:
            # Corrupt gzip (BadGzipFile) and bz2 streams raise OSError with errno=None.
            # Real disk errors carry an errno.
            if e.errno is None:
                raise HTTPException(400, f"the archive is corrupt or unreadable: {e}")
            raise
        with _source_lock(env_id):
            src = source_dir(env_id)
            _source_totals.pop(str(src), None)
            _check_quota(_usage(src), _merged_usage(src, str(stage), replace))
            if replace and src.exists():
                shutil.rmtree(src)
            # Member counts come from extraction. _copy_without_links checks containment and skips links.
            _copy_without_links(str(stage), _source(env_id))
            stat_out = source_stat(env_id)
    return {"written": written, "skipped": skipped, **stat_out}


def _import_conflict_detail(name: str) -> str:
    safe_name = name.encode("utf-8", "backslashreplace").decode("utf-8")
    return f"the import conflicts with existing path {safe_name}"


def _copy_without_links(src_root: str, dst: pathlib.Path) -> tuple[int, int]:
    """Copy a tree's regular files and directories into dst; a link, a device or a fifo is counted
    and left behind, never followed. Returns (written, skipped)."""
    # Check every destination path up front so an escaping symlink already in dst refuses the
    # whole copy instead of writing outside dst or leaving partial files behind.
    for dirpath, dirnames, filenames in os.walk(src_root):
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        rel = os.path.relpath(dirpath, src_root)
        if rel != ".":
            target = _safe_rel(dst, rel)
            # The copy replaces a link at a file path, but follows one at a directory path.
            if os.path.lexists(target) and not target.is_dir():
                raise HTTPException(400, _import_conflict_detail(rel))
        for f in filenames:
            if stat.S_ISREG(os.lstat(os.path.join(dirpath, f)).st_mode):
                file_rel = f if rel == "." else os.path.join(rel, f)
                path = (dst if rel == "." else _safe_rel(dst, rel)) / f
                if path.is_dir() and not path.is_symlink():
                    raise HTTPException(400, _import_conflict_detail(file_rel))
    written = skipped = 0
    for dirpath, dirnames, filenames in os.walk(src_root):   # os.walk does not descend a linked directory
        keep = []
        for d in dirnames:
            if os.path.islink(os.path.join(dirpath, d)):
                skipped += 1
            else:
                keep.append(d)
        dirnames[:] = keep
        rel = os.path.relpath(dirpath, src_root)
        out = dst if rel == "." else _safe_rel(dst, rel)
        out.mkdir(parents=True, exist_ok=True)
        for f in filenames:
            p = os.path.join(dirpath, f)
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode):
                skipped += 1
                continue
            target = out / f
            if target.is_symlink():
                target.unlink()
            shutil.copyfile(p, target, follow_symlinks=False)
            if st.st_mode & 0o111:
                os.chmod(target, 0o755)
            written += 1
    return written, skipped


def _git_pin_args(url: str, pin: str) -> list[str]:
    """`git -c` settings that make the clone connect to the address the gateway classified.

    `pin` is "<host>:<port>:<address>" (with an IPv6 host bracketed as "[<host>]:<port>:<address>")
    from the gateway, on a deployment shared by several organizations; empty otherwise. Without it
    git resolved the name again when it connected, so a name that answered a public address to the
    gateway's check and an internal one a moment later reached the internal one. Over http(s), curl
    is told the address for that host and port (unless the URL host is already a matching IPv6
    literal, which curl rejects in CURLOPT_RESOLVE and does not resolve via DNS), and redirects are
    not followed (one to another host would be resolved afresh); over ssh, ssh connects to the
    address and still checks the host key under the name."""
    if not pin:
        return []
    if "%" in pin:
        # ipaddress takes ANY text after an IPv6 "%" as a zone id ("2606::1%$(id)" parses), and
        # core.sshCommand below is run by a shell. The gateway never pins a zone id; refuse one.
        raise HTTPException(400, "git pin is not host:port:address")
    if pin.startswith("["):
        host, sep, rest = pin[1:].partition("]:")
        try:
            host_ip = ipaddress.ip_address(host) if sep else None
        except ValueError:
            host_ip = None
        if host_ip is None or host_ip.version != 6:
            raise HTTPException(400, "git pin is not host:port:address")
    else:
        host, sep, rest = pin.partition(":")
        if not sep:
            raise HTTPException(400, "git pin is not host:port:address")
        host_ip = None
    port, sep2, addr = rest.partition(":")
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        raise HTTPException(400, "git pin is not host:port:address")
    if not (host and sep2 and port.isdigit() and 1 <= int(port) <= 65535):
        raise HTTPException(400, "git pin is not host:port:address")
    if url.startswith(("https://", "http://")):
        if host_ip is not None:
            try:
                p = urllib.parse.urlparse(url)
                url_ip = ipaddress.ip_address(p.hostname or "")
                url_port = p.port or (80 if p.scheme == "http" else 443)
            except ValueError:
                raise HTTPException(400, "git pin does not match git url")
            if url_ip != host_ip or ip != host_ip or p.port == 0 or url_port != int(port):
                raise HTTPException(400, "git pin does not match git url")
            return ["-c", "http.followRedirects=false"]
        shown = f"[{ip}]" if ip.version == 6 else str(ip)
        return ["-c", f"http.curloptResolve={host}:{port}:{shown}", "-c", "http.followRedirects=false"]
    if host_ip is not None:
        return ["-c", f"core.sshCommand=ssh -o HostName={ip} -o HostKeyAlias={host_ip}"]
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        raise HTTPException(400, "git pin names an invalid host")
    return ["-c", f"core.sshCommand=ssh -o HostName={ip} -o HostKeyAlias={host}"]


_GIT_POLL = 0.25   # seconds between two looks at a running clone's download


def _git_step(cmd: list[str], env: dict, deadline: float, err_path: str, *, watch: str = "",
              watch_max: int = 0) -> int:
    """Run one git command in its own process group, stdout dropped and stderr to a file (a pipe
    nobody reads fills and stalls git). With `watch`, the bytes under that directory are measured
    every _GIT_POLL seconds and the group is killed past `watch_max`: git has no cap on what a
    clone downloads (receive.maxInputSize is the server's, on a push). Past the deadline the group
    is killed too. Whatever happens, the group is gone when this returns. The watch is a poll, so a
    fast link can land up to one interval's worth of bytes past `watch_max` before the kill."""
    with open(err_path, "wb") as err:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                                env=env, start_new_session=True)
    try:
        while True:
            try:
                code = proc.wait(timeout=_GIT_POLL)
            except subprocess.TimeoutExpired:
                code = None
            # measured once more after it ends: a fast link finishes between two looks
            if watch and _usage(watch)[1] > watch_max:
                raise HTTPException(413, f"the repository is more than {watch_max} bytes to download")
            if code is not None:
                return code
            if time.monotonic() > deadline:
                raise HTTPException(504, "git clone did not finish in 10 minutes")
    finally:
        _kill_group(proc)


def _kill_group(proc: subprocess.Popen) -> None:
    """Kill a git step still running, with every process it started (git-remote-https, index-pack,
    ssh), and reap it. One that ended on its own is left: its group id may already be reused."""
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def _git_err(err_path: str) -> str:
    """The end of what git wrote to stderr: only the end is read, since a remote may send gigabytes."""
    try:
        with open(err_path, "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 400))
            return f.read(400).decode("utf-8", "replace").strip()
    except OSError:
        return ""


def _repo_within_caps(entries: int, size: int) -> None:
    if entries > ARCHIVE_MAX_MEMBERS:
        raise HTTPException(413, f"the repository holds more than {ARCHIVE_MAX_MEMBERS} entries")
    if size > ARCHIVE_MAX_BYTES:
        raise HTTPException(413, f"the repository checks out to more than {ARCHIVE_MAX_BYTES} bytes")


def _tree_within_caps(repo: str, env: dict, deadline: float) -> bool:
    """Read the commit's tree as `git ls-tree` lists it, every entry with its blob's size, before
    a single file is checked out, and refuse it past ARCHIVE_MAX_MEMBERS or ARCHIVE_MAX_BYTES as an
    archive is. The listing is read as it comes and cut off at the cap: a tree that names one tree
    ten times, ten levels deep, downloads in a few kilobytes and lists ten billion entries.
    `ls-tree --format` needs git 2.36 or newer (the image has 2.47); older git cannot read the tree.
    False for a repository with no commit, which has nothing to check out."""
    try:
        head = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "-q", "HEAD^{tree}"],
                              capture_output=True, env=env, timeout=max(1.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "git clone did not finish in 10 minutes")
    if head.returncode != 0:
        return False
    # Type and size only, never the path: a chain of 4,000 directories with long names makes every
    # path tens of kilobytes, and listing them was gigabytes through this pipe for a small tree.
    proc = subprocess.Popen(["git", "-C", repo, "ls-tree", "-r", "-t", "--full-tree",
                             "--format=%(objecttype) %(objectsize)", "HEAD"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env=env, start_new_session=True)
    entries = size = 0
    rest = b""
    try:
        while chunk := proc.stdout.read1(64 * 1024):   # what is there now, not a full 64 KiB
            records = (rest + chunk).split(b"\n")
            rest = records.pop()
            for rec in records:
                kind, _, n = rec.partition(b" ")
                entries += 1
                if kind == b"blob" and n.isdigit():
                    size += int(n)
            _repo_within_caps(entries, size)
            if time.monotonic() > deadline:
                raise HTTPException(504, "git clone did not finish in 10 minutes")
        try:
            code = proc.wait(timeout=max(1.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise HTTPException(504, "git clone did not finish in 10 minutes")
        if code != 0:
            raise HTTPException(400, "git clone failed: the commit's tree could not be read")
    finally:
        _kill_group(proc)
        proc.stdout.close()
    return True


# Every path checked out as the blob holds it: no filter (an LFS smudge would download again, past
# every cap here), no end-of-line or working-tree-encoding conversion (UTF-16 doubles a file). The
# repository's own .gitattributes cannot undo it: info/attributes is read after it and wins.
_CHECKOUT_ATTRIBUTES = "* -text -eol -filter -ident -working-tree-encoding\n"


def _fetch_repo(cmd: list[str], *, env: dict) -> None:
    """Run a `git clone --no-checkout` command line (its last argument is the directory) and check
    the tree out only once its entries and bytes are known to be within the caps. The download is
    held to GIT_MAX_BYTES while it runs, and the whole of it to GIT_TIMEOUT."""
    repo = cmd[-1]
    # git's, curl's and ssh's own temporary files land in the directory being measured, as does
    # stderr (a remote can send any amount of it), so all of it counts against GIT_MAX_BYTES
    env = {**env, "TMPDIR": os.path.dirname(repo)}
    deadline = time.monotonic() + GIT_TIMEOUT
    err = os.path.join(os.path.dirname(repo), "git-stderr")
    if _git_step(cmd, env, deadline, err, watch=os.path.dirname(repo), watch_max=GIT_MAX_BYTES) != 0:
        raise HTTPException(400, f"git clone failed: {_git_err(err)}")
    if not _tree_within_caps(repo, env, deadline):
        return
    info = pathlib.Path(repo, ".git", "info")
    info.mkdir(parents=True, exist_ok=True)
    (info / "attributes").write_text(_CHECKOUT_ATTRIBUTES)
    checkout = ["git", "-C", repo, "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
                "-c", "submodule.recurse=false", "checkout", "--quiet", "--force", "HEAD"]
    if _git_step(checkout, env, deadline, err) != 0:
        raise HTTPException(400, f"git clone failed: {_git_err(err)}")


def import_git(env_id: str, url: str, ref: str = "", *, replace: bool = False, pin: str = "") -> dict:
    """Clone a repository's tree (shallow, one ref) into the source, without its .git. As with an
    archive, only regular files and directories land: a link the repository commits is dropped and
    counted, never followed. The copy runs as root, and following a committed link (say, to
    /proc/self/environ) wrote what it pointed at into the source, where the files route reads it
    back (reported privately, GHSA-mw9j-m5jf-5r56). The clone runs with the environment a build's
    commands get, without the runner's own secrets. What it downloads, the tree it checks out and
    the source it leaves are each capped (_fetch_repo, _check_quota), and past any cap the source
    is as it was."""
    if not str(url).startswith(("https://", "http://", "git@", "ssh://")):
        raise HTTPException(400, "git url must be https://, http://, ssh:// or git@")
    with tempfile.TemporaryDirectory(prefix="hr-env-git-") as tmp:
        # --no-tags: one loose ref file per tag on the commit, and a repository can carry a million.
        # --template= and hooksPath: none of the host's hooks run on someone else's repository.
        # unpackLimit=1: below 100 objects git runs unpack-objects, which holds each object in memory
        # and writes nothing the watch can see until it ends (measured over smart HTTP, git 2.47);
        # index-pack writes the pack as it arrives.
        cmd = (["git"] + _git_pin_args(url, pin)
               + ["clone", "--depth", "1", "--no-checkout", "--no-tags", "--template=", "--quiet",
                  "--config", "core.hooksPath=/dev/null", "--config", "transfer.unpackLimit=1",
                  "--config", "fetch.unpackLimit=1"]
               + (["--branch", ref] if ref else []) + [url, tmp + "/repo"])
        _fetch_repo(cmd, env={**_tool_env(), "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"})
        shutil.rmtree(tmp + "/repo/.git", ignore_errors=True)
        # Checked again on disk, whatever git did: the listing is the plan, this is what landed.
        _repo_within_caps(*_usage(tmp + "/repo"))
        # The clone ran outside the lock, into its own temporary directory, so a slow network never
        # holds up a build. Only swapping the source in needs ordering against a snapshot.
        with _source_lock(env_id):
            src = source_dir(env_id)
            _source_totals.pop(str(src), None)
            _check_quota(_usage(src), _merged_usage(src, tmp + "/repo", replace))
            if replace and src.exists():
                shutil.rmtree(src)
            written, skipped = _copy_without_links(tmp + "/repo", _source(env_id))
    return {"imported": "git", "url": url, "ref": ref, "written": written, "skipped": skipped, **source_stat(env_id)}


def fetch_git_skill(url: str, ref: str = "", *, path: str = "", pin: str = "") -> dict:
    """One skill folder from a public repository at `ref`, as {commit, files}: SKILL.md at the root
    of `path` (the repository root when it is empty) and the files beside it, text where it decodes
    and base64 otherwise. The clone is the environment import's (_fetch_repo), with its cap, its pin
    and its no-link checkout, and lives only in a temporary directory. The commit the ref resolved
    to is returned, so a harness keeps what it was built from rather than a moving ref."""
    if not str(url).startswith(("https://", "http://")):
        raise HTTPException(400, "skill source url must be https:// or http://")
    env = {**_tool_env(), "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"}
    with tempfile.TemporaryDirectory(prefix="hr-skill-git-") as tmp:
        repo = os.path.join(tmp, "repo")
        cmd = (["git"] + _git_pin_args(url, pin)
               + ["clone", "--depth", "1", "--no-checkout", "--no-tags", "--template=", "--quiet",
                  "--config", "core.hooksPath=/dev/null", "--config", "transfer.unpackLimit=1",
                  "--config", "fetch.unpackLimit=1"]
               + (["--branch", ref] if ref else []) + [url, repo])
        _fetch_repo(cmd, env=env)
        try:
            head = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True,
                                  env=env, timeout=GIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise HTTPException(504, "git clone did not finish in 10 minutes")
        if head.returncode != 0:
            raise HTTPException(400, "git clone failed: the commit could not be read")
        commit = head.stdout.strip()
        root = _safe_rel(pathlib.Path(repo), path) if path else pathlib.Path(repo)
        shutil.rmtree(os.path.join(repo, ".git"), ignore_errors=True)
        if not root.is_dir():
            raise HTTPException(400, f"the source has no folder '{path}'")
        files: list[dict] = []
        total = 0
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames
                                 if d != ".git" and not os.path.islink(os.path.join(dirpath, d)))
            for fn in sorted(filenames):
                p = os.path.join(dirpath, fn)
                if os.path.islink(p) or not stat.S_ISREG(os.lstat(p).st_mode):
                    continue
                raw = pathlib.Path(p).read_bytes()
                rel = pathlib.Path(p).relative_to(root).as_posix()
                if len(raw) > SKILL_FETCH_FILE_MAX:
                    raise HTTPException(413, f"{rel} exceeds {SKILL_FETCH_FILE_MAX} bytes")
                total += len(raw)
                if total > SKILL_FETCH_TOTAL_MAX:
                    raise HTTPException(413, f"the skill is more than {SKILL_FETCH_TOTAL_MAX} bytes")
                try:
                    files.append({"path": rel, "content": raw.decode()})
                except UnicodeDecodeError:
                    files.append({"path": rel, "content_b64": base64.b64encode(raw).decode()})
        if not any(f["path"] == "SKILL.md" for f in files):
            raise HTTPException(400, "the source has no SKILL.md at its root")
        return {"commit": commit, "files": files}


# ── runtimes ────────────────────────────────────────────────────────────────────────────────────
_VENV_PROBE_TTL_S = 300.0
_venv_probes: dict[str, tuple[float, bool]] = {}     # python binary -> (when it was probed, whether it makes venvs)
_venv_probe_lock = threading.Lock()


def _makes_venvs(python: str, env: dict) -> bool:
    """Whether `python -m venv` can work: the venv and ensurepip modules both import. Probed at most once per
    binary every _VENV_PROBE_TTL_S, under a lock: GET /v1/environments/runtimes is for anyone signed in, and a
    request must never be a way to start processes. The TTL lets an apt install of a venv package show up."""
    now = time.monotonic()
    with _venv_probe_lock:
        hit = _venv_probes.get(python)
        if hit and now - hit[0] < _VENV_PROBE_TTL_S:
            return hit[1]
        try:
            ok = subprocess.run([python, "-c", "import venv, ensurepip"], capture_output=True, timeout=10, env=env).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        _venv_probes[python] = (now, ok)
        return ok


def runtimes() -> dict:
    """What a build can be made with, on this box: the Python minors present as python3.N binaries that can
    make a virtualenv, the Node major, the OS release for apt. Only what is here; nothing offered that is not.
    A binary alone is not enough: a distribution's python3.N without its venv package (Debian's python3.13, pulled
    in by LibreOffice) is on PATH, and every build pinned to it fails at `-m venv` with "ensurepip is not
    available"."""
    env = _tool_env()
    pythons = []
    for minor in range(8, 20):
        exe = shutil.which(f"python3.{minor}", path=env.get("PATH"))
        if exe and _makes_venvs(exe, env):
            pythons.append(f"3.{minor}")
    node = ""
    try:
        node = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=10, env=env).stdout.strip().lstrip("v").split(".")[0]
    except (OSError, subprocess.TimeoutExpired):
        pass
    os_name = os_ver = ""
    try:
        for line in open("/etc/os-release"):
            k, _, v = line.strip().partition("=")
            if k == "ID":
                os_name = v.strip('"')
            elif k == "VERSION_ID":
                os_ver = v.strip('"')
    except OSError:
        pass
    return {"python": pythons, "node": [node] if node else [], "os": {"name": os_name, "version": os_ver},
            "apt": bool(shutil.which("apt-get") and shutil.which("dpkg"))}


REGISTRY_TIMEOUT = 8
_apt_lists_at = 0.0


_RANGE_OPS = (">=", "<=", "~=", "!=", ">", "<")
_NPM_RANGE = re.compile(r"[\^~<>*|\s]|(?:^|\.)[xX](?:\.|$)|^\d+(?:\.\d+)?$")


def spec_parts(spec: str, manager: str) -> tuple[str, str]:
    """A spec's name and exact pin: npm's name@version, pip's name==version, apt's name=version.
    A range (>=, ~=, ...) is a name with no pin; pip resolves it at build time, and apt cannot
    (apt_range)."""
    s = spec.strip()
    if manager == "npm":
        i = s.rfind("@")
        if i <= 0:
            return s, ""
        # npm's ranges (^4.17.0, ~4.17, >=1, 1.x, 4, 4.17, *) are not one version either: the registry's
        # `versions` names exact ones, so a range read as a pin was "not published".
        v = s[i + 1:]
        return s[:i], ("" if _NPM_RANGE.search(v) else v)
    # Ranges before the pin operators: `>=`, `<=`, `~=` and `!=` each end in `=`, so looking for a
    # pin first read `jq>=1.6` as the name `jq>` with the pin `1.6` — neither what the owner
    # declared nor something apt-get, pip or a registry will answer for.
    for sep in _RANGE_OPS:
        if sep in s:
            return s.split(sep, 1)[0].strip(), ""
    for sep in ("==", "="):
        if sep in s:
            n, v = s.split(sep, 1)
            n, v = n.strip(), v.strip()
            # PEP 440's prefix match (`numpy==1.4.*`) is every release whose version begins `1.4.`,
            # not one version, just as npm's `4.x` is not: PyPI's `releases` names exact ones, so a
            # range read as a pin was "not published". pip resolves it at build time. apt keeps its
            # pin verbatim: it has no wildcard, so `=1.4.*` really is not in the sources.
            if manager == "pip" and v.endswith(".*"):
                return n, ""
            return n, v
    return s, ""


def apt_range(spec: str) -> bool:
    """Whether an apt declaration is a range. apt installs one exact version (name=version) or the
    newest its sources offer (name) and has no syntax for a range, so `jq>=9` would be installed as
    whatever jq is newest, and the layer would differ from its declaration with nothing saying so
    (the failure #427 is about). A range is refused instead: when the console checks it, and by the
    build before apt runs."""
    return any(op in spec for op in _RANGE_OPS)


def _pip_release(pin: str, versions: set[str]) -> str:
    """The published version a pip pin means, or "". Zeros at the end don't count (PEP 440): `requests==2.32` installs
    2.32.0, and PyPI may list either form."""
    if pin in versions:
        return pin

    def short(v: str) -> str:
        parts = v.split(".")
        if not all(p.isdecimal() for p in parts):
            return v
        while len(parts) > 1 and not parts[-1].strip("0"):
            parts.pop()
        return ".".join(parts)
    return next((v for v in sorted(versions) if short(v) == short(pin)), "")


def _http_json(url: str) -> tuple[int, dict]:
    req = urllib.request.Request(url, headers={"User-Agent": "harnessrouter-environments/1", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=REGISTRY_TIMEOUT) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


def _apt_lists() -> None:
    """apt's package lists, refreshed at most every six hours: what a build's apt would see."""
    global _apt_lists_at
    if time.time() - _apt_lists_at < 6 * 3600:
        return
    subprocess.run(["apt-get", "update", "-qq"], capture_output=True, timeout=180, env=_tool_env())
    _apt_lists_at = time.time()


def check_package(manager: str, spec: str) -> dict:
    """What the manager's registry says about a declared package before any build: whether the
    name exists, its latest version, and whether an exact pin is published. pip asks PyPI, npm the
    npm registry, apt this box's own package lists (the ones a build would download from). A typo
    is refused at the moment it is typed instead of failing a build minutes later. `exists` is
    None when the registry could not be asked; the build is then the check."""
    manager = (manager or "").strip().lower()
    if manager not in ("pip", "npm", "apt"):
        raise HTTPException(400, "manager must be pip, npm or apt")
    spec = (spec or "").strip()
    if not _SPEC_RE.match(spec):
        raise HTTPException(400, "that is not a package spec")
    name, pin = spec_parts(spec, manager)
    out = {"manager": manager, "name": name, "spec": spec, "exists": None, "latest": "", "version": "", "error": ""}
    dist_tags: dict = {}   # npm only: PyPI and apt have no dist-tag concept
    try:
        if manager == "pip":
            st, j = _http_json(f"https://pypi.org/pypi/{urllib.parse.quote(name)}/json")
            if st == 404:
                out.update(exists=False, error=f"{name} is not on PyPI")
                return out
            if st != 200:
                raise RuntimeError(f"PyPI answered {st}")
            info = j.get("info") or {}
            out.update(exists=True, latest=str(info.get("version") or ""), name=str(info.get("name") or name))
            versions = set((j.get("releases") or {}).keys())
        elif manager == "npm":
            st, j = _http_json("https://registry.npmjs.org/" + urllib.parse.quote(name, safe="@").replace("/", "%2F"))
            if st == 404:
                out.update(exists=False, error=f"{name} is not on the npm registry")
                return out
            if st != 200:
                raise RuntimeError(f"the npm registry answered {st}")
            dist_tags = j.get("dist-tags") or {}
            out.update(exists=True, latest=str(dist_tags.get("latest") or ""))
            versions = set((j.get("versions") or {}).keys())
        else:
            _apt_lists()
            env = _tool_env()
            r = subprocess.run(["apt-cache", "policy", name], capture_output=True, text=True, timeout=60, env=env)
            cand = next((ln.split(":", 1)[1].strip() for ln in r.stdout.splitlines() if ln.strip().startswith("Candidate:")), "")
            if not cand or cand == "(none)":
                out.update(exists=False, error=f"{name} is not in this server's apt sources")
                return out
            out.update(exists=True, latest=cand)
            m = subprocess.run(["apt-cache", "madison", name], capture_output=True, text=True, timeout=60, env=env)
            versions = {ln.split("|")[1].strip() for ln in m.stdout.splitlines() if ln.count("|") >= 2}
        if pin:
            # A dist-tag is a name for a version, not a version: resolve it before checking
            # the published versions, so `lodash@latest` stops reading as "not published".
            # An unknown tag keeps the error below; only an exact version is looked up.
            if pin in dist_tags:
                out["version"] = str(dist_tags[pin])
            elif manager == "pip" and (published := _pip_release(pin, versions)):
                out["version"] = published
            elif pin in versions:
                out["version"] = pin
            else:
                out["error"] = f"{name} {pin} is not published; the latest is {out['latest']}"
        elif manager == "apt" and apt_range(spec):
            out["error"] = (f"apt installs one exact version or the newest, and cannot hold to {spec}. "
                            f"Declare {name}, or {name}={out['latest']} to pin the newest.")
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as e:
        out.update(exists=None, error=f"the registry could not be asked: {str(e)[:120]}")
    return out


def apt_installed(spec: str) -> dict:
    """Whether this box already has a declared apt package: what dpkg itself records, with no
    registry asked and no network, so it answers on a box that has none. The gateway asks before it
    makes a kit's environment: a kit that declares only what the image already holds needs none
    built. `installed` is None when dpkg could not be asked, and the caller then builds. A pinned
    spec is installed only at that exact version; a range is never, because apt cannot hold to one
    (apt_range) and a build would refuse it."""
    spec = (spec or "").strip()
    if not _SPEC_RE.match(spec):
        raise HTTPException(400, "that is not a package spec")
    name, pin = spec_parts(spec, "apt")
    out = {"manager": "apt", "name": name, "spec": spec, "installed": None, "version": ""}
    if apt_range(spec):
        out["installed"] = False
        return out
    try:
        r = subprocess.run(["dpkg-query", "-W", "-f=${db:Status-Status}\\t${Version}\\n", name],
                           capture_output=True, text=True, timeout=20, env=_tool_env())
    except (OSError, subprocess.TimeoutExpired):
        return out
    have = [ln.split("\t", 1)[1].strip() for ln in r.stdout.splitlines()
            if ln.startswith("installed\t") and ln.split("\t", 1)[1].strip()]
    if not have:
        # dpkg answered and names no installed copy: exit 1 for a name it has never seen, exit 0 with
        # another status (config-files, half-installed) for one it has. Anything else it could not say.
        if r.returncode in (0, 1):
            out["installed"] = False
        return out
    out["version"] = have[0]
    out["installed"] = (pin in have) if pin else True
    return out


def clean_specs(specs) -> list[str]:
    """Declared packages as short spec strings, each checked against one shape."""
    out: list[str] = []
    for x in (specs or []):
        t = str(x or "").strip()
        if t and _SPEC_RE.match(t) and t not in out and len(out) < 200:
            out.append(t)
    return out


# ── builds ──────────────────────────────────────────────────────────────────────────────────────
def _read_in_layer(path: pathlib.Path) -> str:
    """A file a build's own code could have replaced, read as root: a link is refused rather than followed,
    and a FIFO doesn't hang the reader."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "r") as f:
        return f.read()


def _new_in_layer(path: pathlib.Path, text: str, uid: int | None = None, gid: int | None = None) -> None:
    """A new file in a tree a build's own code can write to, created by root. A name already there, a link above
    all (dangling, it reads as absent), is an error rather than somewhere to write."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(text)
        if uid is not None:
            os.fchown(f.fileno(), uid, gid if gid is not None else uid)


def build_record(env_id: str, n: int) -> dict | None:
    try:
        return json.loads(_read_in_layer(version_dir(env_id, n) / ".hr-build.json"))
    except (OSError, ValueError):
        return None


def _build_running(env_id: str, n: int) -> bool:
    with _builds_lock:
        t = _builds.get(f"{env_id}:{int(n)}")
    return bool(t and t.is_alive())


def read_build(env_id: str, n: int) -> dict | None:
    """What a build is at this moment: its record as it lies, except that
    - a record that says building with no build thread behind it is a build that stopped. The record is
      the build's only report, and the thread that writes it is gone: its last write failed (a full
      disk; _build swallows that one) or the runner restarted under it. It is answered as failed, or
      every read would say building for good;
    - a build that has started and not made its first write yet is building.
    None when this runner neither holds the build nor runs it.

    The record and the thread are two looks, and a build can end or start between them. It writes its
    end before it leaves _builds, so the record is read again once no thread is found, and the thread
    is looked for again after that: only what neither look saw move is called stopped, or missing."""
    while True:
        rec = build_record(env_id, n)
        if rec and rec.get("status") != "building":
            return rec
        if _build_running(env_id, n):
            return rec or {"version": int(n), "status": "building", "stage": "starting", "started_at": None,
                           "finished_at": None, "error": "", "log": "", "packages": []}
        if build_record(env_id, n) == rec and not _build_running(env_id, n):
            break
    if not rec:
        return None
    try:
        stopped = int(os.path.getmtime(version_dir(env_id, n) / ".hr-build.json"))
    except OSError:
        stopped = int(time.time())
    return {**rec, "status": "failed", "stage": "", "finished_at": stopped,
            "error": "the build stopped before it recorded its end"}


def versions(env_id: str) -> list[dict]:
    root = env_dir(env_id) / "versions"
    out = []
    if root.is_dir():
        for e in sorted(root.iterdir(), key=lambda x: int(x.name) if x.name.isdigit() else 0):
            if e.name.isdigit():
                rec = read_build(env_id, int(e.name)) or {"version": int(e.name), "status": "unknown"}
                out.append({k: rec.get(k) for k in ("version", "status", "started_at", "finished_at", "error", "files", "bytes")
                            } | {"packages": len(rec.get("packages") or [])})
    return out


def active_version(env_id: str) -> int | None:
    try:
        target = os.readlink(active_link(env_id))
    except OSError:
        return None
    name = os.path.basename(target.rstrip("/"))
    return int(name) if name.isdigit() else None


def _tool_env() -> dict:
    """The environment the build's commands run in: the runner's own (the image's toolchain, the
    same python3 and node an agent gets), minus anything secret-shaped, with caches kept out of
    the layer."""
    from server import _child_env   # the same scrub agents get; imported late to avoid a cycle
    env = _child_env()
    env["PIP_NO_CACHE_DIR"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env["npm_config_fund"] = env["npm_config_audit"] = "false"
    env["npm_config_update_notifier"] = "false"
    return env


def _run(log: list[str], cmd: list[str], cwd: str, env: dict, deadline: float, run_as: dict | None = None,
         flush=None) -> None:
    """One build command. `flush` writes the record after the command line and again after its
    output, so a build's log is readable while the build runs, not only when it ends."""
    left = max(1, int(deadline - time.time()))
    log.append(f"$ {' '.join(cmd)}")
    if flush:
        flush()
    try:
        r = subprocess.run(_as_identity(cmd, run_as, env), cwd=cwd, env=env, capture_output=True, text=True, timeout=left)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{cmd[0]} did not finish within the build's {BUILD_TIMEOUT}s")
    if r.stdout.strip():
        log.append(r.stdout.rstrip()[-20000:])
    if r.stderr.strip():
        log.append(r.stderr.rstrip()[-20000:])
    if flush:
        flush()
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} exited {r.returncode}")


def _packages(dst: pathlib.Path, env: dict, run_as: dict | None = None) -> list[dict]:
    out: list[dict] = []
    run_as = run_as or {}
    pip = dst / ".venv" / "bin" / "pip"
    if pip.is_file():
        try:
            r = subprocess.run(_as_identity([str(pip), "list", "--format=json"], run_as, env), capture_output=True, text=True,
                               timeout=120, env=env)
            for row in json.loads(r.stdout or "[]"):
                out.append({"manager": "pip", "name": str(row.get("name")), "version": str(row.get("version"))})
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    if (dst / "node_modules").is_dir():
        try:
            r = subprocess.run(_as_identity(["npm", "ls", "--json", "--depth=0"], run_as, env), cwd=str(dst),
                               capture_output=True, text=True, timeout=120, env=env)
            deps = (json.loads(r.stdout or "{}") or {}).get("dependencies") or {}
            for name, info in sorted(deps.items()):
                out.append({"manager": "npm", "name": name, "version": str((info or {}).get("version") or "")})
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    return out


def _apt_into_layer(log: list[str], dst: pathlib.Path, names: list[str], env: dict, scratch: str, deadline: float, flush=None) -> None:
    """System packages, unpacked into the layer rather than installed into the box: apt resolves
    and downloads each named package with the dependencies the image lacks, and dpkg unpacks every
    archive under <version>/apt, which a turn puts on PATH and LD_LIBRARY_PATH. The image's own
    packages stay the image's; nothing here changes the container."""
    ranged = [s for s in names if apt_range(s)]
    if ranged:
        raise RuntimeError(f"apt installs one exact version or the newest, and cannot hold to {', '.join(ranged)}: "
                           f"declare the name alone, or name=version")
    cache = pathlib.Path(scratch) / "apt-archives"
    cache.mkdir(parents=True, exist_ok=True)
    _run(log, ["apt-get", "update", "-qq"], str(dst), env, deadline, flush=flush)
    _run(log, ["apt-get", "install", "-y", "--download-only", "--reinstall", "--allow-downgrades",
               "-o", f"Dir::Cache::archives={cache}",
               # A pin older than a version the image already has is planned by apt as a downgrade,
               # and `-y` alone stops on "Packages were downgraded and -y was used without
               # --allow-downgrades". Nothing here touches the image: the archives go to the layer's
               # own cache and dpkg unpacks them into the layer, so the flag only lets the planner
               # fetch the version the declaration names.
               # apt-get does not parse pip's `==`, so each spec goes through spec_parts: an
               # exact pin reaches apt as name=version (a range was refused above).
               "-o", "Debug::NoLocking=1",
               *[f"{n}={v}" if v else n for n, v in (spec_parts(s, "apt") for s in names)]],
         str(dst), env, deadline, flush=flush)
    debs = sorted(cache.glob("*.deb"))
    if not debs:
        raise RuntimeError("apt downloaded nothing for " + ", ".join(names))
    out = dst / "apt"
    out.mkdir(exist_ok=True)
    for deb in debs:
        _run(log, ["dpkg", "-x", str(deb), str(out)], str(dst), env, deadline, flush=flush)
    (out / ".packages").write_text("\n".join(d.name for d in debs) + "\n")
    log.append(f"apt: unpacked {len(debs)} archive(s) into apt/")


def _apt_packages(dst: pathlib.Path) -> list[dict]:
    """The archives a build unpacked, as manager/name/version, from their file names."""
    out = []
    try:
        for name in _read_in_layer(dst / "apt" / ".packages").split():
            parts = name[:-4].split("_") if name.endswith(".deb") else []
            if len(parts) >= 2:
                out.append({"manager": "apt", "name": parts[0], "version": parts[1].replace("%3a", ":")})
    except OSError:
        pass
    return out


def _read_only(dst: pathlib.Path, gid: int | None = None, builder: int | None = None) -> None:
    """Root's, the environment's group's to read, writable by nobody: directories 750, files 640
    keeping their execute bit (750). Nobody outside the group sees a byte of it.

    The tree is what the build's own code left, so it is walked by directory descriptor and changed relative to
    it, a link as itself and never followed (os.fwalk, as _own_tree in server.py), and each directory is made
    root's before its entries are read. Every name the build makes is its own identity's (`builder`: the
    environment's identity, or root for a version built before environments had one). A file with another name
    besides this one that the builder does not own is not the build's: its name is taken out of the layer, and
    the file itself keeps its owner, its mode and its bytes. Skipping it instead would leave a name in the layer
    whose content its owner can still change."""
    own = gid is not None and _root()
    builder = gid if builder is None else builder
    ours: set[tuple[int, int]] = set()          # the builder's files with several names, re-owned at the first

    def mode(st: os.stat_result) -> int:
        return 0o750 if stat.S_ISDIR(st.st_mode) or st.st_mode & 0o111 else 0o640

    try:
        st = os.lstat(dst)                       # the version itself: its parent is root's
        if own:
            os.chown(dst, 0, gid, follow_symlinks=False)
        if not stat.S_ISLNK(st.st_mode):
            os.chmod(dst, mode(st))
    except OSError:
        pass
    for _dirpath, dirnames, filenames, dirfd in os.fwalk(dst, follow_symlinks=False):
        for name in dirnames + filenames:
            try:
                st = os.stat(name, dir_fd=dirfd, follow_symlinks=False)
                if own and not stat.S_ISDIR(st.st_mode) and st.st_nlink > 1:
                    if (st.st_dev, st.st_ino) not in ours:
                        if st.st_uid != builder:
                            os.unlink(name, dir_fd=dirfd)
                            continue
                        ours.add((st.st_dev, st.st_ino))
                if own:
                    os.chown(name, 0, gid, dir_fd=dirfd, follow_symlinks=False)
                if not stat.S_ISLNK(st.st_mode):
                    os.chmod(name, mode(st), dir_fd=dirfd)
            except OSError:
                pass


def _end_build_processes(gid: int | None) -> None:
    """Nothing of the build's identity outlives the part of the build that runs its code. The steps after it
    run as root over paths that code could write, so a process left running (setup.sh's own daemon, say) could
    swap a directory for a link between a check and a use. kill(-1) from that identity reaches all of its
    processes in one pass, which a loop of forks cannot outrun, and nothing else."""
    if gid is None or not _root():
        return
    try:
        subprocess.run(_as_identity([sys.executable, "-I", "-c", "import os,signal\ntry:\n os.kill(-1,signal.SIGKILL)\nexcept ProcessLookupError:\n pass"],
                                    {"user": gid, "group": gid, "extra_groups": []}, {"PATH": "/usr/bin:/bin"}),
                       cwd="/", env={}, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"could not end the build's processes: {type(e).__name__}") from e


def _size(dst: pathlib.Path) -> tuple[int, int]:
    n = b = 0
    for dirpath, _, filenames in os.walk(dst):
        for f in filenames:
            try:
                st = os.lstat(os.path.join(dirpath, f))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                n += 1
                b += st.st_size
    return n, b


def _write_record(dst: pathlib.Path, rec: dict) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    rec = dict(rec)
    if isinstance(rec.get("log"), list):
        text = "\n".join(rec["log"])
        rec["log"] = text[-LOG_MAX:] if len(text) > LOG_MAX else text
    # The layer belongs to the build's own code while it runs, and this runs as root. A name it could not have
    # guessed, which must not exist yet: a fixed one could be a link it planted, and root's write would go there.
    # The rename replaces a link at the final name rather than following it.
    tmp = dst / f".hr-build.{uuid.uuid4().hex}.tmp"
    _new_in_layer(tmp, json.dumps(rec, indent=1))
    os.replace(tmp, dst / ".hr-build.json")


def _build(env_id: str, n: int, slug: str, activate: bool, spec: dict | None = None) -> None:
    spec = spec or {}
    pip_specs, npm_specs, apt_specs = clean_specs(spec.get("pip")), clean_specs(spec.get("npm")), clean_specs(spec.get("apt"))
    want_py = str(spec.get("python") or "")   # the node major is the box's one; recorded, not chosen
    src, dst = source_dir(env_id), version_dir(env_id, n)
    started = int(time.time())
    log: list[str] = []
    rec = {"version": n, "status": "building", "started_at": started, "finished_at": None, "error": "",
           "packages": [], "files": 0, "bytes": 0, "log": log, "runtime": {}, "stage": "starting",
           "declared": {"pip": pip_specs, "npm": npm_specs, "apt": apt_specs}}

    def flush() -> None:
        """The record on disk IS what the owner sees while the build runs: written as each step ends."""
        try:
            _write_record(dst, rec)
        except OSError:
            pass

    def stage(name: str) -> None:
        rec["stage"] = name
        flush()

    try:
        _claim(env_id)
        gid = env_gid(env_id)
        if dst.exists():
            shutil.rmtree(dst)
        _write_record(dst, rec)
        if gid is not None:
            os.chown(dst.parent, 0, gid)
            os.chmod(dst.parent, 0o750)
        deadline = time.time() + BUILD_TIMEOUT
        env = _tool_env()
        stage("copying files")
        # The count and the copy are one reading of the tree: a source write waits here, so a version
        # holds one whole state of the source and the log counts what this build actually copied.
        with _source_lock(env_id):
            log.append(f"copying the project ({source_stat(env_id)['count']} files)")
            shutil.copytree(src, dst, symlinks=False, dirs_exist_ok=True,
                            ignore=lambda d, names: [x for x in names if x in NOT_COPIED])
        as_build = _build_as(env_id)
        with tempfile.TemporaryDirectory(prefix="hr-env-build-") as scratch:
            env["HOME"] = env["TMPDIR"] = scratch
            env["npm_config_cache"] = os.path.join(scratch, "npm-cache")
            if apt_specs:
                # apt and dpkg -x run as root, unpacking under this tree: first, while root owns all of it
                # and nothing of the project has run. After pip, whose build hooks are the project's own
                # code, apt/ could be a link, and root would unpack wherever it pointed.
                stage("system packages")
                _apt_into_layer(log, dst, apt_specs, env, scratch, deadline, flush)
            if as_build:
                # pip, npm and setup.sh run the project's and its packages' own code: as the
                # environment's identity, which owns this layer and the scratch and nothing else.
                _own(dst, gid, gid)
                os.chown(scratch, gid, gid)
            if pip_specs or (dst / "requirements.txt").is_file() or (dst / "pyproject.toml").is_file():
                stage("python packages")
                # The interpreter the owner chose, when the box has it; the image's python3 otherwise.
                python = (shutil.which(f"python{want_py}", path=env.get("PATH")) if want_py else None) \
                    or shutil.which("python3", path=env.get("PATH")) or "python3"
                _run(log, [python, "-m", "venv", ".venv"], str(dst), env, deadline, as_build, flush)
                pip = str(dst / ".venv" / "bin" / "pip")
                if (dst / "requirements.txt").is_file():
                    _run(log, [pip, "install", "-r", "requirements.txt"], str(dst), env, deadline, as_build, flush)
                if (dst / "pyproject.toml").is_file():
                    _run(log, [pip, "install", "."], str(dst), env, deadline, as_build, flush)
                if pip_specs:
                    _run(log, [pip, "install", *pip_specs], str(dst), env, deadline, as_build, flush)
                try:
                    rec["runtime"]["python"] = subprocess.run([str(dst / ".venv" / "bin" / "python"), "-c", "import platform; print(platform.python_version())"],
                                                              capture_output=True, text=True, timeout=30, env=env, **as_build).stdout.strip()
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if npm_specs or (dst / "package.json").is_file():
                stage("node packages")
                npm = shutil.which("npm", path=env.get("PATH")) or "npm"
                if (dst / "package.json").is_file():
                    _run(log, [npm, "ci" if (dst / "package-lock.json").is_file() else "install", "--no-audit", "--no-fund"],
                         str(dst), env, deadline, as_build, flush)
                if npm_specs:
                    if not (dst / "package.json").is_file():
                        # After pip, whose hooks are the project's code: a dangling link here reads as absent.
                        _new_in_layer(dst / "package.json", json.dumps({"name": slug or "environment", "version": "0.0.0", "private": True}, indent=2) + "\n",
                                      gid if as_build else None, gid if as_build else None)
                    _run(log, [npm, "install", "--no-audit", "--no-fund", "--save", *npm_specs], str(dst), env, deadline, as_build, flush)
                try:
                    rec["runtime"]["node"] = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=10, env=env).stdout.strip().lstrip("v")
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if (dst / "setup.sh").is_file():
                stage("setup.sh")
                _run(log, ["bash", "setup.sh"], str(dst), {**env, "ENV_ROOT": str(dst)}, deadline, as_build, flush)
            stage("finishing")
            rec["packages"] = _packages(dst, env, as_build)
            _end_build_processes(gid)
            if (dst / "apt").is_dir():
                rec["packages"] += _apt_packages(dst)
        _read_only(dst, gid)
        rec["files"], rec["bytes"] = _size(dst)
        rec["status"], rec["finished_at"], rec["stage"] = "ready", int(time.time()), ""
        log.append(f"ready: {rec['files']} files, {len(rec['packages'])} packages, {int(time.time()) - started}s")
        if activate:
            # The record is the build's last word, so what the build promised is in place before it
            # says ready. It used to be written first: a reader that waited for "ready" and started
            # a turn at once found no active version in between (issue #401; a CI run met it on a
            # slow disk, 2026-10-05). If the last steps fail, the active version is what it was.
            was = active_version(env_id)
            try:
                _point_active(env_id, n)
                ensure_mount(env_id, slug)
                _write_record(dst, rec)
            except Exception:
                _point_active(env_id, was)
                raise
        else:
            _write_record(dst, rec)
    except Exception as e:  # noqa: BLE001 — the record IS the report; nothing else sees this thread
        try:
            _end_build_processes(env_gid(env_id))
        except Exception:  # noqa: BLE001 — reported by the failure already being reported
            pass
        rec["status"], rec["finished_at"], rec["error"], rec["stage"] = "failed", int(time.time()), str(e)[:500], ""
        log.append(f"failed: {e}")
        try:
            _write_record(dst, rec)
        except OSError:
            pass
    finally:
        with _builds_lock:
            _builds.pop(f"{env_id}:{n}", None)


def start_build(env_id: str, n: int, slug: str, activate: bool = True, spec: dict | None = None) -> dict:
    if not source_dir(env_id).is_dir():
        # Declared packages are content: an environment of packages alone builds from an empty source.
        if not any(clean_specs((spec or {}).get(m)) for m in ("pip", "npm", "apt")):
            raise HTTPException(409, "the environment has no files yet")
        _source(env_id)
    key = f"{env_id}:{n}"
    # A build that has said ready or failed is over, though its thread takes a moment more to end. A build started the
    # moment its record says so waits for that moment, and is not refused.
    with _builds_lock:
        others = [(k, t) for k, t in _builds.items() if k.startswith(env_id + ":")]
    for k, t in others:
        if (build_record(env_id, int(k.rsplit(":", 1)[1])) or {}).get("status") in ("ready", "failed"):
            t.join(2)
    with _builds_lock:
        if key in _builds and _builds[key].is_alive():
            raise HTTPException(409, "that version is already building")
        for k, t in _builds.items():
            if k.startswith(env_id + ":") and t.is_alive():
                raise HTTPException(409, "another version of this environment is building")
        t = threading.Thread(target=_build, args=(env_id, n, slug, activate, spec), daemon=True, name=f"env-build-{key}")
        _builds[key] = t
        t.start()
    return {"version": n, "status": "building"}


def _point_active(env_id: str, n: int | None) -> None:
    """Make version n the environment's active one; None leaves it with none."""
    link = active_link(env_id)
    if n is None:
        link.unlink(missing_ok=True)
        return
    tmp = link.with_name("active.tmp")
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    os.symlink(os.path.join("versions", str(n)), tmp)
    os.replace(tmp, link)                      # atomic: a session mid-turn sees the old or the new, never neither


def activate_version(env_id: str, n: int, slug: str) -> dict:
    dst = version_dir(env_id, n)
    rec = build_record(env_id, n)
    if not dst.is_dir() or not rec or rec.get("status") != "ready":
        raise HTTPException(409, f"version {n} is not a finished build")
    _point_active(env_id, n)
    ensure_mount(env_id, slug)
    return {"version": n, "status": "ready", "path": mount_path(slug)}


def ensure_mount(env_id: str, slug: str) -> str:
    """The path sessions are told, as a link to the environment's active version. Created on the
    container's rootfs, so it is remade after a restart; idempotent."""
    if not slug_ok(slug):
        raise HTTPException(400, "environment slug is not a path segment")
    if active_version(env_id) is None:
        raise HTTPException(409, "the environment has no built version")
    os.makedirs(ENV_MOUNT, mode=0o751, exist_ok=True)
    try:
        os.chmod(ENV_MOUNT, 0o751)
    except OSError:
        pass
    target = str(active_link(env_id))
    link = mount_path(slug)
    try:
        if os.readlink(link) == target:
            return link
    except OSError:
        pass
    tmp = link + ".tmp"
    if os.path.lexists(tmp):
        os.unlink(tmp)
    os.symlink(target, tmp)
    os.replace(tmp, link)
    return link


def drop_mount(slug: str, env_id: str = "") -> None:
    """Take the path down. Given the environment, only while the path is still that environment's:
    a deleted environment's name is free at once, and another environment may hold it by the time
    this one is removed for good."""
    base = os.path.realpath(ENV_MOUNT)
    link = os.path.normpath(os.path.join(base, str(slug or "")))
    if not slug_ok(slug) or not link.startswith(base + os.sep):
        raise HTTPException(400, "environment slug is not a path segment")
    if not os.path.islink(link):
        return
    if env_id and os.readlink(link) != str(active_link(env_id)):
        return
    os.unlink(link)


def delete_environment(env_id: str, slug: str = "") -> dict:
    if slug:
        drop_mount(slug, env_id)
    with _source_lock(env_id):
        d = env_dir(env_id)
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
        _source_totals.pop(str(source_dir(env_id)), None)
    return {"id": env_id, "deleted": True}


# ── the turn ────────────────────────────────────────────────────────────────────────────────────
def resolve(spec: dict | None) -> dict | None:
    """What a turn's environment is on this box: the link at the path the agent is told (made if
    the container restarted), the version behind it, the entry the owner declared. None when the
    turn has no environment; 409 when the environment has nothing built."""
    if not spec:
        return None
    env_id, slug = _check_id(spec.get("id")), str(spec.get("slug") or "")
    link = ensure_mount(env_id, slug)
    if not pathlib.Path(link).resolve().is_dir():
        raise HTTPException(409, "the environment's active version is missing on disk")
    return {"id": env_id, "slug": slug, "path": link, "version": active_version(env_id),
            "entry": str(spec.get("entry") or "")}


def apply_env(env: dict, applied: dict | None) -> None:
    """The variables that make the layer's interpreter and packages the ones an agent runs:
    PROJECT_ROOT, the venv first on PATH (so `python3` is the venv's), the project on PYTHONPATH
    (so `from scripts.lib import x` works from anywhere), node_modules on NODE_PATH."""
    if not applied:
        return
    link = applied["path"]
    real = pathlib.Path(link).resolve()
    env["PROJECT_ROOT"] = link
    env["HR_ENVIRONMENT"] = link
    env["PYTHONPATH"] = link + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    path_add = []
    if (real / ".venv" / "bin").is_dir():
        path_add.append(os.path.join(link, ".venv", "bin"))
        env["VIRTUAL_ENV"] = os.path.join(link, ".venv")
    if (real / "node_modules" / ".bin").is_dir():
        path_add.append(os.path.join(link, "node_modules", ".bin"))
    if (real / "node_modules").is_dir():
        env["NODE_PATH"] = os.path.join(link, "node_modules") + (":" + env["NODE_PATH"] if env.get("NODE_PATH") else "")
    if (real / "apt").is_dir():
        apt = os.path.join(link, "apt")
        path_add += [os.path.join(apt, "usr", "bin"), os.path.join(apt, "usr", "local", "bin"), os.path.join(apt, "bin")]
        arch = _ARCH_DIRS.get({"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine(), ""), "")
        libs = [os.path.join(apt, "usr", "lib"), os.path.join(apt, "lib")] + ([os.path.join(apt, "usr", "lib", arch), os.path.join(apt, "lib", arch)] if arch else [])
        env["LD_LIBRARY_PATH"] = ":".join(libs + ([env["LD_LIBRARY_PATH"]] if env.get("LD_LIBRARY_PATH") else []))
    if path_add:
        env["PATH"] = ":".join(path_add + [env.get("PATH", "")])


def apply_to_turn(env: dict, spec: dict | None) -> dict | None:
    """resolve + apply_env in one call, for a caller that has no doc to write first."""
    applied = resolve(spec)
    apply_env(env, applied)
    return applied


def doc_section(applied: dict | None) -> list[str]:
    """The lines the agent's instruction file carries for its environment: where the project is,
    that it is read-only and shared, where to write, and how it is run when the owner said."""
    if not applied:
        return []
    path = applied["path"]
    lines = ["## Project environment", "",
             f"The project `{applied['slug']}` is at `{path}` (also `$PROJECT_ROOT`). It is READ-ONLY and shared "
             "with other sessions: its files are complete and its dependencies are already installed "
             "(its Python virtualenv and node_modules are on your PATH; `python3` and `node` from your "
             "shell use them), so do not install packages or copy the project to start. Do not try to "
             "write under it: write every output, log and scratch file to your working directory, and "
             "copy a project file there first if you need to change it. Run the project's scripts by "
             f"their absolute path (for example `python3 {path}/<script>.py`) with your working directory "
             "as the current directory, so relative outputs land where the user sees them."]
    if applied.get("entry"):
        lines += ["", f"How the project is run: `{applied['entry']}`"]
    lines.append("")
    return lines


# ── routes (internal: the gateway drives these; the write-wall middleware in server.py guards them) ──
@router.get("/environments/{env_id}/tree")
def r_tree(env_id: str) -> dict:
    return {"entries": tree(env_id), **source_stat(env_id)}


@router.get("/environments/{env_id}/source")
def r_read(env_id: str, path: str) -> Response:
    data, ctype = read_file(env_id, path)
    return Response(content=data, media_type=ctype)


@router.put("/environments/{env_id}/source")
async def r_write(env_id: str, path: str, request: Request) -> dict:
    data = await request.body()
    # Off the event loop, as the import is: a write waits for the source lock while a build
    # snapshots the source, and the runner answers every turn from this one loop.
    return await asyncio.to_thread(write_file, env_id, path, data)


@router.post("/environments/{env_id}/mkdir")
def r_mkdir(env_id: str, path: str) -> dict:
    return make_dir(env_id, path)


@router.delete("/environments/{env_id}/source")
def r_delete(env_id: str, path: str) -> dict:
    return delete_path(env_id, path)


@router.post("/skills/fetch")
async def r_skill_fetch(request: Request, url: str = "", ref: str = "", path: str = "") -> dict:
    if not url:
        raise HTTPException(400, "skill source url is required")
    return await asyncio.to_thread(fetch_git_skill, url, ref, path=path,
                                   pin=str(request.query_params.get("git_pin") or ""))


@router.post("/environments/{env_id}/import")
async def r_import(env_id: str, request: Request, replace: int = 0, git_url: str = "", git_ref: str = "") -> dict:
    # The clone, the extraction and the wait for the source lock all run in a worker thread. Called
    # here directly they ran on the event loop the runner answers every turn from, so a git import
    # froze the whole runner for as long as the clone took (its /healthz answered in 4.3 s during
    # a 4.6 s import of django; a clone may take up to ten minutes).
    if git_url:
        # git_pin: host:port:address the gateway classified, on a shared deployment (_git_pin_args)
        return await asyncio.to_thread(import_git, env_id, git_url, git_ref, replace=bool(replace),
                                       pin=str(request.query_params.get("git_pin") or ""))
    fd, spool = tempfile.mkstemp(prefix="hr-env-import-")
    try:
        with os.fdopen(fd, "wb") as out:
            async for chunk in request.stream():
                if chunk:
                    out.write(chunk)
        return await asyncio.to_thread(import_archive, env_id, spool, replace=bool(replace))
    finally:
        try:
            os.unlink(spool)
        except OSError:
            pass


@router.get("/environments/runtimes")
def r_runtimes() -> dict:
    return runtimes()


@router.get("/environments/packages/check")
def r_check_package(manager: str, spec: str) -> dict:
    return check_package(manager, spec)


@router.get("/environments/packages/installed")
def r_apt_installed(spec: str) -> dict:
    return apt_installed(spec)


@router.post("/environments/{env_id}/build")
async def r_build(env_id: str, version: int, slug: str, request: Request, activate: int = 1) -> dict:
    if not slug_ok(slug):
        raise HTTPException(400, "environment slug is not a path segment")
    raw = await request.body()
    try:
        spec = json.loads(raw) if raw else {}
    except ValueError:
        raise HTTPException(400, "the build body is not JSON")
    # in a thread: it may wait a moment for the last build's thread to end
    return await asyncio.to_thread(start_build, env_id, int(version), slug, bool(activate), spec if isinstance(spec, dict) else {})


@router.get("/environments/{env_id}/build")
def r_build_status(env_id: str, version: int) -> dict:
    rec = read_build(env_id, int(version))
    if not rec:
        raise HTTPException(404, "no such build")
    return rec


@router.get("/environments/{env_id}/versions")
def r_versions(env_id: str) -> dict:
    return {"versions": versions(env_id), "active": active_version(env_id)}


@router.post("/environments/{env_id}/activate")
def r_activate(env_id: str, version: int, slug: str) -> dict:
    return activate_version(env_id, int(version), slug)


@router.delete("/environments/{env_id}")
def r_delete_env(env_id: str, slug: str = "") -> dict:
    return delete_environment(env_id, slug)


@router.delete("/environments/{env_id}/mount")
def r_unmount_env(env_id: str, slug: str) -> dict:
    """A deleted environment, kept for 30 days: its files stay, its path goes."""
    drop_mount(slug, env_id)
    return {"id": env_id, "mounted": False}


@router.get("/environments/{env_id}")
def r_get(env_id: str) -> JSONResponse:
    return JSONResponse({"id": env_id, "source": source_stat(env_id), "versions": versions(env_id),
                         "active": active_version(env_id), "root": ENV_ROOT})
