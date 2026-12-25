"""When the repository's settings can't be read clean, the runner's git isn't started: a call answers as a git that failed,
with one fixed sentence and a counted log line. The task's files are kept, and what a turn made is listed once it can be."""
import errno
import hashlib
import os
import pathlib
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402

SID = "s1"


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A task with one collected file and a new one; `box.clean(False)` makes the settings unreadable, `box.git` is what ran."""
    for d in ("home", "root", "spool", "markers"):
        (tmp_path / d).mkdir()
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(k)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for k, v in (("WORKSPACE_ROOT", str(tmp_path / "root")), ("_WS_MARKER_DIR", str(tmp_path / "markers")),
                 ("SPOOL_DIR", str(tmp_path / "spool")), ("_SANDBOX_PER_SESSION", False), ("_SESSION_UIDS", False),
                 ("_INTERNAL_KEY", ""), ("_GIT_NOT_RUN_COUNT", 0)):
        monkeypatch.setattr(server, k, v)
    run, plain = subprocess.run, server._sanitize_workspace_git

    class Box:
        git: list = []
        client = TestClient(server.app, raise_server_exceptions=False)

        def clean(self, can: bool) -> None:
            def cannot(cwd):
                raise PermissionError(errno.EACCES, "Permission denied", os.path.join(cwd, ".git/config"))
            monkeypatch.setattr(server, "_sanitize_workspace_git", plain if can else cannot)

        def produced(self) -> list[str]:
            r = self.client.get(f"/produced?identifier={SID}")
            assert r.status_code == 200, r.text
            return [f["path"] for f in r.json()["files"]]
    box = Box()
    box.git = []

    def ran(args, **kw):
        if args[:1] == ["git"]:
            box.git.append(args)
        if args[:1] == ["tar"] and "gzip -1" in args and not sys.platform.startswith("linux"):       # GNU tar's own options
            args = ["tar", "-z", *(a for a in args[1:] if a not in ("--ignore-failed-read", "-I", "gzip -1"))]
        return run(args, **kw)
    monkeypatch.setattr(server.subprocess, "run", ran)
    assert box.client.post(f"/hydrate?identifier={SID}", content=b"").status_code == 200
    box.ws = pathlib.Path(server._ws(SID))
    server._collected_at_turn_start(str(box.ws))
    (box.ws / "new.txt").write_text("made\n")
    box.git.clear()
    return box


@pytest.mark.parametrize("raw", [False, True])
def test_git_is_not_started_and_the_call_says_so(box, capsys, raw):
    box.clean(False)
    for n in (1, 2):
        r = server._git(str(box.ws), "status", "--porcelain", raw=raw)
        words = server._GIT_NOT_RUN.encode() if raw else server._GIT_NOT_RUN
        assert (r.returncode, r.stdout, r.stderr) == (128, words[:0], words)
        assert capsys.readouterr().out.splitlines() == [
            f"[git] not run, the repository's settings could not be read clean: PermissionError ({n} since the start)"]
    with pytest.raises(subprocess.CalledProcessError):
        server._git(str(box.ws), "status", check=True)
    assert box.git == []


def test_the_files_are_kept_without_a_commit(box):
    box.clean(False)
    r = box.client.get(f"/checkpoint?identifier={SID}")
    assert r.status_code == 200 and len(r.content) > 0
    assert (r.headers["X-Git-Commit"], r.headers["X-Git-Head"]) == ("", "")
    assert box.git == []


def test_what_the_turn_made_is_listed_once_it_can_be(box):
    box.clean(False)
    assert box.produced() == []
    assert box.client.post(f"/produced/ack?identifier={SID}").status_code == 200
    assert box.git == []
    box.clean(True)
    assert box.produced() == ["new.txt"]
    assert box.git


def test_a_task_whose_repository_cannot_be_read_clean_is_not_restored(box):
    saved = box.client.get(f"/checkpoint?identifier={SID}").content
    box.clean(False)
    box.git.clear()
    assert box.client.post(f"/hydrate?identifier={SID}", content=saved).status_code == 500
    sha = hashlib.sha256(saved).hexdigest()
    assert server._ws_marker_get(SID) == ""
    held = f"/hydrate?identifier={SID}&probe={sha}"
    assert box.client.post(held, content=b"").json()["skipped"] is False      # so the next turn restores it again
    assert box.git == []
    box.clean(True)
    assert box.client.post(f"/hydrate?identifier={SID}", content=saved).json()["restored"] is True
    assert box.client.post(held, content=b"").json()["skipped"] is True


def test_a_branch_whose_repository_cannot_be_read_clean_is_not_restored(box):
    r = box.client.get(f"/checkpoint?identifier={SID}")
    url = f"/hydrate?identifier=branch&branch_commit={r.headers['X-Git-Commit']}&branch_head="
    box.clean(False)
    assert box.client.post(url, content=r.content).status_code == 503
    assert server._ws_marker_get("branch") == ""
    assert not os.path.exists(os.path.join(server.WORKSPACE_ROOT, "branch"))
    box.clean(True)
    assert box.client.post(url, content=r.content).json()["branched"] is True
