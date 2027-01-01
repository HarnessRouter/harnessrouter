"""The tasks part of the MCP control plane (#916): run tasks on a harness, answer what they ask, read what they made.

The harnesses themselves are mcp_harnesses'. This module is only the tools: their names, what each tells the model, and
how an answer is shaped for it. Every call goes through a `Seam` that answers as the caller's API key does on the REST
route of the same work, so a tool can do what its route can for that key and no more. app.py binds the seam to the
routes.

Two things a tool does that its route does not:
- A task never holds a call open: it runs in the background, and `task_get` waits at most WAIT_MAX_S for its end.
- An answer is cut to what a model can read, and says so.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import re
import time
from typing import Protocol
from urllib.parse import quote, unquote

from mcp_control import CallToolResult, text_result

_log = logging.getLogger(__name__)
# type/subtype and any parameters, in the characters RFC 9110 gives them: it is stored, and sent as a header
_TOKEN = r"[A-Za-z0-9!#$%&'*+.^_`|~-]+"
_MEDIA_TYPE = re.compile(rf'{_TOKEN}/{_TOKEN}(?:[ \t]*;[ \t]*{_TOKEN}=(?:{_TOKEN}|"[ !#-\[\]-~]*"))*')


class Refused(Exception):
    """A route's refusal: `code` is its error code (harness_not_found, input_not_pending, …), `message` its words."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code, self.message = code, message


class BadArgument(Exception):
    """Arguments that do not make a call, said in this module's own words."""


class Seam(Protocol):
    """The task, session and file routes as the caller's API key reaches them. Each answer is the route's own."""

    async def respond(self, body: dict) -> dict:
        """`POST /v1/responses`."""
    async def response(self, rid: str) -> dict:
        """`GET /v1/responses/{rid}`."""
    async def response_cancel(self, rid: str) -> dict:
        """`POST /v1/responses/{rid}/cancel`."""
    async def events(self, sid: str, chunk: int) -> bytes | None:
        """`GET /v1/traces/{sid}/events?chunk=`: one stored piece of the events, None when there is no such piece yet."""
    async def sessions(self, limit: int, cursor: str, harness: str) -> dict:
        """`GET /v1/sessions`."""
    async def session(self, sid: str) -> dict:
        """`GET /v1/sessions/{sid}`."""
    async def turns(self, sid: str, limit: int) -> dict:
        """`GET /v1/sessions/{sid}/turns`."""
    async def session_rename(self, sid: str, title: str) -> dict:
        """`PATCH /v1/sessions/{sid}`."""
    async def session_delete(self, sid: str) -> dict:
        """`DELETE /v1/sessions/{sid}`."""
    async def upload(self, filename: str, data: bytes, media_type: str) -> dict:
        """`POST /v1/files`."""
    async def files(self, sid: str, changed: bool) -> dict:
        """`GET /v1/sessions/{sid}/files`."""
    async def file(self, sid: str, path: str) -> tuple[bytes, str]:
        """`GET /v1/sessions/{sid}/files/{path}`: the bytes and their media type."""


TEXT_CAP = 30_000            # the most text one tool result carries back to the model
FIELD_CAP = 4_000            # the most of one message in a list of turns
EVENT_FIELD_CAP = 1_500      # the most of one string inside an event
EVENT_CHUNKS = 20            # the most stored pieces one task_events call reads
FILE_TEXT = 20_000           # the most of a text file, or of a task's answer, one call shows
BLOB_CAP = 4 * 1024 * 1024   # a larger binary file is fetched over the REST API, not through MCP
WAIT_MAX_S = 30
POLL_S = 1.0
SCHEME = "harnessrouter"
_LIVE = ("queued", "in_progress")
NEUTRAL = "The call could not be completed. Try again in a moment."


def _str(description: str, **more) -> dict:
    return {"type": "string", "minLength": 1, "description": description, **more}


def _obj(required: list[str], **properties) -> dict:
    return {"type": "object", "additionalProperties": False, "properties": properties,
            **({"required": required} if required else {})}


_HID = _str("A harness id, as harness_list answers it.")
_RID = _str("A response id, as task_run answers it.")
_SID = _str("A session id, as task_run or session_list answers it.")
# not blank: a blank one would start a task, and spend, for nothing
_PROMPT = _str("What the agent is asked to do.", pattern=r"\S")
_FILE_IDS = {"type": "array", "items": {"type": "string", "minLength": 1}, "maxItems": 20,
             "description": "Files for the agent, by the ids file_upload answered. They are put in its working directory."}
_EFFORT = {"type": "string", "description": "How much the model thinks, such as low, medium or high."}
_READ = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_WRITE = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}
_REPLACE = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False}
_RUN = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True}
_SPENDS = " A task spends the account's model credit."

_TOOLS: list[tuple[str, dict, str, dict]] = [
    ("task_run", _RUN,
     "Run a task on a harness, in a new session. Answers at once with the response id and the session id, while the "
     "task runs on: follow it with task_get or task_events." + _SPENDS,
     _obj(["harness_id", "prompt"], prompt=_PROMPT, file_ids=_FILE_IDS,
          # a harness, as the harness tools take it: REST also takes the name of a base here
          harness_id={**_HID, "maxLength": 37, "pattern": "^chrn_[0-9a-f]{32}$"},
          model={"type": "string", "description": "Model for this task. Follow-up tasks may inherit it."},
          reasoning_effort=_EFFORT,
          max_step={"type": "integer", "minimum": 1, "description": "The most steps this task may take."},
          timeout_seconds={"type": "integer", "minimum": 1, "description": "The longest this task may run."})),
    ("task_continue", _RUN,
     "Send a follow-up in the same session, after the response named: the agent keeps its conversation and its files. "
     "Answers at once with the new response id. If that response ended on a question, a follow-up passes the question "
     "over; answer it with task_answer instead." + _SPENDS,
     _obj(["response_id", "prompt"], response_id=_RID, prompt=_PROMPT, file_ids=_FILE_IDS)),
    ("task_answer", _RUN,
     "Answer the question a task ended on (task_get shows it as `question`), and the task goes on. The answer is the "
     "user's to give: ask them, don't decide for them. A `secret` question's answer passes through this chat; tell the "
     "user that, and that they can answer it in the HarnessRouter console instead." + _SPENDS,
     _obj(["response_id", "question_id"], response_id=_RID, question_id=_str("The question's id."),
          answer={"type": ["string", "number", "array", "null"], "items": {"type": "string"},
                  "description": "The answer to a single question: an option id for a choice or a confirm (a list of "
                                 "them where several may be picked), else the text or number. null skips it."},
          answers={"type": "object", "description": "For a form: an answer for each question, by the question's id."})),
    ("task_get", _READ,
     "A task's status, and once it ends its answer, the files it made, and any question it ended on. `wait_seconds` "
     "waits for the end and answers as soon as it comes. Of a long answer, only the end is shown: read it from the "
     "start with `offset` 0, and on from each `next_offset`.",
     _obj(["response_id"], response_id=_RID,
          wait_seconds={"type": "integer", "minimum": 0, "maximum": WAIT_MAX_S,
                        "description": "How long to wait for the task to end (default 0)."},
          offset={"type": "integer", "minimum": 0,
                  "description": "Show the answer from this character on, not its end."})),
    ("task_events", _READ,
     "What the agent did, step by step, oldest first, also while the task runs. Covers the whole session. Pass the "
     "answer's `next` back as `cursor` to read on; `more` says whether there is more to read now.",
     _obj(["session_id"], session_id=_SID, cursor={"type": "string", "description": "The `next` of the last answer."})),
    ("task_cancel", {**_REPLACE, "openWorldHint": True},
     "Stop a running task. What it has done so far stays; it cannot be resumed from where it stopped.",
     _obj(["response_id"], response_id=_RID)),
    ("session_list", _READ,
     "List sessions (a task and its follow-ups), newest first.",
     _obj([], harness_id={**_HID, "description": "Only this harness's sessions."},
          limit={"type": "integer", "minimum": 1, "maximum": 50, "description": "How many to list (default 20)."},
          cursor={"type": "string", "description": "The `next` of the last answer."})),
    ("session_get", _READ, "One session: its title, status, harness, model and last response.",
     _obj(["session_id"], session_id=_SID)),
    ("session_turns", _READ,
     "A session's conversation, oldest first: what was asked in each turn and what the agent answered.",
     _obj(["session_id"], session_id=_SID,
          limit={"type": "integer", "minimum": 1, "maximum": 50, "description": "Only the last ones (default 10)."})),
    ("session_rename", {**_WRITE, "idempotentHint": True}, "Give a session another title.",
     _obj(["session_id", "title"], session_id=_SID, title=_str("The new title."))),
    ("session_delete", _REPLACE,
     "Delete a session for good: its conversation, its files and its share link. A task still running in it is "
     "stopped. This cannot be undone: ask the user first.",
     _obj(["session_id"], session_id=_SID)),
    ("file_upload", _WRITE,
     "Upload a small file for a task, and get the id task_run and task_continue take. Give `text` for a text file or "
     "`base64` for any other, up to about 700 KB. A larger one, up to 25 MiB, goes to POST /v1/files.",
     _obj(["filename"], filename=_str("Its name, with its extension."),
          text={"type": "string", "description": "The content of a text file."},
          base64={"type": "string", "description": "The content of any other file, in base64."},
          media_type={"type": "string", "description": "Its media type, such as image/png."})),
    ("session_files", _READ,
     "List the files in a session's working directory, as they were when its last turn ended.",
     _obj(["session_id"], session_id=_SID,
          changed={"type": "boolean", "description": "Only the files the last turn made or changed."},
          under={"type": "string", "description": "Only the files whose path starts with this."})),
    ("session_file_read", _READ,
     "Read a file from a session's working directory. Text comes back here; another file comes back as a link to "
     "read as an MCP resource.",
     _obj(["session_id", "path"], session_id=_SID, path=_str("Its path, as session_files answers it."),
          offset={"type": "integer", "minimum": 0,
                  "description": "Start at this character of a long text, from the last answer's `next_offset`."})),
]


def tools() -> list[dict]:
    """The MCP tools this module lists."""
    return [{"name": n, "description": d, "inputSchema": s, "annotations": dict(a)} for n, a, d, s in _TOOLS]


def resource_templates() -> list[dict]:
    return [{"uriTemplate": SCHEME + "://sessions/{session}/files/{+path}", "name": "Session file",
             "description": "A file in a session's working directory, as session_file_read links it."}]


# ── shaping ──────────────────────────────────────────────────────────────────────────────────────
def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1)


def _cut(text, most: int) -> str:
    s = str(text or "")
    return s if len(s) <= most else f"{s[:most]}… (cut: {len(s) - most} more characters)"


def _cut_all(value, most: int):
    """The same event with every long string in it cut."""
    if isinstance(value, str):
        return _cut(value, most)
    if isinstance(value, list):
        return [_cut_all(v, most) for v in value]
    if isinstance(value, dict):
        return {k: _cut_all(v, most) for k, v in value.items()}
    return value


def _given(d: dict) -> dict:
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


def _fit(rows: list, key: str, rest: dict, *, newest_last: bool = False) -> dict:
    """A listing with as many rows as one result carries, and how many were left out."""
    room, kept = TEXT_CAP - len(_json(rest)) - 200, []
    for row in reversed(rows) if newest_last else rows:
        room -= len(_json(row)) + 40 + 2 * _json(row).count("\n")
        if room < 0 and kept:
            break
        kept.append(row)
    if newest_last:
        kept.reverse()
    left = len(rows) - len(kept)
    return {key: kept, **rest, **({"left_out": left} if left else {})}


def _names(items, *keys: str) -> list[str]:
    out = []
    for it in items or []:
        name = next((str(it[k]) for k in keys if it.get(k)), "") if isinstance(it, dict) else str(it)
        if name:
            out.append(name)
    return out


def _task_view(r: dict, offset: int | None = None) -> dict:
    """A response as a model reads it: where it is, what it said, what it made, and what it asks. Of a long answer it
    has the end, which is where an agent says what it did, or the part that starts at `offset`."""
    status, meta = str(r.get("status") or ""), r.get("metadata") or {}
    out = {"response_id": r.get("id"), "session_id": meta.get("session_id"), "status": status,
           "model": r.get("served_model") or r.get("model")}
    said, files, question = [], [], None
    for item in r.get("output") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "input_request":
            question = {k: v for k, v in item.items() if k not in ("type", "status")}
        for part in (item.get("content") or []) if item.get("type") == "message" else []:
            if not isinstance(part, dict):
                continue
            if part.get("text"):
                said.append(str(part["text"]))
            files += [str(a["filename"]) for a in part.get("annotations") or []
                      if isinstance(a, dict) and a.get("filename")]
    text = "\n\n".join(said)
    start = max(0, len(text) - FILE_TEXT) if offset is None else offset
    end = start + FILE_TEXT
    part = {"answer_characters": len(text), "answer_offset": start,
            **({"next_offset": end} if end < len(text) else {})} if start or end < len(text) else {}
    text = text[start:end]
    error, why = r.get("error"), r.get("incomplete_details")
    out.update(_given({"answer": text, "files": list(dict.fromkeys(files)),
                       "error": _cut(error.get("message"), FIELD_CAP) if isinstance(error, dict) else None,
                       "stopped_because": why.get("reason") if isinstance(why, dict) else None,
                       "passed_over_questions": meta.get("voided_input_requests")}), **part)
    if question and status == "incomplete":
        out["question"] = question
    if status in _LIVE:
        out["note"] = "Still running. Ask again with wait_seconds, or read task_events."
    return out


def _turn_view(t: dict) -> dict:
    return _given({"response_id": t.get("id"), "status": t.get("status"), "asked": _cut(t.get("user"), FIELD_CAP),
                   "attached": _names(t.get("user_files"), "name"), "answer": _cut(t.get("assistant"), FIELD_CAP),
                   "tool_calls": len(t.get("tools") or []) or None,
                   "files": _names(t.get("files"), "path", "filename", "name"), "model": t.get("served_model") or t.get("model"),
                   "error": _cut(t.get("error"), FIELD_CAP), "stopped_because": t.get("incomplete_reason"),
                   "question": t.get("input_request"), "created_at": t.get("created_at"), "elapsed_seconds": t.get("elapsed")})


def _session_view(s: dict) -> dict:
    return _given({"session_id": s.get("session_id"), "title": _cut(s.get("title"), 200),
                   "status": s.get("turn_status") or s.get("status"), "harness_id": s.get("harness_id"),
                   "harness_name": s.get("harness_name"), "model": s.get("model"),
                   "last_response_id": s.get("running_response_id") or s.get("last_response_id"),
                   "finished_at": s.get("finished_at"), "elapsed_seconds": s.get("elapsed"),
                   "branched_from": s.get("branched_from")})


# ── the calls ────────────────────────────────────────────────────────────────────────────────────
def _message(args: dict) -> object:
    ids = args.get("file_ids") or []
    if not ids:
        return args["prompt"]
    return [{"role": "user", "content": [{"type": "input_text", "text": args["prompt"]},
                                         *({"type": "input_file", "file_id": i} for i in ids)]}]


async def _task_run(seam: Seam, a: dict) -> dict:
    return _task_view(await seam.respond({
        "input": _message(a), "background": True, "metadata": {"harness_id": a["harness_id"]},
        **_given({"model": a.get("model"), "max_step": a.get("max_step"), "timeout_seconds": a.get("timeout_seconds"),
                  "reasoning": {"effort": a["reasoning_effort"]} if a.get("reasoning_effort") else None})}))


async def _task_continue(seam: Seam, a: dict) -> dict:
    return _task_view(await seam.respond({"input": _message(a), "background": True, "previous_response_id": a["response_id"]}))


async def _task_answer(seam: Seam, a: dict) -> dict:
    given = {k: a[k] for k in ("answer", "answers") if k in a}
    if len(given) != 1:
        raise BadArgument("give either `answer` or, for a form, `answers`.")
    return _task_view(await seam.respond({
        "input": [{"type": "input_response", "input_request_id": a["question_id"], **given}],
        "background": True, "previous_response_id": a["response_id"]}))


async def _task_get(seam: Seam, a: dict) -> dict:
    until = time.monotonic() + min(int(a.get("wait_seconds") or 0), WAIT_MAX_S)
    while True:
        r = await seam.response(a["response_id"])
        left = until - time.monotonic()
        if str(r.get("status") or "") not in _LIVE or left <= 0:
            return _task_view(r, a.get("offset"))
        await asyncio.sleep(min(POLL_S, left))


async def _task_events(seam: Seam, a: dict) -> dict:
    """The stored pieces are only ever added to, so a place in them (piece, line) is a cursor that stays true."""
    try:
        chunk, line = (int(x) for x in str(a.get("cursor") or "0.0").split("."))
        if chunk < 0 or line < 0:
            raise ValueError
    except ValueError:
        raise BadArgument("`cursor` is the `next` of an earlier answer.") from None
    events, room, more = [], TEXT_CAP - 300, True
    for _ in range(EVENT_CHUNKS):
        raw = await seam.events(a["session_id"], chunk)
        if raw is None:
            more = False
            break
        lines = raw.decode("utf-8", "replace").splitlines()
        while line < len(lines) and room > 0:
            try:
                event = _cut_all(json.loads(lines[line]), EVENT_FIELD_CAP)
            except ValueError:
                line += 1
                continue
            said = json.dumps(event, ensure_ascii=False)
            if len(said) > TEXT_CAP - 1000:       # many short strings: named, not shown, so reading can go on
                event = {"type": event.get("type") if isinstance(event, dict) else None, "left_out": "too long to show"}
                said = json.dumps(event)
            if len(said) > room and events:
                room = 0
                break
            events.append(event)
            room -= len(said) + 8
            line += 1
        if line < len(lines):
            break
        chunk, line = chunk + 1, 0
        if room <= 0:
            break
    return {"events": events, "next": f"{chunk}.{line}", "more": more}


async def _task_cancel(seam: Seam, a: dict) -> dict:
    return _task_view(await seam.response_cancel(a["response_id"]))


async def _session_list(seam: Seam, a: dict) -> dict:
    page = await seam.sessions(a.get("limit") or 20, a.get("cursor") or "", a.get("harness_id") or "")
    return {"sessions": [_session_view(s) for s in page.get("sessions") or []], **_given({"next": page.get("cursor")})}


async def _session_get(seam: Seam, a: dict) -> dict:
    return _session_view(await seam.session(a["session_id"]))


async def _session_turns(seam: Seam, a: dict) -> dict:
    page = await seam.turns(a["session_id"], a.get("limit") or 10)
    return _fit([_turn_view(t) for t in page.get("turns") or []], "turns", {"session_id": a["session_id"]}, newest_last=True)


async def _session_rename(seam: Seam, a: dict) -> dict:
    return {"session_id": a["session_id"], "title": (await seam.session_rename(a["session_id"], a["title"])).get("title")}


async def _session_delete(seam: Seam, a: dict) -> dict:
    await seam.session_delete(a["session_id"])
    return {"session_id": a["session_id"], "deleted": True}


async def _file_upload(seam: Seam, a: dict) -> dict:
    if ("text" in a) == ("base64" in a):
        raise BadArgument("give either `text` or `base64`.")
    if "text" in a:
        data = a["text"].encode("utf-8", "replace")
    else:
        try:
            data = base64.b64decode(a["base64"], validate=True)
        except (binascii.Error, ValueError):
            raise BadArgument("`base64` is not valid base64.") from None
    kind = a.get("media_type") or ("text/plain" if "text" in a else "application/octet-stream")
    if not _MEDIA_TYPE.fullmatch(kind):
        raise BadArgument("`media_type` is a type and a subtype, such as image/png, with any parameters after them.")
    f = await seam.upload(a["filename"], data, kind)
    return {"file_id": f.get("id"), "filename": f.get("filename"), "bytes": f.get("bytes")}


async def _session_files(seam: Seam, a: dict) -> dict:
    page = await seam.files(a["session_id"], bool(a.get("changed")))
    under = a.get("under") or ""
    rows = [{"path": f.get("path"), "bytes": f.get("bytes"), "media_type": f.get("media_type")}
            for f in page.get("files") or [] if str(f.get("path") or "").startswith(under)]
    return _fit(rows, "files", {"session_id": a["session_id"], "total": len(rows)})


def file_uri(sid: str, path: str) -> str:
    return f"{SCHEME}://sessions/{quote(sid, safe='')}/files/{quote(path)}"


def _as_text(data: bytes) -> str | None:
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


async def _session_file_read(seam: Seam, a: dict) -> dict | CallToolResult:
    sid, path = a["session_id"], a["path"]
    data, media = await seam.file(sid, path)
    text = _as_text(data)
    if text is not None:
        start = a.get("offset") or 0
        end = start + FILE_TEXT
        return {"path": path, "media_type": media, "characters": len(text), "text": text[start:end],
                **({"next_offset": end} if end < len(text) else {})}
    if len(data) > BLOB_CAP:
        return {"path": path, "media_type": media, "bytes": len(data),
                "note": f"Too large to read here. Fetch it with GET /v1/sessions/{sid}/files/{quote(path)}."}
    about = {"path": path, "media_type": media, "bytes": len(data), "note": "Not text: read the linked resource."}
    return {"content": [{"type": "text", "text": _json(about)},
                        {"type": "resource_link", "uri": file_uri(sid, path), "name": path.rsplit("/", 1)[-1],
                         "mimeType": media, "size": len(data)}], "isError": False}


async def read_resource(seam: Seam, uri: str) -> dict | None:
    """`resources/read` of a file session_file_read linked, under the key that asks now; None when it is no such file."""
    parts = str(uri).split("/", 5)      # harnessrouter:, "", sessions, <session>, files, <path>
    if len(parts) != 6 or parts[1] or parts[2] != "sessions" or parts[4] != "files" or not parts[3] or not parts[5]:
        return None
    try:
        data, media = await seam.file(unquote(parts[3]), unquote(parts[5]))
    except Refused:
        return None
    if len(data) > BLOB_CAP:
        return None
    text = _as_text(data)
    return {"contents": [{"uri": uri, "mimeType": media,
                          **({"text": text} if text is not None else {"blob": base64.b64encode(data).decode()})}]}


_CALLS = {
    "task_run": _task_run, "task_continue": _task_continue, "task_answer": _task_answer, "task_get": _task_get,
    "task_events": _task_events, "task_cancel": _task_cancel,
    "session_list": _session_list, "session_get": _session_get, "session_turns": _session_turns,
    "session_rename": _session_rename, "session_delete": _session_delete,
    "file_upload": _file_upload, "session_files": _session_files, "session_file_read": _session_file_read,
}


_WHOLE = {n: {k for k, p in s["properties"].items() if p.get("type") == "integer"} for n, _, _, s in _TOOLS}


def check_text(arguments: dict) -> None:
    """Text that is not Unicode (half of a surrogate pair, which JSON can write) is refused by its field's name: nothing
    after this can store or send it."""
    for k, v in arguments.items():
        try:
            json.dumps(v, ensure_ascii=False).encode()
        except UnicodeEncodeError:
            raise BadArgument(f"`{k}` has a character that is not valid Unicode.") from None


def _checked(name: str, arguments: dict) -> dict:
    """The arguments with each whole number as an int: JSON Schema takes 5.0 for an integer, and slicing does not."""
    check_text(arguments)
    whole = _WHOLE[name]
    return {k: int(v) if k in whole else v for k, v in arguments.items()}


async def run(seam: Seam, name: str, arguments: dict) -> CallToolResult:
    """One call of a tool of this module. Its arguments were checked against its inputSchema by the registry."""
    try:
        out = await _CALLS[name](seam, _checked(name, arguments))
        if "content" in out and "isError" in out:
            return out
        return {**text_result(_json(out)), "structuredContent": out}
    except Refused as e:
        return text_result(e.message or "The call was refused.", True)
    except BadArgument as e:
        return text_result(f"The arguments do not make a call: {e}", True)
    except Exception as e:
        # neither the caller nor the log is given its words: they can quote a prompt, an answer or a file
        _log.error("MCP task tool failed tool=%s type=%s", name, type(e).__name__)
        return text_result(NEUTRAL, True)
