"""A nanobot turn works where the person's files and their repository are; a session whose files are already inside
nanobot's own folder goes on there."""
import json
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402


def git(d, *a):
    r = subprocess.run(["git", "-C", str(d), "-c", "user.name=P", "-c", "user.email=p@example.com", *a],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "src").mkdir()
    (tmp_path / "app.py").write_text("one\n")
    (tmp_path / "src/x.py").write_text("x\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "theirs")
    rs._git_ensure(str(tmp_path))
    return tmp_path


def start(ws):
    """A turn is built; the folder its agent works in."""
    env = {}
    rs._build_nanobot("openai-api", rs.Auth(api_key="k", base_url="https://api.example/v1"), "m", "hi", str(ws), env)
    return pathlib.Path(json.loads(env["HR_DRIVER_JOB"])["project"])


def nest(ws):
    (ws / "workspace").mkdir(exist_ok=True)
    rs._agent_subdir_set(str(ws), "workspace")


@pytest.mark.parametrize("nests", [False, True])
def test_the_agents_commit_has_its_own_change_and_nothing_else(ws, nests):
    if nests:
        nest(ws)
    at = start(ws)
    assert (ws / "app.py").exists() and git(ws, "status", "--porcelain", "--untracked-files=no") == ""
    (ws / "app.py").write_text("two\n")
    git(at, "commit", "-qam", "the agent's")
    assert git(ws, "show", "--name-status", "--format=", "HEAD") == "M\tapp.py"


def test_the_agent_works_at_the_root_and_the_files_are_found_there(ws):
    (ws / "put.csv").write_text("1\n")
    for _turn in range(2):
        assert start(ws) == ws and rs._visible_root(str(ws)) == str(ws)
        assert (ws / "put.csv").exists() and not (ws / "workspace/put.csv").exists()
        (ws / "workspace/.nanobot").mkdir(exist_ok=True)       # nanobot's own, from the first turn on
    assert rs._agent_doc_path(str(ws), "nanobot") == ws / "AGENTS.md"
    (ws / "workspace/.nanobot/workspace-id").write_text("id")
    assert "workspace" not in git(ws, "status", "--porcelain")


@pytest.mark.parametrize("marker", [True, False])
def test_a_session_with_its_files_in_nanobots_folder_goes_on_there(ws, marker):
    nest(ws)
    if not marker:                                             # from before there was one
        (ws / ".harness/agent-subdir").unlink()
        (ws / "workspace/.nanobot").mkdir()
    (ws / "workspace/report.md").write_text("r")
    (ws / "new.csv").write_text("1\n")
    (ws / "src/new.py").write_text("n\n")
    assert start(ws) == ws / "workspace" and rs._visible_root(str(ws)) == str(ws / "workspace")
    assert (ws / "workspace/report.md").exists() and (ws / "workspace/new.csv").exists() and not (ws / "new.csv").exists()
    assert (ws / "src/new.py").exists()                        # a folder the repository has stays whole
    assert rs._agent_doc_path(str(ws), "nanobot") == ws / "workspace/AGENTS.md"


def test_a_name_git_reads_as_a_pattern_is_that_name(ws):
    nest(ws)
    (ws / "*.py").write_text("theirs, new\n")
    (ws / ":(top)").write_text("theirs, new\n")
    start(ws)
    assert (ws / "workspace/*.py").exists() and (ws / "workspace/:(top)").exists() and (ws / "app.py").exists()


def test_when_git_cannot_say_nothing_is_moved(ws):
    nest(ws)
    (ws / "new.csv").write_text("1\n")
    (ws / ".git/index").write_text("not an index")
    start(ws)
    assert (ws / "new.csv").exists() and (ws / "app.py").exists()
