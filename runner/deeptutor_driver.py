"""One turn of DeepTutor's agent loop over HarnessRouter's round_loop scheduler.

Spawned per turn by server.py (one process per turn, job serialized in HR_DRIVER_JOB). Emits
Claude Code stream-json NDJSON on stdout so the runner's passthrough normaliser consumes it
directly.

DeepTutor (github.com/HKUDS/DeepTutor, Apache-2.0) is imported unmodified. This driver owns:

  1. LOOP SCHEDULING (runner/round_loop.py): DeepTutor's AgentLoopHost is driven directly by
     round_loop.run_round_loop instead of DeepTutor's python_scheduler.py or TypeScript engine.
     Exploration and settlement budgets, max_steps, graceful cancellation (SIGTERM / turn cap)
     and pause/resume all go through run_round_loop.

  2. STATE PERSISTENCE (.harness/deeptutor/<sid>/state.json): Conversation history, the latest
     LoopCheckpoint, pending ask_user pause context, and per-item spaced-repetition SM-2 state
     live under .harness/deeptutor/ (checkpointed across sandbox recycles, never in produced
     files). All persisted workspace JSON is validated as untrusted input on load.

  3. PAUSE / RESUME (UHP Tasks §3.2): DeepTutor's AskUserTool pauses the loop; resolve_pause()
     translates the payload into a validated UHP input_request, saves state, and returns False so
     run_round_loop exits cleanly and the driver emits an incomplete/input_required result. When
     autonomous=True or input_requests=False, ask_user is withheld and AUTONOMOUS_LINE is added.

  4. TIMED SCHEDULING: DeepTutor's background cron service is never started and its `cron` tool is
     unconditionally withheld. Spaced-repetition interval arithmetic
     (deeptutor.services.practice.scheduler.schedule) is exposed via `practice_review` and
     computed next review due dates are surfaced on the turn's result event.

  5. HARD TOOL ENFORCEMENT, SKILLS & MCP: Disabled tools are excluded from both tool schemas and
     the turn's ToolRegistry. Skills load via realtime_skills; MCP servers (Streamable HTTP and
     stdio) connect via vimax_tools and are torn down cleanly before the result event is emitted.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import importlib.util
import json
import logging
import math
import os
import pathlib
import re
import shutil
import signal
import sqlite3
import sys
import time
import uuid
from typing import Any

# Ensure sibling runner modules (round_loop, ask_user_mcp, realtime_skills, vimax_tools) resolve
# when invoked from the isolated deeptutor-venv Python interpreter.
_RUNNER_DIR = str(pathlib.Path(__file__).resolve().parent)
if _RUNNER_DIR not in sys.path:
    sys.path.insert(0, _RUNNER_DIR)

import ask_user_mcp
import realtime_shell
import realtime_skills
import round_loop
import vimax_tools

_STARTED = time.monotonic()
STOP_MARGIN_S = 3.0
DEFAULT_EXPLORATION_BUDGET = 10
DEFAULT_SETTLEMENT_BUDGET = 3
DEFAULT_EMPTY_RECOVERY_BUDGET = 2
_SID_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")
_ROLES = ("user", "assistant")
_RESERVED_DIRS = (".harness", ".deeptutor")
ALWAYS_WITHHELD = frozenset({"cron"})
NOT_SAVED = "This conversation could not be saved in the task's files, so the next message starts without it."
STOPPED_NOTE = "[This turn was stopped before it finished.]"
_KEY_ENV = "HR_DEEPTUTOR_RELAY_KEY"
_BASE_ENV = "HR_DEEPTUTOR_RELAY_BASE"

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


# ── persisted per-session state (.harness/deeptutor/<sid>/state.json) ─────────────────────────
def state_path(cwd: pathlib.Path, sid: str) -> pathlib.Path:
    return cwd / ".harness" / "deeptutor" / sid / "state.json"


def _clean_messages(raw: Any) -> tuple[list[dict[str, str]], int]:
    if not isinstance(raw, list):
        return [], 0
    kept: list[dict[str, str]] = []
    for item in raw:
        if isinstance(item, dict) and item.get("role") in _ROLES and isinstance(item.get("content"), str):
            kept.append({"role": item["role"], "content": writable(item["content"])})
    return kept, len(raw) - len(kept)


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
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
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
    if len(opts) >= 2:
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


def deeptutor_ask_to_uhp(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Translate DeepTutor's AskUserTool payload into a UHP §3.2.1 input_request dict."""
    if not isinstance(payload, dict):
        req, _ = ask_user_mcp.validate_request({"prompt": "Please provide your input to continue."})
        return req or {"kind": "free_text", "prompt": "Please provide your input to continue."}
    raw_questions = payload.get("questions")
    intro = str(payload.get("intro") or "").strip()
    converted = [_convert_question(q) for q in raw_questions if isinstance(q, dict)] if isinstance(raw_questions, list) else []
    converted = [q for q in converted if q.get("prompt")]
    if not converted:
        candidate: dict[str, Any] = {"kind": "free_text", "prompt": intro or "Please provide your input to continue."}
    elif len(converted) == 1:
        candidate = dict(converted[0])
        if intro and not candidate.get("description"):
            candidate["description"] = intro
    else:
        candidate = {"questions": converted[:8]}
        if intro:
            candidate["title"] = intro
    validated, err = ask_user_mcp.validate_request(candidate)
    if validated is not None:
        return validated
    # Fallback to plain free_text carrying the prompt if an option collided or exceeded limits.
    fallback_prompt = intro or (converted[0]["prompt"] if converted else "Please provide your input to continue.")
    req, _ = ask_user_mcp.validate_request({"kind": "free_text", "prompt": fallback_prompt})
    return req or {"kind": "free_text", "prompt": fallback_prompt}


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


# ── workspace confinement & custom BaseTool wrappers ──────────────────────────────────────────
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


def _iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _build_driver_tools(
    *,
    cwd: pathlib.Path,
    review_items: dict[str, dict[str, Any]],
    turn_reviews: list[dict[str, Any]],
    skills: list[realtime_skills.Skill],
    mcp_servers_cfg: list[dict[str, Any]],
    disabled_tools: set[str],
    post=None,
) -> tuple[dict[str, Any], list[str], list[dict[str, str]]]:
    """Build driver-owned BaseTool instances (workspace files, practice_review, skills, MCP).

    Returns (tools_by_name, extra_enabled_names, mcp_unavailable).
    """
    from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
    from deeptutor.services.practice.scheduler import schedule as sm2_schedule
    from deeptutor.tools.file_tools import EditFileTool, ListDirTool, ReadFileTool, WriteFileTool
    from deeptutor.tools.workspace import WorkspaceSearchTool

    tools: dict[str, Any] = {}
    extra_enabled: list[str] = []

    def _is_reserved_rel(rel_path: str) -> bool:
        parts = pathlib.PurePosixPath(rel_path.replace("\\", "/").lstrip("./")).parts
        return bool(parts) and parts[0] in _RESERVED_DIRS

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
                # Hide internal harness/deeptutor dirs from workspace listings.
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

    # Skills via HarnessRouter's shared realtime_skills helpers (load_skill / read_skill_resource).
    if skills:
        from types import SimpleNamespace

        skill_exec = realtime_skills.SkillTools(
            SimpleNamespace(tools={}),
            skills,
            disabled=list(disabled_tools),
            shell=("exec" not in disabled_tools),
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

    # MCP servers (Streamable HTTP + stdio) reusing vimax_tools' audited clients.
    unavailable: list[dict[str, str]] = []
    mcp_added = 0
    stdio_guarded = False
    for entry in mcp_servers_cfg or []:
        if not isinstance(entry, dict) or entry.get("enabled") is False:
            continue
        name = str(entry.get("name") or "mcp")
        url = str(entry.get("url") or "").strip()
        cmd = str(entry.get("command") or "").strip()
        transport = str(entry.get("transport") or "").strip().lower()
        if url and transport == "sse":
            unavailable.append({"name": name, "reason": "SSE servers must be bridged through stdio"})
            continue
        if not url and not cmd:
            continue
        client = None
        try:
            if url:
                headers = entry.get("headers") if isinstance(entry.get("headers"), dict) else None
                client = (
                    vimax_tools.McpServer(name, url, headers=headers, post=post)
                    if post is not None
                    else vimax_tools.McpServer(name, url, headers=headers)
                )
            else:
                args = entry.get("args") if entry.get("args") is not None else []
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
            client.start()
            remote_tools = client.tools()
        except Exception as exc:
            if isinstance(client, vimax_tools.StdioServer):
                client.close()
            unavailable.append({"name": name, "reason": vimax_tools._why(exc)})
            continue

        server_disabled = {str(t) for t in (entry.get("disabled_tools") or [])}
        slug_server = vimax_tools._SERVER_RE.sub("_", name).strip("_") or "mcp"
        for rt in remote_tools:
            if mcp_added >= vimax_tools.MAX_TOOLS:
                break
            raw_tool_name = str(rt.get("name") or "").strip()
            if not raw_tool_name:
                continue
            slug_tool = vimax_tools._SERVER_RE.sub("_", raw_tool_name).strip("_") or "tool"
            fq = f"mcp__{slug_server}__{slug_tool}"[:64]
            if raw_tool_name in server_disabled or fq in server_disabled or fq in disabled_tools or fq in tools:
                continue
            schema = rt.get("inputSchema")
            if not isinstance(schema, dict):
                schema = {"type": "object", "properties": {}}
            desc = str(rt.get("description") or f"Call {raw_tool_name} on MCP server {name}.")

            def _make_mcp_tool(c, tname: str, fqname: str, tdesc: str, tschema: dict) -> BaseTool:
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
                            return ToolResult(content=f"MCP tool error: {vimax_tools._why(exc)}", success=False)
                        return ToolResult(content=text[: vimax_tools.MAX_RESULT_CHARS], success=ok)
                return _McpProxyTool()

            tools[fq] = _make_mcp_tool(client, raw_tool_name, fq, desc, schema)
            extra_enabled.append(fq)
            mcp_added += 1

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

    def __init__(self, emit, *, ask_enabled: bool):
        self._emit = emit
        self._ask_enabled = ask_enabled
        self._text_buf: list[str] = []
        self._think_buf: list[str] = []
        self._open_calls: list[tuple[str, str]] = []  # (tool_use_id, shown_name)
        self._failed_calls: set[str] = set()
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
            self.all_text.append(chunk)
            self._emit({"type": "assistant", "message": {"content": [{"type": "text", "text": chunk}]}})

    def flush(self) -> None:
        self._flush_thinking()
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
                raw_name = str(ev.content or "")
                shown_name = vimax_tools.ASK_SHOWN if (self._ask_enabled and raw_name == "ask_user") else raw_name
                meta = ev.metadata if isinstance(ev.metadata, dict) else {}
                args = meta.get("args")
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
            elif kind == StreamEventType.TOOL_RESULT:
                self.flush()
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
        self.flush()


# ── DeepTutor pipeline & AgentLoop bound to runner/round_loop.py ──────────────────────────────
_MINTED_TURN_KEYS = frozenset({"HR_IMAGE_KEY", "HR_CALIBRATION_TOKEN"})


def _build_safe_exec_env(exec_env_keys: list[str]) -> dict[str, str]:
    raw: dict[str, str] = {}
    minted: dict[str, str] = {}
    for k in exec_env_keys:
        if k in os.environ and k not in (_KEY_ENV, _BASE_ENV, "HR_DRIVER_JOB"):
            if k in _MINTED_TURN_KEYS:
                minted[k] = os.environ[k]
            else:
                raw[k] = os.environ[k]
    out = {**realtime_shell.scrub(raw), **minted}
    if shutil.which("python3") is None:
        base_path = out.get("PATH") or os.environ.get("PATH") or ""
        py_dir = os.path.dirname(sys.executable)
        if py_dir and py_dir not in base_path.split(os.pathsep):
            out["PATH"] = f"{base_path}{os.pathsep}{py_dir}" if base_path else py_dir
    return out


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


def _compose_instructions(job: dict, skills: list[realtime_skills.Skill], ask_enabled: bool) -> str:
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
    parts.append(
        "Workspace files live directly in the current working directory. Use read_file, write_file, "
        "edit_file, list_dir, workspace_search, and exec to inspect or produce files requested by the user."
    )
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

    # Scope all DeepTutor runtime storage under .harness/deeptutor/home before importing DeepTutor
    # singletons so memory, learning journal, and question bank persist across sandbox recycles.
    dt_home = cwd / ".harness" / "deeptutor" / "home"
    dt_home.mkdir(parents=True, exist_ok=True)
    os.environ["DEEPTUTOR_HOME"] = str(dt_home)
    os.environ["DEEPTUTOR_WORKSPACE_ROOT"] = str(cwd)
    os.environ["DEEPTUTOR_SANDBOX_ALLOW_SUBPROCESS"] = "1"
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
    from deeptutor.services.sandbox import service as sandbox_service_mod
    from deeptutor.services.sandbox.backends import RestrictedSubprocessBackend
    from deeptutor.services.sandbox.config import SandboxSettings

    PathService.reset_instance()
    sb = sandbox_service_mod.SandboxService(settings=SandboxSettings(allow_subprocess=True))
    sb._backend = RestrictedSubprocessBackend(inherit_virtualenv=False)
    sb._healthy = True
    sandbox_service_mod._service = sb

    state, dropped = load_state(cwd, sid)
    if dropped:
        emit({
            "type": "system",
            "subtype": "notice",
            "text": f"{dropped} entr{'y' if dropped == 1 else 'ies'} of the saved conversation could not be read and were left out.",
        })
    history: list[dict[str, str]] = list(state["messages"])
    review_items: dict[str, dict[str, Any]] = dict(state["review_items"])
    # Carry over a saved LoopCheckpoint only when resuming an ask_user pause or an interrupted
    # turn (timeout/cancelled); completed, errored, or capped turns clear checkpoint to None so
    # new user messages start with fresh budgets.
    resume_cp = state.get("checkpoint") if isinstance(state.get("checkpoint"), dict) else None
    turn_reviews: list[dict[str, Any]] = []
    turn_start_wall = time.time()

    disabled = set(ALWAYS_WITHHELD) | {str(t).strip() for t in (job.get("tools_disabled") or []) if str(t).strip()}
    if vimax_tools.ASK_SHOWN in disabled:
        disabled.add("ask_user")
    ask_enabled = asks(job) and ("ask_user" not in disabled)

    # Skills (offered with scripts when `exec` is enabled).
    skills, skills_unavailable = realtime_skills.read(
        cwd, job.get("skills"), scripts=("exec" not in disabled)
    )
    if skills_unavailable:
        emit({"type": "system", "subtype": "skills_unavailable", "skills": skills_unavailable})

    driver_tools, extra_enabled, mcp_unavailable = _build_driver_tools(
        cwd=cwd,
        review_items=review_items,
        turn_reviews=turn_reviews,
        skills=skills,
        mcp_servers_cfg=job.get("mcp_servers") or [],
        disabled_tools=disabled,
        post=post,
    )
    if mcp_unavailable:
        emit({"type": "system", "subtype": "mcp_unavailable", "servers": mcp_unavailable})

    # Assemble a turn-scoped ToolRegistry with hard withholding: disabled/cron tools are absent.
    registry = ToolRegistry()
    registry.load_builtins()
    for name, tool in driver_tools.items():
        registry.register(tool)
    for name in disabled:
        registry._builtin_specs.pop(name, None)
        registry.unregister(name)

    enabled_tools = [t for t in _BASE_TOOLS if t not in disabled and registry.get(t) is not None]
    if ask_enabled and registry.get("ask_user") is not None:
        enabled_tools.append("ask_user")
    for name in extra_enabled:
        if name not in disabled and name not in enabled_tools and registry.get(name) is not None:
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
    exploration_budget = _int_opt(job.get("exploration_budget"), minimum=1, default=DEFAULT_EXPLORATION_BUDGET)
    settlement_budget = _int_opt(job.get("settlement_budget"), minimum=0, default=DEFAULT_SETTLEMENT_BUDGET)
    if max_turns is not None and job.get("exploration_budget") is None:
        exploration_budget = min(exploration_budget, max_turns)
    loop_cfg = round_loop.LoopConfig(
        exploration_budget=exploration_budget,
        settlement_budget=settlement_budget,
        empty_recovery_budget=DEFAULT_EMPTY_RECOVERY_BUDGET,
        max_steps=max_turns,
    )

    exec_env_keys = [str(k) for k in (job.get("exec_env_keys") or []) if k]
    safe_exec_env = _build_safe_exec_env(exec_env_keys)

    cancel_event = asyncio.Event()
    halt_reason: list[str] = []

    def halt(why: str) -> None:
        if not halt_reason:
            halt_reason.append(why)
        cancel_event.set()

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
            res = await round_loop.run_round_loop(
                host,
                loop_cfg,
                initial_state=resume_cp,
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
            self._prompts = self._load_prompt_pack()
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
            extra = (ctx.persona_context or "").strip()
            if not extra or extra in base_prompt:
                return base_prompt
            return f"{base_prompt.rstrip()}\n\n{extra}" if base_prompt.strip() else extra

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
            if tool_name == "exec":
                from deeptutor.services.sandbox import Mount
                exec_internal = cwd / ".harness" / "deeptutor" / "exec_internal"
                exec_calls = cwd / ".harness" / "deeptutor" / "exec_calls"
                exec_internal.mkdir(parents=True, exist_ok=True)
                exec_calls.mkdir(parents=True, exist_ok=True)
                kwargs["_sandbox_user_id"] = sid
                kwargs["_sandbox_workdir"] = str(cwd)
                kwargs["_sandbox_code_workdir"] = str(cwd)
                kwargs["_sandbox_internal_root"] = str(exec_internal)
                kwargs["_sandbox_source_dir"] = str(exec_calls)
                kwargs["_sandbox_env"] = dict(safe_exec_env)
                kwargs["_sandbox_mounts"] = (
                    Mount(host_path=str(cwd), sandbox_path=str(cwd), read_only=False),
                )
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
            "checkpoint": resume_cp,
            "pending_pause": None,
        },
    )

    instructions = _compose_instructions(job, skills, ask_enabled)
    context = UnifiedContext(
        session_id=sid,
        user_message=prompt,
        conversation_history=list(history),
        persona_context=instructions,
        language="en",
    )
    stream = StreamBus()
    bridge = _StreamBridge(emit, ask_enabled=ask_enabled)
    consumer = asyncio.create_task(bridge.consume(stream))

    started_at = _STARTED if started is None else started
    cap = _cap(job)
    margin = min(STOP_MARGIN_S, cap / 4) if cap else STOP_MARGIN_S
    aio = asyncio.get_running_loop()
    timer = aio.call_later(max(started_at + cap - margin - time.monotonic(), 0.0), halt, "timeout") if cap else None
    try:
        aio.add_signal_handler(signal.SIGTERM, halt, "cancelled")
        on_term = True
    except (ValueError, RuntimeError, NotImplementedError):
        on_term = False

    try:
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
            if timer is not None:
                timer.cancel()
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

        out: dict[str, Any] = {"type": "result", "session_id": sid, "usage": {}}
        if turn_reviews:
            emit({"type": "system", "subtype": "review_schedule", "items": turn_reviews})
            out["review_schedule"] = turn_reviews

        saved_cp: dict[str, Any] | None = None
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
            history.extend([{"role": "user", "content": prompt}, {"role": "assistant", "content": asked_words(req)}])
            saved_cp = loop_res.checkpoint.to_dict() if loop_res is not None else resume_cp
            next_pending = {"input_request": req, "tool_call_id": captured_pause.get("tool_call_id", "")}
        elif halt_reason or (loop_res is not None and loop_res.status == "cancelled"):
            why = halt_reason[0] if halt_reason else (loop_res.reason or "cancelled")
            bridge.close_open_calls(why)
            out.update(subtype="incomplete", is_error=False, reason=why, result=answer)
            history.extend([{"role": "user", "content": prompt}, {"role": "assistant", "content": answer or STOPPED_NOTE}])
            saved_cp = loop_res.checkpoint.to_dict() if loop_res is not None else resume_cp
        elif loop_res is not None and loop_res.reason == "max_steps":
            bridge.close_open_calls("max_steps")
            out.update(subtype="error_max_turns", is_error=False, reason="max_steps", result=answer)
            history.extend([{"role": "user", "content": prompt}, {"role": "assistant", "content": answer or STOPPED_NOTE}])
        elif crashed is not None:
            bridge.close_open_calls("error")
            msg = _format_error(crashed)
            reason = _error_reason(crashed)
            out.update(subtype="error", is_error=True, reason=reason, result=msg)
            history.extend([{"role": "user", "content": prompt}, {"role": "assistant", "content": STOPPED_NOTE}])
        elif loop_res is not None and loop_res.status == "incomplete":
            out.update(subtype="incomplete", is_error=False, reason=loop_res.reason or "max_steps", result=answer)
            history.extend([{"role": "user", "content": prompt}, {"role": "assistant", "content": answer or STOPPED_NOTE}])
        else:
            out.update(subtype="success", is_error=False, result=answer)
            history.extend([{"role": "user", "content": prompt}, {"role": "assistant", "content": answer}])

        if not save_state(
            cwd,
            sid,
            {
                "messages": history,
                "review_items": review_items,
                "checkpoint": saved_cp,
                "pending_pause": next_pending,
            },
        ):
            emit({"type": "system", "subtype": "notice", "text": NOT_SAVED})

        emit(out)
        return out
    finally:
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
    from deeptutor.tools.exec_tool import ExecTool  # noqa: F401
    from deeptutor.tools.file_tools import EditFileTool, ListDirTool, ReadFileTool, WriteFileTool  # noqa: F401
    from deeptutor.tools.learning_journal_tools import LearningStatusTool, LearningUpdateTool  # noqa: F401
    from deeptutor.tools.workspace import WorkspaceSearchTool  # noqa: F401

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
