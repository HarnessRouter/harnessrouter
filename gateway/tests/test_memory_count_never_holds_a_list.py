"""An engine that takes calls and answers none no longer holds the list of memories up: its counts are unknown (null),
the other engines' are there, and it is asked again after a rest. Seen on a test machine 2026-12-22: 140 of 177 memories
on such an engine, and GET /v1/memories never answered."""
from __future__ import annotations

import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import memory_plane as mp  # noqa: E402

ORG = "counts.example"


class Engine:
    def __init__(self, wait=0.0, n=7):
        self.wait, self.n, self.asked = wait, n, 0

    async def count(self, _mid):
        self.asked += 1
        await asyncio.sleep(self.wait)
        return self.n


def _list(monkeypatch, engines, memories):
    async def provider_of(m):
        return engines[m["provider"]]
    monkeypatch.setattr(mp, "provider_of", provider_of)

    async def go():
        gate = asyncio.Semaphore(mp.LIST_AT_ONCE)

        async def one(m):
            async with gate:
                return await mp._count(ORG, m)
        return await asyncio.gather(*(one(m) for m in memories))
    t = time.monotonic()
    return asyncio.run(go()), time.monotonic() - t


def test_a_silent_engine_costs_one_wait_and_only_its_own_counts(monkeypatch):
    monkeypatch.setattr(mp, "COUNT_WAIT_S", 0.3)
    monkeypatch.setattr(mp, "_count_rests", {})
    e = {"silent": Engine(wait=20), "well": Engine()}
    memories = [{"id": f"s{i}", "provider": "silent"} for i in range(140)] + [{"id": f"w{i}", "provider": "well"} for i in range(37)]
    got, took = _list(monkeypatch, e, memories)
    assert got == [None] * 140 + [7] * 37
    assert took < 1.5 and e["silent"].asked <= mp.LIST_AT_ONCE      # one round of waiting, not twelve
    got, took = _list(monkeypatch, e, memories)                      # while it rests, no wait at all
    assert took < 0.25 and got[-1] == 7 and e["silent"].asked <= mp.LIST_AT_ONCE


def test_an_engine_that_answers_again_is_counted_again(monkeypatch):
    monkeypatch.setattr(mp, "COUNT_WAIT_S", 0.1)
    monkeypatch.setattr(mp, "COUNT_REST_S", 0.2)
    monkeypatch.setattr(mp, "_count_rests", {})
    e = {"x": Engine(wait=5)}
    m = [{"id": "a", "provider": "x"}]
    assert _list(monkeypatch, e, m)[0] == [None]
    e["x"].wait = 0
    assert _list(monkeypatch, e, m)[0] == [None]
    time.sleep(0.25)
    assert _list(monkeypatch, e, m)[0] == [7] and mp._count_rests == {}


def test_the_rest_is_that_connections_alone(monkeypatch):
    monkeypatch.setattr(mp, "COUNT_WAIT_S", 0.1)
    monkeypatch.setattr(mp, "_count_rests", {(ORG, "x", "one"): time.monotonic() + 60})
    e = {"x": Engine()}
    got, _ = _list(monkeypatch, e, [{"id": "a", "provider": "x", "workspace": "one"}, {"id": "b", "provider": "x", "workspace": "two"}])
    assert got == [None, 7]
