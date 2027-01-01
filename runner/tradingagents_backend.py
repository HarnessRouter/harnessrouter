"""TradingAgents uses the runner's Chat Completions relay and one history per session."""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import tempfile
from urllib.parse import unquote

from vimax_backend import _job_server

PROVIDERS = {"openai", "openai-api", "tokenrouter"}
DEFAULT_MODEL = os.environ.get("TRADINGAGENTS_DEFAULT_MODEL", "gpt-5.5")
BUNDLE = os.environ.get("HR_TRADINGAGENTS_BUNDLE", "/data/agent-tools/tradingagents/driver.cjs")
DRIVER = str(pathlib.Path(__file__).with_name("tradingagents_driver.py"))
_SESSION = re.compile(r"[A-Za-z0-9_-]{1,80}")
_MAX_HISTORY = 16 * 1024 * 1024
# The market data service a person can add a key for. The key stays in the runner: the driver and its Node process
# run as the same user as the agent's commands.
DATA_KEY = "TAURIC_API_KEY"
DATA_BASE = "https://api.tauric.ai"
_SEGMENT = re.compile(r"[A-Za-z0-9._~:!$&'()*+,;=@%-]+")


def data_request(method, path):
    """The requests the data client makes: reads, and one POST that reads many quotes."""
    first, *parts = path.split("/")
    if first or len(parts) < 2 or parts[0] != "v1":
        return False
    for part in parts:
        plain = unquote(part)
        if not _SEGMENT.fullmatch(part) or plain in (".", "..") or "/" in plain or "\\" in plain:
            return False
    return method == "GET" or (method == "POST" and path == "/v1/quotes")


def build(provider, auth, model, prompt, cwd, env, *, relay, driver_cmd, resume_session_id=None,
          mcp_servers=None, tools_disabled=None, timeout_seconds=None, agent_doc="", skills=None,
          input_requests=False, shell=None, autonomous=False, max_turns=None, data_relay=None):
    from fastapi import HTTPException

    if (provider or "openai-api") not in PROVIDERS or not auth.api_key or not auth.base_url or not model:
        raise HTTPException(400, "TradingAgents needs a Chat Completions connection and a model")
    if resume_session_id and not _SESSION.fullmatch(resume_session_id):
        raise HTTPException(400, "Invalid TradingAgents session id")
    if not os.path.isfile(BUNDLE):
        raise HTTPException(503, "TradingAgents is not installed")

    base, token = relay(auth.base_url, auth.api_key)
    # The runner locates this turn's usage and served model by the placeholder in env.
    env["HR_TRADINGAGENTS_TOKEN"] = token
    data_key = (env.pop(DATA_KEY, "") or "").strip()
    secret = DATA_KEY in ((shell or {}).get("withhold") or [])
    job = {
        "data_base": data_relay(DATA_BASE, data_key, data_request) if data_key and secret else "",
        "data_key_plain": bool(data_key) and not secret,
        "cwd": str(cwd), "model": model, "prompt": prompt, "bundle": BUNDLE, "relay_base": base,
        "resume_session_id": resume_session_id or "", "timeout_seconds": timeout_seconds,
        "agent_doc": agent_doc or "", "skills": skills or [], "shell": shell or {},
        "input_requests": bool(input_requests) and not autonomous, "autonomous": bool(autonomous),
        "tools_disabled": tools_disabled or [], "max_turns": max_turns,
        "mcp_servers": [_job_server(s) for s in mcp_servers or []
                        if isinstance(s, dict) and (s.get("url") or s.get("command"))],
    }
    return driver_cmd(sys.executable, DRIVER, job, env)


def history_path(cwd, sid):
    if not _SESSION.fullmatch(sid):
        raise ValueError("Invalid TradingAgents session id")
    path = pathlib.Path(cwd).resolve() / ".harness" / "tradingagents" / f"{sid}.json"
    if path.resolve() != path:
        raise ValueError("Linked TradingAgents history")
    return path


def load_session(cwd, sid):
    path = history_path(cwd, sid)
    if not path.is_file() or path.stat().st_size > _MAX_HISTORY:
        raise ValueError("Missing or oversized TradingAgents history")
    saved = json.loads(path.read_bytes())
    messages = saved.get("messages") if isinstance(saved, dict) else saved
    records = saved.get("records", []) if isinstance(saved, dict) else []
    if not isinstance(records, list) or any(
        not isinstance(row, dict) or row.get("id") != f"e{i}" for i, row in enumerate(records, 1)
    ):
        raise ValueError("Invalid TradingAgents evidence")
    if not isinstance(messages, list) or not messages or not all(
        isinstance(m, dict) and m.get("role") in ("assistant", "user", "tool") for m in messages
    ):
        raise ValueError("Invalid TradingAgents history")
    return messages, records


def load_history(cwd, sid):
    return load_session(cwd, sid)[0]


def session_present(cwd, cmd, sid):
    try:
        load_history(cwd, sid)
    except (OSError, ValueError, RuntimeError):
        return False
    return True


def save_history(cwd, sid, messages, records=()):
    path = history_path(cwd, sid)
    path.parent.mkdir(parents=True, exist_ok=True)
    saved = messages
    if records:
        # A session can move to another runner. Keep local evidence IDs and previews only.
        saved = {"messages": messages, "records": [
            {k: v for k, v in row.items() if k != "payload"} if row.get("local_only") else row
            for row in records
        ]}
    data = json.dumps(saved, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(data) > _MAX_HISTORY:
        raise ValueError("Oversized TradingAgents history")
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = pathlib.Path(stream.name)
    try:
        with stream:
            stream.write(data)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
