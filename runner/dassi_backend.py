"""The dassi base: a turn of Dassi's browser agent (runner/dassi_driver.py is the turn).

Dassi (dassi.ai, Omnify Labs) works in a real browser tab: it reads the page, clicks, types, and answers or makes files. Its
standalone build is a Chromium extension that takes its model from whoever starts it. The build is free to use and may not be
passed on, so no image of ours holds it: the start script downloads it from its makers' release page, by name, when an operator
lists this base.

What the runner needs to know about it, kept in one place: its providers and default model, where the extension and Chromium
are, how one turn's job is built, and how the conversation is found again.

THE MODEL. The extension speaks OpenAI chat completions. It is given an address of the driver's own, and the driver goes to the
turn's loopback relay with the placeholder, which reaches it with the rest of the job over stdin: the browser runs as the same
user and could read an environment. The runner keeps the placeholder in the turn's env, where it finds the turn's route
(_relay_served_model, _relay_usage), and leaves that one variable out of what it starts (RUNNER_ONLY). Dassi reports no usage of its own, so the relay's count of what the provider said is the turn's.

WHAT IT RUNS WITHOUT. The standalone build has no MCP servers and no skills. The harness's instructions go in front of
every message, because each one is a new Dassi task.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import stat

PROVIDERS = {"openai", "openai-api", "tokenrouter", "anthropic", "azure"}
DEFAULT_MODEL = os.environ.get("DASSI_DEFAULT_MODEL", "claude-sonnet-5.5")
PYTHON = os.environ.get("HR_DASSI_PYTHON", "python3")
EXTENSION = os.environ.get("HR_DASSI_EXTENSION", "/data/agent-tools/dassi/extension")
CHROMIUM = os.environ.get("HR_DASSI_CHROMIUM", "/usr/bin/chromium")
DRIVER = str(pathlib.Path(__file__).with_name("dassi_driver.py"))
KEY_ENV = "HR_DASSI_BEARER"
RUNNER_ONLY = frozenset({KEY_ENV})
NO_OWN_USER = ("Dassi needs every task to run under a user of its own, and this instance runs all tasks under one. "
               "Start it with HR_SESSION_UIDS=1, or choose another harness.")
STATE = ".harness/dassi"
BOOK_MAX = 32 << 20                                        # far above any conversation: it holds what was said, no page and no picture
# What a browser makes again by itself: left out of the checkpoint.
CACHES = tuple(f"{STATE}/profile/{d}" for d in ("Default/Cache", "Default/Code Cache", "Default/GPUCache", "Default/DawnGraphiteCache",
               "Default/DawnWebGPUCache", "GrShaderCache", "GraphiteDawnCache", "ShaderCache", "component_crx_cache", "extensions_crx_cache"))
# stream_usage: the extension's streamed calls carry no usage to count unless asked. chat_cache, image_media_types: as for vimax.
# drop_fields: every request carries an answer limit nobody configured, 4096 tokens with the thinking counted in (a turn of
# nemotron-3-super ended at exactly that, 4094 of them thinking). Left out, the model's own limit holds, as on the other bases.
# tool_finish_fix: the extension runs an answer's tool calls only when it finishes `tool_calls`. Google's OpenAI-compatible surface
# says `stop`, and the task ended there with its first step not taken (measured with a stand-in provider: `stop` alone did it).
RELAY_FLAGS = {"stream_usage": True, "chat_cache": True, "image_media_types": True, "tool_finish_fix": True,
               "drop_fields": ("max_tokens", "max_completion_tokens")}
_TASK_RE = re.compile(r"[A-Za-z0-9_.:-]{1,200}")          # fullmatch: `$` would let a trailing newline through


def _book(cwd: str) -> dict:
    """The driver's record in the task's own folder. The task's agent can write there, so no link on the way is followed and only a
    plain file is read."""
    fds: list[int] = []
    try:
        fds.append(os.open(cwd, os.O_RDONLY | os.O_DIRECTORY))
        for part in STATE.split("/"):
            fds.append(os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fds[-1]))
        fds.append(os.open("conversation.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fds[-1]))
        st = os.fstat(fds[-1])
        if not stat.S_ISREG(st.st_mode) or st.st_size > BOOK_MAX:
            return {}
        with open(fds[-1], encoding="utf-8", closefd=False) as h:
            d = json.load(h)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}
    finally:
        for fd in fds:
            os.close(fd)


def session_present(cwd: str, cmd: list, sid: str) -> bool:
    """Whether the conversation a turn was asked to continue is this task's own: the driver's record of it is in
    the workspace (the runner's _SESSION_PRESENT probe)."""
    del cmd
    return bool(_TASK_RE.fullmatch(sid or "")) and _book(cwd).get("id") == sid


# deliver_file is the call that puts a file among a task's results, where the driver takes it from. What a website offers as a download
# goes to a folder of this turn alone and is gone with it, so the agent is told not to count on it.
FILES = ("How files work here: call deliver_file once for each file or folder the person should get. It is saved for the person when your "
         "answer ends. A file a website offers as a download isn't kept, so never say it was saved unless you handed it over with deliver_file. "
         "To show a picture in your answer, hand it over and place it there by its name: ![what it shows](picture.png).")


def prompt_with(agent_doc: str, prompt: str, tools_disabled: list[str] | None = None) -> str:
    """The message as Dassi gets it. Dassi reads no instructions file, and each turn is a new Dassi task, so they go with every one.
    A setup that switched deliver_file off isn't told to call it."""
    doc = "\n\n".join(x for x in ("" if "deliver_file" in (tools_disabled or []) else FILES, (agent_doc or "").strip()) if x)
    return f"Instructions for this conversation:\n{doc}\n\nThe request:\n{prompt}" if doc else prompt


def build(provider, auth, model, prompt, cwd, env, *, relay, hand_over, own_user, resume_session_id=None, agent_doc="", tools_disabled=None):
    """One turn's command line, its job on stdin (hand_over). `relay(base_url, api_key) -> (relay base, placeholder)`; `own_user`:
    whether this task's processes run under a user no other task has."""
    from fastapi import HTTPException
    if not own_user:
        raise HTTPException(400, NO_OWN_USER)
    pr = provider or "openai-api"
    if pr not in PROVIDERS:
        raise HTTPException(400, f"unknown dassi provider '{pr}' (one of {sorted(PROVIDERS)})")
    if not auth.api_key or not auth.base_url:
        raise HTTPException(400, "dassi needs a base_url and an API key (none configured)")
    relay_base, env[KEY_ENV] = relay(auth.base_url, auth.api_key)
    resume = resume_session_id if session_present(cwd, [], resume_session_id or "") else ""
    text = prompt_with(agent_doc, prompt, tools_disabled)
    job = {"cwd": cwd, "state": str(pathlib.Path(cwd) / STATE), "model": model, "prompt": text, "said": prompt, "resume": resume,
           "relay": relay_base, "bearer": env[KEY_ENV], "extension": EXTENSION, "chromium": CHROMIUM}
    hand_over(json.dumps(job))
    return [PYTHON, "-I", DRIVER]
