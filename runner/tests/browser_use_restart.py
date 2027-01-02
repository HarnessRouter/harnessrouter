"""Two real BrowserLoop processes. Run with the isolated Browser Use interpreter."""
import asyncio
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from browser_use_browser import browser_agent  # noqa: E402
from browser_use_history import NOTICE, run_turn  # noqa: E402


async def exercise(mode):
    from browser_use.agent.loop import Session
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
    from pydantic_ai.models.function import FunctionModel

    resume = mode == "second"
    events, calls = [], []
    workspace = Path.cwd()

    async def invoke(name, args):
        assert not resume and name == "browser_extract_text" and not args and not calls
        calls.append(name)
        return {"ok": True, "text": secrets.token_hex(24)}

    async def respond(messages, info):
        assert [tool.name for tool in info.function_tools] == ["browser_extract_text"]
        parts = [part for message in messages for part in message.parts]
        observations = [p.content["text"] for p in parts if isinstance(p, ToolReturnPart)]
        if resume:
            assert events == [{"type": "system", "subtype": "notice", "text": NOTICE}]
            assert NOTICE in parts[-1].content and "Continue" in parts[-1].content
            assert len(observations) == 1 and observations[0] not in parts[-1].content
            print("OBS=" + observations[0], flush=True)
            return ModelResponse(parts=[TextPart("Resumed")])
        assert NOTICE not in str(messages)
        if observations:
            print("OBS=" + observations[0], flush=True)
            return ModelResponse(parts=[TextPart("Extracted")])
        return ModelResponse(parts=[ToolCallPart(tool_name="browser_extract_text", args={}, tool_call_id="call_1")])

    agent = browser_agent(FunctionModel(respond), ["browser_extract_text"], invoke)
    deps = Session(repl=SimpleNamespace(state=workspace, workspace=workspace, secrets={}, search=None),
                   max_steps=6, timeout_s=60, vision=False)
    result, question = await run_turn(agent, "Continue" if resume else "Extract", deps, mode,
                                      cwd=workspace, sid="task1", resume=resume, emit=events.append)
    assert question is None
    assert result.status == "completed", (result.status, deps.error_type)
    assert result.text == ("Resumed" if resume else "Extracted")
    assert len(calls) == int(not resume) and len(events) == int(resume)


def verify():
    with tempfile.TemporaryDirectory() as directory:
        values = []
        for mode in ("first", "second"):
            proc = subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()), mode],
                                  env=dict(HOME=directory, PATH="/usr/bin:/bin", BH_TELEMETRY="0",
                                           ANONYMIZED_TELEMETRY="false", PYTHON_DOTENV_DISABLED="1",
                                           BROWSER_USE_SETUP_LOGGING="false"),
                                  cwd=directory, stdout=subprocess.PIPE, text=True, timeout=90, check=True)
            value, = [s[4:] for s in proc.stdout.splitlines() if s.startswith("OBS=")]
            values.append(value)
        assert len(values[0]) == 48 and values[0] == values[1]
        print("PASS: prior observation and both fresh-browser notices across processes")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    if len(sys.argv) == 1:
        verify()
    else:
        asyncio.run(exercise(sys.argv[1]))
