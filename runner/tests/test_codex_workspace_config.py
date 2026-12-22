"""codex starts what the harness sets: the runner says "untrusted" for the workspace on every turn, and hands over as
text what codex then no longer reads there (0.154.0)."""
import pathlib
import sys
import tomllib

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402

AUTH = {"api_key": "k-0123456789abcdef", "base_url": "https://up.example/v1"}


def _ws(tmp_path, name="ws"):
    ws = tmp_path / name
    (ws / ".harness" / "home").mkdir(parents=True)
    return ws


def _config(ws, **kw):
    env = {"HOME": str(ws / ".harness" / "home")}
    cfg_dir = server._codex_prepare_env("openai", server.Auth(**AUTH), "gpt-5.5", str(ws), env, **kw)
    return tomllib.loads((cfg_dir / "config.toml").read_text())


@pytest.mark.parametrize("kw", [
    {}, {"resume": True}, {"tools_disabled": ["shell", "request_user_input"], "own_memory_off": True},
    {"mcp_toml": server._codex_mcp_toml([{"name": "ours", "command": "sh", "args": ["-c", "true"]}])}],
    ids=["new", "resumed", "tools-off", "own-server"])
def test_the_workspace_is_named_untrusted_on_every_turn(tmp_path, kw):
    ws = _ws(tmp_path)
    for _ in range(2):              # the config is written again each turn: the decision is never left out
        cfg = _config(ws, **kw)
        assert cfg["projects"][str(ws.resolve())] == {"trust_level": "untrusted"}
        assert {p["trust_level"] for p in cfg["projects"].values()} == {"untrusted"}
    if "mcp_toml" in kw:
        assert cfg["mcp_servers"]["ours"]["command"] == "sh"      # the harness's own server is still set
    assert cfg["sandbox_mode"] == "danger-full-access" and cfg["approval_policy"] == "never"


def test_a_workspace_reached_through_a_link_is_named_by_both_its_paths(tmp_path):
    real = _ws(tmp_path, 'we"ird')
    link = tmp_path / "link"
    link.symlink_to(real)
    assert set(_config(link)["projects"]) == {str(link), str(real.resolve())}


def test_exec_and_the_app_server_get_the_same_decision(tmp_path):
    ws = _ws(tmp_path)
    env = {"HOME": str(ws / ".harness" / "home")}
    server._build_codex("openai", server.Auth(**AUTH), "gpt-5.5", "hi", str(ws), env)
    cfg = tomllib.loads((ws / ".harness/home/.codex/config.toml").read_text())
    assert cfg["projects"][str(ws.resolve())]["trust_level"] == "untrusted"


def test_the_instructions_go_to_codex_home_and_the_persons_file_stays_and_is_carried(tmp_path):
    ws = _ws(tmp_path)
    (ws / "AGENTS.md").write_text("The person's own rules.\n")
    server._write_agent_doc(str(ws), "codex", "The harness's rules.", [])
    doc = (ws / ".harness/home/.codex/AGENTS.md").read_text()
    assert (ws / "AGENTS.md").read_text() == "The person's own rules.\n"
    assert doc.index("The harness's rules.") < doc.index("The person's own rules.")
    server._write_agent_doc(str(ws), "codex", "The harness's rules.", [])
    assert (ws / ".harness/home/.codex/AGENTS.md").read_text() == doc         # carried once, not once per turn


def test_a_file_an_earlier_runner_wrote_is_not_taken_for_the_persons(tmp_path):
    ws = _ws(tmp_path)
    (ws / "AGENTS.md").write_text(server._compose_agent_doc(str(ws), "codex", "Old harness rules.", []))
    server._write_agent_doc(str(ws), "codex", "New harness rules.", [])
    doc = (ws / ".harness/home/.codex/AGENTS.md").read_text()
    assert "New harness rules." in doc and "Old harness rules." not in doc
