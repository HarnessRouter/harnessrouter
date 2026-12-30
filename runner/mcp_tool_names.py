"""The names of the tools each of a turn's MCP servers serves, read the way a client reads them (initialize, then
tools/list until no cursor is left).

For a base that allows tools only by their exact names. MiMo Code 0.1.15 keeps an agent's MCP tools to the ids its
`tool_allowlist` names, exactly as it does its own tools (server.py, _mimo_allowlist), and an MCP tool's id there is
`<server>_<tool>`. The runner writes the allowlist before the CLI starts, so it reads the tool names first.

Stdlib only, as ask_user_mcp.py: this runs as the session's own uid inside the sandbox (the runner starts it with
_in_session), with the turn's environment, because a local server named here runs the code the session runs, and is
started the way the CLI starts it: the turn's environment with the server's own on top, in the workspace.

    HR_MCP_TOOL_NAMES_JOB  {"servers": {<name>: {"command": [...], "environment": {...}}
                                        | {"url": "...", "headers": {...}}},
                            "timeout": <seconds per server>}

It prints {"tools": {<name>: [<tool>, ...]}, "failed": {<name>: "<why>"}}. A server whose tools could not be read is
under "failed" and nowhere else: none of its tools is allowed for the turn.
"""
from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

PROTOCOL = "2025-03-26"
_INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": PROTOCOL, "capabilities": {},
                    "clientInfo": {"name": "harness-runner", "version": "1"}}}
_INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}
_MAX_PAGES = 50
_MAX_LINE = 8 * 1024 * 1024
_JOB = "HR_MCP_TOOL_NAMES_JOB"


def _list_request(rid: int, cursor: str | None) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "method": "tools/list", "params": {"cursor": cursor} if cursor else {}}


def _names(result: dict) -> tuple[list[str], str | None]:
    tools = result.get("tools") if isinstance(result, dict) else None
    if not isinstance(tools, list):
        raise ValueError("tools/list answered without a tool list")
    names = [t["name"] for t in tools if isinstance(t, dict) and isinstance(t.get("name"), str)]
    cursor = result.get("nextCursor")
    return names, cursor if isinstance(cursor, str) and cursor else None


def _result(msg: dict) -> dict:
    if "error" in msg:
        raise ValueError(f"error {str(msg.get('error'))[:200]}")
    return msg.get("result") or {}


def _list_all(call) -> list[str]:
    """initialize, initialized, then every page of tools/list, through `call(message, wait_for_id)`."""
    _result(call(_INIT, 1))
    call(_INITIALIZED, None)
    out: list[str] = []
    cursor = None
    for page in range(_MAX_PAGES):
        names, cursor = _names(_result(call(_list_request(2 + page, cursor), 2 + page)))
        out += names
        if not cursor:
            return out
    return out


# ── stdio ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def _stdio(entry: dict, deadline: float) -> list[str]:
    argv = [str(a) for a in entry.get("command") or []]
    if not argv:
        raise ValueError("no command")
    env = {**{k: v for k, v in os.environ.items() if k != _JOB},
           **{str(k): str(v) for k, v in (entry.get("environment") or {}).items()}}
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                            start_new_session=True)
    lines: queue.Queue = queue.Queue()

    def read() -> None:
        for raw in iter(lambda: proc.stdout.readline(_MAX_LINE), b""):
            lines.put(raw)
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()

    def call(msg: dict, wait_for: int | None) -> dict:
        proc.stdin.write((json.dumps(msg) + "\n").encode())
        proc.stdin.flush()
        while wait_for is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("no answer in time")
            try:
                raw = lines.get(timeout=left)
            except queue.Empty:
                raise TimeoutError("no answer in time") from None
            if raw is None:
                raise EOFError("the server exited")
            try:
                got = json.loads(raw)
            except ValueError:
                continue   # a line that is not a message (a server that logs to stdout)
            if not isinstance(got, dict):
                continue
            if got.get("id") == wait_for and "method" not in got:
                return got
            if "method" in got and got.get("id") is not None:   # the server's own request (ping, roots/list)
                proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": got["id"], "error": {
                    "code": -32601, "message": "method not found"}}) + "\n").encode())
                proc.stdin.flush()
        return {}

    try:
        return _list_all(call)
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        try:   # the server and anything it started: none of it is the turn's
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.wait()


# ── remote: streamable HTTP, then the legacy SSE transport ─────────────────────────────────────────────────────────

def _opener(url: str):
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))   # the relay is on loopback
    return urllib.request.build_opener()


def _sse_messages(resp):
    """The JSON messages of an event stream, as they arrive."""
    data: list[str] = []
    for raw in resp:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
        elif line == "" and data:
            text, data = "\n".join(data), []
            try:
                msg = json.loads(text)
            except ValueError:
                continue
            for m in (msg if isinstance(msg, list) else [msg]):
                if isinstance(m, dict):
                    yield m


def _http(url: str, headers: dict, deadline: float) -> list[str]:
    opener = _opener(url)
    sid: dict = {}

    def call(msg: dict, wait_for: int | None) -> dict:
        hdrs = {**headers, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if sid.get("id"):
            hdrs["Mcp-Session-Id"] = sid["id"]
        if sid.get("version"):
            hdrs["MCP-Protocol-Version"] = sid["version"]
        req = urllib.request.Request(url, data=json.dumps(msg).encode(), method="POST", headers=hdrs)
        with opener.open(req, timeout=max(0.1, deadline - time.monotonic())) as resp:
            if resp.headers.get("mcp-session-id"):
                sid["id"] = resp.headers["mcp-session-id"]
            if wait_for is None:
                return {}
            if "text/event-stream" in (resp.headers.get("content-type") or ""):
                for ev in _sse_messages(resp):
                    if ev.get("id") == wait_for and "method" not in ev:
                        got = ev
                        break
                else:
                    raise EOFError("the stream ended without an answer")
            else:
                got = json.loads(resp.read() or b"{}")
        if wait_for == 1 and isinstance(got.get("result"), dict):
            sid["version"] = got["result"].get("protocolVersion") or PROTOCOL
        return got

    try:
        return _list_all(call)
    finally:
        if sid.get("id"):
            del_hdrs = {**headers, "Mcp-Session-Id": sid["id"]}
            if sid.get("version"):
                del_hdrs["MCP-Protocol-Version"] = sid["version"]
            try:
                opener.open(urllib.request.Request(url, method="DELETE", headers=del_hdrs),
                            timeout=2).close()
            except (OSError, urllib.error.URLError):
                pass


def _sse(url: str, headers: dict, deadline: float) -> list[str]:
    opener = _opener(url)
    req = urllib.request.Request(url, method="GET", headers={**headers, "Accept": "text/event-stream"})
    resp = opener.open(req, timeout=max(0.1, deadline - time.monotonic()))
    events: queue.Queue = queue.Queue()

    def read() -> None:
        name, data = "", []
        try:
            for raw in resp:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith("event:"):
                    name = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].lstrip(" "))
                elif line == "":
                    if data:
                        events.put((name or "message", "\n".join(data)))
                    name, data = "", []
        except (OSError, ValueError):
            pass
        events.put(None)

    threading.Thread(target=read, daemon=True).start()

    def next_event():
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("no answer in time")
        try:
            ev = events.get(timeout=left)
        except queue.Empty:
            raise TimeoutError("no answer in time") from None
        if ev is None:
            raise EOFError("the stream ended")
        return ev

    try:
        while True:
            name, data = next_event()
            if name == "endpoint":
                endpoint = urllib.parse.urljoin(url, data.strip())
                break

        def call(msg: dict, wait_for: int | None) -> dict:
            post = urllib.request.Request(endpoint, data=json.dumps(msg).encode(), method="POST",
                                          headers={**headers, "Content-Type": "application/json"})
            opener.open(post, timeout=max(0.1, deadline - time.monotonic())).close()
            while wait_for is not None:
                name, data = next_event()
                try:
                    got = json.loads(data)
                except ValueError:
                    continue
                if isinstance(got, dict) and got.get("id") == wait_for and "method" not in got:
                    return got
            return {}

        return _list_all(call)
    finally:
        resp.close()


def _remote(entry: dict, deadline: float) -> list[str]:
    url = str(entry.get("url") or "")
    headers = {str(k): str(v) for k, v in (entry.get("headers") or {}).items()}
    if urllib.parse.urlsplit(url).path.rstrip("/").endswith("/sse"):
        return _sse(url, headers, deadline)
    try:
        return _http(url, headers, deadline)
    except (urllib.error.HTTPError, ValueError) as e:
        # A client that meets a legacy server on a streamable-HTTP address falls back to the SSE transport, as the
        # CLIs do (4xx on the POST).
        if isinstance(e, urllib.error.HTTPError) and not 400 <= e.code < 500:
            raise
        return _sse(url, headers, deadline)


def tool_names(servers: dict, timeout: float = 10.0) -> dict:
    """{"tools": {name: [tool, ...]}, "failed": {name: why}} for every server, read side by side."""
    out: dict = {"tools": {}, "failed": {}}
    lock = threading.Lock()

    def one(name: str, entry: dict) -> None:
        deadline = time.monotonic() + timeout
        try:
            got = _remote(entry, deadline) if entry.get("url") else _stdio(entry, deadline)
            with lock:
                out["tools"][name] = got
        except Exception as e:  # noqa: BLE001 — any failure is this server's, reported by name
            with lock:
                # the kind of failure and an HTTP status only: an error's text can quote the server's address, and an
                # address can carry a credential
                code = getattr(e, "code", None)
                out["failed"][name] = type(e).__name__ + (f" {code}" if isinstance(code, int) else "")

    threads = [threading.Thread(target=one, args=(n, e), daemon=True)
               for n, e in (servers or {}).items() if isinstance(e, dict)]
    for t in threads:
        t.start()
    end = time.monotonic() + timeout + 3
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    with lock:
        for name in servers or {}:
            if name not in out["tools"] and name not in out["failed"]:
                out["failed"][name] = "TimeoutError: no answer in time"
        return {"tools": dict(out["tools"]), "failed": dict(out["failed"])}


if __name__ == "__main__":
    job = json.loads(os.environ.pop(_JOB, "") or "{}")
    print(json.dumps(tool_names(job.get("servers") or {}, float(job.get("timeout") or 10.0))), flush=True)
    os._exit(0)   # a reader thread on a server that did not exit must not hold the listing open
