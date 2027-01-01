"""One turn of DeepTutor's agent loop over HarnessRouter's round_loop scheduler.

Spawned per turn by server.py (one process per turn, job serialized in HR_DRIVER_JOB). Emits
Claude Code stream-json NDJSON on stdout so the runner's passthrough normaliser consumes it
directly.

DeepTutor (github.com/HKUDS/DeepTutor, Apache-2.0) is imported unmodified. This driver owns:

  1. LOOP SCHEDULING (runner/round_loop.py): DeepTutor's AgentLoopHost is driven directly by
     round_loop.run_round_loop instead of DeepTutor's python_scheduler.py or TypeScript engine.
     Exploration and settlement budgets, max_steps, graceful cancellation (SIGTERM / turn cap)
     and pause/resume all go through run_round_loop. Each incoming user message starts with
     fresh round budgets.

  2. STATE PERSISTENCE (.harness/deeptutor/<sid>/state.json): Full conversation history
     (including assistant tool_calls and tool results), pending ask_user pause context, and
     per-item spaced-repetition SM-2 state live under .harness/deeptutor/ (checkpointed across
     sandbox recycles, never in produced files). All persisted workspace JSON is validated as
     untrusted input on load and written atomically through a random-named O_EXCL|O_NOFOLLOW
     temporary file.

  3. PAUSE / RESUME (UHP Tasks §3.2): DeepTutor's AskUserTool pauses the loop; resolve_pause()
     translates the payload into a validated UHP input_request, saves state (including prior
     tool calls and results), and returns False so run_round_loop exits cleanly and the driver
     emits an incomplete/input_required result. When autonomous=True or input_requests=False,
     ask_user is absent from the turn's registry and AUTONOMOUS_LINE is added.

  4. TIMED SCHEDULING: DeepTutor's background cron service is never started and its `cron` tool is
     unconditionally withheld. Spaced-repetition interval arithmetic
     (deeptutor.services.practice.scheduler.schedule) is exposed via `practice_review` and
     computed next review due dates are surfaced on the turn's result event.

  5. HARD TOOL ENFORCEMENT, SHELL POLICY, SKILLS & MCP: The turn's ToolRegistry holds strictly
     the turn's enabled_tools (no unoffered built-ins or aliases). `exec` runs through
     realtime_shell.run under the runner's shell policy (task sandbox only, off-network, scrubbed
     environment without relay or minted keys). Skills load via realtime_skills; MCP servers
     (Streamable HTTP and stdio) connect via vimax_tools with turn timer/SIGTERM already active,
     report every skipped or colliding tool, and are torn down cleanly before the result event.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import dataclasses
from datetime import datetime, timezone
import http.client
import importlib.util
import json
import logging
import math
import os
import pathlib
import re
import secrets
import shlex
import shutil
import signal
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

# Ensure sibling runner modules (round_loop, ask_user_mcp, realtime_shell, realtime_skills,
# public_web, vimax_skills, vimax_tools) resolve when invoked from the isolated deeptutor-venv Python.
_RUNNER_DIR = str(pathlib.Path(__file__).resolve().parent)
if _RUNNER_DIR not in sys.path:
    sys.path.insert(0, _RUNNER_DIR)

import ask_user_mcp
import public_web
import realtime_shell
import realtime_skills
import round_loop
import vimax_media
import vimax_skills
import vimax_tools

_STARTED = time.monotonic()
STOP_MARGIN_S = 3.0
DEFAULT_EXPLORATION_BUDGET = 10
DEFAULT_SETTLEMENT_BUDGET = 3
DEFAULT_EMPTY_RECOVERY_BUDGET = 2
_SID_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")
_ROLES = ("user", "assistant", "tool")
_RESERVED_DIRS = (".harness", ".deeptutor")
ALWAYS_WITHHELD = frozenset({"cron"})
NOT_SAVED = "This conversation could not be saved in the task's files, so the next message starts without it."
STOPPED_NOTE = "[This turn was stopped before it finished.]"
_KEY_ENV = "HR_DEEPTUTOR_RELAY_KEY"
_BASE_ENV = "HR_DEEPTUTOR_RELAY_BASE"
_EXEC_WITHHOLD = (_KEY_ENV, _BASE_ENV, "HR_DRIVER_JOB", "HR_IMAGE_KEY", "HR_CALIBRATION_TOKEN")
# HR_INPUT_*: a secret the person gave this turn for its commands. HR_ENV_*: where the setup's environment is installed.
_EXEC_KEEPS = ("HR_INPUT_", "HR_ENV_")
_EXEC_LANGUAGES = ("python", "c", "cpp", "shell")
_MAX_SOURCE_CHARS = 256_000

_BASE_TOOLS = (
    "read_file",
    "write_file",
    "edit_file",
    "list_dir",
    "workspace_search",
    "exec",
    "read_memory",
    "write_memory",
    "learning_status",
    "learning_update",
    "question_bank",
    "practice_review",
    "web_fetch",
    "web_search",
)

_PRACTICE_RATINGS = ("again", "hard", "good", "easy")


def _emit(ev: dict) -> None:
    print(json.dumps(ev, default=str), flush=True)


def _emitter(out):
    def emit(ev: dict) -> None:
        print(json.dumps(ev, default=str), file=out, flush=True)
    return emit


def _configure_logging() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, force=True)
    try:
        from loguru import logger as loguru_logger  # type: ignore[import-not-found]
        loguru_logger.remove()
        loguru_logger.add(sys.stderr, level="WARNING")
    except Exception:
        pass


def writable(value):
    """Strip unpaired UTF-16 surrogates so JSON/file writes and HTTP bodies never fail."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {writable(k): writable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [writable(v) for v in value]
    return value


def _write_new_private_file(directory: pathlib.Path, prefix: str, suffix: str, data: bytes) -> pathlib.Path:
    """Create a new random-named file with O_EXCL | O_NOFOLLOW (mode 0600) and write `data`."""
    directory.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    tmp = directory / f"{prefix}{secrets.token_hex(12)}{suffix}"
    fd = os.open(str(tmp), flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return tmp


PICTURES = "pictures"                   # the folder of the task a generated picture, clip or sound is saved in
_MEDIA_ID = re.compile(r"med_[0-9a-f]{16}")
_MEDIA_MAX = 256 * 1024 * 1024          # one made file; a picture is a few MB, a clip up to some hundred
_MEDIA_ENDS = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg", b"RIFF": ".webp", b"GIF8": ".gif", b"ID3": ".mp3"}


def _media_ending(data: bytes) -> str:
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ".wav"
    if data[4:8] == b"ftyp":
        return ".mp4"
    return next((end for head, end in _MEDIA_ENDS.items() if data.startswith(head)), ".mp3" if data[:1] == b"\xff" else ".bin")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a, **_k):
        return None


def _fetch_made(server: dict[str, Any], med: str) -> bytes:
    """One made file from the media server's own file route. The turn's credential goes to that address and nowhere else:
    a redirect is an error here, never followed."""
    req = urllib.request.Request(f"{server['url']}/files/{med}", headers=server["headers"])
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=120) as answer:
            data, size = answer.read(_MEDIA_MAX + 1), str(answer.headers.get("content-length") or "")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"it could not be fetched (HTTP {exc.code})") from None
    except http.client.HTTPException:
        raise RuntimeError("the connection broke while it was fetched") from None
    if len(data) > _MEDIA_MAX:
        raise RuntimeError(f"it is larger than {_MEDIA_MAX // (1024 * 1024)} MB")
    if size.isdigit() and len(data) < int(size):            # read() gives what came, without a word, when the sender stops early
        raise RuntimeError("the connection broke while it was fetched")
    if not data:
        raise RuntimeError("it came back empty")
    return data


def _save_in_task(cwd: pathlib.Path, name: str, data: bytes) -> str:
    """Write a new file into the task's pictures folder and return its path in the task. Neither the folder nor the file
    is ever followed when it is a link, and a name already taken gets a number."""
    with contextlib.suppress(FileExistsError):
        os.mkdir(cwd / PICTURES, 0o755)
    folder = os.open(cwd / PICTURES, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        stem, end = os.path.splitext(name)
        for n in range(1, 1000):
            leaf = f"{stem}{'' if n == 1 else f'-{n}'}{end}"
            try:
                fd = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=folder)
            except FileExistsError:
                continue
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            return f"{PICTURES}/{leaf}"
        raise OSError("the folder holds too many files of that name")
    finally:
        os.close(folder)


class _MediaFiles:
    """What the media tools make, as files of the task. They answer with an id that only their own canvas can show, and
    this base has no canvas: the file is fetched here, saved, and the answer says where it is and how to show it."""

    def __init__(self, cwd: pathlib.Path, fetch):
        self._cwd, self._fetch = cwd, fetch
        self._saved: dict[str, str] = {}            # media id -> its path in the task

    def answer(self, text: str) -> str:
        try:
            doc = json.loads(text)
        except ValueError:
            return text
        if not isinstance(doc, dict):
            return text
        rows = [doc, *(r for r in doc.get("jobs") or [] if isinstance(r, dict))]
        changed = False
        for row in rows:
            med = str(row.get("media_id") or "")
            if row.get("status") != "succeeded" or not _MEDIA_ID.fullmatch(med):
                continue
            if med not in self._saved:
                try:
                    data = self._fetch(med)
                    end = _media_ending(data)
                    kind = {".mp4": "clip", ".mp3": "sound", ".wav": "sound"}.get(end, "picture")
                    self._saved[med] = _save_in_task(self._cwd, kind + end, data)
                except (OSError, RuntimeError) as exc:
                    row["not_saved"] = (f"It was made, but could not be saved in the task's folder: {exc}. The person can't see it: say so in "
                                        "your answer, and don't write as if it were shown.")
                    changed = True
                    continue
            row["saved_as"] = self._saved[med]
            row["show_it"] = f"Put it in your answer where it belongs: ![what it shows]({self._saved[med]})"
            changed = True
        return json.dumps(doc, ensure_ascii=False) if changed else text


# ── persisted per-session state (.harness/deeptutor/<sid>/state.json) ─────────────────────────
def state_path(cwd: pathlib.Path, sid: str) -> pathlib.Path:
    return cwd / ".harness" / "deeptutor" / sid / "state.json"


def _clean_tool_calls(raw: Any) -> list[dict[str, Any]] | None:
    if not isinstance(raw, list) or not raw:
        return None
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for tc in raw:
        if not isinstance(tc, dict):
            return None
        cid = tc.get("id")
        fn = tc.get("function")
        if not isinstance(cid, str) or not cid or cid in seen_ids or not isinstance(fn, dict):
            return None
        name = fn.get("name")
        args = fn.get("arguments")
        if not isinstance(name, str) or not name or not isinstance(args, str):
            return None
        seen_ids.add(cid)
        out.append({
            "id": writable(cid),
            "type": "function",
            "function": {"name": writable(name), "arguments": writable(args)},
        })
    return out


def _clean_messages(raw: Any) -> tuple[list[dict[str, Any]], int]:
    """Validate persisted user/assistant/tool messages with strict tool_call <-> tool pairing."""
    if not isinstance(raw, list):
        return [], 0
    kept: list[dict[str, Any]] = []
    dropped = 0
    pending: set[str] = set()
    group_start: int | None = None

    def flush_incomplete() -> None:
        nonlocal dropped, group_start
        if pending and group_start is not None:
            dropped += len(kept) - group_start
            del kept[group_start:]
        pending.clear()
        group_start = None

    for item in raw:
        if not isinstance(item, dict) or item.get("role") not in _ROLES:
            dropped += 1
            continue
        role = item["role"]
        if role == "tool":
            cid = item.get("tool_call_id")
            content = item.get("content")
            if not pending or not isinstance(cid, str) or cid not in pending or not isinstance(content, str):
                dropped += 1
                continue
            pending.remove(cid)
            msg: dict[str, Any] = {
                "role": "tool",
                "tool_call_id": writable(cid),
                "content": writable(content),
            }
            if isinstance(item.get("name"), str) and item["name"]:
                msg["name"] = writable(item["name"])
            kept.append(msg)
            if not pending:
                group_start = None
            continue

        if pending:
            flush_incomplete()

        if role == "user":
            content = item.get("content")
            if not isinstance(content, str):
                dropped += 1
                continue
            kept.append({"role": "user", "content": writable(content)})
        else:
            raw_tcs = item.get("tool_calls")
            content = item.get("content")
            if raw_tcs is not None and raw_tcs != []:
                tcs = _clean_tool_calls(raw_tcs)
                if tcs is None or (content is not None and not isinstance(content, str)):
                    dropped += 1
                    continue
                group_start = len(kept)
                pending = {tc["id"] for tc in tcs}
                kept.append({
                    "role": "assistant",
                    "content": writable(content) if isinstance(content, str) else "",
                    "tool_calls": tcs,
                })
            else:
                if not isinstance(content, str):
                    dropped += 1
                    continue
                kept.append({"role": "assistant", "content": writable(content)})

    if pending:
        flush_incomplete()
    return kept, dropped


def _extract_turn_messages(
    model_turn: dict[str, Any] | None,
    *,
    fallback_prompt: str,
    trailing_assistant: str | None = None,
) -> list[dict[str, Any]]:
    """Extract portable user/assistant/tool messages from DeepTutor's model_turn."""
    extracted: list[dict[str, Any]] = []
    if isinstance(model_turn, dict) and isinstance(model_turn.get("messages"), list):
        candidates = [
            m for m in model_turn["messages"]
            if isinstance(m, dict) and not m.get("_context_snapshot")
        ]
        extracted, _ = _clean_messages(candidates)
    if not extracted:
        extracted = [{"role": "user", "content": writable(fallback_prompt)}]
    if trailing_assistant is not None:
        text = writable(trailing_assistant)
        last = extracted[-1]
        if last.get("role") == "assistant" and not last.get("tool_calls"):
            if text and not last.get("content"):
                last["content"] = text
        else:
            extracted.append({"role": "assistant", "content": text})
    return extracted


def _clean_reviews(raw: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not k.strip() or not isinstance(v, dict):
            continue
        item: dict[str, Any] = {}
        for f in ("interval_days", "ease", "due_at", "last_review_at"):
            val = v.get(f)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
                if (f == "ease" and val > 0.0) or (f != "ease" and val >= 0.0):
                    item[f] = float(val)
        for f in ("streak", "lapses", "review_count", "version"):
            val = v.get(f)
            if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
                item[f] = val
        if isinstance(v.get("topic"), str):
            item["topic"] = writable(v["topic"])[:200]
        if item:
            out[k.strip()[:120]] = item
    return out


def load_state(cwd: pathlib.Path, sid: str) -> tuple[dict[str, Any], int]:
    empty = {"version": 1, "messages": [], "review_items": {}, "checkpoint": None, "pending_pause": None}
    try:
        raw = json.loads(state_path(cwd, sid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty, 0
    if not isinstance(raw, dict):
        return empty, 1
    msgs, dropped = _clean_messages(raw.get("messages"))
    cp = None
    if isinstance(raw.get("checkpoint"), dict):
        try:
            cp = round_loop.LoopCheckpoint.from_dict(raw["checkpoint"]).to_dict()
        except ValueError:
            cp = None
    pending = raw.get("pending_pause")
    if not (isinstance(pending, dict) and isinstance(pending.get("input_request"), dict)):
        pending = None
    return {
        "version": 1,
        "messages": msgs,
        "review_items": _clean_reviews(raw.get("review_items")),
        "checkpoint": cp,
        "pending_pause": pending,
    }, dropped


def save_state(cwd: pathlib.Path, sid: str, data: dict[str, Any]) -> bool:
    msgs, _ = _clean_messages(data.get("messages"))
    payload = {
        "version": 1,
        "messages": msgs,
        "review_items": _clean_reviews(data.get("review_items")),
        "checkpoint": data.get("checkpoint") if isinstance(data.get("checkpoint"), dict) else None,
        "pending_pause": data.get("pending_pause") if isinstance(data.get("pending_pause"), dict) else None,
    }
    path = state_path(cwd, sid)
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    tmp: pathlib.Path | None = None
    try:
        tmp = _write_new_private_file(path.parent, f".{path.name}.", ".tmp", raw)
        os.replace(tmp, path)
    except OSError:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return False
    return True


# ── ask_user (DeepTutor payload -> UHP Tasks §3.2.1 input_request) ────────────────────────────
def asks(job: dict) -> bool:
    return bool(job.get("input_requests")) and not job.get("autonomous")


def _convert_question(q: dict) -> dict[str, Any]:
    out: dict[str, Any] = {"prompt": str(q.get("prompt") or q.get("question") or "").strip()}
    if q.get("header"):
        out["header"] = str(q["header"]).strip()
    if q.get("placeholder"):
        out["placeholder"] = str(q["placeholder"]).strip()
    raw_opts = q.get("options")
    opts: list[dict[str, str]] = []
    if isinstance(raw_opts, list):
        for o in raw_opts:
            if isinstance(o, str) and o.strip():
                opts.append({"label": o.strip()})
            elif isinstance(o, dict) and str(o.get("label") or "").strip():
                entry = {"label": str(o["label"]).strip()}
                if str(o.get("description") or "").strip():
                    entry["description"] = str(o["description"]).strip()
                opts.append(entry)
    kind = str(q.get("kind") or "").strip()
    if kind and kind != "choice":
        # the kinds DeepTutor's own card doesn't have; whether the question fits its kind is validate_request's to say
        out["kind"] = kind
        if opts:
            out["options"] = opts
        out.update({k: q[k] for k in ("min", "max", "step") if q.get(k) is not None})
    elif len(opts) >= 2 or kind:
        out["kind"] = "choice"
        out["options"] = opts
        if q.get("multi_select") is True or q.get("multiple") is True:
            out["multiple"] = True
        if q.get("allow_free_text") is False or q.get("allow_other") is False:
            out["allow_other"] = False
        else:
            out["allow_other"] = True
    else:
        out["kind"] = "free_text"
    return out


def _uhp_request(payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """DeepTutor's question payload as a UHP §3.2.1 input_request, or why it is none."""
    intro = str(payload.get("intro") or "").strip()
    asked = payload.get("questions")
    converted = [_convert_question(q) for q in asked if isinstance(q, dict)] if isinstance(asked, list) else []
    if not converted:
        return None, "there is no question"
    if len(converted) == 1:
        candidate = dict(converted[0])
        if intro and not candidate.get("description"):
            candidate["description"] = intro
    else:
        candidate = {"questions": converted, **({"title": intro} if intro else {})}
    return ask_user_mcp.validate_request(candidate)


def deeptutor_ask_to_uhp(payload: dict[str, Any] | None) -> dict[str, Any]:
    """The request a paused turn reports. The question tool lets only a valid one through, so the plain question is for
    a pause that came another way."""
    if isinstance(payload, dict):
        req, _why = _uhp_request(payload)
        if req is not None:
            return req
    words = str((payload or {}).get("intro") or "").strip() if isinstance(payload, dict) else ""
    req, _ = ask_user_mcp.validate_request({"kind": "free_text", "prompt": words or "Please provide your input to continue."})
    return req


_PICTURE_ENDS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg")


class _LessonFirst:
    """Holds a question back once in a turn that made pictures the person has not been shown. A model that had drawn for a
    lesson put up the quiz on it and wrote the lesson only after the answers. The bridge decides, as it has the turn's text
    in order; the tool waits for what it decided."""

    LOOK_AT = 5000                                       # files: past that the question goes out as it is
    WAIT_S = 2.0                                         # for the bridge, which reads the same call from the stream

    def __init__(self, cwd: pathlib.Path, since: float):
        self._cwd, self._since, self._held, self._gone = cwd, since, False, False
        self._decided: dict[str, list[str]] = {}

    @staticmethod
    def _key(args: dict) -> str:
        return json.dumps([args.get("read_first"), args.get("questions"), args.get("question")], sort_keys=True, default=str)

    def _made(self) -> list[str]:
        made, seen = [], 0
        for top, dirs, files in os.walk(self._cwd):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__"))
            for name in sorted(files):
                seen += 1
                if seen > self.LOOK_AT:
                    return []
                path = pathlib.Path(top, name)
                try:
                    if name.lower().endswith(_PICTURE_ENDS) and path.lstat().st_mtime >= self._since:
                        made.append(path.relative_to(self._cwd).as_posix())
                except OSError:
                    continue
        return made

    def decide(self, args: dict, said: str) -> list[str]:
        """The pictures to show first, or none: then the question goes out."""
        seen = urllib.parse.unquote(said + "\n" + str(args.get("read_first") or ""))
        made = [] if self._held or self._gone else self._made()
        unseen = [] if any(pathlib.PurePosixPath(p).name in seen for p in made) else made
        self._held = self._held or bool(unseen)
        self._decided[self._key(args)] = unseen
        return unseen

    async def decided(self, args: dict) -> list[str]:
        key = self._key(args)
        until = time.monotonic() + self.WAIT_S
        while key not in self._decided and time.monotonic() < until:
            await asyncio.sleep(0.02)
        if key not in self._decided:
            # the call read another way than the bridge read it: what it held is held, and its words were not said
            key = next((k for k, unseen in self._decided.items() if unseen), key)
        # nothing decided: the question goes out now, and a decision that comes later holds nothing, so its words are said
        self._gone = key not in self._decided
        return self._decided.pop(key, [])


def _names(files: list[str], most: int = 12) -> str:
    return ", ".join(files[:most]) + (f" and {len(files) - most} more" if len(files) > most else "")


def _question_tool(lesson: _LessonFirst | None = None):
    """DeepTutor's own ask_user with this runner's words and its limits.

    DeepTutor's says the tool is for a decision it is blocked on, so a model writes a quiz as text; and it keeps the first
    four questions and eight options and drops the rest unsaid. Here a quiz is a use of it, and more than a request may
    hold is an error the model reads and asks again from (ask_user_mcp.validate_request)."""
    from deeptutor.core.tool_protocol import ToolParameter, ToolResult
    from deeptutor.tools.builtin import AskUserTool
    from deeptutor.tools.prompting import ToolPromptHints

    words = (
        "Put questions in front of the person on a card and wait for the answers. Two uses. Teaching: every question the "
        "learner is to answer (a quiz, a practice question, a check of what they understood) goes here, never into your "
        "text. Deciding: something only the person can say and you cannot find out or reasonably choose; not to ask "
        "whether to go on. A password or key is asked for as a `secret`, a number as a `number`. All questions of one quiz go "
        "in one call."
    )
    listed = (
        f"1 to {ask_user_mcp._MAX_QUESTIONS} questions. Leave `options` out where the person writes the answer. For a choice "
        f"give 2 to {ask_user_mcp._MAX_OPTIONS} different options and set multi_select when several can be right; their own words "
        "are offered beside them. In a quiz an option is a label only: no description, no recommendation and nothing "
        "else on the card that gives the right answer away. For a decision, a description says what picking the option "
        "means, and the one you recommend comes first."
    )
    kinds = {
        "kind": {"type": "string", "enum": list(ask_user_mcp.KINDS),
                 "description": "Leave it out for a choice (with `options`) or written words (without). number: a number, within "
                                "`min` to `max` where given. confirm: yes or no. secret: a password or key; it reaches your "
                                "commands in an environment variable and is not shown in the conversation; don't print it or "
                                "read it back from a file."},
        **{k: {"type": "number", "description": f"For number: {what}."}
           for k, what in (("min", "the smallest answer"), ("max", "the largest answer"), ("step", "the step between answers"))},
    }

    def with_kinds(q):
        items = {**(q.items or {}), "properties": {**(q.items or {}).get("properties", {}), **kinds}}
        return dataclasses.replace(q, description=listed, items=items)

    # With a default the model is still told to fill it in, and a question without it, or with an empty one, goes out.
    # Without one DeepTutor refuses that call.
    first = ToolParameter(name="read_first", type="string", required=True, default="", description=(
        "What the person reads above the questions, shown in the conversation as your own words (Markdown): the whole explanation "
        "they asked for, or what they need to know or see before they can answer. An empty string when you have written it "
        "already in this turn, or they asked for questions alone."))

    class _AskTool(AskUserTool):
        def get_definition(self):
            own = super().get_definition()
            params = [with_kinds(q) if q.name == "questions" else q for q in own.parameters]
            return dataclasses.replace(own, description=words, parameters=[first, *params])

        def get_prompt_hints(self, language: str = "en"):
            return ToolPromptHints(short_description=words)

        async def execute(self, **kwargs: Any) -> ToolResult:
            asked = kwargs.get("questions")
            if asked is None and kwargs.get("question"):
                asked = [{"prompt": kwargs["question"], "options": kwargs.get("options")}]
            if not isinstance(asked, list) or not asked or not all(isinstance(q, dict) for q in asked):
                return ToolResult(content="Error: questions must be a list of questions.", success=False)
            payload = {"intro": str(kwargs.get("intro") or "").strip(), "questions": asked}
            _req, why = _uhp_request(payload)
            if why:
                return ToolResult(content=f"Error: {why}.", success=False)
            if lesson and (unseen := await lesson.decided(kwargs)):
                return ToolResult(success=False, content=(
                    f"Not asked yet: the learner has not seen {_names(unseen)}, which you made in this turn, nor what you have to "
                    "say about it. Call ask_user again with the lesson itself in read_first, each picture in its place as "
                    "![what it shows](its/path). If a file is not for the learner, ask again without it."))
            return ToolResult(content="[waiting for the person's answer]", metadata={"ask_user": payload}, pause_for_user=payload)

    return _AskTool()


def asked_words(req: dict) -> str:
    """Compact transcript line recorded in history when a turn pauses on ask_user."""
    def one(q: dict, lead: str = "") -> str:
        said = lead + str(q.get("prompt") or "")
        if q.get("options"):
            said += "\n" + "\n".join(f"- {o.get('label')} ({o.get('id')})" for o in q["options"])
        return said
    if req.get("kind") == "form":
        parts = [str(req.get("prompt") or "")]
        parts.extend(one(q, f"{q.get('id')}: ") for q in req.get("questions") or [])
        return "\n".join(p for p in parts if p)
    return one(req)


# ── workspace confinement, shell policy, and driver-owned BaseTool wrappers ───────────────────
def _check_reserved_path(cwd: pathlib.Path, path_str: str) -> str | None:
    raw = pathlib.Path(str(path_str or ".")).expanduser()
    candidate = (raw if raw.is_absolute() else cwd / raw).resolve()
    try:
        rel = candidate.relative_to(cwd.resolve())
    except ValueError:
        return f"path is outside the turn workspace: {path_str}"
    if rel.parts and rel.parts[0] in _RESERVED_DIRS:
        return f"access to internal directory '{rel.parts[0]}' is not permitted"
    return None


def _is_reserved_rel(rel_path: str) -> bool:
    """Whether a workspace-relative listing or search path sits under `.harness/` or `.deeptutor/`."""
    norm = rel_path.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm.removeprefix("./")
    norm = norm.lstrip("/")
    parts = pathlib.PurePosixPath(norm).parts
    return bool(parts) and parts[0] in _RESERVED_DIRS


def _iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _exec_env(environ: dict[str, str], withhold=()) -> dict[str, str]:
    """Scrubbed environment for `exec` via realtime_shell: no relay, minted, or secret vars, and of this runner's own
    names only the ones a command has a use for. What is not listed is left out, so a name added later is too. The person's
    answer to a `secret` question is the exception to `withhold`: it was given for the commands, whose output hides it."""
    own = [n for n in environ if n.startswith(("HR_", "DEEPTUTOR_")) and not n.startswith(_EXEC_KEEPS)]
    drop = [*_EXEC_WITHHOLD, *own, *(str(n) for n in (withhold or ()) if n and not str(n).startswith("HR_INPUT_"))]
    return realtime_shell.env_for(environ, drop)


def _without(value: Any, hide: list[str]) -> Any:
    """What is kept of a turn, with every value of `hide` replaced: a secret reaches a file a command wrote, and from there
    the text of a later tool result."""
    if isinstance(value, str):
        for v in hide:
            value = value.replace(v, realtime_shell.HIDDEN)
        return value
    if isinstance(value, list):
        return [_without(v, hide) for v in value]
    if isinstance(value, dict):
        return {k: _without(v, hide) for k, v in value.items()}
    return value


_PAGE_CUT: contextvars.ContextVar[list[bool]] = contextvars.ContextVar("page_cut")
# One page, however slowly it is sent: the library limits each read and the size, not the whole.
PAGE_SECONDS = 60.0


def _web_tools() -> dict[str, Any]:
    """DeepTutor's web_fetch and web_search on fixed settings. Its own read theirs from DEEPTUTOR_HOME, which lies in the
    task's folder, where the task's commands can write."""
    import deeptutor.services.search as search
    import deeptutor.tools.web_fetch as page_reader
    from deeptutor.core.tool_protocol import ToolDefinition, ToolParameter, ToolResult
    from deeptutor.tools.builtin import WebFetchTool, WebSearchTool
    from deeptutor.tools.web_fetch import DEFAULT_MAX_CHARS, MAX_RESPONSE_BYTES as WHOLE_PAGE, fetch_url_as_markdown

    # DuckDuckGo needs no key and no address of its own. Nothing else is tried after it. check() holds these names.
    search.search_fallback_candidates = lambda requested, catalog=None: []
    search._credentials_for = lambda *_a, **_k: ("", "")

    # The library stops at WHOLE_PAGE bytes without saying so. The reader's own count tells the end of a page from that.
    read_whole = page_reader._bounded_read

    async def counted_read(response, limit: int) -> str:
        seen = 0

        class _Counted:
            headers = response.headers

            async def aiter_bytes(self):
                nonlocal seen
                async for chunk in response.aiter_bytes():
                    seen += len(chunk)
                    yield chunk

        text = await read_whole(_Counted(), limit)
        if seen >= limit:
            _PAGE_CUT.get([]).append(True)
        return text

    if not getattr(read_whole, "counts", False):
        counted_read.counts = True
        page_reader._bounded_read = counted_read

    class _WebFetch(WebFetchTool):
        def get_definition(self) -> ToolDefinition:
            own = super().get_definition()
            on = ToolParameter(name="start", type="integer", required=False,
                               description="Where in the page's text to start, to read on in a long page. Default 0.")
            return dataclasses.replace(own, parameters=[*own.parameters, on])

        async def execute(self, **kwargs: Any) -> ToolResult:
            url = str(kwargs.get("url") or "").strip()
            if not url:
                return ToolResult(content="Error: url is required.", success=False)
            top = _int_opt(kwargs.get("max_chars"), minimum=1, default=DEFAULT_MAX_CHARS)
            start = _int_opt(kwargs.get("start"), minimum=0, default=0)
            # public_web decides about every address at the moment of the connection, redirects included.
            cut: list[bool] = []
            _PAGE_CUT.set(cut)
            try:
                async with asyncio.timeout(PAGE_SECONDS):
                    got = await fetch_url_as_markdown(
                        url, max_chars=WHOLE_PAGE, backend="local", client_factory=public_web.client, host_validator=lambda _host: False
                    )
            except TimeoutError:
                return ToolResult(content=f"Error: the page did not finish within {PAGE_SECONDS:g} seconds.", success=False, metadata={"url": url})
            if not got.ok:
                return ToolResult(content=got.error or "Fetch failed.", success=False, metadata={"url": url})
            size = len(got.markdown)
            if start and start >= size:
                return ToolResult(content=f"Error: the page has {size} characters, so there is nothing at {start}.", success=False, metadata={"url": url})
            part, end = got.markdown[start:start + top], min(start + top, size)
            if end < size:
                part += f"\n\n[Characters {start} to {end} of {size}. The page goes on: call web_fetch again with start={end} to read on.]"
            elif cut:
                part += f"\n\n[This is the end of what was fetched, not of the page: it is longer than {WHOLE_PAGE // (1024 * 1024)} MB.]"
            return ToolResult(
                content=part,
                sources=[{"type": "web", "url": got.url, "title": got.title}],
                metadata={"url": got.url, "title": got.title, "char_count": len(part), "truncated": end < size or bool(cut)},
            )

    class _WebSearch(WebSearchTool):
        async def execute(self, **kwargs: Any) -> ToolResult:
            result = await asyncio.to_thread(
                search.web_search, query=str(kwargs.get("query") or ""), provider="duckduckgo", proxy=None
            )
            return ToolResult(
                content=result.get("answer", ""),
                success=not result.get("error_code"),
                sources=[{"type": "web", "url": c.get("url", ""), "title": c.get("title", "")} for c in result.get("citations", [])],
                metadata=result,
            )

    return {"web_fetch": _WebFetch(), "web_search": _WebSearch()}


def _build_local_driver_tools(
    *,
    cwd: pathlib.Path,
    review_items: dict[str, dict[str, Any]],
    turn_reviews: list[dict[str, Any]],
    skills: list[realtime_skills.Skill],
    disabled_tools: set[str],
    can_exec: bool,
    exec_env: dict[str, str],
    left,
    hide: list[str] | tuple = (),
) -> tuple[dict[str, Any], list[str]]:
    """Build local driver-owned BaseTool instances (workspace files, exec, practice_review, skills)."""
    from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
    from deeptutor.services.practice.scheduler import schedule as sm2_schedule
    from deeptutor.tools.file_tools import EditFileTool, ListDirTool, ReadFileTool, WriteFileTool
    from deeptutor.tools.workspace import WorkspaceSearchTool

    tools: dict[str, Any] = {}
    extra_enabled: list[str] = []

    class _ConfinedFileTool(BaseTool):
        def __init__(self, inner: BaseTool, name: str):
            self._inner = inner
            self._name = name

        def get_definition(self) -> ToolDefinition:
            return self._inner.get_definition()

        async def execute(self, **kwargs: Any) -> ToolResult:
            path_arg = str(kwargs.get("path") or "")
            if path_arg:
                err = _check_reserved_path(cwd, path_arg)
                if err:
                    return ToolResult(content=f"Error: {err}", success=False)
            res = await self._inner.execute(**kwargs)
            if self._name == "list_dir" and res.success and isinstance(res.content, str):
                lines = [
                    ln for ln in res.content.splitlines()
                    if not _is_reserved_rel(ln.strip())
                ]
                res = ToolResult(content="\n".join(lines), success=True, metadata=res.metadata)
            elif self._name == "workspace_search" and res.success and isinstance(res.content, str):
                try:
                    page = json.loads(res.content)
                except ValueError:
                    page = None
                if isinstance(page, dict):
                    changed = False
                    for list_key in ("matches", "files", "items", "results"):
                        rows = page.get(list_key)
                        if isinstance(rows, list):
                            filtered = [
                                r for r in rows
                                if not (
                                    isinstance(r, dict)
                                    and _is_reserved_rel(str(r.get("path") or r.get("relative_path") or ""))
                                )
                            ]
                            if len(filtered) != len(rows):
                                page[list_key] = filtered
                                changed = True
                    if changed:
                        res = ToolResult(
                            content=json.dumps(page, ensure_ascii=False, indent=2),
                            success=True,
                            metadata=res.metadata,
                        )
            return res

    for name, cls in (
        ("read_file", ReadFileTool),
        ("write_file", WriteFileTool),
        ("edit_file", EditFileTool),
        ("list_dir", ListDirTool),
        ("workspace_search", WorkspaceSearchTool),
    ):
        tools[name] = _ConfinedFileTool(cls(), name)

    if can_exec:
        vimax_skills.undumpable()
        pace = realtime_shell.Pace()
        exec_tmp_dir = cwd / ".harness" / "deeptutor" / "exec_tmp"

        def _ceiling() -> float:
            rem = left() if left is not None else None
            return realtime_shell.MAX_TIMEOUT_S if rem is None else min(realtime_shell.MAX_TIMEOUT_S, rem)

        class _SafeExecTool(BaseTool):
            def get_definition(self) -> ToolDefinition:
                top = max(1, int(_ceiling()))
                return ToolDefinition(
                    name="exec",
                    description=(
                        "Run source code or a shell command in this task's workspace sandbox (no network, "
                        "no credentials). Put source or shell text in `code`; `language` defaults to "
                        "python and also accepts c, cpp, or shell."
                    ),
                    raw_parameters={
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["code"],
                        "properties": {
                            "code": {
                                "type": "string",
                                "description": "Complete source code, or a shell command when language=shell.",
                            },
                            "language": {
                                "type": "string",
                                "enum": list(_EXEC_LANGUAGES),
                                "default": "python",
                                "description": "Execution language. Omit for Python.",
                            },
                            "stdin": {
                                "type": "string",
                                "description": "Optional stdin text passed to the process.",
                            },
                            "timeout": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": top,
                                "description": f"Timeout in seconds (default 30, max {top}).",
                            },
                        },
                    },
                )

            async def execute(self, **kwargs: Any) -> ToolResult:
                ceiling = _ceiling()
                if ceiling < 1:
                    return ToolResult(content="Error: the turn has no time left to run a command.", success=False)
                code = kwargs.get("code")
                if not isinstance(code, str) or not code.strip():
                    return ToolResult(content="Error: `code` must be a non-empty string.", success=False)
                language = str(kwargs.get("language") or "python").strip().lower()
                if language not in _EXEC_LANGUAGES:
                    return ToolResult(
                        content=f"Error: `language` must be one of {', '.join(_EXEC_LANGUAGES)}.",
                        success=False,
                    )
                max_len = realtime_shell.COMMAND_CHARS if language == "shell" else _MAX_SOURCE_CHARS
                if len(code) > max_len:
                    return ToolResult(
                        content=f"Error: `code` exceeds the {max_len:,}-character limit.",
                        success=False,
                    )
                raw_stdin = kwargs.get("stdin")
                if raw_stdin is not None and not isinstance(raw_stdin, str):
                    return ToolResult(content="Error: `stdin` must be a string.", success=False)
                raw_timeout = kwargs.get("timeout")
                if raw_timeout is None:
                    seconds = min(float(realtime_shell.DEFAULT_TIMEOUT_S), ceiling)
                elif isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)):
                    return ToolResult(content="Error: `timeout` must be a positive number.", success=False)
                else:
                    if not math.isfinite(raw_timeout) or raw_timeout < 1:
                        return ToolResult(content="Error: `timeout` must be at least 1 second.", success=False)
                    seconds = min(float(raw_timeout), ceiling)

                why = pace.take()
                if why:
                    return ToolResult(content=f"Error: {why}", success=False)

                temp_files: list[pathlib.Path] = []
                try:
                    stdin_redirect = ""
                    if raw_stdin:
                        stdin_path = _write_new_private_file(
                            exec_tmp_dir, "stdin_", ".txt", writable(raw_stdin).encode("utf-8")
                        )
                        temp_files.append(stdin_path)
                        stdin_redirect = f" < {shlex.quote(str(stdin_path))}"

                    if language == "shell":
                        command = f"({code}){stdin_redirect}" if stdin_redirect else code
                    elif language == "python":
                        src_path = _write_new_private_file(
                            exec_tmp_dir, "run_", ".py", writable(code).encode("utf-8")
                        )
                        temp_files.append(src_path)
                        py_bin = shutil.which("python3", path=exec_env.get("PATH")) or sys.executable
                        command = f"{shlex.quote(py_bin)} {shlex.quote(str(src_path))}{stdin_redirect}"
                    else:
                        ext = ".c" if language == "c" else ".cpp"
                        compiler = "cc" if language == "c" else "c++"
                        src_path = _write_new_private_file(
                            exec_tmp_dir, "run_", ext, writable(code).encode("utf-8")
                        )
                        bin_path = exec_tmp_dir / f"bin_{secrets.token_hex(12)}"
                        temp_files.extend([src_path, bin_path])
                        command = (
                            f"{compiler} -O2 {shlex.quote(str(src_path))} -o {shlex.quote(str(bin_path))} "
                            f"&& {shlex.quote(str(bin_path))}{stdin_redirect}"
                        )

                    stop = threading.Event()
                    try:
                        result = await asyncio.to_thread(
                            realtime_shell.run,
                            command,
                            cwd=str(cwd),
                            env=exec_env,
                            timeout_s=seconds,
                            stop=stop,
                            hide=hide,
                        )
                    except asyncio.CancelledError:
                        stop.set()
                        raise
                    except OSError as exc:
                        return ToolResult(
                            content=f"Error: the command could not be started ({type(exc).__name__})",
                            success=False,
                        )
                    ok = (
                        result.get("exit_code") == 0
                        and not result.get("timed_out")
                        and not result.get("stopped")
                    )
                    return ToolResult(content=realtime_shell.text(result, seconds), success=ok)
                finally:
                    for p in temp_files:
                        try:
                            p.unlink(missing_ok=True)
                        except OSError:
                            pass

        tools["exec"] = _SafeExecTool()

    tools.update(_web_tools())

    class _PracticeReviewTool(BaseTool):
        def get_definition(self) -> ToolDefinition:
            return ToolDefinition(
                name="practice_review",
                description=(
                    "Record a learner's spaced-repetition recall rating for a study item or quiz question "
                    "using DeepTutor's SM-2 scheduler and compute the next review due date."
                ),
                parameters=[
                    ToolParameter(name="item_id", type="string", description="Stable identifier for the concept or question."),
                    ToolParameter(
                        name="rating",
                        type="string",
                        description="Learner recall quality.",
                        enum=list(_PRACTICE_RATINGS),
                    ),
                    ToolParameter(
                        name="topic",
                        type="string",
                        description="Optional short topic or prompt label for the item.",
                        required=False,
                    ),
                ],
            )

        async def execute(self, **kwargs: Any) -> ToolResult:
            item_id = str(kwargs.get("item_id") or "").strip()[:120]
            rating = str(kwargs.get("rating") or "").strip().lower()
            topic = str(kwargs.get("topic") or "").strip()[:200]
            if not item_id:
                return ToolResult(content="Error: item_id must be non-empty.", success=False)
            if rating not in _PRACTICE_RATINGS:
                return ToolResult(
                    content=f"Error: rating must be one of {', '.join(_PRACTICE_RATINGS)}.",
                    success=False,
                )
            prev = dict(review_items.get(item_id) or {})
            now = time.time()
            nxt = sm2_schedule(prev, rating, now)  # type: ignore[arg-type]
            if topic:
                nxt["topic"] = topic
            elif prev.get("topic"):
                nxt["topic"] = prev["topic"]
            review_items[item_id] = nxt
            record = {
                "item_id": item_id,
                "topic": nxt.get("topic", ""),
                "rating": rating,
                "due_at": nxt["due_at"],
                "due_at_iso": _iso_utc(nxt["due_at"]),
                "interval_days": nxt["interval_days"],
                "ease": nxt["ease"],
                "streak": nxt["streak"],
                "lapses": nxt["lapses"],
                "review_count": nxt["review_count"],
            }
            turn_reviews.append(record)
            return ToolResult(content=json.dumps(record, ensure_ascii=False), success=True, metadata=record)

    tools["practice_review"] = _PracticeReviewTool()

    if skills:
        from types import SimpleNamespace

        skill_exec = realtime_skills.SkillTools(
            SimpleNamespace(tools={}),
            skills,
            disabled=list(disabled_tools),
            shell=can_exec,
        )
        skill_exec.settle()
        for fn in skill_exec.own_functions():
            fn_name = fn["name"]
            fn_desc = fn["description"]
            fn_params = fn["parameters"]

            def _make_skill_tool(sname: str, sdesc: str, sparams: dict) -> BaseTool:
                class _SkillTool(BaseTool):
                    def get_definition(self) -> ToolDefinition:
                        return ToolDefinition(name=sname, description=sdesc, raw_parameters=sparams)

                    async def execute(self, **kwargs: Any) -> ToolResult:
                        clean = {
                            k: v for k, v in kwargs.items()
                            if not k.startswith("_") and k != "event_sink" and not callable(v)
                        }
                        res = await skill_exec.call(sname, clean)
                        if "error" in res:
                            return ToolResult(content=str(res.get("detail") or res["error"]), success=False)
                        out_text = str(res.get("output") or "").replace("`run_command`", "`exec` (with language=\"shell\")")
                        return ToolResult(content=out_text, success=True)
                return _SkillTool()

            tools[fn_name] = _make_skill_tool(fn_name, fn_desc, fn_params)
            extra_enabled.append(fn_name)

    return tools, extra_enabled


async def _connect_mcp_servers(
    *,
    cwd: pathlib.Path,
    mcp_servers_cfg: list[dict[str, Any]],
    disabled_tools: set[str],
    taken_names: set[str],
    cancel_event: asyncio.Event,
    left,
    post=None,
) -> tuple[dict[str, Any], list[str], list[dict[str, str]]]:
    """Connect Streamable HTTP and stdio MCP servers while honoring cancel_event and turn cap."""
    from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolResult

    tools: dict[str, Any] = {}
    extra_enabled: list[str] = []
    unavailable: list[dict[str, str]] = []
    mcp_added = 0
    stdio_guarded = False

    async def _run_cancelable(fn, *args):
        task = asyncio.create_task(asyncio.to_thread(fn, *args))
        waiter = asyncio.create_task(cancel_event.wait())
        done, _ = await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        waiter.cancel()
        if cancel_event.is_set() and task not in done:
            return None, True
        return await task, False

    for i, entry in enumerate(mcp_servers_cfg or []):
        if cancel_event.is_set():
            break
        if not isinstance(entry, dict) or entry.get("enabled", True) is False:
            continue
        name = vimax_tools.server_name(entry, i)
        url = str(entry.get("url") or "").strip()
        cmd = str(entry.get("command") or "").strip() if isinstance(entry.get("command"), str) else ""
        if not url:
            args = entry.get("args") if entry.get("args") is not None else []
            if not cmd:
                unavailable.append({"name": name, "reason": "it has neither an address nor a command"})
                continue
            if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
                unavailable.append({"name": name, "reason": "its command's arguments are not a list of words"})
                continue
            if not stdio_guarded:
                vimax_tools._undumpable()
                stdio_guarded = True
            client = vimax_tools.StdioServer(
                name,
                [cmd, *args],
                vimax_tools.stdio_env(os.environ, entry.get("env")),
                str(cwd),
            )
        elif vimax_tools._is_sse(entry, url):
            unavailable.append({
                "name": name,
                "reason": "it is connected over SSE, which is not supported here; "
                          "connect it at its Streamable HTTP address instead",
            })
            continue
        else:
            headers = entry.get("headers") if isinstance(entry.get("headers"), dict) else None
            client = (
                vimax_tools.McpServer(name, url, headers=headers, post=post)
                if post is not None
                else vimax_tools.McpServer(name, url, headers=headers)
            )

        try:
            rem = left() if left is not None else None
            t_limit = vimax_tools.LIST_TIMEOUT_S if rem is None else max(0.05, min(vimax_tools.LIST_TIMEOUT_S, rem))
            _, cancelled = await _run_cancelable(client.start, t_limit)
            if cancelled:
                if isinstance(client, vimax_tools.StdioServer):
                    client.close()
                break
            rem = left() if left is not None else None
            t_limit = vimax_tools.LIST_TIMEOUT_S if rem is None else max(0.05, min(vimax_tools.LIST_TIMEOUT_S, rem))
            remote_tools, cancelled = await _run_cancelable(client.tools, t_limit)
            if cancelled:
                if isinstance(client, vimax_tools.StdioServer):
                    client.close()
                break
        except Exception as exc:
            if isinstance(client, vimax_tools.StdioServer):
                client.close()
            reason = str(exc) if isinstance(exc, vimax_tools.McpStartError) else f"it did not answer ({vimax_tools._why(exc)})"
            unavailable.append({"name": name, "reason": reason})
            continue

        made = None
        if url and vimax_media.is_media_server(entry) and (at := vimax_media.find_server([entry])):
            made = _MediaFiles(cwd, lambda med, at=at: _fetch_made(at, med))
        server_disabled = {str(t) for t in (entry.get("disabled_tools") or entry.get("disabledTools") or [])}
        left_out: list[str] = []
        for rt in remote_tools or []:
            raw_tool_name = str(rt.get("name") or "")
            if not raw_tool_name or raw_tool_name in server_disabled:
                continue
            shown = f"mcp__{name}__{raw_tool_name}"
            if shown in server_disabled or shown in disabled_tools:
                continue
            if (
                not vimax_tools._FUNCTION_RE.fullmatch(shown)
                or shown in tools
                or shown in taken_names
                or mcp_added >= vimax_tools.MAX_TOOLS
            ):
                left_out.append(raw_tool_name)
                continue
            schema = rt.get("inputSchema")
            if not isinstance(schema, dict):
                schema = {"type": "object", "properties": {}}
            else:
                schema = {"type": "object", "properties": {}, **schema}
            desc = str(rt.get("description") or raw_tool_name)[:1024]

            def _make_mcp_tool(c, tname: str, fqname: str, tdesc: str, tschema: dict, files: _MediaFiles | None) -> BaseTool:
                class _McpProxyTool(BaseTool):
                    def get_definition(self) -> ToolDefinition:
                        return ToolDefinition(name=fqname, description=tdesc, raw_parameters=tschema)

                    async def execute(self, **kwargs: Any) -> ToolResult:
                        clean_args = {
                            k: v for k, v in kwargs.items()
                            if not k.startswith("_") and k != "event_sink" and not callable(v)
                        }
                        try:
                            ok, text = await asyncio.to_thread(c.call, tname, clean_args)
                        except Exception as exc:
                            return ToolResult(content=f"{c.name} did not answer {tname} ({vimax_tools._why(exc)}).", success=False)
                        if ok and files is not None:
                            text = await asyncio.to_thread(files.answer, text)
                        return ToolResult(content=text, success=ok)
                return _McpProxyTool()

            tools[shown] = _make_mcp_tool(client, raw_tool_name, shown, desc, schema, made)
            extra_enabled.append(shown)
            mcp_added += 1

        if left_out:
            unavailable.append({
                "name": name,
                "reason": (
                    f"{len(left_out)} of its tools could not be offered "
                    f"({', '.join(left_out[:5])}{', …' if len(left_out) > 5 else ''})"
                ),
            })

    return tools, extra_enabled, unavailable


def _collect_db_due_reviews(dt_home: pathlib.Path, since_ts: float) -> list[dict[str, Any]]:
    """Read any practice_review_state rows created or updated in DeepTutor's notebook DB this turn."""
    db_path = dt_home / "data" / "user" / "workspace" / "notebook" / "notebook.db"
    if not db_path.is_file():
        return []
    out: list[dict[str, Any]] = []
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        try:
            has_tbl = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='practice_review_state'"
            ).fetchone()
            if not has_tbl:
                return []
            rows = conn.execute(
                "SELECT entry_id, due_at, interval_days, ease, streak, lapses, review_count, last_review_at, first_wrong_at "
                "FROM practice_review_state "
                "WHERE COALESCE(last_review_at, first_wrong_at, 0) >= ? ORDER BY due_at ASC LIMIT 50",
                (since_ts - 1.0,),
            ).fetchall()
            for r in rows:
                due_at = float(r["due_at"])
                out.append({
                    "item_id": f"question_bank:{r['entry_id']}",
                    "topic": "",
                    "rating": "again" if (r["review_count"] or 0) == 0 else "reviewed",
                    "due_at": due_at,
                    "due_at_iso": _iso_utc(due_at),
                    "interval_days": float(r["interval_days"]),
                    "ease": float(r["ease"]),
                    "streak": int(r["streak"]),
                    "lapses": int(r["lapses"]),
                    "review_count": int(r["review_count"]),
                })
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    return out


# ── StreamBus -> Claude stream-json NDJSON bridge ─────────────────────────────────────────────
class _StreamBridge:
    """Subscribe to DeepTutor's StreamBus and emit well-formed Claude stream-json NDJSON events."""

    def __init__(self, emit, *, ask_enabled: bool, lesson: _LessonFirst | None = None):
        self._emit = emit
        self._lesson = lesson
        self._ask_enabled = ask_enabled
        self._text_buf: list[str] = []
        self._think_buf: list[str] = []
        self._open_calls: list[tuple[str, str]] = []  # (tool_use_id, shown_name)
        self._failed_calls: set[str] = set()
        self._new_paragraph = False  # a tool ran or a stage ended since the last text
        self.all_text: list[str] = []

    def _flush_thinking(self) -> None:
        if not self._think_buf:
            return
        chunk = writable("".join(self._think_buf))
        self._think_buf.clear()
        if chunk.strip():
            self._emit({"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": chunk}]}})

    def _flush_text(self) -> None:
        if not self._text_buf:
            return
        chunk = writable("".join(self._text_buf))
        self._text_buf.clear()
        if chunk:
            if self._new_paragraph and chunk.strip():
                # Clients join the pieces as they are, so "the answer." and "Now the next part" became one line.
                before = "".join(self.all_text)
                breaks = len(before) - len(before.rstrip("\n")) + len(chunk) - len(chunk.lstrip("\n"))
                chunk = "\n" * max(0, 2 - breaks) + chunk if before.strip() else chunk
                self._new_paragraph = False
            self.all_text.append(chunk)
            self._emit({"type": "assistant", "message": {"content": [{"type": "text", "text": chunk}]}})

    def flush(self) -> None:
        self._flush_thinking()
        self._flush_text()

    def _say_first(self, words: Any) -> None:
        """What a question tells the person to read first, as text above its card. After a look into its memory a model calls
        the question tool with no text of its own, and the person got a question without the explanation they asked for."""
        words = str(words or "").strip()
        if words and words not in "\n".join(self.all_text):
            self._new_paragraph = True
            self._text_buf.append(words)
            self._flush_text()

    def close_open_calls(self, reason: str = "cancelled") -> None:
        self.flush()
        while self._open_calls:
            cid, _ = self._open_calls.pop(0)
            self._emit({
                "type": "user",
                "message": {"content": [{"type": "tool_result", "tool_use_id": cid, "is_error": True, "content": reason}]},
            })

    async def consume(self, stream) -> None:
        from deeptutor.core.stream import StreamEventType

        async for ev in stream.subscribe():
            kind = ev.type
            if kind == StreamEventType.THINKING:
                if ev.content:
                    self._think_buf.append(str(ev.content))
            elif kind == StreamEventType.CONTENT:
                self._flush_thinking()
                if ev.content:
                    self._text_buf.append(str(ev.content))
            elif kind == StreamEventType.TOOL_CALL:
                self.flush()
                self._new_paragraph = True
                raw_name = str(ev.content or "")
                shown_name = vimax_tools.ASK_SHOWN if (self._ask_enabled and raw_name == "ask_user") else raw_name
                meta = ev.metadata if isinstance(ev.metadata, dict) else {}
                args = meta.get("args")
                if self._ask_enabled and raw_name == "ask_user" and isinstance(args, dict):
                    if not (self._lesson and self._lesson.decide(args, "\n".join(self.all_text))):
                        self._say_first(args.get("read_first"))
                cid = str(meta.get("tool_call_id") or meta.get("call_id") or f"call_{uuid.uuid4().hex[:12]}")
                self._open_calls.append((cid, shown_name))
                shown_input = (
                    deeptutor_ask_to_uhp(args)
                    if (self._ask_enabled and raw_name == "ask_user" and isinstance(args, dict))
                    else (writable(args) if isinstance(args, dict) else {"arguments": writable(args)})
                )
                self._emit({
                    "type": "assistant",
                    "message": {
                        "content": [{
                            "type": "tool_use",
                            "id": cid,
                            "name": shown_name,
                            "input": shown_input,
                        }]
                    },
                })
            elif kind == StreamEventType.PROGRESS:
                meta = ev.metadata if isinstance(ev.metadata, dict) else {}
                if meta.get("trace_kind") == "call_status" and meta.get("call_state") == "error":
                    for key in ("tool_call_id", "call_id"):
                        val = str(meta.get(key) or "")
                        if val:
                            self._failed_calls.add(val)
                elif meta.get("trace_kind") == "warning":
                    note = writable(str(ev.content or "")).strip()
                    if note:
                        self.flush()
                        self._emit({"type": "system", "subtype": "notice", "text": note})
            elif kind == StreamEventType.ERROR:
                note = writable(str(ev.content or "")).strip()
                if note:
                    self.flush()
                    self._emit({"type": "system", "subtype": "notice", "text": note})
            elif kind == StreamEventType.TOOL_RESULT:
                self.flush()
                self._new_paragraph = True
                meta = ev.metadata if isinstance(ev.metadata, dict) else {}
                raw_name = str(meta.get("tool") or "")
                shown_name = vimax_tools.ASK_SHOWN if (self._ask_enabled and raw_name == "ask_user") else raw_name
                cid = str(meta.get("tool_call_id") or "")
                if not cid and self._open_calls:
                    idx = next((i for i, (_, n) in enumerate(self._open_calls) if n == shown_name), 0)
                    cid, _ = self._open_calls.pop(idx)
                elif cid:
                    self._open_calls = [(c, n) for c, n in self._open_calls if c != cid]
                else:
                    cid = f"call_{uuid.uuid4().hex[:12]}"
                call_id = str(meta.get("call_id") or "")
                tmeta = meta.get("tool_metadata") if isinstance(meta.get("tool_metadata"), dict) else {}
                is_err = (
                    (cid in self._failed_calls)
                    or (bool(call_id) and call_id in self._failed_calls)
                    or (meta.get("success") is False)
                    or bool(
                        meta.get("is_error")
                        or meta.get("status") == "error"
                        or meta.get("truncated")
                        or tmeta.get("error")
                    )
                )
                self._failed_calls.discard(cid)
                if call_id:
                    self._failed_calls.discard(call_id)
                self._emit({
                    "type": "user",
                    "message": {
                        "content": [{
                            "type": "tool_result",
                            "tool_use_id": cid,
                            "is_error": is_err,
                            "content": writable(str(ev.content or "")),
                        }]
                    },
                })
            elif kind == StreamEventType.STAGE_END:
                self.flush()
                self._new_paragraph = True
        self.flush()


# ── DeepTutor pipeline & AgentLoop bound to runner/round_loop.py ──────────────────────────────
def _int_opt(value: Any, *, minimum: int, default: int) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= minimum else default


def _cap(job: dict) -> float | None:
    try:
        cap = float(job.get("timeout_seconds") or 0)
    except (TypeError, ValueError):
        return None
    return cap if cap > 0 else None


def _compose_instructions(
    job: dict,
    skills: list[realtime_skills.Skill],
    ask_enabled: bool,
    *,
    has_exec: bool,
) -> str:
    parts: list[str] = []
    doc = str(job.get("agent_doc") or "").strip()
    if doc:
        parts.append(doc)
    if skills:
        parts.append(realtime_skills.catalog(skills))
    if job.get("autonomous"):
        parts.append(ask_user_mcp.AUTONOMOUS_LINE)
    elif ask_enabled:
        parts.append(ask_user_mcp.ASKING_LINE.format(tool="ask_user"))
    file_tools_note = (
        "read_file, write_file, edit_file, list_dir, workspace_search, and exec"
        if has_exec
        else "read_file, write_file, edit_file, list_dir, and workspace_search"
    )
    parts.append(
        f"Workspace files live directly in the current working directory. Use {file_tools_note} "
        "to inspect or produce files requested by the user."
    )
    if ask_enabled and not job.get("autonomous"):
        parts.append(QUIZ_HERE)               # last: a harness's own instructions often set the form of a reply, and a quiz followed them
    return "\n\n".join(p for p in parts if p)


async def _run(job: dict, emit, client=None, started: float | None = None, post=None) -> dict:
    def emit_last(ev: dict) -> None:
        if isinstance(ev, dict) and ev.get("type") == "result":
            vimax_tools.close_stdio()
        emit(ev)

    try:
        return await _turn(job, emit_last, client=client, started=started, post=post)
    finally:
        vimax_tools.close_stdio()


async def _turn(job: dict, emit, client=None, started: float | None = None, post=None) -> dict:
    cwd = pathlib.Path(str(job.get("cwd") or ".")).resolve()
    os.chdir(cwd)
    asked_sid = str(job.get("resume_session_id") or "")
    sid = asked_sid if _SID_RE.fullmatch(asked_sid) else uuid.uuid4().hex
    model = str(job.get("model") or "")
    prompt = writable(str(job.get("prompt") or ""))
    emit({"type": "system", "subtype": "init", "session_id": sid, "model": model})

    # Install turn wall-clock timer and SIGTERM handler BEFORE MCP servers start so a slow or
    # hanging MCP server startup still honors timeout and cancellation cleanly.
    started_at = _STARTED if started is None else started
    cap = _cap(job)
    margin = min(STOP_MARGIN_S, cap / 4) if cap else STOP_MARGIN_S
    deadline = (started_at + cap - margin) if cap else None

    def left() -> float | None:
        return None if deadline is None else max(deadline - time.monotonic(), 0.0)

    cancel_event = asyncio.Event()
    halt_reason: list[str] = []

    def halt(why: str) -> None:
        if not halt_reason:
            halt_reason.append(why)
        cancel_event.set()

    aio = asyncio.get_running_loop()
    timer = aio.call_later(max(deadline - time.monotonic(), 0.0), halt, "timeout") if deadline is not None else None
    try:
        aio.add_signal_handler(signal.SIGTERM, halt, "cancelled")
        on_term = True
    except (ValueError, RuntimeError, NotImplementedError):
        on_term = False

    try:
        # Scope all DeepTutor runtime storage under .harness/deeptutor/home before importing
        # DeepTutor singletons so memory, learning journal, and question bank persist across
        # sandbox recycles.
        dt_home = cwd / ".harness" / "deeptutor" / "home"
        dt_home.mkdir(parents=True, exist_ok=True)
        os.environ["DEEPTUTOR_HOME"] = str(dt_home)
        os.environ["DEEPTUTOR_WORKSPACE_ROOT"] = str(cwd)
        os.environ.pop("DEEPTUTOR_SANDBOX_RUNNER_URL", None)
        os.environ.pop("DEEPTUTOR_CHAT_ENGINE", None)

        # Import DeepTutor runtime symbols lazily after DEEPTUTOR_HOME is configured.
        import openai
        from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
        from deeptutor.agents.loop.agent_loop import AgentLoop
        from deeptutor.agents.loop.loop_host import AgentLoopHost
        from deeptutor.agents.loop.loop_state import LoopOutcome
        from deeptutor.core.context import UnifiedContext, WorkspaceRuntimeContext
        from deeptutor.runtime.registry.tool_registry import ToolRegistry
        from deeptutor.runtime.stream_bus import StreamBus
        from deeptutor.services.llm.config import LLMConfig
        from deeptutor.services.path_service import PathService

        PathService.reset_instance()

        state, dropped = load_state(cwd, sid)
        if dropped:
            emit({
                "type": "system",
                "subtype": "notice",
                "text": f"{dropped} entr{'y' if dropped == 1 else 'ies'} of the saved conversation could not be read and were left out.",
            })
        history: list[dict[str, Any]] = list(state["messages"])
        review_items: dict[str, dict[str, Any]] = dict(state["review_items"])
        turn_reviews: list[dict[str, Any]] = []
        turn_start_wall = time.time()

        disabled = set(ALWAYS_WITHHELD) | {str(t).strip() for t in (job.get("tools_disabled") or []) if str(t).strip()}
        if vimax_tools.ASK_SHOWN in disabled:
            disabled.add("ask_user")
        ask_enabled = asks(job) and ("ask_user" not in disabled)

        # Runner shell policy: `exec` runs only when the runner certifies a sandboxed off-network
        # turn (`shell.on == True`), matching Realtime and ViMax (runner/vimax_skills.py).
        shell_cfg = job.get("shell") if isinstance(job.get("shell"), dict) else None
        shell_on = bool(shell_cfg and shell_cfg.get("on"))
        can_exec = shell_on and ("exec" not in disabled)
        if not shell_on and "exec" not in disabled and shell_cfg is not None:
            why_no_shell = str(shell_cfg.get("why") or "") or realtime_shell.NO_SANDBOX
            emit({
                "type": "system",
                "subtype": "notice",
                "tools_unavailable": [{"name": "exec", "reason": why_no_shell}],
                "text": f"exec is not available on this turn: {why_no_shell}",
            })
        withheld = (shell_cfg or {}).get("withhold") or ()
        exec_env = _exec_env(os.environ, withheld) if can_exec else {}
        hide = realtime_shell.values_of(os.environ, withheld)

        # Skills (scripted skills only when `exec` is offered).
        skills, skills_unavailable = realtime_skills.read(cwd, job.get("skills"), scripts=can_exec)
        if skills_unavailable:
            emit({"type": "system", "subtype": "skills_unavailable", "skills": skills_unavailable})

        driver_tools, local_extra = _build_local_driver_tools(
            cwd=cwd,
            review_items=review_items,
            turn_reviews=turn_reviews,
            skills=skills,
            disabled_tools=disabled,
            can_exec=can_exec,
            exec_env=exec_env,
            left=left,
            hide=hide,
        )

        # Names already taken by enabled base tools, ask_user, or skill tools so MCP collisions
        # are detected and reported rather than silently overwriting or dropping tools.
        taken_names = {t for t in _BASE_TOOLS if t not in disabled and (t != "exec" or can_exec)}
        if ask_enabled:
            taken_names.add("ask_user")
        taken_names.update(local_extra)

        mcp_tools, mcp_extra, mcp_unavailable = await _connect_mcp_servers(
            cwd=cwd,
            mcp_servers_cfg=job.get("mcp_servers") or [],
            disabled_tools=disabled,
            taken_names=taken_names,
            cancel_event=cancel_event,
            left=left,
            post=post,
        )
        if mcp_unavailable:
            emit({"type": "system", "subtype": "mcp_unavailable", "servers": mcp_unavailable})

        # If timeout or SIGTERM fired during MCP server startup, close out cleanly right away.
        if halt_reason or cancel_event.is_set():
            why = halt_reason[0] if halt_reason else "cancelled"
            out: dict[str, Any] = {
                "type": "result",
                "session_id": sid,
                "usage": {},
                "subtype": "incomplete",
                "is_error": False,
                "reason": why,
                "result": "",
            }
            history.extend([{"role": "user", "content": prompt}, {"role": "assistant", "content": STOPPED_NOTE}])
            if not save_state(
                cwd,
                sid,
                {"messages": history, "review_items": review_items, "checkpoint": None, "pending_pause": None},
            ):
                emit({"type": "system", "subtype": "notice", "text": NOT_SAVED})
            emit(out)
            return out

        driver_tools.update(mcp_tools)
        extra_enabled = [*local_extra, *mcp_extra]

        # Build a strict turn-scoped ToolRegistry holding ONLY enabled_tools (no unoffered
        # built-ins and no TOOL_ALIASES expansion).
        class _StrictToolRegistry(ToolRegistry):
            def _resolve_request(
                self,
                name: str,
                kwargs: dict[str, Any] | None = None,
            ) -> tuple[str, dict[str, Any]]:
                return name, dict(kwargs or {})

        builtin_factory = ToolRegistry()
        builtin_factory.load_builtins()

        registry = _StrictToolRegistry()
        enabled_tools: list[str] = []
        candidate_names = [t for t in _BASE_TOOLS if t not in disabled and (t != "exec" or can_exec)]
        if ask_enabled:
            candidate_names.append("ask_user")
        for name in extra_enabled:
            if name not in disabled and name not in candidate_names:
                candidate_names.append(name)

        lesson = _LessonFirst(cwd, turn_start_wall)
        if ask_enabled:
            driver_tools["ask_user"] = _question_tool(lesson)
        for name in candidate_names:
            tool = driver_tools.get(name) if name in driver_tools else builtin_factory.get(name)
            if tool is not None:
                registry.register(tool)
                enabled_tools.append(name)

        relay_base = os.environ.get(_BASE_ENV, "")
        relay_key = os.environ.get(_KEY_ENV, "")
        llm_cfg = LLMConfig(
            model=model,
            api_key=relay_key or "placeholder",
            base_url=relay_base or None,
            effective_url=relay_base or None,
            binding="openai",
            provider_name="openai",
            wire_api="chat_completions",
            api_format="openai_chat",
            reasoning_effort=None,
            context_window=200000,
        )

        raw_max = job.get("max_turns")
        max_turns = raw_max if isinstance(raw_max, int) and not isinstance(raw_max, bool) and raw_max >= 1 else None
        settlement_budget = _int_opt(job.get("settlement_budget"), minimum=0, default=DEFAULT_SETTLEMENT_BUDGET)
        if job.get("exploration_budget") is not None:
            exploration_budget = _int_opt(job.get("exploration_budget"), minimum=1, default=DEFAULT_EXPLORATION_BUDGET)
        elif max_turns is not None:
            exploration_budget = max(1, max_turns - settlement_budget)
        else:
            exploration_budget = DEFAULT_EXPLORATION_BUDGET
        loop_cfg = round_loop.LoopConfig(
            exploration_budget=exploration_budget,
            settlement_budget=settlement_budget,
            empty_recovery_budget=DEFAULT_EMPTY_RECOVERY_BUDGET,
            max_steps=max_turns,
        )

        captured_pause: dict[str, Any] = {}
        loop_holder: dict[str, Any] = {}

        class _HarnessLoopHost(AgentLoopHost):
            async def resolve_pause(self) -> bool:
                assert self.dispatch is not None
                pp = self.dispatch.pause_payload or {}
                raw_ask = pp.get("ask_user") if isinstance(pp, dict) and isinstance(pp.get("ask_user"), dict) else pp
                uhp_req = deeptutor_ask_to_uhp(raw_ask)
                captured_pause["input_request"] = uhp_req
                captured_pause["ask_user"] = raw_ask
                captured_pause["tool_call_id"] = self.dispatch.pause_tool_call_id or ""
                self.outcome = LoopOutcome(final_text="", completed=False)
                return False

        class _HarnessAgentLoop(AgentLoop):
            async def _run_loop(
                self,
                *,
                messages: list[dict[str, Any]],
                state,
                checkpoint_boundary: int,
                scheduler: str = "python",
            ) -> LoopOutcome:
                del scheduler
                host = _HarnessLoopHost(self, messages, state, checkpoint_boundary)
                # Every incoming user message starts with fresh round budgets.
                res = await round_loop.run_round_loop(
                    host,
                    loop_cfg,
                    initial_state=None,
                    cancel_event=cancel_event,
                )
                loop_holder["result"] = res
                host.sync_state(res.checkpoint.to_dict())
                if host.outcome is not None:
                    return host.outcome
                return LoopOutcome(final_text="", completed=False)

        class _HarnessPipeline(AgenticChatPipeline):
            def __init__(self) -> None:
                self.language = "en"
                self.llm_config = llm_cfg
                self.binding = "openai"
                self.model = model
                self.api_key = llm_cfg.api_key
                self.base_url = llm_cfg.base_url
                self.api_version = None
                self.extra_headers = {}
                self.reasoning_effort = None
                self.registry = registry
                from deeptutor.runtime.agentic.usage import UsageTracker
                self._usage = UsageTracker(model=model)
                self._tool_view = None
                self._deferred_loader = None
                self._deferred_pool = []
                self._exec_enabled = "exec" in enabled_tools
                self._kb_manifests = []
                self.initial_tool_choice = None
                self._last_prompt_blocks = []
                self.event_source = "chat"
                self.event_stage = "responding"
                self.emit_result = False
                self.last_result = None
                self._chat_temperature = 0.2
                self._max_rounds = loop_cfg.exploration_budget
                self._exploring_max_tokens = 2048
                self._respond_max_tokens = 8192
                from deeptutor.agents.loop.reasoning_recovery import ReasoningBudgetRecovery
                self.reasoning_budget_recovery = ReasoningBudgetRecovery.from_config(
                    None, base_max_tokens=self.loop_max_tokens
                )
                self._prompts = _asking_here(self._load_prompt_pack(), ask_enabled)
                self._prompt_assembler = self.prompt_assembler_class(prompts=self._prompts, language=self.language)
                self._ui_prompts = self._prompts
                self._runtime_snapshots = {}
                self._model_turn_start = 0

            async def _prepare_deferred_tools(self, context: UnifiedContext) -> None:
                return None

            async def _prepare_kb_manifests(self, context: UnifiedContext) -> None:
                return None

            async def _exec_allowed(self, context: UnifiedContext) -> bool:
                return "exec" in enabled_tools

            def _compose_enabled_tools(self, context: UnifiedContext) -> list[str]:
                return list(enabled_tools)

            def _can_use_native_tool_calling(self) -> bool:
                return bool(enabled_tools)

            def _build_openai_client(self):
                if client is not None:
                    return client
                return openai.AsyncOpenAI(api_key=self.api_key, base_url=self.base_url)

            def _completion_kwargs(self, max_tokens: int) -> dict[str, Any]:
                # Leave provider-specific reasoning/thinking flags to HarnessRouter's loopback relay
                # (runner/reasoning.py) so Thinking=Off and OpenRouter/Vercel routes never collide
                # with vendor-specific extra_body fields such as DashScope's enable_thinking.
                kw = super()._completion_kwargs(max_tokens)
                kw.pop("reasoning_effort", None)
                kw.pop("extra_body", None)
                return kw

            def _build_system_prompt(self, enabled_tools_arg, ctx, *, include_tool_manifest: bool = True) -> str:
                base_prompt = super()._build_system_prompt(
                    enabled_tools_arg, ctx, include_tool_manifest=include_tool_manifest
                )
                extra = instructions.strip()
                if not extra or extra in base_prompt:
                    return base_prompt
                return f"{base_prompt.rstrip()}\n\n{extra}" if base_prompt.strip() else extra

            def _build_loop_messages(self, **kw) -> list[dict[str, Any]]:
                """DeepTutor sends its runtime context (date, directory, skills) as user messages before the person's.
                Providers that join neighbouring user messages show the model one text, in which the person's words read
                as part of the context. Here the context goes to the end of the system prompt, and the person's message
                stands alone. The saved history leaves these rows out, so every turn sends them anew either way."""
                messages = super()._build_loop_messages(**kw)
                context_rows = [m for m in messages if m.get("_context_snapshot")]
                if context_rows and messages[0].get("role") == "system":
                    messages = [m for m in messages if not m.get("_context_snapshot")]
                    # DeepTutor's section on its own workspace names tools and a folder a turn here has not; where the
                    # files are is said by _compose_instructions.
                    context_rows = [m for m in context_rows if m["_context_snapshot"] != "workspace"]
                    messages[0] = {
                        **messages[0],
                        "content": "\n\n".join(
                            [str(messages[0]["content"]).rstrip(), *(str(m["content"]) for m in context_rows)]
                        ),
                    }
                    self._model_turn_start = len(messages) - 1
                return messages

            def _augment_tool_kwargs(self, tool_name: str, args: dict[str, Any], context: UnifiedContext) -> dict[str, Any]:
                kwargs = dict(args)
                if tool_name in {"read_file", "write_file", "edit_file", "list_dir"}:
                    kwargs["_workspace_dir"] = str(cwd)
                    kwargs["_allowed_dir"] = str(cwd)
                    return kwargs
                if tool_name.startswith("workspace_") and context.runtime.workspace is not None:
                    kwargs["_workspace_id"] = context.runtime.workspace.workspace_id
                    kwargs["_language"] = context.language or "en"
                    return kwargs
                if tool_name in driver_tools:
                    return kwargs
                return super()._augment_tool_kwargs(tool_name, args, context)

            async def run(self, context: UnifiedContext, stream: StreamBus) -> dict[str, Any]:
                if context.runtime.workspace is None:
                    from deeptutor.services.workspace import get_content_workspace_service
                    svc = get_content_workspace_service()
                    binding = svc.current_binding()
                    context.runtime.workspace = WorkspaceRuntimeContext(
                        workspace_id=binding.workspace_id,
                        root=str(cwd),
                        output_dir=str(cwd),
                        logical_output_dir=".",
                        security_level="application",
                        instructions="",
                    )
                tool_schemas = self._turn_tool_schemas(enabled_tools, context) if enabled_tools else None
                loop = _HarnessAgentLoop(
                    pipeline=self,
                    context=context,
                    stream=stream,
                    client=self._build_openai_client(),
                    enabled_tools=list(enabled_tools),
                    tool_schemas=tool_schemas,
                )
                self.last_result = await loop.run()
                return self.last_result

        # Persist an in-progress marker right away so a hard kill still preserves the user's message.
        save_state(
            cwd,
            sid,
            {
                "messages": [*history, {"role": "user", "content": prompt}, {"role": "assistant", "content": STOPPED_NOTE}],
                "review_items": review_items,
                "checkpoint": None,
                "pending_pause": None,
            },
        )

        instructions = _compose_instructions(job, skills, ask_enabled, has_exec=("exec" in enabled_tools))
        context = UnifiedContext(
            session_id=sid,
            user_message=prompt,
            conversation_history=[m for m in history if m.get("role") in ("user", "assistant") and not m.get("tool_calls")],
            language="en",
        )
        if history:
            # Replay the full prior conversation including assistant tool_calls and tool results.
            context.runtime.model_history = list(history)
        _without_setup(context)

        stream = StreamBus()
        bridge = _StreamBridge(emit, ask_enabled=ask_enabled, lesson=lesson)
        consumer = asyncio.create_task(bridge.consume(stream))

        pipeline = _HarnessPipeline()
        crashed: BaseException | None = None
        payload: dict[str, Any] = {}
        turn_task = asyncio.create_task(pipeline.run(context, stream))
        try:
            payload = await turn_task
        except asyncio.CancelledError:
            if not halt_reason:
                halt_reason.append("cancelled")
        except BaseException as exc:
            crashed = exc
        finally:
            await stream.close()
            await consumer

        loop_res: round_loop.LoopResult | None = loop_holder.get("result")
        answer = writable(str(payload.get("response") or "") or "".join(bridge.all_text))

        # Merge any spaced-repetition due dates from practice_review + question_bank DB.
        db_reviews = _collect_db_due_reviews(dt_home, turn_start_wall)
        seen_ids = {(r["item_id"], r["due_at"]) for r in turn_reviews}
        for r in db_reviews:
            if (r["item_id"], r["due_at"]) not in seen_ids:
                turn_reviews.append(r)

        out = {"type": "result", "session_id": sid, "usage": {}}
        if turn_reviews:
            emit({"type": "system", "subtype": "review_schedule", "items": turn_reviews})
            out["review_schedule"] = turn_reviews

        model_turn = context.runtime.model_turn if isinstance(context.runtime.model_turn, dict) else None
        next_pending: dict[str, Any] | None = None

        if captured_pause.get("input_request"):
            bridge.close_open_calls("input_required")
            req = captured_pause["input_request"]
            out.update(
                subtype="incomplete",
                is_error=False,
                reason="input_required",
                result=answer,
                input_request=req,
            )
            history.extend(_extract_turn_messages(model_turn, fallback_prompt=prompt, trailing_assistant=asked_words(req)))
            next_pending = {"input_request": req, "tool_call_id": captured_pause.get("tool_call_id", "")}
        elif halt_reason or (loop_res is not None and loop_res.status == "cancelled"):
            why = halt_reason[0] if halt_reason else (loop_res.reason or "cancelled")
            bridge.close_open_calls(why)
            out.update(subtype="incomplete", is_error=False, reason=why, result=answer)
            history.extend(_extract_turn_messages(model_turn, fallback_prompt=prompt, trailing_assistant=answer or STOPPED_NOTE))
        elif loop_res is not None and loop_res.reason == "max_steps":
            bridge.close_open_calls("max_steps")
            out.update(subtype="error_max_turns", is_error=False, reason="max_steps", result=answer)
            history.extend(_extract_turn_messages(model_turn, fallback_prompt=prompt, trailing_assistant=answer or STOPPED_NOTE))
        elif crashed is not None:
            bridge.close_open_calls("error")
            msg = _format_error(crashed)
            reason = _error_reason(crashed)
            out.update(subtype="error", is_error=True, reason=reason, result=msg)
            history.extend(_extract_turn_messages(model_turn, fallback_prompt=prompt, trailing_assistant=STOPPED_NOTE))
        elif loop_res is not None and loop_res.status == "incomplete":
            out.update(subtype="incomplete", is_error=False, reason=loop_res.reason or "max_steps", result=answer)
            history.extend(_extract_turn_messages(model_turn, fallback_prompt=prompt, trailing_assistant=answer or STOPPED_NOTE))
        else:
            out.update(subtype="success", is_error=False, result=answer)
            history.extend(_extract_turn_messages(model_turn, fallback_prompt=prompt, trailing_assistant=answer))

        if not save_state(
            cwd,
            sid,
            {
                "messages": _without(history, hide),
                "review_items": _without(review_items, hide),
                "checkpoint": None,
                "pending_pause": next_pending,
            },
        ):
            emit({"type": "system", "subtype": "notice", "text": NOT_SAVED})

        emit(out)
        return out
    finally:
        if timer is not None:
            timer.cancel()
        if on_term:
            aio.remove_signal_handler(signal.SIGTERM)


def _error_reason(exc: BaseException) -> str:
    name = type(exc).__name__.lower()
    mod = type(exc).__module__.lower()
    if any(k in mod for k in ("openai", "httpx", "deeptutor.services.llm")) or any(
        k in name for k in ("llm", "provider", "statuserror", "ratelimit", "connection", "timeout")
    ):
        return "provider_error"
    return "harness_error"


def _format_error(exc: BaseException) -> str:
    detail = str(exc).strip()
    if detail:
        return writable(f"{type(exc).__name__}: {detail[:500]}")
    return f"The turn failed ({type(exc).__name__})."


def run_turn(job: dict, emit=_emit, client=None, started: float | None = None, post=None) -> dict:
    """Run one turn synchronously; `client` and `post` are injectable for tests."""
    return asyncio.run(_run(job, emit, client=client, started=started, post=post))


# DeepTutor's own app draws this marker as an answer box. No other reader does: the person would see the marker itself.
ANSWER_CARD = "[[answer:"


QUIZ_HERE = (
    "To ask the learner something, call ask_user: the call is the question. A question typed into your reply, with its choices "
    "as A, B, C, reaches them without a way to answer it, so a reply that says you will ask something ends with that call. Ask "
    "when they asked to be asked, or when a lesson you are taking them through calls for it. When they only want something "
    "explained, explain it and stop there, with no question of yours after it."
)
QUIZ_LINE = (
    "When you ask the learner questions they should answer (a quiz, a practice question, a check of what they understood), "
    "ask them with ask_user, all of one quiz in one call, and don't write the questions in your text. Their answers come "
    "back as the next message: grade each one, say why a wrong one is wrong, and go on teaching from there. The call ends "
    "your turn: what they need to read or see first, such as the explanation they asked for, goes into its read_first."
)


SHOW_LINE = (
    "To show the learner a picture or a diagram, save it as a file in the task's folder (PNG or SVG) and put it in your answer "
    "where it belongs, as ![what it shows](its/path.svg). Look over a diagram's labels and directions before you show it. "
    "Make a video clip, music or spoken audio only when the learner asks for one: each is paid for, and a clip costs far more than a picture."
)


def _asking_here(prompts: dict[str, Any], ask_enabled: bool) -> dict[str, Any]:
    """DeepTutor's prompts with the paragraph on its app's answer boxes replaced by how a quiz is asked here, or left out
    on a turn that asks nothing."""
    loop = prompts.get("loop") if isinstance(prompts, dict) else None
    system = loop.get("system") if isinstance(loop, dict) else None
    if not isinstance(system, str) or ANSWER_CARD not in system:
        return prompts
    parts = [(QUIZ_LINE if ask_enabled else "") if ANSWER_CARD in part else part for part in system.split("\n\n")]
    return {**prompts, "loop": {**loop, "system": "\n\n".join([*(p for p in parts if p), SHOW_LINE])}}


def _without_setup(context) -> None:
    """DeepTutor offers to set up its own installation in a person's first conversation, and again when a message sounds
    like it. Its models, search and settings are this runner's, so the offer could not be kept: no turn is a setup turn."""
    from deeptutor.capabilities.setup.binding import _ACTIVE_CACHE_KEY, SETUP_CAPABILITY_NAME

    context.extension(SETUP_CAPABILITY_NAME)[_ACTIVE_CACHE_KEY] = ""


def check() -> str:
    """Verify the installed DeepTutor environment holds every symbol this driver uses and no pyte."""
    if importlib.util.find_spec("pyte") is not None:
        raise RuntimeError("pyte (LGPLv3) must not be installed in the deeptutor venv")
    from importlib.metadata import version

    import deeptutor
    from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline  # noqa: F401
    from deeptutor.agents.loop.agent_loop import AgentLoop  # noqa: F401
    from deeptutor.agents.loop.loop_host import AgentLoopHost  # noqa: F401
    from deeptutor.agents.loop.loop_state import AgentLoopState, LoopOutcome  # noqa: F401
    from deeptutor.core.context import UnifiedContext, WorkspaceRuntimeContext  # noqa: F401
    from deeptutor.core.stream import StreamEventType  # noqa: F401
    from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult  # noqa: F401
    from deeptutor.runtime.registry.tool_registry import ToolRegistry  # noqa: F401
    from deeptutor.runtime.stream_bus import StreamBus  # noqa: F401
    from deeptutor.services.llm.config import LLMConfig  # noqa: F401
    from deeptutor.services.practice.scheduler import schedule  # noqa: F401
    from deeptutor.tools.builtin import AskUserTool  # noqa: F401
    from deeptutor.tools.file_tools import EditFileTool, ListDirTool, ReadFileTool, WriteFileTool  # noqa: F401
    from deeptutor.tools.learning_journal_tools import LearningStatusTool, LearningUpdateTool  # noqa: F401
    from deeptutor.tools.workspace import WorkspaceSearchTool  # noqa: F401

    # _web_tools replaces these two by name: a version whose search no longer asks for them would read its settings again.
    import deeptutor.services.search as search

    # _without_setup answers for DeepTutor's own question whether a turn is about its setup.
    from deeptutor.capabilities.setup.binding import setup_activation

    context = UnifiedContext(session_id="check", user_message="configure deeptutor")
    _without_setup(context)
    if setup_activation(context):
        raise RuntimeError("DeepTutor decides on a setup turn in another way")

    gone = {"search_fallback_candidates", "_credentials_for"} - (set(vars(search)) & set(search.web_search.__code__.co_names))
    if gone:
        raise RuntimeError(f"DeepTutor's search no longer uses {', '.join(sorted(gone))}")

    assert hasattr(round_loop, "run_round_loop")
    ver = version("deeptutor")
    return f"deeptutor {ver} ({deeptutor.__file__})"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--check"]:
        try:
            print(check())
        except Exception as exc:
            print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        return 0
    raw = argv[0] if len(argv) == 1 else os.environ.pop("HR_DRIVER_JOB", "") if not argv else ""
    if not raw:
        print("usage: deeptutor_driver.py '<job json>' (or HR_DRIVER_JOB), or --check", file=sys.stderr)
        return 2
    _configure_logging()
    out = sys.stdout
    sys.stdout = sys.stderr  # keep stray library prints off the NDJSON stream
    emit = _emitter(out)
    try:
        job = json.loads(raw)
        result = asyncio.run(_run(job, emit, started=_STARTED))
    except Exception as exc:
        emit({
            "type": "result",
            "subtype": "error",
            "is_error": True,
            "reason": _error_reason(exc),
            "result": _format_error(exc),
            "usage": {},
        })
        return 1
    finally:
        out.flush()
    return 0 if not result.get("is_error") else 1


if __name__ == "__main__":
    sys.exit(main())
