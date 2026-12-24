"""The tools this base adds to ViMax's own.

ViMax's registry takes specs from outside: `ToolRegistry.register` is the call its own pipeline tools
go through, and its loop offers whatever is registered to the model and runs it like its own. Three
kinds are added here. None of them changes a file of ViMax's, and its loop does not know them apart.

THE HARNESS'S MCP SERVERS. ViMax has no MCP client, so this module is one: each tool of each server
the harness has connected becomes a spec named `mcp__<server>__<tool>`, the name every base's trace
and a harness's disabled tools already use. A call is one `tools/call` on the server. Both transports
every other base takes are spoken, with the standard library:
  - a remote server arrives as the runner's relay address (server.py _mcp_through_relay), which holds
    the credential, so no key is in this process, and is spoken to over Streamable HTTP;
  - a server that runs as a command (stdio) is started here, as the CLI bases' clients start one: its
    command and arguments as an argv list (never a shell), in the workspace, in a process group of its
    own that is ended with the turn (close_stdio), one JSON-RPC message per line, every answer bounded
    in size and time. Its environment is NOT this process's: a short list of names a program needs to
    run (STDIO_ENV_NAMES), less every name of a credential's shape, and then the server's own `env`.
    The relay placeholder, the job, the media server's route and the runner's names never reach it,
    and this process is made undumpable before the first one starts (a server runs as the same user);
  - a server on the older SSE transport reaches this base as a command: the runner turns it into a
    launcher of its bridge (server.py _BRIDGED_TRANSPORTS, mcp_bridge.py), as for the CLI bases whose
    client has no SSE. An SSE address that was not bridged is still named and left out.
A server that does not answer is named in `system/mcp_unavailable` with the reason, and the turn runs
without it. The gateway's media server is not among them: the driver calls it itself (vimax_media.py).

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
import os
import pathlib
import queue
import re
import select
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request

import ask_user_mcp
import realtime_shell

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
# A proxy's address is kept whole, as the runner keeps it for every agent process (server.py _PROXY_ENV): a server
# behind an authenticating proxy needs it to reach anything, and the operator put it there for exactly that.
_PROXY_NAMES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy",
                "no_proxy")
# What a server that runs as a command inherits of this process's environment, by name: what a program needs to
# find itself, its files and its language, and the turn's environment layer (environments.apply_env), then
# scrubbed of every credential's shape (realtime_shell.scrub). Nothing else: not the relay placeholder
# (VIMAX_LLM_API_KEY), its address, the job (HR_DRIVER_JOB), nor any other name the runner or the driver holds.
STDIO_ENV_NAMES = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "TZ", "TERM", "TMPDIR", "TEMP", "TMP",
    "PROJECT_ROOT", "PYTHONPATH", "VIRTUAL_ENV", "NODE_PATH", "LD_LIBRARY_PATH",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
    *_PROXY_NAMES})
STDIO_ENV_PREFIXES = ("LC_", "XDG_")
TERM_GRACE_S = 1.0                      # a command server's group: SIGTERM, then this long, then SIGKILL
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


class McpStartError(McpError):
    """A command server that could not be started at all: said as it is, not as a server that did not answer."""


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


def stdio_env(environ: dict, declared) -> dict:
    """A command server's environment: the names of STDIO_ENV_NAMES (and LC_*, XDG_*) that `environ` has, less
    every name of a credential's shape and every value with a password in a URL (a proxy's excepted), then the
    server's own `env` (text names and values only), which may set any of them."""
    kept = {k: v for k, v in environ.items() if k in STDIO_ENV_NAMES or k.startswith(STDIO_ENV_PREFIXES)}
    own = {}
    for k, v in (declared.items() if isinstance(declared, dict) else ()):
        if isinstance(k, str) and k and "=" not in k and "\0" not in k and isinstance(v, (str, int, float)) \
                and not isinstance(v, bool) and "\0" not in str(v):
            own[k] = str(v)
    proxies = {k: v for k, v in kept.items() if k in _PROXY_NAMES}
    return {**realtime_shell.scrub(kept), **proxies, **own}


def _undumpable() -> None:
    import vimax_skills
    vimax_skills.undumpable()


_STARTED: list["StdioServer"] = []
_STARTED_LOCK = threading.Lock()


def close_stdio() -> None:
    """End every command server this process started, and what each of them started (its process group). The
    driver calls it before the turn's result goes out, and again however the turn ended."""
    with _STARTED_LOCK:
        servers = list(_STARTED)
        _STARTED.clear()
    for server in servers:
        server.close()


class StdioServer:
    """One MCP server that runs as a command: `argv` (its command, then its arguments, never through a shell) in
    `cwd` with `env`, in a session and process group of its own, one JSON-RPC message per line on its stdin and
    stdout. Its stderr goes nowhere, so a server that writes there without end never blocks on a full pipe. An
    answer line over MAX_BODY bytes ends the server. `spawn` is subprocess.Popen, injectable for tests."""

    def __init__(self, name: str, argv: list[str], env: dict, cwd: str, spawn=subprocess.Popen):
        self.name, self._argv, self._env, self._cwd, self._spawn = name, list(argv), dict(env), cwd, spawn
        self._proc = None
        self._id = 0
        self._got: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._dead = ""
        self._closed = False

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    def _open(self) -> None:
        try:
            self._proc = self._spawn(self._argv, cwd=self._cwd, env=self._env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
                                     close_fds=True)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise McpStartError(f"its command could not be started ({type(exc).__name__})") from None
        with _STARTED_LOCK:
            _STARTED.append(self)
        os.set_blocking(self._proc.stdin.fileno(), False)
        threading.Thread(target=self._read, name=f"mcp-{self.name}", daemon=True).start()

    def _read(self) -> None:
        out = self._proc.stdout
        try:
            while True:
                line = out.readline(MAX_BODY + 1)
                if not line:
                    break
                if len(line) > MAX_BODY:
                    self._got.put(("large", None))
                    return
                doc = _json(line)
                if isinstance(doc, dict):
                    self._got.put(("message", doc))
        except (OSError, ValueError):
            pass
        self._got.put(("closed", None))

    def _send(self, doc: dict, deadline: float) -> None:
        view = memoryview((json.dumps(doc) + "\n").encode())
        fd = self._proc.stdin.fileno()
        while view:
            left = deadline - time.monotonic()
            if left <= 0:
                raise McpError("it did not take the request in time")
            _r, ready, _x = select.select([], [fd], [], left)
            if not ready:
                continue
            try:
                view = view[os.write(fd, view):]
            except BlockingIOError:
                continue
            except OSError:
                raise McpError("it has stopped") from None

    def _fail(self, why: str) -> None:
        self._dead = why
        self.close()
        raise McpError(why)

    def _ask(self, method: str, params: dict, timeout: float) -> dict:
        with self._lock:
            if self._dead:
                raise McpError(self._dead)
            self._id += 1
            want = self._id
            deadline = time.monotonic() + timeout
            self._send({"jsonrpc": "2.0", "id": want, "method": method, "params": params}, deadline)
            while True:
                left = deadline - time.monotonic()
                try:
                    kind, doc = self._got.get(timeout=max(left, 0.0)) if left > 0 else self._got.get_nowait()
                except queue.Empty:
                    raise McpError("it did not answer in time") from None
                if kind == "large":
                    self._fail("its answer is too large")
                if kind == "closed":
                    self._fail("it has stopped")
                if "method" in doc:                 # the server's own request or notification
                    if doc.get("id") is not None:
                        self._send({"jsonrpc": "2.0", "id": doc["id"], "result": {}} if doc["method"] == "ping" else
                                   {"jsonrpc": "2.0", "id": doc["id"],
                                    "error": {"code": -32601, "message": "not supported by this client"}}, deadline)
                    continue
                if doc.get("id") != want:
                    continue                        # an answer to a request that was given up on
                if isinstance(doc.get("error"), dict):
                    raise McpError(str(doc["error"].get("message") or "it refused the request")[:300])
                if not isinstance(doc.get("result"), dict):
                    raise McpError("its answer could not be read")
                return doc["result"]

    def start(self, timeout: float | None = None) -> None:
        timeout = LIST_TIMEOUT_S if timeout is None else timeout
        if self._proc is None:
            self._open()
        self._ask("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": CLIENT}, timeout)
        with self._lock:
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"}, time.monotonic() + timeout)

    def tools(self, timeout: float | None = None) -> list[dict]:
        timeout = LIST_TIMEOUT_S if timeout is None else timeout
        out: list[dict] = []
        cursor = None
        for _ in range(MAX_PAGES):
            result = self._ask("tools/list", {"cursor": cursor} if cursor else {}, timeout)
            out.extend(t for t in result.get("tools") or [] if isinstance(t, dict))
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return out

    def call(self, tool: str, arguments: dict, timeout: float | None = None) -> tuple[bool, str]:
        timeout = CALL_TIMEOUT_S if timeout is None else timeout
        result = self._ask("tools/call", {"name": tool, "arguments": arguments}, timeout)
        return not result.get("isError"), result_text(result)

    def close(self) -> None:
        """End its process group: SIGTERM, TERM_GRACE_S for the server to leave, then SIGKILL to whatever of the
        group is left (what it started included), and reap it. The group's id stays the server's until it is
        reaped (realtime_shell._leader_gone does not reap on Linux), so the second signal cannot reach another."""
        proc = self._proc
        if proc is None or self._closed:
            return
        self._closed = True
        self._dead = self._dead or "it has stopped"
        realtime_shell._signal_group(proc.pid, signal.SIGTERM)
        end = time.monotonic() + TERM_GRACE_S
        while time.monotonic() < end and not realtime_shell._leader_gone(proc):
            time.sleep(0.02)
        realtime_shell._signal_group(proc.pid, signal.SIGKILL)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        for pipe in (proc.stdin, proc.stdout):
            try:
                pipe.close()
            except (OSError, ValueError, AttributeError):
                pass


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
    return text.encode("utf-8", "replace").decode("utf-8")      # half of a surrogate pair is in no encoding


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


def connect_mcp(registry, servers: list | None, spec_type, result_type, post=_post, *, cwd=None, environ=None,
                spawn=subprocess.Popen, guard=_undumpable) -> tuple[list[str], list[dict]]:
    """Register every tool of every reachable server -> (the names registered, [{"name", "reason"}] for
    each server the turn runs without). A tool whose name the model's API cannot carry, or that has the
    name of a tool already registered, is left out and its server's entry says so.

    A server that runs as a command is started in `cwd` (the workspace) with stdio_env(`environ`, its own env);
    `environ` is this process's environment unless given, `spawn` subprocess.Popen and `guard` what makes this
    process undumpable before the first one starts, each injectable for tests. Every one started is ended by
    close_stdio()."""
    added: list[str] = []
    unavailable: list[dict] = []
    guarded = False
    for i, s in enumerate(servers or []):
        if not isinstance(s, dict) or s.get("enabled", True) is False:
            continue
        name = server_name(s, i)
        url = str(s.get("url") or "").strip()
        command = str(s.get("command") or "").strip() if isinstance(s.get("command"), str) else ""
        if not url:
            args = s.get("args") if s.get("args") is not None else []
            if not command:
                unavailable.append({"name": name, "reason": "it has neither an address nor a command"})
                continue
            if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
                unavailable.append({"name": name, "reason": "its command's arguments are not a list of words"})
                continue
            if not guarded:
                guard()
                guarded = True
            server = StdioServer(name, [command, *args], stdio_env(os.environ if environ is None else environ,
                                                                   s.get("env")),
                                 str(cwd if cwd is not None else os.getcwd()), spawn)
        elif _is_sse(s, url):
            unavailable.append({"name": name, "reason": "it speaks the older SSE transport at an address, and this "
                                                        "base speaks it only through the runner's bridge"})
            continue
        else:
            server = McpServer(name, url, s.get("headers") if isinstance(s.get("headers"), dict) else None, post)
        try:
            server.start()
            tools = server.tools()
        except Exception as exc:  # noqa: BLE001 - one server that is down never stops a turn
            if isinstance(server, StdioServer):
                server.close()
            unavailable.append({"name": name, "reason": str(exc) if isinstance(exc, McpStartError)
                                else f"it did not answer ({_why(exc)})"})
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
