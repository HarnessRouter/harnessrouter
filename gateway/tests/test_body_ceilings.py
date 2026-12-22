"""A door that reads its request body whole holds it to a ceiling as it arrives: an MCP door of ours (/v1/mcp/*) at 32 MB
(33,554,432 bytes), a memory request at 512 KB (524,288 bytes). A stated length past the most is refused with nothing
read; a body with no stated length is counted as it streams and refused one chunk past the most. Each refusal is 413 and
names the most and the size sent; a body of the most itself is read whole and answered.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as gw  # noqa: E402  (environment: conftest.py)
import memory_fixture  # noqa: E402
import memory_plane  # noqa: E402

MCP_MAX = 32 * 1024 * 1024
MEM_MAX = 512 * 1024
ORG = "org.ceilings"
MEMBER = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG, "x-harness-member": "ada@example.com"}
DOOR = {"authorization": "Bearer hrs_any", "content-type": "application/json"}


@pytest.fixture(scope="module")
def client():
    memory_plane.PROVIDERS["fixture"] = memory_fixture.FixtureProvider()
    with TestClient(gw.app) as c:
        yield c


@pytest.fixture
def door(monkeypatch):
    """The database door, with any credential taken as one: what is measured here is its body, not who sent it."""
    monkeypatch.setattr(gw, "_verify_hosted_cred", lambda tok: ("h_ceiling", "sess_ceiling", "key"))


def _sized(head: bytes, tail: bytes, size: int) -> bytes:
    return head + b"x" * (size - len(head) - len(tail)) + tail


def _rpc(size: int) -> bytes:
    return _sized(b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{},"pad":"', b'"}', size)


def _record(size: int) -> bytes:
    return _sized(b'{"type":"fact","content":"', b'"}', size)


def _streamed(path: str, headers: dict, chunks: int, chunk: int) -> tuple[int, dict, int]:
    """POST `chunks` pieces of `chunk` bytes with no stated length, straight through the app: (status, body, bytes the
    app took from the sender)."""
    pulled, sent, left = [0], [], [chunks]

    async def receive():
        if not left[0]:
            return {"type": "http.request", "body": b"", "more_body": False}
        left[0] -= 1
        pulled[0] += chunk
        return {"type": "http.request", "body": b"x" * chunk, "more_body": True}

    async def send(m):
        sent.append(m)
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
             "client": ("127.0.0.1", 50000), "server": ("testserver", 80)}
    asyncio.run(gw.app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, json.loads(body or b"null"), pulled[0]


# ── an MCP door: 32 MB ──────────────────────────────────────────────────────────────────────────
def test_an_mcp_call_past_32_mb_is_refused_naming_both_and_one_of_32_mb_is_answered(client, door):
    r = client.post("/v1/mcp/database", headers=DOOR, content=_rpc(MCP_MAX + 1))
    assert r.status_code == 413 and r.json()["error"]["code"] == "request_too_large", r.text[:300]
    said = r.json()["error"]["message"]
    assert "33,554,433 bytes" in said and "33,554,432" in said
    assert r.json()["error"]["detail"] == {"max_bytes": MCP_MAX, "sent_bytes": MCP_MAX + 1}
    ok = client.post("/v1/mcp/database", headers=DOOR, content=_rpc(MCP_MAX))
    assert ok.status_code == 200 and ok.json()["result"]["serverInfo"]["name"] == "database"


def test_an_mcp_call_with_no_stated_length_is_refused_one_chunk_past_32_mb(client, door):
    status, body, pulled = _streamed("/v1/mcp/database", DOOR, chunks=40, chunk=1024 * 1024)
    assert status == 413 and body["error"]["code"] == "request_too_large"
    assert "at least 34,603,008 bytes" in body["error"]["message"] and "33,554,432" in body["error"]["message"]
    assert pulled <= MCP_MAX + 1024 * 1024, f"{pulled} bytes taken from the sender"


def test_every_mcp_door_that_reads_a_body_holds_it_to_its_ceiling():
    doors = [r for r in gw.app.routes if getattr(r, "path", "").startswith("/v1/mcp/") and "POST" in (r.methods or ())]
    assert len(doors) >= 7
    for r in doors:
        src = inspect.getsource(r.endpoint)
        assert "_mcp_body(request)" in src or "read_within(request" in src, r.path
        assert "request.body()" not in src and "request.json()" not in src and "request.stream()" not in src, r.path


# ── a memory request: 512 KB ────────────────────────────────────────────────────────────────────
def test_a_memory_request_past_512_kb_is_refused_naming_both_and_one_of_512_kb_is_kept(client):
    mid = client.post("/v1/memories", headers=MEMBER, json={"provider": "fixture", "name": "Bounded"}).json()["id"]
    path = f"/v1/memories/{mid}/records"
    r = client.post(path, headers={**MEMBER, "content-type": "application/json"}, content=_record(MEM_MAX + 1))
    assert r.status_code == 413 and r.json()["error"]["code"] == "memory_too_large", r.text[:300]
    said = r.json()["error"]["message"]
    assert "524,289 bytes" in said and "524,288" in said
    assert r.json()["error"]["detail"] == {"max_bytes": MEM_MAX, "sent_bytes": MEM_MAX + 1}
    ok = client.post(path, headers={**MEMBER, "content-type": "application/json"}, content=_record(MEM_MAX))
    assert ok.status_code in (200, 201), ok.text[:300]
    assert len(ok.json()["content"][0]["text"]) == MEM_MAX - len(_record(0))


def test_a_memory_request_with_no_stated_length_is_refused_one_chunk_past_512_kb(client):
    mid = client.post("/v1/memories", headers=MEMBER, json={"provider": "fixture", "name": "Streamed"}).json()["id"]
    status, body, pulled = _streamed(f"/v1/memories/{mid}/records", {**MEMBER, "content-type": "application/json"},
                                     chunks=64, chunk=64 * 1024)
    assert status == 413 and body["error"]["code"] == "memory_too_large"
    assert "at least 589,824 bytes" in body["error"]["message"] and "524,288" in body["error"]["message"]
    assert pulled <= MEM_MAX + 64 * 1024, f"{pulled} bytes taken from the sender"


def test_an_observe_call_keeps_its_own_text_total_inside_the_body_ceiling(client):
    mid = client.post("/v1/memories", headers=MEMBER, json={"provider": "fixture", "name": "Observed"}).json()["id"]
    text = "y" * (256 * 1024 + 1)                       # past the text total, well within the body ceiling
    r = client.post(f"/v1/memories/{mid}/observe", headers=MEMBER,
                    json={"episodes": [{"content": [{"type": "text", "role": "user", "text": text}]}]})
    assert r.status_code == 413 and r.json()["error"]["code"] == "memory_too_large"
    assert "262,145 bytes of text" in r.json()["error"]["message"]
