"""A background task on the real gateway and runner calls its webhook when it ends: signed, and retried."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

import httpx
import pytest

from test_response_branching import gw, runner_url, synthetic_harness  # noqa: F401 (runner_url is a fixture)


@pytest.fixture
def receiver():
    """A receiver that is down for the first call: (its address, the calls it got)."""
    calls: list[tuple[dict, bytes]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["content-length"]))
            calls.append(({k.lower(): v for k, v in self.headers.items()}, body))
            self.send_response(503 if len(calls) == 1 else 204)
            self.send_header("content-length", "0")
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/hook?token=t", calls
    server.shutdown()
    server.server_close()


@pytest.mark.asyncio
async def test_a_background_task_calls_its_webhook_when_it_ends(monkeypatch, runner_url, receiver):  # noqa: F811
    url, calls = receiver
    hid = await synthetic_harness(monkeypatch, runner_url)
    monkeypatch.setattr(gw.webhook_plane, "RETRY_DELAYS_S", (0, 0.2, 0.2))
    # ASGITransport runs no startup hook, so the delivery loop is started here
    loop = asyncio.create_task(gw._webhook_loop())
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gw.app), base_url="http://gateway") as client:
            started = await client.post("/v1/responses", json={
                "input": "COMMAND:one", "background": True, "webhook_url": url, "metadata": {"harness_id": hid}})
            assert started.status_code == 200 and started.json()["status"] == "in_progress", started.text
            assert calls == []
            rid = started.json()["id"]
            async with asyncio.timeout(60):
                while len(calls) < 2:
                    await asyncio.sleep(0.05)
            await asyncio.sleep(1)
            assert len(calls) == 2, "the accepted call was repeated"
            final = (await client.get(f"/v1/responses/{rid}")).json()
            assert final["status"] == "completed", json.dumps(final, indent=2)
            secret = (await client.get("/v1/webhooks/secret")).json()["secret"]
    finally:
        loop.cancel()
    assert calls[0][1] == calls[1][1] and calls[0][0]["webhook-id"] == calls[1][0]["webhook-id"]
    for headers, body in calls:
        signed = f"{headers['webhook-id']}.{headers['webhook-timestamp']}.".encode() + body
        mac = hmac.new(base64.b64decode(secret.removeprefix("whsec_")), signed, hashlib.sha256).digest()
        assert headers["webhook-signature"] == "v1," + base64.b64encode(mac).decode()
    event = json.loads(calls[0][1])
    assert event["type"] == "response.completed" and event["id"] == calls[0][0]["webhook-id"]
    assert event["data"] == {"response_id": rid, "status": "completed", "incomplete_details": None,
                             "url": f"https://gateway.example/v1/responses/{rid}"}
