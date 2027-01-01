"""TradingAgents turn adapter. The caller owns the relay route, workspace and session history."""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import pathlib
import shutil
import signal
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

import ask_user_mcp
import tradingagents_backend as backend
import vimax_skills
import vimax_tools


@dataclass
class _Result:
    name: str
    ok: bool
    text: str
    details: dict | None = None


class _Spec:
    def __init__(self, name, description, run, *, json_schema=None, schema=None):
        self.name, self.description, self.run = name, description, run
        if schema is not None:
            json_schema = {"type": "object", "properties": {k: {"type": "string"} for k in schema},
                           "additionalProperties": False, "required": [k for k, required in schema.items() if required]}
        self.parameters = json_schema

    def describe(self):
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


class _Tools:
    """The registry interface used by vimax_tools and vimax_skills, scoped to one turn."""

    def __init__(self, job, cwd, left):
        self._specs = {}
        self.asked = []
        self.disabled = set(job.get("tools_disabled") or [])
        if job.get("input_requests") and not job.get("autonomous"):
            ask, self.asked = vimax_tools.ask_spec(_Spec, _Result)
            self.register(ask)
        self.register(vimax_tools.write_spec(_Spec, lambda kind, required: required, _Result, cwd))
        _, self.unavailable = vimax_tools.connect_mcp(self, job.get("mcp_servers"), _Spec, _Result, cwd=cwd)
        self.skills = vimax_skills.connect(self, job, cwd, _Spec, _Result, left=left)

    def register(self, spec):
        if spec.name in self.disabled:
            return
        if spec.name in self._specs:
            raise ValueError(f"Duplicate tool {spec.name}")
        self._specs[spec.name] = spec

    def get_spec(self, name):
        return self._specs.get(name)

    async def call(self, name, args):
        if self.asked:
            return {"error": "Waiting for an answer."}
        spec = self.get_spec(name)
        if not spec or not isinstance(args, dict):
            return {"error": "Unknown tool or invalid arguments."}
        try:
            result = spec.run(args)
            if inspect.isawaitable(result):
                result = await result
        except OSError:
            return {"error": f"{name} could not complete."}
        if not result.ok:
            return {"error": result.text}
        if self.asked:
            return {"text": result.text, "ends": self.asked[0]["prompt"]}
        return {"text": result.text}


async def _send(proc, message):
    proc.stdin.write((json.dumps(message, allow_nan=False) + "\n").encode())
    await proc.stdin.drain()


async def _exchange(proc, tools, request, emit):
    await _send(proc, request)
    while True:
        line = await proc.stdout.readline()
        if not line:
            raise RuntimeError("TradingAgents exited without a result")
        msg = json.loads(line)
        if msg["type"] == "notice":
            emit({"type": "system", "subtype": "notice", "text": msg["text"]})
            continue
        if msg["type"] in ("tool_use", "tool_result"):
            role = "assistant" if msg["type"] == "tool_use" else "user"
            emit({"type": role, "message": {"content": [msg]}})
            continue
        if msg["type"] == "result":
            return msg
        if msg["type"] != "call":
            raise RuntimeError("TradingAgents turn failed")
        name, args = msg["name"], msg["args"]
        shown = vimax_tools.ASK_SHOWN if name == vimax_tools.ASK else name
        emit({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": msg["id"], "name": shown, "input": args}]}})
        reply = await tools.call(name, args)
        emit({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": msg["id"], "is_error": "error" in reply,
             "content": reply.get("text", reply.get("error", ""))}]}})
        await _send(proc, reply)


def _node_env(relay_base):
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "LANG") if k in os.environ}
    for key in ("http_proxy", "https_proxy"):
        value = os.environ.get(key) or os.environ.get(key.upper())
        if value:
            env[key.upper()] = value
    if "HTTP_PROXY" in env or "HTTPS_PROXY" in env:
        bypass = os.environ.get("no_proxy") or os.environ.get("NO_PROXY", "")
        host = urlsplit(relay_base).hostname
        env["NO_PROXY"] = ",".join(filter(None, (bypass, host, "localhost", "127.0.0.1", "[::1]")))
        env["NODE_USE_ENV_PROXY"] = "1"
    return env


async def _stop(proc, *, abort=False):
    if abort and os.name == "posix" and proc.returncode is None:
        # Closing stdin alone cannot interrupt an in-flight model request.
        try:
            proc.terminate()
        except ProcessLookupError:
            pass
    proc.stdin.close()
    if proc.returncode is None:
        try:
            await asyncio.wait_for(proc.communicate(), timeout=1)
        except asyncio.TimeoutError:
            if proc.returncode is None:
                proc.kill()
            await proc.communicate()


async def run_turn(job, *, bundle, relay_base, relay_token, history=(), emit, records=None):
    """Run in a dedicated session process. Keep the relay placeholder and history out of public events."""
    cwd = pathlib.Path(job["cwd"]).resolve(strict=True)
    node = shutil.which("node")
    if not node or not relay_base or not relay_token:
        raise ValueError("TradingAgents needs Node and a model relay")
    cap = job.get("timeout_seconds")
    deadline = time.monotonic() + cap if cap else None

    def left():
        return max(0, deadline - time.monotonic()) if deadline is not None else None

    try:
        tools = _Tools(job, cwd, left)
        if tools.unavailable:
            emit({"type": "system", "subtype": "mcp_unavailable", "servers": tools.unavailable})
        if tools.skills["skills_unavailable"]:
            emit({"type": "system", "subtype": "skills_unavailable", "skills": tools.skills["skills_unavailable"]})
        for item in tools.skills["tools_unavailable"]:
            emit({"type": "system", "subtype": "notice", "tools_unavailable": [item], "text": item["reason"]})
        if job.get("data_key_plain") and not history:
            emit({"type": "system", "subtype": "notice",
                  "text": "TAURIC_API_KEY was not used. Set it as a secret in the environment to turn on its data tools."})
        prior = records or []
        request = {"disabled": sorted(tools.disabled), "session": job.get("session_id") or uuid.uuid4().hex,
                   "evidence": {"next": len(prior) + 1, "records": prior},
                   "dataBase": job.get("data_base") or "", "model": job["model"], "base": relay_base, "token": relay_token,
                   "maxTurns": job.get("max_turns"),
                   "instructions": tools.skills["instructions"], "prompt": job["prompt"], "history": history,
                   "tools": [tool.describe() for tool in tools._specs.values()]}
        proc = await asyncio.create_subprocess_exec(
            # a command of the agent's runs as the same user: a signal must not open Node's debugger to it
            node, "--disable-sigusr1", str(pathlib.Path(bundle).resolve(strict=True)), cwd=cwd,
            env=_node_env(relay_base),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=16 * 1024 * 1024)
        abort = True
        try:
            msg = await asyncio.wait_for(_exchange(proc, tools, request, emit), timeout=left())
            abort = False
        finally:
            await _stop(proc, abort=abort)
    finally:
        vimax_tools.close_stdio()

    if records is not None:
        records.extend(msg["records"])
    usage = msg["usage"]
    out = {"type": "result", "is_error": False, "result": msg["answer"],
           "usage": {"input_tokens": usage["inputTokens"], "output_tokens": usage["outputTokens"]}}
    if tools.asked:
        question = ask_user_mcp.check_reported(tools.asked[0])
        if question is None:
            raise RuntimeError("Invalid pending question")
        out.update(subtype="incomplete", reason="input_required", input_request=question, result="")
    elif msg["status"] == "completed":
        out["subtype"] = "success"
    elif msg["status"] in ("capped", "cancelled"):
        out.update(subtype="incomplete", reason="max_steps" if msg["status"] == "capped" else "cancelled")
    else:
        detail = {
            "content_filter": "The model declined to answer this request.",
            "context": "The conversation exceeded the model's context window.",
        }.get(msg.get("errorKind"), "The model provider could not complete the request.")
        out.update(subtype="error", is_error=True, reason="provider_error", result=detail)
    return out, msg["messages"]


def _emit(event):
    print(json.dumps(event, allow_nan=False), flush=True)


async def _turn(job, token):
    sid = job.get("resume_session_id")
    history, records = backend.load_session(job["cwd"], sid) if sid else ([], [])
    sid = sid or uuid.uuid4().hex
    _emit({"type": "system", "subtype": "init", "session_id": sid, "model": job["model"]})
    loop = asyncio.get_running_loop()
    if os.name == "posix":
        loop.add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    try:
        result, messages = await run_turn(
            {**job, "session_id": sid}, records=records, bundle=job["bundle"],
            relay_base=job["relay_base"], relay_token=token, history=history, emit=_emit)
    except (asyncio.CancelledError, asyncio.TimeoutError) as exc:
        reason = "cancelled" if isinstance(exc, asyncio.CancelledError) else "timeout"
        messages = history
        result = {"type": "result", "subtype": "incomplete", "reason": reason,
                  "result": "", "is_error": False, "usage": {}}
    finally:
        if os.name == "posix":
            loop.remove_signal_handler(signal.SIGTERM)
    reason = result.get("reason")
    answered = result["subtype"] == "success" or reason == "max_steps"
    if answered or reason == "input_required":
        backend.save_history(job["cwd"], sid, messages, records)
    elif reason in ("cancelled", "timeout"):
        pending = [*history, {"role": "user", "text": job["prompt"]}]
        backend.save_history(job["cwd"], sid, pending, records)
    if answered and result["result"]:
        _emit({"type": "assistant", "message": {"content": [{"type": "text", "text": result["result"]}]}})
    return {**result, "session_id": sid}


def main():
    try:
        job = json.loads(os.environ.pop("HR_DRIVER_JOB"))
        token = os.environ.pop("HR_TRADINGAGENTS_TOKEN")
        result = asyncio.run(_turn(job, token))
    except Exception as exc:
        # An SDK exception may include request headers or the prompt.
        result = {"type": "result", "subtype": "error", "is_error": True, "usage": {},
                  "reason": "harness_error", "result": f"TradingAgents turn failed ({type(exc).__name__})."}
    _emit(result)
    return int(result["is_error"])


if __name__ == "__main__":
    raise SystemExit(main())
