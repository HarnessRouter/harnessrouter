"""A memory's record count never shows a number it knows may be short.

Some engines are counted from a listing that stops at a most (a mem0 server of your own lists 1000 facts at most, with
no page past it; the others are asked for a fixed most of what they hold). A listing that comes back at its most may
have stopped short, so the count keeps its number and says it is a lower bound: `records: {"count": n, "at_least":
true}`. Below the most the count is exact and says nothing more.
"""
from __future__ import annotations

import asyncio
import os
import sys

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as gw  # noqa: E402
import memory_graphiti  # noqa: E402
import memory_hindsight  # noqa: E402
import memory_mem0  # noqa: E402
import memory_plane as mp  # noqa: E402
import memory_reme  # noqa: E402

ORG = "countorg"
ADA = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG, "x-harness-member": "ada@example.com"}
WRITER = {"kind": "member", "id": "ada@example.com", "type": "human"}
run = asyncio.run


def _facts(mid: str, n: int) -> list[dict]:
    return [{"id": f"{mid}-f{i}", "memory": f"fact {i}", "user_id": mid, "created_at": "2026-11-04T00:00:00Z",
             "metadata": memory_mem0.Mem0._meta({"type": "fact"}, WRITER)} for i in range(n)]


def _server(held: dict[str, int]):
    """A mem0 server of your own: GET /memories answers at most top_k of what each memory holds, with no page past it."""
    def answer(req: httpx.Request) -> httpx.Response:
        mid = req.url.params.get("user_id", "")
        if req.url.path == "/memories" and req.method == "GET":
            return httpx.Response(200, json={"results": _facts(mid, held.get(mid, 0))[: int(req.url.params["top_k"])]})
        if req.url.path == "/hr/entities":
            return httpx.Response(200, json=[{"id": "e1", "text": "Globex", "kind": "ORG"}])
        return httpx.Response(200, json={"results": []} if req.method == "GET" else {})
    return answer


# ── a mem0 server of your own ─────────────────────────────────────────────────────────────────
def test_a_mem0_server_counted_at_its_listing_most_says_the_count_is_at_least(monkeypatch):
    monkeypatch.setattr(memory_mem0, "SERVER_ALL_MOST", 50)
    monkeypatch.setattr(memory_mem0, "transport", httpx.MockTransport(_server({"hmem_full": 80, "hmem_some": 30})))
    m = memory_mem0.Mem0Server("k", "http://vendor.test")
    full = run(m.count("hmem_full"))
    assert full == 51 and isinstance(full, mp.AtLeast), "50 facts listed of 80, and one entity: 51 or more"
    some = run(m.count("hmem_some"))
    assert some == 31 and not isinstance(some, mp.AtLeast), "below the most every fact was listed: exact"
    assert run(m.count("hmem_full")) is full, "the count read again within its 30 s keeps saying it is a lower bound"


@pytest.fixture(scope="module")
def client():
    with TestClient(gw.app) as c:
        yield c


def test_the_memory_object_keeps_the_number_and_says_it_is_a_lower_bound(client, monkeypatch):
    """What a reader is given: the memory itself, the list of memories, and where it sits beside the others."""
    async def kept(engine, key, base, org):
        return ""
    monkeypatch.setattr(gw, "_memory_round_trip", kept)
    monkeypatch.setattr(memory_mem0, "SERVER_ALL_MOST", 50)
    held: dict[str, int] = {}
    monkeypatch.setattr(memory_mem0, "transport", httpx.MockTransport(_server(held)))
    r = client.put("/v1/plugs/mem0", headers=ADA, json={"config": {"base_url": "http://vendor.test"}, "secrets": {"api_key": "m0-server"}})
    assert r.json()["status"] == "connected", r.text
    made = {}
    for name in ("Large", "Small"):
        r = client.post("/v1/memories", headers=ADA, json={"provider": "mem0", "name": name})
        assert r.status_code in (200, 201), r.text
        made[name] = r.json()["id"]
    held.update({made["Large"]: 80, made["Small"]: 3})

    one = client.get(f"/v1/memories/{made['Large']}", headers=ADA).json()
    assert one["records"] == {"count": 51, "at_least": True}, one["records"]
    small = client.get(f"/v1/memories/{made['Small']}", headers=ADA).json()
    assert small["records"] == {"count": 4}, "an exact count says nothing more"

    listed = {m["name"]: m["records"] for m in client.get("/v1/memories", headers=ADA).json()["data"]}
    assert listed["Large"] == {"count": 51, "at_least": True} and listed["Small"] == {"count": 4}, listed


# ── the other engines counted from a listing with a most ──────────────────────────────────────
@pytest.fixture
def wired(monkeypatch):
    def use(module, answer):
        def call(req: httpx.Request) -> httpx.Response:
            out = answer(req.method, req.url.path, dict(req.url.params))
            return httpx.Response(200, json=out)
        monkeypatch.setattr(module, "transport", httpx.MockTransport(call))
    return use


@pytest.mark.parametrize("nodes, exact", [(3, False), (2, True)])
def test_graphiti_counted_at_its_listing_most_says_at_least(wired, monkeypatch, nodes, exact):
    monkeypatch.setattr(memory_graphiti, "COUNT_MOST", 3)

    def answer(method, path, params):
        assert int(params["limit"]) == 3
        if path.endswith("/nodes"):
            return [{"uuid": f"n{i}", "name": f"N{i}"} for i in range(nodes)]
        if path.endswith("/edges"):
            return [{"uuid": "e1", "fact": "A knows B"}, {"uuid": "e2", "attributes": {memory_graphiti.LINK: True}}]
        return {}
    wired(memory_graphiti, answer)
    n = run(memory_graphiti.Graphiti("http://vendor.test").count("m"))
    assert n == nodes + 1, "a link made for a reference is not a record"
    assert isinstance(n, mp.AtLeast) is not exact


@pytest.mark.parametrize("files, exact", [(4, False), (3, True)])
def test_reme_counted_at_its_listing_most_says_at_least(wired, monkeypatch, files, exact):
    monkeypatch.setattr(memory_reme, "LISTED_MOST", 4)

    def answer(method, path, params):
        return {"success": True, "metadata": {"items": [f"digest/m/f{i}.md" for i in range(files - 1)] + [f"digest/m/{memory_reme.HISTORY}/old.md"]}}
    wired(memory_reme, answer)
    n = run(memory_reme.ReMe("http://vendor.test").count("m"))
    assert n == files - 1, "an earlier version kept in the history is not a record"
    assert isinstance(n, mp.AtLeast) is not exact


@pytest.mark.parametrize("entities, exact", [(2, False), (1, True)])
def test_hindsight_counted_at_its_entity_listing_most_says_at_least(wired, monkeypatch, entities, exact):
    """Its facts and episodes come with a total; its entities are listed, and a list at its most may stop short."""
    monkeypatch.setattr(memory_hindsight, "ENTITIES_MOST", 2)
    bank = "/v1/default/banks/m"

    def answer(method, path, params):
        if path == bank + "/memories/list":
            return {"items": [], "total": 3}
        if path == bank + "/documents":
            return {"items": [], "total": 1}
        if path == bank + "/entities":
            return {"items": [{"id": f"e{i}", "canonical_name": f"Name {i}"} for i in range(entities)], "total": 9}
        return {}
    wired(memory_hindsight, answer)
    n = run(memory_hindsight.Hindsight("http://vendor.test").count("m"))
    assert n == 3 + 1 + entities
    assert isinstance(n, mp.AtLeast) is not exact
