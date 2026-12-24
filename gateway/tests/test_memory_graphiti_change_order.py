"""Revising or forgetting a stated record on Graphiti drops what Graphiti read of it first and changes the record last, so a
step that fails leaves the record as it was and asking again ends it. Changed first, the record left its copies behind: a
second revise saw the same words and dropped nothing, and a second forget found no active record."""
from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import memory_graphiti as mg  # noqa: E402
import memory_plane as mp  # noqa: E402

run = asyncio.run
MID, U = "hmem_order", "0b6a0d5e-1111-4222-8333-444455556666"
WRITER = {"kind": "member", "id": "ada@example.com"}
OLD, NEW = "It renews every March.", "It renews every April."
NODE = f"/groups/{MID}/nodes/{U}"
# the record is read (its copies with it), then its copies are looked up to drop them, each is dropped, the record changed
STEPS = [("LIST", 1), ("LIST", 2), ("DROP", "ep-1"), ("DROP", "ep-2"), ("PUT", NODE)]


class Server:
    """Our Graphiti server's routes, holding one stated record, two copies of it and one of another record's. `fail` is a
    step that answers 500 once."""

    def __init__(self, before: int = 0):
        self.fail, self.read, self.limits = None, [], []
        self.node = {"uuid": U, "name": OLD, "summary": OLD, "labels": ["Entity"], "episodes": [], "created_at": "2026-11-15T08:00:00Z",
                     "attributes": {"hr_stated": "1", "hr_type": "fact", "hr_version": 1, "hr_text": OLD, "hr_attributes": "{}",
                                    "hr_refs": "[]", "hr_writer": json.dumps(WRITER)}}
        self.eps = {f"talk-{i}": {"uuid": f"talk-{i}", "name": "", "content": "x"} for i in range(before)}
        for uid, of in (("ep-1", U), ("ep-2", U), ("ep-other", "another")):
            self.eps[uid] = {"uuid": uid, "name": mg.READ + of, "content": OLD}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path, m, tail = req.url.path, req.method, req.url.path.split("/")
        step = ("DROP", tail[4]) if m != "GET" and tail[3:4] == ["episodes"] else (m, path)
        if path == f"/groups/{MID}/episodes":
            step = ("LIST", len(self.limits) + 1)
        if step == self.fail:
            self.fail = None
            return httpx.Response(500, json={})
        if path == "/check":
            return httpx.Response(200, json={"ok": True, "server": mg.SERVER})
        if path.endswith("/pending"):
            return httpx.Response(200, json={"pending": 0})
        if path == f"/groups/{MID}/episodes":
            self.limits.append(int(req.url.params["limit"]))
            return httpx.Response(200, json=list(self.eps.values())[: self.limits[-1]])
        if step[0] == "DROP":
            ep = self.eps.get(step[1])
            if not ep:
                return httpx.Response(404, json={})
            assert m == "DELETE", "a copy is deleted, never only closed"
            del self.eps[step[1]]
            return httpx.Response(200, json={})
        if path == "/episodes":
            self.read.append(json.loads(req.content)["content"])
            return httpx.Response(200, json={"queued": True})
        assert path == NODE, path
        if m == "PUT":
            self.node.update(json.loads(req.content))
        return httpx.Response(200, json=self.node)

    def copies(self) -> list[str]:
        """What is still read of the record: its copies that weren't dropped."""
        return [k for k, e in self.eps.items() if e["name"] == mg.READ + U]


@pytest.fixture
def on(monkeypatch):
    def use(**k):
        s = Server(**k)
        monkeypatch.setattr(mg, "transport", httpx.MockTransport(s))
        mg._SERVERS.clear()
        return s, mg.Graphiti("http://graphiti.test", "k")
    return use


def _revise(g, text: str = NEW):
    return run(g.revise(MID, mg.NODE + U, {"content": [{"type": "text", "text": text}]}, WRITER))


@pytest.mark.parametrize("fails", STEPS)
def test_a_revise_that_fails_keeps_the_old_words_and_a_retry_ends_it(on, fails):
    s, g = on()
    s.fail = fails
    with pytest.raises(mp.MemoryError):
        _revise(g)
    assert s.fail is None and s.node["attributes"]["hr_text"] == OLD and s.read == []
    out = _revise(g)
    assert out["version"] == 2 and out["content"][0]["text"] == NEW
    assert s.copies() == [] and s.read == [NEW] and "ep-other" in s.eps


@pytest.mark.parametrize("fails", STEPS)
def test_a_forget_that_fails_leaves_the_record_and_a_retry_ends_it(on, fails):
    s, g = on()
    s.fail = fails
    with pytest.raises(mp.MemoryError):
        run(g.forget(MID, mg.NODE + U, WRITER))
    assert s.fail is None and "hr_status" not in s.node["attributes"]
    assert run(g.forget(MID, mg.NODE + U, WRITER))["status"] == "forgotten"
    assert s.copies() == [] and "ep-other" in s.eps


@pytest.mark.parametrize("change", ["revise", "forget"])
def test_a_record_that_goes_missing_meanwhile_is_an_error_never_done(on, monkeypatch, change):
    s, g = on()
    real = g._call

    async def call(method, path, **k):
        return httpx.Response(404, json={}) if method == "PUT" else await real(method, path, **k)
    monkeypatch.setattr(g, "_call", call)
    with pytest.raises(mp.MemoryError):
        _revise(g) if change == "revise" else run(g.forget(MID, mg.NODE + U, WRITER))


def test_a_change_that_leaves_the_words_drops_and_reads_nothing(on):
    s, g = on()
    run(g.revise(MID, mg.NODE + U, {"attributes": {"team": "a"}}, WRITER))
    assert s.copies() == ["ep-1", "ep-2"] and s.read == []


@pytest.mark.parametrize("change", ["revise", "forget"])
def test_a_copy_past_the_first_read_of_episodes_is_dropped_too(on, monkeypatch, change):
    monkeypatch.setattr(mg, "EPISODES_MOST", 4)
    s, g = on(before=9)
    _revise(g) if change == "revise" else run(g.forget(MID, mg.NODE + U, WRITER))
    assert s.copies() == [] and s.limits[-3:] == [4, 8, 16]


@pytest.mark.parametrize("change", ["revise", "forget"])
def test_episodes_that_are_not_listed_are_an_error_never_no_copies(on, monkeypatch, change):
    s, g = on()
    real = g._call

    async def call(method, path, **k):
        return httpx.Response(404, json={"detail": "Not Found"}) if path.endswith("/episodes") and method == "GET" else await real(method, path, **k)
    monkeypatch.setattr(g, "_call", call)
    assert run(g.get(MID, mg.NODE + U))["status"] == "active", "reading the record needs no list of episodes"
    with pytest.raises(mp.MemoryError):
        _revise(g) if change == "revise" else run(g.forget(MID, mg.NODE + U, WRITER))
    assert s.node["attributes"]["hr_text"] == OLD and "hr_status" not in s.node["attributes"] and s.copies() == ["ep-1", "ep-2"]


@pytest.mark.parametrize("status, body", [(404, {}), (404, {"uuid": "e1", "fact": OLD, "attributes": {"hr_forgotten": "1"}}), (500, {}), (200, None)])
def test_a_connection_is_said_forgotten_only_when_the_server_closed_it(monkeypatch, status, body):
    edge = {"uuid": "e1", "name": "RENEWS", "fact": OLD, "source": U, "target": "t"}

    def server(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/close"):
            return httpx.Response(status, json={**edge, "attributes": {"hr_forgotten": "1"}} if body is None else body)
        if req.url.path.endswith("/pending"):
            return httpx.Response(200, json={"pending": 0})
        return httpx.Response(200, json=[] if req.url.path.endswith("/episodes") else edge)
    monkeypatch.setattr(mg, "transport", httpx.MockTransport(server))
    forget = mg.Graphiti("http://graphiti.test", "k").forget(MID, mg.EDGE + "e1", WRITER)
    if status == 200:
        assert run(forget)["status"] == "forgotten"
    else:
        with pytest.raises(mp.MemoryError):
            run(forget)


@pytest.mark.parametrize("status", [404, 500])
def test_words_not_taken_to_be_read_are_logged_with_a_count_and_none_of_them(on, monkeypatch, capsys, status):
    s, g = on()
    monkeypatch.setattr(mg, "_unread", 0)
    real = s.__call__

    def server(req: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"detail": NEW}) if req.url.path == "/episodes" else real(req)
    monkeypatch.setattr(mg, "transport", httpx.MockTransport(server))
    assert _revise(g)["version"] == 2 and _revise(g, "It renews in May.")["version"] == 3, "the record is revised either way"
    said = [x for x in capsys.readouterr().out.splitlines() if "took no copy" in x]
    assert [x.rsplit(": ", 1)[1] for x in said] == ["1 since start", "2 since start"]
    assert all(w not in "\n".join(said) for w in ("renews", U, MID, "ada@"))


def test_words_taken_to_be_read_are_not_logged(on, capsys):
    _revise(on()[1])
    assert "took no copy" not in capsys.readouterr().out


def test_a_copy_left_of_a_record_that_is_already_gone_goes_when_its_erase_is_asked_for_again(monkeypatch):
    """An erase that stopped after its record was gone, with a copy read meanwhile."""
    class Gone(Server):
        def __call__(self, req):
            return httpx.Response(404, json={}) if req.url.path == NODE else super().__call__(req)
    s = Gone()
    monkeypatch.setattr(mg, "transport", httpx.MockTransport(s))
    g = mg.Graphiti("http://graphiti.test")
    assert run(g.erase(MID, [mg.NODE + U])) == {"erased": [mg.NODE + U], "unreachable": []}
    assert list(s.eps) == ["ep-other"]
    assert run(g.erase(MID, [mg.NODE + U])) == {"erased": [], "unreachable": []}        # nothing was left
