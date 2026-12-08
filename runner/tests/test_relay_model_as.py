"""A route's `model_as`: every chat/completions and Messages request on it is sent as the turn's model,
whatever the client named. Z Code binds a conversation to the model it started on and cannot resume it
under another id (runner/server.py, _zcode_session_present), so its provider config keeps naming the
conversation's own model and the relay is what asks the provider for the model the turn switched to."""
import json
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server  # noqa: E402


def test_the_body_names_the_routes_model_and_nothing_else_changes():
    body = json.dumps({"model": "gpt-5.4", "stream": True, "messages": [{"role": "user", "content": "hi"}]}).encode()
    out = json.loads(server._with_model(body, "claude-sonnet-5.5"))
    assert out == {"model": "claude-sonnet-5.5", "stream": True, "messages": [{"role": "user", "content": "hi"}]}
    assert server._with_model(body, "gpt-5.4") is body                 # already that model: untouched
    assert server._with_model(b"not json", "x") == b"not json"
    assert server._with_model(b'{"input": "no model field"}', "x") == b'{"input": "no model field"}'
    assert server._with_model(b"[1, 2]", "x") == b"[1, 2]"


def _upstream(got: list):
    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            got.append((self.path, body))
            if self.path.endswith("/messages"):
                ok = {"type": "message", "id": "m", "model": body["model"], "role": "assistant",
                      "content": [{"type": "text", "text": "M1"}], "stop_reason": "end_turn",
                      "usage": {"input_tokens": 3, "output_tokens": 1}}
            else:
                ok = {"object": "chat.completion", "model": body["model"], "choices": [
                    {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "M1"}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1}}
            data = json.dumps(ok).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    return up


def _post(url: str, tok: str, body: dict) -> dict:
    return json.loads(urllib.request.urlopen(urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"authorization": f"Bearer {tok}", "x-api-key": tok, "content-type": "application/json"}),
        timeout=10).read())


def test_a_chat_request_is_sent_as_the_routes_model_and_the_answer_names_what_served():
    got: list = []
    up = _upstream(got)
    tok = ""
    try:
        base, tok = server._hermes_relay_route(f"http://127.0.0.1:{up.server_address[1]}/v1", "sk-key",
                                               model_as="claude-sonnet-5.5")
        out = _post(base + "/chat/completions", tok, {"model": "gpt-5.4", "messages": [
            {"role": "user", "content": "one"}, {"role": "assistant", "content": "M1"},
            {"role": "user", "content": "two"}]})
        assert got[0][1]["model"] == "claude-sonnet-5.5"
        assert [m["content"] for m in got[0][1]["messages"]] == ["one", "M1", "two"]   # the thread, whole
        assert out["model"] == "claude-sonnet-5.5"
        assert server._relay_served_model({"HR_ZCODE_RELAY_TOKEN": tok}) == "claude-sonnet-5.5"
    finally:
        up.shutdown()
        server._HERMES_RELAY["routes"].pop(tok, None)


def test_a_messages_request_is_sent_as_the_routes_model():
    got: list = []
    up = _upstream(got)
    tok = ""
    try:
        base, tok = server._hermes_relay_route(f"http://127.0.0.1:{up.server_address[1]}/v1", "sk-key",
                                               model_as="claude-opus-5.5")
        _post(server._relay_origin(base) + "/v1/messages", tok,
              {"model": "claude-sonnet-5", "max_tokens": 64, "messages": [{"role": "user", "content": "hi"}]})
        assert got[0][0].endswith("/messages") and got[0][1]["model"] == "claude-opus-5.5"
    finally:
        up.shutdown()
        server._HERMES_RELAY["routes"].pop(tok, None)


def test_a_route_without_it_sends_the_clients_model_as_before():
    got: list = []
    up = _upstream(got)
    tok = ""
    try:
        base, tok = server._hermes_relay_route(f"http://127.0.0.1:{up.server_address[1]}/v1", "sk-key")
        assert "model_as" not in server._HERMES_RELAY["routes"][tok][2]
        _post(base + "/chat/completions", tok, {"model": "gpt-5.4", "messages": [{"role": "user", "content": "hi"}]})
        assert got[0][1]["model"] == "gpt-5.4"
    finally:
        up.shutdown()
        server._HERMES_RELAY["routes"].pop(tok, None)
