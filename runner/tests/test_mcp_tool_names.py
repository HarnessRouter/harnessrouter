"""mcp_tool_names.py reads each MCP server's tool names the way a client does, over every transport a turn's servers
use: a local server over stdio, and a remote one (behind the runner's relay, as every remote server of a mimo turn is)
over streamable HTTP or the legacy SSE transport. A server that cannot be read is reported by name, and the rest are
read all the same."""
from __future__ import annotations

import json
import os
import pathlib
import queue
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import mcp_tool_names as mtn  # noqa: E402
import server as rs  # noqa: E402

SCRIPT = pathlib.Path(mtn.__file__)


def _answer(msg: dict) -> dict | None:
    """A two-page tool list, as a server with a cursor serves it."""
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:
        return None
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": mtn.PROTOCOL, "capabilities": {"tools": {}},
                                                        "serverInfo": {"name": "standin", "version": "1"}}}
    if method == "tools/list":
        if (msg.get("params") or {}).get("cursor") == "page2":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": [{"name": "second", "inputSchema": {}}]}}
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": [{"name": "first", "inputSchema": {}}],
                                                        "nextCursor": "page2"}}
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "no"}}


class _Remote(BaseHTTPRequestHandler):
    """Streamable HTTP at /mcp (its answers as an event stream, with a session id) and the legacy transport at /sse."""
    protocol_version = "HTTP/1.1"
    seen: list = []
    versions: list = []
    streams: dict = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        if not self.path.startswith("/sse"):
            self.send_response(405)
            self.send_header("content-length", "0")
            self.end_headers()
            return
        sid = uuid.uuid4().hex
        q: queue.Queue = queue.Queue()
        _Remote.streams[sid] = q
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        self.wfile.write(f"event: endpoint\ndata: /messages?session_id={sid}\n\n".encode())
        self.wfile.flush()
        end = time.monotonic() + 10
        while time.monotonic() < end:
            try:
                msg = q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self.wfile.write(f"event: message\ndata: {json.dumps(msg)}\n\n".encode())
                self.wfile.flush()
            except OSError:
                return

    def do_DELETE(self):
        _Remote.seen.append(("DELETE", self.headers.get("mcp-session-id")))
        _Remote.versions.append(("DELETE", self.headers.get("mcp-protocol-version")))
        self.send_response(200)
        self.send_header("content-length", "0")
        self.end_headers()

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        _Remote.seen.append((self.path, self.headers.get("authorization"), msg.get("method")))
        if self.path.startswith("/messages"):
            sid = self.path.split("session_id=")[-1]
            ans = _answer(msg)
            if ans:
                _Remote.streams[sid].put(ans)
            self.send_response(202)
            self.send_header("content-length", "0")
            self.end_headers()
            return
        _Remote.versions.append((msg.get("method"), self.headers.get("mcp-protocol-version")))
        ans = _answer(msg)
        if ans is None:
            self.send_response(202)
            self.send_header("content-length", "0")
            self.end_headers()
            return
        body = f"event: message\ndata: {json.dumps(ans)}\n\n".encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("mcp-session-id", "sess-1")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _serve():
    _Remote.seen = []
    _Remote.versions = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Remote)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _run(servers: dict, timeout: float = 5) -> dict:
    env = {**os.environ, "HR_MCP_TOOL_NAMES_JOB": json.dumps({"servers": servers, "timeout": timeout})}
    p = subprocess.run([sys.executable, "-I", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)
    return json.loads(p.stdout)


def test_a_local_server_is_read_over_stdio_with_its_own_environment(tmp_path):
    """The ask server the runner serves, and a server that reads its environment (the turn's, with its own on top)."""
    srv = tmp_path / "env_server.py"
    srv.write_text(
        "import json, os, sys\n"
        "for line in sys.stdin:\n"
        "    m = json.loads(line)\n"
        "    if m.get('id') is None: continue\n"
        "    if m['method'] == 'initialize': r = {'protocolVersion': '2025-03-26', 'capabilities': {}}\n"
        "    else: r = {'tools': [{'name': os.environ['TOOL_FROM_ENV']},"
        " {'name': 'job_' + str('HR_MCP_TOOL_NAMES_JOB' in os.environ)}]}\n"
        "    print(json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': r}), flush=True)\n")
    ask = rs._ask_user_server()
    got = _run({"harnessrouter": {"command": [ask["command"], *ask["args"]]},
                "envd": {"command": [sys.executable, str(srv)], "environment": {"TOOL_FROM_ENV": "from_env"}}})
    assert got == {"tools": {"harnessrouter": ["ask_user"], "envd": ["from_env", "job_False"]}, "failed": {}}


def test_a_remote_server_is_read_over_streamable_http_every_page():
    srv = _serve()
    try:
        got = _run({"r": {"url": f"http://127.0.0.1:{srv.server_port}/mcp", "headers": {"Authorization": "Bearer t"}}})
    finally:
        srv.shutdown()
    assert got == {"tools": {"r": ["first", "second"]}, "failed": {}}
    assert ("/mcp", "Bearer t", "tools/list") in _Remote.seen
    assert ("DELETE", "sess-1") in _Remote.seen     # the session it opened is closed
    assert ("notifications/initialized", mtn.PROTOCOL) in _Remote.versions
    assert ("tools/list", mtn.PROTOCOL) in _Remote.versions
    assert ("DELETE", mtn.PROTOCOL) in _Remote.versions


def test_a_legacy_sse_server_is_read_over_its_own_transport():
    srv = _serve()
    try:
        got = _run({"s": {"url": f"http://127.0.0.1:{srv.server_port}/sse"}})
    finally:
        srv.shutdown()
    assert got == {"tools": {"s": ["first", "second"]}, "failed": {}}


def test_a_remote_server_is_read_through_the_runners_relay():
    """Every remote server of a mimo turn is a relay address by the time it is read (_mcp_through_relay); the relay
    adds the credential."""
    srv = _serve()
    try:
        relayed = rs._mcp_through_relay([
            {"name": "r", "url": f"http://127.0.0.1:{srv.server_port}/mcp", "auth": "tok-r"},
            {"name": "s", "url": f"http://127.0.0.1:{srv.server_port}/sse", "transport": "sse"}])
        mcp = rs._opencode_mcp(relayed)
        got = _run({k: {"url": v["url"], "headers": v.get("headers") or {}} for k, v in mcp.items()})
    finally:
        srv.shutdown()
    assert got == {"tools": {"r": ["first", "second"], "s": ["first", "second"]}, "failed": {}}
    assert ("/mcp", "Bearer tok-r", "tools/list") in _Remote.seen


def test_a_server_that_cannot_be_read_is_named_and_the_others_are_read(tmp_path):
    """A process that never answers, a command that is not there, and an address nothing listens on, beside one that
    answers: each failure is reported under its own name, within the time given, and its process is gone."""
    pidfile = tmp_path / "pid"
    silent = [sys.executable, "-c", f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid())); "
                                    "time.sleep(60)"]
    ask = rs._ask_user_server()
    t0 = time.monotonic()
    got = _run({"silent": {"command": silent}, "missing": {"command": [str(tmp_path / "nothing-here")]},
                "closed": {"url": "http://127.0.0.1:9/mcp"},
                "harnessrouter": {"command": [ask["command"], *ask["args"]]}}, timeout=2)
    assert time.monotonic() - t0 < 15
    assert got["tools"] == {"harnessrouter": ["ask_user"]}
    assert sorted(got["failed"]) == ["closed", "missing", "silent"]
    assert got["failed"]["silent"].startswith("TimeoutError")
    pid = int(pidfile.read_text())
    time.sleep(0.5)
    try:
        os.kill(pid, 0)
        alive = True
    except ProcessLookupError:
        alive = False
    assert not alive, "the server that did not answer was left running"


def test_a_failure_is_reported_by_its_kind_and_status_only_never_the_address():
    # a remote address can carry a credential (a query string, a path segment): what a failure reports, and so what
    # the runner's log says, names the kind of failure and an HTTP status, never the address or the error's text
    secret = "tok-" + uuid.uuid4().hex

    class Refuse(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.send_response(401)
            self.end_headers()

        do_GET = do_POST  # noqa: N815

        def log_message(self, *a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Refuse)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        got = mtn.tool_names({
            "refused": {"url": f"http://127.0.0.1:{httpd.server_address[1]}/mcp?key={secret}", "headers": {}},
            "odd": {"url": f"nope://{secret}/mcp", "headers": {}},
        }, timeout=5)
    finally:
        httpd.shutdown()
    assert set(got["failed"]) == {"refused", "odd"} and not got["tools"]
    assert got["failed"]["refused"].endswith(" 401")
    assert all(secret not in why and "nope" not in why for why in got["failed"].values())
