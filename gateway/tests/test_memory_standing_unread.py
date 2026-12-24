"""Standing instructions that couldn't be read are said to the agent in one sentence, never taken as none kept."""
from __future__ import annotations

import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import memory_local  # noqa: E402
import memory_plane as mp  # noqa: E402
import memory_tools as mt  # noqa: E402

RULE = {"id": "r1", "type": "procedure", "title": "Always answer in French.", "content": [], "attributes": {"standing": True},
        "written_by": {"kind": "member", "id": "member.dana", "type": "human"}, "time": {}}


class _Seam:
    def __init__(self, **answers):
        self.answers = answers

    async def entries(self):
        return [{"memory": {"id": k, "name": k.title()}, "write": False, "default": False} for k in self.answers]

    async def prime(self, mid, budget):
        a = self.answers[mid]
        if isinstance(a, Exception):
            raise a
        return {"records": a, "tokens": 5, "truncated": False}

    async def offers(self):
        return {"standing": True}


def section(**answers) -> str:
    return asyncio.run(mt.doc_section(_Seam(**answers)))[0]


def test_a_refusal_is_said_and_the_rest_of_the_section_stands(capsys):
    text = section(team=mt.Refused("memory_unavailable", "mem0 did not answer: HTTP 422"), mine=[RULE])
    assert text.count(mt.STANDING_UNREAD.strip()) == 1 and "Always answer in French." in text
    assert text.index("Team") < text.index(mt.STANDING_UNREAD.strip()) < text.index("Mine")
    assert not any(w in text for w in ("mem0", "422", "memory_unavailable"))
    out = capsys.readouterr().out
    assert "standing instructions not read for a task: code=memory_unavailable" in out and "did not answer" not in out


def test_an_empty_memory_says_nothing_of_it(capsys):
    assert mt.STANDING_UNREAD.strip() not in section(team=[]) and "not read" not in capsys.readouterr().out


def test_an_engine_that_keeps_no_standing_instructions_is_no_fault(capsys):
    text = section(team=mt.Refused("memory_unsupported", "not here"))
    assert "Team" in text and mt.STANDING_UNREAD.strip() not in text and "not read" not in capsys.readouterr().out


def test_an_engine_that_does_not_answer_reaches_the_section_as_a_refusal(monkeypatch):
    async def need(org, mid, pr, priv):
        return {"id": mid, "provider": "mem0"}, ["read"]

    async def prime(org, ms, budget):
        raise mp.MemoryError(502, "memory_unavailable", "not now")
    monkeypatch.setattr(mp, "need", need)
    monkeypatch.setattr(mp, "prime", prime)
    s = memory_local.Local.__new__(memory_local.Local)
    s.org, s.pr = "o", []

    async def once(key, make):
        return await make()
    s._shared = once
    with pytest.raises(mt.Refused) as e:
        asyncio.run(s.prime("m", 100))
    assert e.value.code == "memory_unavailable"
