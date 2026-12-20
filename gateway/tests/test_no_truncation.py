"""What a person or an agent wrote, and what a tool, a model or a vendor answered, goes on whole. Where a list is
paged, the answer says there is more and how to read on; where a provider has a hard limit, the request is refused
naming it. One test per area that used to cut."""
from __future__ import annotations

import asyncio
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import call_shell  # noqa: E402
import memory_plane as mp  # noqa: E402
import memory_tools as mt  # noqa: E402
import setup_compose as sx  # noqa: E402

BIG = "w" * 120_000


class Seam:
    """A memory seam that answers large results and records what it was asked."""

    def __init__(self, truncated=False):
        self.asked, self.truncated = [], truncated

    async def entries(self):
        return [{"memory": {"id": "m-notes", "name": "Notes", "description": ""}, "write": True, "default": True}]

    async def offers(self):
        return {"files": False, "queries": False, "operations": False, "languages": []}

    async def recall(self, mid, body):
        self.asked.append(("recall", body))
        return {"results": [{"record": {"id": "r1", "type": "note", "content": BIG}, "score": 1.0}]}

    async def graph(self, mid, body):
        self.asked.append(("graph", body))
        return {"nodes": [{"record": {"id": "r1", "type": "note", "content": "x"}, "memory": mid}], "edges": [],
                "truncated": self.truncated}

    async def revise(self, mid, rid, patch):
        self.asked.append(("revise", patch))
        return {"id": rid, "memory_id": mid, "type": "note", "content": "c"}


def _call(seam, name, **args):
    return asyncio.run(mt.call(seam, name, args))


def test_a_memory_tools_answer_is_whole_and_the_agents_own_limit_is_kept():
    seam = Seam()
    text, err = _call(seam, "memory_recall", memory="m-notes", query="q", limit=120)
    assert not err and BIG in text and "(cut" not in text
    assert seam.asked[-1][1]["limit"] == 120


def test_a_memory_graph_takes_a_limit_and_says_when_more_are_connected():
    seam = Seam(truncated=True)
    text, err = _call(seam, "memory_graph", memory="m-notes", limit=900)
    assert not err and seam.asked[-1][1]["limit"] == 900
    out = json.loads(text)
    assert out["truncated"] is True and "larger `limit`" in out["note"]
    text, _ = _call(Seam(), "memory_graph", memory="m-notes")
    assert "note" not in json.loads(text)


def test_a_revisions_reason_is_kept_whole():
    seam = Seam()
    reason = "because " + "r" * 3000
    _, err = _call(seam, "memory_revise", memory="m-notes", record="r1", content="new", reason=reason)
    assert not err and seam.asked[-1][1]["attributes"]["revision_reason"] == reason


def test_a_memorys_name_and_description_and_a_records_title_are_whole():
    name, description = mp._clean("n" * 400, "d" * 9000)
    assert name == "n" * 400 and description == "d" * 9000
    assert mp.title_of("t" * 5000) == "t" * 5000
    with pytest.raises(mp.MemoryError):
        mp.title_of("two\nlines")
    with pytest.raises(mp.MemoryError):
        mp._clean("  ", "")


def test_every_page_of_a_subjects_facts_is_read():
    class Prov:
        def __init__(self, pages, repeat=False):
            self.pages, self.repeat, self.reads = pages, repeat, 0

        async def list(self, mid, q):
            self.reads += 1
            n = int(q["cursor"] or 0)
            rec = {"id": f"f{n}", "attributes": {"holds": "one", "predicate": "lives in"},
                   "references": [{"rel": "subject", "record_id": "p1"}]}
            nxt = "" if n + 1 >= self.pages else ("0" if self.repeat and n == 2 else str(n + 1))
            return {"records": [rec], "next": nxt}
    p = Prov(30)
    got = asyncio.run(mp._facts_about(p, "m", "p1", "lives in"))
    assert len(got) == 30 and p.reads == 30                               # past the old 20 pages
    p = Prov(30, repeat=True)
    asyncio.run(mp._facts_about(p, "m", "p1", "lives in"))
    assert p.reads == 4                                                    # a cursor answered twice ends the read


def test_why_a_call_has_no_shell_is_said_whole():
    reason = "the runner said: " + "x" * 900
    assert call_shell.note(reason) == f"_Note: the {call_shell.TOOL} tool was not offered on this call: {reason}._"


def test_what_the_builder_composes_is_kept_whole_by_default():
    long = "line " * 5000
    assert sx._block(long) == long.strip()
    assert sx._line("x" * 9000) == "x" * 9000
    assert sx.INSTR_MAX is None and sx.EXAMPLE_MAX is None


def test_a_tool_answer_kept_on_a_turn_and_a_skipped_skills_reason_are_whole(monkeypatch):
    import app as gw

    out = "result " * 4000                                                  # 28,000 bytes, past the old 8 KiB
    assert gw._turn_tool_output(out) == out
    monkeypatch.setattr(gw, "_builtin_skills", lambda: {})
    (kind, text), = gw._blocks_from_canonical({"type": "system", "subtype": "skills_unavailable",
                                                "skills": [{"name": f"s{i}", "reason": "r" * 300} for i in range(20)]})
    assert all(f'"s{i}" ({"r" * 300})' in text for i in range(20)) and "more" not in text
    assert gw._memory_save_failed("The provider said: " + "e" * 900) == "The provider said: " + "e" * 900
