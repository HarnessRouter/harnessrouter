"""Both relays refuse a request body over _RELAY_MAX_BODY before reading it (CAT 12-15, LOW): they took
Content-Length at its word, so a process in the sandbox could have its own instance allocate whatever it claimed.

These import the runner, so they run where the runner does.
"""
import http.client
import http.server
import json
import pathlib
import sys
import threading
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402

KEY = "sk-test-relay-body-cap-0000000000"


def _upstream():
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            seen.append(body)
            raw = json.dumps({"model": "m", "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"},
                                                         "finish_reason": "stop"}]}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, seen


def _post(url: str, claimed: int, body: bytes, auth: str = "") -> tuple[int, bytes]:
    u = urllib.parse.urlsplit(url)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=20)
    c.putrequest("POST", u.path)
    c.putheader("content-type", "application/json")
    c.putheader("content-length", str(claimed))
    if auth:
        c.putheader("authorization", auth)
    c.endheaders()
    c.send(body)
    r = c.getresponse()
    out = r.status, r.read()
    c.close()
    return out


def test_the_model_relay_refuses_a_body_over_the_cap_and_forwards_one_under_it():
    srv, seen = _upstream()
    try:
        base, tok = rs._hermes_relay_route(f"http://127.0.0.1:{srv.server_address[1]}/v1", KEY)
        small = json.dumps({"model": "m", "messages": [{"role": "user", "content": "x"}]}).encode()
        assert _post(base + "/chat/completions", len(small), small, f"Bearer {tok}")[0] == 200
        status, raw = _post(base + "/chat/completions", rs._RELAY_MAX_BODY + 1, b"{}", f"Bearer {tok}")
        assert status == 413 and json.loads(raw)["error"]["code"] == "request_too_large"
        assert _post(base + "/chat/completions", -5, b"", f"Bearer {tok}")[0] == 413
    finally:
        srv.shutdown()
    assert seen == [small]          # the refused requests never reached the provider


def test_the_mcp_relay_refuses_a_body_over_the_cap():
    srv, seen = _upstream()
    try:
        (entry,) = rs._mcp_through_relay([{"name": "x", "url": f"http://127.0.0.1:{srv.server_address[1]}/mcp"}])
        status, raw = _post(entry["url"], rs._RELAY_MAX_BODY + 1, b"{}")
        assert status == 413 and "larger than the relay takes" in json.loads(raw)["error"]
    finally:
        srv.shutdown()
    assert seen == []


def test_the_cap_is_far_above_a_real_vimax_request():
    # eight 200 KB pictures as base64 and a long history are a few MB
    assert rs._RELAY_MAX_BODY >= 32 * 1024 * 1024
