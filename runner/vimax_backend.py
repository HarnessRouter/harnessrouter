"""The vimax base: a turn of ViMax's agent loop (runner/vimax_driver.py is the turn).

ViMax (github.com/HKUDS/ViMax, MIT) plans and renders a film from an idea, a script or a novel. Its
loop asks a model which of its tools to run next: its own file, memory and todo tools, and three that
each run a whole pipeline (narrative planning, novel planning, render). Novel planning is not offered
on this base (see the driver).

What the runner needs to know about it, kept in one place: its providers and default model, the venv
its driver runs in and where ViMax's source is, how one turn's job is built, and how the session is
found again.

THE MODEL. ViMax's own client speaks OpenAI chat completions to the address in VIMAX_LLM_BASE_URL with
the key in VIMAX_LLM_API_KEY, and the planning pipelines inside its tools read the same two. Both get
the loopback relay and its placeholder, in the ENVIRONMENT, where the runner finds the turn's route
(_relay_served_model, _relay_usage): ViMax reports no usage of its own, so the relay's count of what
the provider said is the turn's.

IMAGES AND VIDEO COME FROM THE GATEWAY'S MEDIA SERVER, when the harness has it connected
(runner/vimax_media.py). ViMax's own generators reach providers this instance holds no connection
for, and its image and video keys fall back to the model's key, which here is the relay's
placeholder, so they are never built. The media server's address and the turn's credential for it
travel in the job, as every MCP server's do for a driver base. Without the media server a render ends
with a sentence and nothing is sent anywhere.
"""
from __future__ import annotations

import json
import os
import pathlib
import re

import vimax_media

# The providers ViMax's client can be pointed at: OpenAI chat completions on a base address.
# The runner's provider names for the connections it is wired to (gateway _INTEGRATION_WIRING): ViMax's client always
# talks to the runner's relay, which reaches Anthropic and Azure on their chat-completions routes as it does for kimi,
# jiuwenswarm and fx (0.46.0 matrix, 2026-12-15); Google's OpenAI-compatible address arrives as openai-api.
PROVIDERS = {"openai", "openai-api", "tokenrouter", "anthropic", "azure"}
# gpt-5.5, ViMax's own default (its DEFAULT_LLM_MODEL) and the gateway catalog's for this base, not the
# newest GPT: ViMax sends function tools over chat completions, and gpt-6.1-sol refused that request on
# TokenRouter (measured 2026-12-02; the gateway's catalog has the refusal). gpt-5.5 takes it there and
# on Vercel (measured 2026-12-09).
DEFAULT_MODEL = os.environ.get("VIMAX_DEFAULT_MODEL", "gpt-5.5")
PYTHON = os.environ.get("HR_VIMAX_PYTHON", "/data/agent-tools/vimax-venv/bin/python")
# Where ViMax's code is, when it is not the package installed in that venv: "" by default, and the
# driver finds the installed one itself (vimax_driver.source_dir). An operator who runs a source tree
# names it here.
SRC = os.environ.get("HR_VIMAX_SRC", "")
DRIVER = str(pathlib.Path(__file__).with_name("vimax_driver.py"))
# What a turn says when the system ended it, or a step of it, for want of memory.
OUT_OF_MEMORY = ("This turn was stopped before it finished, most likely because the work needed more memory than this task "
                 "has. Everything already made is kept in this task's files, finished clips included. Ask to continue, "
                 "and it goes on from them.")
_SID_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")          # fullmatch: `$` would let a trailing newline through
# ViMax's own switches a harness's environment must not carry into the turn: its shell tool is off on
# this base, and a second key would be sent to whatever address a workspace file names.
# ViMax's own trees in the workspace, which the runner keeps off the list of what a turn produced
# (server.py _git_exclude): its working tree, where a film's files lie among the records ViMax keeps
# for itself, and its session index, plan and memory. They stay in the session and ride its
# checkpoint. What of a film is for the person is copied out to `films/` by the driver
# (vimax_products.py), and that is what a turn hands back.
OWN_FILES = [".working_dir/", ".vimax/"]
# What the turn's relay route is asked to do (server._hermes_relay_route).
#   stream_usage: the planning pipelines inside ViMax's tools call the model through a client of their own, and a
#     streamed call of theirs would otherwise carry no usage to count.
#   chat_cache: ViMax drives every model through OpenAI chat and sets no cache breakpoint, so a Claude model read
#     nothing from cache on any of its twelve rows of the support matrix and each call of a turn paid for its whole
#     prompt. The relay sets the two breakpoints it sets for the other chat bases, for a Claude id only and only
#     where the upstream was measured to read them back.
# image_media_types: ViMax names its frames .png and the driver hands it a JPEG of a large picture, so the relay
# declares each inline picture as what its bytes are (Anthropic refuses a mismatch; 0.46.0-rc.1, 2026-12-15).
RELAY_FLAGS = {"stream_usage": True, "chat_cache": True, "image_media_types": True}
# One thread each for the libraries under ViMax that start as many as the machine has processors: a session has one
# whatever the machine says, and every thread holds memory (vimax_join.THREADS is ffmpeg's).
_ONE_THREAD = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OPENCV_FOR_THREADS_NUM", "OPENCV_FFMPEG_THREADS")
_ENV_OFF = ("VIMAX_ENABLE_RUN_SHELL", "VIMAX_API_KEY", "VIMAX_IMAGE_API_KEY", "VIMAX_VIDEO_API_KEY",
            "VIMAX_EMBEDDING_API_KEY", "VIMAX_RERANKER_API_KEY")


def build(provider, auth, model, prompt, cwd, env, *, relay, driver_cmd, resume_session_id=None,
          mcp_servers=None, tools_disabled=None, timeout_seconds=None, agent_doc="", skills=None,
          input_requests=False, shell=None, autonomous=False):
    """One ViMax turn's command line, its job in the environment (driver_cmd).

    `shell` is the runner's word on whether a command may run on this turn (server.py _shell_policy,
    with the names of the setup's secret variables to withhold); without it the driver offers none.

    `relay(base_url, api_key) -> (relay base, placeholder)` registers the turn's route. The harness's
    instructions travel in the job: ViMax builds its own system prompt, and the driver adds them to it
    as one more part, so nothing here reads a workspace file for them.

    `input_requests`: the turn takes a question for the person (ask_user, built into the driver). `autonomous`: it
    takes none, by the owner's word (contract §4), and the driver tells the model to choose for itself."""
    from fastapi import HTTPException
    pr = provider or "openai-api"
    if pr not in PROVIDERS:
        raise HTTPException(400, f"unknown vimax provider '{pr}' (one of {sorted(PROVIDERS)})")
    if not auth.api_key or not auth.base_url:
        raise HTTPException(400, "vimax needs a base_url and an API key (none configured)")
    relay_base, token = relay(auth.base_url, auth.api_key)
    for name in _ENV_OFF:
        env.pop(name, None)
    for name in _ONE_THREAD:
        env.setdefault(name, "1")
    env["VIMAX_LLM_BASE_URL"] = relay_base
    env["VIMAX_LLM_API_KEY"] = token          # the placeholder; the route is found by it
    env["VIMAX_LLM_MODEL"] = model
    # The media server is the one MCP server this base uses, and it is the driver that calls it, not
    # ViMax's model: its address and the turn's credential for it go in the job (which travels in the
    # process's environment), and it is not listed with the servers the turn runs without.
    media = vimax_media.find_server(mcp_servers)
    others = [s for s in (mcp_servers or []) if isinstance(s, dict) and (s.get("url") or s.get("command"))
              and not (media and vimax_media.find_server([s]))]
    job = {"cwd": cwd, "src": SRC, "model": model, "prompt": prompt,
           "resume_session_id": resume_session_id or "",
           "media": media,
           # The harness's other servers, whose tools the driver adds to ViMax's own (vimax_tools.py). The
           # address is the runner's relay, which holds the credential, so `auth` and `headers` stay here.
           # A server that runs as a command has no address: its command, its arguments and its own env go
           # in the job, and the driver starts it (an SSE server arrives as one: server.py _BRIDGED_TRANSPORTS).
           "mcp_servers": [_job_server(s) for s in others],
           # whether the turn takes a question for the person (ask_user, built into the driver), and whether
           # the owner switched asking off
           "input_requests": bool(input_requests) and not autonomous, "autonomous": bool(autonomous),
           "tools_disabled": [str(t) for t in (tools_disabled or []) if t],
           "timeout_seconds": timeout_seconds, "agent_doc": agent_doc or "",
           # what the runner wrote into the workspace for this turn (server.py _write_skills): each
           # skill's name, description, SKILL.md path, and optional Settings title, as the Realtime
           # base's job carries them (the driver reads them with the same module, vimax_skills.py)
           "skills": [{"name": str(s.get("name") or ""), "desc": str(s.get("desc") or ""),
                       "entry": str(s.get("entry") or ""),
                       **({"title": t} if (t := str(s.get("title") or "").strip()) else {})}
                      for s in (skills or []) if isinstance(s, dict)]}
    if shell is not None:
        job["shell"] = {"on": bool(shell.get("on")), "why": str(shell.get("why") or ""),
                        "withhold": [str(n) for n in shell.get("withhold") or [] if n]}
    return driver_cmd(PYTHON, DRIVER, job, env)


def _job_server(s: dict) -> dict:
    """One of the harness's servers as the driver reads it: its name, address, transport, whether it is on and
    its disabled tools; and, for one with no address, its command, arguments and env as given."""
    out = {"name": str(s.get("name") or s.get("id") or "mcp"), "url": str(s.get("url") or ""),
           "transport": str(s.get("transport") or ""), "enabled": s.get("enabled", True) is not False,
           "disabled_tools": [str(t) for t in (s.get("disabled_tools") or s.get("disabledTools") or [])]}
    if not out["url"]:
        args = s.get("args")
        env = s.get("env")
        out.update(command=str(s.get("command") or ""),
                   args=list(args) if isinstance(args, list) else [],
                   env={str(k): str(v) for k, v in env.items()} if isinstance(env, dict) else {})
    return out


def history_path(cwd: str, sid: str) -> pathlib.Path:
    return pathlib.Path(cwd) / ".harness" / "vimax" / sid / "history.json"


def session_present(cwd: str, cmd: list, sid: str) -> bool:
    """Whether the session a turn was asked to continue is in this workspace (the runner's
    _SESSION_PRESENT probe): its history file, the only place the conversation exists between turns."""
    del cmd
    if not _SID_RE.fullmatch(sid or ""):
        return False
    try:
        return isinstance(json.loads(history_path(cwd, sid).read_text(encoding="utf-8")), list)
    except (OSError, ValueError):
        return False
