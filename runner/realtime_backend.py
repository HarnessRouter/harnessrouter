"""The realtime base: a text turn on a realtime speech model (runner/realtime_driver.py is the turn).

What the runner needs to know about it, kept in one place: its providers and default model, the
venv its driver runs in, how one turn's job is built, and how the session is found again.

The model is reached over a WebSocket, which the relay does not forward. So the turn's relay route
carries ONE call, the provider's own client-secret mint (`POST …/realtime/client_secrets`), and the
driver opens the socket itself with the secret that call answers. The route is registered to
forward that call and no other, and the relay makes it itself, once: the body is mint_body() for the
turn's model, whatever the caller sent. A sandbox holding its placeholder can mint one session
secret, for the model of its turn and for SECRET_TTL_S, and nothing else on the connection's key.

Two providers, each with its own mint and its own socket:

  azure    Azure OpenAI's client-secret mint (POST …/realtime/client_secrets, the key as a bearer), and the
           OpenAI realtime wire on the resource (…/realtime?model=<deployment>).
  google   Gemini Live: an ephemeral token (POST /v1beta/auth_tokens, the key in x-goog-api-key) for one
           session of the turn's model, which opens the Live API's constrained method. The key's own base is the
           OpenAI-compatible one (…/v1beta/openai); the mint and the socket are on the same host.
"""
from __future__ import annotations

import datetime
import json
import os
import pathlib
import re
import time
import urllib.parse

# The providers measured: Azure OpenAI (Realtime Harness design §1.7, gpt-realtime-2.1) and Gemini Live on a
# Google AI Studio key (design §1.8, gemini-3.8-live). OpenAI speaks Azure's wire and is added when it has a
# measured column.
PROVIDERS = {"azure", "google"}
# The name the gateway sends on the turn: its wiring table's value for the connection, sent as it is (app.py's
# turn body carries conn["provider"]; _RUNNER_VENDOR is used only to look up model tables), the same name every
# other base's turn carries. "azure-foundry" is an Azure connection's own vendor name and "gemini" the wire's: a
# caller that sends either means the same provider.
PROVIDER_ALIASES = {"azure-foundry": "azure", "gemini": "google"}
DEFAULT_MODEL = "gpt-realtime-2.1"
PYTHON = os.environ.get("HR_REALTIME_PYTHON", "/data/agent-tools/realtime-venv/bin/python")
DRIVER = str(pathlib.Path(__file__).with_name("realtime_driver.py"))
MINT_PATH = "/realtime/client_secrets"
# what the turn's relay route forwards, and nothing else: (method, path under the connection's base)
ROUTE_ONLY = (("POST", MINT_PATH),)
# Gemini Live's mint, under the API's version root on the key's host (the route's base for a google turn)
GEMINI_MINT_PATH = "/auth_tokens"
GEMINI_ROUTE_ONLY = (("POST", GEMINI_MINT_PATH),)
GEMINI_SOCKET_PATH = "/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContentConstrained"
# How long a minted secret may START a session. The driver opens it at once.
SECRET_TTL_S = 120
# How long a Gemini token's session takes messages: a turn's whole length, at most (Google's own default).
GEMINI_SESSION_S = 1800
_SID_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")          # fullmatch: `$` would let a trailing newline through


def mint_body(model: str, provider: str = "azure", now: float | None = None) -> bytes:
    """The mint the relay sends for a turn, built by the relay from the turn, never taken from the caller: the
    placeholder is in a sandbox for the length of a turn, and a body of the caller's could ask for any model on
    the key, for any lifetime.

    azure: a client secret for the turn's model (its deployment) that must start a session within SECRET_TTL_S.
    google: an ephemeral token for ONE session (`uses: 1`) that must start within SECRET_TTL_S, takes messages for
        GEMINI_SESSION_S, and runs the turn's model whatever the session's setup names (`fieldMask: model`)."""
    if provider == "google":
        t = time.time() if now is None else now

        def at(x: float) -> str:
            return datetime.datetime.fromtimestamp(x, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return json.dumps({"uses": 1, "expireTime": at(t + GEMINI_SESSION_S), "newSessionExpireTime": at(t + SECRET_TTL_S),
                           "bidiGenerateContentSetup": {"model": f"models/{model}"}, "fieldMask": "model"}).encode()
    return json.dumps({"expires_after": {"anchor": "created_at", "seconds": SECRET_TTL_S},
                       "session": {"type": "realtime", "model": model}}).encode()


def mint_path(provider: str = "azure") -> str:
    return GEMINI_MINT_PATH if provider == "google" else MINT_PATH


def route_only(provider: str = "azure") -> tuple:
    return GEMINI_ROUTE_ONLY if provider == "google" else ROUTE_ONLY


def mint_headers(provider: str, key: str) -> dict:
    """The key, as the provider takes it on the mint: Azure as a bearer, Google in x-goog-api-key."""
    return {"x-goog-api-key": key} if provider == "google" else {"authorization": f"Bearer {key}"}


def _origin(base_url: str) -> tuple[str, str]:
    """(scheme, host[:port]) of a connection's base; ("", "") when it is not a web address with a host."""
    try:
        u = urllib.parse.urlsplit((base_url or "").strip())
    except ValueError:
        return "", ""
    if u.scheme.lower() not in ("https", "http") or not u.hostname:
        return "", ""
    return u.scheme.lower(), u.netloc


def gemini_mint_base(base_url: str) -> str:
    """The Live API's version root on the key's host, where its token mint is: the route's base for a google
    turn. "" for a base that is not a web address."""
    scheme, host = _origin(base_url)
    return f"{scheme}://{host}/v1beta" if host else ""


def gemini_socket_url(base_url: str) -> str:
    """The Live API's constrained method on the key's host: what an ephemeral token opens."""
    scheme, host = _origin(base_url)
    return f"{'wss' if scheme == 'https' else 'ws'}://{host}{GEMINI_SOCKET_PATH}" if host else ""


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


# What a setup on this base may say of its model's context (the Realtime Harness's own fields, 0.4.8 and 0.4.9):
# when_context_is_full is one of CONTEXT_FULL, each size a whole number in its range. The gateway validated them when the
# setup was written; this keeps anything else off the job, so a value the harness would refuse never fails a turn.
CONTEXT_FULL = ("end_call", "drop_oldest")
CONTEXT_SIZES = {"context_window_tokens": (1, None), "context_reserve_percent": (1, 99),
                 "context_target_percent": (1, 99)}


def context_of(context) -> dict:
    """The turn's context settings as the job carries them: when_context_is_full and each size the setup gives, each
    only when it is one the harness takes; {} for none."""
    if not isinstance(context, dict):
        return {}
    out: dict = {}
    full = context.get("when_context_is_full")
    if isinstance(full, str) and full in CONTEXT_FULL:
        out["when_context_is_full"] = full
    for field, (least, most) in CONTEXT_SIZES.items():
        v = context.get(field)
        if isinstance(v, int) and not isinstance(v, bool) and v >= least and (most is None or v <= most):
            out[field] = v
    return out


def build(provider, auth, model, prompt, cwd, env, *, relay, driver_cmd, resume_session_id=None,
          mcp_servers=None, tools_disabled=None, max_turns=None, timeout_seconds=None, agent_doc="",
          partial=False, skills=None, shell=None, input_requests=False, autonomous=False, context=None):
    """One realtime turn's command line, its job in the environment (driver_cmd).

    `relay(base_url, api_key, model) -> (relay base, placeholder)` registers the turn's route, which
    mints for that model and no other. The driver
    is handed the placeholder and the relay's address for the mint, and the provider's own address
    for the socket, which carries no credential. The harness's instructions travel in the job: this
    base reads no workspace file (the systemone precedent).

    `shell` is the runner's word on run_command (realtime_shell.py): {"on": the turn runs in a sandbox and a command
    can be kept off the network, "why": the reason when not, "withhold": the setup's variables whose values came from a
    secret reference, which a command's environment leaves out}. Without it the driver offers no shell.

    `input_requests` is the gateway's word that the turn takes a question for the person (UHP Tasks §3.2): the driver
    then offers `ask_user`, and its call ends the turn on the question. `autonomous` is the owner's word that it takes
    none (contract §4): the driver offers no `ask_user` and tells the model to choose for itself.

    `context` is the setup's word on its model's context, as the gateway sends a call's (context_of): the driver hands
    it to the Realtime Harness as the turn's own configuration. None, or a setup that gives none, sends nothing, and
    the harness keeps its own."""
    from fastapi import HTTPException
    pr = PROVIDER_ALIASES.get(provider or "azure", provider or "azure")
    if pr not in PROVIDERS:
        raise HTTPException(400, f"unknown realtime provider '{pr}' (one of {sorted(PROVIDERS)})")
    if not auth.api_key or not auth.base_url:
        raise HTTPException(400, "realtime needs a base_url and an API key (none configured)")
    if pr == "google":
        ws, mint_base = gemini_socket_url(auth.base_url), gemini_mint_base(auth.base_url)
    else:
        ws, mint_base = socket_url(auth.base_url, model), auth.base_url
    if not ws:
        raise HTTPException(400, "realtime needs a base_url that is a web address")
    # Azure's route keeps the call it always made; a google route says its provider, so it mints a token
    relay_base, token = (relay(mint_base, auth.api_key, model, provider=pr) if pr == "google"
                         else relay(mint_base, auth.api_key, model))
    env["HR_REALTIME_KEY"] = token          # the placeholder; the route is found by it, and holds no tap
    job = {"cwd": cwd, "model": model, "prompt": prompt, "provider": pr,
           "mint_url": relay_base.rstrip("/") + mint_path(pr), "api_key": token, "ws_url": ws,
           "resume_session_id": resume_session_id or "",
           "mcp_servers": [s for s in (mcp_servers or []) if isinstance(s, dict) and (s.get("url") or s.get("command"))],
           "tools_disabled": [str(t) for t in (tools_disabled or []) if t],
           # the cap the runner enforces on the turn, which the driver ends itself before
           "max_turns": max_turns, "timeout_seconds": timeout_seconds,
           "agent_doc": agent_doc or "", "partial": bool(partial),
           # what the runner wrote into the workspace for this turn (server.py _write_skills): each
           # skill's name, description, SKILL.md path, and optional Settings title. The files stay in the workspace.
           "skills": [{"name": str(s.get("name") or ""), "desc": str(s.get("desc") or ""),
                       "entry": str(s.get("entry") or ""),
                       **({"title": t} if (t := str(s.get("title") or "").strip()) else {})}
                      for s in (skills or []) if isinstance(s, dict)],
           # ask_user, which ends the turn on a question (realtime_driver.AskTool), and its opposite
           "input_requests": bool(input_requests) and not autonomous, "autonomous": bool(autonomous)}
    ctx = context_of(context)
    if ctx:
        job["context"] = ctx
    if shell is not None:
        job["shell"] = {"on": bool(shell.get("on")), "why": str(shell.get("why") or ""),
                        "withhold": [str(n) for n in shell.get("withhold") or [] if n]}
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
