"""Run the bundled TradingAgents loop against local Chat Completions and MCP endpoints."""
import asyncio
import json
import os
import pathlib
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
        elif self.path == "/v1/chat/completions" and self.headers.get("Authorization") == "Bearer placeholder":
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
                                 "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}],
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
