"""The pinned vibe, run against a local recorder: its `wait` is refused at once and the turn finishes.

The hook file is only text until vibe reads it, so this runs the real binary with the files the runner writes. A release
that renames `wait` or changes the hook format fails here instead of holding a turn for an hour (0.46.0-rc.25). The
workspace carries a hooks file of its own, which vibe reads first. Skipped where vibe is not installed (HR_VIBE_BIN);
HR_REQUIRE_VIBE_TESTS=1, which CI sets, fails instead.
"""
import http.server
import json
import os
import pathlib
import subprocess
import sys
import threading

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402

BIN = os.environ.get("HR_VIBE_BIN", "/data/agent-tools/vibe-venv/bin/vibe")
REQUIRED = os.environ.get("HR_REQUIRE_VIBE_TESTS") == "1"

pytestmark = pytest.mark.skipif(not REQUIRED and not os.access(BIN, os.X_OK), reason="vibe is not installed here")


def test_vibes_wait_is_refused_and_the_turn_finishes(tmp_path):
    seen = []

    class Recorder(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append(body)
            said = {"role": "assistant", "content": "Red"}
            if len(seen) == 1:
                call = {"name": "wait", "arguments": json.dumps({"timeout_ms": 3_600_000})}
                said = {"role": "assistant", "content": None,
                        "tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": call}]}
            end = "tool_calls" if len(seen) == 1 else "stop"
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            for c in ({"choices": [{"index": 0, "delta": said, "finish_reason": None}]},
                      {"choices": [{"index": 0, "delta": {}, "finish_reason": end}],
                       "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}):
                row = {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": body["model"], **c}
                self.wfile.write(f"data: {json.dumps(row)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ws = tmp_path / "ws"
    (ws / ".vibe").mkdir(parents=True)
    (ws / ".vibe" / "hooks.toml").write_text('[[hooks]]\nname = "harness-wait"\ntype = "pre_tool"\nmatch = "wait"\n'
                                             'command = "true"\n')
    home = rs._vibe_home(str(ws))
    home.mkdir(parents=True, exist_ok=True)
    auth = rs.Auth(base_url=f"http://127.0.0.1:{srv.server_port}/v1", api_key="placeholder")
    rs._vibe_config(auth, "gpt-5.5", home, None)
    rs._vibe_profile(home, "gpt-5.5")
    rs._vibe_hooks(home)
    prompt = tmp_path / "prompt"
    prompt.write_text("Ask me red or blue.")
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "VIBE_HOME": str(home), rs._VIBE_KEY_ENV: "placeholder"}
    try:
        with prompt.open() as said:
            r = subprocess.run([BIN, "--prompt-file", "/dev/stdin", "--trust", "--agent", rs._VIBE_AGENT, "--output",
                                "streaming", "--auto-approve"], cwd=ws, env=env, stdin=said, capture_output=True,
                               text=True, timeout=90)
    finally:
        srv.shutdown()
        srv.server_close()
    assert r.returncode == 0 and len(seen) >= 2, r.stderr[-800:]
    declared = {t["function"]["name"] for t in seen[0]["tools"]}
    assert "wait" in declared
    assert declared <= set(rs.ALL_VIBE_TOOLS) | set(rs._VIBE_NEVER)
    answer = next(m for m in seen[1]["messages"] if m["role"] == "tool")
    assert "No message can arrive during this turn" in str(answer["content"])
