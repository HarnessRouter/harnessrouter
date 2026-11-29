"""The realtime base: a text turn on a realtime speech model (runner/realtime_driver.py is the turn).

What the runner needs to know about it, kept in one place: its providers and default model, the
venv its driver runs in, how one turn's job is built, and how the session is found again.

The model is reached over a WebSocket, which the relay does not forward. So the turn's relay route
carries ONE call, the provider's own client-secret mint (`POST …/realtime/client_secrets`), and the
driver opens the socket itself with the secret that call answers. The route is registered to
forward that call and no other, and the relay makes it itself, once: the body is mint_body() for the
turn's model, whatever the caller sent. A sandbox holding its placeholder can mint one session
secret, for the model of its turn and for SECRET_TTL_S, and nothing else on the connection's key.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import urllib.parse

# Azure OpenAI is the one provider measured (Realtime Harness design §1.7, gpt-realtime-2.1). OpenAI
# speaks the same wire and is added when it has a measured column.
PROVIDERS = {"azure"}
# The name the gateway sends on the turn: its wiring table's value for an Azure OpenAI connection, sent as it
# is (app.py's turn body carries conn["provider"]; _RUNNER_VENDOR is used only to look up model tables), the
# same name every other base's Azure turn carries. "azure-foundry" is the connection's own vendor name: a
# caller that sends it means the same provider.
PROVIDER_ALIASES = {"azure-foundry": "azure"}
DEFAULT_MODEL = "gpt-realtime-2.1"
PYTHON = os.environ.get("HR_REALTIME_PYTHON", "/data/agent-tools/realtime-venv/bin/python")
DRIVER = str(pathlib.Path(__file__).with_name("realtime_driver.py"))
MINT_PATH = "/realtime/client_secrets"
# what the turn's relay route forwards, and nothing else: (method, path under the connection's base)
ROUTE_ONLY = (("POST", MINT_PATH),)
# How long a minted secret may START a session. The driver opens it at once.
SECRET_TTL_S = 120
_SID_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")          # fullmatch: `$` would let a trailing newline through


def mint_body(model: str) -> bytes:
    """The client-secret request the relay sends for a turn: a secret for the turn's model (on
    Azure, its deployment) that must start a session within SECRET_TTL_S. Built by the relay from
    the turn, never taken from the caller: the placeholder is in a sandbox for the length of a turn,
    and a body of the caller's could ask for any deployment on the resource, for any lifetime."""
    return json.dumps({"expires_after": {"anchor": "created_at", "seconds": SECRET_TTL_S},
                       "session": {"type": "realtime", "model": model}}).encode()


def socket_url(base_url: str, model: str) -> str:
    """The model's WebSocket address on the connection's base: the same host and path, the socket's
    scheme, `/realtime`, and the model (on Azure, the deployment). "" when the base is not a web
    address with a host, so a connection with nothing to dial is refused before a process starts."""
    try:
        u = urllib.parse.urlsplit((base_url or "").strip())
    except ValueError:
        return ""
    scheme = {"https": "wss", "http": "ws"}.get(u.scheme.lower())
    if not scheme or not u.hostname:
        return ""
    return urllib.parse.urlunsplit((scheme, u.netloc, u.path.rstrip("/") + "/realtime",
                                    urllib.parse.urlencode({"model": model}), ""))


def build(provider, auth, model, prompt, cwd, env, *, relay, driver_cmd, resume_session_id=None,
          mcp_servers=None, tools_disabled=None, max_turns=None, timeout_seconds=None, agent_doc="",
          partial=False, skills=None):
    """One realtime turn's command line, its job in the environment (driver_cmd).

    `relay(base_url, api_key, model) -> (relay base, placeholder)` registers the turn's route, which
    mints for that model and no other. The driver
    is handed the placeholder and the relay's address for the mint, and the provider's own address
    for the socket, which carries no credential. The harness's instructions travel in the job: this
    base reads no workspace file (the systemone precedent)."""
    from fastapi import HTTPException
    pr = PROVIDER_ALIASES.get(provider or "azure", provider or "azure")
    if pr not in PROVIDERS:
        raise HTTPException(400, f"unknown realtime provider '{pr}' (one of {sorted(PROVIDERS)})")
    if not auth.api_key or not auth.base_url:
        raise HTTPException(400, "realtime needs a base_url and an API key (none configured)")
    ws = socket_url(auth.base_url, model)
    if not ws:
        raise HTTPException(400, "realtime needs a base_url that is a web address")
    relay_base, token = relay(auth.base_url, auth.api_key, model)
    env["HR_REALTIME_KEY"] = token          # the placeholder; the route is found by it, and holds no tap
    job = {"cwd": cwd, "model": model, "prompt": prompt, "provider": pr,
           "mint_url": relay_base.rstrip("/") + MINT_PATH, "api_key": token, "ws_url": ws,
           "resume_session_id": resume_session_id or "",
           "mcp_servers": [s for s in (mcp_servers or []) if isinstance(s, dict) and (s.get("url") or s.get("command"))],
           "tools_disabled": [str(t) for t in (tools_disabled or []) if t],
           # the cap the runner enforces on the turn, which the driver ends itself before
           "max_turns": max_turns, "timeout_seconds": timeout_seconds,
           "agent_doc": agent_doc or "", "partial": bool(partial),
           # what the runner wrote into the workspace for this turn (server.py _write_skills): each
           # skill's name, its description and its SKILL.md's path. The files stay in the workspace.
           "skills": [{"name": str(s.get("name") or ""), "desc": str(s.get("desc") or ""),
                       "entry": str(s.get("entry") or "")} for s in (skills or []) if isinstance(s, dict)]}
    return driver_cmd(PYTHON, DRIVER, job, env)


def session_present(cwd: str, cmd: list, sid: str) -> bool:
    """Whether the session a turn was asked to continue is in this workspace (the runner's
    _SESSION_PRESENT probe): its items file, the only place the conversation exists."""
    del cmd
    if not _SID_RE.fullmatch(sid or ""):
        return False
    path = pathlib.Path(cwd) / ".harness" / "realtime" / sid / "items.json"
    try:
        return isinstance(json.loads(path.read_text(encoding="utf-8")), list)
    except (OSError, ValueError):
        return False


def route_allows(flags: dict, method: str, tail: str) -> bool:
    """Whether a route forwards this request: a route with `only` forwards the (method, path)
    pairs it names and nothing else; a route without it forwards as it always did. The path is
    compared without its query string."""
    only = flags.get("only")
    if not only:
        return True
    return (method.upper(), tail.split("?", 1)[0]) in {(m.upper(), p) for m, p in only}
