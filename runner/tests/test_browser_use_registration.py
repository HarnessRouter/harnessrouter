"""Runner Python, one private workspace, real turn threads, local provider and plugs fixtures."""
import asyncio
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
BASE = "browser-use"
IDENTIFIER = "browser-use-fixture"


class RegistrationTests(unittest.TestCase):
    def test_registry_and_builtin_question(self):
        import browser_use_backend as backend
        import server

        self.assertEqual(server.backends()[BASE], {"providers": ["openai-api"], "default_model": ""})
        self.assertIn(BASE, server._ASK_BUILTIN)
        self.assertIn(BASE, server._ASKING_BASES)
        self.assertIs(server._SESSION_PRESENT[BASE], backend.session_present)
        self.assertIs(server.BACKENDS[BASE]["normalize"], server._claude_passthrough)

    def test_current_skill_manifest(self):
        import server
        from browser_use_skills import prepare

        with tempfile.TemporaryDirectory() as directory:
            bundle = {"name": "demo", "files": [{"path": "SKILL.md", "content": "Run report"},
                                                {"path": "report.py", "content": "print(42)"}]}
            installed = server._write_skills(directory, [bundle], BASE)
            scripts, notes = prepare(dict(skills=installed, skill_policy={"on": True}, tools_disabled=[]),
                                     Path(directory).resolve())
            self.assertEqual(list(scripts), ["demo/report.py"])
            self.assertIn("Run report", notes)

    def test_owner_instructions_travel_in_job(self):
        import server

        with tempfile.TemporaryDirectory() as cwd:
            self.assertEqual(server._compose_agent_doc(cwd, BASE, "Owner instructions", []), "")


def exercise(server, backend, fixture, notice):
    origin = f"http://127.0.0.1:{fixture.server_port}"
    fixture.actions = []
    fixture.observation = secrets.token_hex(24)

    def request(case, sid=None, **changes):
        opts = dict(backend=BASE, provider="openai-api", model=case, timeout_seconds=60, max_turns=6,
                    auth=dict(api_key="fixture-model", base_url=origin + "/v1", api_format="openai"),
                    prompt="Yes, include it." if case == "answer" else "Extract",
                    resume_session_id=sid, agent_doc="Use the fixture workspace.",
                    input_requests=case in ("question", "answer", "autonomous"), autonomous=case == "autonomous",
                    tools_disabled=["mcp__plugs__browser_navigate"],
                    mcp_servers=[dict(name="plugs", url=origin + "/mcp", auth="fixture-plugs",
                                      disabled_tools=["browser_snapshot"])])
        return server.TurnReq(**(opts | changes))

    def routes_open():
        return bool(server._HERMES_RELAY["routes"] or server._MCP_RELAY["routes"])

    def refused(code, **changes):
        try:
            server.turn(request("unused", **changes), identifier=IDENTIFIER)
        except server.HTTPException as exc:
            assert exc.status_code == code, (code, exc.status_code)
        else:
            raise AssertionError("Invalid request started a turn")
        assert not routes_open()

    fixture.requests = []
    refused(400, provider="unsupported")
    refused(400, model="")
    refused(400, mcp_servers=[])
    refused(409, resume_session_id="missing")
    with patch.object(backend, "PYTHON", ""):
        refused(503)
    assert not fixture.requests and not fixture.actions
    print("PASS: runner registration and rejected starts release routes", flush=True)

    sid = None
    for case, status, count in (("first", "done", 2), ("second", "done", 1),
                                ("question", "incomplete", 2), ("answer", "done", 1),
                                ("autonomous", "done", 1), ("denied", "failed", 1)):
        fixture.case, fixture.requests = case, []
        started = server.turn(request(case, sid), identifier=IDENTIFIER)
        assert started["backend"] == BASE and started["model"] == case
        deadline = time.monotonic() + 80
        while True:
            out = asyncio.run(server.get_turn(started["turn_id"], identifier=IDENTIFIER))
            if out["done"] and not routes_open():
                break
            if time.monotonic() > deadline:
                raise TimeoutError(f"{case}: runner or relay did not finish")
            time.sleep(0.1)
        print("runner", case, out["status"], len(fixture.requests), "requests", flush=True)
        assert out["status"] == status and len(fixture.requests) == count, case
        assert out["session_id"] and (sid is None or sid == out["session_id"])
        sid = out["session_id"]
        assert fixture.actions == [{"name": "browser_extract_text", "arguments": {}}]
        for data in fixture.requests:
            assert data["model"] == case and "Use the fixture workspace." in str(data["messages"])
            names = sorted(t["function"]["name"] for t in data["tools"])
            expected = ["browser_extract_text", "write_csv", "write_text"]
            if case in ("question", "answer"):
                expected.insert(0, "ask_user")
            assert names == expected, (case, names)
        if case == "denied":
            assert out["error"]
            continue
        result, = [e for e in out["events"] if e["type"] == "result"]
        assert result["model"] == case
        assert result["usage"]["input_tokens"] == 7 * count
        assert result["usage"]["output_tokens"] == 2 * count
        if case == "question":
            assert out["reason"] == "input_required"
            assert out["input_request"]["prompt"] == "Include the total?"
        else:
            assert out["result"] == "done"
        if case != "first":
            assert any(e.get("subtype") == "notice" and e.get("text") == notice for e in out["events"])
            messages = fixture.requests[0]["messages"]
            assert notice in str(messages[-1]["content"])
            assert any(m["role"] == "tool" and fixture.observation in str(m["content"]) for m in messages)
            if case == "answer":
                assert "Include the total?" in str(messages) and "Yes, include it." in str(messages[-1])
    print("PASS: runner dispatch, resume, UHP, policy, usage, refusal and cleanup")


def main():
    if not __debug__ or os.geteuid() == 0:
        raise RuntimeError("Run with assertions as an unprivileged user")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        python = os.environ["HR894_BU"]
        os.environ.clear()
        os.environ.update(HOME=directory, PATH="/usr/bin:/bin", LANG="C.UTF-8",
                          HARNESS_WORKSPACE=directory, HR_BROWSER_USE_PYTHON=python)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from browser_use_relay import Fixture, NOTICE, backend, server

        if (Path(server._ws(IDENTIFIER)).resolve() != root / IDENTIFIER
                or server._sweep_uid(str(root / IDENTIFIER)) is not None):
            raise RuntimeError("Refusing a non-isolated runner fixture")
        with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as fixture:
            threading.Thread(target=fixture.serve_forever, daemon=True).start()
            try:
                exercise(server, backend, fixture, NOTICE)
            finally:
                fixture.shutdown()


if __name__ == "__main__":
    main()
