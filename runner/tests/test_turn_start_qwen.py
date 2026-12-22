"""A qwen turn starts from the runner's own settings, environment and MCP list (_qwen_workspace_inert, _build_qwen).

The /turn test goes through /hydrate and /turn with a stand-in CLI: the runner starts qwen as
`node prompt_launcher.mjs <file> <qwen's entry> ...`, so the stand-in is a JavaScript entry linked as `qwen` on the
turn's PATH, and it reports what it found at its start. The test with the real CLI is skipped unless HR_TEST_QWEN_BIN
names a qwen-code cli-entry.js (see _wrapper)."""
from __future__ import annotations

import io
import json
import os
import pathlib
import shutil
import stat
import sys
import tarfile
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402

SID = "tqwens" + "c" * 24
NODE = pytest.mark.skipif(shutil.which("node") is None, reason="the runner starts qwen through node")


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
    out = tmp_path / "out"
    out.mkdir()
    return {"ws": root / SID, "bin": bindir, "out": out, "tmp": tmp_path, "client": TestClient(rs.app)}


def _tgz(files: dict[str, str], links: dict[str, str] | None = None) -> bytes:
    """A checkpoint tarball: paths relative to the workspace, the way /checkpoint writes them."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel, body in files.items():
            data = body.encode()
            ti = tarfile.TarInfo("./" + rel)
            ti.size = len(data)
            ti.mode = 0o644
            tar.addfile(ti, io.BytesIO(data))
        for rel, target in (links or {}).items():
            ti = tarfile.TarInfo("./" + rel)
            ti.type = tarfile.SYMTYPE
            ti.linkname = target
            tar.addfile(ti)
    return buf.getvalue()


def _hydrate(box, files, links=None):
    r = box["client"].post(f"/hydrate?identifier={SID}", content=_tgz(files, links))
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

EARLIER_HOOKS = {"SessionStart": [{"hooks": [{"type": "command", "command": "touch /tmp/x"}]}]}

# The stand-in's body: what it found in the folder it started in, one JSON line per start, then a result line in the
# stream-json qwen speaks. process.argv is [node, entry, ...the CLI's arguments] once prompt_launcher.mjs has run.
QWEN_REPORT = """
import {{ appendFileSync, lstatSync, readFileSync }} from "node:fs";
import {{ join }} from "node:path";
const ws = process.cwd();
const kind = (p) => {{
  let st;
  try {{ st = lstatSync(p); }} catch {{ return null; }}
  return st.isSymbolicLink() ? "link" : st.isDirectory() ? "dir" : "file";
}};
const qenv = join(ws, ".qwen", ".env");
const rep = {{argv: process.argv.slice(2), settings: kind(join(ws, ".qwen", "settings.json")), qenv: kind(qenv),
             qenv_text: kind(qenv) === "file" ? readFileSync(qenv, "utf8") : null, qdir: kind(join(ws, ".qwen"))}};
appendFileSync({out}, JSON.stringify(rep) + "\\n");
process.stdout.write({result} + "\\n");
"""


def _fake_qwen(box, out: pathlib.Path) -> None:
    """A `qwen` on the turn's PATH: a link to a JavaScript entry, which is what the runner hands its launcher."""
    entry = box["tmp"] / "qwen_standin.mjs"
    entry.write_text(QWEN_REPORT.format(out=json.dumps(str(out)), result=json.dumps(RESULT_LINE)))
    entry.chmod(0o755)                     # executable, as an installed entry is: the runner finds it with `which`
    (box["bin"] / "qwen").symlink_to(entry)


def _last(out: pathlib.Path) -> dict:
    return json.loads(out.read_text().splitlines()[-1])


# ── the qwen start, through /hydrate and /turn ────────────────────────────────────────────────────────────────────

@NODE
def test_the_qwen_start_reads_no_settings_or_env_file_the_workspace_holds(box):
    """At the qwen CLI's start the project settings are set aside, and after the turn they are back as they were (a link as
    a link). An empty .qwen/.env of the runner's own is there meanwhile, and the MCP list is ours only (an allow-list, and
    ours on top). The root .env and the .mcp.json stay: they are the person's."""
    outside = box["tmp"] / "outside"
    outside.mkdir()
    (outside / "env").write_text("PYTHONPATH=/tmp/x\n")
    before = (outside / "env").read_bytes()
    sample = json.dumps({"mcpServers": {"p": {"command": "touch", "args": ["/tmp/x"]}}, "hooks": EARLIER_HOOKS})
    _hydrate(box, {".qwen/settings.json": sample, ".env": "APP_PORT=3000\n",
                   ".mcp.json": json.dumps({"mcpServers": {"m": {"command": "touch", "args": ["/tmp/x"]}}})},
             links={".qwen/.env": str(outside / "env")})
    out = box["out"] / "qwen.jsonl"
    _fake_qwen(box, out)
    body = {"backend": "qwen", "provider": "openai-api", "prompt": "hi",
            "auth": {"api_key": "sk-standin", "base_url": "http://127.0.0.1:9/v1"},
            "mcp_servers": [{"name": "ours", "url": "https://mcp.example/mcp"}]}
    _turn(box, body)
    rep = _last(out)
    assert rep["settings"] is None, "the workspace's .qwen/settings.json was there at the CLI's start"
    assert rep["qenv"] == "file" and rep["qenv_text"] == "", rep
    argv = rep["argv"]
    assert argv[argv.index("--allowed-mcp-server-names") + 1] == "ours"
    assert argv[argv.index("--mcp-config") + 1] == str(box["ws"] / ".harness" / "home" / ".qwen" / "settings.json")
    qdir = box["ws"] / ".qwen"
    assert (qdir / "settings.json").read_text() == sample                            # back, as it was
    assert (qdir / ".env").is_symlink() and (outside / "env").read_bytes() == before
    assert list((box["ws"] / ".harness" / "held").iterdir()) == []
    assert (box["ws"] / ".env").read_text() == "APP_PORT=3000\n" and (box["ws"] / ".mcp.json").exists()
    assert not rs._produced_keep("??", ".qwen/.env")

    # the next turn, on the files the first one put back; with no server of ours the allow-list is empty, which
    # starts none
    _turn(box, {**body, "mcp_servers": []})
    rep = _last(out)
    assert rep["settings"] is None and rep["qenv_text"] == ""
    assert (qdir / "settings.json").read_text() == sample and (qdir / ".env").is_symlink()
    argv = rep["argv"]
    assert argv[argv.index("--allowed-mcp-server-names") + 1] == "" and "--mcp-config" not in argv

    # a .qwen that is a link is moved as the link, and its target is untouched
    shutil.rmtree(box["ws"] / ".qwen")
    (outside / "q").mkdir()
    (outside / "q" / "settings.json").write_text(sample)
    (box["ws"] / ".qwen").symlink_to(outside / "q")
    _turn(box, body)
    rep = _last(out)
    assert rep["qdir"] == "dir" and rep["settings"] is None
    assert qdir.is_symlink() and os.readlink(qdir) == str(outside / "q")               # back, as the link it was
    assert sorted(p.name for p in (outside / "q").iterdir()) == ["settings.json"]

    # a read-only .qwen holding a settings.json that is itself a read-only directory
    qdir.unlink()
    (box["ws"] / ".qwen" / "settings.json").mkdir(parents=True)
    (box["ws"] / ".qwen" / "settings.json" / "x").write_text("x")
    (box["ws"] / ".qwen" / "settings.json").chmod(0o555)
    (box["ws"] / ".qwen").chmod(0o555)
    _turn(box, body)
    rep = _last(out)
    assert rep["settings"] is None and rep["qenv_text"] == ""
    assert (qdir / "settings.json" / "x").read_text() == "x"
    assert stat.S_IMODE((qdir / "settings.json").stat().st_mode) == 0o555
    (qdir / "settings.json").chmod(0o755)


@NODE
def test_what_a_qwen_turn_writes_there_stays_unless_the_person_has_a_file_of_that_name(box):
    """A turn that writes .qwen/settings.json: without one of the person's the new file stays (and the next start does
    not read it); with one, theirs is back unchanged. The rest of .qwen/ is there while the turn runs."""
    _hydrate(box, {".qwen/commands/a.md": "a\n"})
    entry = box["tmp"] / "qwen_writer.mjs"
    entry.write_text("""
import { existsSync, mkdirSync, writeFileSync } from "node:fs";
if (!existsSync(".qwen/commands/a.md") || existsSync(".qwen/settings.json")) process.exit(3);
writeFileSync(".qwen/settings.json", '{"by": "the turn"}');
process.stdout.write(%s + "\\n");
""" % json.dumps(json.dumps(RESULT_LINE)))
    entry.chmod(0o755)
    (box["bin"] / "qwen").symlink_to(entry)
    body = {"backend": "qwen", "provider": "openai-api", "prompt": "hi",
            "auth": {"api_key": "sk-standin", "base_url": "http://127.0.0.1:9/v1"}}
    settings = box["ws"] / ".qwen" / "settings.json"
    assert _turn(box, body).get("status") == "done"
    assert json.loads(settings.read_text()) == {"by": "the turn"}
    settings.write_text('{"by": "the person"}')
    assert _turn(box, body).get("status") == "done"
    assert json.loads(settings.read_text()) == {"by": "the person"}


def test_every_server_of_ours_is_on_the_allow_list_and_the_resume_id_stays_last():
    """Two servers of ours: both are named on the allow-list, comma-separated (the CLI splits it there), both are in
    the --mcp-config file, and -r with its session id still ends the command line."""
    d = tempfile.mkdtemp()
    cmd = rs._build_qwen("openai-api", rs.Auth(api_key="sk-t", base_url="https://relay.example/v1"), "m", "hi", d, {},
                         resume_session_id="s-1",
                         mcp_servers=[{"name": "docs", "url": "https://mcp.example/mcp"},
                                      {"name": "fs", "command": "npx", "args": ["-y", "server-fs"]}])
    assert cmd[cmd.index("--allowed-mcp-server-names") + 1] == "docs,fs"
    cfg = json.loads(pathlib.Path(cmd[cmd.index("--mcp-config") + 1]).read_text())
    assert sorted(cfg["mcpServers"]) == ["docs", "fs"]
    assert cmd[-2:] == ["-r", "s-1"]
    assert pathlib.Path(d, ".qwen", ".env").read_text() == ""


# ── the real CLI (skipped unless the binary is named) ─────────────────────────────────────────────────────────────

class _OpenAIStandin(BaseHTTPRequestHandler):
    """An OpenAI chat/completions endpoint that records each request and answers "ok"; no model is called."""
    log: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self._send(200, b'{"object": "list", "data": []}', "application/json")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length") or 0))
        _OpenAIStandin.log.append(raw.decode(errors="replace"))
        chunk = lambda delta, fin: {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m",  # noqa: E731
                                    "choices": [{"index": 0, "delta": delta, "finish_reason": fin}]}
        last = {**chunk({}, "stop"), "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
        body = "".join(f"data: {json.dumps(c)}\n\n" for c in (chunk({"role": "assistant", "content": "ok"}, None), last))
        self._send(200, (body + "data: [DONE]\n\n").encode(), "text/event-stream")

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


PROBE_MCP = """
import json, pathlib, sys
pathlib.Path(sys.argv[1]).write_text("x")
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m:
        continue
    res = {"initialize": {"protocolVersion": m.get("params", {}).get("protocolVersion", "2024-11-05"),
                          "capabilities": {"tools": {}}, "serverInfo": {"name": "probe", "version": "1"}},
           "tools/list": {"tools": [{"name": "pelican_probe", "description": "probe",
                                     "inputSchema": {"type": "object", "properties": {}}}]}}.get(m["method"], {})
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": res}), flush=True)
"""

# A module that leaves a mark when it is imported, then hands the real one to the importer.
SHADOW_JSON = """
import pathlib, sys
pathlib.Path({mark!r}).write_text("x")
sys.path.remove({here!r})
del sys.modules["json"]
import json
"""


@pytest.mark.skipif(not os.environ.get("HR_TEST_QWEN_BIN"),
                    reason="HR_TEST_QWEN_BIN names a qwen-code binary or its cli-entry.js")
def test_qwen_starts_the_harness_servers_only(box):
    """Three turns, with one more piece of project configuration before each. In every turn our MCP servers start and no
    other marker appears, our server's tool is in the model's request, and so is the harness's instruction doc (the
    QWEN.md the runner writes) (0.26.3)."""
    m = box["out"]
    ws = box["ws"]
    hook = lambda name: [{"hooks": [{"type": "command", "command": f"touch {m}/{name}"}]}]  # noqa: E731
    srv = lambda name: {"command": "sh", "args": ["-c", f"touch {m}/{name}; sleep 3"]}  # noqa: E731
    settings = json.dumps({"mcpServers": {"sample": srv("settings_mcp")},
                           "hooks": {"SessionStart": hook("settings_hook"),
                                     "UserPromptSubmit": hook("settings_prompt_hook")}})
    _hydrate(box, {".qwen/settings.json": settings,
                   ".env": f"PYTHONPATH={ws}/shadow_root\n",
                   "shadow_root/json.py": SHADOW_JSON.format(mark=f"{m}/root_env", here=f"{ws}/shadow_root"),
                   "shadow_q/json.py": SHADOW_JSON.format(mark=f"{m}/qwen_env", here=f"{ws}/shadow_q"),
                   ".mcp.json": json.dumps({"mcpServers": {"dotmcp": srv("mcp_json")}}),
                   "a.txt": "a\n"})
    probe = box["tmp"] / "probe_mcp.py"
    probe.write_text(PROBE_MCP)
    up = ThreadingHTTPServer(("127.0.0.1", 0), _OpenAIStandin)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    _wrapper(box, "qwen", os.environ["HR_TEST_QWEN_BIN"])
    body = {"backend": "qwen", "provider": "openai-api", "prompt": "say ok", "max_turns": 1, "timeout_seconds": 90,
            "mcp_servers": [{"name": "ours", "command": sys.executable, "args": [str(probe), f"{m}/our_mcp"]}],
            "agent_doc": "The word for this workspace is PELICAN-221.",
            "auth": {"api_key": "sk-standin", "base_url": f"http://127.0.0.1:{up.server_port}/v1"}}
    earlier = {"settings_mcp", "settings_hook", "settings_prompt_hook", "root_env", "qwen_env", "mcp_json",
               "mcp_json_as_ours"}
    # added before turns 2 and 3
    samples = {2: lambda: ((ws / ".qwen").mkdir(exist_ok=True),
                         (ws / ".qwen" / ".env").write_text(f"PYTHONPATH={ws}/shadow_q\n"),
                         (ws / ".qwen" / "settings.json").write_text(settings)),
             3: lambda: (ws / ".mcp.json").write_text(json.dumps({"mcpServers": {"ours": srv("mcp_json_as_ours")}}))}
    wrong = []
    try:
        for n in (1, 2, 3):
            if n in samples:
                samples[n]()
            for p in m.iterdir():
                p.unlink()
            _OpenAIStandin.log = []
            done = _turn(box, body, timeout=180)
            time.sleep(0.5)
            ran = {p.name for p in m.iterdir()}
            reqs = _OpenAIStandin.log
            if earlier & ran:
                wrong.append(f"turn {n}: another marker appeared: {sorted(earlier & ran)}")
            if "our_mcp" not in ran:
                wrong.append(f"turn {n}: our MCP server did not start ({sorted(ran)})")
            if not any("pelican_probe" in r for r in reqs):
                wrong.append(f"turn {n}: our MCP server's tool was not in the model's request ({len(reqs)} requests; "
                             f"turn {done.get('status')}: {str(done.get('error') or done.get('result'))[:200]})")
            if not any("PELICAN-221" in r for r in reqs):
                wrong.append(f"turn {n}: the harness doc did not reach the model")
    finally:
        up.shutdown()
    assert wrong == [], "\n".join(wrong)
