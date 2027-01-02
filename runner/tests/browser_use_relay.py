"""Run with runner Python and HR894_BU pointing to the isolated Browser Use Python."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace

RUNNER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RUNNER))
import browser_use_backend as backend  # noqa: E402
import server  # noqa: E402
from browser_use_history import NOTICE, _INTERRUPTED  # noqa: E402

READ = "browser_extract_text"


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        s = self.server
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        auth = self.headers.get("Authorization")
        if self.path == "/mcp" and auth == "Bearer fixture-plugs":
            method = data["method"]
            if method == "initialize":
                result = {"protocolVersion": data["params"]["protocolVersion"], "capabilities": {}}
            elif method == "notifications/initialized":
                return self.reply(202, {})
            elif method == "tools/list":
                result = {"tools": [{"name": name, "inputSchema": {"type": "object"}}
                                    for name in (READ, "browser_navigate", "browser_snapshot", "python")]}
            elif method == "tools/call":
                s.actions.append(data["params"])
                result = {"content": [{"type": "text", "text": s.observation}]}
            else:
                return self.reply(400, {})
            return self.reply(200, {"jsonrpc": "2.0", "id": data["id"], "result": result})
        if self.path != "/v1/chat/completions" or auth != "Bearer fixture-model":
            return self.reply(403, {})
        s.requests.append(data)
        if s.case == "denied":
            return self.reply(401, {"error": {"message": "fixture refusal", "type": "test_error"}})
        message = {"role": "assistant", "content": "done"}
        finish = "stop"
        if s.case == "first" and len(s.requests) == 1:
            finish = "tool_calls"
            message.update(content=None, tool_calls=[{"id": "call_1", "type": "function",
                                                      "function": {"name": READ, "arguments": '{"selector":null}'}}])
        if s.case == "custom" and len(s.requests) == 1:
            finish = "tool_calls"
            message.update(content=None, tool_calls=[{
                "id": "external_1", "type": "function",
                "function": {"name": "mcp__docs__browser_extract_text",
                             "arguments": json.dumps({"arguments_json": '{"query":"read"}'})}}])
        if s.case == "question" and len(s.requests) <= 2:
            finish = "tool_calls"
            args = {} if len(s.requests) == 1 else {"kind": "confirm", "prompt": "Include the total?"}
            message.update(content=None, tool_calls=[{
                "id": f"ask_{len(s.requests)}", "type": "function",
                "function": {"name": "ask_user", "arguments": json.dumps(args)}}])
        self.reply(200, {"id": "local", "object": "chat.completion", "created": 1, "model": s.case,
                         "choices": [{"index": 0, "finish_reason": finish, "message": message}],
                         "usage": {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}})

    def reply(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def exercise(s, cwd):
    origin = f"http://127.0.0.1:{s.server_port}"
    s.observation = secrets.token_hex(24)
    s.actions = []
    sid = None
    for case, count in (("first", 2), ("second", 1), ("denied", 1), ("disabled", 0),
                        ("server_disabled", 0), ("question", 2), ("answer", 1), ("autonomous", 1), ("custom", 2)):
        s.case, s.requests = case, []
        tokens = []

        def relay(base, key):
            url, token = server._hermes_relay_route(base, key)
            tokens.append(token)
            return url, token

        try:
            plugs = dict(name="plugs", url=origin + "/mcp", auth="fixture-plugs",
                         disabled_tools=["browser_snapshot"])
            if case == "server_disabled":
                plugs["disabled_tools"].append(READ)
            if case == "custom":
                plugs.update(name="docs", disabled_tools=["browser_snapshot", "python", "browser_navigate"])
            servers = server._mcp_through_relay([plugs])
            tokens.append(servers[0]["url"].split("/")[-2])
            disabled = ["mcp__plugs__browser_navigate", "write_csv", "write_text"]
            if case == "disabled":
                disabled.append(READ)
            env = dict(HOME=cwd, OPENAI_API_KEY="ambient-key", HTTP_PROXY="http://invalid")
            prompt = "Yes, include it." if case == "answer" else ("Continue" if sid else "Extract")
            cmd = backend.build(
                SimpleNamespace(base_url=origin + "/v1", api_key="fixture-model"), case, prompt, cwd, env,
                python=os.environ["HR894_BU"], relay=relay, driver_cmd=server._driver_cmd,
                mcp_servers=servers, tools_disabled=disabled, max_turns=6, timeout_seconds=server._turn_cap(45),
                resume_session_id=sid, input_requests=case in ("question", "answer", "autonomous"),
                autonomous=case == "autonomous", agent_doc="Use the fixture workspace.")
            assert env[backend.TOKEN] == tokens[-1] and tokens[-1] not in env["HR_DRIVER_JOB"]
            assert all(key not in str(env) for key in ("ambient-key", "fixture-model", "fixture-plugs"))
            proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=90, text=True)
            if case not in ("denied", "disabled", "server_disabled"):
                assert server._relay_served_model(env) == case, case
                event = json.loads(proc.stdout.splitlines()[-1])
                assert event["type"] == "result"
                server._fill_relay_usage(event, env)
                assert event["usage"]["input_tokens"] == 7 * count, case
                assert event["usage"]["output_tokens"] == 2 * count, case
        finally:
            server._relay_forget(tokens)
        assert not server._relay_usage(env) and not server._relay_served_model(env)
        assert all(key not in proc.stdout + proc.stderr for key in (*tokens, "fixture-model", "fixture-plugs"))
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        assert events and events[0]["subtype"] == "init" and events[-1]["type"] == "result", case
        print(case, events[-1]["subtype"], len(s.requests), "model requests", flush=True)
        assert len(s.requests) == count
        for req in s.requests:
            assert "Use the fixture workspace." in str(req["messages"])
            names = [t["function"]["name"] for t in req["tools"]]
            expected = [READ, "ask_user"] if case in ("question", "answer") else [READ]
            if case == "custom":
                expected = ["mcp__docs__browser_extract_text"]
            assert req["model"] == case and sorted(names) == sorted(expected), (case, names)
        if case == "custom":
            assert proc.returncode == 0 and events[-1]["subtype"] == "success"
            assert s.actions == [{"name": READ, "arguments": {}}, {"name": READ, "arguments": {"query": "read"}}]
            assert events[2]["message"]["content"][0]["name"] == "mcp__docs__browser_extract_text"
            assert "external_1" in path.read_text() and "hr-mcp-" not in path.read_text()
            continue
        assert s.actions == [{"name": READ, "arguments": {}}]
        if case == "first":
            sid = events[0]["session_id"]
            path = Path(cwd) / ".harness" / "browser-use" / (sid + ".json")
            call, reply = [e["message"]["content"][0] for e in events[1:3]]
            assert call["name"] == "mcp__plugs__" + READ and call["id"] == reply["tool_use_id"]
            assert not reply["is_error"] and s.observation in reply["content"]
        else:
            assert events[0]["session_id"] == sid
        if case == "question":
            assert any(m["role"] == "tool" and "prompt must be a non-empty string" in str(m["content"])
                       for m in s.requests[1]["messages"])
            result = events[-1]
            assert proc.returncode == 0 and result["subtype"] == "incomplete" and not result["is_error"]
            assert result["reason"] == "input_required" and result["session_id"] == sid
            request = result["input_request"]
            assert request["kind"] == "confirm" and request["prompt"] == "Include the total?"
            assert server._ask_checked(request) == request
            use, reply = [e["message"]["content"][0] for e in events[-3:-1]]
            assert server._is_ask_tool(use["name"]) and use["id"] == reply["tool_use_id"]
            assert "Include the total?" in path.read_text() and s.observation in path.read_text()
            assert "ask_1" not in path.read_text() and "ask_2" not in path.read_text()
            continue
        if case in ("first", "second", "answer", "autonomous"):
            assert proc.returncode == 0 and events[-1]["result"] == "done" and not events[-1]["is_error"]
            messages = s.requests[-1]["messages"]
            assert any(m["role"] == "tool" and s.observation in str(m["content"]) for m in messages)
            if case == "answer":
                assert any(m["role"] == "assistant" and "Include the total?" in str(m["content"])
                           for m in messages)
                assert "Yes, include it." in str(messages[-1]["content"])
            if case in ("second", "answer"):
                assert events[1] == {"type": "system", "subtype": "notice", "text": NOTICE}
                assert NOTICE in str(messages[-1]["content"]) and s.observation not in str(messages[-1]["content"])
            saved = path.read_bytes()
            assert b"hr-mcp-" not in saved and b"hr-relay-" not in saved
        else:
            assert proc.returncode == 1 and events[-1]["is_error"]
            if case == "denied":
                expected = json.loads(saved)
                expected["rows"].extend([["user", prompt], ["assistant", _INTERRUPTED]])
                assert json.loads(path.read_bytes()) == expected
                saved = path.read_bytes()
            else:
                # A disabled tool fails before the agent loop even starts.
                assert path.read_bytes() == saved


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    with tempfile.TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as fixture:
        threading.Thread(target=fixture.serve_forever, daemon=True).start()
        try:
            exercise(fixture, directory)
        finally:
            fixture.shutdown()
    print("PASS: backend, served model, usage and route release")
    print("PASS: UHP question, resumed answer and autonomous mode")
    print("PASS: both relays, model switch, restart, refusal and disabled tools")
