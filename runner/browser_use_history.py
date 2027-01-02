"""Private, versioned text history for Browser Use turns."""
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from browser_use_browser import _ACTIONS

_LIMIT = 4 * 1024 * 1024
NOTICE = "The previous browser closed. Your task history is available, but the browser starts fresh."
_GUIDANCE = "Reopen the page before acting. Previous tabs, element references and page state are gone."
_INTERRUPTED = "The turn did not finish. Verify the page before repeating any action."
_MAX_ROWS = 4096


def _path(cwd, sid):
    if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", sid):
        raise ValueError("Invalid Browser Use session")
    path = Path(cwd).resolve(strict=True) / ".harness" / "browser-use" / (sid + ".json")
    if path.resolve() != path:
        raise ValueError("Linked Browser Use history")
    return path


_OPTIONAL = {
    "browser_click": {"ref", "selector"},
    "browser_type": {"ref", "selector"},
    "browser_snapshot": {"max_elements"},
    "browser_extract_text": {"selector", "max_chars"},
}


def _known_tool(name):
    return name in _ACTIONS | {"write_csv", "write_text", "run_skill"} or bool(
        re.fullmatch(r"mcp__[A-Za-z0-9_-]+__[A-Za-z0-9_-]+", name))


def _valid_args(name, args):
    return isinstance(args, dict) and all(
        type(value) in (int, str)
        or (value is None and key in _OPTIONAL.get(name, ()))
        or (name == "browser_type" and key == "submit" and type(value) is bool)
        for key, value in args.items())


def _validate(rows, *, loading=False):
    # Each row carries only text or one tool interaction. Never restore system instructions,
    # executable objects, provider metadata, images, or a tool outside the browser surface.
    if not isinstance(rows, list) or not rows or (loading and len(rows) > _MAX_ROWS):
        raise ValueError("Invalid Browser Use transcript")
    pending = {}
    for row in rows:
        if not isinstance(row, list) or not row or not all(isinstance(x, str) for x in row):
            raise ValueError("Invalid Browser Use entry")
        if row[0] in ("user", "assistant") and len(row) == 2 and not pending:
            continue
        if len(row) != 4 or not row[2]:
            raise ValueError("Invalid Browser Use tool entry")
        if not _known_tool(row[1]):
            raise ValueError("Invalid Browser Use tool entry")
        kind, name, cid, value = row
        payload = json.loads(value)
        if not isinstance(payload, dict):
            raise ValueError("Invalid browser tool payload")
        if kind == "call" and cid not in pending:
            if not _valid_args(name, payload):
                raise ValueError("Invalid browser tool arguments")
            pending[cid] = name
        elif kind == "return" and pending.pop(cid, None) == name:
            if (set(payload) != {"ok", "text"} or type(payload["ok"]) is not bool
                    or not isinstance(payload["text"], str)):
                raise ValueError("Invalid browser tool result")
        else:
            raise ValueError("Unmatched Browser Use tool entry")
    if pending or rows[0][0] != "user" or rows[-1][0] != "assistant":
        raise ValueError("Incomplete Browser Use turn")


def _redact(rows, private):
    secrets = sorted(set(filter(None, private)), key=len, reverse=True)

    def clean(value):
        if isinstance(value, str):
            for secret in secrets:
                value = value.replace(secret, "[redacted]")
        return value

    for kind, *fields in rows:
        if kind in ("user", "assistant"):
            yield [kind, clean(fields[0])]
        else:
            name, cid, data = fields
            # Decode first so JSON escapes cannot hide a relay token.
            payload = {clean(k): clean(v) for k, v in json.loads(data).items()}
            if kind == "call" and name.startswith("mcp__"):
                payload = {"arguments_json": "{}"}
            if kind == "call" and name == "browser_type" and "text" in payload:
                payload["text"] = "[redacted]"
            yield [kind, name, clean(cid), json.dumps(payload, ensure_ascii=False)]


def _encode(sid, rows):
    return json.dumps({"version": 1, "session": sid, "rows": rows}, ensure_ascii=False).encode()


def _checkpoint(sid, rows):
    # Keep the newest complete turns. A tool call and its result must age out together.
    size = len(_encode(sid, []))
    start = len(rows)
    for i in range(len(rows) - 1, max(-1, len(rows) - _MAX_ROWS - 1), -1):
        size += len(json.dumps(rows[i], ensure_ascii=False).encode()) + (2 if i < len(rows) - 1 else 0)
        if size > _LIMIT:
            break
        if rows[i][0] == "user":
            start = i
    if start < len(rows):
        return _encode(sid, rows[start:])

    # Even a single page can exceed the budget. Preserve the request and final
    # answer (including a pending question) without replaying partial tool output.
    last = next(row for row in reversed(rows) if row[0] == "user")
    limit = 65536
    while limit:
        pair = [[role, text if len(text) <= limit else text[:limit] + " [truncated]"]
                for role, text in (last, rows[-1])]
        pair[1][1] += " [Earlier steps omitted for size.]"
        data = _encode(sid, pair)
        if len(data) <= _LIMIT:
            return data
        limit //= 2
    raise ValueError("Browser Use history budget too small")


def save(cwd, sid, rows, *, private=()):
    path = _path(cwd, sid)
    _validate(rows)
    safe = list(_redact(rows, private))
    _validate(safe)
    data = _checkpoint(sid, safe)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def load(cwd, sid):
    path = _path(cwd, sid)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _LIMIT:
        raise ValueError("Invalid Browser Use history file")
    with path.open("rb") as stream:
        data = stream.read(_LIMIT + 1)
    if len(data) > _LIMIT:
        raise ValueError("Browser Use history too large")
    doc = json.loads(data)
    if (not isinstance(doc, dict) or type(doc.get("version")) is not int
            or doc.get("version") != 1 or doc.get("session") != sid
            or set(doc) != {"version", "session", "rows"}):
        raise ValueError("Invalid Browser Use history header")
    _validate(doc["rows"], loading=True)
    return doc["rows"]


def _project(messages):
    # A retry prompt can replace a return. Only commit pairs with a usable
    # result, preserving the original order of parallel calls and replies.
    rows = []
    pending = {}
    for message in messages:
        for part in message.parts:
            kind = getattr(part, "part_kind", None)
            if kind in ("user-prompt", "text") and isinstance(part.content, str):
                pending.clear()
                rows.append(["user" if kind == "user-prompt" else "assistant", part.content])
                continue
            cid = getattr(part, "tool_call_id", None)
            if not isinstance(cid, str) or not cid:
                continue
            call = pending.pop(cid, None)
            name = getattr(part, "tool_name", None)
            if not isinstance(name, str) or not _known_tool(name):
                continue
            if kind == "tool-call":
                pending[cid] = (len(rows), part)
                rows.append(None)
            elif kind == "tool-return" and call and call[1].tool_name == name:
                result = part.content
                if (not isinstance(result, dict) or type(result.get("ok")) is not bool
                        or not isinstance(result.get("text"), str)):
                    continue
                try:
                    args = json.loads(call[1].args_as_json_str())
                except (ValueError, TypeError, RecursionError):
                    continue
                if not _valid_args(name, args):
                    continue
                rows[call[0]] = ["call", name, cid, json.dumps(args)]
                rows.append(["return", name, cid, json.dumps({"ok": result["ok"], "text": result["text"]})])
    return [row for row in rows if row is not None]


def _restore(rows):
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart

    messages = []
    for kind, *fields in rows:
        if kind == "user":
            messages.append(ModelRequest.user_text_prompt(fields[0]))
        elif kind == "assistant":
            messages.append(ModelResponse(parts=[TextPart(fields[0])]))
        else:
            name, cid, data = fields
            if kind == "call":
                part = ToolCallPart(tool_name=name, args=json.loads(data), tool_call_id=cid)
                cls = ModelResponse
            else:
                part = ToolReturnPart(tool_name=name, content=json.loads(data), tool_call_id=cid)
                cls = ModelRequest
            if messages and isinstance(messages[-1], cls):
                messages[-1].parts.append(part)
            else:
                messages.append(cls(parts=[part]))
    return messages


async def run_turn(agent, prompt, session, model, *, cwd, sid, resume, emit, private=(), on_ready=None):
    """The gateway closes each turn's browser. Resume only the transcript."""
    from browser_use.agent.loop import run
    from browser_use_input import pending

    if not resume and _path(cwd, sid).exists():
        raise ValueError("Browser Use session already exists")
    previous = load(cwd, sid) if resume else []
    # A hard stop may skip cleanup. Replace this marker on successful completion.
    save(cwd, sid, previous + [["user", prompt], ["assistant", _INTERRUPTED]], private=private)
    if on_ready:
        on_ready()
    history = _restore(previous) if resume else None
    if resume:
        emit({"type": "system", "subtype": "notice", "text": NOTICE})
        task = NOTICE + " " + _GUIDANCE + "\n\n" + prompt
    else:
        task = prompt
    prior_count = len(history or [])
    result = await run(agent, task, session, model, message_history=history)
    question = None
    if result.status == "completed" and result.success is not False:
        current = _project(result.messages[prior_count:])
        if not current or current[0] != ["user", task]:
            raise ValueError("Unrecognized Browser Use turn boundary")
        if resume:
            current[0][1] = current[0][1].removeprefix(NOTICE + " " + _GUIDANCE + "\n\n")
        question = pending(result.output)
        if question is not None:
            current.append(["assistant", json.dumps(question, ensure_ascii=False)])
        save(cwd, sid, previous + current, private=private)
    return result, question
