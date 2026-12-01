"""The vimax base in the runner: where it is registered, and a turn's route.

  the registry entry: the passthrough normaliser, a stop with a grace, the generic step budget
  no instruction file is composed for it, and a lost session is said
  a turn's route is the ordinary model route: the placeholder ViMax's client is handed reaches the
      provider with the connection's key, and the route is the one the runner reads the turn's usage from

These import the runner, so they run where the runner does.
"""
import http.server
import json
import pathlib
import sys
import threading
import urllib.request

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402
import vimax_backend as vb  # noqa: E402

KEY = "sk-the-connections-real-key-0123456789"


def test_the_registration_points(tmp_path):
    b = rs.BACKENDS["vimax"]
    assert b["normalize"] is rs._claude_passthrough          # the driver emits claude's stream-json itself
    assert b["providers"] == sorted(vb.PROVIDERS) == ["openai", "openai-api", "tokenrouter"]
    assert b["default_model"] == vb.DEFAULT_MODEL
    assert not b.get("remote")                               # one process per turn on this box
    assert b.get("stop_grace") is True and rs._stops_with_grace("vimax")     # the driver saves the conversation first
    # the owner's instructions travel in the job: no workspace file is composed for it
    assert rs._compose_agent_doc(str(tmp_path), "vimax", "Be brief.", []) == ""
    assert rs._SESSION_PRESENT["vimax"] is vb.session_present
    # ViMax takes no step budget: the runner's counter stops the turn at the harness's
    assert "vimax" in rs._GENERIC_STEP_BUDGET


def test_a_turn_that_names_a_session_whose_file_is_gone_is_told_so(tmp_path):
    path = vb.history_path(str(tmp_path), "here")
    path.parent.mkdir(parents=True)
    path.write_text("[]", encoding="utf-8")
    assert rs._resume_lost("vimax", [], "here", str(tmp_path)) is None
    assert rs._resume_lost("vimax", [], "gone", str(tmp_path)) == "gone"


def test_the_placeholder_reaches_the_provider_with_the_key_and_the_usage_is_the_routes(tmp_path):
    seen: list[dict] = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("content-length") or 0)
            seen.append({"path": self.path, "auth": self.headers.get("authorization"), "body": json.loads(self.rfile.read(n))})
            raw = json.dumps({"id": "c", "object": "chat.completion", "model": "served-model",
                              "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "hi"}}],
                              "usage": {"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15}}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        env: dict = {}
        auth = rs.Auth(api_key=KEY, base_url=f"http://127.0.0.1:{srv.server_address[1]}/v1")
        cmd = vb.build("openai-api", auth, "asked-model", "a film", str(tmp_path), env,
                       relay=lambda base, key: rs._hermes_relay_route(base, key, stream_usage=True),
                       driver_cmd=rs._driver_cmd)
        assert cmd == [vb.PYTHON, vb.DRIVER]
        assert KEY not in json.dumps(env)
        # what ViMax's client does with what it was handed
        req = urllib.request.Request(env["VIMAX_LLM_BASE_URL"] + "/chat/completions", method="POST",
                                     data=json.dumps({"model": env["VIMAX_LLM_MODEL"], "messages": [{"role": "user", "content": "x"}]}).encode(),
                                     headers={"authorization": f"Bearer {env['VIMAX_LLM_API_KEY']}", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            assert json.loads(r.read())["choices"][0]["message"]["content"] == "hi"
    finally:
        srv.shutdown()
    assert seen[0]["auth"] == f"Bearer {KEY}" and seen[0]["path"] == "/v1/chat/completions"
    assert seen[0]["body"]["model"] == "asked-model"
    # the result the driver leaves empty is filled from this route, and the served model is the provider's word
    usage = rs._relay_usage(env)
    assert usage.get("input_tokens") == 11 and usage.get("output_tokens") == 4
    assert rs._relay_served_model(env) == "served-model"
