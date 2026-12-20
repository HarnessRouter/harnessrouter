"""mem0 is asked for what a recall's page needs, never a fixed number of ours, and never stops in silence.

A search asks for the page and, where hits are let go after it (a filter mem0 can't apply, words asked for), more; when
mem0 answered all it was asked for and too few were kept, it is asked again for twice as many, up to the most its API
states. A listing reads its pages until the page is full or mem0 has no more. An answer that comes back at the service's
most, when the recall still needed more, says so in `degraded` (mem0:capped_at_<n>).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as gw  # noqa: E402
import memory_mem0  # noqa: E402
from test_memory_mem0 import ADA, KEY, Mem0Stub  # noqa: E402

WRITER = {"kind": "member", "id": "ada@example.com", "type": "human"}


class Paged(Mem0Stub):
    """The Platform as its API states it: a search's top_k is 1 to `most` (refused past it), and a listing's page_size
    at most 200, one page at a time with `next` while more follow."""

    def __init__(self, most: int = 1000):
        super().__init__()
        self.most, self.top_ks, self.sizes = most, [], []

    def seed(self, mid: str, text: str, attributes: dict | None = None) -> str:
        rid = str(uuid.uuid4())
        self.mem[rid] = {"id": rid, "memory": text, "user_id": mid, "created_at": "2026-10-04T10:00:00.000000+00:00",
                         "metadata": memory_mem0.Mem0._meta({"type": "fact", "attributes": attributes or {}}, WRITER),
                         "updated_at": "2026-10-04T10:00:00.000000+00:00", "expiration_date": None}
        return rid

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path, body = req.url.path, json.loads(req.content or b"{}")
        if path == "/v3/memories/search/":
            self.top_ks.append(body.get("top_k"))
            if not 1 <= int(body.get("top_k") or 10) <= self.most:
                return httpx.Response(400, json={"error": f"top_k is 1 to {self.most}"})
        if path == "/v3/memories/" and req.method == "POST":
            size, page = int(req.url.params.get("page_size") or 100), int(req.url.params.get("page") or 1)
            self.sizes.append(size)
            if size > 200:
                return httpx.Response(400, json={"error": "page_size is at most 200"})
            whole = super().__call__(req)
            if whole.status_code != 200:
                return whole
            rows = whole.json()["results"]
            return httpx.Response(200, json={"count": len(rows), "next": "more" if page * size < len(rows) else None,
                                             "results": rows[(page - 1) * size: page * size]})
        return super().__call__(req)


@pytest.fixture(scope="module")
def client():
    memory_mem0.transport = httpx.MockTransport(Mem0Stub())
    try:
        with TestClient(gw.app) as c:
            r = c.put("/v1/plugs/mem0", headers=ADA, json={"secrets": {"api_key": KEY}})
            assert r.json()["status"] == "connected"
            yield c
    finally:
        memory_mem0.transport = None


def _memory(client, stand_in: Paged, monkeypatch) -> str:
    monkeypatch.setattr(memory_mem0, "transport", httpx.MockTransport(stand_in))
    return client.post("/v1/memories", headers=ADA, json={"provider": "mem0", "name": "Paged"}).json()["id"]


def _read_all(client, mid: str, first: dict) -> tuple[list[str], list[dict]]:
    seen, answers, body = [], [], dict(first)
    while True:
        r = client.post(f"/v1/memories/{mid}/recall", headers=ADA, json=body)
        assert r.status_code == 200, r.text[:300]
        answers.append(r.json())
        seen += [x["record"]["id"] for x in r.json()["results"]]
        if "next_offset" not in r.json():
            return seen, answers
        body = {**first, "offset": r.json()["next_offset"]}


def test_a_mem0_memory_of_250_matching_records_is_read_through_its_pages_each_once(client, monkeypatch):
    stand_in = Paged()
    mid = _memory(client, stand_in, monkeypatch)
    ids = {stand_in.seed(mid, f"pelican fact number {i}") for i in range(250)}
    for first in ({"query": "pelican", "limit": 250}, {"text": "pelican", "limit": 100},
                  {"filters": {"field": "type", "op": "eq", "value": "fact"}, "limit": 250}):
        seen, answers = _read_all(client, mid, first)
        assert len(seen) == len(set(seen)) == 250 and set(seen) == ids, first
        assert [len(a["results"]) for a in answers] == [100, 100, 50], first
        assert not any(str(d).startswith("mem0:capped_at") for a in answers for d in a["degraded"]), first
    assert max(stand_in.top_ks) <= 1000 and max(stand_in.sizes) <= 200


def test_hits_let_go_after_the_search_make_mem0_asked_again_never_a_silent_short_page(client, monkeypatch):
    stand_in = Paged()
    mid = _memory(client, stand_in, monkeypatch)
    for i in range(600):                                   # ranked first, and let go by a filter mem0 can't apply
        stand_in.seed(mid, f"pelican note {i}", {"team": "b"})
    ids = {stand_in.seed(mid, f"pelican fact {i}", {"team": "a"}) for i in range(250)}
    either = {"or": [{"field": "attributes.team", "op": "eq", "value": "a"},
                     {"field": "attributes.team", "op": "eq", "value": "z"}]}
    seen, _ = _read_all(client, mid, {"query": "pelican", "filters": either, "limit": 100})
    assert len(seen) == len(set(seen)) == 250 and set(seen) == ids
    assert len(set(stand_in.top_ks)) > 1, "mem0 was asked again for more"


def test_a_mem0_that_answers_at_its_most_says_so(client, monkeypatch):
    stand_in = Paged(most=100)
    monkeypatch.setattr(memory_mem0, "SEARCH_MOST", 100)
    mid = _memory(client, stand_in, monkeypatch)
    for i in range(250):
        stand_in.seed(mid, f"pelican fact number {i}")
    r = client.post(f"/v1/memories/{mid}/recall", headers=ADA, json={"query": "pelican", "limit": 150}).json()
    assert len(r["results"]) == 100 and "mem0:capped_at_100" in r["degraded"]
    assert max(stand_in.top_ks) <= 100, "never asked past the service's most"


def test_a_mem0_server_of_your_own_that_lists_at_its_most_says_so(monkeypatch):
    monkeypatch.setattr(memory_mem0, "SERVER_ALL_MOST", 50)
    facts = [{"id": f"f{i}", "memory": f"fact {i}", "user_id": "hmem_x", "created_at": "2026-11-04T00:00:00Z",
              "metadata": memory_mem0.Mem0._meta({"type": "fact"}, WRITER)} for i in range(80)]

    def answer(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/memories" and req.method == "GET":
            return httpx.Response(200, json={"results": facts[: int(req.url.params["top_k"])]})
        if req.url.path == "/hr/entities":
            return httpx.Response(200, json=[])
        return httpx.Response(404, json={})
    monkeypatch.setattr(memory_mem0, "transport", httpx.MockTransport(answer))
    m = memory_mem0.Mem0Server("k", "http://vendor.test")
    got = asyncio.run(m.recall("hmem_x", {"filters": {"field": "type", "op": "eq", "value": "fact"}, "limit": 60}))
    assert len(got["results"]) == 50 and "mem0:capped_at_50" in got["degraded"]
    listed = asyncio.run(m.list("hmem_x", {"limit": 50, "cursor": None}))
    assert "mem0:capped_at_50" in listed["degraded"]
