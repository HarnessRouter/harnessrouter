"""Runner-to-driver contract without importing Browser Use."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser_use_backend as backend  # noqa: E402
from browser_use_history import save  # noqa: E402


class BackendTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        self.env = {"HOME": tmp.name, "OPENAI_API_KEY": "ambient", "PYTHONPATH": "untrusted"}
        self.relay = Mock(return_value=("http://127.0.0.1:1234/v1", "hr-relay-" + "a" * 32))
        self.plugs = dict(name="plugs", url="http://127.0.0.1:1234/hr-mcp-" + "b" * 32 + "/mcp",
                          disabledTools=["browser_snapshot"], env={"key": "private"})

    def build(self, **overrides):
        def driver_cmd(python, driver, job, env):
            env["HR_DRIVER_JOB"] = json.dumps(job)
            return [python, driver]

        params = dict(python=sys.executable, relay=self.relay, driver_cmd=driver_cmd,
                      mcp_servers=[self.plugs, {"name": "other", "auth": "secret"}],
                      tools_disabled=["browser_navigate"], timeout_seconds=30, max_turns=4)
        auth = SimpleNamespace(base_url="https://example.invalid/v1", api_key="provider-key")
        return backend.build(auth, "model", "task", self.cwd, self.env, **(params | overrides))

    def test_command_separates_token_and_filters_environment(self):
        cmd = self.build(input_requests=True, autonomous=True)
        self.assertEqual(cmd, [sys.executable, backend.DRIVER])
        self.relay.assert_called_once_with("https://example.invalid/v1", "provider-key")
        raw = self.env["HR_DRIVER_JOB"]
        self.assertEqual(self.env[backend.TOKEN], self.relay.return_value[1])
        self.assertNotIn(self.env[backend.TOKEN], raw)
        for value in ("ambient", "untrusted", "private", "secret", "provider-key"):
            self.assertNotIn(value, str(self.env))
        job = json.loads(raw)
        self.assertFalse(job["input_requests"])
        self.assertEqual(job["tools_disabled"], ["browser_navigate"])
        self.assertEqual(len(job["mcp_servers"]), 1)
        self.assertEqual(job["mcp_servers"][0]["disabledTools"], ["browser_snapshot"])
        self.assertEqual((job["max_steps"], job["timeout_s"]), (4, 30))

    def test_invalid_servers_do_not_allocate_model_route(self):
        for servers in ([], [self.plugs, self.plugs], [dict(self.plugs, auth="key")],
                        [dict(self.plugs, url="https://example.invalid/mcp")]):
            with self.subTest(servers=servers), self.assertRaises(ValueError):
                self.build(mcp_servers=servers)
        self.relay.assert_not_called()

    def test_custom_route_and_tool_boundaries(self):
        from browser_use_browser import call_custom, custom_tools

        server = dict(self.plugs, name="docs", disabled_tools=["delete"])
        self.build(mcp_servers=[server])
        self.assertEqual(json.loads(self.env["HR_DRIVER_JOB"])["mcp_servers"][0]["name"], "docs")
        with self.assertRaises(ValueError):
            self.build(mcp_servers=[server, server])
        with self.assertRaises(ValueError):
            self.build(mcp_servers=[dict(server, url="https://example.org/mcp")])
        client = Mock()
        client.name = "docs"
        client.tools.return_value = [{"name": n} for n in ("lookup", "delete", "browser_snapshot", "search")]
        tools = custom_tools(client, server, ["mcp__docs__search"])
        self.assertEqual(list(tools), ["mcp__docs__lookup"])
        with self.assertRaises(PermissionError):
            call_custom(tools, "mcp__docs__search", {})
        self.assertFalse(call_custom(tools, "mcp__docs__lookup", {"arguments_json": "[]"})[0])
        client.call.assert_not_called()
        call_custom(tools, "mcp__docs__lookup", {"arguments_json": '{"nested":[true]}'})
        client.call.assert_called_once_with("lookup", {"nested": [True]})

    def test_text_artifact_is_create_only_and_scoped(self):
        from browser_use_csv import export_text

        for name in ("../other.txt", "nested/file.txt", ".env", "script.py", "test.csv"):
            self.assertFalse(export_text(self.cwd, [], name, "HELLO")[0])
        self.assertFalse(export_text(self.cwd, ["write_text"], "hello.txt", "HELLO")[0])
        self.assertFalse(export_text(self.cwd, [], "hello.txt", "x" * 128001)[0])
        self.assertTrue(export_text(self.cwd, [], "hello.txt", "HELLO")[0])
        self.assertFalse(export_text(self.cwd, [], "hello.txt", "changed")[0])
        self.assertEqual((self.cwd / "hello.txt").read_bytes(), b"HELLO")

    def test_invalid_limits_or_interpreter(self):
        for args in (dict(max_turns=0), dict(timeout_seconds=-1), dict(python="python")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.build(**args)
        self.relay.assert_not_called()

    def test_resume_requires_valid_history(self):
        for sid in ("missing", "../other"):
            with self.assertRaises(ValueError):
                self.build(resume_session_id=sid)
        self.relay.assert_not_called()
        save(self.cwd, "session", [["user", "task"], ["assistant", "answer"]])
        self.assertTrue(backend.session_present(self.cwd, None, "session"))
        self.build(resume_session_id="session")
        self.assertEqual(json.loads(self.env["HR_DRIVER_JOB"])["resume_session_id"], "session")
