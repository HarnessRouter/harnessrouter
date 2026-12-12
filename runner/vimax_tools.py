"""The tools this base adds to ViMax's own.

ViMax's registry takes specs from outside: `ToolRegistry.register` is the call its own pipeline tools
go through, and its loop offers whatever is registered to the model and runs it like its own. Three
kinds are added here. None of them changes a file of ViMax's, and its loop does not know them apart.

THE HARNESS'S MCP SERVERS. ViMax has no MCP client, so this module is one: each tool of each server
the harness has connected becomes a spec named `mcp__<server>__<tool>`, the name every base's trace
and a harness's disabled tools already use. A call is one `tools/call` on the server. The servers
arrive as the runner's relay addresses (server.py _mcp_through_relay), which hold the credential, so
no key is in this process. Only Streamable HTTP is spoken, with the standard library: a server on
the older SSE transport, one that runs as a command, and one that does not answer are named in
`system/mcp_unavailable` with the reason, and the turn runs without them. The gateway's media server
is not among them: the driver calls it itself (vimax_media.py).

ASK_USER (UHP Tasks §3.2), when the gateway says the turn takes a question. The same name,
description, arguments and validation as runner/ask_user_mcp.py, which a CLI base is given as a stdio
server this base cannot start. The driver ends the turn at an accepted call (vimax_driver.py).

WRITE_FILE. ViMax writes JSON and nothing else (`write_json`), so a person who asks for a script or
a shot list as a text file gets it wrapped in quotes. This is its `write_json` for text: one UTF-8
file inside the workspace. Our addition, not ViMax's. It does not write into the folders the person
is not shown (KEPT_FROM_THE_PERSON): a model that takes ViMax's own working tree for the place to put
a file was told "Wrote 5 bytes" and the person got nothing (measured, mistral-medium-3.5). It is
refused there with the reason, so the model writes the file where the person will see it.
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import re
import time
import urllib.error
import urllib.request

import ask_user_mcp

PROTOCOL = "2025-06-18"                 # asked for; what the server answers with is what is spoken
CLIENT = {"name": "harnessrouter-vimax", "version": "1"}
LIST_TIMEOUT_S = 20.0                   # a server is asked for its tools before the turn starts
CALL_TIMEOUT_S = 300.0
MAX_BODY = 8 * 1024 * 1024              # of one answer, read off the wire
MAX_RESULT_CHARS = 60_000               # of one tool's answer, as the model is given it
MAX_TOOLS = 96                          # added from all servers together: a model takes a bounded list
MAX_PAGES = 20
MAX_FILE_BYTES = 1024 * 1024
_SERVER_RE = re.compile(r"[^A-Za-z0-9_-]")
_FUNCTION_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")      # what a chat-completions function may be called
WRITE_FILE = "write_file"
# The folders at the top of the workspace whose files the person is not shown: ViMax's own two
# (vimax_backend.OWN_FILES) and the harness's.
KEPT_FROM_THE_PERSON = (".working_dir", ".vimax", ".harness")
ASK = ask_user_mcp.TOOL_NAME
# The name the trace gives the built-in ask_user: the one the runner ends a turn at (server.py _is_ask_tool).
ASK_SHOWN = f"mcp__harnessrouter__{ASK}"


class McpError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def _json(raw):
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def _from_events(lines, want, deadline: float):
    """The JSON-RPC answer with id `want` in a server-sent event stream. A server may send requests and
    notifications of its own first, and may keep the stream open after the answer: neither is waited for."""
    data: list[str] = []
    read = 0

    def answer():
        doc = _json("\n".join(data)) if data else None
        return doc if isinstance(doc, dict) and doc.get("id") == want and "method" not in doc else None

    for raw in lines:
        read += len(raw)
        if read > MAX_BODY:
            raise McpError("its answer is too large")
        if time.monotonic() > deadline:
            raise McpError("it did not answer in time")
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:][1:] if line[5:].startswith(" ") else line[5:])
        elif not line:
            got = answer()
            if got is not None:
                return got
            data = []
    return answer()


def _post(url: str, headers: dict, payload: dict, timeout: float) -> tuple[int, dict, dict | None]:
    """One JSON-RPC message to a Streamable HTTP server -> (status, its headers, the answer). The answer
    is None for a notification, and when the server sent none this can read."""
    want = payload.get("id")
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            got = {k.lower(): v for k, v in r.headers.items()}
            if want is None:
                return r.status, got, None
            if "text/event-stream" in got.get("content-type", ""):
                return r.status, got, _from_events(r, want, time.monotonic() + timeout)
            doc = _json(r.read(MAX_BODY + 1))
            return r.status, got, doc if isinstance(doc, dict) else None
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, None


def _why(exc: BaseException) -> str:
    """A reason fit for the turn's trace: this module's own sentence, or the kind of failure. Never the
    text of a transport error, which can carry an address."""
    return str(exc) if isinstance(exc, McpError) else type(exc).__name__


class McpServer:
    """One MCP server over Streamable HTTP. `post` is the one place a request leaves from, injectable
    for tests: (url, headers, payload, timeout) -> (status, headers, answer)."""

    def __init__(self, name: str, url: str, headers: dict | None = None, post=_post):
        self.name, self.url, self._post = name, url, post
        self._own = {str(k): str(v) for k, v in (headers or {}).items()}
        self._session: dict[str, str] = {}
        self._id = 0

    def _ask(self, method: str, params: dict, timeout: float) -> tuple[dict, dict]:
        self._id += 1
        status, got, doc = self._post(self.url, {**self._own, **self._session},
                                      {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}, timeout)
        if status != 200:
            raise McpError(f"HTTP {status}", status)
        if not isinstance(doc, dict):
            raise McpError("its answer could not be read")
        if isinstance(doc.get("error"), dict):
            raise McpError(str(doc["error"].get("message") or "it refused the request")[:300])
        if not isinstance(doc.get("result"), dict):
            raise McpError("its answer could not be read")
        return doc["result"], got

    def start(self, timeout: float = LIST_TIMEOUT_S) -> None:
        self._session = {}
        result, got = self._ask("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": CLIENT},
                                timeout)
        if got.get("mcp-session-id"):
            self._session["Mcp-Session-Id"] = str(got["mcp-session-id"])
        self._session["MCP-Protocol-Version"] = str(result.get("protocolVersion") or PROTOCOL)
        self._post(self.url, {**self._own, **self._session},
                   {"jsonrpc": "2.0", "method": "notifications/initialized"}, timeout)

    def tools(self, timeout: float = LIST_TIMEOUT_S) -> list[dict]:
        out: list[dict] = []
        cursor = None
        for _ in range(MAX_PAGES):
            result, _got = self._ask("tools/list", {"cursor": cursor} if cursor else {}, timeout)
            out.extend(t for t in result.get("tools") or [] if isinstance(t, dict))
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return out

    def call(self, tool: str, arguments: dict, timeout: float = CALL_TIMEOUT_S) -> tuple[bool, str]:
        """-> (whether the tool succeeded, what it said). A server that has forgotten the session is
        started again once."""
        params = {"name": tool, "arguments": arguments}
        try:
            result, _got = self._ask("tools/call", params, timeout)
        except McpError as exc:
            if exc.status != 404 or "Mcp-Session-Id" not in self._session:
                raise
            self.start(min(timeout, LIST_TIMEOUT_S))
            result, _got = self._ask("tools/call", params, timeout)
        return not result.get("isError"), result_text(result)


def result_text(result: dict) -> str:
    """A tool's answer as text for the model: its text parts, a line for each part that is not text,
    and its structured content when it sent no text at all."""
    said: list[str] = []
    for part in result.get("content") or []:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text":
            said.append(str(part.get("text") or ""))
        else:
            said.append(f"[{str(part.get('type') or 'unknown')[:40]} content, not shown]")
    text = "\n".join(said)
    if not text and result.get("structuredContent") is not None:
        text = json.dumps(result["structuredContent"], ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + f"\n[cut: the answer was {len(text)} characters]"
    return text


def server_name(s: dict, i: int) -> str:
    return _SERVER_RE.sub("_", str(s.get("name") or "")).strip("_")[:40] or f"server{i + 1}"


def _is_sse(s: dict, url: str) -> bool:
    return str(s.get("transport") or "").lower() == "sse" or url.split("?", 1)[0].rstrip("/").endswith("/sse")


def _mcp_handler(server: McpServer, tool: str, shown: str, result_type):
    async def run(arguments, runtime=None):
        del runtime
        try:
            ok, text = await asyncio.to_thread(server.call, tool, arguments if isinstance(arguments, dict) else {})
        except Exception as exc:  # noqa: BLE001 - whatever went wrong, the model is told the tool did not answer
            return result_type(shown, False, f"{server.name} did not answer {tool} ({_why(exc)}).")
        return result_type(shown, ok, text)
    return run


def connect_mcp(registry, servers: list | None, spec_type, result_type, post=_post) -> tuple[list[str], list[dict]]:
    """Register every tool of every reachable server -> (the names registered, [{"name", "reason"}] for
    each server the turn runs without). A tool whose name the model's API cannot carry, or that has the
    name of a tool already registered, is left out and its server's entry says so."""
    added: list[str] = []
    unavailable: list[dict] = []
    for i, s in enumerate(servers or []):
        if not isinstance(s, dict) or s.get("enabled", True) is False:
            continue
        name = server_name(s, i)
        url = str(s.get("url") or "").strip()
        if not url:
            unavailable.append({"name": name, "reason": "it runs as a command, which this base does not start"})
            continue
        if _is_sse(s, url):
            unavailable.append({"name": name, "reason": "it speaks the older SSE transport, and this base speaks "
                                                        "Streamable HTTP only"})
            continue
        server = McpServer(name, url, s.get("headers") if isinstance(s.get("headers"), dict) else None, post)
        try:
            server.start()
            tools = server.tools()
        except Exception as exc:  # noqa: BLE001 - one server that is down never stops a turn
            unavailable.append({"name": name, "reason": f"it did not answer ({_why(exc)})"})
            continue
        off = {str(t) for t in (s.get("disabled_tools") or s.get("disabledTools") or [])}
        left: list[str] = []
        for t in tools:
            tool = str(t.get("name") or "")
            if not tool or tool in off:
                continue
            shown = f"mcp__{name}__{tool}"
            if (not _FUNCTION_RE.fullmatch(shown) or registry.get_spec(shown) is not None
                    or len(added) >= MAX_TOOLS):
                left.append(tool)
                continue
            schema = t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {}
            registry.register(spec_type(shown, str(t.get("description") or tool)[:1024],
                                        _mcp_handler(server, tool, shown, result_type),
                                        json_schema={"type": "object", "properties": {}, **schema}))
            added.append(shown)
        if left:
            unavailable.append({"name": name, "reason": f"{len(left)} of its tools could not be offered "
                                                        f"({', '.join(left[:5])}{', …' if len(left) > 5 else ''})"})
    return added, unavailable


# ── ask_user ──────────────────────────────────────────────────────────────────────────────────
def ask_spec(spec_type, result_type):
    """-> (the spec, the questions accepted: at most one). A call that cannot be asked is the tool's
    error and ends nothing; a second question in the round that asked is refused."""
    asked: list[dict] = []

    def run(arguments, runtime=None):
        del runtime
        if asked:
            return result_type(ASK, False, f"{ASK}: one question at a time; the turn ends on the one already asked")
        req, why = ask_user_mcp.validate_request(arguments)
        if req is None:
            return result_type(ASK, False, f"{ASK}: {why}")
        asked.append(req)
        # No prose for the model to read: the turn ends here (the stdio server's own answer, ask_user_mcp.serve).
        return result_type(ASK, True, json.dumps({"status": "input_required"}))

    return spec_type(ASK, ask_user_mcp.DESCRIPTION, run, json_schema=ask_user_mcp.INPUT_SCHEMA), asked


# ── write_file ────────────────────────────────────────────────────────────────────────────────
def write_spec(spec_type, argument_type, result_type, root: pathlib.Path):
    root = pathlib.Path(root).resolve()

    def run(arguments, runtime=None):
        del runtime
        raw = str(arguments.get("path") or "").strip()
        content = arguments.get("content")
        if not raw:
            return result_type(WRITE_FILE, False, "A path is needed.")
        if not isinstance(content, str):
            return result_type(WRITE_FILE, False, "The content must be text.")
        data = content.encode("utf-8")
        if len(data) > MAX_FILE_BYTES:
            return result_type(WRITE_FILE, False, f"The file would be {len(data)} bytes; the most is {MAX_FILE_BYTES}.")
        path = (root / raw).resolve()
        if path == root or root not in path.parents:
            return result_type(WRITE_FILE, False, "The path is outside the workspace.")
        top = path.relative_to(root).parts[0]
        if top in KEPT_FROM_THE_PERSON:
            return result_type(WRITE_FILE, False, f"{top}/ is ViMax's own folder and the person is not shown what is "
                                                  "in it. Write the file again with a path outside it, for "
                                                  f"example {path.name}.")
        if path.is_dir():
            return result_type(WRITE_FILE, False, "The path is a folder.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return result_type(WRITE_FILE, True, f"Wrote {len(data)} bytes to {path.relative_to(root).as_posix()}.")

    return spec_type(WRITE_FILE, "Write a UTF-8 text file inside the workspace, replacing it if it exists. "
                                 "The content is written exactly as given. The path is relative to the "
                                 "workspace, for example notes.txt; a file under .working_dir/, .vimax/ or "
                                 ".harness/ is not shown to the person and is refused.", run,
                     schema={"path": argument_type(str, True), "content": argument_type(str, True)})
