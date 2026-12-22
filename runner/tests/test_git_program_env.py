"""The git a CLI runs at its start uses plain settings, and a person's own git works as before."""
import os
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402


@pytest.fixture
def box(tmp_path):
    (tmp_path / "ws").mkdir()
    (tmp_path / "home").mkdir()
    mark = tmp_path / "ran"
    prog = tmp_path / "prog.sh"
    prog.write_text(f"#!/bin/sh\necho x >> {mark}\n")
    prog.chmod(0o755)
    base = {"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home"), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@b", "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@b"}

    def git(*args, ours=True, cwd=None, **more):
        env = {**base, **more}
        if ours:
            server._git_program_env(env)
        mark.unlink(missing_ok=True)
        r = subprocess.run(["git", *args], cwd=cwd or tmp_path / "ws", env=env, capture_output=True, text=True)
        return r, mark.exists()
    return tmp_path / "ws", prog, git


def _bare(ws, prog):
    (ws / "objects").mkdir()
    (ws / "refs").mkdir()
    (ws / "HEAD").write_text("ref: refs/heads/main\n")
    (ws / "config").write_text(f"[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tworktree = .\n\tfsmonitor = {prog}\n")


@pytest.mark.parametrize("broken_git", [False, True], ids=["no-dot-git", "a-broken-dot-git"])
def test_the_workspaces_top_folder_is_no_repository(box, broken_git):
    ws, prog, git = box
    _bare(ws, prog)
    if broken_git:
        (ws / ".git").mkdir()
    assert git("status", ours=False)[1]  # the control: without the settings
    r, ran = git("status")
    assert not ran and "bare repository" in r.stderr


def test_no_fsmonitor_command_runs(box):
    ws, prog, git = box
    git("init", "-q", ".")
    git("config", "core.fsmonitor", str(prog))
    assert git("status", ours=False)[1]
    r, ran = git("status")
    assert r.returncode == 0 and not ran


def test_a_callers_own_value_and_ours_both_count(box):
    ws, prog, git = box
    _bare(ws, prog)
    r, ran = git("status", GIT_CONFIG_PARAMETERS="'x.y=z'")
    assert not ran and "bare repository" in r.stderr
    assert git("config", "x.y", cwd=ws.parent, GIT_CONFIG_PARAMETERS="'x.y=z'")[0].stdout == "z\n"


def test_no_fsmonitor_command_of_a_repository_in_a_folder_runs(box):
    """git looks into a recorded repository in a folder with a git of its own, which gets the same settings."""
    ws, prog, git = box
    git("init", "-q", ".")
    (ws / "sub").mkdir()
    git("init", "-q", "sub")
    git("-C", "sub", "commit", "-q", "--allow-empty", "-m", "m")
    git("add", "sub")
    git("-C", "sub", "config", "core.fsmonitor", str(prog))
    assert git("status", ours=False)[1]
    r, ran = git("status")
    assert r.returncode == 0 and not ran


def test_a_persons_hooks_settings_and_bare_remotes_work_as_before(box):
    ws, prog, git = box
    git("init", "-q", ".")
    (ws / ".git/hooks").mkdir(exist_ok=True)
    (ws / ".git/hooks/pre-commit").write_text(prog.read_text())
    (ws / ".git/hooks/pre-commit").chmod(0o755)
    (ws / "a").write_text("a")
    git("add", "a")
    r, ran = git("commit", "-qm", "m")
    assert r.returncode == 0 and ran
    assert git("config", "x.one", GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="x.one", GIT_CONFIG_VALUE_0="1")[0].stdout == "1\n"
    assert git("config", "x.two", GIT_CONFIG_PARAMETERS="'x.two=2'")[0].stdout == "2\n"
    assert git("-c", "x.three=3", "config", "x.three")[0].stdout == "3\n"
    assert git("clone", "-q", "--bare", ".", "../b.git")[0].returncode == 0
    assert git("push", "-q", "../b.git", "HEAD:refs/heads/new")[0].returncode == 0
    assert git("--git-dir=.", "log", cwd=ws.parent / "b.git")[0].returncode == 0


def test_no_name_a_shell_filter_takes_for_a_secret(monkeypatch):
    """One variable, under a name no filter drops: half of a setting left behind stops every git command."""
    env: dict = {}
    server._git_program_env(env)
    assert list(env) == ["GIT_CONFIG_PARAMETERS"]
    assert not any(w in "GIT_CONFIG_PARAMETERS" for w in ("KEY", "SECRET", "TOKEN", "PASS", "CREDENTIAL"))


def test_every_turn_carries_it(tmp_path, monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    monkeypatch.setattr(server, "_run_turn_bg", lambda turn_id, cmd, env, *a, **k: seen.update(env))
    monkeypatch.setattr(server.environments, "resolve", lambda *a, **k: None)
    monkeypatch.setattr(server.environments, "apply_env", lambda env, _: env.update(GIT_CONFIG_PARAMETERS="'x.y=z'"))
    ws = tmp_path / "ws"
    ws.mkdir()
    server.turn(server.TurnReq(backend="claude", provider="anthropic", model="m", prompt="hi", cwd=str(ws),
                               auth=server.Auth(api_key="k", base_url="https://api.example/v1")))
    assert seen["GIT_CONFIG_PARAMETERS"] == "'x.y=z' " + server._GIT_PROGRAM_CONFIG
