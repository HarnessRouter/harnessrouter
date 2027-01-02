"""One Hindsight document that can't be read is left out and said, never the end of a task's standing instructions or of the
list. A stored version that isn't a number reads as 1."""
from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import memory_graphiti as graphiti  # noqa: E402
import memory_hindsight as hindsight  # noqa: E402
import memory_mem0 as mem0  # noqa: E402
import memory_plane as mp  # noqa: E402

MID = "hmem_" + "a" * 32
IDS = [hindsight.PREFIX + c * 32 for c in "123"]
SECRET = "Zephyrine keeps the red ledger"


class Bank:
    """Three conversations, all standing, and one fact. `bad` is {document id: status or a body that isn't JSON}."""

    def __init__(self):
        self.bad, self.tags, self.meta, self.facts = {}, {}, {}, 1

    def __call__(self, req):
        path, q = req.url.path.split(f"/banks/{MID}", 1)[1], req.url.params
        if path == "/documents":
            at, n = int(q.get("offset") or 0), int(q["limit"])
            return httpx.Response(200, json={"items": [{"id": i} for i in IDS[at:at + n]], "total": 3})
        if path.startswith("/documents/"):
            rid = path.rsplit("/", 1)[1]
            bad = self.bad.get(rid)
            if isinstance(bad, int):
                if not bad:
                    raise httpx.ConnectError("gone")
                return httpx.Response(bad, json={"detail": SECRET})
            if bad:
                return httpx.Response(200, text=bad)
            return httpx.Response(200, json={"id": rid, "tags": self.tags.get(rid, []), "original_text": "words",
                                             "document_metadata": self.meta.get(rid, {})})
        if path == "/memories/list":
            facts = [{"id": f"f{i + 1}", "text": "a fact", "fact_type": "world"} for i in range(self.facts)]
            at, n = int(q.get("offset") or 0), int(q["limit"])
            return httpx.Response(200, json={"items": facts[at:at + n], "total": len(facts)})
        return httpx.Response(200, json={"items": [], "total": 0})


@pytest.fixture
def on(monkeypatch):
    b = Bank()
    monkeypatch.setattr(hindsight, "transport", httpx.MockTransport(b))
    return b, hindsight.Hindsight("http://hindsight.test", "k")


def run(c):
    return asyncio.run(c)


def ids(rows):
    return [r["id"] for r in rows]


@pytest.mark.parametrize("bad", [500, 422, "not json {"])
def test_the_rest_come_and_the_broken_one_is_said(on, bad, capsys):
    b, p = on
    b.bad = {IDS[1]: bad}
    why = f"HTTP {bad}" if isinstance(bad, int) else "not JSON"
    got = run(p.prime(MID, 5000))
    assert ids(got["records"]) == [IDS[0], IDS[2]] and got["partial"] == {"read": 2, "of": 3, "unread": 1}
    lines = [f"[memories] hindsight could not read 1 of 3 records for {w}: {why}" for w in ("a task's standing instructions", "a list")]
    for types, rest in ((["episode"], [IDS[0], IDS[2]]), (None, [IDS[0], IDS[2], "f1"])):
        got = run(p.list(MID, {"types": types}))
        assert ids(got["records"]) == rest and got["unread"] == {"count": 1, "record_ids": [IDS[1]]}
        assert got["degraded"] == ["read:unread:1"]
    got = run(p.recall(MID, {}))
    assert [r["record"]["id"] for r in got["results"]] == [IDS[0], IDS[2], "f1"] and "read:unread:1" in got["degraded"]
    out = capsys.readouterr().out
    assert out.splitlines() == [lines[0], lines[1], lines[1], lines[1]] and SECRET not in out


def test_when_none_can_be_read_it_is_an_error(on):
    b, p = on
    b.bad = dict.fromkeys(IDS, 500)
    b.facts = 0
    for read in (p.prime(MID, 5000), p.list(MID, {"types": ["episode"]}), p.list(MID, {}), p.recall(MID, {})):
        with pytest.raises(mp.MemoryError) as e:
            run(read)
        assert e.value.status == 503 and e.value.message == hindsight.NOT_READ
    b.facts = 1                                                             # its facts can be shown: they are, and the rest said
    got = run(p.list(MID, {}))
    assert ids(got["records"]) == ["f1"] and got["unread"]["count"] == 3


@pytest.mark.parametrize("bad", [0, 429, 502, 503, 504, 401])
def test_hindsight_not_answering_or_not_now_is_an_error_not_a_broken_record(on, bad):
    b, p = on
    b.bad = {IDS[1]: bad}
    for read in (p.prime(MID, 5000), p.list(MID, {"types": ["episode"]}), p.list(MID, {})):
        with pytest.raises(mp.MemoryError):
            run(read)


def test_a_broken_one_beside_a_forgotten_one_is_no_error(on):
    b, p = on
    b.bad, b.tags = {IDS[0]: 500, IDS[1]: 500}, {IDS[2]: ["forgotten"]}
    got = run(p.list(MID, {"types": ["episode"]}))
    assert got["records"] == [] and got["unread"]["count"] == 2


def test_a_page_counts_the_broken_one_so_the_next_page_repeats_nothing(on):
    b, p = on
    b.bad, b.facts = {IDS[0]: 500}, 3
    for size, one, two in ((3, IDS[1:], ["f1", "f2", "f3"]), (4, [*IDS[1:], "f1"], ["f2", "f3"])):
        first = run(p.list(MID, {"limit": size}))
        rest = run(p.list(MID, {"limit": size, "cursor": first["next"]}))
        assert ids(first["records"]) == one and ids(rest["records"]) == two and rest["next"] is None


def test_one_that_is_gone_since_the_listing_is_not_a_broken_one(on):
    b, p = on
    b.bad = {IDS[1]: 404}
    assert "partial" not in run(p.prime(MID, 5000)) and "unread" not in run(p.list(MID, {}))


def test_nothing_broken_says_nothing(on, capsys):
    b, p = on
    assert set(run(p.list(MID, {}))) == {"records", "next"} and "partial" not in run(p.prime(MID, 5000))
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("bad", ["{", "[]", "7", "null", 5])
def test_damaged_attributes_cost_only_themselves(on, bad):
    b, p = on
    b.meta = {IDS[0]: {"hr_attributes": bad, "hr_writer": bad, "hr_parts": "{"}}
    got = run(p.list(MID, {"types": ["episode"]}))["records"][0]
    assert (got["attributes"], got["written_by"]) == ({}, {"kind": "provider", "id": "hindsight"})
    assert mp.text_of(got["content"]) == "words"


def test_the_broken_one_alone_is_still_an_error(on):
    b, p = on
    b.bad = {IDS[1]: 500}
    with pytest.raises(mp.MemoryError):
        run(p.get(MID, IDS[1]))


@pytest.mark.parametrize("stored,read", [("3", 3), (4, 4), (None, 1), ("", 1), ("x", 1), ([], 1), ({"a": 1}, 1), ("-2", 1), (float("inf"), 1)])
def test_a_stored_version_that_is_no_number_reads_as_one(stored, read):
    assert mp.version_of(stored) == read
    if stored == "x":
        assert mem0.Mem0._out({"id": "m1", "memory": "w", "metadata": {mem0._RESERVED + "version": stored}})["version"] == 1
        assert hindsight.Hindsight._stated("r", "w", {"hr_version": stored}, None, True)["version"] == 1
        node = {"uuid": "u", "attributes": {"hr_version": stored}, "summary": "w"}
        assert graphiti.Graphiti("http://g.test", "k")._node_out(MID, node)["version"] == 1
    assert json.dumps(mp.version_of(stored))


def test_list_all_with_include_all_counts_invalidated_facts(monkeypatch):
    facts = [
        {"id": "f1", "text": "active", "fact_type": "world", "state": hindsight.ACTIVE},
        {"id": "f2", "text": "old one", "fact_type": "world", "state": "invalidated"},
        {"id": "f3", "text": "old two", "fact_type": "world", "state": "invalidated"},
    ]

    def handler(req):
        path, q = req.url.path.split(f"/banks/{MID}", 1)[1], req.url.params
        if path == "/memories/list":
            state = q.get("state")
            shown = [f for f in facts if not state or f["state"] == state]
            at, n = int(q.get("offset") or 0), int(q["limit"])
            return httpx.Response(200, json={"items": shown[at:at + n], "total": len(shown)})
        return httpx.Response(200, json={"items": [], "total": 0})

    monkeypatch.setattr(hindsight, "transport", httpx.MockTransport(handler))
    p = hindsight.Hindsight("http://hindsight.test", "k")

    # default (active only) returns only the valid fact
    assert ids(run(p.list(MID, {}))["records"]) == ["f1"]

    # include="all" paginates through both valid and invalidated facts
    seen, cursor = [], None
    while True:
        page = run(p.list(MID, {"include": "all", "limit": 1, **({"cursor": cursor} if cursor else {})}))
        seen += ids(page["records"])
        cursor = page["next"]
        if cursor is None:
            break
    assert seen == ["f1", "f2", "f3"]

    # include="all" still returns invalidated facts when zero valid facts exist
    facts[:] = facts[1:]
    got = run(p.list(MID, {"include": "all"}))
    assert ids(got["records"]) == ["f2", "f3"] and got["next"] is None
