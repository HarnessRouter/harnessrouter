"""A checkpoint's commit holds everything the task made, or there is none. A folder that is a repository without a commit
doesn't keep the rest out, and when git can't take the files in, no commit is named and the files are listed again."""
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402

SID = "s1"
two_users = pytest.mark.skipif(not sys.platform.startswith("linux") or os.geteuid() != 0,
                               reason="needs files of two users: root's, on Linux")
OWN = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "PATH": os.environ["PATH"]}


def git(where, *args) -> str:
    return subprocess.run(["git", "-C", str(where), "-c", "user.name=a", "-c", "user.email=a@example.com", *args],
                          check=True, capture_output=True, text=True, env=OWN).stdout


@pytest.fixture
def task(tmp_path, monkeypatch):
    """A task with one collected file. `task.fails` names the git steps that fail; everything else runs."""
    for d in ("home", "root", "spool", "markers"):
        (tmp_path / d).mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for k, v in (("WORKSPACE_ROOT", str(tmp_path / "root")), ("_WS_MARKER_DIR", str(tmp_path / "markers")),
                 ("SPOOL_DIR", str(tmp_path / "spool")), ("_SANDBOX_PER_SESSION", False), ("_SESSION_UIDS", False),
                 ("_INTERNAL_KEY", ""), ("_GIT_KEEP_COUNT", {"failed": 0, "left out": 0})):
        monkeypatch.setattr(server, k, v, raising=k != "_GIT_KEEP_COUNT" and hasattr(server, k))
    run = subprocess.run

    class Task:
        client = TestClient(server.app, raise_server_exceptions=False)
        fails: tuple = ()
        raises: tuple = ()
        others_folder = False           # as on a mounted volume: the folder is another user's than the runner's

        def checkpoint(self) -> str:
            r = self.client.get(f"/checkpoint?identifier={SID}")
            assert r.status_code == 200 and len(r.content) > 0
            assert bool(r.headers["X-Git-Head"]) == bool(r.headers["X-Git-Commit"])
            return r.headers["X-Git-Commit"]

        def ack(self) -> str:
            return self.client.post(f"/produced/ack?identifier={SID}").json()["collected"]

        def produced(self) -> list[str]:
            return sorted(f["path"] for f in self.client.get(f"/produced?identifier={SID}").json()["files"])

        def held(self, commit: str) -> dict[str, str]:
            """Path -> mode in that commit, the runner's own .gitignore left out."""
            assert commit, "no commit was named"
            lines = git(self.ws, "ls-tree", "-r", "-z", commit).split("\0")[:-1]
            return {ln.split("\t")[1]: ln.split(" ")[0] for ln in lines if not ln.endswith("\t.gitignore")}
    t = Task()

    def ran(args, **kw):
        if args[:1] == ["git"] and any(f in " ".join(args) for f in t.raises):
            raise FileNotFoundError(2, "No such file or directory", "git")
        if args[:1] == ["git"] and any(f in args for f in t.fails):
            words = "fatal: Unable to create '/w/.git/index.lock': File exists."
            return subprocess.CompletedProcess(args, 128, "" if kw.get("text") else b"", words if kw.get("text") else words.encode())
        if args[:1] == ["git"] and t.others_folder:
            kw["env"] = {**kw["env"], "GIT_TEST_ASSUME_DIFFERENT_OWNER": "1"}
        if args[:1] == ["tar"] and "gzip -1" in args and not sys.platform.startswith("linux"):       # GNU tar's own options
            args = ["tar", "-z", *(a for a in args[1:] if a not in ("--ignore-failed-read", "-I", "gzip -1"))]
        return run(args, **kw)
    monkeypatch.setattr(server.subprocess, "run", ran)
    assert t.client.post(f"/hydrate?identifier={SID}", content=b"").status_code == 200
    t.ws = pathlib.Path(server._ws(SID))
    server._collected_at_turn_start(str(t.ws))
    (t.ws / "first.txt").write_text("1\n")
    assert t.ack()
    return t


def nested(where: pathlib.Path) -> pathlib.Path:
    where.mkdir(parents=True)
    git(where, "init", "-q")
    (where / "inside.txt").write_text("in\n")
    return where


def test_a_repository_without_a_commit_does_not_keep_the_rest_out(task, capsys):
    nested(task.ws / "app")
    (task.ws / "new.txt").write_text("made\n")
    commit = task.checkpoint()
    assert task.held(commit) == {"first.txt": "100644", "new.txt": "100644"}
    assert "[git] 1 folder(s) left out, each a repository without a commit (1 since the start)" in capsys.readouterr().out


def test_only_that_folder_is_left_out_whatever_its_name(task):
    nested(task.ws / "a" / "in ner*x")
    nested(task.ws / "zwei\n")
    (task.ws / "a" / "in nerZx").write_text("k\n")
    assert task.held(task.checkpoint()) == {"first.txt": "100644", "a/in nerZx": "100644"}


def test_it_is_recorded_once_it_has_a_commit(task):
    app = nested(task.ws / "app")
    nested(task.ws / "other")                              # stays without one
    assert "app" not in task.held(task.checkpoint())
    git(app, "add", "-A")
    git(app, "commit", "-q", "-m", "one")
    assert task.held(task.checkpoint()) == {"first.txt": "100644", "app": "160000"}


def test_a_folder_whose_files_are_kept_stays_kept_when_it_becomes_a_repository(task):
    (task.ws / "app").mkdir()
    (task.ws / "app" / "a.txt").write_text("a\n")
    task.checkpoint()
    git(task.ws / "app", "init", "-q")
    (task.ws / "app" / "b.txt").write_text("b\n")
    nested(task.ws / "other")
    assert task.held(task.checkpoint()) == {"first.txt": "100644", "app/a.txt": "100644", "app/b.txt": "100644"}


def test_what_was_collected_beside_it_is_not_listed_again(task):
    nested(task.ws / "app")
    (task.ws / "new.txt").write_text("made\n")
    assert task.produced() == ["new.txt"]
    assert task.held(task.ack())["new.txt"] == "100644"
    assert task.produced() == []


@pytest.mark.parametrize("step", ["add", "commit"])
def test_a_checkpoint_that_could_not_take_everything_in_names_no_commit(task, capsys, step):
    (task.ws / "new.txt").write_text("made\n")
    task.fails = (step,)
    capsys.readouterr()
    for n in (1, 2):
        assert task.checkpoint() == ""
        assert [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[git]")] == [
            f"[git] the workspace was not committed: {step} failed, another git holds the index ({n} since the start)"]
    task.fails = ()
    assert task.held(task.checkpoint())["new.txt"] == "100644"


@pytest.mark.parametrize("step", ["add", "commit"])
def test_files_that_could_not_be_taken_in_are_listed_again(task, step):
    (task.ws / "new.txt").write_text("made\n")
    task.fails = (step,)
    assert task.ack() == ""
    task.fails = ()
    assert task.produced() == ["new.txt"]
    assert task.ack()
    assert task.produced() == []


def test_a_folder_of_another_user_has_restore_points_and_lists_what_was_made(task, capsys):
    task.others_folder = True
    (task.ws / "new.txt").write_text("made\n")
    assert task.produced() == ["new.txt"]
    commit = task.checkpoint()
    collected = task.ack()
    assert "[git]" not in capsys.readouterr().out
    assert task.produced() == []
    task.others_folder = False              # for this file's own look at the commits
    assert task.held(commit)["new.txt"] == task.held(collected)["new.txt"] == "100644"


def test_only_the_tasks_own_folder_is_taken_for_another_users(task, tmp_path):
    task.others_folder = True
    beside = nested(tmp_path / "root" / "s2")
    r = server._git(str(task.ws), "-C", str(beside), "status", "--porcelain")
    assert r.returncode and "dubious ownership" in r.stderr


def test_with_a_user_per_session_the_owner_is_still_checked(task, monkeypatch):
    task.others_folder = True
    monkeypatch.setattr(server, "_SESSION_UIDS", True)
    monkeypatch.setattr(server, "_in_session", lambda argv, ws, env: argv)
    monkeypatch.setattr(server, "_session_uid", lambda ws: None)
    r = server._git(str(task.ws), "status", "--porcelain")
    assert r.returncode and "dubious ownership" in r.stderr


@pytest.mark.parametrize("step", ["add -A", "commit -q", "rev-parse HEAD"])
def test_a_git_that_cannot_be_started_loses_no_file(task, step):
    (task.ws / "new.txt").write_text("made\n")
    task.raises = (step,)
    assert task.checkpoint() == ""


def test_past_its_limit_git_is_asked_about_no_folder_and_no_commit_is_named(task, monkeypatch, capsys):
    monkeypatch.setattr(server, "_GIT_NESTED_MAX", 2)
    nested(task.ws / "one")
    nested(task.ws / "two")
    assert task.held(task.checkpoint()) == {"first.txt": "100644"}
    nested(task.ws / "three")
    asked = []
    without = server._git
    monkeypatch.setattr(server, "_git", lambda ws, *a, **k: (asked.append(a), without(ws, *a, **k))[1])
    capsys.readouterr()
    assert task.checkpoint() == ""
    assert not [a for a in asked if "--dry-run" in a]
    assert ("[git] the workspace was not committed: add failed, too many folders are repositories (1 since the start)"
            in capsys.readouterr().out)


@two_users
def test_a_restored_and_cleaned_repository_belongs_to_its_sessions_user(task, monkeypatch, tmp_path):
    git(task.ws, "config", "filter.x.clean", "cat")                    # cleaning writes the settings anew without it
    commit = task.checkpoint()
    git(task.ws, "config", "filter.x.clean", "cat")
    archive = tmp_path / "saved.tgz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(task.ws, arcname=".")
    root = tempfile.mkdtemp(prefix="hrws-")                            # one a session's user can reach
    try:
        os.chmod(root, 0o755)
        monkeypatch.setattr(server, "WORKSPACE_ROOT", root)
        monkeypatch.setattr(server, "_SESSION_UIDS", True)
        for name, query in (("task", ""), ("branch", f"&branch_commit={commit}&branch_head=")):
            r = task.client.post(f"/hydrate?identifier={name}{query}", content=archive.read_bytes())
            assert r.status_code == 200, r.text
            ws = pathlib.Path(server._ws(name))
            uid = server._session_uid(str(ws))
            assert uid
            assert "filter" not in (ws / ".git" / "config").read_text()
            assert {os.lstat(p).st_uid for p in (ws / ".git", *(ws / ".git").rglob("*"))} == {uid}
    finally:
        shutil.rmtree(root, ignore_errors=True)


@two_users
def test_a_folder_another_user_really_owns_has_restore_points(task):
    print(subprocess.run(["git", "--version"], capture_output=True, text=True).stdout.strip())
    (task.ws / "new.txt").write_text("made\n")
    everything = [task.ws, *task.ws.rglob("*")]
    for p in everything:
        os.chown(p, 12345, 12345, follow_symlinks=False)
    refused = subprocess.run(["git", "-C", str(task.ws), "status"], capture_output=True, text=True, env=OWN)
    assert "dubious ownership" in refused.stderr                       # what git says of this folder by itself
    assert task.produced() == ["new.txt"]
    commit = task.checkpoint()
    for p in (task.ws, *task.ws.rglob("*")):
        os.chown(p, 0, 0, follow_symlinks=False)                       # for this file's own look at the commit
    assert task.held(commit)["new.txt"] == "100644"


def test_a_branch_from_a_point_that_left_a_folder_out_is_refused_and_from_the_next_whole_one_made(task):
    def branch(name: str, commit: str):
        archive = task.client.get(f"/checkpoint?identifier={SID}&commit=0").content
        return task.client.post(f"/hydrate?identifier={name}&branch_commit={commit}&branch_head=", content=archive)
    whole = task.checkpoint()
    app = nested(task.ws / "app")
    lacking = task.checkpoint()
    r = branch("b1", lacking)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "branch_incomplete"
    assert not os.path.exists(os.path.join(server.WORKSPACE_ROOT, "b1"))
    assert branch("b2", whole).json()["branched"] is True              # the point before it
    git(app, "add", "-A")
    git(app, "commit", "-qm", "first")
    r = branch("b4", task.checkpoint())                                # a commit there doesn't bring its files in
    assert (r.status_code, r.json()["detail"]) == (409, "branch_incomplete")
    for p in app.rglob("*"):
        p.chmod(0o700)
    server.shutil.rmtree(app)
    assert branch("b3", task.checkpoint()).json()["branched"] is True  # and the one after
