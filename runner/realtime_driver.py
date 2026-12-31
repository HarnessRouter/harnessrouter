"""One text turn on a realtime speech model, as a runner subprocess.

Spawned per turn by server.py with the job in its environment, the one-process-per-turn contract
every other backend keeps: the runner reads NDJSON off stdout, and a cancel is a SIGTERM, then a
process-group kill after a grace (see below).
Inside, the open-source Realtime Harness (github.com/HarnessRouter/RealtimeHarness) runs the turn:
it opens the model's connection, gives it the harness's instructions and the tools of the
harness's MCP servers, replays what the session has said so far, asks, runs every tool call the
model makes and answers it, and stops when the model answers without calling a tool.

A realtime model also takes a text turn (Realtime Harness design §6.4), and that is all this
driver runs. A voice call is a connection held for minutes, which a process that lives for one
turn cannot hold: calls are the gateway's realtime plane, not this file.

THE MODEL IS REACHED OVER A WEBSOCKET, AND THE KEY STILL NEVER COMES HERE. The loopback relay
forwards HTTP and nothing else, so the driver cannot open the model's socket through it. What it
does through the relay is one HTTP call, the provider's own: `POST …/realtime/client_secrets`,
which mints a secret good for one session and bounded in time. The driver holds a placeholder for
that call and the relay holds the key, as for every backend; what comes back is the credential
the provider makes for exactly this, a client that must not hold the key. The driver then opens
the socket with it. Measured on Azure OpenAI gpt-realtime-2.1 (Realtime Harness design §1.7): a
client secret opens the WebSocket as a bearer, not only WebRTC. On Gemini Live (design §1.8) the mint
is an ephemeral token (`POST /v1beta/auth_tokens`), good for one session of the turn's model, which
opens the Live API's constrained method; the harness speaks that wire (its `gemini` module), and the
turn's text is the provider's transcript of what the model said: these models answer in audio only.

So the relay's taps see no model call, and the driver reports what they would have: the model the
provider's own `session.created` names, and the usage its `response.done` events carry, summed
over the turn, both read off the socket as the harness reads it (ProviderEvents), so a turn cut
short still has them. A provider that reports no usage leaves it empty; nothing is counted here.

THE SESSION IS A FILE IN THE WORKSPACE: `.harness/realtime/<session>/items.json`, the items of
every earlier turn. Each turn replays them to a new connection, so a follow-up and a turn after a
sandbox recycle answer from the same history, and nothing of the session lives in a process.

A TURN THAT FAILS BEFORE IT BEGINS IS TRIED ONCE MORE (the Realtime Harness's own rule for a typed turn, 0.4.10): when
its first try failed for a reason a new connection may not meet (the provider could not be reached, or failed on its own
side), before anything reached the runner and with nothing billed, it mints again (the relay's route mints twice for
this, server.py _realtime_mint) and opens a new connection. The result says how many tries there were (`attempts`)
and, after two, the first one's codes (`first_attempt_error`).

THE SETUP'S CONTEXT SETTINGS RIDE THE JOB (`context`: when_context_is_full and the sizes, as a call's set-up sends them)
and become the turn's harness configuration, each one the installed harness has a field for (context_fields). A text
turn is read whole, so they change nothing on this turn's wire today; they keep a call and a typed turn of one setup on
one configuration.

The file is written as the turn goes, after every answer and every tool result, beside and renamed,
so a turn the runner kills still leaves what it finished: a tool call that ran is in the record and
is not run again by the next turn. A turn whose prompt never reached the model (a refused mint, a
socket that did not open) adds nothing to it, so a retry does not ask twice.

The file is in the workspace, where more than this driver can write, so it is read as a claim and
not as the truth: only a user's or the model's message, and a tool call with its answer for a tool
this turn offers, is replayed. Anything else is left out and the turn says how many (system/notice).

A TURN ENDS ITSELF BEFORE THE RUNNER'S CAP. The runner's clock starts when it spawns this process;
this one starts at import and ends the turn STOP_MARGIN_S before the cap the job names, so the
record is saved and the result, with the usage the provider reported so far, is out before the
runner stops the process. A stop from outside (a cancel, or the cap itself) is a SIGTERM with a
grace (the registry entry's `stop_grace`, server.py _stop_proc), and ends the turn the same way.

The events are Claude Code's stream-json, so the runner's passthrough normaliser reads them: one
`tool_use` and one `tool_result` per tool call, the answer as assistant text (its deltas as
`stream_event`s when the turn asked for them), and a `result` with the usage and the model.

TOOLS ARE MCP SERVERS REACHED BY URL. The Realtime Harness speaks Streamable HTTP and SSE. A
stdio server is a process on this box that it has no way to start, so it is named in
`system/mcp_unavailable` and the turn runs without it, the remote-runtime precedent (qoder).

SKILLS ARE A LIST IN THE INSTRUCTIONS AND A TOOL THAT LOADS ONE (realtime_skills.py). The model
reads no files, so the harness's skills are named in the session's instructions and `load_skill`
returns one's instructions when the model asks. A skill this base cannot use (it runs scripts, and
the turn has no `run_command`) is not offered and is named in `system/skills_unavailable`.

`run_command` RUNS ONE SHELL COMMAND IN THE TASK'S SANDBOX (realtime_shell.py). This process is the
session's, started by the runner as a CLI agent is (its uid, its workspace, its environment), so the
command is its own child, as a CLI agent's shell is. It is offered only on the runner's word that the
turn runs in a sandbox and that a command there can be kept off the network (the job's `shell`); with
the runner's reason when it cannot, the turn says why in a `system/notice`. A setup that disables it is
not offered it, and says nothing. A command has no network (no_network.py) and no credential in its
environment; and while it can run, this process is not dumpable, so a command, which runs as the same
user, can neither read this process's environment nor act through its connections (/proc/<pid>/mem).

`ask_user` ENDS THE TURN ON A QUESTION FOR THE PERSON (UHP Tasks §3.2), when the job says the turn takes one
(`input_requests`). A CLI base is given the tool as a stdio MCP server (ask_user_mcp.py), which this base cannot
start, so it is built in here beside run_command: the same name, description, arguments and validation. A call the
validation refuses goes back to the model as the tool's error and ends nothing; a call it accepts is answered
`input_required` and stops the turn at once, as a cancel does, so nothing runs after it. The trace names it
`mcp__harnessrouter__ask_user`, the name the runner ends a turn at (server.py _is_ask_tool), and the result is
`incomplete` with the reason `input_required` and the question. The answer is the next turn's message, and the
call and its answer stay in the record, so that turn replays the question it answers. A secret answer never
reaches this process as text: the gateway puts it in the turn's environment and the message names the variable,
and a command's environment leaves it out (the job's `shell.withhold`). A call has no `ask_user`: on a call the
model asks aloud.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import pathlib
import re
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

# The turn's clock. The runner's starts at the spawn, a moment before this line; STOP_MARGIN_S
# covers that as well as the turn's own ending.
_STARTED = time.monotonic()

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ask_user_mcp  # noqa: E402
import realtime_skills  # noqa: E402
import realtime_shell  # noqa: E402

SECRET_TTL_S = 120          # how long the minted secret may START a session; the turn opens it at once
MINT_TIMEOUT_S = 20
# The turn ends itself this long before the runner's cap (a quarter of the cap, for one under 12 s), so
# its record is saved and its result is out before the runner stops the process.
STOP_MARGIN_S = 3.0
# How long a stopped turn is given to come back with the harness's own account of it (the provider's
# answer to the cancel of the response in flight), before it is cut where it is.
STOP_WAIT_S = 2.0
_SID_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")          # fullmatch: `$` would let a trailing newline through
_SERVER_NAME_RE = re.compile(r"[^A-Za-z0-9_-]")


def _emit(ev: dict) -> None:
    print(json.dumps(ev, default=str), flush=True)


class MintError(RuntimeError):
    """The provider would not mint a session secret. The message is the provider's code, never its
    body: a body can quote the request, and the request carried the placeholder. `retry`: whether a
    new mint may not fail the same way (the provider could not be reached, failed on its own side
    or asked for a moment), for the turn's one retry (_run); never for a request it refused."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = retry


def mint_secret(mint_url: str, token: str, model: str, *, ttl_s: int = SECRET_TTL_S, provider: str = "azure") -> str:
    """One session secret for `model`, minted by the provider through the relay.

    `token` is the relay's placeholder; the relay replaces it with the connection's key. The body
    names the model and nothing else: the instructions and the tools are set on the connection
    itself, by this process, so nothing about the harness is fixed in a credential. The relay does
    not forward this body: it sends one of its own, for the turn's model and SECRET_TTL_S, once per
    turn (server.py _realtime_mint), so this says what is asked and decides nothing."""
    body = json.dumps({"expires_after": {"anchor": "created_at", "seconds": int(ttl_s)},
                       "session": {"type": "realtime", "model": model}}).encode()
    req = urllib.request.Request(mint_url, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=MINT_TIMEOUT_S) as r:  # noqa: S310 - the relay, on loopback
            doc = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            code = str(((json.loads(e.read() or b"{}") or {}).get("error") or {}).get("code") or "")[:64]
        except (ValueError, AttributeError):
            code = ""
        raise MintError(f"The model's provider refused to start a session (HTTP {e.code}"
                        + (f", {code}" if code else "") + ").", retry=e.code >= 500 or e.code == 429) from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise MintError(f"The model's provider could not be reached ({type(e).__name__}).", retry=True) from None
    # Azure answers the secret as `value`; Google, the ephemeral token as `name` (auth_tokens/…)
    secret = str((doc or {}).get("name" if provider == "google" else "value") or "") if isinstance(doc, dict) else ""
    if not secret or (provider == "google" and not secret.startswith("auth_tokens/")):
        raise MintError("The model's provider answered without a session secret.", retry=True)
    return secret


def connection_for(job: dict, secret: str, model: str, Connection):
    """The connection a turn opens with its minted secret: the OpenAI realtime wire with the secret as a bearer,
    or Gemini Live with the ephemeral token, as the Live API takes it (`Authorization: Token …`). None for a
    Gemini turn on a Realtime Harness that predates Gemini Live (its Connection has no `provider`)."""
    if str(job.get("provider") or "") == "google":
        if "provider" not in getattr(Connection, "__dataclass_fields__", {}):
            return None
        return Connection(url=str(job.get("ws_url") or ""), headers={"Authorization": f"Token {secret}"},
                          model=model, ref={}, provider="gemini")
    return Connection(url=str(job.get("ws_url") or ""), headers={"Authorization": f"Bearer {secret}"},
                      model=model, ref={})


def server_entries(mcp_servers: list | None) -> tuple[list[dict], list[dict]]:
    """The harness's MCP servers as the Realtime Harness takes them, and the ones it cannot reach.

    -> (entries with a url, [{"name": …}] for each stdio server). The headers are the runner's own
    rule (server.py _mcp_headers, which is what a turn's job already carries): a bearer in `auth`
    as Authorization, then the declared headers, which win on a clash. A name is made one the
    realtime APIs can put in a tool's name."""
    usable, dropped = [], []
    for i, s in enumerate(mcp_servers or []):
        if not isinstance(s, dict):
            continue
        name = _SERVER_NAME_RE.sub("_", str(s.get("name") or f"server{i + 1}"))[:40] or f"server{i + 1}"
        url = str(s.get("url") or "").strip()
        if not url:
            if s.get("command"):
                dropped.append({"name": name})
            continue
        headers: dict[str, str] = {}
        auth = s.get("auth")
        if auth:
            headers["Authorization"] = auth if str(auth).lower().startswith("bearer ") else f"Bearer {auth}"
        headers.update({str(k): str(v) for k, v in (s.get("headers") or {}).items() if k and v is not None})
        usable.append({"name": name, "url": url, "headers": headers, "transport": transport_of(s, url),
                       "enabled": s.get("enabled", True) is not False,
                       "disabled_tools": [str(t) for t in (s.get("disabled_tools") or s.get("disabledTools") or [])]})
    return usable, dropped


def split_disabled(names: list | None, servers: list[dict]) -> list[str]:
    """A harness's disabled tools, made the way the Realtime Harness reads them, which is by the server's own tool
    name. The harness's settings and the turn's trace name an MCP tool `mcp__<server>__<tool>` (the name every
    base shows, and the one a person disables it by); that entry becomes the server's own `disabled_tools`, and
    a bare name stays one for every server. Without this a tool disabled by the name the person saw was still
    offered (sslip, 2026-11-29). -> the bare names; the servers' lists are filled in place."""
    by_name = {s["name"]: s for s in servers}
    bare: list[str] = []
    for t in names or []:
        t = str(t).strip()
        if t.startswith("mcp__") and "__" in t[5:]:
            server, _, tool = t[5:].partition("__")
            server = _SERVER_NAME_RE.sub("_", server)[:40]
            if server in by_name and tool:
                if tool not in by_name[server]["disabled_tools"]:
                    by_name[server]["disabled_tools"].append(tool)
                continue
        if t:
            bare.append(t)
    return bare


def transport_of(server: dict, url: str) -> str:
    """How a server is reached: SSE when its entry says so or its address's path ends in /sse, the
    runner's own rule for every base (server.py _mcp_through_relay); Streamable HTTP otherwise. A
    server declared with no transport at an /sse address was called as Streamable HTTP, and failed."""
    kind = str(server.get("transport") or server.get("type") or "").lower()
    try:
        path = urllib.parse.urlsplit(url).path
    except ValueError:
        path = ""
    return "sse" if kind == "sse" or path.rstrip("/").endswith("/sse") else "http"


def session_dir(cwd: pathlib.Path, sid: str) -> pathlib.Path:
    return cwd / ".harness" / "realtime" / sid


def load_items(cwd: pathlib.Path, sid: str) -> tuple[list[dict], int]:
    """The session's record as far as it can be replayed (well_formed), and how many of its items
    could not be.

    ([], 0) for a new session, and for one whose file is gone, is not JSON or is not a list: the
    runner's own probe reads the file by the same rule (realtime_backend.session_present), has said
    `resume_lost`, and the turn starts from nothing under the same id. Never raises: a record this
    driver did not write must not stop every later turn of the session."""
    try:
        doc = json.loads((session_dir(cwd, sid) / "items.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], 0
    if not isinstance(doc, list):
        return [], 0
    return well_formed(doc)


def _canonical(it) -> dict | str | None:
    """One stored item as the connection would be handed it, or None when it is not one this base
    replays: a message from anyone but the user or the model (a "system" item would be replayed with
    the instructions' authority), a part that is not text, a call or an answer without its fields.
    "" for a message with no text, which is nothing to replay and nothing wrong."""
    if not isinstance(it, dict):
        return None
    kind = it.get("type")
    if kind == "message":
        role, content = it.get("role"), it.get("content")
        if role not in ("user", "assistant") or not isinstance(content, list):
            return None
        texts = []
        for part in content:
            text = part.get("text") if isinstance(part, dict) else None
            if not isinstance(part, dict) or not isinstance(text, (str, type(None))):
                return None
            texts.append(text or "")
        if not "".join(texts):
            return ""
        return {"type": "message", "role": role,
                "content": [{"type": "output_text" if role == "assistant" else "input_text", "text": "".join(texts)}]}
    if kind == "function_call":
        cid, name, args = it.get("call_id"), it.get("name"), it.get("arguments")
        if not (isinstance(cid, str) and cid and isinstance(name, str) and name and isinstance(args, (str, type(None)))):
            return None
        return {"type": "function_call", "call_id": cid, "name": name, "arguments": args or "{}"}
    if kind == "function_call_output":
        cid, out = it.get("call_id"), it.get("output")
        if not (isinstance(cid, str) and cid and isinstance(out, (str, type(None)))):
            return None
        return {"type": "function_call_output", "call_id": cid, "output": out or ""}
    return None


def well_formed(raw: list) -> tuple[list[dict], int]:
    """The items of a record that can be replayed, in order, and how many could not.

    A tool call is kept only with its answer after it, and an answer only after its call: a
    connection handed a call with no answer stalls, and an answer with no call is refused."""
    kept: list[dict | None] = []
    waiting: dict[str, int] = {}            # call_id -> where its call is in `kept`, until its answer comes
    answered: set[str] = set()
    bad = 0
    for it in raw:
        item = _canonical(it)
        if item == "":
            continue
        if item is None:
            bad += 1
            continue
        cid = item.get("call_id")
        if item["type"] == "function_call":
            if cid in waiting or cid in answered:
                bad += 1
                continue
            waiting[cid] = len(kept)
        elif item["type"] == "function_call_output":
            if cid not in waiting:
                bad += 1
                continue
            del waiting[cid]
            answered.add(cid)
        kept.append(item)
    for i in waiting.values():
        kept[i] = None
        bad += 1
    return [it for it in kept if it is not None], bad


def replayable(items: list[dict], offered: set[str]) -> tuple[list[dict], int]:
    """The well-formed items this turn hands the connection: every call and its answer only for a
    tool this turn offers. A call to a tool disabled since, or of a server not reached this turn, is
    left out with its answer; the record keeps both, for a turn that offers the tool again."""
    gone = {it["call_id"] for it in items if it["type"] == "function_call" and it["name"] not in offered}
    out = [it for it in items if it.get("call_id") not in gone]
    return out, len(items) - len(out)


def left_out_note(unreplayable: int, not_offered: int) -> dict | None:
    """What a person is told when part of the conversation was not replayed; None when all of it was."""
    if not unreplayable and not not_offered:
        return None
    said = []
    if unreplayable:
        said.append(f"{unreplayable} item{'' if unreplayable == 1 else 's'} that {'is' if unreplayable == 1 else 'are'} "
                    "not a message or a tool call this base can replay")
    if not_offered:
        said.append(f"{not_offered} item{'' if not_offered == 1 else 's'} of calls to tools this reply does not offer")
    return {"type": "system", "subtype": "notice",
            "text": "Part of the earlier conversation was left out of this reply: " + ", and ".join(said) + ".",
            "left_out": {"unreplayable": unreplayable, "tool_not_offered": not_offered}}


def whole(items: list[dict]) -> list[dict]:
    """This turn's items a later connection can be handed: the finished ones, and a tool call only
    with its answer."""
    done = [it for it in items if it.get("status") in (None, "completed")]
    answered = {it.get("call_id") for it in done if it.get("type") == "function_call_output"}
    return [it for it in done if it.get("type") != "function_call" or it.get("call_id") in answered]


def save_items(cwd: pathlib.Path, sid: str, items: list[dict]) -> None:
    d = session_dir(cwd, sid)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "items.json.tmp"
    tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, d / "items.json")           # a turn killed mid-write leaves the last whole file


def _add_usage(total: dict | None, u) -> dict | None:
    """One response's usage added to the turn's, in the Realtime Harness's names (its own sum,
    textturn._add_usage). None until the provider reports some: a zero would read as a free turn."""
    if not isinstance(u, dict):
        return total
    def n(v) -> int:
        try:
            return max(int(v or 0), 0)
        except (TypeError, ValueError):
            return 0
    total = dict(total or {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "cache_read_tokens": 0})
    total["input_tokens"] += n(u.get("input_tokens"))
    total["output_tokens"] += n(u.get("output_tokens"))
    total["total_tokens"] += n(u.get("total_tokens"))
    details = u.get("input_token_details")
    total["cache_read_tokens"] += n(details.get("cached_tokens") if isinstance(details, dict) else 0)
    return total


class ProviderEvents:
    """What the provider says on the turn's socket that the Realtime Harness does not hand on, read
    off the socket as the harness reads it (never instead of it):

    the usage of each response as it finishes, so a turn cut short still reports what the provider
        counted (the harness's own sum is lost with its task when it is cut)
    how the last response ended, so a response the provider ended `incomplete` (a content filter,
        its output limit) is told apart from the step budget, which the harness reports the same way
    the model the provider's own session.created names, on a Realtime Harness that does not say it
        (TurnResult.model came after the pinned commit)
    """

    def __init__(self) -> None:
        self.usage: dict | None = None
        self.model = ""
        self.answered = 0                   # responses the provider finished
        self.incomplete: dict | None = None  # the last response's status_details, when it ended incomplete

    def see(self, raw) -> None:
        try:
            ev = json.loads(raw)
            if not isinstance(ev, dict):
                return
            kind = ev.get("type")
            if kind == "session.created":
                sess = ev.get("session")
                self.model = str(sess.get("model") or "") if isinstance(sess, dict) else ""
            elif kind == "response.done":
                resp = ev.get("response") if isinstance(ev.get("response"), dict) else {}
                self.answered += 1
                self.usage = _add_usage(self.usage, resp.get("usage"))
                details = resp.get("status_details")
                self.incomplete = ((details if isinstance(details, dict) else {})
                                   if resp.get("status") == "incomplete" else None)
        except Exception:  # noqa: BLE001 - reading along never fails the turn
            return


class _Socket:
    """The provider's socket as the harness holds it, each event it receives read by `see` first."""

    def __init__(self, ws, see) -> None:
        self._ws, self._see = ws, see

    def __getattr__(self, name: str):
        return getattr(self._ws, name)

    async def recv(self, *a, **kw):
        raw = await self._ws.recv(*a, **kw)
        self._see(raw)
        return raw

    async def __aiter__(self):
        async for raw in self._ws:
            self._see(raw)
            yield raw

    async def __aenter__(self):
        await self._ws.__aenter__()
        return self

    async def __aexit__(self, *exc):
        return await self._ws.__aexit__(*exc)


class _Opening:
    """`websockets.connect(...)`, awaited or entered, giving the socket read along."""

    def __init__(self, inner, see) -> None:
        self._inner, self._see = inner, see

    def __await__(self):
        return self._open().__await__()

    async def _open(self):
        return _Socket(await self._inner, self._see)

    async def __aenter__(self):
        return _Socket(await self._inner.__aenter__(), self._see)

    async def __aexit__(self, *exc):
        return await self._inner.__aexit__(*exc)


class _Websockets:
    """The `websockets` module as the harness's text turn sees it: `connect` opens a socket read
    along, and everything else is the module itself."""

    def __init__(self, real, see) -> None:
        self._real, self._see = real, see

    def __getattr__(self, name: str):
        return getattr(self._real, name)

    def connect(self, *a, **kw):
        return _Opening(self._real.connect(*a, **kw), self._see)


@contextlib.contextmanager
def reading_along(textturn, see):
    """For the length of one turn, the harness's text turn opens its socket read along by `see`. A
    harness that opens it some other way is left as it is, and the turn runs without the reading."""
    real = getattr(textturn, "websockets", None)
    if real is None or not callable(getattr(real, "connect", None)):
        yield
        return
    textturn.websockets = _Websockets(real, see)
    try:
        yield
    finally:
        textturn.websockets = real


class Stoppable:
    """The tool executor a turn runs on, with a call cut short when the turn is stopped.

    The harness looks at its cancel flag only once every call of a step has answered, and a tool may
    take as long as its timeout. A call cut here is answered "cancelled", so the harness sends that
    answer, sees the flag and ends the turn with its own account of it (the usage, the items)."""

    STOPPED = {"error": "cancelled", "detail": "the turn was stopped before the tool answered"}

    def __init__(self, inner, stop: asyncio.Event) -> None:
        self._inner, self._stop = inner, stop

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    async def call(self, name: str, arguments, call_id: str | None = None):
        # call_id: the provider's id for the function call, which the harness passes on to the tool (Realtime
        # Harness 0.2.8 and later)
        if self._stop.is_set():
            return dict(self.STOPPED)
        call = asyncio.ensure_future(self._inner.call(name, arguments, call_id))
        halt = asyncio.ensure_future(self._stop.wait())
        try:
            await asyncio.wait({call, halt}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            halt.cancel()
        if call.done():
            return call.result()
        call.cancel()
        return dict(self.STOPPED)


# The name the trace gives the built-in `ask_user`: the one the runner ends a turn at (server.py _is_ask_tool), which
# a CLI base's call to the runner's own MCP server carries. A customer's tool of the same name keeps its server's.
ASK_SHOWN = f"mcp__harnessrouter__{ask_user_mcp.TOOL_NAME}"


def asks(job: dict) -> bool:
    """Whether the turn takes a question for the person: the job's word, and never on an autonomous turn."""
    return bool(job.get("input_requests")) and not job.get("autonomous")


# What a setup says of its model's context, as the Realtime Harness's own fields (0.4.8 and 0.4.9): the job carries the
# ones the setup gives (realtime_backend.context_of), and the turn's configuration takes each one this harness knows.
CONTEXT_FIELDS = ("when_context_is_full", "context_window_tokens", "context_reserve_percent", "context_target_percent")


def answer_window(model: str, own: int) -> int:
    """The window a command's answer is measured by: the model's, or the setup's own when that is smaller; 0 when the
    model's is not known."""
    window = realtime_shell.WINDOWS.get(model, 0)
    return min(window, own or window)


def context_fields(job: dict, config) -> dict:
    """The job's context settings as `config` (the harness's HarnessConfig) takes them: each the job gives and the
    harness has a field for, {} for none. A harness before 0.4.8 has no such field, and the turn runs as before."""
    ctx = job.get("context") if isinstance(job.get("context"), dict) else {}
    known = getattr(config, "__dataclass_fields__", {})
    return {k: ctx[k] for k in CONTEXT_FIELDS if k in ctx and k in known}


def instructions_of(job: dict) -> str:
    """The harness's instructions for the turn, and on an autonomous one the line every base is told then
    (ask_user_mcp.AUTONOMOUS_LINE; a CLI base reads it in its agent doc)."""
    doc = str(job.get("agent_doc") or "")
    if job.get("autonomous"):
        doc = (doc.rstrip() + "\n\n" if doc.strip() else "") + ask_user_mcp.AUTONOMOUS_LINE
    return doc


class AskTool:
    """A typed turn's tool executor with `ask_user` beside the tools it wraps (see the module's docstring).

    `offered` is the job's word that the turn takes a question. `ask(question)` ends the turn; it is called once, with
    the question as ask_user_mcp.validate_request makes it. A call that cannot be asked is the tool's error and ends
    nothing, and a second question in the round that asked is refused: the turn ends on the first."""

    def __init__(self, inner, *, offered: bool, ask, disabled=()):
        self._inner = inner
        self._ask = ask
        off = {str(t).strip() for t in disabled or ()}
        self.asking = bool(offered) and not ({ask_user_mcp.TOOL_NAME, ASK_SHOWN} & off)
        self.unavailable: list[dict] = []
        self.question: dict | None = None

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    def settle(self) -> None:
        """After the wrapped executor listed its tools: an MCP server's own `ask_user` keeps the name (it is the tool
        the setup was configured with, and it ends nothing), and this one is not offered."""
        if self.asking and ask_user_mcp.TOOL_NAME in getattr(self._inner, "tools", {}):
            self.asking = False
            self.unavailable = [{"name": ask_user_mcp.TOOL_NAME,
                                 "reason": f"an MCP server has a tool named {ask_user_mcp.TOOL_NAME}"}]

    def functions(self) -> list[dict]:
        own = ([{"type": "function", "name": ask_user_mcp.TOOL_NAME, "description": ask_user_mcp.DESCRIPTION,
                 "parameters": ask_user_mcp.INPUT_SCHEMA}] if self.asking else [])
        return self._inner.functions() + own

    def owns(self, name: str) -> bool:
        return self.asking and name == ask_user_mcp.TOOL_NAME

    async def call(self, name: str, arguments, call_id: str | None = None) -> dict:
        if not self.owns(name):
            return await self._inner.call(name, arguments, call_id)
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments or "{}")
            except ValueError:
                return {"error": "refused", "detail": f"{ask_user_mcp.TOOL_NAME}: the arguments are not JSON"}
        if self.question is not None:
            return {"error": "refused", "detail": f"{ask_user_mcp.TOOL_NAME}: one question at a time; the turn ends "
                                                  "on the one already asked"}
        req, why = ask_user_mcp.validate_request(arguments)
        if req is None:
            return {"error": "refused", "detail": f"{ask_user_mcp.TOOL_NAME}: {why}"}
        self.question = req
        self._ask(req)
        # No prose for the model to read: the turn ends here (the MCP server's own answer, ask_user_mcp.serve).
        return {"status": "input_required"}


def claude_usage(usage: dict | None) -> dict:
    """The provider's usage in the names the runner reads. Its input count includes what it read
    from its cache, and the contract's `input_tokens` is fresh input only. {} when the provider
    reported none: a zero here would read as a free turn."""
    if not isinstance(usage, dict):
        return {}
    cached = int(usage.get("cache_read_tokens") or 0)
    out = {"input_tokens": max(int(usage.get("input_tokens") or 0) - cached, 0),
           "output_tokens": int(usage.get("output_tokens") or 0)}
    if cached:
        out["cache_read_input_tokens"] = cached
    return out


def _text_of(item: dict) -> str:
    return "".join(str(p.get("text") or "") for p in item.get("content") or [] if isinstance(p, dict))


def _tool_output(item: dict) -> tuple[str, bool]:
    """A tool call's answer as the trace shows it: its text, and whether it was a refusal or a failure."""
    raw = str(item.get("output") or "")
    try:
        doc = json.loads(raw)
    except ValueError:
        return raw, False
    if not isinstance(doc, dict):
        return raw, False
    if doc.get("error"):
        return f"{doc.get('error')}: {doc.get('detail') or ''}".strip(": "), True
    return str(doc.get("output") if doc.get("output") is not None else raw), False


def undumpable() -> None:
    """This process, not dumpable (Linux): a command runs as the same user, and a dumpable process of that user can be
    read and written through /proc/<pid>/mem and /proc/<pid>/environ, which would hand a command this process's
    environment and its open connections, the network among them. Best effort elsewhere."""
    if not sys.platform.startswith("linux"):
        return
    try:
        import ctypes
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)          # PR_SET_DUMPABLE, 0
    except (OSError, AttributeError):
        pass


def _cap(job: dict) -> float | None:
    """The runner's cap on this turn in seconds (the job carries the one the runner enforces), or None."""
    try:
        cap = float(job.get("timeout_seconds") or 0)
    except (TypeError, ValueError):
        return None
    return cap if cap > 0 else None


def retries(textturn) -> bool:
    """Whether the installed Realtime Harness has 0.4.10's rule for a typed turn's one retry: its failures say whether a
    new connection may not meet them (textturn.failure, `retry`). Before it, a turn is tried once."""
    return callable(getattr(textturn, "failure", None))


def billed(usage: dict | None) -> bool:
    """Whether a response's usage, as the provider sent it, counts any token: one that does was billed (the Realtime
    Harness's own rule, call.billed in 0.4.10)."""
    if not isinstance(usage, dict):
        return False
    try:
        return any(int(usage.get(k) or 0) > 0 for k in ("input_tokens", "output_tokens", "total_tokens"))
    except (TypeError, ValueError):
        return True


def first_attempt_error(error: dict | None) -> dict:
    """A failed first attempt's error as the turn's result says it once the turn was asked again: the provider's own
    type, code and param when it gave them, else harness_error and the turn's own code; codes only, never words (the
    Realtime Harness's `first_attempt_error`, 0.4.10)."""
    err = error if isinstance(error, dict) else {}
    said = err.get("provider") if isinstance(err.get("provider"), dict) else {}

    def word(v) -> str | None:
        return re.sub(r"[^A-Za-z0-9_.-]", "_", str(v))[:64] if v not in (None, "") else None
    return {"type": word(said.get("type")) or "harness_error",
            "code": word(said.get("code")) or word(err.get("code")) or "harness_error",
            "param": word(said.get("param"))}


def _reason_word(reason) -> str:
    """The provider's own word for why a response ended (status_details.reason), as a reason."""
    return re.sub(r"[^a-z0-9_]", "", str(reason or "").lower())[:40]


async def _run(job: dict, emit, connect=None, started: float | None = None) -> dict:
    from realtime_harness import textturn
    from realtime_harness.config import HarnessConfig, McpServer
    from realtime_harness.credentials import Connection
    from realtime_harness.textturn import Listener, TurnResult, run_text_turn
    from realtime_harness.tools import ToolExecutor

    loop = asyncio.get_running_loop()
    cwd = pathlib.Path(job.get("cwd") or ".")
    model = str(job.get("model") or "")
    resume = str(job.get("resume_session_id") or "")
    sid = resume if _SID_RE.fullmatch(resume) else "rt_" + uuid.uuid4().hex[:16]
    partial = bool(job.get("partial"))
    emit({"type": "system", "subtype": "init", "session_id": sid, "model": model})

    # The turn is stopped by its own deadline or by the runner (SIGTERM: a cancel, or the runner's
    # cap). Either sets the harness's own cancel flag: it cancels the response in flight and ends the
    # turn with its account of it, which is what this turn then reports and records.
    stop = asyncio.Event()
    stopped: list[str] = []

    def halt(why: str) -> None:
        if not stop.is_set():
            stopped.append(why)
            stop.set()

    cap = _cap(job)
    margin = min(STOP_MARGIN_S, cap / 4) if cap else 0.0
    started = time.monotonic() if started is None else started

    usable, dropped = server_entries(job.get("mcp_servers"))
    disabled = split_disabled(job.get("tools_disabled"), usable)
    if dropped:
        emit({"type": "system", "subtype": "mcp_unavailable", "servers": dropped})
    harness = HarnessConfig(
        id="turn", name="turn", instructions=instructions_of(job),
        mcp_servers=[McpServer(name=s["name"], url=s["url"], transport=s["transport"], headers=s["headers"],
                               enabled=s["enabled"], disabled_tools=s["disabled_tools"]) for s in usable],
        disabled_tools=disabled,
        **({"tool_timeout_seconds": float(job["tool_timeout_seconds"])} if job.get("tool_timeout_seconds") else {}),
        **context_fields(job, HarnessConfig))
    stored, unreplayable = load_items(cwd, sid) if resume and sid == resume else ([], 0)
    text = str(job.get("prompt") or "")
    # run_command, on the runner's word that this turn runs in a sandbox. A job without the word offers no shell and
    # says nothing; one with the runner's reason for none says it.
    shell = job.get("shell") if isinstance(job.get("shell"), dict) else None
    shell_on = bool(shell and shell.get("on"))
    can_run = shell_on and realtime_shell.TOOL not in harness.disabled_tools
    skills, skills_out = realtime_skills.read(cwd, job.get("skills"), scripts=can_run)
    skill_tools = realtime_skills.SkillTools(ToolExecutor(harness), skills, harness.disabled_tools, shell=can_run)

    def time_left() -> float | None:
        """What is left of the turn before it ends itself, less a second to say how a command went."""
        return (started + cap - margin - time.monotonic() - 1.0) if cap else None
    # ask_user, on the job's word that the turn takes a question: its call ends the turn as a stop does
    asked: list[dict] = []

    def ask_person(question: dict) -> None:
        asked.append(question)
        halt("input_required")
    ask = AskTool(skill_tools, offered=asks(job), ask=ask_person, disabled=harness.disabled_tools)
    executor = realtime_shell.ShellTools(ask, cwd=str(cwd), env=dict(os.environ), offered=shell_on,
                                         why=(str(shell.get("why") or "") or realtime_shell.NO_SANDBOX) if shell else "",
                                         disabled=harness.disabled_tools, left=time_left,
                                         withhold=[str(n) for n in (shell or {}).get("withhold") or []],
                                         window=answer_window(model, getattr(harness, "context_window_tokens", 0)))
    if executor.offered:
        undumpable()
    max_step = int(job["max_turns"]) if job.get("max_turns") else None
    server_of: dict[str, str] = {}          # the name the model sees -> its server, for the trace
    events = ProviderEvents()
    seen: list[dict] = []                   # every item as it finished, for a turn cut short
    heard: list[bool] = [False]             # whether the model answered this turn's prompt
    streamed: list[bool] = [False]          # whether any of the answer's text was handed on as it came
    attempts: list[int] = [1]               # the turn's tries: its first, and the one retry (again)
    first_error: dict = {}                  # the first try's codes, when the turn was asked again
    user_item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}

    def record() -> list[dict]:
        """The session as it now stands: what was there, then this turn's prompt and every whole item
        it added. The prompt only once the model has answered it: a prompt the model never got
        (a refused mint, a socket that did not open) would be asked twice by a retry."""
        return stored + ([user_item] + whole(seen) if heard[0] or events.answered else [])

    def persist() -> None:
        """The record as the turn goes, so a turn the runner kills keeps what it finished. Best
        effort: the turn's last save, at its end, is the one that reports a failure."""
        try:
            save_items(cwd, sid, record())
        except OSError:
            pass

    class Trace(Listener):
        async def text_delta(self, item: dict, delta: str) -> None:
            if partial and delta:
                streamed[0] = True
                emit({"type": "stream_event", "event": {"type": "content_block_delta",
                                                         "delta": {"type": "text_delta", "text": delta}}})

        async def item_done(self, item: dict) -> None:
            seen.append(item)
            heard[0] = True
            kind = item.get("type")
            if kind == "function_call_output" or (kind == "message" and item.get("status") == "completed"):
                persist()      # before it is shown: what the runner has seen, a later turn replays
            if kind == "message":
                said = _text_of(item)
                if said:
                    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": said}]}})
            elif kind == "function_call":
                name = str(item.get("name") or "")
                try:
                    args = json.loads(item.get("arguments") or "{}")
                except ValueError:
                    args = {"arguments": item.get("arguments")}
                # Claude Code's own name for an MCP tool, so the trace says which server ran it; the built-in
                # ask_user under the name the runner ends the turn at.
                shown = (f"mcp__{server_of[name]}__{name}" if name in server_of
                         else ASK_SHOWN if ask.owns(name) else name)
                emit({"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "id": str(item.get("call_id") or item.get("id") or ""), "name": shown,
                     "input": args if isinstance(args, dict) else {"arguments": args}}]}})
            elif kind == "function_call_output":
                out, is_error = _tool_output(item)
                emit({"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": str(item.get("call_id") or ""), "is_error": is_error,
                     "content": out}]}})

    async def body():
        """The turn up to its result: the tools, the mint, the connection. -> (TurnResult, reason)."""
        nonlocal skills_out
        await executor.open()
        skill_tools.settle()
        ask.settle()
        executor.settle()
        if can_run and not executor.offered:
            skill_tools.without_shell()      # an MCP server's run_command has the name: no scripts run on this turn
        skills_out += skill_tools.not_offered
        for gone in [*executor.unavailable, *ask.unavailable]:
            emit({"type": "system", "subtype": "notice", "tools_unavailable": [gone],
                  "text": f"the {gone['name']} tool was not offered on this reply: {gone['reason']}."})
        if skills_out:         # the same rule as a server that cannot be reached: the turn runs, and it is said
            emit({"type": "system", "subtype": "skills_unavailable", "skills": skills_out})
        server_of.update({name: tool.server for name, tool in executor.tools.items()})
        unreachable = [{"name": k.split(":", 1)[1]} for k, why in executor.left_out.items()
                       if k.startswith("server:") and str(why).startswith("unreachable")]
        if unreachable:        # UHP Harnesses §4.1: an unreachable server does not fail the task, and it is said
            emit({"type": "system", "subtype": "mcp_unavailable", "servers": unreachable})
        offered = {str(f.get("name") or "") for f in executor.functions() if isinstance(f, dict)}
        history, not_offered = replayable(stored, offered)
        note = left_out_note(unreplayable, not_offered)
        if note:
            emit(note)
        # Every skill is listed whole, so a turn whose instructions are longer than its model takes is refused here,
        # before anything is minted or opened, naming both: the provider would drop the set-up whole otherwise.
        instructions = realtime_skills.with_catalog(harness.instructions, skill_tools.skills)
        too_long = realtime_skills.instructions_refusal(instructions, model)
        if too_long:
            return TurnResult(status="failed", error={"code": "invalid_input", "message": too_long}), "invalid_input"

        async def attempt():
            """One try: its own mint and its own connection."""
            if connect is not None:
                conn = connect(model)
            else:
                if str(job.get("provider") or "") == "google" and "provider" not in getattr(Connection, "__dataclass_fields__", {}):
                    # refused before the mint: nothing is minted that this harness could not open
                    return TurnResult(status="failed", error={"code": "provider_unavailable", "message": (
                        "The Realtime Harness installed on this instance does not run Gemini Live models; "
                        "a release that does is needed.")}), "provider"
                try:
                    secret = await asyncio.to_thread(mint_secret, str(job.get("mint_url") or ""),
                                                     str(job.get("api_key") or ""), model,
                                                     provider=str(job.get("provider") or "azure"))
                except MintError as e:
                    return TurnResult(status="failed", error={"code": "provider_unavailable", "message": str(e),
                                                              "retry": e.retry}), "provider"
                conn = connection_for(job, secret, model, Connection)
            with reading_along(textturn, events.see):
                return await run_text_turn(conn, instructions=instructions, executor=Stoppable(executor, stop),
                                           history=history, text=text, listener=Trace(), cancelled=stop,
                                           max_step=max_step), ""

        def again(result) -> bool:
            """Whether the first try is asked once more, on a new mint and a new connection (the Realtime Harness's own
            rule for a typed turn, 0.4.10): it failed for a reason a new connection may not meet (the harness's `retry`:
            the provider could not be reached, or failed on its own side; never a timeout, a stop, a full context or a
            refused request), before anything reached the runner (no item, no streamed text, so no tool ran), and with
            nothing billed. A Realtime Harness before 0.4.10 has no such rule (textturn.failure), and its turn is tried
            once, a failed mint included."""
            err = result.error if isinstance(result.error, dict) else {}
            return (retries(textturn)
                    and result.status == "failed" and bool(err.get("retry")) and attempts[0] == 1 and not stop.is_set()
                    and not seen and not streamed[0] and not result.output
                    and not billed(result.usage) and not billed(events.usage))

        first, reason = await attempt()
        if not again(first):
            return first, reason
        attempts[0] = 2
        # said on the result (attempts, first_attempt_error), never on stderr: the runner reads it with stdout
        first_error.update(first_attempt_error(first.error))
        return await attempt()

    timer = loop.call_later(max(started + cap - margin - time.monotonic(), 0.0), halt, "timeout") if cap else None
    try:
        loop.add_signal_handler(signal.SIGTERM, halt, "cancelled")
        on_term = True
    except (ValueError, RuntimeError, NotImplementedError):       # not the main thread
        on_term = False
    try:
        turn = asyncio.ensure_future(body())
        try:
            halted = asyncio.ensure_future(stop.wait())
            await asyncio.wait({turn, halted}, return_when=asyncio.FIRST_COMPLETED)
            halted.cancel()
            if not turn.done():
                # Stopped. The harness has cancelled the response in flight, and is given a moment
                # to come back with its own account; a provider that does not answer the cancel is
                # cut where it is, and the turn is what it finished, with what the provider counted.
                # Its own deadline leaves it `margin` before the runner's cap; a SIGTERM, the runner's
                # grace (server.py _REMOTE_STOP_GRACE_S).
                wait = STOP_WAIT_S if stopped[:1] != ["timeout"] else min(STOP_WAIT_S, margin / 2)
                await asyncio.wait({turn}, timeout=wait)
            if turn.done():
                result, reason = turn.result()
            else:
                turn.cancel()
                await asyncio.wait({turn}, timeout=0.5)      # its own closing is not waited for
                result, reason = TurnResult(status="cancelled", output=list(seen), usage=events.usage), ""
        finally:
            if timer is not None:
                timer.cancel()

        # The record, a last time. Only whole items are kept, so a connection that later replays
        # them is never handed a call without its answer.
        save_items(cwd, sid, record())

        final = next((_text_of(it) for it in reversed(result.output or seen) if it.get("type") == "message"), "")
        # The model the provider named: the harness's TurnResult.model where it has one (after the
        # pinned commit), else the provider's session.created as read off the socket. When the
        # provider named none, the result names none: the init event carries the model that was asked
        # for, and a result without one reads as "served model unreported", never as that id checked.
        served = str(getattr(result, "model", "") or "") or events.model
        usage = result.usage if result.usage is not None else events.usage
        out = {"type": "result", "session_id": sid, "usage": claude_usage(usage), **({"model": served} if served else {}),
               # the turn's tries (1, or 2 when its first failed before anything reached the runner), and the first
               # one's codes when there were two: never its words
               "attempts": attempts[0], **({"first_attempt_error": dict(first_error)} if first_error else {})}
        if asked:
            # The turn ended on the person's question: whatever the harness says of the stop, the question is the
            # turn's verdict, as the runner's own reading of the trace makes it (server.py _run_turn_proc, _settle).
            out.update(subtype="incomplete", is_error=False, result=final, reason="input_required",
                       input_request=asked[0])
        elif result.status == "completed":
            out.update(subtype="success", is_error=False, result=final)
        elif result.status == "cancelled":
            # Stopped from outside or by its own deadline: neither a failure nor the step budget. The
            # runner's record says which stop it was (cancelled, or timeout for its own cap).
            out.update(subtype="incomplete", is_error=False, result=final, reason=stopped[0] if stopped else "cancelled")
        elif result.status == "incomplete":
            ended = events.incomplete
            if (ended is None and not events.answered
                    and (max_step is None or any(it.get("status") == "incomplete" for it in result.output or []))):
                ended = {}      # the socket was not read: the provider ended the response, for a reason unsaid
            if ended is not None:
                # The provider ended the response itself (a content filter, its output limit): the
                # turn is incomplete for the provider's reason, with what it said before it stopped.
                out.update(subtype="incomplete", is_error=False, result=final,
                           reason=_reason_word(ended.get("reason")) or "incomplete")
            else:
                # The step budget: the runner's max_turns, which the gateway reports as `incomplete`
                # naming the budget.
                out.update(subtype="error_max_turns", is_error=False, result=final, reason="max_steps")
        else:
            err = result.error or {}
            out.update(subtype="error", is_error=True, reason=reason or str(err.get("code") or "provider_error"),
                       result=str(err.get("message") or "The turn failed."))
        emit(out)
        return out
    finally:
        await executor.close()
        # Only now: a SIGTERM that lands while the record is saved and the result said is a stop of a turn already
        # stopping, never the end of the process before it says how the turn ended. The runner sends one the moment
        # it reads an ask_user answer, which is the moment this turn has begun to end itself.
        if on_term:
            loop.remove_signal_handler(signal.SIGTERM)


def run_turn(job: dict, emit=_emit, connect=None, started: float | None = None) -> dict:
    """Run one turn and emit its events; returns the result event. `connect(model) -> Connection`
    is injectable for tests, in place of the mint and the provider's address. `started` is when the
    turn's clock started (time.monotonic()): the process's start for the runner's turn (main), the
    call for anything that runs a turn in a process of its own."""
    return asyncio.run(_run(job, emit, connect, started))


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    raw = argv[0] if len(argv) == 1 else os.environ.pop("HR_DRIVER_JOB", "") if not argv else ""
    if not raw:
        print("usage: realtime_driver.py '<job json>' (or the job in HR_DRIVER_JOB)", file=sys.stderr)
        return 2
    job = json.loads(raw)
    try:
        result = run_turn(job, started=_STARTED)
    except Exception as exc:  # noqa: BLE001 - a crash is a failed turn with its reason, never a silent exit
        _emit({"type": "result", "subtype": "error", "is_error": True,
               "result": f"The turn failed ({type(exc).__name__}).", "reason": "harness_error", "usage": {}})
        return 1
    return 0 if not result.get("is_error") else 1


if __name__ == "__main__":
    sys.exit(main())
