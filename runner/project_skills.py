"""The skills of the person's own project, for the bases that are told which folders to read skills from.

Kimi Code and Mistral Vibe find a project's skills by themselves only in some starts: Kimi not once a skills folder is
named for it (`--skills-dir`, given whenever the harness has a skill), Vibe not in a project it was not told to trust,
which is how a turn starts it. So the runner hands those skills over by name, as it does for pi.

What is named is a copy, new every turn, in a folder of the runner's own (COPIES, in HOME, which every turn starts and
ends by emptying). Both programs read everything a named folder holds, and the copy holds skills only: a folder with a
SKILL.md and the files in it. Settings, hooks and tools that lie beside a skill are not skills and stay where they are.
A skill is copied whole or not at all, and only plain files and folders are. What is left out is said in one line.

Read are the folders these programs read in a project themselves, nowhere else (ROOTS), in their order. The harness's
own skills are named first by the caller: both programs keep the first of two skills with one name.

Standard library only, and the same file in the hosted runner and in open source."""
from __future__ import annotations

import collections
import errno
import os
import shutil
import stat

COPIES = ".harness/home/project-skills"

# Kimi Code 2.0.0 reads both, Mistral Vibe 3.0.2 (trusted) its own first. Each root gets a copy of its own, so their order
# stays theirs.
ROOTS = {
    "kimi": (".kimi-code/skills", ".agents/skills"),
    "vibe": (".vibe/skills", ".agents/skills"),
}
# Kimi also reads a skill that is a single Markdown file in the skills folder, and one in a folder that only groups skills
SINGLE_FILES_AND_GROUPS = ("kimi",)

MAX_FILE = 2 * 1024 * 1024          # one file, as for a skill the harness has
MAX_SKILL = 8 * 1024 * 1024         # one skill's files together
MAX_ALL = 32 * 1024 * 1024          # all copies of a turn
MAX_FILES = 300                     # files and folders in one skill
MAX_SKILLS = 100                    # skills in a turn
MAX_LOOKED_AT = 5000                # names looked at in a turn, whatever they are
MAX_DEPTH = 8                       # folders below a skills folder; Kimi's own limit
NOT_COPIED = ("node_modules", "__pycache__")       # beside every name that starts with a dot

_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


class _Unfit(Exception):
    """This skill is left out; the text says why, without a name of the person's."""


class _Full(Exception):
    """A limit of the whole turn is reached: nothing more is copied."""


class _Turn:
    def __init__(self) -> None:
        self.looked_at = self.skills = self.size = 0

    def names(self, fd: int) -> list[str]:
        """The names in the folder `fd`, in order. Counted while they are read, so a very large folder ends the copying
        instead of being held in memory."""
        out = []
        try:
            with os.scandir(fd) as entries:
                for e in entries:
                    self.looked_at += 1
                    if self.looked_at > MAX_LOOKED_AT:
                        raise _Full(f"more than {MAX_LOOKED_AT} names")
                    out.append(e.name)
        except OSError:
            raise _Unfit("a folder that cannot be read") from None
        return sorted(out)


def _open_dir(dfd: int, name: str) -> int:
    try:
        return os.open(name, _DIR, dir_fd=dfd)
    except OSError as e:
        raise _Unfit("not a plain folder" if e.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK) else
                     "a folder that cannot be read") from None


def _open_cwd(cwd: str) -> int:
    return os.open(cwd, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)


def _open_path(cwd: str, rel: str, open_cwd) -> int:
    """The folder `rel` of the project `cwd`, one name at a time."""
    fd = open_cwd(cwd)
    try:
        for name in rel.split("/"):
            nxt = os.open(name, _DIR, dir_fd=fd)
            os.close(fd)
            fd = nxt
    except BaseException:
        os.close(fd)
        raise
    return fd


def _kind(dfd: int, name: str) -> str:
    """"dir", "file" or "other"; "" when it is gone."""
    try:
        mode = os.stat(name, dir_fd=dfd, follow_symlinks=False).st_mode
    except OSError:
        return ""
    return "dir" if stat.S_ISDIR(mode) else "file" if stat.S_ISREG(mode) else "other"


def _read(dfd: int, name: str) -> tuple[bytes, int]:
    """(what the file holds, the mode of its copy), judged by the opened file and never by its name."""
    try:
        fd = os.open(name, _READ, dir_fd=dfd)
    except OSError as e:
        raise _Unfit("not a plain file" if e.errno in (errno.ELOOP, errno.EMLINK, errno.ENXIO) else
                     "a file that cannot be read") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise _Unfit("not a plain file")
        if st.st_size > MAX_FILE:
            raise _Unfit("a file too large")
        data = b""
        while len(data) <= MAX_FILE:
            try:
                piece = os.read(fd, MAX_FILE + 1 - len(data))
            except OSError:
                raise _Unfit("a file that cannot be read") from None
            if not piece:
                return data, 0o755 if st.st_mode & stat.S_IXUSR else 0o644
            data += piece
        raise _Unfit("a file too large")          # it grew while it was read
    finally:
        os.close(fd)


def _write(dfd: int, name: str, data: bytes, mode: int) -> None:
    fd = os.open(name, _NEW, 0o600, dir_fd=dfd)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        os.fchmod(f.fileno(), mode)


def _make_dir(dfd: int, name: str) -> int:
    """The folder `name`, made when it is not there: a descriptor."""
    try:
        os.mkdir(name, 0o755, dir_fd=dfd)
    except FileExistsError:
        pass
    fd = os.open(name, _DIR, dir_fd=dfd)
    os.fchmod(fd, 0o755)
    return fd


def _gather(turn: _Turn, fd: int, depth: int, path: tuple[str, ...], out: list, size: list[int]) -> None:
    """Every file and folder of the skill open on `fd`, into `out` as (path, None for a folder or (data, mode))."""
    if depth > MAX_DEPTH:
        raise _Unfit("folders too deep")
    for name in turn.names(fd):
        if name.startswith(".") or name in NOT_COPIED:
            continue
        if len(out) >= MAX_FILES:
            raise _Unfit("too many files")
        kind = _kind(fd, name)
        if kind == "dir":
            out.append(((*path, name), None))
            sub = _open_dir(fd, name)
            try:
                _gather(turn, sub, depth + 1, (*path, name), out, size)
            finally:
                os.close(sub)
        elif kind == "file":
            data, mode = _read(fd, name)
            size[0] += len(data)
            if size[0] > MAX_SKILL:
                raise _Unfit("too large")
            out.append(((*path, name), (data, mode)))
        elif kind:
            raise _Unfit("not a plain file")


def _place(turn: _Turn, to: int, items: list, size: int) -> None:
    """The gathered skill under `to`. Read whole before the first byte is written, so half a skill never stands there."""
    if turn.skills >= MAX_SKILLS:
        raise _Full(f"more than {MAX_SKILLS} skills")
    if turn.size + size > MAX_ALL:
        raise _Full("the skills are too large together")
    turn.skills += 1
    turn.size += size
    for path, what in items:
        fd = os.dup(to)
        try:
            for name in path[:-1]:
                nxt = _make_dir(fd, name)
                os.close(fd)
                fd = nxt
            if what is None:
                os.close(_make_dir(fd, path[-1]))
            else:
                _write(fd, path[-1], *what)
        finally:
            os.close(fd)


def _walk(turn: _Turn, fd: int, to: int, wide: bool, depth: int, path: tuple[str, ...], left_out: list[str]) -> None:
    """The skills in the folder open on `fd` (a skills folder, or with `wide` one that groups skills), copied under `to`."""
    for name in turn.names(fd):
        if name.startswith(".") or name in NOT_COPIED:
            continue
        kind = _kind(fd, name)
        try:
            if kind == "dir":
                sub = _open_dir(fd, name)
                try:
                    if _kind(sub, "SKILL.md"):
                        items, size = [((*path, name), None)], [0]
                        _gather(turn, sub, depth + 1, (*path, name), items, size)
                        _place(turn, to, items, size[0])
                    elif wide and depth < MAX_DEPTH:
                        _walk(turn, sub, to, wide, depth + 1, (*path, name), left_out)
                finally:
                    os.close(sub)
            elif kind == "file" and wide and not path and name.endswith(".md") and name != "SKILL.md":
                data, mode = _read(fd, name)
                _place(turn, to, [((name,), (data, mode))], len(data))
            elif kind == "other":
                raise _Unfit("not a plain file or folder")
        except _Unfit as e:
            left_out.append(f"a skill, whole: {e}")


def _fresh(cwd: str, open_cwd) -> int:
    """COPIES made new and empty: a descriptor. What stood at its name goes first, by name."""
    *way, last = COPIES.split("/")
    fd = _open_path(cwd, "/".join(way), open_cwd)
    try:
        kind = _kind(fd, last)
        if kind == "dir":
            shutil.rmtree(last, dir_fd=fd)
        elif kind:
            os.unlink(last, dir_fd=fd)
        return _make_dir(fd, last)
    finally:
        os.close(fd)


def _copy_root(turn: _Turn, base: int, cwd: str, root: str, wide: bool, open_cwd) -> str:
    """The skills of one skills folder, copied: the copy's path."""
    name = root.split("/")[0].lstrip(".")
    left_out: list[str] = []
    to = _make_dir(base, name)
    try:
        try:
            fd = _open_path(cwd, root, open_cwd)
        except OSError:
            left_out.append("the whole folder: not a plain folder that can be read")
            return os.path.join(cwd, COPIES, name)
        try:
            _walk(turn, fd, to, wide, 0, (), left_out)
        except _Unfit as e:
            left_out.append(f"the whole folder: {e}")
        except _Full as e:
            left_out.append(f"every further skill: {e}")
        finally:
            os.close(fd)
    finally:
        os.close(to)
        for why, n in collections.Counter(left_out).items():
            print(f"[project-skills] {root}: left out: {why}" + (f" ({n} times)" if n > 1 else ""), flush=True)
    return os.path.join(cwd, COPIES, name)


def copy(cwd: str, backend: str, open_cwd=_open_cwd) -> list[str]:
    """The folders to name for `backend`, copied new from the project `cwd`, in the order the program reads the
    originals; [] when the project has none of its skills folders. A copy may be empty: it is named all the same, so the
    program does not look for the project's folders by itself, and where copying failed a folder that is not there is
    named, for the same reason. `open_cwd` opens the project's folder: the hosted runner has its own way to."""
    roots = [r for r in ROOTS.get(backend, ()) if os.path.lexists(os.path.join(cwd, r))]
    if not roots:
        return []
    turn = _Turn()
    try:
        base = _fresh(cwd, open_cwd)
        try:
            return [_copy_root(turn, base, cwd, root, backend in SINGLE_FILES_AND_GROUPS, open_cwd) for root in roots]
        finally:
            os.close(base)
    except OSError as e:
        print(f"[project-skills] none this turn: the copies could not be made ({type(e).__name__})", flush=True)
        return [os.path.join(cwd, COPIES, "none")]
