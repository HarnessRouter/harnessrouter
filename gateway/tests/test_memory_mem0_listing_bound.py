"""A mem0 server of your own bounds how many facts one GET /memories may be asked for, and refuses more with 422
(server/main.py at 753496cf: top_k is at most 1000), with no page past it. The stand-in here refuses as the real one does.

What is pinned: the server is asked once and never past its most, a listing cut at the most says so wherever it is shown,
and nothing is changed from a listing that couldn't be read whole. A change lists only what Mem0 drew from the memory's
records (the scope its copies are read in), so how much the memory holds besides is no reason to refuse it."""
from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import memory_mem0 as mem0  # noqa: E402
import memory_plane as mp  # noqa: E402

run = asyncio.run
ME = {"kind": "member", "id": "ada"}
MOST = 1000


def uid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def said(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


class Server:
    """GET /memories as the real one: 422 over its bound; the ids given pick the facts, then the most cuts them (a WHERE and
    a LIMIT, mem0/vector_stores/pgvector.py); closed ones are taken out after that, from four times as many, unless asked
    for (Memory.get_all). A fact keeps the scope it was made in, and a PUT adds to its metadata. `fail` holds
    (method, id) that answer 500 once each; `hold` keeps a reading (POST /memories, infer on) waiting until it is set;
    `lost` makes that reading's answer never arrive, though it was read."""

    def __init__(self, n: int, down: bool = False):
        self.down, self.calls, self.fail, self.hold, self.lost, self.ents = down, [], set(), None, False, []
        self.facts = {uid(i): {"id": uid(i), "user_id": "m", "memory": f"fact {i}", "metadata": mem0.Mem0._meta({"type": "fact"}, ME)}
                      for i in range(n)}

    def draw(self, rid: str, new: str) -> None:
        meta = mem0.Mem0._meta({"type": "fact", "references": [{"rel": "derived_from", "memory_id": "m", "record_id": rid}]},
                               {"kind": "provider", "id": "mem0"})
        self.facts[new] = {"id": new, "user_id": "m", "agent_id": mem0.READ_AGENT, "memory": "drawn", "metadata": meta}

    async def __call__(self, req: httpx.Request) -> httpx.Response:
        path, q = req.url.path, dict(req.url.params)
        self.calls.append((req.method, path, q))
        if path == "/hr/entities":
            return httpx.Response(200, json=self.ents)
        if path == "/memories" and req.method == "GET":
            if self.down or int(q["top_k"]) > MOST:
                return httpx.Response(422, json={"detail": "less_than_equal"})
            most, closed = int(q["top_k"]), q["show_expired"] == "true"
            rows = [f for f in self.facts.values() if all(f.get(k) == q[k] for k in ("user_id", "agent_id", "run_id") if q.get(k))]
            rows = rows[: most if closed else max(most * 4, 60)]
            return httpx.Response(200, json={"results": [f for f in rows if closed or not f.get("expiration_date")][:most]})
        if path == "/memories" and req.method == "POST":
            b, new = json.loads(req.content), uid(700_000 + len(self.calls))
            if self.hold:
                await self.hold.wait()
            self.facts[new] = {"id": new, "memory": "read: " + b["messages"][0]["content"], "metadata": b["metadata"],
                               **{k: b[k] for k in ("user_id", "agent_id") if b.get(k)}}
            if self.lost:
                raise httpx.ReadTimeout("no answer")
            return httpx.Response(200, json={"results": [{"id": new, "event": "ADD"}]})
        rid = path.rsplit("/", 1)[1]
        if (req.method, rid) in self.fail:
            self.fail.discard((req.method, rid))
            return httpx.Response(500, json={})
        if rid not in self.facts:
            return httpx.Response(404, json={})
        if req.method == "PUT":
            b = json.loads(req.content)
            self.facts[rid].update(memory=b["text"], metadata={**self.facts[rid]["metadata"], **b["metadata"]},
                                   **({"expiration_date": b["expiration_date"]} if "expiration_date" in b else {}))
        if req.method == "DELETE":
            del self.facts[rid]
            return httpx.Response(200, json={})
        return httpx.Response(200, json=self.facts[rid])

    def on(self, rid: str) -> bool:
        return rid in self.facts and not self.facts[rid].get("expiration_date")

    def wrote(self) -> list:
        return [c for c in self.calls if c[0] in ("PUT", "DELETE")]

    def listings(self) -> list[str]:
        return [c[2]["top_k"] for c in self.calls if c[0] == "GET" and c[1] == "/memories"]


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(mem0, "COPY_CHECKS_S", (0, 0))

    def use(n: int, **k):
        s = Server(n, **k)
        monkeypatch.setattr(mem0, "transport", httpx.MockTransport(s))
        return s, mem0.Mem0Server("k", "http://vendor.test")
    return use


# ── what the server is asked for ──────────────────────────────────────────────────────────────
def test_the_server_is_asked_once_for_the_most_it_gives(on):
    s, p = on(3)
    assert len(run(p.list("m", {"limit": 50}))["records"]) == 3 and run(p.count("m")) == 3
    assert s.listings() == ["1000", "1000"]


def test_a_refusal_is_an_error_and_not_asked_again(on):
    s, p = on(3, down=True)
    with pytest.raises(mp.MemoryError):
        run(p.list("m", {"limit": 50}))
    assert len(s.listings()) == 1


# ── a listing cut at the server's most ────────────────────────────────────────────────────────
def test_a_cut_listing_says_so_and_a_whole_one_does_not(on):
    _, p = on(MOST + 5)
    assert run(p.list("m", {"limit": 50}))["degraded"] == ["mem0:capped_at_1000"]
    assert run(p.recall("m", {"limit": 5}))["degraded"] == ["mem0:capped_at_1000"]
    _, p = on(3)
    assert "degraded" not in run(p.list("m", {"limit": 50})) and run(p.recall("m", {"limit": 5}))["degraded"] == []


@pytest.mark.parametrize("n,degraded", [(MOST + 5, ["mem0:capped_at_1000"]), (3, [])])
def test_a_graph_drawn_from_a_cut_listing_says_so_once(on, monkeypatch, n, degraded):
    _, p = on(n)

    async def reach(org, memory, principals):
        return [{"id": "m", "name": "M"}], False

    async def provider(m):
        return p
    monkeypatch.setattr(mp, "reach_below", reach)
    monkeypatch.setattr(mp, "provider_of", provider)

    async def present(org, mid, rec, principals, seen=None):
        return rec
    monkeypatch.setattr(mp, "present", present)
    assert run(mp.graph("o", {"id": "m"}, []))["degraded"] == degraded


def test_standing_from_a_cut_listing_says_more_may_be_kept(on):
    s, p = on(MOST + 5)
    s.facts[uid(0)]["metadata"] = mem0.Mem0._meta({"type": "fact", "attributes": {"standing": True}}, ME)
    out = run(p.prime("m", 500))
    assert [r["id"] for r in out["records"]] == [uid(0)] and out["truncated"] is True
    _, p = on(3)
    assert run(p.prime("m", 500))["truncated"] is False


def test_every_page_of_standing_records_is_read(on):
    s, p = on(120)
    for f in s.facts.values():
        f["metadata"] = mem0.Mem0._meta({"type": "fact", "attributes": {"standing": True}}, ME)
    out = run(p.prime("m", 100_000))
    assert len(out["records"]) == 120 and out["truncated"] is False


# ── a change is made from a whole listing or not at all ───────────────────────────────────────
@pytest.mark.parametrize("how", ["down", "too long"])
def test_an_unread_listing_changes_nothing(on, how):
    s, p = on(1, down=how == "down")
    for i in range(MOST if how == "too long" else 0):          # as many as the server gives at once: there may be more
        s.draw(uid(0), uid(10_000 + i))
    for go in (lambda: p.forget("m", uid(0), ME), lambda: p.erase("m", [uid(0)]), lambda: p.revise("m", uid(0), said("other"), ME)):
        with pytest.raises(mp.MemoryError) as e:
            run(go())
        assert how == "down" or (e.value.status == 422 and "Deleting the whole memory does work" in e.value.message)
    assert s.wrote() == [] and s.facts[uid(0)]["memory"] == "fact 0"


def test_a_change_that_leaves_the_words_needs_no_listing(on):
    s, p = on(3)
    out = run(p.revise("m", uid(0), {"attributes": {"team": "a"}}, ME))
    assert out["attributes"] == {"team": "a"} and s.listings() == []


def test_five_facts_erased_take_one_listing(on):
    s, p = on(5)
    assert len(run(p.erase("m", [uid(i) for i in range(5)]))["erased"]) == 5 and len(s.listings()) == 1


# ── a memory that holds more than one listing gives ───────────────────────────────────────────
@pytest.mark.parametrize("change", ["forget", "erase", "revise"])
def test_a_change_in_a_memory_past_the_most_covers_all_that_was_drawn(on, change):
    s, p = on(1200)
    drawn = [uid(5000 + i) for i in range(3)]                  # past the most in a listing of the whole memory
    for x in drawn:
        s.draw(uid(7), x)
    s.draw(uid(8), uid(6000))                                  # another record's

    async def go():
        if change == "forget":
            await p.forget("m", uid(7), ME)
        elif change == "erase":
            assert (await p.erase("m", [uid(7)]))["erased"] == [uid(7)]
        else:
            await p.revise("m", uid(7), said("other"), ME)
        await asyncio.gather(*list(mem0._TASKS))
    run(go())
    assert not any(s.on(x) for x in drawn) and s.on(uid(6000)) and s.on(uid(8))
    assert s.on(uid(7)) is (change == "revise") and len([1 for i in range(1200) if s.on(uid(i))]) == (1200 if change == "revise" else 1199)
    if change == "forget":
        assert all(s.facts[x]["expiration_date"] for x in drawn), "closed, and kept as history"


def test_a_drawn_fact_changed_since_is_still_found(on):
    """The server keeps a fact's scope through a change of it, so one closed or rewritten is still among what was drawn."""
    s, p = on(1200)
    s.draw(uid(7), uid(5000))
    run(p.forget("m", uid(5000), ME))
    assert not s.on(uid(5000)) and s.facts[uid(5000)]["agent_id"] == mem0.READ_AGENT
    run(p.erase("m", [uid(7)]))
    assert uid(5000) not in s.facts


def test_what_observe_draws_is_in_no_records_scope(on):
    """An observed conversation names no record its facts came from, so none is missed by asking for the reading scope."""
    s, p = on(1)
    out = run(p.observe("m", [{"content": [{"type": "text", "role": "user", "text": "hello"}]}], ME))
    made = [f for k, f in s.facts.items() if k != uid(0)]
    assert len(made) == len(out["records"]) == 1 and "agent_id" not in made[0] and out["records"][0]["references"] == []


def test_our_image_installs_the_one_library_version_this_was_read_in():
    """The server's requirements.txt takes any newer mem0ai; how it lists, scopes and updates was read in this one."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with open(os.path.join(root, "deploy", "memories", "mem0", "Dockerfile")) as f:
        assert '-r requirements.txt "mem0ai==2.2.1"\n' in f.read()


def test_flat_preserves_reserved_and_colliding_filter_predicates(on):
    # reserved attributes.user_id keeps user_id == mid and moves the predicate to later
    degraded: list[str] = []
    f_uid = {"field": "attributes.user_id", "op": "eq", "value": "alice"}
    flat, later = mem0.Mem0Server._flat("m", {"filters": f_uid}, degraded)
    assert flat == {"user_id": "m"} and later == [f_uid] and "filters:applied_after_ranking" in degraded

    # reserved attributes.hr_type does not overwrite the record type filter
    degraded = []
    f_hr = {"field": "attributes." + mem0._RESERVED + "type", "op": "eq", "value": "x"}
    flat, later = mem0.Mem0Server._flat("m", {"types": ["fact"], "filters": f_hr}, degraded)
    assert flat == {"user_id": "m", "hr_type": "fact"} and later == [f_hr]
    assert "filters:applied_after_ranking" in degraded

    # conflicting types + filters.type keeps both constraints (AND semantics)
    degraded = []
    f_note = {"field": "type", "op": "eq", "value": "note"}
    flat, later = mem0.Mem0Server._flat("m", {"types": ["fact"], "filters": f_note}, degraded)
    assert flat == {"user_id": "m", "hr_type": "fact"} and later == [f_note]
    assert "filters:applied_after_ranking" in degraded

    # duplicate keys inside `and` do not overwrite earlier predicates
    degraded = []
    f_a = {"field": "attributes.k", "op": "eq", "value": "a"}
    f_b = {"field": "attributes.k", "op": "eq", "value": "b"}
    flat, later = mem0.Mem0Server._flat("m", {"filters": {"and": [f_a, f_b]}}, degraded)
    assert flat == {"user_id": "m", "k": "a"} and later == [f_b]
    assert "filters:applied_after_ranking" in degraded

    # end-to-end list() respects attributes.user_id and conflicting types/filters.type
    s, p = on(0)
    s.facts[uid(1)] = {"id": uid(1), "user_id": "m", "memory": "alice fact",
                       "metadata": mem0.Mem0._meta({"type": "fact", "attributes": {"user_id": "alice"}}, ME)}
    s.facts[uid(2)] = {"id": uid(2), "user_id": "m", "memory": "bob note",
                       "metadata": mem0.Mem0._meta({"type": "note", "attributes": {"user_id": "bob"}}, ME)}
    got = run(p.list("m", {"filters": f_uid}))["records"]
    assert [r["id"] for r in got] == [uid(1)]
    assert run(p.list("m", {"types": ["fact"], "filters": f_note}))["records"] == []
