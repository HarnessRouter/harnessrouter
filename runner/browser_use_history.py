"""Private, versioned text history for completed Browser Use turns."""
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
_PRIVATE = re.compile(r"hr-relay-|bearer\s+|wss?://|/devtools/browser/|[?&](?:token|key|signature|password)=",
                      re.IGNORECASE)


def _path(cwd, sid):
    if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", sid):
        raise ValueError("Invalid Browser Use session")
    path = Path(cwd).resolve(strict=True) / ".harness" / "browser-use" / (sid + ".json")
    if path.resolve() != path:
        raise ValueError("Linked Browser Use history")
    return path


def _validate(rows):
    # Each row carries only text or one tool interaction. Never restore system instructions,
    # executable objects, provider metadata, images, or a tool outside the browser surface.
    if not isinstance(rows, list) or not rows or len(rows) > 4096:
        raise ValueError("Invalid Browser Use transcript")
    pending = {}
    for row in rows:
        if not isinstance(row, list) or not row or not all(isinstance(x, str) for x in row):
            raise ValueError("Invalid Browser Use entry")
        if any(_PRIVATE.search(x) for x in row):
            raise ValueError("Private data in Browser Use transcript")
        if row[0] in ("user", "assistant") and len(row) == 2 and not pending:
            continue
        if len(row) != 4 or row[1] not in _ACTIONS | {"write_csv"} or not row[2]:
            raise ValueError("Invalid Browser Use tool entry")
        kind, name, cid, value = row
        payload = json.loads(value)
        if not isinstance(payload, dict):
            raise ValueError("Invalid browser tool payload")
        if kind == "call" and cid not in pending:
            if any(type(v) not in (int, str) for v in payload.values()):
                raise ValueError("Invalid browser tool arguments")
            pending[cid] = name
        elif kind == "return" and pending.pop(cid, None) == name:
            if (set(payload) != {"ok", "text"} or type(payload["ok"]) is not bool
                    or not isinstance(payload["text"], str)):
                raise ValueError("Invalid browser tool result")
        else:
            raise ValueError("Unmatched Browser Use tool entry")
        if any(_PRIVATE.search(v) for v in payload.values() if isinstance(v, str)):
            raise ValueError("Private browser tool data")
    if pending or rows[0][0] != "user" or rows[-1][0] != "assistant":
        raise ValueError("Incomplete Browser Use turn")


def save(cwd, sid, rows):
    path = _path(cwd, sid)
    _validate(rows)
    data = json.dumps({"version": 1, "session": sid, "rows": rows}, ensure_ascii=False).encode()
    if len(data) > _LIMIT:
        raise ValueError("Browser Use history too large")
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
    _validate(doc["rows"])
    return doc["rows"]


def _project(messages):
    rows = []
    for message in messages:
        for part in message.parts:
            kind = part.part_kind
            # The next input is a normal user message. Never replay a dangling SDK
            # call or rejected question arguments. Retain the validated question below.
            if kind in ("tool-call", "tool-return") and part.tool_name == "ask_user":
                continue
            if kind in ("user-prompt", "text") and isinstance(part.content, str):
                rows.append(["user" if kind == "user-prompt" else "assistant", part.content])
            elif kind == "tool-call":
                rows.append(["call", part.tool_name, part.tool_call_id, part.args_as_json_str()])
            elif kind == "tool-return" and isinstance(part.content, dict):
                # Retain the observation, never the transport envelope or diagnostic headers.
                text = part.content.get("text")
                if not isinstance(text, str) or type(part.content.get("ok")) is not bool:
                    raise ValueError("Unexpected browser result")
                rows.append(["return", part.tool_name, part.tool_call_id,
                             json.dumps({"ok": part.content["ok"], "text": text})])
            elif kind != "thinking":
                raise ValueError("Unsupported Browser Use history part")
    return rows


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


async def run_turn(agent, prompt, session, model, *, cwd, sid, resume, emit):
    """The gateway closes each turn's browser. Resume only the transcript."""
    from browser_use.agent.loop import run
    from browser_use_input import pending

    if not resume and _path(cwd, sid).exists():
        raise ValueError("Browser Use session already exists")
    previous = load(cwd, sid) if resume else []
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
        save(cwd, sid, previous + current)
    return result, question
