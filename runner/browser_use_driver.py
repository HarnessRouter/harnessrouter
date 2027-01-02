"""One isolated Browser Use process per turn. The runner owns both relay credentials."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import uuid

from browser_use_browser import BrowserAccess, browser_agent, call_custom, custom_tools, validate_plugs
from browser_use_csv import export_csv, export_text
import browser_use_skills
from browser_use_history import run_turn
from browser_use_input import enabled, incomplete
from browser_use_model import turn_model


def _emit(event):
    print(json.dumps(event), flush=True)


def _connect(servers, disabled):
    from vimax_tools import McpServer

    browser = None
    custom = {}
    for server in servers:
        client = McpServer(server["name"], validate_plugs(server))
        client.start()
        if client.name == "plugs":
            browser = BrowserAccess.discover(client, disabled, server=server)
        else:
            custom.update(custom_tools(client, server, disabled))
    return browser, custom


async def _turn(job, token):
    cwd = Path(job["cwd"]).resolve(strict=True)
    if cwd != Path.cwd():
        raise ValueError("Unexpected session workspace")
    resume = job.get("resume_session_id")
    sid = resume or uuid.uuid4().hex
    model = job["model"]

    def ready():
        _emit({"type": "system", "subtype": "init", "session_id": sid, "model": model})

    if resume:
        ready()
    async with turn_model(job["relay_base"], token, model) as llm:
        from browser_use.agent.loop import Session

        access, custom = await asyncio.to_thread(_connect, job["mcp_servers"], job["tools_disabled"])

        private = [token, job["relay_base"].removesuffix("/v1")]
        for server in job["mcp_servers"]:
            origin, route, _ = server["url"].rsplit("/", 2)
            private.extend((origin, route))

        scripts, notes = browser_use_skills.prepare(job, cwd)

        async def invoke(name, args):
            cid = uuid.uuid4().hex
            _emit({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": cid, "name": "mcp__plugs__" + name if name.startswith("browser_") else name,
                 "input": {**args, "text": "[redacted]"} if name == "browser_type" else args}]}})
            ok, text = False, "Browser request failed."
            try:
                if name == "run_skill":
                    stop = threading.Event()
                    try:
                        ok, text = await asyncio.to_thread(browser_use_skills.execute, job, cwd, scripts,
                                                           args["script"], stop)
                    finally:
                        stop.set()
                elif name in custom:
                    ok, text = await asyncio.to_thread(call_custom, custom, name, args)
                elif name == "write_text":
                    ok, text = await asyncio.to_thread(export_text, cwd, job["tools_disabled"], **args)
                elif name == "write_csv":
                    ok, text = await asyncio.to_thread(export_csv, cwd, job["tools_disabled"], **args)
                elif access is not None:
                    ok, text = await asyncio.to_thread(access.call, name, args)
            finally:
                _emit({"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": cid, "is_error": not ok, "content": text}]}})
            return {"ok": ok, "text": text}

        agent = browser_agent(llm, access.names if access else (), invoke, custom=custom, can_ask=enabled(job),
                              can_write_text="write_text" not in job["tools_disabled"],
                              can_export="write_csv" not in job["tools_disabled"],
                              autonomous=job.get("autonomous", False), can_run=bool(scripts),
                              agent_doc="\n\n".join(filter(None, (job["agent_doc"], notes))))
        with tempfile.TemporaryDirectory() as state:
            # No upstream Python executor, CDP handle, or local browser launch.
            deps = Session(repl=SimpleNamespace(state=Path(state), workspace=cwd, secrets={}, search=None),
                           max_steps=job["max_steps"], timeout_s=job["timeout_s"], vision=False)
            answer, question = await run_turn(agent, job["prompt"], deps, model, cwd=cwd, sid=sid,
                                              resume=bool(resume), emit=_emit, private=private,
                                              on_ready=None if resume else ready)
    if answer.status != "completed" or answer.success is False:
        raise RuntimeError("Browser Use did not complete")
    if question is not None:
        return incomplete(sid, question, _emit)
    _emit({"type": "assistant", "message": {"content": [{"type": "text", "text": answer.text}]}})
    return {"type": "result", "subtype": "success", "session_id": sid, "is_error": False,
            "result": answer.text, "usage": {}}


def main():
    try:
        job = json.loads(os.environ.pop("HR_DRIVER_JOB"))
        os.environ.update(BROWSER_USE_SETUP_LOGGING="false", no_proxy="127.0.0.1")
        result = asyncio.run(_turn(job, os.environ.pop("HR_BROWSER_USE_TOKEN")))
    except Exception as exc:
        # Never print a provider exception, the job, or either relay address.
        result = {"type": "result", "subtype": "error", "is_error": True, "usage": {},
                  "reason": "harness_error", "result": f"Browser Use turn failed ({type(exc).__name__})."}
    _emit(result)
    return int(result["is_error"])


if __name__ == "__main__":
    sys.exit(main())
