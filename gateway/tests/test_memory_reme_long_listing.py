"""ReMe's list stops at the limit it is asked with and says nothing of what is past it. A memory's files are asked for again
with twice the limit while the answer comes back full, so nothing past the first answer is missing; past the most that is
ever asked for, every reader says the list was cut."""
from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import memory_plane as mp  # noqa: E402
import memory_reme as reme  # noqa: E402

run = asyncio.run
MID, ME = "hmem_" + "a" * 32, {"kind": "member", "id": "ada@example.com"}


def rid(i: int) -> str:
    return "hrec_" + f"{i:032x}"


class Server:
    """ReMe 0.4.2.2's list over `n` records, the last one standing and the one that is `last`: at most `limit` files, in the
    order it walks them. `fail` is the number of a list that answers that it failed."""

    def __init__(self, n: int):
        self.files = {f"digest/{MID}/{rid(i)}.md": {"hr_id": rid(i), "hr_type": "fact", "hr_version": 1, "hr_status": "active",
                                                    "hr_written_at": f"2026-11-01T00:00:{i:02d}Z", "hr_attributes": {"standing": i == n - 1}}
                      for i in range(n)}
        self.last, self.limits, self.fail, self.saved = rid(n - 1), [], 0, {}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        route, b = req.url.path.strip("/"), json.loads(req.content)
        if route == "list":
            self.limits.append(b["limit"])
            if len(self.limits) == self.fail:
                return httpx.Response(200, json={"success": False, "answer": "PermissionError", "metadata": {}})
            return httpx.Response(200, json={"success": True, "metadata": {"items": list(self.files)[: b["limit"]]}})
        at = b["path"]
        if route == "stat":
            return httpx.Response(200, json={"success": at in self.files, "metadata": {"exists": at in self.files, "frontmatter": self.files.get(at)}})
        if route == "load":
            return httpx.Response(200, json={"success": True, "answer": "---\n---\n\nwords"} if at in self.files else {"success": False, "answer": "Error: file does not exist"})
        if route == "save":
            self.saved[at] = b["content"]
        elif route == "frontmatter_update":
            self.files[at].update(b["metadata"])
        elif route == "delete" and not self.files.pop(at, None):
            return httpx.Response(200, json={"success": False, "metadata": {"error": "not found"}})
        return httpx.Response(200, json={"success": True, "metadata": {}})


@pytest.fixture
def on(monkeypatch):
    def use(n: int, first: int = 2, most: int = 16):
        s = Server(n)
        monkeypatch.setattr(reme, "FILES_MOST", first)
        monkeypatch.setattr(reme, "LISTED_MOST", most)
        monkeypatch.setattr(reme, "transport", httpx.MockTransport(s))
        return s, reme.ReMe("http://reme.test", "k")
    return use


@pytest.mark.parametrize("n, asked", [(1, [2]), (3, [2, 4]), (9, [2, 4, 8, 16]), (15, [2, 4, 8, 16])])
def test_the_list_is_asked_again_until_it_is_shorter_than_asked(on, n, asked):
    s, p = on(n)
    count = run(p.count(MID))
    assert count == n and not isinstance(count, mp.AtLeast) and s.limits == asked


@pytest.mark.parametrize("n, cap", [(4, 0), (9, 4)], ids=["exactly that many", "a cap of the server's own"])
def test_a_list_that_gives_no_more_for_a_larger_limit_may_be_cut(on, monkeypatch, capsys, n, cap):
    """The two can't be told apart from outside: every file the list names is read and changed as ever, and none past it is
    said not to be there."""
    s, p = on(n)
    if cap:
        real = s.__call__

        def capped(req):
            b = json.loads(req.content)
            return real(httpx.Request("POST", req.url, json={**b, "limit": min(b["limit"], cap)} if "limit" in b else b))
        monkeypatch.setattr(reme, "transport", httpx.MockTransport(capped))
    count = run(p.count(MID))
    assert count == 4 and isinstance(count, mp.AtLeast) and len(s.limits) == 3
    assert "reme gave 4 files again for a larger limit (8)" in capsys.readouterr().out
    page = run(p.list(MID, {}))
    assert len(page["records"]) == 4 and page["degraded"] == ["reme:capped_at_4_files"]
    assert run(p.erase(MID, [rid(3)]))["erased"] == [rid(3)]
    s.files[f"digest/{MID}/{rid(3)}.md"] = {"hr_id": rid(3)}
    with pytest.raises(mp.MemoryError) as e:
        run(p.erase(MID, [rid(99)]))
    assert e.value.status == 422


def test_the_most_is_never_passed(on):
    s, p = on(40, first=3, most=10)
    count = run(p.count(MID))
    assert count == 10 and isinstance(count, mp.AtLeast) and s.limits == [3, 6, 10]


def test_every_reader_sees_a_record_past_the_first_answer(on):
    s, p = on(9)
    page = run(p.list(MID, {"limit": 50}))
    assert len(page["records"]) == 9 and "degraded" not in page
    assert run(p.recall(MID, {"limit": 50}))["degraded"] == []
    primed = run(p.prime(MID, 4000))
    assert [x["id"] for x in primed["records"]] == [s.last] and primed["truncated"] is False
    assert run(p.get(MID, s.last))["id"] == s.last and len(run(p.history(MID, s.last))) == 1
    made = run(p.remember(MID, {"type": "fact", "content": [], "references": [{"rel": "about", "record_id": s.last}]}, ME))
    assert f"[[digest/{MID}/{s.last}.md]]" in s.saved[f"digest/{MID}/{made['id']}.md"]
    assert run(p.revise(MID, s.last, {"title": "t"}, ME))["version"] == 2
    assert run(p.forget(MID, s.last, ME))["status"] == "forgotten"
    assert run(p.erase(MID, [s.last]))["erased"] == [s.last] and len(s.files) == 8


def test_a_list_cut_at_the_most_is_said_by_every_reader(on):
    s, p = on(9, most=8)
    said = ["reme:capped_at_8_files"]
    assert run(p.list(MID, {"limit": 50}))["degraded"] == said
    assert run(p.recall(MID, {"limit": 50}))["degraded"] == said
    assert run(p.prime(MID, 4000)) == {"records": [], "tokens": 0, "truncated": True}
    before = json.dumps(s.files)
    for ask in (p.get(MID, s.last), p.history(MID, s.last), p.revise(MID, s.last, {"title": "t"}, ME), p.forget(MID, s.last, ME), p.erase(MID, [s.last])):
        with pytest.raises(mp.MemoryError) as e:
            run(ask)
        assert e.value.status == 422, "never said not to be there"
    assert json.dumps(s.files) == before and s.saved == {}
    assert run(p.get(MID, rid(0)))["id"] == rid(0), "one the list names is read as ever"
    made = run(p.remember(MID, {"type": "fact", "content": [], "references": [{"rel": "about", "record_id": s.last}]}, ME))
    assert made["references"][0]["record_id"] == s.last and "[[" not in s.saved[f"digest/{MID}/{made['id']}.md"]


@pytest.mark.parametrize("n, most", [(9, 8), (9, 16)], ids=["cut", "whole"])
def test_a_write_that_closes_others_is_refused_when_the_list_may_be_cut(on, n, most):
    """The value it replaces may be past the list: it would stay open beside the new one."""
    s, p = on(n, most=most)
    subject = "hrec_" + "9" * 32
    s.files[f"digest/{MID}/{s.last}.md"].update(hr_attributes={"holds": "one", "predicate": "lives in", "value": "Paris"},
                                                hr_refs=[{"rel": "subject", "record_id": subject}])
    fact = {"type": "fact", "content": [{"type": "text", "text": "lives in Lyon"}], "references": [{"rel": "subject", "record_id": subject}],
            "attributes": {"holds": "one", "predicate": "lives in", "value": "Lyon"}}
    if most > n:
        assert run(mp.remember(p, MID, fact, ME))["closed"] == [s.last]
        return
    with pytest.raises(mp.MemoryError) as e:
        run(mp.remember(p, MID, fact, ME))
    assert e.value.status == 503 and "Nothing was kept" in e.value.message and s.saved == {}


def test_a_graph_says_its_listing_was_cut(on, monkeypatch):
    s, p = on(9, most=8)
    memory = {"id": MID, "name": "m", "provider": "reme"}

    async def reach(*a):
        return [memory], False

    async def provider_of(m):
        return p
    monkeypatch.setattr(mp, "reach_below", reach)
    monkeypatch.setattr(mp, "provider_of", provider_of)
    assert "reme:capped_at_8_files" in run(mp.graph("org", memory, []))["degraded"]


@pytest.mark.parametrize("ask", ["count", "list", "get", "erase"])
def test_a_longer_list_that_fails_is_an_error_never_the_shorter_one(on, ask):
    s, p = on(9)
    s.fail = 2
    with pytest.raises(mp.MemoryError):
        run({"count": lambda: p.count(MID), "list": lambda: p.list(MID, {}), "get": lambda: p.get(MID, s.last), "erase": lambda: p.erase(MID, [s.last])}[ask]())
    assert len(s.files) == 9


def test_deleting_a_whole_memory_needs_no_listing(on):
    s, p = on(9)
    s.files[f"digest/{MID}"] = {}
    run(p.drop(MID))
    assert s.limits == []
