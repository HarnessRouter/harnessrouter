"""The runner's git goes by the task's repository alone: not by the settings of the user the runner runs as, the machine's,
an attributes file kept beside them, or a GIT_* variable the runner was started with. What a call passes itself counts."""
import os
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402

WORDS = b"one\r\ntwo\r\n"


@pytest.fixture
def ws(tmp_path, monkeypatch):
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(k)
    home, root = tmp_path / "home", tmp_path / "root"
    (home / ".config/git").mkdir(parents=True)
    root.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(server, "WORKSPACE_ROOT", str(root))
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    monkeypatch.setattr(server, "_SANDBOX_PER_SESSION", False)
    ws = pathlib.Path(server._ws("s1"))
    server._git_ensure(str(ws))
    (ws / "note.txt").write_bytes(WORDS)
    return ws


def _setting(ws, name, **kw) -> str:
    return server._git(str(ws), "config", "--get", name, **kw).stdout.strip()


def test_a_users_settings_do_not_change_what_is_kept(ws, tmp_path):
    (tmp_path / "home/.gitconfig").write_text("[core]\n\tautocrlf = input\n[word]\n\there = user\n")
    assert _setting(ws, "word.here") == ""
    server._git(str(ws), "add", "-A")
    server._git(str(ws), "commit", "-q", "-m", "kept")
    assert server._git(str(ws), "show", "HEAD:note.txt", raw=True).stdout == WORDS


def test_the_machines_settings_are_not_read(ws, tmp_path):
    (tmp_path / "machine").write_text("[word]\n\there = machine\n")
    assert _setting(ws, "word.here", env={"GIT_CONFIG_SYSTEM": str(tmp_path / "machine")}) == ""


def test_the_repositorys_own_settings_are(ws):
    server._git(str(ws), "config", "word.here", "repository")
    assert _setting(ws, "word.here") == "repository"


def test_attributes_are_the_trees_own(ws, tmp_path):
    (tmp_path / "home/.config/git/attributes").write_text("*.txt word=user\n")
    asked = ("check-attr", "word", "--", "note.txt")
    assert server._git(str(ws), *asked).stdout == "note.txt: word: unspecified\n"
    (ws / ".gitattributes").write_text("*.txt word=tree\n")
    assert server._git(str(ws), *asked).stdout == "note.txt: word: tree\n"


@pytest.mark.parametrize("name", ["GIT_DIR", "git_dir"])
def test_a_variable_the_runner_was_started_with_is_not_passed_on(ws, tmp_path, monkeypatch, name):
    ran = []
    run = subprocess.run
    monkeypatch.setattr(server.subprocess, "run", lambda *a, **kw: ran.append(kw["env"]) or run(*a, **kw))
    monkeypatch.setenv(name, str(tmp_path / "elsewhere"))
    assert server._git(str(ws), "rev-parse", "--git-dir").stdout.strip() == ".git"
    assert [name in env for env in ran] == [False]


def test_settings_in_variables_are_not_passed_on(ws, monkeypatch):
    for k, v in (("GIT_CONFIG_COUNT", "1"), ("GIT_CONFIG_KEY_0", "word.here"), ("GIT_CONFIG_VALUE_0", "started")):
        monkeypatch.setenv(k, v)
    assert _setting(ws, "word.here") == ""


def test_a_variable_a_call_passes_itself_counts(ws):
    index = ws / ".git" / "another-index"
    server._git(str(ws), "add", "note.txt", env={"GIT_INDEX_FILE": str(index)})
    assert index.is_file()
    assert server._git(str(ws), "ls-files").stdout == ""
