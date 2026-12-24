"""A forget on Hindsight closes every fact of the record, however many, or none is said forgotten."""
from __future__ import annotations

import asyncio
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
            return httpx.Response(200, json={"items": [{"id": u} for u in page], "total": len(mine)})
        if m == "PATCH" and p.startswith(B + "/memories/"):
            self.closed.add(p.rsplit("/", 1)[1])
            return httpx.Response(200, json={})
        if p == f"{B}/documents/{RID}":
            if m == "PATCH":
                import json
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


@pytest.mark.parametrize("how", ["404", "500", "empty", "same"])
def test_a_listing_not_read_whole_changes_nothing_and_a_retry_ends_it(monkeypatch, how):
    b = Bank(1, hindsight.UNIT_PAGE + 5, how)
    with pytest.raises(mp.MemoryError):
        forget(monkeypatch, b)
    assert not b.closed and "forgotten" not in b.tags
    b.how = ""
    forget(monkeypatch, b)
    assert b.closed == set(b.units)
