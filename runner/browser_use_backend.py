"""Build one Browser Use turn without loading its SDK into the runner."""
import os
import re
from pathlib import Path

from browser_use_browser import validate_plugs
from browser_use_history import load

DRIVER = str(Path(__file__).with_name("browser_use_driver.py"))
# Resolve from runner configuration, never from a caller's turn environment.
PYTHON = os.environ.get("HR_BROWSER_USE_PYTHON", "/data/agent-tools/browser-use-venv/bin/python")
TOKEN = "HR_BROWSER_USE_TOKEN"


class Unavailable(ValueError):
    """The configured driver environment cannot run."""


class HistoryLost(ValueError):
    """A requested session cannot be continued safely."""


def session_present(cwd, cmd, sid):
    """A filename alone does not establish that the driver can resume."""
    try:
        load(cwd, sid)
    except (OSError, ValueError, RuntimeError, RecursionError):
        return False
    return True


def build(auth, model, prompt, cwd, env, *, python, relay, driver_cmd, mcp_servers, tools_disabled,
          max_turns, timeout_seconds, resume_session_id=None, input_requests=False, autonomous=False,
          agent_doc="", skills=(), skill_policy=None, skill_env=None):
    """Receive relay-wrapped servers and the runner's already capped timeout."""
    if not os.path.isabs(python) or not os.path.isfile(python) or not os.access(python, os.X_OK):
        raise Unavailable("Browser Use interpreter unavailable")
    if not auth.base_url or not auth.api_key or not model or model != model.strip() or not model.isprintable():
        raise ValueError("Browser Use requires a model and connection")
    if any(type(n) is not int or n < 1 for n in (max_turns, timeout_seconds)):
        raise ValueError("Invalid Browser Use turn limits")
    if resume_session_id and not session_present(cwd, None, resume_session_id):
        raise HistoryLost("Browser Use history unavailable")
    servers = []
    names = set()
    for server in mcp_servers or ():
        name = server.get("name") if isinstance(server, dict) else None
        if not name or not server.get("url") or server["url"].endswith("/sse"):
            continue  # Only Streamable HTTP. Never launch a caller's command.
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or "__" in name or name in names or server.get("command"):
            raise ValueError("Invalid or duplicate MCP server")
        validate_plugs(server)
        names.add(name)
        servers.append({k: server[k] for k in ("name", "url", "disabled_tools", "disabledTools") if k in server})
    if not servers and not skills:
        raise ValueError("Expected a managed server")
    base, token = relay(auth.base_url, auth.api_key)
    job = dict(cwd=str(cwd), model=model, prompt=prompt, relay_base=base, mcp_servers=servers,
               resume_session_id=resume_session_id or "", tools_disabled=[] if tools_disabled is None else tools_disabled,
               max_steps=max_turns, timeout_s=timeout_seconds, agent_doc=agent_doc or "",
               input_requests=input_requests is True and not autonomous, autonomous=bool(autonomous))
    if skills:
        job["skills"] = skills
        job["skill_policy"] = skill_policy or {}
        if job["skill_policy"].get("on") and "run_skill" not in job["tools_disabled"]:
            job["skill_env"] = skill_env or {}
    # The runner reads the standalone bearer to attribute usage and the actual served model.
    # The driver must never inherit provider or proxy settings.
    child = {k: env[k] for k in ("HOME", "TMPDIR", "TMP", "TEMP", "PWD", "LANG", "LC_ALL") if k in env}
    child.update(PATH="/usr/bin:/bin", PYTHONDONTWRITEBYTECODE="1")
    child[TOKEN] = token
    cmd = driver_cmd(python, DRIVER, job, child)
    env.clear()
    env.update(child)
    return cmd
