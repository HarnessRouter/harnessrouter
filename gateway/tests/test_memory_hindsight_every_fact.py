"""A forget on Hindsight closes every fact of the record, however many, or none is said forgotten. A revision replaces what
Hindsight read of the old words before the record gets its new ones, so a failure leaves both as they were."""
from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import memory_hindsight as hindsight  # noqa: E402
import memory_plane as mp  # noqa: E402

MID, ME = "hmem_x", {"kind": "member", "id": "ada"}
B = f"/v1/default/banks/{MID}"
RID = hindsight.PREFIX + "1" * 32
COPY = hindsight.Hindsight._copy_of(RID)


class Bank:
    """The listing by document_id, limit and offset with its total; `how` breaks one of its pages."""

    def __init__(self, stated, read, how=""):
        self.units = {**{f"s{i}": RID for i in range(stated)}, **{f"c{i}": COPY for i in range(read)}}
        self.how, self.closed, self.tags = how, set(), ["t:fact"]

    def __call__(self, req):
        p, q, m = req.url.path, req.url.params, req.method
        if p == B + "/memories/list":
            mine, at, n = [u for u, d in self.units.items() if d == q["document_id"]], int(q.get("offset", 0)), int(q["limit"])
            if at and self.how in ("404", "500"):
                return httpx.Response(int(self.how), json={})
            page = [] if at and self.how == "empty" else mine[:n] if self.how == "same" else mine[at:at + n]
            total = {} if self.how == "no total" else {"total": None} if self.how == "null total" else {"total": len(mine)}
            return httpx.Response(200, json={"items": [{"id": u} for u in page], **total})
        if m == "PATCH" and p.startswith(B + "/memories/"):
            self.closed.add(p.rsplit("/", 1)[1])
            return httpx.Response(200, json={})
        if p == f"{B}/documents/{RID}":
            if m == "PATCH":
                self.tags = json.loads(req.content)["tags"]
            return httpx.Response(200, json={"id": RID, "tags": self.tags, "document_metadata": {"hr_stated": "1"}, "original_text": "x"})
        return httpx.Response(200, json={})


def forget(monkeypatch, bank):
    monkeypatch.setattr(hindsight, "transport", httpx.MockTransport(bank))
    return asyncio.run(hindsight.Hindsight("http://hindsight.test", "k").forget(MID, RID, ME))


@pytest.mark.parametrize("stated,read", [(1, 0), (1, 201), (1, hindsight.UNIT_PAGE), (1, 2 * hindsight.UNIT_PAGE + 3)])
def test_every_fact_is_closed(monkeypatch, stated, read):
    b = Bank(stated, read)
    assert forget(monkeypatch, b)["status"] == "forgotten"
    assert b.closed == set(b.units) and "forgotten" in b.tags


@pytest.mark.parametrize("how", ["404", "500", "empty", "same", "no total", "null total"])
def test_a_listing_not_read_whole_changes_nothing_and_a_retry_ends_it(monkeypatch, how):
    b = Bank(1, hindsight.UNIT_PAGE + 5, how)
    with pytest.raises(mp.MemoryError):
        forget(monkeypatch, b)
    assert not b.closed and "forgotten" not in b.tags
    b.how = ""
    forget(monkeypatch, b)
    assert b.closed == set(b.units)


def test_a_bank_that_is_gone_is_no_record_without_facts(monkeypatch):
    def gone(req):
        return httpx.Response(404, json={}) if req.url.path.endswith("/memories/list") else Bank(1, 0)(req)
    with pytest.raises(mp.MemoryError):
        forget(monkeypatch, gone)


# ── a revision whose copy isn't taken ─────────────────────────────────────────────────────────
class Docs:
    """The record and its copy as documents; `fail` names one whose next retain answers `status`."""

    def __init__(self):
        meta = hindsight.Hindsight._meta({"type": "fact", "content": [{"type": "text", "text": "old"}]}, ME)
        self.docs, self.meta, self.fail, self.status, self.order = {RID: "old", COPY: "old"}, meta, None, 500, []

    def __call__(self, req):
        if req.method == "POST" and req.url.path == B + "/memories":
            item = json.loads(req.content)["items"][0]
            if item["document_id"] == self.fail:
                self.fail = None
                return httpx.Response(self.status, json={})
            self.order.append(item["document_id"])
            self.docs[item["document_id"]] = item["content"]
            if item["document_id"] == RID:
                self.meta = item["metadata"]
            return httpx.Response(200, json={"operation_id": "o"})
        if req.url.path == f"{B}/documents/{RID}":
            return httpx.Response(200, json={"id": RID, "tags": ["t:fact"], "document_metadata": self.meta, "original_text": self.docs[RID]})
        return httpx.Response(200, json={"items": [], "total": 0})


def revise(monkeypatch, d, **patch):
    monkeypatch.setattr(hindsight, "transport", httpx.MockTransport(d))
    return asyncio.run(hindsight.Hindsight("http://hindsight.test", "k").revise(MID, RID, patch, ME))


@pytest.mark.parametrize("status", [404, 500])
@pytest.mark.parametrize("fails", [COPY, RID])
def test_a_revision_that_fails_keeps_the_old_words_and_a_retry_replaces_both(monkeypatch, fails, status):
    d, new = Docs(), [{"type": "text", "text": "new"}]
    d.fail, d.status = fails, status
    with pytest.raises(mp.MemoryError):
        revise(monkeypatch, d, content=new)
    assert d.docs[RID] == "old"
    assert revise(monkeypatch, d, content=new)["version"] == 2
    assert d.docs == {RID: "new", COPY: "new"}


def test_a_revision_of_no_words_reads_no_copy(monkeypatch):
    d = Docs()
    revise(monkeypatch, d, attributes={"kind": "x"})
    assert d.order == [RID]


def test_a_first_copy_not_taken_costs_no_record(monkeypatch):
    class First(Docs):
        def __call__(self, req):
            if req.method == "POST" and json.loads(req.content or b"{}").get("async"):
                return httpx.Response(500, json={})
            return super().__call__(req)
    monkeypatch.setattr(hindsight, "transport", httpx.MockTransport(First()))
    out = asyncio.run(hindsight.Hindsight("http://hindsight.test", "k").remember(MID, {"type": "fact", "content": [{"type": "text", "text": "a"}]}, ME))
    assert out["status"] == "active"
