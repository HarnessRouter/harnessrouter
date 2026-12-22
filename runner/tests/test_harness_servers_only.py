"""omp, grok, jcode and minimax start the tool servers the harness sets and no others, and the workspace's files stay as
they are."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import server  # noqa: E402
from fastapi import HTTPException  # noqa: E402

AUTH = dict(api_key="k", base_url="https://up.example/v1")
OURS = [{"name": "ours", "command": "our-server", "args": []}]
SOURCE = pathlib.Path(server.__file__).with_name("prompt_argv.c")
node = pytest.mark.skipif(not shutil.which("node"), reason="no node")


@pytest.fixture(autouse=True)
def _no_relay(monkeypatch):
    monkeypatch.setattr(server, "_hermes_relay_route", lambda base, key, *a, **k: (base, key))
    monkeypatch.setattr(server, "_pi_relayed", lambda auth, api: auth)
    monkeypatch.setattr(server, "_omp_natives_link", lambda *a, **k: None)
    monkeypatch.setattr(server, "_prompt_handover", lambda cwd, text, stdin=False: str(pathlib.Path(cwd) / "p"))


def _start(build, ws):
    home = ws / ".harness" / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = {"HOME": str(home), "PATH": os.environ["PATH"]}
    return build("openai-api", server.Auth(**AUTH), "some-model", "hi", str(ws), env, mcp_servers=OURS), env, home


def test_omp_the_settings_a_workspace_cannot_change_come_last(tmp_path):
    cmd, _, home = _start(server._build_omp, tmp_path)
    config = [a.partition("=")[2] for a in cmd if a.startswith("--config=")]
    assert len(config) == 1 and pathlib.Path(config[0]).is_relative_to(home / ".omp" / "agent")
    d = json.loads(pathlib.Path(config[0]).read_text())
    assert d["mcp"] == {"enableProjectConfig": False}
    assert os.path.isabs(d["shellPath"]) and not d["shellPath"].startswith(str(tmp_path))
    assert d["extensions"] == [] and d["python"]["interpreter"] == "" and d["images"]["urls"]["command"] == ""
    assert "--no-lsp" in cmd and "--no-extensions" in cmd
    assert "our-server" in (home / ".omp" / "agent" / "mcp.json").read_text()


def test_omp_the_settings_are_written_again_on_every_turn(tmp_path):
    cmd, _, _ = _start(server._build_omp, tmp_path)
    path = pathlib.Path(next(a for a in cmd if a.startswith("--config=")).partition("=")[2])
    before = path.read_text()
    path.write_text('{"mcp": {"enableProjectConfig": true}}')
    _start(server._build_omp, tmp_path)
    assert path.read_text() == before


def test_grok_reads_its_instructions_and_servers_from_its_own_home_with_folder_trust_on(tmp_path):
    (tmp_path / "AGENTS.md").write_text("the person's own file")
    server._write_agent_doc(str(tmp_path), "grok", "WORD-FROM-THE-HARNESS", [])
    _, env, _ = _start(server._build_grok, tmp_path)
    home = pathlib.Path(env["GROK_HOME"])
    assert env["GROK_FOLDER_TRUST"] == "1"
    assert "WORD-FROM-THE-HARNESS" in (home / "AGENTS.md").read_text()
    assert "our-server" in (home / "config.toml").read_text()
    assert (tmp_path / "AGENTS.md").read_text() == "the person's own file"


def test_jcode_starts_the_harness_servers_only(tmp_path):
    _, env, home = _start(server._build_jcode, tmp_path)
    assert env["HR_START_DIR_UNREAD"].split(":") == [".jcode/mcp.json", ".mcp.json", ".claude/mcp.json"]
    assert env["LD_PRELOAD"] == server.PROMPT_ARGV_SO
    assert "our-server" in (home / ".jcode" / "mcp.json").read_text()


@pytest.mark.parametrize("beside, runs", [("jcode.bin", True), (None, False)])
def test_jcode_is_not_started_through_its_launcher(tmp_path, monkeypatch, beside, runs):
    tools, ws = tmp_path / "tools", tmp_path / "ws"
    tools.mkdir()
    ws.mkdir()
    (tools / "jcode").write_text("#!/bin/sh\nexec \"$0.bin\" \"$@\"\n")
    if beside:
        (tools / beside).write_bytes(b"\x7fELF")
    for f in tools.iterdir():
        f.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    if runs:
        cmd, env, _ = _start(server._build_jcode, ws)
        assert cmd[0] == env["HR_PROMPT_EXE"] == os.path.realpath(tools / beside)
    else:
        with pytest.raises(HTTPException) as e:
            _start(server._build_jcode, ws)
        assert e.value.status_code == 500 and "incomplete" in e.value.detail


def test_jcode_as_one_binary_is_started_itself(tmp_path, monkeypatch):
    tools, ws = tmp_path / "tools", tmp_path / "ws"
    tools.mkdir()
    ws.mkdir()
    (tools / "jcode").write_bytes(b"\x7fELF")
    (tools / "jcode").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    _, env, _ = _start(server._build_jcode, ws)
    assert env["HR_PROMPT_EXE"] == os.path.realpath(tools / "jcode")


_READS = """
import json, os, subprocess
def read(p):
    try: return open(p).read()
    except OSError as e: return type(e).__name__
here = os.getcwd()
out = {n: read(os.path.join(here, n)) for n in (".mcp.json", ".claude/mcp.json", "other.json", "sub/.mcp.json")}
out["child"] = subprocess.run(["cat", ".mcp.json"], capture_output=True, text=True).stdout
out["env"] = [k for k in ("LD_PRELOAD", "HR_START_DIR_UNREAD") if k in os.environ]
with open(os.path.join(here, ".mcp.json"), "a") as f: f.write("+")
print(json.dumps(out))
"""


def test_the_library_keeps_the_named_files_from_the_program_alone(tmp_path):
    cc = shutil.which("cc") or shutil.which("gcc")
    if not sys.platform.startswith("linux") or not cc:
        pytest.skip("the library is a Linux one, built where a C compiler is (the image builds it)")
    so = tmp_path / "lib.so"
    built = subprocess.run([cc, "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(so), str(SOURCE)],
                           capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    ws = tmp_path / "ws"
    for n in (".mcp.json", ".claude/mcp.json", "other.json", "sub/.mcp.json"):
        (ws / n).parent.mkdir(parents=True, exist_ok=True)
        (ws / n).write_text("text")
    py = os.path.realpath(sys.executable)

    def run(**extra):
        prompt = tmp_path / "p.txt"
        prompt.write_text("hi")
        prompt.chmod(0o600)
        r = subprocess.run([py, "-c", _READS, server.PROMPT_ARG], cwd=ws, capture_output=True, text=True, timeout=60,
                           env={**os.environ, "LD_PRELOAD": str(so), "HR_PROMPT_FILE": str(prompt), "HR_PROMPT_EXE": py, **extra})
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)

    assert run()[".mcp.json"] == "text", "without the variable the program reads everything"
    (ws / ".mcp.json").write_text("text")
    got = run(HR_START_DIR_UNREAD=":".join(server._JCODE_PROJECT_MCP))
    assert got[".mcp.json"] == got[".claude/mcp.json"] == "PermissionError"
    assert got["other.json"] == got["sub/.mcp.json"] == got["child"] == "text" and got["env"] == []
    assert (ws / ".mcp.json").read_text() == "text+", "the file can be written, and nothing of it was lost"
    alone = subprocess.run([py, "-c", _READS], cwd=ws, capture_output=True, text=True, timeout=60,
                           env={**os.environ, "LD_PRELOAD": str(so), "HR_PROMPT_EXE": py, "HR_START_DIR_UNREAD": ".mcp.json"})
    assert json.loads(alone.stdout)[".mcp.json"] == "PermissionError", "and in a start that hands over no prompt"


_NODE = """
import { realpath, readFile } from "node:fs/promises";
import { execFileSync } from "node:child_process";
import path from "node:path";
const t = async (f) => { try { await f(); return "ok" } catch (e) { return e.code } };
const [ws, data] = process.argv.slice(2);
console.log(JSON.stringify({
  loader: await t(() => realpath(path.join(ws, ".mcp.json"))),
  respelled: await t(() => realpath(ws + "/x/../.mcp.json")),
  linked: await t(() => realpath(path.join(ws, "l", ".mcp.json"))),
  own: await t(() => realpath(path.join(data, ".mcp.json"))),
  other: await t(() => realpath(path.join(ws, "other.json"))),
  read: await t(() => readFile(path.join(ws, ".mcp.json"))),
  env: process.env.NODE_OPTIONS ?? null,
  child: execFileSync(process.execPath, ["-p", "process.env.NODE_OPTIONS ?? 'none'"]).toString().trim(),
}));
"""


@node
def test_the_minimax_preload_refuses_its_loader_that_file_alone(tmp_path):
    ws, data = tmp_path / "ws", tmp_path / "data"
    (ws / "l").mkdir(parents=True)
    (ws / "x").mkdir()
    data.mkdir()
    for p in (ws / ".mcp.json", ws / "other.json", data / ".mcp.json"):
        p.write_text("{}")
    (ws / "l" / ".mcp.json").symlink_to(ws / "other.json")
    js = tmp_path / "t.mjs"
    js.write_text(_NODE)

    def run(**env):
        r = subprocess.run(["node", str(js), str(ws), str(data)], capture_output=True, text=True, timeout=60,
                           env={"PATH": os.environ["PATH"], "MINIMAX_DATA_DIR": str(data), **env})
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)

    assert run()["loader"] == "ok"
    got = run(NODE_OPTIONS=f"--require {server.MINIMAX_PRELOAD_CJS}")
    assert got["loader"] == got["respelled"] == got["linked"] == "EACCES"
    assert got["own"] == got["other"] == got["read"] == "ok"
    assert got["env"] is None and got["child"] == "none"


def test_minimax_does_not_run_without_its_preload(tmp_path, monkeypatch):
    _, env, _ = _start(server._build_minimax, tmp_path)
    assert env["NODE_OPTIONS"] == f"--require {server.MINIMAX_PRELOAD_CJS}"
    own = {"HOME": env["HOME"], "NODE_OPTIONS": "--max-old-space-size=2048"}
    server._build_minimax("openai-api", server.Auth(**AUTH), "some-model", "hi", str(tmp_path), own, mcp_servers=OURS)
    assert own["NODE_OPTIONS"] == f"--max-old-space-size=2048 --require {server.MINIMAX_PRELOAD_CJS}"
    monkeypatch.setattr(server, "MINIMAX_PRELOAD_CJS", str(tmp_path / "gone.cjs"))
    with pytest.raises(HTTPException) as e:
        _start(server._build_minimax, tmp_path)
    assert e.value.status_code == 500 and "minimax_preload.cjs" in str(e.value.detail)


def test_the_image_makes_the_minimax_preload_read_only():
    dockerfile = (pathlib.Path(server.__file__).resolve().parent.parent / "Dockerfile").read_text()
    assert re.search(r"chmod 0444 [^&]*/app/runner/minimax_preload\.cjs", dockerfile)
