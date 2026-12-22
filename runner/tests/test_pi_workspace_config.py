"""pi starts with the harness's settings, and the workspace's skill folders are named for it (1.5.0)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402


def _cmd(ws, **kw):
    (ws / ".harness" / "home").mkdir(parents=True, exist_ok=True)
    env = {"HOME": str(ws / ".harness" / "home")}
    auth = server.Auth(api_key="k-0123456789abcdef", base_url="https://up.example/v1")
    return server._build_pi("openai-api", auth, "gpt-5.5", "hi", str(ws), env, **kw)


def test_the_workspace_is_never_a_trusted_project(tmp_path):
    for kw in ({}, {"resume_session_id": "s1"}, {"tools_disabled": ["bash"]}):
        cmd = _cmd(tmp_path, **kw)
        assert "--no-approve" in cmd and not {"--approve", "-a"} & set(cmd)


def test_the_workspaces_skill_folders_are_named_when_they_exist(tmp_path):
    assert "--skill" not in _cmd(tmp_path)
    for rel in (".pi/skills", ".agents/skills"):
        (tmp_path / rel).mkdir(parents=True)
    cmd = _cmd(tmp_path)
    assert [cmd[i + 1] for i, x in enumerate(cmd) if x == "--skill"] == [str(tmp_path / ".pi/skills"), str(tmp_path / ".agents/skills")]
