"""The deeptutor base: one turn of DeepTutor's agent loop over HarnessRouter's scheduler.

DeepTutor (github.com/HKUDS/DeepTutor, Apache-2.0) is imported as published and driven in process
by runner/deeptutor_driver.py, one process per turn. Instead of running DeepTutor's own Python or
TypeScript loop schedulers, the driver drives DeepTutor's AgentLoopHost through HarnessRouter's
shared runner/round_loop.py scheduler, so exploration/settlement budgets, cancellation, pause/resume
and max-step enforcement stay uniform with the runner.

THE MODEL. DeepTutor's OpenAI-compatible client points at the runner's loopback relay with a
placeholder bearer token kept in HR_DEEPTUTOR_RELAY_KEY (where _relay_served_model and
_fill_relay_usage locate the turn's route). No fallback chain is configured, so every turn runs
strictly on the requested model.

SCHEDULING. DeepTutor's background cron service (deeptutor/services/cron/) is never started and
its cron tool is unconditionally withheld. Spaced-repetition arithmetic
(deeptutor/services/practice/scheduler.py) stays available via practice_review and surfaces computed
next review due dates on the turn result.
"""
from __future__ import annotations

import json
import os
import pathlib
import re

# OpenAI chat-completions providers reachable through the runner's loopback relay (same wiring as
# vimax, nanobot and fx).
PROVIDERS = {"openai", "openai-api", "tokenrouter", "anthropic", "azure"}
DEFAULT_MODEL = os.environ.get("DEEPTUTOR_DEFAULT_MODEL", "claude-sonnet-5.5")
PYTHON = os.environ.get("HR_DEEPTUTOR_PYTHON", "/data/agent-tools/deeptutor-venv/bin/python")
DRIVER = str(pathlib.Path(__file__).with_name("deeptutor_driver.py"))
KEY_ENV = "HR_DEEPTUTOR_RELAY_KEY"
BASE_ENV = "HR_DEEPTUTOR_RELAY_BASE"

# Tools the deeptutor base offers and hard-enforces (gateway _BASE_CATALOG["deeptutor"] pins its
# tool ids to this tuple). `cron` is unconditionally withheld; `ask_user`, `load_skill`,
# `read_skill_resource`, and connected MCP tools are runtime-managed.
ALL_DEEPTUTOR_TOOLS = (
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

# DeepTutor's own workspace scratch directory, excluded from produced files (server.py _git_exclude).
OWN_FILES = [".deeptutor/"]

# Loopback relay flags: request streamed usage chunks and set Anthropic cache breakpoints when
# routing Claude models through OpenAI chat completions.
RELAY_FLAGS = {"stream_usage": True, "chat_cache": True}

_SID_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")

# Variables scrubbed before launching the driver so a turn never reaches an unrouted provider,
# external sandbox sidecar, or DeepTutor's own TypeScript engine.
_ENV_OFF = (
    "DEEPTUTOR_CHAT_ENGINE",
    "DEEPTUTOR_SANDBOX_RUNNER_URL",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "DEEPTUTOR_API_KEY",
)

# Environment layer and platform turn keys forwarded into DeepTutor's `exec` subprocesses
# (matching nanobot's explicit allowlist so skills and environment layers work without leaking
# relay or driver credentials).
_ENV_LAYER_KEYS = (
    "PROJECT_ROOT",
    "HR_ENVIRONMENT",
    "PYTHONPATH",
    "VIRTUAL_ENV",
    "NODE_PATH",
    "LD_LIBRARY_PATH",
)
_TURN_SHELL_KEYS = (
    "HR_IMAGE_BASE_URL",
    "HR_IMAGE_KEY",
    "HR_IMAGE_MODEL",
    "HR_API_URL",
    "HR_INNER_HARNESS",
    "HR_CALIBRATION_TOKEN",
    "OFFICECLI_RESIDENT_FLUSH",
)


def _positive_int(val) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        n = int(val)
    except (TypeError, ValueError):
        return None
    return n if n >= 1 else None


def _nonneg_int(val) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        n = int(val)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _job_server(s: dict) -> dict:
    """Serialize one MCP server entry for the driver (matching vimax_backend._job_server)."""
    out = {
        "name": str(s.get("name") or s.get("id") or "mcp"),
        "url": str(s.get("url") or ""),
        "transport": str(s.get("transport") or ""),
        "enabled": s.get("enabled", True) is not False,
        "disabled_tools": [str(t) for t in (s.get("disabled_tools") or s.get("disabledTools") or [])],
    }
    if not out["url"]:
        args = s.get("args")
        env = s.get("env")
        out.update(
            command=str(s.get("command") or ""),
            args=list(args) if isinstance(args, list) else [],
            env={str(k): str(v) for k, v in env.items()} if isinstance(env, dict) else {},
        )
    return out


def _exec_env_keys(env: dict, caller_keys: list[str] | tuple = (), env_secret: list[str] | tuple = ()) -> list[str]:
    """Names of non-secret env vars the driver forwards into DeepTutor's `exec` tool."""
    secrets = {str(k) for k in (env_secret or ()) if k}
    link = str(env.get("HR_ENVIRONMENT") or "").strip()
    keys: list[str] = []
    for k in _ENV_LAYER_KEYS:
        if link and env.get(k) and k not in secrets and k not in keys:
            keys.append(k)
    for k in caller_keys or ():
        ks = str(k)
        if ks and ks not in secrets and env.get(ks) is not None and ks not in keys:
            keys.append(ks)
    for k in _TURN_SHELL_KEYS:
        if env.get(k) and k not in secrets and k not in keys:
            keys.append(k)
    return keys


def _bad_request(msg: str):
    from fastapi import HTTPException
    raise HTTPException(400, msg)


def build(
    provider,
    auth,
    model,
    prompt,
    cwd,
    env,
    *,
    relay,
    driver_cmd,
    resume_session_id=None,
    mcp_servers=None,
    tools_disabled=None,
    max_turns=None,
    timeout_seconds=None,
    agent_doc="",
    skills=None,
    input_requests=False,
    autonomous=False,
    caller_keys=(),
    env_secret=(),
    metadata=None,
):
    """Build one DeepTutor turn command line with its job serialized in the environment."""
    pr = provider or "openai-api"
    if pr not in PROVIDERS:
        _bad_request(f"unknown deeptutor provider '{pr}' (one of {sorted(PROVIDERS)})")
    if not auth.api_key or not auth.base_url:
        _bad_request("deeptutor needs a base_url and an API key (none configured)")

    relay_base, token = relay(auth.base_url, auth.api_key)
    for name in _ENV_OFF:
        env.pop(name, None)
    env[BASE_ENV] = relay_base
    env[KEY_ENV] = token

    meta = metadata.get("deeptutor") if isinstance(metadata, dict) and isinstance(metadata.get("deeptutor"), dict) else {}
    exploration_budget = _positive_int(meta.get("exploration_budget"))
    settlement_budget = _nonneg_int(meta.get("settlement_budget"))

    servers = [
        _job_server(s)
        for s in (mcp_servers or [])
        if isinstance(s, dict) and (s.get("url") or s.get("command"))
    ]
    job = {
        "cwd": cwd,
        "model": model,
        "prompt": prompt,
        "resume_session_id": resume_session_id or "",
        "mcp_servers": servers,
        "input_requests": bool(input_requests) and not autonomous,
        "autonomous": bool(autonomous),
        "tools_disabled": [str(t) for t in (tools_disabled or []) if t],
        "max_turns": _positive_int(max_turns),
        "exploration_budget": exploration_budget,
        "settlement_budget": settlement_budget,
        "timeout_seconds": timeout_seconds,
        "agent_doc": agent_doc or "",
        "exec_env_keys": _exec_env_keys(env, caller_keys, env_secret),
        "skills": [
            {
                "name": str(s.get("name") or ""),
                "desc": str(s.get("desc") or ""),
                "entry": str(s.get("entry") or ""),
                **({"title": t} if (t := str(s.get("title") or "").strip()) else {}),
            }
            for s in (skills or [])
            if isinstance(s, dict)
        ],
    }
    return driver_cmd(PYTHON, DRIVER, job, env)


def state_path(cwd: str, sid: str) -> pathlib.Path:
    return pathlib.Path(cwd) / ".harness" / "deeptutor" / sid / "state.json"


def session_present(cwd: str, cmd: list, sid: str) -> bool:
    """Whether a prior DeepTutor session exists in this workspace (_SESSION_PRESENT probe)."""
    del cmd
    if not _SID_RE.fullmatch(sid or ""):
        return False
    try:
        doc = json.loads(state_path(cwd, sid).read_text(encoding="utf-8"))
        return isinstance(doc, dict) and isinstance(doc.get("messages"), list)
    except (OSError, ValueError):
        return False
