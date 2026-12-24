"""The `ask_user` tool, served to a base over stdio MCP (UHP Tasks §3.2, issue #476; forms, UEP #944).

A harness that needs answers from the person — a choice, a confirmation, a value it must not guess, a
secret it must not invent, a number, or a few of these together as one form — calls this tool. The
tool itself does nothing but say the question was accepted: the runner, which reads every tool result
in the base's stream, ends the turn at the result (`_run_turn_proc`, `_stop == "input_required"`), and
the gateway reports the turn `incomplete` with reason `input_required` and the question as an
`input_request` item. The answer arrives as the next turn's message, on the same conversation, through
the base's own resume.

Nothing waits inside the tool, on purpose: a wait can last days, and a process held open that long
is a sandbox held open that long. The turn ends on the runner's decision, not on the model's
cooperation — a model that goes on working after the call is stopped all the same.

HOW THE RUNNER KNOWS IT WAS THIS TOOL, on every base. Bases name an MCP tool each their own way
(`mcp__harnessrouter__ask_user`, `harnessrouter__ask_user`, `harnessrouter.ask_user`, `mcp_…`), so the
runner does not read the name: each turn that asks gives this server a fresh nonce (`--turn`), and the
tool's result is `{"status": "input_required", "turn": "<nonce>", "request": {…}}`, which nothing but
this server, started for this turn, answers. Some bases never put a tool's OUTPUT in their stream (fx
reports a call's outcome only) or cut it short (8000 characters on several), so the same object is
also written to `--record`, a file the runner reads where the stream cannot show it.

Stdlib only, with no MCP SDK: this runs as the session's own uid inside the sandbox, where the
runner's environment is not the agent's, and the protocol needed here is three methods.

    python3 ask_user_mcp.py [--turn NONCE] [--record PATH] [--name NAME]    # speaks MCP over stdin/stdout
"""
from __future__ import annotations

import contextlib
import errno
import json
import math
import os
import re
import sys
import time

TOOL_NAME = "ask_user"
# The kinds a question can have. A form is not one of them: it is several questions in one request.
KINDS = ("choice", "confirm", "free_text", "secret", "number")
FORM = "form"
# What the model is told about the tool: it has to say when to ask, that related questions go in one
# call, and that the turn ends at the call, or the model asks in prose and goes on guessing.
DESCRIPTION = (
    "Ask the person and stop. Ask BEFORE you start when the request is ambiguous or when a choice "
    "matters to them (which option, which audience, which format, a name or value you must not guess), "
    "before an action that cannot be undone, and for a secret you must never invent or store. Group "
    "everything you need to know into ONE call: either one question (`prompt`, with `options` for a "
    "choice), or a `title` with up to 8 `questions`. Each question may have a short `header`, and "
    "options a `description`; a choice lets the person answer in their own words unless "
    "`allow_other` is false, and `multiple` lets them pick several. Your turn ends the moment you "
    "call it; do nothing after the call. The answers arrive as your next message.")
_QUESTION_PROPERTIES = {
    "kind": {"type": "string", "enum": list(KINDS),
             "description": "choice: pick from `options` (the default when there are options). confirm: "
                            "yes or no, or the two options given. free_text: any text (the default "
                            "without options). secret: a credential, given to you without entering the "
                            "conversation. number: a number, within `min`..`max`."},
    "prompt": {"type": "string", "description": "The question, as the person will read it."},
    "header": {"type": "string", "description": "Optional: a short name for the question "
                                                "(\"Audience\", \"Deadline\")."},
    "description": {"type": "string", "description": "Optional: a helper line shown under the question."},
    "options": {"type": "array", "description": "For choice (and confirm): the alternatives.",
                "items": {"type": "object",
                          "properties": {"label": {"type": "string"},
                                         "description": {"type": "string"},
                                         "id": {"type": "string"}},
                          "required": ["label"]}},
    "multiple": {"type": "boolean", "description": "For choice: the person may pick more than one."},
    "allow_other": {"type": "boolean", "description": "For choice: whether the person may answer in their "
                                                      "own words instead (default true)."},
    "placeholder": {"type": "string", "description": "For free_text, secret and number: an example "
                                                     "answer shown in the empty field."},
    "min": {"type": "number", "description": "For number: the smallest answer."},
    "max": {"type": "number", "description": "For number: the largest answer."},
    "step": {"type": "number", "description": "For number: the step between answers (1 for whole numbers)."},
}
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        **_QUESTION_PROPERTIES,
        "title": {"type": "string", "description": "For several questions at once: a short line above them."},
        "questions": {"type": "array", "description": "Several questions in one call (1 to 8), each with "
                                                       "the fields of a single question.",
                      "items": {"type": "object", "properties": _QUESTION_PROPERTIES,
                                "required": ["prompt"]}},
        "expires_in_seconds": {"type": "integer", "minimum": 1,
                               "description": "Optional: how long the question stands."},
    },
}
# What an autonomous turn's agent is told (contract §4: the harness's owner switched asking off): one line, the same
# on every base. A CLI base reads it in its agent doc (server.py _start_turn); the drivers with the tool built in add
# it to their own instructions (realtime_driver, vimax_driver), so it is said once and worded once.
AUTONOMOUS_LINE = ("Work on your own: do not stop to ask the person anything. When something is unclear, make the "
                   "reasonable choice, go on, and say in your answer what you chose.")
# What an asking turn's agent is told, beside the tool's own description: a base that lists MCP tools only behind a
# search (codex's tool_search) or a model that never reads the description asked in plain text and ended its turn as
# done, so the person's answer had nowhere to go (0.46.0-rc.14, 2026-12-20: codex with gpt-5.5). {tool} is the name the
# base's model sees.
ASKING_LINE = ("When you need the person's answer or choice before you can go on, ask with the {tool} tool: it puts "
               "the question in front of them and ends your turn until they answer. Never ask such a question in "
               "plain text. Do not ask about anything you can find out or reasonably choose yourself.")
# A question's texts (its prompt, title, header, description, placeholder, each option's label, id and description) go
# to the person whole: nothing here cuts them, and the gateway keeps them whole too (gateway/app.py _ir_clean). How
# many options and questions one request may hold is a count the model is told when it asks for more, never a cut.
_MAX_OPTIONS = 32
_MAX_QUESTIONS = 8
_SLUG_MAX = 200                 # an option id this module makes from its label (_slug), when the model gave none
_SLUG = re.compile(r"[^a-z0-9]+")


def _text(value) -> str:
    """A string field as given, stripped and whole; "" when it is not a string."""
    return value.strip() if isinstance(value, str) else ""


def _number(value) -> float | int | None:
    """A finite number (never a bool), or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def _slug(label: str, i: int) -> str:
    """An option id from its label: lowercase, words joined by `-`. A label with nothing to spell an
    id from (Chinese, emoji) is numbered by its place instead."""
    return _SLUG.sub("-", label.lower()).strip("-")[:_SLUG_MAX] or f"option-{i + 1}"


def _options(raw) -> tuple[list[dict] | None, str]:
    """The options a question offers, as {id, label, description?}: a string is its own label, an
    object needs a label, and an option without an id gets one from its label, made distinct. Two
    options that read the same ask nothing, and two the model gave the same id are refused."""
    if raw is None:
        return [], ""
    if not isinstance(raw, list) or len(raw) > _MAX_OPTIONS:
        return None, f"options must be a list of at most {_MAX_OPTIONS}"
    out: list[dict] = []
    explicit: set[str] = set()
    for i, o in enumerate(raw):
        if isinstance(o, str):
            o = {"label": o}
        if not isinstance(o, dict):
            return None, "each option is a label, or an object with a label"
        label = _text(o.get("label"))
        if not label:
            return None, "each option needs a label"
        oid = str(o.get("id") or "").strip() if isinstance(o.get("id"), (str, int)) else ""
        if oid:
            if oid in explicit:
                return None, "option ids must be distinct"
            explicit.add(oid)
        opt = {"id": oid, "label": label}
        desc = _text(o.get("description"))
        if desc:
            opt["description"] = desc
        out.append(opt)
    if len({o["label"].lower() for o in out}) != len(out):
        return None, "options must be distinct"
    taken = set(explicit)
    for i, opt in enumerate(out):
        if opt["id"]:
            continue
        base = _slug(opt["label"], i)
        oid, n = base, 2
        while oid in taken:
            oid, n = f"{base}-{n}", n + 1
        taken.add(oid)
        opt["id"] = oid
    return out, ""


def _question(q: dict, where: str = "") -> tuple[dict | None, str]:
    """One question as the protocol's fields, or why it cannot be asked. `where` names it in a form."""
    at = f"{where}: " if where else ""
    prompt = _text(q.get("prompt")) or _text(q.get("question"))
    if not prompt:
        return None, f"{at}prompt must be a non-empty string"
    options, why = _options(q.get("options"))
    if options is None:
        return None, at + why
    kind = q.get("kind")
    kind = str(kind).strip() if kind not in (None, "") else ("choice" if options else "free_text")
    if kind not in KINDS:
        return None, f"{at}kind must be one of {', '.join(KINDS)}"
    out: dict = {"kind": kind, "prompt": prompt}
    header = _text(q.get("header"))
    if header:
        out["header"] = header
    desc = _text(q.get("description"))
    if desc:
        out["description"] = desc
    if kind == "choice":
        if len(options) < 2:
            return None, f"{at}a choice needs at least two options"
        out["options"] = options
        if q.get("multiple", q.get("multiSelect")) is True:
            out["multiple"] = True
        # The person may answer in their own words unless the model said they may not (contract §3), and
        # the request says so in so many words: the item a client reads is the question as it was before
        # forms too, where no field meant no own words, so a missing field reads as false there and only
        # an explicit true opens the field (the gateway keeps it only when it is exactly true).
        if q.get("allow_other") is not False:
            out["allow_other"] = True
    elif kind == "confirm":
        if len(options) == 1:
            return None, f"{at}a confirm offers both answers, or no options for yes and no"
        out["options"] = options or [{"id": "yes", "label": "Yes"}, {"id": "no", "label": "No"}]
    elif options:
        return None, f"{at}a {kind} question takes no options"
    if kind in ("free_text", "secret", "number"):
        placeholder = _text(q.get("placeholder"))
        if placeholder:
            out["placeholder"] = placeholder
    if kind == "number":
        for key in ("min", "max", "step"):
            if q.get(key) is None:
                continue
            n = _number(q.get(key))
            if n is None:
                return None, f"{at}{key} must be a number"
            out[key] = n
        if "min" in out and "max" in out and out["min"] > out["max"]:
            return None, f"{at}min must not be above max"
        if "step" in out and out["step"] <= 0:
            return None, f"{at}step must be above zero"
    return out, ""


def _summary(questions: list[dict]) -> str:
    """A form's one-line prompt when it has no title: what each question is about, in order."""
    parts = [(q.get("header") or q["prompt"]).split("\n", 1)[0].strip() for q in questions]
    return "; ".join(p for p in parts if p)


def validate_request(inp, now: float | None = None) -> tuple[dict | None, str]:
    """The model's arguments as the protocol's `input_request` fields, or why they cannot be.

    → (request, "") or (None, reason). The request a client reads is the gateway's (it adds the id,
    the type and the status); this is what the runner reports beside the turn's reason, in the shape
    of the contract's §1. The arguments are EITHER one question (`kind`, `prompt` — alias `question` —,
    `options`, …) OR a `title` with `questions` (1 to 8): each question is checked the same way, gets
    the id q1, q2, … in order, and a form of one question is that question. A question with options
    and no kind is a choice, one with neither is free text; a `confirm` with no options gets yes and
    no, and a choice needs at least two. An error goes back to the model as the tool's error, so it
    asks again properly; it does not end the turn.

    A reported request (this function's output) is checked again with check_reported, which reads it
    the way a client does: a choice without `allow_other` takes no own words."""
    if not isinstance(inp, dict):
        return None, "arguments must be an object"
    title = _text(inp.get("title"))
    raw = inp.get("questions")
    if raw is not None or inp.get("kind") == FORM:
        if not isinstance(raw, list) or not 1 <= len(raw) <= _MAX_QUESTIONS:
            return None, f"questions must be a list of 1 to {_MAX_QUESTIONS}"
        questions: list[dict] = []
        for i, q in enumerate(raw):
            if not isinstance(q, dict):
                return None, f"question {i + 1} must be an object"
            if q.get("kind") == FORM or q.get("questions") is not None:
                return None, f"question {i + 1}: a question inside a form cannot be a form"
            one, why = _question(q, f"question {i + 1}")
            if one is None:
                return None, why
            questions.append(one)
        if len(questions) == 1:
            req = questions[0]
        else:
            prompt = title or _text(inp.get("prompt")) or _summary(questions)
            req = {"kind": FORM, "prompt": prompt,
                   "questions": [{"id": f"q{i + 1}", **q} for i, q in enumerate(questions)]}
    else:
        req, why = _question(inp)
        if req is None:
            return None, why
    if title:
        req["title"] = title
    ttl = inp.get("expires_in_seconds")
    if ttl is not None:
        if _number(ttl) is None or ttl < 1:
            return None, "expires_in_seconds must be a positive number"
        req["expires_at"] = int((now if now is not None else time.time()) + ttl)
    return req, ""


def check_reported(req) -> dict | None:
    """A request as validate_request made it, checked again by the same rules (the runner reads it back from a
    tool's result or its record before the gateway does); None when it is not one. On this side a choice
    without `allow_other` takes no own words, as on the item a client reads, and `expires_at` is kept as it
    was reported."""
    if not isinstance(req, dict):
        return None

    def closed(q):
        if isinstance(q, dict) and q.get("kind") == "choice" and "allow_other" not in q:
            return {**q, "allow_other": False}
        return q
    inp = closed({k: v for k, v in req.items() if k != "expires_at"})
    if isinstance(inp.get("questions"), list):
        inp["questions"] = [closed(q) for q in inp["questions"]]
    out, _why = validate_request(inp)
    if out is None:
        return None
    exp = req.get("expires_at")
    if isinstance(exp, int) and not isinstance(exp, bool) and exp > 0:
        out["expires_at"] = exp
    return out


def answer(req: dict, turn: str) -> dict:
    """What the tool says back for a question it accepted: the object the runner ends the turn on
    (server.py `_ask_payload`), with this turn's nonce."""
    return {"status": "input_required", "turn": turn, "request": req}


_RECORD_DIR_MODE, _RECORD_MODE = 0o700, 0o600      # the record's folder and file: their owner's alone
_FOLDER_MODE = 0o700


def _enter(fd: int, folder: str, flags: int) -> int:
    """`folder` of the open folder `fd`, opened, made where there is none."""
    with contextlib.suppress(FileExistsError):
        os.mkdir(folder, _FOLDER_MODE, dir_fd=fd)
    return os.open(folder, flags, dir_fd=fd)


def _record(path: str, body: str) -> None:
    """The accepted question, beside the tool's result, where the runner reads it when the base's
    stream does not carry the result whole. `path` is <workspace>/<state folder>/<record folder>/<name>, the
    last two this server's own. A failure here is not the tool's: the runner says so where the stream
    carries no answer."""
    root, state, folder, name = path.rsplit(os.sep, 3)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fds: list[int] = []
    new = f".{os.urandom(16).hex()}"
    try:
        fds.append(os.open(root or os.sep, flags))
        fds.append(_enter(fds[-1], state, flags))
        try:
            fds.append(_enter(fds[-1], folder, flags))
        except OSError as e:
            if e.errno not in (errno.ENOTDIR, errno.ELOOP):
                raise
            os.unlink(folder, dir_fd=fds[-1])
            fds.append(_enter(fds[-1], folder, flags))
        at = fds[-1]
        os.fchmod(at, _RECORD_DIR_MODE)
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=at),
                       "w", encoding="utf-8") as fh:
            os.fchmod(fh.fileno(), _RECORD_MODE)
            fh.write(body)
        try:
            os.rename(new, name, src_dir_fd=at, dst_dir_fd=at)
        except IsADirectoryError:
            os.rename(name, new + ".d", src_dir_fd=at, dst_dir_fd=at)
            os.rename(new, name, src_dir_fd=at, dst_dir_fd=at)
    except OSError:
        if len(fds) == 3:
            with contextlib.suppress(OSError):
                os.unlink(new, dir_fd=fds[-1])
    finally:
        for fd in fds:
            os.close(fd)


def _send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def _tool_result(text: str, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _args(argv: list[str]) -> tuple[str, str, str]:
    """(--turn, --record, --name) from the command line; "" for one not given."""
    out = {"--turn": "", "--record": "", "--name": ""}
    it = iter(argv)
    for a in it:
        if a in out:
            out[a] = next(it, "")
    return out["--turn"], out["--record"], out["--name"]


def serve(stdin=None, turn: str = "", record: str = "", name: str = "") -> None:
    """One MCP server over newline-delimited JSON-RPC: initialize, tools/list, tools/call. The tool is `ask_user`,
    or `name` for a base that removes a tool of that name (Gemini CLI, server.py _ASK_TOOL_SERVED_AS)."""
    name = name or TOOL_NAME
    for line in (stdin or sys.stdin):
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        mid, method = msg.get("id"), msg.get("method")
        if method == "initialize":
            # The client's own protocol version, as every MCP server in the gateway answers: this server's three
            # methods are the same in each. A fixed 2024-11-05 was refused by fx 0.0.20 ("fx speaks 2025-03-26 and
            # newer"), so the server never loaded there and fx's model never saw ask_user (measured 2026-12-21).
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            _send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": str(params.get("protocolVersion") or "2024-11-05"), "capabilities": {"tools": {}},
                "serverInfo": {"name": "harnessrouter", "version": "1"}}})
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [
                {"name": name, "description": DESCRIPTION, "inputSchema": INPUT_SCHEMA}]}})
        elif method == "tools/call":
            params = msg.get("params") or {}
            if params.get("name") != name:
                _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown tool"}})
                continue
            req, why = validate_request(params.get("arguments"))
            if req is None:
                _send({"jsonrpc": "2.0", "id": mid, "result": _tool_result(f"{name}: {why}", True)})
                continue
            # No prose for the model to interpret: the turn ends here, by the runner's hand. Started
            # without a nonce (by hand, or by an older runner) it says only that.
            body = json.dumps(answer(req, turn) if turn else {"status": "input_required"})
            if turn and record:
                _record(record, body)
            _send({"jsonrpc": "2.0", "id": mid, "result": _tool_result(body)})
        elif mid is not None:        # a request this server does not serve (a notification is ignored)
            _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}})


if __name__ == "__main__":
    _turn, _rec, _name = _args(sys.argv[1:])
    serve(turn=_turn, record=_rec, name=_name)
