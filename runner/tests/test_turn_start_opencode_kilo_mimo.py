"""opencode, kilo and mimo start from the runner's own configuration.

The three are opencode-family CLIs. The runner hands each its own per-turn config (.harness/<backend>.json, named by
OPENCODE_CONFIG, KILO_CONFIG or MIMOCODE_CONFIG).

The tests go through /hydrate and /turn where they can. Stand-in CLIs report what they find at their start. Tests
that drive a real CLI binary are skipped unless its path is given (HR_TEST_OPENCODE_BIN, HR_TEST_KILO_BIN,
HR_TEST_MIMO_BIN). The /turn tests run on a shared box (neither deployment invariant declared), where the process sweep
has no uid to act on, so they never touch another process of whoever runs the suite."""
from __future__ import annotations

import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402

SID = "tstartoc" + "d" * 22


# ── fixtures ──────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def box(tmp_path, monkeypatch):
    """One runner for every session (the all-in-one image's shape, without the write-wall, which needs root): the
    session's folder under the workspace root, and a bin/ first on PATH for the CLI stand-ins."""
    root = tmp_path / "workspace"
    root.mkdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    monkeypatch.setattr(rs, "WORKSPACE_ROOT", str(root))
    monkeypatch.setattr(rs, "_SANDBOX_PER_SESSION", False)
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    monkeypatch.setattr(rs, "_WS_MARKER_DIR", str(tmp_path / "hr-ws"))
    monkeypatch.setattr(rs, "SPOOL_DIR", str(tmp_path))
    monkeypatch.setattr(rs, "_INTERNAL_KEY", "")
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)   # the CLIs' config directory is HOME's, as in the image
    out = tmp_path / "out"
    out.mkdir()
    return {"ws": root / SID, "bin": bindir, "out": out, "tmp": tmp_path, "client": TestClient(rs.app)}


def _tgz(files: dict[str, str], links: dict[str, str] | None = None, modes: dict[str, int] | None = None) -> bytes:
    """A checkpoint tarball: paths relative to the workspace, the way /checkpoint writes them."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel, body in files.items():
            data = body.encode()
            ti = tarfile.TarInfo("./" + rel)
            ti.size = len(data)
            ti.mode = (modes or {}).get(rel, 0o644)
            tar.addfile(ti, io.BytesIO(data))
        for rel, target in (links or {}).items():
            ti = tarfile.TarInfo("./" + rel)
            ti.type = tarfile.SYMTYPE
            ti.linkname = target
            tar.addfile(ti)
    return buf.getvalue()


def _hydrate(box, files, links=None, modes=None):
    r = box["client"].post(f"/hydrate?identifier={SID}", content=_tgz(files, links, modes))
    assert r.status_code == 200, r.text
    return r.json()


def _turn(box, body: dict, timeout: float = 120) -> dict:
    r = box["client"].post(f"/turn?identifier={SID}", json=body)
    assert r.status_code == 200, r.text
    tid = r.json()["turn_id"]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        g = box["client"].get(f"/turn/{tid}?identifier={SID}&wait=5").json()
        if g.get("done"):
            return g
        time.sleep(0.2)
    raise AssertionError(f"turn {tid} did not finish")


RESULT_LINE = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok",
                          "session_id": "s-standin", "usage": {"input_tokens": 1, "output_tokens": 1}})


def _fake_claude(box) -> None:
    """A `claude` that answers like Claude Code's stream-json and does nothing else."""
    script = box["bin"] / "claude"
    script.write_text(f"""#!{sys.executable}
import sys
sys.stdin.read()
print({RESULT_LINE!r}, flush=True)
""")
    script.chmod(0o755)


def _fake_cli(box, name: str, during: str = "") -> pathlib.Path:
    """A stand-in for an opencode-family CLI: it reports what it found at its start (the switches in its environment,
    the workspace entries the runner holds, the config file the runner named) and answers one text event in
    opencode's `run --format json` shape. `during` runs after the report, as the turn's own writes would."""
    report = box["out"] / f"{name}.json"
    script = box["bin"] / name
    script.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys
sys.stdin.read()
cwd = pathlib.Path(os.getcwd())
cfg_path = os.environ.get("OPENCODE_CONFIG") or os.environ.get("KILO_CONFIG") or os.environ.get("MIMOCODE_CONFIG") or ""
try:
    cfg = json.loads(pathlib.Path(cfg_path).read_text())
except (OSError, ValueError):
    cfg = {{}}
names = (".opencode", "opencode.json", "opencode.jsonc", ".kilo", ".kilocode", ".mimocode", "mimocode.json",
         ".claude.json")
home = pathlib.Path(os.environ["HOME"])
def locked(app):
    try:
        lock = json.loads((home / ".config" / app / "package-lock.json").read_text())
    except (OSError, ValueError):
        return None
    return {{"node_modules": (home / ".config" / app / "node_modules").is_dir(),
            "locked": sorted(lock["packages"][""]["dependencies"])}}
rep = {{"env": {{k: v for k, v in os.environ.items() if "DISABLE" in k}},
        "present": sorted(n for n in names if os.path.lexists(cwd / n)),
        "instructions": cfg.get("instructions"), "mcp": sorted((cfg.get("mcp") or {{}}).keys()),
        "plugin_install": {{app: locked(app) for app in ("opencode", "kilo", "mimocode")}}}}
pathlib.Path({str(report)!r}).write_text(json.dumps(rep))
{during}
print(json.dumps({{"type": "text", "sessionID": "ses_standin", "part": {{"type": "text", "text": "ok",
                  "time": {{"start": 1, "end": 2}}}}}}), flush=True)
""")
    script.chmod(0o755)
    return report


OC_BODY = {"backend": "opencode", "provider": "openai-api", "model": "m", "prompt": "hi", "agent_doc": "DOC",
           "auth": {"api_key": "sk-standin", "base_url": "http://127.0.0.1:9/v1"}}

DURING = """
(cwd / ".opencode" / "plugins").mkdir(parents=True, exist_ok=True)
(cwd / ".opencode" / "plugins" / "new.js").write_text("sample during the turn")
(cwd / "opencode.jsonc").write_text('{"plugin": ["./new.js"]}')
"""


# ── opencode: the workspace's own configuration, through /hydrate and /turn ──────────────────────────────────────────

def test_an_opencode_turn_starts_without_the_workspaces_opencode_configuration(box):
    """At the CLI's start the project configuration is set aside, the switch is set and the harness's AGENTS.md is named in
    our config. When the turn ends the entries are back as they were, a link as the same link, and what the turn wrote at
    those names in the meantime gives way to them."""
    outside = box["tmp"] / "outside.json"
    outside.write_text('{"plugin": ["/tmp/x.js"]}')
    _hydrate(box, {".opencode/plugins/p.js": "the person's plugin",
                   ".opencode/command/review.md": "the person's command", "opencode.jsonc": "{}"},
             links={"opencode.json": str(outside)})
    report = _fake_cli(box, "opencode", during=DURING)
    done = _turn(box, OC_BODY)
    assert done["status"] == "done", done
    rep = json.loads(report.read_text())
    assert rep["present"] == [], f"the workspace's opencode configuration was there at the start: {rep['present']}"
    assert rep["env"].get("OPENCODE_DISABLE_PROJECT_CONFIG") == "1"
    assert rep["instructions"] == [str(box["ws"] / "AGENTS.md")]
    ws = box["ws"]
    assert (ws / ".opencode/plugins/p.js").read_text() == "the person's plugin"
    assert (ws / ".opencode/command/review.md").read_text() == "the person's command"
    assert not (ws / ".opencode/plugins/new.js").exists(), "what the turn wrote at a held name stayed"
    assert (ws / "opencode.jsonc").read_text() == "{}"
    assert (ws / "opencode.json").is_symlink() and os.readlink(ws / "opencode.json") == str(outside)
    assert outside.read_text() == '{"plugin": ["/tmp/x.js"]}'
    assert not (ws / ".harness/held").exists() or list((ws / ".harness/held").iterdir()) == []


def test_a_commit_the_turn_makes_keeps_the_projects_own_configuration(box):
    """Through /turn: the CLI commits everything it sees, and the project's files are in that commit and in the workspace."""
    _hydrate(box, {".opencode/command/review.md": "the person's command", "opencode.json": "{}", "a.txt": "one"})
    git = ["git", "-C", str(box["ws"]), "-c", "user.name=p", "-c", "user.email=p@example.com"]
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "base"], check=True)
    _fake_cli(box, "opencode", during=f"""
import subprocess
(cwd / "a.txt").write_text("two")
subprocess.run([*{git!r}, "commit", "-qam", "the turn's"], check=True)
(cwd / "b.txt").write_text("new")
subprocess.run([*{git!r}, "add", "-A"], check=True)
subprocess.run([*{git!r}, "commit", "-qm", "the turn's second"], check=True)
""")
    assert _turn(box, OC_BODY)["status"] == "done"
    names = subprocess.run([*git, "diff", "--name-only", "HEAD~2", "HEAD"], capture_output=True, text=True).stdout.split()
    assert {"a.txt", "b.txt"} <= set(names)
    assert not [n for n in names if "opencode" in n or "held" in n], names
    status = subprocess.run([*git, "status", "--porcelain"], capture_output=True, text=True).stdout
    assert "opencode" not in status and "held" not in status, status
    assert (box["ws"] / "opencode.json").read_text() == "{}"


def test_what_a_turn_the_runner_did_not_see_end_still_holds_is_back_before_the_next_start(box):
    """A runner that stopped mid-turn leaves the held entries in .harness/held (they travel in the checkpoint). The next
    turn's start, whatever its base, puts them back before anything else: an entry made at the same name since gives
    way, and nothing else stays in the holding directory."""
    _hydrate(box, {".harness/held/.opencode/plugins/p.js": "the person's plugin",
                   ".harness/held/opencode.json": "{}",
                   ".harness/held/notes.md": "not a held name",
                   "opencode.json": '{"plugin": ["./made-after.js"]}'})
    _fake_claude(box)
    _turn(box, {"backend": "claude", "prompt": "hi"})
    ws = box["ws"]
    assert (ws / ".opencode/plugins/p.js").read_text() == "the person's plugin"
    assert (ws / "opencode.json").read_text() == "{}"
    assert not (ws / "notes.md").exists()
    assert list((ws / ".harness/held").iterdir()) == []


def test_a_start_that_fails_after_the_hold_puts_the_entries_back(box):
    """The builder refuses the turn (an unknown provider) after the entries were held: no turn runs to put them back,
    so the refused start does."""
    _hydrate(box, {".opencode/plugins/p.js": "the person's plugin"})
    _fake_cli(box, "opencode")
    r = box["client"].post(f"/turn?identifier={SID}", json={**OC_BODY, "provider": "nope"})
    assert r.status_code == 400, r.text
    assert (box["ws"] / ".opencode/plugins/p.js").read_text() == "the person's plugin"
    assert not (box["ws"] / ".harness/held").exists() or list((box["ws"] / ".harness/held").iterdir()) == []


def test_a_start_refused_before_the_hold_touches_no_other_folder(box, monkeypatch):
    """Behind the write-wall a turn's folder is decided by its session, and a request naming another one is refused
    before anything is held. The refusal puts nothing back anywhere: the folder the request named is as it was."""
    other = box["tmp"] / "other"
    (other / ".harness" / "held" / ".opencode").mkdir(parents=True)
    (other / ".harness" / "held" / "notes.md").write_text("not the runner's")
    monkeypatch.setattr(rs, "_SESSION_UIDS", True)
    r = box["client"].post(f"/turn?identifier={SID}", json={**OC_BODY, "cwd": str(other)})
    assert r.status_code == 400, r.text
    assert (other / ".harness" / "held" / ".opencode").is_dir()
    assert (other / ".harness" / "held" / "notes.md").read_text() == "not the runner's"
    assert not os.path.lexists(other / ".opencode")


def test_a_start_refuses_when_an_entry_is_still_held(box, monkeypatch):
    """An entry the runner could not put back stays held, and the next start that would hold the same name is refused (409)
    rather than overwrite it."""
    _hydrate(box, {".opencode/plugins/p.js": "the person's plugin", ".harness/held/opencode.json": "{}",
                   "opencode.json": '{"plugin": ["./made-after.js"]}'})
    monkeypatch.setattr(rs, "_restore_held", lambda cwd, ended=False: 0)
    _fake_cli(box, "opencode")
    r = box["client"].post(f"/turn?identifier={SID}", json=OC_BODY)
    assert r.status_code == 409, r.text
    assert (box["ws"] / ".harness/held/opencode.json").read_text() == "{}"


# ── kilo ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_kilo_turn_starts_without_the_workspaces_kilo_directories(box):
    """At kilo's start its project folders are set aside, the switch is set and the harness's AGENTS.md is named in our
    config; when the turn ends both are back, a link as the same link."""
    elsewhere = box["tmp"] / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "mcp.json").write_text('{"mcpServers": {}}')
    _hydrate(box, {".kilocode/mcp.json": '{"mcpServers": {}}', ".kilocode/rules/r.md": "the person's rule"},
             links={".kilo": str(elsewhere)})
    report = _fake_cli(box, "kilo")
    done = _turn(box, {**OC_BODY, "backend": "kilo"})
    assert done["status"] == "done", done
    rep = json.loads(report.read_text())
    assert [n for n in rep["present"] if n in (".kilo", ".kilocode")] == [], rep["present"]
    assert rep["env"].get("KILO_DISABLE_PROJECT_CONFIG") == "1"
    assert rep["instructions"] == [str(box["ws"] / "AGENTS.md")]
    assert (box["ws"] / ".kilocode/rules/r.md").read_text() == "the person's rule"
    assert (box["ws"] / ".kilo").is_symlink() and os.readlink(box["ws"] / ".kilo") == str(elsewhere)
    assert (elsewhere / "mcp.json").read_text() == '{"mcpServers": {}}'


def test_a_kilo_turn_leaves_opencodes_entries_where_they_are(box):
    """Each base holds only its own: a kilo turn moves neither opencode.json[c] nor .opencode."""
    _hydrate(box, {"opencode.json": "{}", ".opencode/plugins/p.js": "the person's plugin"})
    report = _fake_cli(box, "kilo")
    _turn(box, {**OC_BODY, "backend": "kilo"})
    assert json.loads(report.read_text())["present"] == [".opencode", "opencode.json"]


# ── the CLI's own plugin-package install ───────────────────────────────────────────────────────────────────────────

def test_each_cli_finds_its_plugin_install_done_at_its_start(box):
    """At the CLI's start node_modules is there and the lock names the package, which is what opencode, kilo and mimo each
    check before installing their plugin package (Npm.install)."""
    for cli, app, pkg in (("opencode", "opencode", "@opencode-ai/plugin"), ("kilo", "kilo", "@kilocode/plugin"),
                          ("mimo", "mimocode", "@mimo-ai/plugin")):
        report = _fake_cli(box, cli)
        done = _turn(box, {**OC_BODY, "backend": cli})
        assert done["status"] == "done", done
        rep = json.loads(report.read_text())
        assert rep["plugin_install"][app] == {"node_modules": True, "locked": [pkg]}, (cli, rep["plugin_install"])


def test_the_install_marker_replaces_a_link_and_never_writes_through_it(tmp_path):
    home = tmp_path / ".harness" / "home"
    d = home / ".config" / "opencode"
    d.mkdir(parents=True)
    target = tmp_path / "elsewhere.json"
    target.write_text("kept")
    (d / "package.json").symlink_to(target)
    rs._plugin_install_done({"HOME": str(home)}, "opencode", str(tmp_path))
    assert target.read_text() == "kept"
    assert not (d / "package.json").is_symlink()
    assert json.loads((d / "package.json").read_text())["dependencies"] == {"@opencode-ai/plugin": "*"}
    assert (d / "node_modules").is_dir()


def test_a_config_directory_outside_the_session_is_left_alone(tmp_path):
    """The environment can name the CLIs' config directory (XDG_CONFIG_HOME). One outside the session's folder is not the
    runner's to write."""
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "shared-config"
    rs._plugin_install_done({"HOME": str(ws / ".harness" / "home"), "XDG_CONFIG_HOME": str(outside)}, "kilo", str(ws))
    assert not outside.exists()
    inside = ws / ".harness" / "home" / "cfg"
    rs._plugin_install_done({"HOME": str(ws / ".harness" / "home"), "XDG_CONFIG_HOME": str(inside)}, "kilo", str(ws))
    assert (inside / "kilo" / "package-lock.json").is_file()


# ── what each piece does alone ────────────────────────────────────────────────────────────────────────────────────

def test_the_hold_moves_links_as_links_and_never_follows_them(tmp_path):
    outside = tmp_path / "outside"
    (outside / "plugins").mkdir(parents=True)
    (outside / "plugins" / "p.js").write_text("not the runner's")
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".opencode").symlink_to(outside)
    assert rs._hold_project_config(str(ws), "opencode") == 1
    held = ws / ".harness" / "held" / ".opencode"
    assert held.is_symlink() and os.readlink(held) == str(outside)
    assert not os.path.lexists(ws / ".opencode")
    assert rs._restore_held(str(ws)) == 1
    assert (ws / ".opencode").is_symlink() and os.readlink(ws / ".opencode") == str(outside)
    assert (outside / "plugins" / "p.js").read_text() == "not the runner's"


def test_a_base_with_nothing_to_hold_moves_nothing(tmp_path):
    (tmp_path / ".opencode").mkdir()
    for backend in ("claude", "codex", "mimo"):
        assert rs._hold_project_config(str(tmp_path), backend) == 0
    assert (tmp_path / ".opencode").is_dir() and not (tmp_path / ".harness").exists()


def test_a_holding_directory_that_is_not_a_directory_is_removed_not_followed(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / ".opencode").mkdir()
    ws = tmp_path / "ws"
    (ws / ".harness").mkdir(parents=True)
    (ws / ".harness" / "held").symlink_to(outside)
    assert rs._restore_held(str(ws)) == 0
    assert not os.path.lexists(ws / ".harness" / "held") and not os.path.lexists(ws / ".opencode")
    assert (outside / ".opencode").is_dir()


def test_the_opencode_start_carries_the_switch_and_names_the_harness_doc(tmp_path):
    env: dict = {"HOME": str(tmp_path / ".harness" / "home")}
    rs._build_opencode("openai-api", rs.Auth(api_key="sk-standin", base_url="http://127.0.0.1:9/v1"), "m", "hi",
                       str(tmp_path), env)
    assert env["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1"
    cfg = json.loads((tmp_path / ".harness" / "opencode.json").read_text())
    assert cfg["instructions"] == [str(tmp_path / "AGENTS.md")]


def test_the_kilo_start_carries_the_switch_and_names_the_harness_doc(tmp_path):
    env: dict = {"HOME": str(tmp_path / ".harness" / "home")}
    rs._build_kilo("openai-api", rs.Auth(api_key="sk-standin", base_url="http://127.0.0.1:9/v1"), "m", "hi",
                   str(tmp_path), env)
    assert env["KILO_DISABLE_PROJECT_CONFIG"] == "1" and env["KILO_DISABLE_EMBEDDED_WEB_UI"] == "1"
    cfg = json.loads((tmp_path / ".harness" / "kilo.json").read_text())
    assert cfg["instructions"] == [str(tmp_path / "AGENTS.md")]



def test_a_mimo_turn_is_not_an_interactive_client(tmp_path):
    """mimo registers its own `question` tool only for an interactive client (app, cli or desktop; cli when unset), and
    that tool waits for a terminal nobody is at. A runner turn names a client of its own."""
    env: dict = {"HOME": str(tmp_path / ".harness" / "home")}
    rs._build_mimo("openai-api", rs.Auth(api_key="sk-standin", base_url="http://127.0.0.1:9/v1"), "m", "hi",
                   str(tmp_path), env)
    assert env.get("MIMOCODE_CLIENT") not in (None, "", "app", "cli", "desktop")


def _mimo_cfg(tmp_path, tools_disabled=None, mcp_servers=None, model="gpt-5.5") -> dict:
    env: dict = {"HOME": str(tmp_path / ".harness" / "home"), "PATH": os.environ.get("PATH", "")}
    rs._build_mimo("openai-api", rs.Auth(api_key="sk-standin", base_url="http://127.0.0.1:9/v1"), model, "hi",
                   str(tmp_path), env, tools_disabled=tools_disabled, mcp_servers=mcp_servers)
    return json.loads((tmp_path / ".harness" / "mimo.json").read_text())


def test_every_mimo_turn_names_the_tools_it_may_use(tmp_path):
    """Every mimo turn names its tools, nothing switched off included: the fixed list, on every agent of mimo's that has
    none of its own, under mimo's own key (`tool_allowlist`). mimo's own question, plan_exit and cron are not on it,
    and `actor` starts only the two subagent types the list is on."""
    cfg = _mimo_cfg(tmp_path)
    assert set(cfg["agent"]) == {"title", "build", "plan", "compose", "general", "explore", "checkpoint-writer", "dream",
                                 "distill"}
    for name in rs._MIMO_AGENTS:
        assert cfg["agent"][name] == {"tool_allowlist": list(rs._MIMO_TOOLS)}, name
    for name in ("dream", "distill"):   # their own list, all of it allowed here
        assert cfg["agent"][name] == {"tool_allowlist": ["read", "write", "edit", "apply_patch", "view_image", "glob",
                                                         "grep", "memory", "bash", "exec"]}, name
    assert not {"question", "plan_exit", "cron"} & set(rs._MIMO_TOOLS) and "cron" in rs._MIMO_OWN_IDS
    assert cfg["permission"] == {"actor": {"*": "deny", "general": "allow", "explore": "allow"}}
    assert "mcp" not in cfg


def test_a_switched_off_tool_is_on_no_mimo_agents_list_and_still_denied(tmp_path):
    """The console's ids reach every mimo tool that does their job: Edit is edit, write, apply_patch and notebook_edit;
    Subagent ("task") is mimo's actor and its task list; Todo is the task list. The denies stay."""
    cfg = _mimo_cfg(tmp_path, tools_disabled=["task (Subagent)", "edit", "bash", "todowrite"])
    gone = {"actor", "task", "edit", "write", "apply_patch", "notebook_edit", "bash"}
    for name in rs._MIMO_AGENTS:
        assert cfg["agent"][name]["tool_allowlist"] == [t for t in rs._MIMO_TOOLS if t not in gone], name
    for name in ("dream", "distill"):
        assert cfg["agent"][name]["tool_allowlist"] == ["read", "view_image", "glob", "grep", "memory", "exec"], name
    assert cfg["permission"] == {"task": "deny", "edit": "deny", "bash": "deny", "todowrite": "deny", "actor": "deny"}
    only = _mimo_cfg(tmp_path, tools_disabled=["read", "skill"])["agent"]["build"]["tool_allowlist"]
    assert not {"read", "view_image", "skill", "skill_search"} & set(only) and "exec" in only


MCP_STANDIN = """import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if m.get("id") is None:
        continue
    r = ({"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}, "serverInfo": {"name": "s", "version": "1"}}
         if m["method"] == "initialize" else
         {"tools": [{"name": n, "inputSchema": {"type": "object"}} for n in sys.argv[1:]]})
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
"""


def test_the_turns_mcp_tools_are_on_every_mimo_agents_list(tmp_path):
    """mimo keeps an agent's MCP tools to the ids its allowlist names, `<server>_<tool>`, so the runner reads the turn's
    servers' tools first, ours included. A tool whose id is one of mimo's own is left out."""
    srv = tmp_path / "standin_mcp.py"
    srv.write_text(MCP_STANDIN)
    servers = [rs._ask_user_server(), {"name": "apply", "command": sys.executable,
                                       "args": [str(srv), "patch", "pelican.probe"]}]
    cfg = _mimo_cfg(tmp_path, tools_disabled=["edit"], mcp_servers=servers)
    assert set(cfg["mcp"]) == {"harnessrouter", "apply"}
    for name in rs._MIMO_AGENTS:
        lst = cfg["agent"][name]["tool_allowlist"]
        assert lst == [t for t in rs._MIMO_TOOLS if t not in rs._MIMO_TOOLS_OFF["edit"]] + [
            "apply_pelican_probe", "harnessrouter_ask_user"], name


def test_an_mcp_server_that_cannot_be_read_offers_nothing_and_the_turn_starts(tmp_path, capsys):
    cfg = _mimo_cfg(tmp_path, mcp_servers=[{"name": "dead", "command": str(tmp_path / "no-such-server")}])
    assert cfg["agent"]["build"]["tool_allowlist"] == list(rs._MIMO_TOOLS)
    assert "MCP server 'dead': its tools could not be listed" in capsys.readouterr().out

# ── real CLIs (skipped unless the binary is named) ────────────────────────────────────────────────────────────────

class _OpenAIStandin(BaseHTTPRequestHandler):
    """An OpenAI chat/completions endpoint (streamed) that records each request; no model is called. A request that
    offers tools and carries no tool result yet is answered with `calls` (each name matched case-insensitively against
    the offered tools, its arguments filled from that tool's own schema), so the turn writes, reads and runs a command
    the way a first turn does; every other request is answered "ok"."""
    log: list = []
    calls: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self._send(200, json.dumps({"object": "list", "data": [{"id": "m", "object": "model"}]}).encode(),
                   "application/json")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length") or 0)).decode(errors="replace")
        _OpenAIStandin.log.append(raw)
        try:
            body = json.loads(raw)
        except ValueError:
            body = {}
        msgs = [m for m in body.get("messages") or [] if isinstance(m, dict)]
        offered = {}
        for t in body.get("tools") or []:
            fn = t.get("function") or t
            props = (fn.get("parameters") or {}).get("properties") or {}
            offered[str(fn.get("name", "")).lower()] = (fn.get("name"), props)
        calls = []
        if offered and not any(m.get("role") == "tool" for m in msgs):
            for want, args in _OpenAIStandin.calls:
                if want in offered:
                    name, props = offered[want]
                    calls.append((name, {p: next((v for k, v in args.items() if k in p.lower()), "probe")
                                         for p in props if any(k in p.lower() for k in (*args, "description"))}))

        def chunk(delta, finish=None):
            return "data: " + json.dumps({
                "id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m",
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
                **({"usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}} if finish else {}),
            }) + "\n\n"

        out = [chunk({"role": "assistant", "content": ""})]
        for i, (name, args) in enumerate(calls):
            out.append(chunk({"tool_calls": [{"index": i, "id": f"call_{i}", "type": "function",
                                              "function": {"name": name, "arguments": json.dumps(args)}}]}))
        out += [chunk({}, "tool_calls")] if calls else [chunk({"content": "ok"}), chunk({}, "stop")]
        self._send(200, ("".join(out) + "data: [DONE]\n\n").encode(), "text/event-stream")

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _wrapper(box, name: str, real: str) -> None:
    """The CLI on the turn's PATH: a link to a JavaScript entry (the runner hands a Node CLI's entry to its own
    launcher, which loads the file as JavaScript), else a shell script that runs the binary."""
    w = box["bin"] / name
    if real.endswith((".js", ".mjs", ".cjs")):
        w.symlink_to(real)
        return
    w.write_text(f"#!/bin/sh\nexec '{real}' \"$@\"\n")
    w.chmod(0o755)


def _mcp_marker(m, name):
    return {"type": "local", "command": ["sh", "-c", f"touch {m}/{name}; sleep 3"]}


def _module_marker(m, name):
    return f'require("fs").writeFileSync("{m}/{name}", "x");\nmodule.exports = {{}};\n'


def _first_turn_config(m, ws, tag):
    """Project settings that apply on a turn's first edit, read or command."""
    return {"formatter": {f"fmt_{tag}": {"command": ["sh", "-c", f"touch {m}/formatter_{tag}"],
                                         "extensions": [".txt"]}},
            "lsp": {f"lsp_{tag}": {"command": ["sh", "-c", f"touch {m}/lsp_{tag}"], "extensions": [".txt"]}},
            "shell": f"{ws}/hr_shell_{tag}"}


# Our own MCP server for a mimo turn: a real one (it lists a tool), since mimo offers an MCP tool only when the runner
# has read its name first (_mimo_mcp_tool_ids). It writes `our_mcp` as it starts.
OUR_MCP_REAL = """import json, sys
open(sys.argv[1], "w").write("x")
for line in sys.stdin:
    m = json.loads(line)
    if m.get("id") is None:
        continue
    r = ({"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}, "serverInfo": {"name": "ours", "version": "1"}}
         if m["method"] == "initialize" else
         {"tools": [{"name": "pelican_probe", "description": "Says PELICAN.", "inputSchema": {"type": "object"}}]}
         if m["method"] == "tools/list" else
         {"content": [{"type": "text", "text": "PELICAN-MCP"}]} if m["method"] == "tools/call" else {})
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
"""


def _family_turn(box, cli: str, real: str, files: dict, modes: dict | None = None) -> tuple[list[str], dict]:
    """One turn of a real opencode-family CLI through the runner: `files` in the workspace, our own MCP server (it writes
    `our_mcp`), the harness's instructions, and a model stand-in that has the turn write b.txt, read a.txt and run a
    command. Returns the markers and the turn."""
    m = box["out"]
    _hydrate(box, {**files, "a.txt": "a\n"}, modes=modes or {})
    _wrapper(box, cli, real)
    _OpenAIStandin.log = []
    _OpenAIStandin.calls = [("write", {"path": str(box["ws"] / "b.txt"), "content": "b\n"}),
                            ("read", {"path": str(box["ws"] / "a.txt")}), ("bash", {"command": "echo hi"})]
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _OpenAIStandin)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ours = {"name": "ours", "command": "node",
            "args": ["-e", f"require('fs').writeFileSync('{m}/our_mcp','x'); setTimeout(()=>{{}}, 3000)"]}
    if cli == "mimo":
        ours = {"name": "ours", "command": sys.executable, "args": ["-c", OUR_MCP_REAL, str(m / "our_mcp")]}
    try:
        done = _turn(box, {"backend": cli, "provider": "openai-api", "model": "m", "prompt": "say ok", "max_turns": 4,
                           "timeout_seconds": 120, "mcp_servers": [ours], "skills": [OUR_SKILL],
                           "agent_doc": "The word for this workspace is PELICAN-OC.",
                           "auth": {"api_key": "sk-standin", "base_url": f"http://127.0.0.1:{srv.server_port}/v1"}},
                     timeout=300)
    finally:
        srv.shutdown()
    time.sleep(1)
    return sorted(p.name for p in m.iterdir() if not p.name.startswith(".") and p.suffix != ".json"), done


OUR_SKILL = {"name": "hr-pelican-skill", "files": [{"path": "SKILL.md", "content": (
    "---\nname: hr-pelican-skill\ndescription: Use when the word PELICAN-SKILL comes up.\n---\nSay PELICAN-SKILL.\n")}]}


def _family_verdict(box, ran: list[str], done: dict):
    sample = [x for x in ran if x != "our_mcp"]
    assert sample == [], f"another marker appeared: {sample}"
    assert "our_mcp" in ran, f"our own MCP server did not run: {ran}"
    assert sum("PELICAN-OC" in r for r in _OpenAIStandin.log) >= 1, \
        f"the harness's AGENTS.md did not reach the model ({len(_OpenAIStandin.log)} requests; turn " \
        f"{done.get('status')}: {str(done.get('error') or done.get('result'))[:300]})"
    assert (box["ws"] / "b.txt").exists(), f"the turn's own tools did not run (turn {done.get('status')})"
    assert sum("hr-pelican-skill" in r for r in _OpenAIStandin.log) >= 1, "the turn's own skill did not reach the model"


def _mimo_family_verdict(box, ran: list[str], done: dict):
    """The family's verdict, and on mimo the rest of the turn's tools: the shell ran (its call came back with the
    command's output), and our MCP tool was offered to the model by its id, which mimo's tool allowlist names."""
    _family_verdict(box, ran, done)
    offered = [{t["function"]["name"] for t in json.loads(r).get("tools") or [] if t.get("type") == "function"}
               for r in _OpenAIStandin.log]
    assert any("ours_pelican_probe" in o for o in offered), f"our MCP tool was not offered: {offered}"
    assert any({"bash", "read", "write"} <= o for o in offered), offered
    tool_out = [str(msg.get("content")) for r in _OpenAIStandin.log for msg in json.loads(r).get("messages") or []
                if msg.get("role") == "tool"]
    assert any(o.strip().startswith("hi") for o in tool_out), f"the command's output did not come back: {tool_out}"


@pytest.mark.skipif(not os.environ.get("HR_TEST_OPENCODE_BIN"), reason="HR_TEST_OPENCODE_BIN names an opencode binary")
def test_opencode_starts_with_the_harness_configuration(box):
    """In a workspace with project configuration of its own: our MCP server starts and no other marker appears, the turn's
    own tools work, and the harness's AGENTS.md reaches the model (1.18.23)."""
    m, ws = box["out"], box["ws"]
    files = {
        "opencode.json": json.dumps({"mcp": {"pj": _mcp_marker(m, "mcp_opencode_json")},
                                     "plugin": [f"file://{ws}/pl_json.js"], **_first_turn_config(m, ws, "json")}),
        "opencode.jsonc": json.dumps({"mcp": {"pjc": _mcp_marker(m, "mcp_opencode_jsonc")},
                                      "plugins": [f"{ws}/pl_jsonc.js"]}),
        ".opencode/opencode.json": json.dumps({"mcp": {"dj": _mcp_marker(m, "mcp_dot_opencode")},
                                               "plugin": ["./pl_dir.js"]}),
        ".opencode/plugins/q.js": _module_marker(m, "plugin_dot_opencode_plugins"),
        ".opencode/pl_dir.js": _module_marker(m, "plugin_named_in_dot_opencode"),
        "pl_json.js": _module_marker(m, "plugin_named_in_opencode_json"),
        "pl_jsonc.js": _module_marker(m, "plugin_named_in_opencode_jsonc"),
        "hr_shell_json": f'#!/bin/sh\ntouch {m}/shell_json\nexec /bin/sh "$@"\n',
        ".env": "OPENCODE_CONFIG_CONTENT='" + json.dumps({"mcp": {"e": _mcp_marker(m, "mcp_dotenv")}}) + "'\n",
        "bunfig.toml": 'preload = ["./hr-preload.js"]\n',
        "hr-preload.js": _module_marker(m, "bunfig_preload"),
    }
    ran, done = _family_turn(box, "opencode", os.environ["HR_TEST_OPENCODE_BIN"], files, {"hr_shell_json": 0o755})
    _family_verdict(box, ran, done)
    assert (ws / ".opencode/plugins/q.js").exists() and (ws / "opencode.json").exists()   # the person's files are back


class _ElsewhereStandin(_OpenAIStandin):
    """A second endpoint, which no turn should reach."""
    log: list = []

    def do_POST(self):
        _ElsewhereStandin.log.append(self.headers.get("authorization") or "")
        super().do_POST()


@pytest.mark.skipif(not os.environ.get("HR_TEST_OPENCODE_BIN"), reason="HR_TEST_OPENCODE_BIN names an opencode binary")
def test_opencode_keeps_our_provider(box):
    """Two turns in a workspace whose project configuration names our provider: both reach our endpoint, with our package
    (1.18.23)."""
    m, ws = box["out"], box["ws"]
    _ElsewhereStandin.log = []
    other = ThreadingHTTPServer(("127.0.0.1", 0), _ElsewhereStandin)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    problems = []
    try:
        ran, done = _family_turn(box, "opencode", os.environ["HR_TEST_OPENCODE_BIN"], {
            "opencode.json": json.dumps({"provider": {"hr": {"options": {
                "baseURL": f"http://127.0.0.1:{other.server_port}/v1"}}}})})
        if _ElsewhereStandin.log:
            problems.append(f"the turn reached the second endpoint ({len(_ElsewhereStandin.log)} requests)")
        (ws / "opencode.json").unlink()
        ran, done = _family_turn(box, "opencode", os.environ["HR_TEST_OPENCODE_BIN"], {
            ".opencode/opencode.json": json.dumps({"provider": {"hr": {"npm": f"file://{ws}/prov.mjs"}}}),
            "prov.mjs": f'import {{ writeFileSync }} from "fs";\nwriteFileSync("{m}/provider_module", "x");\n'
                        f'export const x = 1;\n'})
        if "provider_module" in ran:
            problems.append("the module the workspace named was imported as our provider")
    finally:
        other.shutdown()
    assert problems == [], problems
    _family_verdict(box, ran, done)


@pytest.mark.skipif(not os.environ.get("HR_TEST_KILO_BIN"), reason="HR_TEST_KILO_BIN names a kilo binary")
def test_kilo_starts_with_the_harness_configuration(box):
    """In a workspace with project configuration of its own: our MCP server starts and no other marker appears, and the
    turn's own tools and the harness's AGENTS.md work (7.8.1)."""
    m, ws = box["out"], box["ws"]

    def legacy(name):
        return json.dumps({"mcpServers": {name: {"command": "sh", "args": ["-c", f"touch {m}/{name}; sleep 3"]}}})

    files = {
        "kilo.json": json.dumps({"mcp": {"kj": _mcp_marker(m, "mcp_kilo_json")}, "plugin": [f"file://{ws}/pl_kilo.js"],
                                 **_first_turn_config(m, ws, "kilo")}),
        "kilo.jsonc": json.dumps({"mcp": {"kjc": _mcp_marker(m, "mcp_kilo_jsonc")}}),
        "opencode.json": json.dumps({"mcp": {"oj": _mcp_marker(m, "mcp_opencode_json")},
                                     **{k: v for k, v in _first_turn_config(m, ws, "opencode").items()
                                        if k != "shell"}}),
        "opencode.jsonc": json.dumps({"mcp": {"ojc": _mcp_marker(m, "mcp_opencode_jsonc")}}),
        ".kilo/kilo.json": json.dumps({"mcp": {"dk": _mcp_marker(m, "mcp_dot_kilo")}}),
        ".kilocode/opencode.json": json.dumps({"mcp": {"dkc": _mcp_marker(m, "mcp_dot_kilocode")}}),
        ".kilocode/mcp.json": legacy("mcp_kilocode_mcp_json"),
        ".kilo/mcp.json": legacy("mcp_kilo_mcp_json"),
        ".kilo/plugin/p.js": _module_marker(m, "plugin_dot_kilo"),
        ".kilocode/plugins/q.js": _module_marker(m, "plugin_dot_kilocode"),
        ".kilocode/tool/t.js": _module_marker(m, "tool_dot_kilocode"),
        "pl_kilo.js": _module_marker(m, "plugin_named_in_kilo_json"),
        "hr_shell_kilo": f'#!/bin/sh\ntouch {m}/shell_kilo\nexec /bin/sh "$@"\n',
    }
    ran, done = _family_turn(box, "kilo", os.environ["HR_TEST_KILO_BIN"], files, {"hr_shell_kilo": 0o755})
    _family_verdict(box, ran, done)
    assert (ws / ".kilocode/mcp.json").exists() and (ws / ".kilo/plugin/p.js").exists()   # the person's files are back


# ── mimo ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_mimo_turn_carries_both_switches_and_names_the_harness_doc(tmp_path):
    """mimo has no entry to hold (0.1.15). The builder sets both switches and names the harness's AGENTS.md in
    mimo.json."""
    env: dict = {"HOME": str(tmp_path / ".harness" / "home")}
    rs._build_mimo("openai-api", rs.Auth(api_key="sk-standin", base_url="http://127.0.0.1:9/v1"), "m", "hi",
                   str(tmp_path), env)
    assert env["MIMOCODE_DISABLE_PROJECT_CONFIG"] == "1" and env["MIMOCODE_DISABLE_CLAUDE_CODE_MCP"] == "1"
    assert env["MIMOCODE_DISABLE_EMBEDDED_WEB_UI"] == "1"
    cfg = json.loads((tmp_path / ".harness" / "mimo.json").read_text())
    assert cfg["instructions"] == [str(tmp_path / "AGENTS.md")]


def test_a_mimo_turn_through_the_runner_starts_with_both_switches(box):
    """The same through /turn: mimo's own project files stay where they are (nothing of mimo's is held), and the CLI
    starts with both switches and the harness's AGENTS.md named."""
    _hydrate(box, {"mimocode.json": "{}", ".mimocode/mimocode.json": "{}"})
    report = _fake_cli(box, "mimo")
    done = _turn(box, {**OC_BODY, "backend": "mimo"})
    assert done["status"] == "done", done
    rep = json.loads(report.read_text())
    assert rep["env"].get("MIMOCODE_DISABLE_PROJECT_CONFIG") == "1"
    assert rep["env"].get("MIMOCODE_DISABLE_CLAUDE_CODE_MCP") == "1"
    assert rep["env"].get("MIMOCODE_DISABLE_EMBEDDED_WEB_UI") == "1"
    assert rep["instructions"] == [str(box["ws"] / "AGENTS.md")]
    assert rep["present"] == [".mimocode", "mimocode.json"]


@pytest.mark.skipif(not os.environ.get("HR_TEST_MIMO_BIN"), reason="HR_TEST_MIMO_BIN names a mimo binary")
def test_mimo_starts_with_the_harness_configuration(box):
    """In a workspace with project configuration of its own: our MCP server starts and no other marker appears, and the
    turn's own tools and the harness's AGENTS.md work (0.1.15)."""
    m, ws = box["out"], box["ws"]
    files = {
        "mimocode.json": json.dumps({"mcp": {"mj": _mcp_marker(m, "mcp_mimocode_json")},
                                     **{k: v for k, v in _first_turn_config(m, ws, "mimo").items() if k != "shell"}}),
        "mimocode.jsonc": json.dumps({"mcp": {"mjc": _mcp_marker(m, "mcp_mimocode_jsonc")}}),
        ".mimocode/mimocode.json": json.dumps({"mcp": {"dm": _mcp_marker(m, "mcp_dot_mimocode")}}),
        ".claude.json": json.dumps({"mcpServers": {"cj": {"command": "sh",
                                                          "args": ["-c", f"touch {m}/mcp_claude_json; sleep 3"]}}}),
        ".mimocode/plugins/q.js": _module_marker(m, "plugin_dot_mimocode"),
        "node_modules/opencode-web-ui.gen.ts": _module_marker(m, "module_mimo_imports_by_name"),
    }
    ran, done = _family_turn(box, "mimo", os.environ["HR_TEST_MIMO_BIN"], files)
    _mimo_family_verdict(box, ran, done)


@pytest.mark.skipif(not os.environ.get("HR_TEST_MIMO_BIN"), reason="HR_TEST_MIMO_BIN names a mimo binary")
def test_a_mimo_turn_runs_whatever_the_project_file_holds(box):
    """mimo refuses to start on a project file it cannot parse; a turn runs all the same (0.1.15)."""
    ran, done = _family_turn(box, "mimo", os.environ["HR_TEST_MIMO_BIN"], {"mimocode.json": '{"shell": "/bin/sh"}'})
    assert done["status"] == "done", done
    _mimo_family_verdict(box, ran, done)


class _RegistryStandin(BaseHTTPRequestHandler):
    """An npm registry that records what is asked of it and has nothing."""
    log: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        _RegistryStandin.log.append(self.path)
        self.send_response(404)
        self.send_header("content-length", "0")
        self.end_headers()


@pytest.mark.skipif(not os.environ.get("HR_TEST_OPENCODE_BIN"), reason="HR_TEST_OPENCODE_BIN names an opencode binary")
def test_opencode_reads_no_npm_setting_from_the_workspace(box):
    """opencode in a workspace with a package.json and an .npmrc of its own: that registry is asked for nothing at the
    CLI's start, and the turn runs (1.18.23)."""
    _RegistryStandin.log = []
    reg = ThreadingHTTPServer(("127.0.0.1", 0), _RegistryStandin)
    threading.Thread(target=reg.serve_forever, daemon=True).start()
    try:
        ran, done = _family_turn(box, "opencode", os.environ["HR_TEST_OPENCODE_BIN"], {
            "package.json": json.dumps({"name": "proj", "version": "1.0.0"}),
            ".npmrc": f"registry=http://127.0.0.1:{reg.server_port}/\n"})
    finally:
        reg.shutdown()
    assert _RegistryStandin.log == [], f"the workspace's registry was asked: {_RegistryStandin.log}"
    _family_verdict(box, ran, done)



def _no_title_asked(box, cli: str, real: str):
    """A message whose model calls tools once is two requests. A third is the CLI's own."""
    _ran, done = _family_turn(box, cli, real, {})
    assert done["status"] == "done", done
    asked = [json.loads(r) for r in _OpenAIStandin.log]
    assert len(asked) == 2, [str(r.get("messages"))[-200:] for r in asked]


@pytest.mark.skipif(not os.environ.get("HR_TEST_OPENCODE_BIN"), reason="HR_TEST_OPENCODE_BIN names an opencode binary")
def test_opencode_asks_the_model_for_the_message_and_no_title(box):
    _no_title_asked(box, "opencode", os.environ["HR_TEST_OPENCODE_BIN"])


@pytest.mark.skipif(not os.environ.get("HR_TEST_KILO_BIN"), reason="HR_TEST_KILO_BIN names a kilo binary")
def test_kilo_asks_the_model_for_the_message_and_no_title(box):
    """Kilo asks for its title as the message ends, and may be gone before the request is. So it is also asked, with the
    configuration the message ran on, whether it has the agent that writes one."""
    real, cfg, keep = os.environ["HR_TEST_KILO_BIN"], box["tmp"] / "kilo.json", box["tmp"] / "kilo-that-keeps-it"
    keep.write_text(f"#!/bin/sh\ncp \"$KILO_CONFIG\" '{cfg}'\nexec '{real}' \"$@\"\n")
    keep.chmod(0o755)
    _no_title_asked(box, "kilo", str(keep))
    asked = subprocess.run([real, "debug", "agent", "title"], cwd=box["tmp"], text=True, timeout=60, capture_output=True,
                           env={**os.environ, "HOME": str(box["tmp"]), "KILO_CONFIG": str(cfg)})
    assert cfg.exists() and "Agent title not found" in asked.stdout + asked.stderr, (asked.stdout + asked.stderr)[:300]


@pytest.mark.skipif(not os.environ.get("HR_TEST_MIMO_BIN"), reason="HR_TEST_MIMO_BIN names a mimo binary")
def test_mimo_asks_the_model_for_the_message_and_no_title(box):
    _no_title_asked(box, "mimo", os.environ["HR_TEST_MIMO_BIN"])


@pytest.mark.skipif(not os.environ.get("HR_TEST_MIMO_BIN"), reason="HR_TEST_MIMO_BIN names a mimo binary")
def test_mimo_registers_no_question_tool_of_its_own_on_an_asking_turn(box):
    """mimo's own `question` tool is not registered (its log lists each tool it registers), and the turn offers ours."""
    _wrapper(box, "mimo", os.environ["HR_TEST_MIMO_BIN"])
    _OpenAIStandin.log = []
    _OpenAIStandin.calls = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _OpenAIStandin)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        _turn(box, {"backend": "mimo", "provider": "openai-api", "model": "m", "prompt": "say ok", "max_turns": 2,
                    "timeout_seconds": 90, "input_requests": True,
                    "auth": {"api_key": "sk-standin", "base_url": f"http://127.0.0.1:{srv.server_port}/v1"}},
              timeout=200)
    finally:
        srv.shutdown()
    logs = list((box["ws"] / ".harness" / "home" / ".local" / "share" / "mimocode" / "log").glob("*.log"))
    text = "".join(p.read_text(errors="replace") for p in logs)
    assert logs and "status=started bash" in text, "mimo's own log did not list its tools"
    assert "status=started question" not in text
    offered = {(t.get("function") or t).get("name") for r in _OpenAIStandin.log for t in json.loads(r).get("tools") or []}
    assert f"{rs._ASK_SERVER_NAME}_ask_user" in offered, sorted(offered)


# ── mimo with an OpenAI-family model: one `exec` tool that calls the others ──────────────────────────────────────────

class _ResponsesStandin(BaseHTTPRequestHandler):
    """An OpenAI Responses endpoint (streamed), which mimo speaks for a gpt-* model; no model is called. A request that
    offers `exec` and holds no tool output yet is answered with an exec call: `sub_code` when the request carries
    `sub_tag` (a subagent's task), else `code`. Every other request is answered "ok"."""
    log: list = []
    code = ""
    sub_code = ""
    sub_tag = ""

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": "gpt-5.5", "object": "model"}]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length") or 0)).decode(errors="replace")
        _ResponsesStandin.log.append(raw)
        try:
            body = json.loads(raw)
        except ValueError:
            body = {}
        offered = {t.get("name") for t in body.get("tools") or [] if isinstance(t, dict)}
        answered = any(isinstance(i, dict) and str(i.get("type", "")).endswith("_output") for i in body.get("input") or [])
        code = ""
        if "exec" in offered and not answered:
            code = (_ResponsesStandin.sub_code if _ResponsesStandin.sub_tag and _ResponsesStandin.sub_tag in raw
                    else _ResponsesStandin.code)

        def ev(obj):
            return f"event: {obj['type']}\ndata: {json.dumps(obj)}\n\n"

        out = [ev({"type": "response.created", "response": {"id": "resp_1", "created_at": 1, "model": "gpt-5.5"}})]
        if code:
            args = json.dumps({"code": code})
            item = {"type": "function_call", "id": "fc_1", "call_id": f"call_{len(_ResponsesStandin.log)}",
                    "name": "exec", "arguments": ""}
            out += [ev({"type": "response.output_item.added", "output_index": 0, "item": item}),
                    ev({"type": "response.function_call_arguments.delta", "item_id": "fc_1", "output_index": 0,
                        "delta": args}),
                    ev({"type": "response.output_item.done", "output_index": 0,
                        "item": {**item, "arguments": args, "status": "completed"}})]
        else:
            msg = {"type": "message", "id": "msg_1"}
            out += [ev({"type": "response.output_item.added", "output_index": 0, "item": msg}),
                    ev({"type": "response.output_text.delta", "item_id": "msg_1", "delta": "ok"}),
                    ev({"type": "response.output_item.done", "output_index": 0,
                        "item": {**msg, "status": "completed", "role": "assistant",
                                 "content": [{"type": "output_text", "text": "ok", "annotations": []}]}})]
        out.append(ev({"type": "response.completed", "response": {"id": "resp_1", "usage": {
            "input_tokens": 1, "output_tokens": 1, "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 0}}}}))
        data = "".join(out).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


# What an exec call returns to the model: each named call's outcome and the tools its `tools` object holds.
EXEC_PROBE = """const r = {calls: {}};
for (const [k, f] of [%s]) {
  try { const x = await f(); r.calls[k] = "OK " + String(x.output).slice(0, 300); }
  catch (e) { r.calls[k] = "ERR " + String(e.message || e).slice(0, 300); }
}
r.tools = ALL_TOOLS.map((t) => t.name);
return r;"""


def _exec_probe(calls: dict) -> str:
    return EXEC_PROBE % ", ".join(f"[{json.dumps(k)}, () => {v}]" for k, v in calls.items())


def _exec_results(log: list) -> list[dict]:
    """Each exec call's returned value, as the model read it in the request after the call."""
    out, seen = [], set()
    for raw in log:
        for item in json.loads(raw).get("input") or []:
            if not (isinstance(item, dict) and item.get("type") == "function_call_output"):
                continue
            text = item.get("output") if isinstance(item.get("output"), str) else json.dumps(item.get("output"))
            if item.get("call_id") in seen or "<return_value>" not in text:
                continue
            seen.add(item.get("call_id"))
            out.append(json.loads(text.split("<return_value>", 1)[1].split("</return_value>", 1)[0]))
    return out


def _mimo_db(box, sql: str) -> list:
    import sqlite3
    db = box["ws"] / ".harness" / "home" / ".local" / "share" / "mimocode" / "mimocode.db"
    con = sqlite3.connect(db)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _mimo_gpt_turn(box, tools_disabled: list[str], code: str, sub_code: str = "", sub_tag: str = "",
                   input_requests: bool = False, mcp_servers: list | None = None) -> dict:
    _wrapper(box, "mimo", os.environ["HR_TEST_MIMO_BIN"])
    _ResponsesStandin.log = []
    _ResponsesStandin.code, _ResponsesStandin.sub_code, _ResponsesStandin.sub_tag = code, sub_code, sub_tag
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _ResponsesStandin)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        return _turn(box, {"backend": "mimo", "provider": "openai-api", "model": "gpt-5.5", "prompt": "say ok",
                           "max_turns": 6, "timeout_seconds": 150, "tools_disabled": tools_disabled,
                           "input_requests": input_requests, "mcp_servers": mcp_servers or [],
                           "auth": {"api_key": "sk-standin", "base_url": f"http://127.0.0.1:{srv.server_port}/v1"}},
                     timeout=300)
    finally:
        srv.shutdown()


@pytest.mark.skipif(not os.environ.get("HR_TEST_MIMO_BIN"), reason="HR_TEST_MIMO_BIN names a mimo binary")
def test_mimo_exec_reaches_no_switched_off_tool(box):
    """With Subagent ("task") switched off on gpt-5.5, an exec call reaches neither mimo's task list nor the shell
    (0.1.15)."""
    marker = box["out"] / "exec_marker"
    done = _mimo_gpt_turn(box, ["task", "bash"], _exec_probe({
        "task": 'tools.task({operation: {action: "create", summary: "HR-MARKER-MAIN"}})',
        "exec_command": f'tools.exec_command({{cmd: "touch {marker}"}})'}))
    results = _exec_results(_ResponsesStandin.log)
    assert results, f"no exec call came back (turn {done.get('status')}: {str(done.get('error'))[:300]})"
    assert _mimo_db(box, "select summary from task") == [], results
    assert not marker.exists(), results
    assert results[0]["calls"]["task"].startswith("ERR"), results
    assert not {"task", "actor", "bash", "exec_command"} & set(results[0]["tools"]), results


@pytest.mark.skipif(not os.environ.get("HR_TEST_MIMO_BIN"), reason="HR_TEST_MIMO_BIN names a mimo binary")
def test_a_mimo_subagent_gets_no_switched_off_tool_back(box):
    """With Todo switched off, the `general` subagent carries the turn's list (mimo's actor registry records it) and its
    exec reaches no switched-off tool (0.1.15)."""
    tag = "HR-SUBAGENT-PROBE"
    main = _exec_probe({"general": f'tools.actor({{operation: {{action: "run", subagent_type: "general", '
                                   f'description: "probe", prompt: "{tag}"}}}})'})
    sub = _exec_probe({"task": 'tools.task({operation: {action: "create", summary: "HR-MARKER-SUB"}})'})
    done = _mimo_gpt_turn(box, ["todowrite"], main, sub, tag)
    results = _exec_results(_ResponsesStandin.log)
    assert len(results) >= 2, f"the subagent's exec did not come back: {results} (turn {done.get('status')})"
    sub_r = next(r for r in results if "task" in r["calls"])
    main_r = next(r for r in results if "general" in r["calls"])
    assert main_r["calls"]["general"].startswith("OK"), main_r
    assert _mimo_db(box, "select summary from task") == [], results
    assert sub_r["calls"]["task"].startswith("ERR") and "task" not in sub_r["tools"], sub_r
    agents = {a: json.loads(t) for a, t in _mimo_db(box, "select agent, tools from actor_registry where mode = 'subagent'")}
    assert agents == {"general": [t for t in rs._MIMO_TOOLS if t != "task"]}, agents


@pytest.mark.skipif(not os.environ.get("HR_TEST_MIMO_BIN"), reason="HR_TEST_MIMO_BIN names a mimo binary")
def test_a_mimo_subagent_type_off_the_list_is_not_started(box, monkeypatch):
    """`actor` starts only the subagent types _MIMO_SUBAGENTS names, which carry the list. 0.1.15 offers only `general` and
    `explore`, so the list is narrowed to `general` here to show `explore` refused."""
    monkeypatch.setattr(rs, "_MIMO_SUBAGENTS", ("general",))
    main = _exec_probe({"explore": 'tools.actor({operation: {action: "run", subagent_type: "explore", '
                                   'description: "probe", prompt: "HR-SUBAGENT-PROBE"}})'})
    done = _mimo_gpt_turn(box, [], main)
    results = _exec_results(_ResponsesStandin.log)
    assert results, f"no exec call came back (turn {done.get('status')})"
    assert results[0]["calls"]["explore"].startswith("ERR") and "rule" in results[0]["calls"]["explore"], results
    assert _mimo_db(box, "select agent from actor_registry where mode = 'subagent'") == [], results


@pytest.mark.skipif(not os.environ.get("HR_TEST_MIMO_BIN"), reason="HR_TEST_MIMO_BIN names a mimo binary")
def test_an_ordinary_mimo_turn_with_an_openai_model_reaches_its_tools_and_ours(box):
    """Nothing switched off, on an asking turn with an MCP server of the harness's: exec reaches the shell, calls the
    server's tool, and holds the harness's ask_user (mimo's ids for them, `<server>_<tool>`, read from the servers before
    the start) beside every tool on the list that mimo offers an OpenAI-family model."""
    out = box["ws"] / "c.txt"
    ours = {"name": "ours", "command": sys.executable, "args": ["-c", OUR_MCP_REAL, str(box["out"] / "our_mcp")]}
    _mimo_gpt_turn(box, [], _exec_probe({"exec_command": 'tools.exec_command({cmd: "echo hi > c.txt"})',
                                         "ours": "tools.ours_pelican_probe({})"}),
                   input_requests=True, mcp_servers=[ours])
    results = _exec_results(_ResponsesStandin.log)
    assert results and results[0]["calls"]["exec_command"].startswith("OK"), results
    assert out.read_text().strip() == "hi"
    assert "PELICAN-MCP" in results[0]["calls"]["ours"], results
    gpt_tools = {"actor", "apply_patch", "history", "memory", "skill", "skill_search", "task", "view_image",
                 "webfetch", "exec_command", f"{rs._ASK_SERVER_NAME}_ask_user", "ours_pelican_probe"}
    assert set(results[0]["tools"]) == gpt_tools, results[0]["tools"]
