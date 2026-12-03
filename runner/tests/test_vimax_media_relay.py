"""The media server's two file routes, through the runner's MCP relay.

The relay gives a session one address for a remote MCP server and passes that server's MCP calls and
nothing else. The gateway's media server also has two file routes under its MCP address, which a base
whose driver edits what the media server made (ViMax) reads and adds files through. They pass the relay
for the media server only, in the two forms the server has, with the server's credential added here.

Found live (hr-verify run 2026-12-02-vimax-text-2): the vimax driver was handed the relay's address,
did not know it as the media server, and said the server "could not be reached" on every reply.

These import the runner, so they run on Linux (CI, and the container of an hr-verify run).
"""
from __future__ import annotations

import http.server
import json
import pathlib
import sys
import threading
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as srv  # noqa: E402
import vimax_backend  # noqa: E402
import vimax_media  # noqa: E402

CRED = "hrs_the-turns-credential-for-the-media-server"
MED = "med_0123456789abcdef"
PICTURE = b"\x89PNG\r\n\x1a\n" + b"a picture" * 10


class Gateway(http.server.BaseHTTPRequestHandler):
    """The gateway's media server, as far as these tests go: its MCP endpoint and its two file routes."""
    protocol_version = "HTTP/1.1"
    seen: list = []

    def log_message(self, *_a):
        return

    def _send(self, status, body=b"", ctype="application/json"):
        self.send_response(status)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self):
        n = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(n) if n else b""
        type(self).seen.append({"method": self.command, "path": self.path, "body": body,
                                "auth": self.headers.get("authorization", "")})
        if self.headers.get("authorization") != f"Bearer {CRED}":
            return self._send(401, b'{"error": "no credential"}')
        if self.path == "/v1/mcp/media" and self.command == "POST":
            return self._send(200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [
                {"type": "text", "text": json.dumps({"capabilities": []})}]}}).encode())
        if self.path == f"/v1/mcp/media/files/{MED}" and self.command == "GET":
            return self._send(200, PICTURE, "image/png")
        if self.path == "/v1/mcp/media/files" and self.command == "POST":
            return self._send(200, json.dumps({"media_id": MED, "bytes": len(body)}).encode())
        self._send(404, b'{"error": "not here"}')

    do_GET = do_POST = do_DELETE = do_HEAD = do_PUT = _handle  # noqa: N815


@pytest.fixture()
def gateway():
    Gateway.seen = []
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_address[1]}"
    s.shutdown()


@pytest.fixture()
def tokens():
    held: list[str] = []
    srv._TURN_ROUTE_TOKENS.set(held)
    yield held
    srv._relay_forget(held)
    srv._TURN_ROUTE_TOKENS.set(None)


def _entry(gateway, **extra) -> dict:
    """The media server as the gateway hands it to a turn (gateway/app.py _harness_plugins)."""
    return {"name": "media", "url": f"{gateway}/v1/mcp/media", "transport": "http", "auth": CRED,
            "platform": "media", **extra}


def _relayed(entry: dict) -> dict:
    return srv._mcp_through_relay([entry])[0]


def _call(url, method="GET", body=None):
    req = urllib.request.Request(url, data=body, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_after_the_relay_the_vimax_backend_still_knows_the_media_server_and_holds_no_credential(gateway, tokens):
    s = _relayed(_entry(gateway))
    assert CRED not in json.dumps(s) and gateway not in json.dumps(s)
    found = vimax_media.find_server([s])
    assert found == {"url": s["url"], "headers": {}}             # the relay's address; the credential stays here
    seen = {}
    vimax_backend.build("openai-api", type("A", (), {"api_key": "k", "base_url": "https://api.example/v1"})(), "m", "p", "/ws", {},
                        relay=lambda b, k: ("http://127.0.0.1:9/v1", "placeholder"),
                        driver_cmd=lambda py, drv, job, env: seen.setdefault("job", job) and [py, drv],
                        mcp_servers=[s, {"name": "weather", "url": "http://127.0.0.1:1/hr-mcp-x/mcp"}])
    assert seen["job"]["media"] == found
    # the media server is the driver's own, not one whose tools the model is offered; the other is, at its relay address
    assert [(m["name"], m["url"]) for m in seen["job"]["mcp_servers"]] == [("weather", "http://127.0.0.1:1/hr-mcp-x/mcp")]


def test_the_driver_reads_a_file_and_adds_one_through_the_relay(gateway, tokens):
    found = vimax_media.find_server([_relayed(_entry(gateway))])
    server = vimax_media.MediaServer(found["url"], found["headers"])
    assert server.tool("list_capabilities", {}) == {"capabilities": []}
    assert server.fetch(MED) == PICTURE
    assert server.upload(PICTURE) == MED
    assert [(g["method"], g["path"]) for g in Gateway.seen] == [
        ("POST", "/v1/mcp/media"), ("GET", f"/v1/mcp/media/files/{MED}"), ("POST", "/v1/mcp/media/files")]
    assert all(g["auth"] == f"Bearer {CRED}" for g in Gateway.seen)
    assert Gateway.seen[-1]["body"] == PICTURE


@pytest.mark.parametrize("method,tail", [
    ("GET", "/mcp/files"), ("POST", f"/mcp/files/{MED}"), ("DELETE", f"/mcp/files/{MED}"), ("PUT", "/mcp/files"),
    ("GET", f"/mcp/files/{MED}/more"), ("GET", "/mcp/files/med_short"), ("GET", f"/mcp/files/{MED.upper()}"),
    ("GET", "/mcp/files/../scene"), ("GET", "/mcp/scene"), ("GET", "/mcp/"), ("GET", f"/files/{MED}"),
    ("GET", f"/mcp/files/{MED}%2F..%2Fx"), ("POST", "/mcp/files/"), ("GET", "/mcp/jobs"),
])
def test_nothing_else_of_the_media_server_passes(gateway, tokens, method, tail):
    s = _relayed(_entry(gateway))
    base = s["url"][: -len("/mcp")]
    status, _body = _call(base + tail, method, b"x" if method in ("POST", "PUT") else None)
    # the relay has no PUT at all, so that one is refused before a route is looked at (501, first seen in
    # hr-verify run 2026-12-02-vimax-text-3); every other is a route the relay does not have
    assert status == (501 if method == "PUT" else 404)
    assert Gateway.seen == []                                    # refused here: nothing reached the gateway


def test_the_file_routes_are_the_media_servers_and_no_other_servers(gateway, tokens):
    """Another server keeps the relay's old rule, whatever its address looks like and whatever it is called:
    only an entry the gateway marked, or one at the gateway's media address, has file routes."""
    other = _relayed({"name": "media", "url": f"{gateway}/v1/mcp/weather", "transport": "http", "auth": CRED})
    base = other["url"][: -len("/mcp")]
    assert _call(f"{base}/mcp/files/{MED}")[0] == 404
    assert _call(f"{base}/mcp/files", "POST", PICTURE)[0] == 404
    assert Gateway.seen == []
    assert vimax_media.find_server([other]) is None
    # an entry from a gateway that does not write the mark yet is known by its address, as it was sent
    unmarked = {k: v for k, v in _entry(gateway).items() if k != "platform"}
    relayed = _relayed(unmarked)
    assert _call(relayed["url"] + f"/files/{MED}")[0] == 200


def test_the_routes_end_with_the_turn(gateway, tokens):
    s = _relayed(_entry(gateway))
    assert _call(s["url"] + f"/files/{MED}")[0] == 200
    srv._relay_forget(tokens)
    assert _call(s["url"] + f"/files/{MED}")[0] == 401
