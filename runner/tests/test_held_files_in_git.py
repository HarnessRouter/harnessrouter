"""A project's own configuration files stay in its repository while a task runs: what _hold_project_config sets aside is
marked in the index, so status does not list it as deleted and a commit keeps it, and _restore_held takes back exactly the
marks the hold set. Real git, every held name of every base."""
import contextlib
import os
import pathlib
import re
import stat
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402

CASES = [(b, n) for b, names in rs._HELD_PER_BASE.items() for n in names]
FOLDERS = {".opencode", ".kilo", ".kilocode"}


def git(ws, *args, ok=True):
    env = {"PATH": os.environ["PATH"], "HOME": str(ws), "GIT_CONFIG_NOSYSTEM": "1"}
    r = subprocess.run(["git", "-C", str(ws), "-c", "user.name=p", "-c", "user.email=p@example.com", *args],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0 or not ok, r.stderr
    return r.stdout


def flags(ws):
    return {line[2:]: line[0] for line in git(ws, "ls-files", "-t").splitlines()}


def file_of(name):
    return f"{name}/agent/ä b.md" if name in FOLDERS else name


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    monkeypatch.setattr(rs, "_HELD_WAIT", 0.01)
    w = tmp_path / "ws"
    w.mkdir()
    git(w, "init", "-q", "-b", "main")
    rs._write_gitignore(w / ".gitignore")      # as every workspace has it: what is held must not enter a commit either
    (w / "a.txt").write_text("one\n")
    for _b, name in CASES:
        f = w / file_of(name)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"committed {name}\n")
    git(w, "add", "-A")
    git(w, "commit", "-qm", "base")
    return w


def in_commit(ws, name, rev="HEAD"):
    return git(ws, "show", f"{rev}:{file_of(name)}", ok=False)


@pytest.mark.parametrize("backend,name", CASES)
@pytest.mark.parametrize("commit", [("commit", "-qam", "x"), None])
def test_a_commit_during_the_turn_keeps_the_project_s_files(ws, backend, name, commit):
    assert rs._hold_project_config(str(ws), backend)
    assert not (ws / name).exists()
    assert git(ws, "status", "--porcelain") == ""
    (ws / "a.txt").write_text("two\n")
    if commit:
        git(ws, *commit)
    else:
        git(ws, "add", "-A")
        git(ws, "commit", "-qm", "x")
    assert git(ws, "diff", "--name-only", "HEAD~1", "HEAD") == "a.txt\n"
    rs._restore_held(str(ws))
    assert in_commit(ws, name) == (ws / file_of(name)).read_text() == f"committed {name}\n"
    assert git(ws, "status", "--porcelain") == ""
    assert set(flags(ws).values()) == {"H"}
    assert os.listdir(ws / ".harness/held") == []


@pytest.mark.parametrize("backend", list(rs._HELD_PER_BASE))
def test_the_person_s_own_edits_are_still_theirs_after_the_turn(ws, backend):
    name = rs._HELD_PER_BASE[backend][0]
    f = ws / file_of(name)
    f.write_text("staged\n")
    git(ws, "add", str(f))
    f.write_text("not staged\n")
    before = git(ws, "status", "--porcelain"), git(ws, "diff"), git(ws, "diff", "--cached")
    rs._hold_project_config(str(ws), backend)
    rs._restore_held(str(ws))
    assert (git(ws, "status", "--porcelain"), git(ws, "diff"), git(ws, "diff", "--cached")) == before


def test_a_file_the_person_told_git_to_skip_stays_skipped(ws):
    git(ws, "update-index", "--skip-worktree", "opencode.json")
    rs._hold_project_config(str(ws), "opencode")
    assert flags(ws)["opencode.jsonc"] == "S"
    rs._restore_held(str(ws))
    assert flags(ws)["opencode.json"] == "S"
    assert flags(ws)["opencode.jsonc"] == "H"


def test_a_file_git_was_told_to_skip_never_follows_git(two):
    git(two, "update-index", "--skip-worktree", OC)
    rs._hold_project_config(str(two), "opencode")
    git(two, "checkout", "-q", "other")
    rs._restore_held(str(two))
    assert (two / OC).read_text() == f"committed {OC}\n"


@pytest.mark.parametrize("stop", ["noted", "marked", "moved"])
def test_a_runner_that_stopped_during_the_turn_is_made_good_at_the_next_start(ws, monkeypatch, stop):
    class Stop(BaseException):
        pass

    def die(*a, **k):
        raise Stop
    real_git, real_move, moved = rs._held_git, rs._move_entry, []
    if stop == "noted":
        monkeypatch.setattr(rs, "_held_git", lambda cwd, *a, **k: die() if a[0] == "update-index" else real_git(cwd, *a, **k))
    elif stop == "marked":
        monkeypatch.setattr(rs, "_move_entry", die)
    else:
        def one(src, dst):
            if moved:
                raise Stop
            moved.append(src)
            real_move(src, dst)
        monkeypatch.setattr(rs, "_move_entry", one)
    with pytest.raises(Stop):
        rs._hold_project_config(str(ws), "opencode")
    monkeypatch.setattr(rs, "_held_git", real_git)
    monkeypatch.setattr(rs, "_move_entry", real_move)
    rs._restore_held(str(ws))
    assert set(flags(ws).values()) == {"H"} and git(ws, "status", "--porcelain") == ""
    assert os.listdir(ws / ".harness/held") == []


def test_a_restore_git_refuses_is_finished_by_the_next_one(ws):
    rs._hold_project_config(str(ws), "opencode")
    (ws / ".git/index.lock").write_text("")
    rs._restore_held(str(ws))
    assert (ws / "opencode.json").exists() and flags(ws)["opencode.json"] == "S"
    (ws / ".git/index.lock").unlink()
    git(ws, "rm", "-q", "--cached", "--sparse", "opencode.jsonc")   # another set of files by the time of the next turn
    rs._restore_held(str(ws))
    rs._hold_project_config(str(ws), "opencode")
    rs._restore_held(str(ws))
    assert set(flags(ws).values()) == {"H"}


def test_a_branch_without_the_files_has_nothing_to_take_back(ws):
    git(ws, "checkout", "-qb", "other")
    git(ws, "rm", "-q", "opencode.json")
    git(ws, "commit", "-qm", "other")
    git(ws, "checkout", "-q", "main")
    rs._hold_project_config(str(ws), "opencode")
    git(ws, "checkout", "-q", "other")
    rs._restore_held(str(ws))
    assert set(flags(ws).values()) == {"H"}
    assert git(ws, "status", "--porcelain") == "" and not (ws / "opencode.json").exists()


def test_a_turn_starts_in_a_workspace_git_cannot_read(ws):
    (ws / ".git/index").write_text("not an index")
    assert rs._hold_project_config(str(ws), "opencode") == 3
    assert not (ws / "opencode.json").exists()
    assert rs._restore_held(str(ws)) == 3
    assert (ws / "opencode.json").read_text() == "committed opencode.json\n"


def test_what_an_earlier_commit_took_from_the_holding_directory_leaves_the_index(ws):
    (ws / ".harness/held").mkdir(parents=True)
    (ws / ".harness/held/opencode.json").write_text("{}")
    git(ws, "add", "-f", ".harness/held/opencode.json")
    git(ws, "commit", "-qm", "earlier")
    rs._git_ensure(str(ws))
    assert git(ws, "ls-files", ".harness/held") == ""
    assert (ws / ".harness/held/opencode.json").exists()


# ── git changes a held file during the turn ──────────────────────────────────────────────────────────────────────────

OC = "opencode.json"
IN = ".opencode/agent/ä b.md"
WAYS = {"checkout": [("checkout", "-q", "other")], "merge": [("merge", "-q", "--no-edit", "other")],
        "rebase": [("rebase", "-q", "other")], "pull": [("pull", "-q", "--no-rebase", "--no-edit", ".", "other")],
        "pull --rebase": [("pull", "-q", "--rebase", ".", "other")],
        "reset --hard": [("reset", "-q", "--hard", "other")]}


@pytest.fixture
def two(ws):
    """main and other: other has another opencode.json (now executable), no opencode.jsonc, another file in .opencode and
    a new one there."""
    git(ws, "checkout", "-qb", "other")
    (ws / OC).write_text("other's\n")
    (ws / OC).chmod(0o755)
    (ws / IN).write_text("other's\n")
    (ws / ".opencode/new").mkdir()
    (ws / ".opencode/new/n.md").write_text("other's new\n")
    git(ws, "rm", "-q", "opencode.jsonc")
    git(ws, "add", "-A")
    git(ws, "commit", "-qm", "other")
    git(ws, "checkout", "-q", "main")
    (ws / "a.txt").write_text("main's\n")
    git(ws, "commit", "-qam", "main")
    return ws


def turn(ws, *cmds, backend="opencode"):
    rs._hold_project_config(str(ws), backend)
    for c in cmds:
        git(ws, *c)
    rs._restore_held(str(ws))
    assert set(flags(ws).values()) <= {"H", "M"}
    assert os.listdir(ws / ".harness/held") == []


@pytest.mark.parametrize("way", list(WAYS))
def test_an_unchanged_file_has_git_s_version_after_the_turn(two, way):
    turn(two, *WAYS[way])
    if way == "reset --hard":                      # nothing tells it from a plain reset here, which keeps the file
        assert git(two, "status", "--porcelain") == "?? opencode.jsonc\n"
        (two / "opencode.jsonc").unlink()
    assert git(two, "status", "--porcelain") == ""
    assert (two / OC).read_text() == (two / IN).read_text() == "other's\n"
    assert (two / OC).stat().st_mode & 0o111
    assert (two / ".opencode/new/n.md").read_text() == "other's new\n"
    assert not (two / "opencode.jsonc").exists(), "a file the other side removed came back"
    before = git(two, "rev-parse", "HEAD:" + OC)
    git(two, "commit", "-qam", "next", "--allow-empty")
    assert git(two, "rev-parse", "HEAD:" + OC) == before


@pytest.mark.parametrize("way", list(WAYS))
@pytest.mark.parametrize("staged", [False, True])
def test_a_file_the_person_had_changed_is_theirs_after_the_turn(two, way, staged):
    for f in (OC, "opencode.jsonc", IN):
        (two / f).write_text("mine\n")
    if staged:
        git(two, "add", "-A")
    rs._hold_project_config(str(two), "opencode")
    for c in WAYS[way]:
        git(two, *c, ok=False)                     # git refuses some of these over a staged change, as it always does
    rs._restore_held(str(two))
    for f in (OC, "opencode.jsonc", IN):
        assert (two / f).read_text() == "mine\n"
    assert set(flags(two).values()) == {"H"}


def test_a_folder_the_other_side_removed_leaves_nothing_behind(ws):
    git(ws, "checkout", "-qb", "other")
    git(ws, "rm", "-qr", ".opencode")
    git(ws, "commit", "-qm", "other")
    git(ws, "checkout", "-q", "main")
    (ws / ".opencode/mine.md").write_text("mine\n")
    turn(ws, ("checkout", "-q", "other"))
    assert not (ws / ".opencode/agent").exists()
    assert (ws / ".opencode/mine.md").read_text() == "mine\n"
    git(ws, "checkout", "-q", "main")
    (ws / ".opencode/mine.md").unlink()
    turn(ws, ("checkout", "-q", "other"))
    assert not (ws / ".opencode").exists()


def test_a_file_of_the_person_s_own_stays_over_one_the_other_side_adds(two):
    (two / ".opencode/new").mkdir()
    (two / ".opencode/new/n.md").write_text("mine\n")
    turn(two, ("checkout", "-q", "other"))
    assert (two / ".opencode/new/n.md").read_text() == "mine\n"


@pytest.mark.parametrize("cmd", [("reset", "-q", "HEAD~1"), ("reset", "-q", "--soft", "HEAD~1")])
def test_a_reset_that_leaves_files_alone_leaves_these_alone(ws, cmd):
    """Undoing a commit but not its files: the file it added and the file it changed are in the workspace as they were."""
    git(ws, "rm", "-q", "opencode.jsonc")
    git(ws, "commit", "-qm", "without")
    (ws / "opencode.jsonc").write_text("added\n")
    (ws / OC).write_text("changed\n")
    git(ws, "add", "-A")
    git(ws, "commit", "-qm", "last")
    turn(ws, cmd)
    assert (ws / "opencode.jsonc").read_text() == "added\n"
    assert (ws / OC).read_text() == "changed\n"


def test_a_stopped_merge_can_still_be_resolved_after_the_turn(two):
    (two / OC).write_text("main's\n")
    git(two, "commit", "-qam", "main changed it too")
    rs._hold_project_config(str(two), "opencode")
    git(two, "merge", "-q", "other", ok=False)
    rs._restore_held(str(two))
    text = (two / OC).read_text()
    assert "<<<<<<<" in text and "main's" in text and "other's" in text
    assert f"UU {OC}\n" in git(two, "status", "--porcelain")
    git(two, "merge", "--abort")
    assert (two / OC).read_text() == "main's\n" and git(two, "status", "--porcelain") == ""


def test_a_merge_that_was_stopped_before_the_turn_is_as_it_was(two):
    (two / OC).write_text("main's\n")
    git(two, "commit", "-qam", "main changed it too")
    git(two, "merge", "-q", "other", ok=False)
    before = (two / OC).read_text(), git(two, "status", "--porcelain"), git(two, "ls-files", "-s")
    turn(two)
    assert ((two / OC).read_text(), git(two, "status", "--porcelain"), git(two, "ls-files", "-s")) == before


def test_a_sparse_checkout_keeps_its_choice(two):
    git(two, "sparse-checkout", "set", "--no-cone", "/*", "!/.opencode/")
    before = flags(two)
    assert before[OC] == "H" and "S" in before.values() and not (two / ".opencode").exists()
    rs._hold_project_config(str(two), "opencode")
    assert git(two, "status", "--porcelain") == ""
    git(two, "checkout", "-q", "other")
    rs._restore_held(str(two))
    assert (two / OC).read_text() == "other's\n" and not (two / ".opencode").exists()
    assert git(two, "status", "--porcelain") == ""
    assert flags(two)[OC] == "H" and {v for k, v in flags(two).items() if "opencode/" in k} == {"S"}


@pytest.mark.parametrize("kind", ["mode", "link", "eol"])
def test_what_is_not_the_same_file_byte_for_byte_counts_as_the_person_s(two, kind):
    f = two / OC
    if kind == "mode":
        git(two, "config", "core.fileMode", "false")
        f.chmod(0o755)
    elif kind == "link":
        f.unlink()
        f.symlink_to("a.txt")
        git(two, "add", OC)
        git(two, "commit", "-qm", "a link")
        git(two, "branch", "-f", "other", "HEAD~1")
    else:
        (two / ".git/info/attributes").write_text("opencode.json text eol=crlf\n")
        f.write_bytes(b"committed opencode.json\r\n")
    mine = os.readlink(f) if kind == "link" else (f.read_bytes(), stat.S_IMODE(f.stat().st_mode))
    rs._hold_project_config(str(two), "opencode")
    note = (two / ".harness/held/tracked").read_text()
    assert re.search(r"^!.*\topencode\.json$", note, re.M), note
    git(two, "checkout", "-q", "other")
    rs._restore_held(str(two))
    assert (os.readlink(f) if kind == "link" else (f.read_bytes(), stat.S_IMODE(f.stat().st_mode))) == mine


def test_a_file_the_other_side_made_a_link_stays_a_file(two):
    git(two, "checkout", "-q", "other")
    (two / OC).unlink()
    (two / OC).symlink_to("a.txt")
    git(two, "add", OC)
    git(two, "commit", "-qm", "a link")
    git(two, "checkout", "-q", "main")
    turn(two, ("checkout", "-q", "other"))
    assert not (two / OC).is_symlink() and (two / OC).read_text() == f"committed {OC}\n"


def test_git_s_version_is_written_through_no_filter(two):
    (two / ".git/config").open("a").write('[filter "up"]\n\tsmudge = tr a-z A-Z\n\tclean = cat\n')
    rs._hold_project_config(str(two), "opencode")
    git(two, "checkout", "-q", "other")
    (two / ".gitattributes").write_text("opencode.json filter=up\n")
    rs._restore_held(str(two))
    assert (two / OC).read_text() == "other's\n"


def test_only_an_id_is_handed_back_to_git(two, monkeypatch):
    real_git, real_index, asked = rs._git, rs._held_index, []

    def watched(cwd, *args, **k):
        if args[:2] == ("cat-file", "blob"):
            asked.append(args[2])
        return real_git(cwd, *args, **k)
    rs._hold_project_config(str(two), "opencode")
    git(two, "checkout", "-q", "other")
    monkeypatch.setattr(rs, "_git", watched)
    monkeypatch.setattr(rs, "_held_index", lambda *a: {
        path: [re.sub(r"[0-9a-f]{40}", "no-id", e) for e in entries] for path, entries in real_index(*a).items()})
    rs._restore_held(str(two))
    assert asked and set(asked) == {""}
    assert (two / OC).read_text() == f"committed {OC}\n"


def test_a_head_that_is_no_id_is_written_down_as_none(two, monkeypatch):
    real_git = rs._git

    def other(cwd, *args, **k):
        r = real_git(cwd, *args, **k)
        if args[0] == "rev-parse":
            r.stdout = "no-id\n"
        return r
    monkeypatch.setattr(rs, "_git", other)
    assert rs._held_note(str(two), [OC])[0].startswith("head \n!")


def test_the_set_aside_copy_stays_when_git_s_version_cannot_be_written(two, monkeypatch):
    rs._hold_project_config(str(two), "opencode")
    git(two, "checkout", "-q", "other")

    def full(*a):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(os, "replace", full)
    rs._restore_held(str(two))
    assert (two / OC).read_text() == f"committed {OC}\n"
    assert (two / IN).read_text() == "committed .opencode\n"
    assert not list(two.rglob("*.hr-*"))


def test_a_restore_that_stopped_halfway_ends_the_same(two, monkeypatch):
    rs._hold_project_config(str(two), "opencode")
    git(two, "checkout", "-q", "other")
    real, calls = rs._move_entry, []

    def once(src, dst):
        if calls:
            raise KeyboardInterrupt
        calls.append(src)
        real(src, dst)
    monkeypatch.setattr(rs, "_move_entry", once)
    with pytest.raises(KeyboardInterrupt):
        rs._restore_held(str(two))
    monkeypatch.setattr(rs, "_move_entry", real)
    rs._restore_held(str(two))
    assert git(two, "status", "--porcelain") == "" and (two / OC).read_text() == "other's\n"


# ── the mark comes off ───────────────────────────────────────────────────────────────────────────────────────────────

def test_a_lock_that_goes_away_in_time_leaves_no_mark(ws):
    rs._hold_project_config(str(ws), "opencode")
    lock = ws / ".git/index.lock"
    lock.write_text("")
    threading.Timer(0.03, lock.unlink).start()
    rs._restore_held(str(ws))
    assert set(flags(ws).values()) == {"H"}


@pytest.mark.parametrize("whose,ended,goes", [("turn", True, True), ("turn", False, False), ("before", True, False),
                                              ("after", True, False), ("pipe", True, False)])
def test_a_lock_left_behind_and_no_next_turn(ws, capsys, whose, ended, goes):
    """The last turn's processes were killed while git held the index. A lock that turn left goes once they have ended, and
    the person's next edit shows. Any other lock stays: their files are all there, git refuses every change until the lock
    is removed, the log says how many files are still marked, and the note for the next restore stays."""
    lock = ws / ".git/index.lock"
    rs._hold_project_config(str(ws), "opencode")
    os.mkfifo(lock) if whose == "pipe" else lock.write_text("")
    if whose in ("before", "after"):
        then = time.time() + (3600 if whose == "after" else -3600)
        os.utime(lock, (then, then))
    assert rs._restore_held(str(ws), time.time() if ended else 0.0) == 3
    (ws / OC).write_text("a later edit\n")
    out = capsys.readouterr().out
    if goes:
        assert not lock.exists() and "marks_left" not in out
        assert git(ws, "status", "--porcelain") == f" M {OC}\n"
        assert not (ws / ".harness/held/tracked").exists()
    else:
        assert os.path.lexists(lock)
        assert "[held] marks_left: RuntimeError: 3 file(s) still marked" in out
        assert git(ws, "status", "--porcelain") == "", "the edit is hidden while the mark stays"
        lock.unlink()
        rs._restore_held(str(ws))
        assert git(ws, "status", "--porcelain") == f" M {OC}\n", "the next restore takes the marks off, and only that"
        assert (ws / OC).read_text() == "a later edit\n"


@pytest.mark.parametrize("kind", ["pipe", "link", "long", "folder", "nonsense"])
def test_a_note_that_is_not_ours_stops_nothing(ws, tmp_path, capsys, kind):
    rs._hold_project_config(str(ws), "opencode")
    note = ws / ".harness/held/tracked"
    whole = note.read_text()
    note.unlink()
    outside = tmp_path / "outside"
    outside.write_text(whole)
    if kind == "pipe":
        os.mkfifo(note)
    elif kind == "link":
        note.symlink_to(outside)
    elif kind == "long":
        note.write_text(whole + "x" * rs._HELD_NOTE_MAX)
    elif kind == "folder":
        note.mkdir()
    else:
        note.write_text("head x\n=H 100644 zz 0\ta\n=\n\t\n=H 100644 " + "0" * 40 + " 0\t../outside\n")
    done = threading.Event()
    threading.Thread(target=lambda: (rs._restore_held(str(ws)), done.set()), daemon=True).start()
    assert done.wait(20), "the note held the runner"
    assert (ws / OC).read_text() == f"committed {OC}\n" and outside.read_text() == whole
    if kind != "nonsense":                         # not read, so no mark is taken off on its word, and the log says so
        assert flags(ws)[OC] == "S"
        assert "[held] marks_left: no note: 3 file(s)" in capsys.readouterr().out


def test_the_workspace_before_its_first_commit(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / OC).write_text("{}\n")
    git(tmp_path, "add", OC)
    turn(tmp_path, ("commit", "-qm", "first"))
    assert git(tmp_path, "show", f"HEAD:{OC}") == "{}\n" == (tmp_path / OC).read_text()


def test_only_a_sweep_that_saw_everything_end_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "_sweep_uid", lambda ws: 4242)
    monkeypatch.setattr(rs.os.path, "isdir", lambda p: True)
    monkeypatch.setattr(rs, "_turns", {"t1": {"identifier": "s", "done": False}, "t2": {"identifier": "o", "done": False}})
    clean = {"killed": 0, "left": []}
    assert rs._held_ended("w", clean, "s", "t1")
    assert not rs._held_ended("w", clean, "s"), "another turn of the session is alive"
    assert not rs._held_ended("w", {"killed": 0, "left": [7]}, "s", "t1")
    monkeypatch.setattr(rs, "_GIT_RUNNING", {"w": 1})
    assert not rs._held_ended("w", clean, "s", "t1"), "the runner's own git may hold the lock"
    monkeypatch.setattr(rs, "_GIT_RUNNING", {"w": 0})
    monkeypatch.setattr(rs, "_sweep_uid", lambda ws: None)
    assert not rs._held_ended("w", clean, "s", "t1")


# ── the runner's own empty .qwen/.env ────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def bare(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "a.txt").write_text("one\n")
    git(tmp_path, "add", "a.txt")
    git(tmp_path, "commit", "-qm", "base")
    rs._git_ensure(str(tmp_path))
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "ignore list")
    return tmp_path


def qwen(ws):
    rs._hold_project_config(str(ws), "qwen")
    rs._qwen_workspace_inert(str(ws))
    assert (ws / ".qwen/.env").read_bytes() == b""


def test_a_qwen_turn_leaves_nothing_in_a_workspace_that_had_nothing(bare):
    qwen(bare)
    rs._restore_held(str(bare))
    assert not (bare / ".qwen").exists() and git(bare, "status", "--porcelain") == ""
    assert os.listdir(bare / ".harness/held") == []


@pytest.mark.parametrize("tar", [False, True])
def test_after_a_stop_the_next_start_removes_it(bare, tar):
    qwen(bare)
    if tar:                                        # the workspace came back from an archive, on another machine
        env = bare / ".qwen/.env"
        second = int(env.stat().st_mtime)
        env.unlink()
        env.write_text("")
        os.utime(env, (second, second))
    rs._restore_held(str(bare))
    assert not (bare / ".qwen").exists()


def test_a_stop_before_the_file_is_made_leaves_nothing_either(bare, monkeypatch):
    def stop(*a, **k):
        raise KeyboardInterrupt
    real = rs._writable_dir
    monkeypatch.setattr(rs, "_writable_dir", lambda p: stop() if p.endswith(".qwen") else real(p))
    with pytest.raises(KeyboardInterrupt):
        rs._qwen_workspace_inert(str(bare))
    monkeypatch.setattr(rs, "_writable_dir", real)
    (bare / ".qwen").mkdir()
    (bare / ".qwen/.env").write_text("")           # made by someone else since
    rs._restore_held(str(bare))
    assert (bare / ".qwen/.env").exists()


@pytest.mark.parametrize("what", ["written", "same time", "touched", "replaced", "link", "folder", "committed"])
def test_a_file_the_turn_made_its_own_stays(bare, what):
    env = bare / ".qwen/.env"
    qwen(bare)
    if what == "written":
        env.write_text("KEY=1\n")
    elif what == "same time":
        made = env.stat().st_mtime_ns
        env.write_text("KEY=1\n")
        os.utime(env, ns=(made, made))
    elif what == "touched":
        os.utime(env)
    elif what in ("replaced", "link", "folder"):
        env.unlink()
        {"replaced": lambda: env.write_text(""), "link": lambda: env.symlink_to("../a.txt"), "folder": env.mkdir}[what]()
        os.utime(env, follow_symlinks=False)
    else:
        git(bare, "add", "-f", ".qwen/.env")
        git(bare, "commit", "-qm", "it")
    before = os.lstat(env)
    rs._restore_held(str(bare))
    assert os.lstat(env) == before and (bare / "a.txt").read_text() == "one\n"
    assert os.listdir(bare / ".harness/held") == []


def test_the_folder_stays_when_it_was_there_or_has_something_in_it(bare):
    (bare / ".qwen").mkdir()
    qwen(bare)
    rs._restore_held(str(bare))
    assert os.listdir(bare / ".qwen") == []
    (bare / ".qwen").rmdir()
    qwen(bare)
    (bare / ".qwen/commands.md").write_text("the turn's")
    rs._restore_held(str(bare))
    assert os.listdir(bare / ".qwen") == ["commands.md"]


@pytest.mark.parametrize("theirs", ["", "KEY=1\n"])
def test_the_person_s_own_env_file_is_back_even_an_empty_one(bare, theirs):
    (bare / ".qwen").mkdir()
    (bare / ".qwen/.env").write_text(theirs)
    qwen(bare)
    assert not (bare / ".harness/held/made").exists()
    rs._restore_held(str(bare))
    assert (bare / ".qwen/.env").read_text() == theirs


def test_without_the_note_nothing_is_removed(bare):
    qwen(bare)
    (bare / ".harness/held/made").write_text("anything")
    rs._restore_held(str(bare))
    assert (bare / ".qwen/.env").exists()


def test_when_git_cannot_say_the_next_restore_removes_it(bare):
    qwen(bare)
    index = (bare / ".git/index").read_bytes()
    (bare / ".git/index").write_text("not an index")
    rs._restore_held(str(bare))
    assert (bare / ".qwen/.env").exists()
    (bare / ".git/index").write_bytes(index)
    rs._restore_held(str(bare))
    assert not (bare / ".qwen").exists()


def test_a_commit_message_in_another_encoding_hides_no_removal(two, capsys):
    """The repository's log keeps a commit's message as it was written, and that need not be UTF-8."""
    (two.parent / "message").write_bytes(b"caf\xe9")
    turn(two, ("commit", "-q", "--allow-empty", "-F", str(two.parent / "message")), ("checkout", "-q", "other"))
    assert "go back as they were" not in capsys.readouterr().out
    assert git(two, "status", "--porcelain") == ""
    assert not (two / "opencode.jsonc").exists(), "a file the other side removed came back"


# ── the runner's own changes are made as the session ──────────────────────────────────────────────────────────────────

HELD_CHANGES = ("open", "unlink", "rmdir", "mkdir", "rename", "replace", "chmod", "utime")


def _inside_and_outside(monkeypatch, ws):
    """Every change the runner itself makes under the workspace, by whether the thread had the session's identity."""
    depth, seen = [0], {True: [], False: []}
    real_as = rs._fs_as

    @contextlib.contextmanager
    def fs_as(uid):
        assert uid == 20123
        depth[0] += 1
        try:
            with real_as(None):
                yield
        finally:
            depth[0] -= 1

    def watch(name, real):
        def call(path, *a, **k):
            if name != "open" or (a and a[0] & (os.O_WRONLY | os.O_RDWR)):
                if str(ws) in str(path):
                    seen[depth[0] > 0].append(f"{name} {os.path.relpath(str(path), ws)}")
            return real(path, *a, **k)
        return call
    monkeypatch.setattr(rs, "_SESSION_UIDS", True)
    monkeypatch.setattr(rs, "_session_uid", lambda _ws: 20123)
    monkeypatch.setattr(rs, "_in_session", lambda argv, _ws, _env=None: list(argv))
    monkeypatch.setattr(rs, "_fs_as", fs_as)
    for name in HELD_CHANGES:
        monkeypatch.setattr(os, name, watch(name, getattr(os, name)))
    return seen


def test_every_change_to_held_files_is_made_as_the_session(two, monkeypatch):
    ws = two
    seen = _inside_and_outside(monkeypatch, ws)
    for backend in rs._HELD_PER_BASE:
        rs._hold_project_config(str(ws), backend)
        git(ws, "checkout", "-q", "other")
        rs._restore_held(str(ws))
        rs._hold_project_config(str(ws), backend)
        git(ws, "checkout", "-q", "main")
        rs._restore_held(str(ws))
    done = {s.split(" ")[0] for s in seen[True]}
    assert {"open", "unlink", "rmdir", "chmod", "replace"} <= done, done
    assert seen[False] == []


@pytest.mark.parametrize("step", [
    lambda ws: rs._hold_project_config(ws, "opencode"), rs._restore_held_entries, rs._held_made_remove,
    rs._held_note_read, lambda ws: rs._held_note_write(ws, "head \n"), rs._restore_held])
def test_behind_the_wall_a_folder_without_a_session_s_user_is_left_alone(ws, monkeypatch, step):
    rs._hold_project_config(str(ws), "opencode")
    before = sorted(str(p) for p in ws.rglob("*") if ".git" not in p.parts)
    monkeypatch.setattr(rs, "_SESSION_UIDS", True)         # the folder's owner is this process, not a session's uid
    with pytest.raises(RuntimeError, match="no session's uid"):
        step(str(ws))
    assert sorted(str(p) for p in ws.rglob("*") if ".git" not in p.parts) == before


def test_when_the_switch_did_not_happen_nothing_is_written(tmp_path, monkeypatch):
    """The system answers with the identity that holds now; when that is still the runner's, the block never runs."""
    class Same:
        setfsuid = staticmethod(lambda uid: 0)
        setfsgid = staticmethod(lambda gid: 0)
    monkeypatch.setattr(rs, "_LIBC", Same)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    f = tmp_path / "f"
    f.write_text("as it was")
    with pytest.raises(RuntimeError, match="filesystem identity"):
        with rs._fs_as(20123):
            rs._held_write(str(f), b"new", 0o644)
    assert f.read_text() == "as it was" and [p.name for p in tmp_path.iterdir()] == ["f"]


# ── the folder a turn works in ──────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("sid,name", [("-rf", "-rf"), ("a/../../b", "a_.._.._b"), ("a\nb", "a_b"), ("...", "..."),
                                      ("", "_default"), ("ä b", "__b")])
def test_an_odd_identifier_names_one_folder_under_the_root(tmp_path, monkeypatch, sid, name):
    monkeypatch.setattr(rs, "WORKSPACE_ROOT", str(tmp_path))
    assert rs._ws(sid) == str(tmp_path / name)


def test_without_per_session_users_a_turn_works_in_the_folder_the_caller_names(tmp_path, monkeypatch):
    """Also one outside the root, as given."""
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(rs, "WORKSPACE_ROOT", str(root))
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    assert rs._turn_cwd(None, "s") == rs._turn_cwd("", "s") == str(root / "s")
    for named in (root / "s", root / "other", root, tmp_path / "elsewhere", f"{root}/../elsewhere"):
        assert rs._turn_cwd(str(named), "s") == str(named)
    monkeypatch.setattr(rs, "_SESSION_UIDS", True)
    assert rs._turn_cwd(str(root / "s"), "s") == str(root / "s")
    for named in (root / "other", root, tmp_path / "elsewhere"):
        with pytest.raises(rs.HTTPException) as e:
            rs._turn_cwd(str(named), "s")
        assert e.value.status_code == 400
