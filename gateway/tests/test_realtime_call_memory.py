"""A voice call and the setup's memory: the call's instructions carry the Memory section a typed turn's do, the call's
tools read and keep in the same memory, and where each person's memory is kept apart the call reaches its caller's.

What is said on a call is not sent to a memory when the call ends, so the call is told nothing is kept unless the agent
keeps it. An agent told the opposite promised to remember a name, saved nothing, and did not know it on the next call."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as gw  # noqa: E402
import memory_fixture  # noqa: E402
import memory_plane  # noqa: E402
import memory_tools  # noqa: E402
import realtime_plane as rp  # noqa: E402
from test_realtime_routes import World  # noqa: E402

ORG = "callmemoryorg"
ADA = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG, "x-harness-member": "ada@example.com"}
WHO = {"org": ORG, "person": {}}


@pytest.fixture(scope="module")
def client():
    memory_plane.PROVIDERS["fixture"] = memory_fixture.FixtureProvider()
    with TestClient(gw.app) as c:
        yield c


def _agent(client, scope: str = "shared") -> str:
    mid = client.post("/v1/memories", headers=ADA, json={"provider": "fixture", "name": "Front desk"}).json()["id"]
    r = client.post("/v1/harnesses", headers=ADA, json={"name": "Concierge", "base": "claude-code", "memory": {"id": mid},
                                                        "system_prompt": "Help each guest."})
    assert r.status_code == 200, r.text
    hid = r.json()["id"]
    asyncio.run(gw._vg_upsert("Harness", hid, {"memory_scope": scope}))      # one memory for all, or each person's apart
    return hid


def _record(hid: str, call: bool = True) -> str:
    """A call's own record as the plane writes it before the call's memory is asked for, or a typed task's session."""
    sid = (rp.SID_PREFIX if call else "hsess") + os.urandom(8).hex()
    asyncio.run(gw._vg_upsert("HarnessSession", sid, {"tenant": ORG, "status": "minting" if call else "idle", "harness_id": hid,
                                                      **({"kind": rp.KIND} if call else {})}))
    return sid


def _section(hid: str, sid: str, who: dict = WHO, context: str = "") -> str:
    return asyncio.run(gw._realtime_memory(hid, sid, who, context))


def _rpc(client, hid: str, sid: str, method: str, **params):
    tok = gw._mint_hosted_cred(hid, sid, gw._hosted_secret_key(hid, "mcp.memories"))
    r = client.post("/v1/mcp/memories", headers={"authorization": f"Bearer {tok}"},
                    json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def _said(result) -> str:
    return "".join(c.get("text", "") for c in result["content"])


def test_a_call_is_told_nothing_is_kept_unless_the_agent_keeps_it_and_a_typed_turn_as_before(client):
    hid = _agent(client)
    call, typed = _record(hid), _record(hid, call=False)
    section = _section(hid, call)
    assert "Front desk" in section and memory_tools.RULE_NOT_KEPT in section and memory_tools.RULE_KEPT not in section
    as_typed, _primed, _n = asyncio.run(gw._memories_turn_start(hid, ORG, None, typed, "Hello"))
    assert memory_tools.RULE_KEPT in as_typed and memory_tools.RULE_NOT_KEPT not in as_typed
    # memory_remember says what the section says, for each
    about = {s: next(t["description"] for t in _rpc(client, hid, s, "tools/list")["tools"] if t["name"] == "memory_remember")
             for s in (call, typed)}
    assert about[call] != about[typed]


def test_what_the_agent_keeps_on_one_call_it_knows_on_the_next(client):
    hid = _agent(client)
    first = _record(hid)
    _section(hid, first)
    kept = _rpc(client, hid, first, "tools/call", name="memory_remember",
                arguments={"type": "fact", "content": "The caller's name is Quillon."})
    assert not kept.get("isError"), _said(kept)
    second = _record(hid)
    _section(hid, second)
    assert "Quillon" in _said(_rpc(client, hid, second, "tools/call", name="memory_recall", arguments={"query": "caller name"}))


def test_a_call_reaches_its_own_callers_memory_and_nobody_elses_and_none_when_no_one_is_named(client):
    hid = _agent(client, scope="per_user")
    dana, eli, nobody = _record(hid), _record(hid), _record(hid)
    assert _section(hid, dana, {"org": ORG, "person": {"user": "dana@guests.example"}})
    assert not _rpc(client, hid, dana, "tools/call", name="memory_remember",
                    arguments={"type": "fact", "content": "Prefers the room called Larkspur."}).get("isError")
    ask = {"name": "memory_recall", "arguments": {"query": "room Larkspur"}}
    assert "Prefers the room" in _said(_rpc(client, hid, dana, "tools/call", **ask))
    _section(hid, eli, {"org": ORG, "person": {"user": "eli@guests.example"}})
    assert "Prefers the room" not in _said(_rpc(client, hid, eli, "tools/call", **ask))
    assert _section(hid, nobody, {"org": ORG, "person": {"skipped": "no end user named"}}) == ""
    assert _rpc(client, hid, nobody, "tools/list")["tools"] == []


def test_a_setup_with_no_memory_and_another_organizations_call_have_none(client):
    r = client.post("/v1/harnesses", headers=ADA, json={"name": "Bare", "base": "claude-code", "memory": "none"})
    bare = r.json()["id"]
    assert _section(bare, _record(bare)) == ""
    hid = _agent(client)
    assert _section(hid, _record(hid), {"org": "someone-else", "person": {}}) == ""


def test_the_calls_instructions_carry_the_section_and_a_call_is_placed_without_it_when_it_cannot_be(monkeypatch):
    w = World(monkeypatch)
    asked = []

    async def memory(hid, sid, who, context):
        asked.append((hid, sid.startswith(rp.SID_PREFIX), who["org"]))
        return "## Memory\n\nThe front desk's."
    monkeypatch.setattr(gw, "_realtime_memory", memory)
    said = lambda out: json.dumps(w.harness_call(out)["body"])      # noqa: E731
    out = w.create()
    assert "The front desk's." in said(out) and "You are Neo." in said(out)
    assert asked == [("chrn_a", True, w.who["org"])]

    async def too_long(*a):
        return "Long. " * 40_000
    monkeypatch.setattr(gw, "_realtime_memory", too_long)
    assert "Long. Long." not in said(w.create())

    async def broken(*a):
        raise RuntimeError("the engine is away")
    monkeypatch.setattr(gw, "_realtime_memory", broken)
    assert "You are Neo." in said(w.create())


def test_a_call_whose_person_could_not_be_written_has_no_memory_at_all_never_the_shared_one(client, monkeypatch):
    hid = _agent(client, scope="per_user")
    call = _record(hid)

    async def refused(*a, **kw):
        raise RuntimeError("the record was not written")
    with monkeypatch.context() as m:
        m.setattr(gw, "_memories_person_begin", refused)
        with pytest.raises(rp.MemoryClosed):
            _section(hid, call, {"org": ORG, "person": {"user": "dana@guests.example"}})
    # its credential opens nothing, whoever holds it
    assert _rpc(client, hid, call, "tools/list")["tools"] == []
    kept = _rpc(client, hid, call, "tools/call", name="memory_remember", arguments={"type": "fact", "content": "Shared by mistake."})
    assert kept.get("isError")


def test_such_a_call_is_placed_without_the_memories_server_and_one_with_no_section_keeps_it(monkeypatch):
    w = World(monkeypatch)
    at = "http://gateway.internal"

    async def servers(hid, sid, until):
        return [{"name": "Notes", "url": at + rp.MEMORIES_PATH, "transport": "http", "headers": {}},
                {"name": "files", "url": at + "/v1/mcp/files", "transport": "http", "headers": {}}]
    monkeypatch.setattr(gw, "_realtime_servers", servers)
    placed = lambda: json.dumps(w.harness_call(w.create())["body"])      # noqa: E731

    async def closed(*a):
        raise rp.MemoryClosed("RuntimeError")
    monkeypatch.setattr(gw, "_realtime_memory", closed)
    body = placed()
    assert rp.MEMORIES_PATH not in body and "/v1/mcp/files" in body and "You are Neo." in body

    async def nothing(*a):
        return ""
    monkeypatch.setattr(gw, "_realtime_memory", nothing)
    assert rp.MEMORIES_PATH in placed()


def test_an_engine_that_never_answers_holds_up_no_call(client, monkeypatch):
    hid = _agent(client)

    async def hang(self, mid, budget):
        await asyncio.sleep(60)
    monkeypatch.setattr(memory_fixture.FixtureProvider, "prime", hang)
    monkeypatch.setattr(gw, "_CALL_MEMORY_S", 0.2)
    began = time.monotonic()
    assert _section(hid, _record(hid)) == ""
    assert time.monotonic() - began < 5
