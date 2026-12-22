"""The tools the real dsh runtime puts in its model request, with the driver's overlay on.

The overlay's rows are only names until the runtime reads them: with the `planning` group switched off, dsh 0.1.2rc1
still sent exit_plan_mode, and a test of our own entries passed (0.46.0-rc.22). So this runs dsh_driver.py on the pinned
runtime against a local recorder and reads the request. It needs dsh's own Python (HR_DSH_PYTHON, or the installed
venv) and is skipped where dsh is not installed.
"""
import http.server
import json
import os
import pathlib
import subprocess
import threading

import pytest

PY = os.environ.get("HR_DSH_PYTHON", "/data/agent-tools/dsh-venv/bin/python")
DRIVER = pathlib.Path(__file__).resolve().parents[1] / "dsh_driver.py"
SWITCHES = ["bash", "str_replace_editor", "todo_write", "skill", "subagent", "subagent_fork", "workflow", "web_fetch",
            "glob", "grep"]

pytestmark = pytest.mark.skipif(not os.access(PY, os.X_OK), reason="dsh is not installed here (HR_DSH_PYTHON)")


def _sent(tmp_path, tools_off):
    seen = []

    class Recorder(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            seen.append({t.get("name") for t in body.get("tools") or []})
            out = b'{"type":"error","error":{"type":"invalid_request_error","message":"recorder"}}'
            self.send_response(400)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    home, cwd = tmp_path / "home", tmp_path / "ws"
    home.mkdir()
    cwd.mkdir()
    start = tmp_path / "start"
    start.mkdir()
    job = {"prompt": "hi", "model": "claude-haiku-5.5", "cwd": str(cwd), "start_dir": str(start), "session_id": "", "mcp_servers": [],
           "tools_off": tools_off, "llm": {"api": "anthropic-messages", "vision": True}}
    env = {"HOME": str(home), "PATH": os.environ["PATH"], "HR_DSH_RELAY_TOKEN": "placeholder",
           "HR_DSH_RELAY_BASE": f"http://127.0.0.1:{srv.server_port}/v1"}
    try:
        r = subprocess.run([PY, str(DRIVER), json.dumps(job)], env=env, cwd=cwd, capture_output=True, text=True,
                           timeout=120)
    finally:
        srv.shutdown()
        srv.server_close()
    assert seen, r.stderr[-800:]
    return seen[0]


def test_no_tool_that_waits_for_the_person_is_sent(tmp_path):
    sent = _sent(tmp_path, [])
    assert {"read", "write", "bash"} <= sent
    assert not {t for t in sent if "plan_mode" in t or "ask_user" in t}


def test_every_switched_off_tool_is_gone_from_the_request(tmp_path):
    assert not set(SWITCHES) & _sent(tmp_path, SWITCHES)
