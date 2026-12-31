"""Run the bundled TradingAgents loop against local Chat Completions and MCP endpoints."""
import asyncio
import json
import os
import pathlib
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import tradingagents_driver as driver  # noqa: E402


def test_disabled_and_autonomous(tmp_path):
    for job in ({"autonomous": True}, {"tools_disabled": ["ask_user"]}, {"input_requests": False}):
        tools = driver._Tools({"input_requests": True, **job}, tmp_path, lambda: None)
        assert not tools.get_spec("ask_user")
        assert not tools.get_spec("run_command")
        assert "error" in asyncio.run(tools.call("ask_user", {"prompt": "Which company?"}))


@pytest.mark.parametrize("kind", ["choice", "free_text", "secret", "confirm"])
def test_question_stops_dispatch(kind, tmp_path):
    tools = driver._Tools({"input_requests": True}, tmp_path, lambda: None)
    assert "error" in asyncio.run(tools.call("ask_user", {"prompt": ""}))
    args = {"kind": kind, "prompt": "Which company?"}
    if kind == "choice":
        args["options"] = [{"label": "A"}, {"label": "B"}]
    assert "ends" in asyncio.run(tools.call("ask_user", args))
    assert tools.asked[0]["kind"] == kind
    assert "error" in asyncio.run(tools.call("write_file", {"path": "late", "content": "x"}))
    assert not (tmp_path / "late").exists()


def test_scripted_skill_hidden_without_shell(tmp_path):
    (tmp_path / "SKILL.md").write_text("Run the script.")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/example.py").write_text("print(37)")
    job = {"skills": [{"name": "demo", "entry": "SKILL.md"}], "tools_disabled": ["run_command"],
           "shell": {"on": True}}
    tools = driver._Tools(job, tmp_path, lambda: None)
    assert tools.skills["skills_unavailable"]
    assert not tools.get_spec("load_skill")
    assert not tools.get_spec("run_command")


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/mcp":
            method = data["method"]
            if method == "notifications/initialized":
                self.send_response(202)
                self.end_headers()
                return
            if method == "initialize":
                result = {"protocolVersion": data["params"]["protocolVersion"], "capabilities": {"tools": {}}}
            elif method == "tools/list":
                result = {"tools": [{"name": name, "inputSchema": {"type": "object", "properties": {}}}
                                    for name in ("lookup", "disabled")]}
            elif method == "tools/call":
                self.server.calls.append(data["params"]["name"])
                result = {"content": [{"type": "text", "text": "DEMO,37"}]}
            else:
                self.send_error(400)
                return
            body = {"jsonrpc": "2.0", "id": data["id"], "result": result}
        elif self.path == "/v1/chat/completions" and self.headers.get("Authorization") == (
                "Bearer " + getattr(self.server, "expected_token", "placeholder")):
            self.server.requests.append(data)
            if not self.server.steps:
                self.send_error(400)
                return
            step = self.server.steps.pop(0)
            message = {"role": "assistant", "content": step if isinstance(step, str) else None}
            if isinstance(step, list):
                message["tool_calls"] = [
                    {"type": "function", "id": f"call_{len(self.server.requests)}_{i}",
                     "function": {"name": name, "arguments": json.dumps(args)}}
                    for i, (name, args) in enumerate(step)]
            body = {"choices": [{"index": 0, "message": message,
                                 "finish_reason": getattr(self.server, "tool_finish", "tool_calls")
                                 if "tool_calls" in message else "stop"}],
                    "usage": {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}}
        else:
            self.send_error(404)
            return
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def endpoint():
    bundle = os.environ.get("HR_TRADINGAGENTS_BUNDLE")
    if not bundle:
        pytest.skip("Set HR_TRADINGAGENTS_BUNDLE to the built driver")
    with HTTPServer(("127.0.0.1", 0), Endpoint) as server:
        server.calls, server.requests, server.steps = [], [], []
        server.url = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def turn(endpoint, tmp_path, prompt, history=(), **kwargs):
    events = []
    job = {"cwd": str(tmp_path), "prompt": prompt, "model": "first", "input_requests": True,
           "timeout_seconds": 15, "mcp_servers": [{"name": "market", "url": endpoint.url + "/mcp",
                                                   "disabled_tools": ["disabled"]}], **kwargs}
    result, messages = asyncio.run(driver.run_turn(
        job, bundle=os.environ["HR_TRADINGAGENTS_BUNDLE"], relay_base=endpoint.url + "/v1",
        relay_token="placeholder", history=history, emit=events.append))
    assert "placeholder" not in json.dumps([events, messages, result])
    return result, messages


def test_native_catalog_and_policy(endpoint, tmp_path):
    endpoint.steps = ["Ready."]
    turn(endpoint, tmp_path, "Research DEMO", tools_disabled=["quote", "calc"])
    request = endpoint.requests[0]
    names = {tool["function"]["name"] for tool in request["tools"]}
    assert {"price_history", "prediction_markets", "indicators", "ask_user"} <= names
    assert not names.intersection({"statements", "quote", "calc", "run_agent"})


def test_node_fetch_uses_proxy_except_for_relay(endpoint, monkeypatch):
    paths = []

    def get(handler):
        paths.append(handler.path)
        handler.send_response(403 if handler.command == "CONNECT" else 204)
        handler.end_headers()

    monkeypatch.setattr(Endpoint, "do_GET", get, raising=False)
    monkeypatch.setattr(Endpoint, "do_CONNECT", get, raising=False)
    monkeypatch.setenv("https_proxy", endpoint.url)
    monkeypatch.setenv("http_proxy", endpoint.url)
    monkeypatch.setenv("no_proxy", "internal.invalid")
    env = driver._node_env(endpoint.url)
    assert "internal.invalid" in env["NO_PROXY"]
    subprocess.run(["node", "-e", """
        (async () => {
          await fetch("https://market.invalid/quote").catch(() => {});
          await fetch(process.argv[1] + "/relay");
        })();
    """, endpoint.url], env=env, check=True, timeout=10)
    assert paths == ["market.invalid:443", "/relay"]


@pytest.mark.parametrize("code,expected", [
    ("context_length_exceeded", "context window"),
    ("content_filter", "declined"),
    ("bad_request", "provider"),
])
def test_provider_failure_is_safe(endpoint, tmp_path, monkeypatch, code, expected):
    def reject(handler):
        handler.send_response(400)
        handler.send_header("Content-Type", "application/json")
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": {"message": "sensitive details", "code": code}}).encode())

    monkeypatch.setattr(Endpoint, "do_POST", reject)
    events, _ = _launch(endpoint, tmp_path, "Research", "first")
    assert events[-1]["is_error"] and expected in events[-1]["result"]
    assert "sensitive details" not in json.dumps(events)


@pytest.mark.parametrize("status", [429, 503, None, 401])
def test_model_request_recovery(endpoint, tmp_path, monkeypatch, status):
    post = Endpoint.do_POST
    attempts = []

    def fail_once(handler):
        if handler.path == "/v1/chat/completions":
            attempts.append(handler.path)
            if len(attempts) == 1:
                handler.rfile.read(int(handler.headers["Content-Length"]))
                if status is None:
                    handler.close_connection = True
                else:
                    handler.send_error(status, "private provider detail")
                return
        post(handler)

    monkeypatch.setattr(Endpoint, "do_POST", fail_once)
    endpoint.steps = ["Recovered."]
    events, _ = _launch(endpoint, tmp_path, "Research", "first")
    assert "private provider detail" not in json.dumps(events)
    if status == 401:
        assert len(attempts) == 1 and events[-1]["is_error"]
    else:
        assert len(attempts) == 2 and events[-1]["result"] == "Recovered."


def test_failed_native_tool_reports_validation_summary(endpoint, tmp_path):
    endpoint.steps = [[("calc", {})], "Done."]
    events, _ = _launch(endpoint, tmp_path, "Calculate", "first")
    use, result = [e["message"]["content"][0] for e in events if "message" in e][:2]
    assert use["name"] == "calc"
    assert result["tool_use_id"] == use["id"] and result["is_error"]
    assert "expression" in result["content"]


def test_native_evidence_survives_resume(endpoint, tmp_path):
    endpoint.steps = [[("calc", {"expression": "17 * 3"})], "Computed."]
    first, _ = _launch(endpoint, tmp_path, "Calculate", "first")
    assert first[-1]["subtype"] == "success"
    assert any("statements" in e.get("text", "") and "equity" in e["text"] for e in first)
    use, result = [e["message"]["content"][0] for e in first if "message" in e][:2]
    assert use["type"] == "tool_use" and use["name"] == "calc"
    assert result["type"] == "tool_result" and result["tool_use_id"] == use["id"]
    assert not result["is_error"]
    endpoint.steps = [[("evidence", {"id": "e1"})], "Recalled."]
    second, _ = _launch(endpoint, tmp_path, "Show the result", "second", first[-1]["session_id"])
    assert second[-1]["subtype"] == "success"
    recalled = endpoint.requests[-1]["messages"][-1]
    assert recalled["role"] == "tool" and "51" in recalled["content"]


def test_question_stops_native_sibling(endpoint, tmp_path):
    endpoint.steps = [[("ask_user", {"kind": "free_text", "prompt": "Which ticker?"}),
                       ("calc", {"expression": "17 * 3"})]]
    events, _ = _launch(endpoint, tmp_path, "Research", "first")
    assert events[-1]["reason"] == "input_required"
    blocks = [e["message"]["content"][0] for e in events if "message" in e]
    uses = [b for b in blocks if b["type"] == "tool_use"]
    assert len(uses) == 2
    calc = next(b for b in uses if b["name"] == "calc")
    assert any(b.get("tool_use_id") == calc["id"] and b["is_error"] for b in blocks)
    _, records = driver.backend.load_session(tmp_path, events[0]["session_id"])
    assert not any(record["tool"] == "calc" for record in records)


@pytest.mark.parametrize("secret", [False, True])
def test_tauric_requires_secret_reference(endpoint, tmp_path, monkeypatch, secret):
    key = "fixture-only-data-key"
    monkeypatch.setenv("TAURIC_API_KEY", key)
    endpoint.steps = ["Ready."]
    events, _ = _launch(endpoint, tmp_path, "Research", "first",
                        shell={"withhold": ["TAURIC_API_KEY"] if secret else []})
    names = {tool["function"]["name"] for tool in endpoint.requests[0]["tools"]}
    assert ("statements" in names) == secret
    assert ("run_agent" in names) == secret
    assert key not in json.dumps([events, endpoint.requests])
    assert key not in driver.backend.history_path(tmp_path, events[0]["session_id"]).read_text()


def test_native_specialist_uses_relay(endpoint, tmp_path):
    endpoint.steps = [[("run_agent", {"agent": "equity", "title": "Check DEMO",
                                      "brief": "Review the supplied DEMO figures."})],
                      "Specialist report.", "Finished."]
    result, _ = turn(endpoint, tmp_path, "Research DEMO", tauric_key="dummy-tauric-secret")
    assert result["subtype"] == "success"
    assert result["usage"] == {"input_tokens": 21, "output_tokens": 6}
    assert len(endpoint.requests) == 3
    child = endpoint.requests[1]
    assert child["model"] == "first"
    names = {tool["function"]["name"] for tool in child["tools"]}
    assert "statements" in names and "write_file" not in names
    assert "dummy-tauric-secret" not in json.dumps(endpoint.requests)


def test_tool_calls_with_stop_finish(endpoint, tmp_path):
    endpoint.tool_finish = "stop"
    endpoint.steps = [[("mcp__market__lookup", {})], "Done."]
    result, _ = turn(endpoint, tmp_path, "Look up DEMO")
    assert endpoint.calls == ["lookup"]
    assert result["result"] == "Done."


@pytest.mark.parametrize("limit", [2, 31])
def test_capped_answer_is_visible_and_resumable(endpoint, tmp_path, monkeypatch, limit):
    events = []
    monkeypatch.setattr(driver, "_emit", events.append)
    job = {"cwd": str(tmp_path), "model": "first", "prompt": "Research DEMO",
           "bundle": os.environ["HR_TRADINGAGENTS_BUNDLE"], "relay_base": endpoint.url + "/v1"}
    job["max_turns"] = limit
    endpoint.steps = [[("write_file", {"path": "notes.md", "content": str(i)})] for i in range(limit)]
    endpoint.steps.append("Partial report.")
    result = asyncio.run(driver._turn(job, "placeholder"))
    assert result["subtype"] == "incomplete" and result["reason"] == "max_steps"
    assert len(endpoint.requests) == limit + 1
    assert any(e.get("subtype") == "notice" and "Unavailable" not in e["text"] for e in events)
    assert events[-1]["type"] == "assistant"
    assert events[-1]["message"]["content"] == [{"type": "text", "text": "Partial report."}]
    endpoint.steps = ["Done."]
    job.update(prompt="Continue", resume_session_id=result["session_id"])
    resumed = asyncio.run(driver._turn(job, "placeholder"))
    assert resumed["subtype"] == "success"
    assert endpoint.requests[-1]["messages"][-2]["content"] == "Partial report."


@pytest.mark.parametrize("error,reason", [(asyncio.CancelledError, "cancelled"), (asyncio.TimeoutError, "timeout")])
def test_interrupted_turns_preserve_both_prompts(tmp_path, monkeypatch, error, reason):
    async def interrupt(*args, **kwargs):
        raise error()

    monkeypatch.setattr(driver, "run_turn", interrupt)
    job = {"cwd": str(tmp_path), "model": "first", "prompt": "Research DEMO", "bundle": "", "relay_base": ""}
    result = asyncio.run(driver._turn(job, "placeholder"))
    assert result["subtype"] == "incomplete" and result["reason"] == reason
    sid = result["session_id"]
    original = [{"role": "user", "text": "Research DEMO"}]
    assert driver.backend.load_history(tmp_path, sid) == original
    job.update(prompt="Continue", resume_session_id=sid)
    asyncio.run(driver._turn(job, "placeholder"))
    assert driver.backend.load_history(tmp_path, sid) == original + [{"role": "user", "text": "Continue"}]


def test_session_omits_local_only_evidence_payload(tmp_path):
    messages = [{"role": "user", "text": "Compare the results"}]
    local = {"id": "e1", "local_only": True, "preview": "Summary", "payload": {"raw": "local-only-data"}}
    shared = {"id": "e2", "payload": {"value": 51}}
    driver.backend.save_history(tmp_path, "abc", messages, [local, shared])
    assert b"local-only-data" not in driver.backend.history_path(tmp_path, "abc").read_bytes()
    assert driver.backend.load_session(tmp_path, "abc") == (
        messages, [{"id": "e1", "local_only": True, "preview": "Summary"}, shared])
    assert "payload" in local


def test_abort_signals_the_driver_before_waiting(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    proc = Mock(returncode=None)
    proc.communicate = AsyncMock(side_effect=[asyncio.TimeoutError(), (b"", b"")])
    monkeypatch.setattr(driver, "os", Mock(name="os"))
    driver.os.name = "posix"
    asyncio.run(driver._stop(proc, abort=True))
    assert [call[0] for call in proc.mock_calls] == [
        "terminate", "stdin.close", "communicate", "kill", "communicate"]


def test_interrupted_save_keeps_previous_messages(tmp_path, monkeypatch):
    import tradingagents_backend as backend

    original = [{"role": "user", "text": "Research DEMO"}]
    backend.save_history(tmp_path, "abc", original)
    path = backend.history_path(tmp_path, "abc")

    def interrupted(src, dst):
        raise OSError("write interrupted")

    monkeypatch.setattr(pathlib.Path, "replace", interrupted)
    with pytest.raises(OSError, match="interrupted"):
        backend.save_history(tmp_path, "abc", [{"role": "user", "text": "new"}])
    assert backend.load_history(tmp_path, "abc") == original
    assert list(path.parent.iterdir()) == [path]


def test_rejects_invalid_jobs_before_creating_a_route(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from fastapi import HTTPException

    import tradingagents_backend as backend

    monkeypatch.setattr(backend, "BUNDLE", str(tmp_path / "missing.cjs"))
    auth = SimpleNamespace(api_key="connection-key", base_url="https://example.invalid/v1")
    for provider, model, sid, status in [("unsupported", "a", "", 400), ("openai-api", "", "", 400),
                                         ("openai-api", "a", "../x", 400), ("openai-api", "a", "", 503)]:
        with pytest.raises(HTTPException) as error:
            backend.build(provider, auth, model, "task", tmp_path, {}, relay=None, driver_cmd=None,
                          resume_session_id=sid)
        assert error.value.status_code == status


def _launch(endpoint, cwd, prompt, model, sid=None, *, relay=None, driver_cmd=None, shell=None):
    from types import SimpleNamespace

    import tradingagents_backend as backend

    def command(python, script, job, env):
        env["HR_DRIVER_JOB"] = json.dumps(job)
        return [python, script]

    env = {}
    auth = SimpleNamespace(api_key="connection-key", base_url=endpoint.url + "/v1")
    cmd = backend.build(
        "openai-api", auth, model, prompt, str(cwd), env, driver_cmd=driver_cmd or command,
        relay=relay or (lambda base, key: (base, "placeholder")), resume_session_id=sid,
        input_requests=True, agent_doc="Use the supplied data.", timeout_seconds=15, shell=shell,
        mcp_servers=[{"name": "market", "url": endpoint.url + "/mcp", "disabledTools": ["disabled"],
                      "headers": {"Authorization": "private-header"}}])
    assert cmd == [sys.executable, backend.DRIVER]
    assert "connection-key" not in json.dumps(env) and "private-header" not in json.dumps(env)
    proc = subprocess.run(cmd, cwd=cwd, env={**os.environ, **env}, capture_output=True, timeout=25)
    events = [json.loads(line) for line in proc.stdout.splitlines()]
    assert events and events[-1]["type"] == "result", proc.stderr
    assert proc.returncode == int(events[-1]["is_error"])
    assert b"placeholder" not in proc.stdout
    return events, env


def test_driver_resumes_a_question_across_processes(endpoint, tmp_path):
    import tradingagents_backend as backend

    endpoint.steps = [[("ask_user", {"kind": "free_text", "prompt": "Compare with whom?"})]]
    first, _ = _launch(endpoint, tmp_path, "Research DEMO", "first")
    sid = first[0]["session_id"]
    assert first[-1]["reason"] == "input_required" and first[-1]["session_id"] == sid
    assert backend.session_present(tmp_path, [], sid)
    assert not backend.session_present(tmp_path / "elsewhere", [], sid)
    endpoint.steps = [[("mcp__market__lookup", {})], "Comparison saved."]
    second, _ = _launch(endpoint, tmp_path, "OTHER", "second", sid)
    assert second[-1]["subtype"] == "success" and second[-1]["session_id"] == sid
    assert endpoint.calls == ["lookup"]
    request = endpoint.requests[1]
    assert request["model"] == "second"
    assert "Use the supplied data." in request["messages"][0]["content"]
    assert "Research DEMO" in json.dumps(request["messages"])
    assert request["messages"][-1]["content"] == "OTHER"
    assert all(t["function"]["name"] != "mcp__market__disabled" for t in request["tools"])
    path = backend.history_path(tmp_path, sid)
    before = path.read_bytes()
    assert b"placeholder" not in before and b"Comparison saved." in before
    failed, _ = _launch(endpoint, tmp_path, "Retry", "second", sid)
    assert failed[-1]["is_error"]
    assert path.read_bytes() == before


def test_invalid_history_never_starts_a_turn(endpoint, tmp_path):
    import tradingagents_backend as backend

    assert not backend.session_present(tmp_path, [], "../escape")
    path = backend.history_path(tmp_path, "broken")
    path.parent.mkdir(parents=True)
    path.write_text("{")
    assert not backend.session_present(tmp_path, [], "broken")
    events, _ = _launch(endpoint, tmp_path, "Private prompt", "first", "broken")
    assert events[-1]["is_error"] and "Private prompt" not in json.dumps(events)
    assert path.read_text() == "{" and not endpoint.requests


@pytest.mark.skipif(sys.platform != "linux", reason="the runner uses Linux session UIDs")
def test_registered_driver_uses_the_turn_relay(endpoint, tmp_path):
    import server as rs

    spec = rs.BACKENDS["tradingagents"]
    assert spec["normalize"] is rs._claude_passthrough
    assert "tradingagents" in rs._ASK_BUILTIN and "tradingagents" not in rs._GENERIC_STEP_BUDGET
    assert rs._compose_agent_doc(str(tmp_path), "tradingagents", "Instructions", []) == ""
    endpoint.steps = ["Done."]
    endpoint.expected_token = "connection-key"
    events, env = _launch(endpoint, tmp_path, "Research DEMO", "first", driver_cmd=rs._driver_cmd,
                          relay=lambda base, key: rs._hermes_relay_route(base, key, chat_cache=True))
    assert events[-1]["result"] == "Done."
    assert rs._relay_usage(env)["input_tokens"] == 7
    assert rs._resume_lost("tradingagents", [], events[-1]["session_id"], str(tmp_path)) is None


def test_question_then_follow_up_in_new_process(endpoint, tmp_path):
    endpoint.steps = [
        [("mcp__market__disabled", {}), ("mcp__market__lookup", {})],
        [("ask_user", {"kind": "free_text", "prompt": "Compare with whom?"}),
         ("write_file", {"path": "late.md", "content": "too early"})],
    ]
    first, history = turn(endpoint, tmp_path, "Research DEMO")
    assert first["subtype"] == "incomplete" and first["reason"] == "input_required"
    assert first["input_request"]["prompt"] == "Compare with whom?"
    assert first["usage"] == {"input_tokens": 14, "output_tokens": 4}
    assert not (tmp_path / "late.md").exists()
    assert endpoint.calls == ["lookup"]
    assert all(t["function"]["name"] != "mcp__market__disabled" for t in endpoint.requests[0]["tools"])
    endpoint.steps = [[("write_file", {"path": "report.md", "content": "DEMO and OTHER"})], "Saved."]
    second, _ = turn(endpoint, tmp_path, "OTHER", history, model="second")
    resumed = endpoint.requests[2]
    assert resumed["model"] == "second"
    assert "DEMO,37" in json.dumps(resumed["messages"])
    assert resumed["messages"][-1] == {"role": "user", "content": "OTHER"}
    assert second["subtype"] == "success" and second["result"] == "Saved."
    assert (tmp_path / "report.md").read_text() == "DEMO and OTHER"


def test_skill_and_withheld_file_write(endpoint, tmp_path):
    (tmp_path / "SKILL.md").write_text("Read the fixture.")
    (tmp_path / "data.csv").write_text("DEMO,42")
    endpoint.steps = [
        [("load_skill", {"name": "local"})],
        [("read_skill_resource", {"name": "local", "path": "data.csv"}),
         ("write_file", {"path": "blocked", "content": "no"})],
        "Done.",
    ]
    result, _ = turn(endpoint, tmp_path, "Read data", tools_disabled=["write_file"],
                     skills=[{"name": "local", "entry": "SKILL.md"}])
    assert result["subtype"] == "success"
    assert "DEMO,42" in json.dumps(endpoint.requests[-1]["messages"])
    assert not (tmp_path / "blocked").exists()


@pytest.mark.skipif(sys.platform != "linux", reason="The runner's network confinement requires Linux")
def test_script_runs_through_runner_shell(endpoint, tmp_path):
    import realtime_shell

    if reason := realtime_shell.confinement():
        pytest.skip(reason)
    folder = tmp_path / ".harness/skills/research"
    (folder / "scripts").mkdir(parents=True)
    (folder / "SKILL.md").write_text("Run scripts/report.py.")
    (folder / "scripts/report.py").write_text("print('fixture-total', 17 + 24)")
    endpoint.steps = [
        [("load_skill", {"name": "research"})],
        [("run_command", {"command": "cd .harness/skills/research && python3 scripts/report.py"})],
        "Done.",
    ]
    result, _ = turn(endpoint, tmp_path, "Use the research skill", shell={"on": True},
                     skills=[{"name": "research", "entry": ".harness/skills/research/SKILL.md"}])
    assert result["subtype"] == "success"
    assert "fixture-total 41" in json.dumps(endpoint.requests[-1]["messages"])


@pytest.mark.skipif(sys.platform != "linux", reason="The runner's network confinement requires Linux")
def test_skill_can_write_relative_to_task_workspace(tmp_path, monkeypatch):
    import realtime_shell

    if reason := realtime_shell.confinement():
        pytest.skip(reason)
    folder = tmp_path / ".harness/skills/report"
    folder.mkdir(parents=True)
    instruction = "Run report.py from the task workspace without changing directory."
    (folder / "SKILL.md").write_text(instruction)
    (folder / "report.py").write_text(
        "import os, pathlib\n"
        "pathlib.Path('report.txt').write_text(os.environ['REPORT_ID'])\n"
    )
    monkeypatch.setenv("REPORT_ID", "sample-42")
    job = {"shell": {"on": True}, "skills": [{"name": "report", "entry": ".harness/skills/report/SKILL.md"}]}
    tools = driver._Tools(job, tmp_path, lambda: 20)
    loaded = asyncio.run(tools.call("load_skill", {"name": "report"}))["text"]
    assert instruction in loaded
    assert "cd .harness/skills/report" not in loaded
    command = "python3 .harness/skills/report/report.py"
    result = asyncio.run(tools.call("run_command", {"command": command}))
    assert "error" not in result
    assert (tmp_path / "report.txt").read_text() == "sample-42"
    assert not (folder / "report.txt").exists()
