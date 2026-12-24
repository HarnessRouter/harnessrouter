"""Files in a session's folder: written whole or not at all.

Standard library only: a driver imports this in its base's own environment."""
from __future__ import annotations

import contextlib
import errno
import os
import shutil
import stat
import sys
import uuid

DIR_NOFOLLOW = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def dir_fd(base: str, parts: list[str], make: bool = False) -> int:
    """An fd on the folder `base`/`parts`; `make` creates what is missing."""
    # one plain folder at a time: anything else on the way is an OSError
    fd = os.open(base, DIR_NOFOLLOW)
    try:
        for name in parts:
            try:
                nxt = os.open(name, DIR_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError:
                if not make:
                    raise
                os.mkdir(name, 0o755, dir_fd=fd)
                nxt = os.open(name, DIR_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


def parts_of(rel) -> list[str]:
    """The names of a plain relative path; OSError for anything else (absolute, empty, a dot name, `..`)."""
    parts = str(rel).split("/")
    if any(p in ("", ".", "..") or "\0" in p for p in parts):
        raise OSError(errno.EINVAL, "not a plain path", str(rel))
    return parts


def under(root, path) -> str:
    """`path` as a plain path from `root`, read off its text. OSError outside it."""
    rel = os.path.relpath(os.path.abspath(path), os.path.abspath(root))
    parts_of(rel)
    return rel


def skipped(what: str, why: BaseException) -> None:
    """The one line a change that was left out gets in the turn's log. No path: a name can say what a person made."""
    code = errno.errorcode.get(getattr(why, "errno", 0) or 0, "")
    print(f"[files] skipped: {what} ({type(why).__name__}{' ' + code if code else ''})", file=sys.__stderr__, flush=True)


def put(root, rel, data) -> None:
    """Write `data` (text, bytes, or an open binary file) as root/rel: whole, or not at all. A file written again
    keeps its permissions."""
    parts = parts_of(rel)
    folder = dir_fd(str(root), parts[:-1], make=True)
    tmp = f".hr-put-{uuid.uuid4().hex[:8]}"
    try:
        out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=folder)
        with os.fdopen(out, "wb") as f:
            if hasattr(data, "read"):
                shutil.copyfileobj(data, f, 1 << 20)
            else:
                f.write(data.encode("utf-8") if isinstance(data, str) else data)
            f.flush()
            with contextlib.suppress(OSError):
                was = os.stat(parts[-1], dir_fd=folder, follow_symlinks=False)
                if stat.S_ISREG(was.st_mode):
                    os.fchmod(f.fileno(), stat.S_IMODE(was.st_mode) & 0o777)
        os.replace(tmp, parts[-1], src_dir_fd=folder, dst_dir_fd=folder)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp, dir_fd=folder)
        os.close(folder)
