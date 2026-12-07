"""Concurrent fan-out and behavior preservation for multi-memory operations in memory_plane:

  - `prime(org, memories, budget)` primes every memory in parallel instead of sequentially;
  - `recall(org, memories, req)` binds unique `(provider, org, workspace)` keys once in parallel, queries
    every group in parallel, and reuses the bound providers in `_other_sides`;
  - `_other_sides` (through `recall`) fetches unique contradicting records in parallel;
  - output ordering, budget truncation, deduplication, error precedence, skipped-pair engine-error
    isolation, and outer task cancellation match sequential semantics.
"""
from __future__ import annotations

import asyncio
import os
import random
import sys
import time
import uuid

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as gw  # noqa: E402
import memory_fixture  # noqa: E402
import memory_plane as mp  # noqa: E402


class _Barrier:
    """Async barrier that opens once `count` coroutines arrive concurrently."""

    def __init__(self, count: int) -> None:
        self.count = count
        self.arrived = 0
        self.ready = asyncio.Event()

    async def wait(self) -> None:
        self.arrived += 1
        if self.arrived >= self.count:
            self.ready.set()
        await asyncio.wait_for(self.ready.wait(), timeout=1.0)


def _rec(
    rid: str,
    *,
    written_at: str = "2026-11-10T10:00:00Z",
    text: str = "fact",
    title: str = "",
    standing: bool = False,
    status: str = "active",
    refs: list[dict] | None = None,
    written_by: dict | None = None,
) -> dict:
    return {
        "id": rid,
        "type": "procedure" if standing else "fact",
        "title": title,
        "content": [{"type": "text", "text": text}] if text else [],
        "attributes": {"standing": True} if standing else {},
        "references": refs or [],
        "version": 1,
        "status": status,
        "time": {"written_at": written_at, "valid_from": None, "valid_to": None, "invalidated_at": None},
        "written_by": written_by or {"kind": "member", "id": "member:ada@example.com"},
    }


def _mem(mid: str, provider: str = "p", *, org: str = "org", workspace: str = "default") -> dict:
    return {"id": mid, "provider": provider, "org": org, "workspace": workspace, "name": mid}


class _StubProvider(mp.Provider):
    def __init__(
        self,
        pid: str = "p",
        *,
        signals: list[str] | None = None,
        prime_rows: dict[str, list[dict]] | None = None,
        prime_truncated: dict[str, bool] | None = None,
        recall_map: dict[tuple[str, ...], dict] | None = None,
        records: dict[str, dict | None] | None = None,
        bind_barrier: _Barrier | None = None,
        prime_barrier: _Barrier | None = None,
        recall_barrier: _Barrier | None = None,
        get_barrier: _Barrier | None = None,
        bind_hook=None,
        prime_hook=None,
        recall_hook=None,
        get_hook=None,
    ) -> None:
        self.id = pid
        self._signals = signals if signals is not None else ["query", "text", "filters"]
        self._prime_rows = prime_rows or {}
        self._prime_truncated = prime_truncated or {}
        self._recall_map = recall_map or {}
        self._records = records or {}
        self._bind_barrier = bind_barrier
        self._prime_barrier = prime_barrier
        self._recall_barrier = recall_barrier
        self._get_barrier = get_barrier
        self._bind_hook = bind_hook
        self._prime_hook = prime_hook
        self._recall_hook = recall_hook
        self._get_hook = get_hook
        self.bind_calls: list[tuple[str, str]] = []
        self.prime_calls: list[str] = []
        self.recall_calls: list[tuple[str, ...]] = []
        self.get_calls: list[tuple[str, str]] = []

    def capabilities(self) -> dict:
        return {"id": self.id, "recall": {"signals": list(self._signals), "abstain": True}, "prime": True}

    async def bind(self, org: str, workspace: str) -> "_StubProvider":
        self.bind_calls.append((org, workspace))
        if self._bind_barrier is not None:
            await self._bind_barrier.wait()
        if self._bind_hook is not None:
            await self._bind_hook(org, workspace)
        return self

    async def prime(self, mid: str, budget: int) -> dict:
        self.prime_calls.append(mid)
        if self._prime_barrier is not None:
            await self._prime_barrier.wait()
        if self._prime_hook is not None:
            await self._prime_hook(mid, budget)
        rows = list(self._prime_rows.get(mid, []))
        out = mp.within_budget(rows, budget)
        if self._prime_truncated.get(mid):
            out["truncated"] = True
        return out

    async def recall_many(self, mids: list[str], req: dict) -> dict:
        key = tuple(mids)
        self.recall_calls.append(key)
        if self._recall_barrier is not None:
            await self._recall_barrier.wait()
        if self._recall_hook is not None:
            await self._recall_hook(mids, req)
        if key in self._recall_map:
            return self._recall_map[key]
        return {"results": [], "degraded": [], "abstain": True}

    async def get(self, mid: str, rid: str, as_of: str | None = None) -> dict | None:
        self.get_calls.append((mid, rid))
        if self._get_barrier is not None:
            await self._get_barrier.wait()
        if self._get_hook is not None:
            await self._get_hook(mid, rid)
        return self._records.get(f"{mid}:{rid}", self._records.get(rid))


# ── 1. Deterministic concurrency barriers ────────────────────────────────────────────────────────────────────────────

async def test_prime_runs_memories_concurrently(monkeypatch):
    barrier = _Barrier(3)
    prov = _StubProvider(
        "p_prime",
        prime_rows={
            "m1": [_rec("r1", written_at="2026-11-01T00:00:00Z", standing=True)],
            "m2": [_rec("r2", written_at="2026-11-03T00:00:00Z", standing=True)],
            "m3": [_rec("r3", written_at="2026-11-02T00:00:00Z", standing=True)],
        },
        prime_barrier=barrier,
    )
    monkeypatch.setitem(mp.PROVIDERS, "p_prime", prov)
    mems = [_mem("m1", "p_prime"), _mem("m2", "p_prime"), _mem("m3", "p_prime")]
    got = await asyncio.wait_for(mp.prime("org", mems, 4000), timeout=1.0)
    assert [r["id"] for r in got["records"]] == ["r2", "r3", "r1"]
    assert barrier.arrived == 3


async def test_recall_binds_and_queries_provider_groups_concurrently(monkeypatch):
    bind_barrier = _Barrier(3)
    recall_barrier = _Barrier(3)

    pa = _StubProvider(
        "pa",
        recall_map={("m1", "m2"): {"results": [{"record": _rec("ra"), "memory_id": "m1", "score": 0.9, "why": ["query"]}], "degraded": [], "abstain": False}},
        bind_barrier=bind_barrier,
        recall_barrier=recall_barrier,
    )
    pb = _StubProvider(
        "pb",
        recall_map={("m3",): {"results": [{"record": _rec("rb"), "memory_id": "m3", "score": 0.8, "why": ["query"]}], "degraded": [], "abstain": False}},
        bind_barrier=bind_barrier,
        recall_barrier=recall_barrier,
    )
    monkeypatch.setitem(mp.PROVIDERS, "pa", pa)
    monkeypatch.setitem(mp.PROVIDERS, "pb", pb)

    # Four memories across three distinct (provider, org, workspace) groups.
    mems = [
        _mem("m1", "pa", workspace="ws1"),
        _mem("m2", "pa", workspace="ws1"),
        _mem("m3", "pb", workspace="ws1"),
        _mem("m4", "pa", workspace="ws2"),
    ]
    got = await asyncio.wait_for(mp.recall("org", mems, {"query": "hello", "limit": 8}), timeout=1.0)
    assert [r["record"]["id"] for r in got["results"]] == ["ra", "rb"]
    assert bind_barrier.arrived == 3
    assert recall_barrier.arrived == 3
    assert pa.bind_calls == [("org", "ws1"), ("org", "ws2")]
    assert pb.bind_calls == [("org", "ws1")]


async def test_other_sides_fetches_contradictions_concurrently(monkeypatch):
    barrier = _Barrier(3)
    results = [
        {"memory_id": "m1", "score": 0.9, "record": _rec("x1", refs=[{"rel": "contradicts", "memory_id": "m1", "record_id": "c1"}])},
        {"memory_id": "m2", "score": 0.8, "record": _rec("x2", refs=[{"rel": "contradicts", "memory_id": "m2", "record_id": "c2"}])},
        {"memory_id": "m3", "score": 0.7, "record": _rec("x3", refs=[{"rel": "contradicts", "memory_id": "m3", "record_id": "c3"}])},
    ]
    prov = _StubProvider(
        "p_other",
        recall_map={("m1", "m2", "m3"): {"results": results, "degraded": [], "abstain": False}},
        records={
            "m1:c1": _rec("c1", text="alt 1"),
            "m2:c2": _rec("c2", text="alt 2"),
            "m3:c3": _rec("c3", text="alt 3"),
        },
        get_barrier=barrier,
    )
    monkeypatch.setitem(mp.PROVIDERS, "p_other", prov)
    mems = [_mem("m1", "p_other"), _mem("m2", "p_other"), _mem("m3", "p_other")]
    out = await asyncio.wait_for(mp.recall("org", mems, {"query": "q"}), timeout=1.0)
    got = [r for r in out["results"] if r.get("why") == ["contradicts"]]
    assert [r["record"]["id"] for r in got] == ["c1", "c2", "c3"]
    assert all(r["score"] is None for r in got)
    assert barrier.arrived == 3


# ── 2. End-to-end route latency check ─────────────────────────────────────────────────────────────────────────────────

class _SlowSubtreeFixture(memory_fixture.FixtureProvider):
    id = "slow_fanout_fixture"

    def __init__(self, delay_s: float = 0.0) -> None:
        super().__init__()
        self.delay_s = delay_s
        self.prime_calls: list[str] = []

    async def prime(self, mid: str, budget: int) -> dict:
        self.prime_calls.append(mid)
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        return await super().prime(mid, budget)


def test_prime_route_subtree_runs_concurrently(monkeypatch):
    slow = _SlowSubtreeFixture()
    monkeypatch.setitem(mp.PROVIDERS, slow.id, slow)
    headers = {
        "x-harness-internal": "test-internal-key",
        "x-harness-org": "fanout_route_org_" + uuid.uuid4().hex[:8],
        "x-harness-member": "ada@example.com",
    }
    with TestClient(gw.app) as client:
        root = client.post("/v1/memories", headers=headers, json={"provider": slow.id, "name": "Root"}).json()["id"]
        mids = [root]
        for idx in range(3):
            cid = client.post(
                "/v1/memories",
                headers=headers,
                json={"provider": slow.id, "name": f"Child {idx}", "parent_id": root},
            ).json()["id"]
            mids.append(cid)

        for idx, mid in enumerate(mids):
            resp = client.post(
                f"/v1/memories/{mid}/records",
                headers=headers,
                json={"type": "procedure", "title": f"Rule {idx}", "content": f"Instruction {idx}", "attributes": {"standing": True}},
            )
            assert resp.status_code == 200, resp.text

        delay_s = 0.15
        slow.delay_s = delay_s
        slow.prime_calls.clear()
        t0 = time.monotonic()
        r = client.get(f"/v1/memories/{root}/prime", headers=headers, params={"depth": 1, "budget": 4000})
        took = time.monotonic() - t0

        assert r.status_code == 200, r.text
        body = r.json()
        assert len(slow.prime_calls) == 4
        # Records are ordered newest first (`time.sleep(0.002)` in FixtureProvider separates writes).
        assert [rec["title"] for rec in body["records"]] == ["Rule 3", "Rule 2", "Rule 1", "Rule 0"]
        assert took < (len(mids) - 1) * delay_s, f"sequential subtree prime took {took:.3f}s for {len(mids)} x {delay_s}s"


# ── 3. Behavior preservation, ordering, dedup, and single-memory parity ──────────────────────────────────────────────

async def test_prime_preserves_order_budget_single_memory_and_dedups_binds(monkeypatch):
    assert await mp.prime("org", [], 4000) == {"records": [], "tokens": 0, "truncated": False}

    ts = "2026-11-10T10:00:00Z"
    engine_drawn = _rec(
        "drawn",
        written_at="2026-11-12T00:00:00Z",
        text="derived summary",
        standing=True,
        written_by={"kind": "provider", "id": "p_ord"},
        refs=[{"rel": "derived_from", "memory_id": "", "record_id": "ep1"}],
    )
    prov = _StubProvider(
        "p_ord",
        prime_rows={
            "m1": [_rec("r1", written_at=ts, text="first tie " * 4, standing=True)],
            "m2": [_rec("r2", written_at=ts, text="second tie " * 4, standing=True), engine_drawn],
            "m3": [_rec("r3", written_at="2026-11-11T00:00:00Z", text="newest " * 4, standing=True)],
            "m_big": [
                _rec("keep_first", written_at="2026-11-12T00:00:00Z", text="A" * 80, standing=True),
                _rec("overflow", written_at="2026-11-09T00:00:00Z", text="B" * 80, standing=True),
            ],
        },
        prime_truncated={"m3": True},
    )
    monkeypatch.setitem(mp.PROVIDERS, "p_ord", prov)

    orig_provider_of = mp.provider_of
    provider_of_calls = 0

    async def tracked_provider_of(m: dict):
        nonlocal provider_of_calls
        provider_of_calls += 1
        return await orig_provider_of(m)

    monkeypatch.setattr(mp, "provider_of", tracked_provider_of)

    # Single-memory shape (`[m]`) as used at turn start.
    single = await mp.prime("org", [_mem("m1", "p_ord")], 4000)
    assert [(r["id"], r["memory_id"]) for r in single["records"]] == [("r1", "m1")]
    assert single["truncated"] is False
    assert single["tokens"] == mp.tokens_of(mp.record_words(_rec("r1", text="first tie " * 4, standing=True)))
    assert provider_of_calls == 1 and prov.bind_calls == [("org", "default")]

    # Multi-memory bind dedup + engine-drawn skip + stable tie order + propagated truncated.
    provider_of_calls = 0
    prov.bind_calls.clear()
    got = await mp.prime("org", [_mem("m1", "p_ord"), _mem("m2", "p_ord"), _mem("m3", "p_ord")], 4000)
    assert [(r["id"], r["memory_id"]) for r in got["records"]] == [("r3", "m3"), ("r1", "m1"), ("r2", "m2")]
    assert got["truncated"] is True
    assert provider_of_calls == 1 and prov.bind_calls == [("org", "default")]

    # Budget overflow keeps the newest first record even above budget, drops overflow, marks truncated.
    cut = await mp.prime("org", [_mem("m_big", "p_ord"), _mem("m1", "p_ord")], 10)
    assert [r["id"] for r in cut["records"]] == ["keep_first"]
    assert cut["truncated"] is True
    assert cut["tokens"] == 20


async def test_recall_preserves_order_degraded_ties_probes_limit_abstain_and_reuses_binds(monkeypatch):
    probe = _rec("probe", title=mp.PROBE_PREFIX + "check")
    tie_a = _rec("tie_a", text="a")
    tie_b = _rec("tie_b", text="b")
    win = _rec("win", text="winner", refs=[{"rel": "contradicts", "memory_id": "m2", "record_id": "contra"}])
    contra = _rec("contra", text="counter")

    p1 = _StubProvider(
        "p1",
        signals=["query"],
        recall_map={
            ("m1",): {"results": [{"record": win, "memory_id": "m1", "score": 0.9, "why": ["query"]}], "degraded": ["d_shared"], "abstain": True},
            ("m1", "m1b"): {
                "results": [
                    {"record": probe, "memory_id": "m1", "score": 1.0, "why": ["query"]},
                    {"record": win, "memory_id": "m1", "score": 0.9, "why": ["query"]},
                    {"record": tie_a, "memory_id": "m1b", "score": 0.5, "why": ["query"]},
                ],
                "degraded": ["d_shared", "d_p1"],
                "abstain": False,
            },
        },
    )
    p2 = _StubProvider(
        "p2",
        signals=["query", "text"],
        recall_map={
            ("m2",): {
                "results": [
                    {"record": tie_b, "memory_id": "m2", "score": 0.5, "why": ["query"]},
                    {"record": _rec("low", text="low"), "memory_id": "m2", "score": 0.2, "why": ["query"]},
                ],
                "degraded": ["d_shared", "d_p2"],
                "abstain": True,
            }
        },
        records={"m2:contra": contra},
    )
    monkeypatch.setitem(mp.PROVIDERS, "p1", p1)
    monkeypatch.setitem(mp.PROVIDERS, "p2", p2)

    orig_provider_of = mp.provider_of
    provider_of_calls = 0

    async def tracked_provider_of(m: dict):
        nonlocal provider_of_calls
        provider_of_calls += 1
        return await orig_provider_of(m)

    monkeypatch.setattr(mp, "provider_of", tracked_provider_of)

    # Single memory `[m]` parity.
    single = await mp.recall("org", [_mem("m1", "p1")], {"query": "q", "text": "t", "limit": 5})
    assert [r["record"]["id"] for r in single["results"]] == ["win"]
    assert single["degraded"] == ["d_shared", "text:not_supported"]
    assert single["abstain"] is True
    assert provider_of_calls == 1

    # Multi-provider recall: two memories share `p1` (bound once), one on `p2` (bound once).
    # `_other_sides` must reuse those binds without calling `provider_of` again.
    provider_of_calls = 0
    mems = [_mem("m1", "p1"), _mem("m1b", "p1"), _mem("m2", "p2")]
    got = await mp.recall("org", mems, {"query": "q", "text": "t", "limit": 3})
    # `probe` dropped, limit=3 keeps win (0.9), tie_a (0.5), tie_b (0.5) before `_other_sides` appends contra.
    assert [(r["record"]["id"], r["score"], r["why"]) for r in got["results"]] == [
        ("win", 0.9, ["query"]),
        ("tie_a", 0.5, ["query"]),
        ("tie_b", 0.5, ["query"]),
        ("contra", None, ["contradicts"]),
    ]
    assert got["degraded"] == ["d_shared", "d_p1", "text:not_supported", "d_p2"]
    assert got["abstain"] is False
    assert provider_of_calls == 2


async def test_other_sides_dedup_inactive_fallback_and_skipped_error_isolation(monkeypatch):
    shared_ref = {"rel": "contradicts", "memory_id": "m_shared", "record_id": "c_dup"}
    prov = _StubProvider(
        "p_dup",
        recall_map={
            ("m_shared", "m1", "m2", "m3"): {
                "results": [{"memory_id": "m_shared", "score": 0.9, "record": _rec("plain")}],
                "degraded": [],
                "abstain": False,
            }
        },
        records={
            "m_shared:c_dup": _rec("c_dup", text="shared side"),
            "m1:x": _rec("x", status="superseded", text="old"),
            "m2:x": _rec("x", status="active", text="current"),
            "m3:x": _rec("x", status="active", text="duplicate active"),
        },
    )
    monkeypatch.setitem(mp.PROVIDERS, "p_dup", prov)
    mems = [_mem("m_shared", "p_dup"), _mem("m1", "p_dup"), _mem("m2", "p_dup"), _mem("m3", "p_dup")]

    # Empty refs -> 0 calls.
    out0 = await mp.recall("org", mems, {"query": "q"})
    assert [r for r in out0["results"] if r.get("why") == ["contradicts"]] == []
    assert prov.get_calls == []

    # Duplicate `(where, other)` gets fetched once; inactive `(m1, x)` falls through to active `(m2, x)`;
    # second active `(m3, x)` is skipped once `x` was added to `have`.
    prov._recall_map[("m_shared", "m1", "m2", "m3")] = {
        "results": [
            {"memory_id": "m_shared", "score": 0.9, "record": _rec("a1", refs=[shared_ref])},
            {"memory_id": "m_shared", "score": 0.8, "record": _rec("a2", refs=[shared_ref])},
            {
                "memory_id": "m1",
                "score": 0.7,
                "record": _rec(
                    "a3",
                    refs=[
                        {"rel": "contradicts", "memory_id": "m1", "record_id": "x"},
                        {"rel": "contradicts", "memory_id": "m2", "record_id": "x"},
                        {"rel": "contradicts", "memory_id": "m3", "record_id": "x"},
                    ],
                ),
            },
        ],
        "degraded": [],
        "abstain": False,
    }
    out = await mp.recall("org", mems, {"query": "q"})
    got = [r for r in out["results"] if r.get("why") == ["contradicts"]]
    assert [(r["record"]["id"], r["memory_id"]) for r in got] == [("c_dup", "m_shared"), ("x", "m2")]
    assert prov.get_calls.count(("m_shared", "c_dup")) == 1

    # Skipped-pair engine-error isolation: upstream never reaches `(m_err, k)` once `(m_ok, k)` already
    # satisfied `k` as active, so an error on `(m_err, k)` must not fail recall.
    async def fail_on_m_err(mid: str, rid: str) -> None:
        if mid == "m_err":
            raise mp.MemoryError(503, "downstream_ignored", "vendor down on skipped pair")

    iso_prov = _StubProvider(
        "p_iso",
        recall_map={
            ("m_ok", "m_err"): {
                "results": [
                    {
                        "memory_id": "m_ok",
                        "score": 0.9,
                        "record": _rec(
                            "hit",
                            refs=[
                                {"rel": "contradicts", "memory_id": "m_ok", "record_id": "k"},
                                {"rel": "contradicts", "memory_id": "m_err", "record_id": "k"},
                            ],
                        ),
                    }
                ],
                "degraded": [],
                "abstain": False,
            }
        },
        records={"m_ok:k": _rec("k", status="active", text="ok side")},
        get_hook=fail_on_m_err,
    )
    monkeypatch.setitem(mp.PROVIDERS, "p_iso", iso_prov)
    iso_mems = [_mem("m_ok", "p_iso"), _mem("m_err", "p_iso")]
    iso_out = await mp.recall("org", iso_mems, {"query": "q"})
    iso_got = [r for r in iso_out["results"] if r.get("why") == ["contradicts"]]
    assert [(r["record"]["id"], r["memory_id"]) for r in iso_got] == [("k", "m_ok")]


# ── 4. Error precedence and outer task cancellation ──────────────────────────────────────────────────────────────────

async def test_errors_raise_first_in_input_order_and_cancellation_leaves_no_orphans(monkeypatch):
    rng = random.Random(20261129)

    for _ in range(20):
        d0 = rng.uniform(0.012, 0.025)
        d1 = rng.uniform(0.0, 0.005)

        async def prime_slow_first(mid: str, budget: int, _d0=d0, _d1=d1):
            await asyncio.sleep(_d0 if mid == "m0" else _d1)
            if mid == "m0":
                raise mp.MemoryError(503, "first_err", "m0 failed")
            raise mp.MemoryError(422, "second_err", "m1 failed")

        p_err = _StubProvider("p_err", prime_hook=prime_slow_first)
        monkeypatch.setitem(mp.PROVIDERS, "p_err", p_err)
        with pytest.raises(mp.MemoryError) as exc_p:
            await mp.prime("org", [_mem("m0", "p_err"), _mem("m1", "p_err")], 100)
        assert exc_p.value.code == "first_err"

        async def recall_hook(mids: list[str], req: dict, _d0=d0, _d1=d1):
            is_first = mids == ["m0"]
            await asyncio.sleep(_d0 if is_first else _d1)
            raise mp.MemoryError(503 if is_first else 422, "first_err" if is_first else "second_err", "fail")

        monkeypatch.setitem(mp.PROVIDERS, "p_r0", _StubProvider("p_r0", recall_hook=recall_hook))
        monkeypatch.setitem(mp.PROVIDERS, "p_r1", _StubProvider("p_r1", recall_hook=recall_hook))
        with pytest.raises(mp.MemoryError) as exc_r:
            await mp.recall("org", [_mem("m0", "p_r0"), _mem("m1", "p_r1")], {"query": "x"})
        assert exc_r.value.code == "first_err"

        async def get_hook(mid: str, rid: str, _d0=d0, _d1=d1):
            is_first = rid == "c0"
            await asyncio.sleep(_d0 if is_first else _d1)
            raise mp.MemoryError(503 if is_first else 422, "first_err" if is_first else "second_err", "fail")

        monkeypatch.setitem(
            mp.PROVIDERS,
            "p_g",
            _StubProvider(
                "p_g",
                recall_map={
                    ("m0", "m1"): {
                        "results": [
                            {"memory_id": "m0", "score": 0.9, "record": _rec("h0", refs=[{"rel": "contradicts", "memory_id": "m0", "record_id": "c0"}])},
                            {"memory_id": "m1", "score": 0.8, "record": _rec("h1", refs=[{"rel": "contradicts", "memory_id": "m1", "record_id": "c1"}])},
                        ],
                        "degraded": [],
                        "abstain": False,
                    }
                },
                get_hook=get_hook,
            ),
        )
        with pytest.raises(mp.MemoryError) as exc_g:
            await mp.recall("org", [_mem("m0", "p_g"), _mem("m1", "p_g")], {"query": "x"})
        assert exc_g.value.code == "first_err"

    # Prime bind-vs-prime error precedence:
    # (i) m0 binds OK and fails in prime (`E0`) while m1 fails in bind (`E1`) -> E0 wins.
    async def prime_fail(mid: str, budget: int):
        raise mp.MemoryError(503, "prime_e0", "prime failed")

    async def bind_fail(org: str, ws: str):
        raise mp.MemoryError(422, "bind_e1", "bind failed")

    monkeypatch.setitem(mp.PROVIDERS, "p_ok_then_fail", _StubProvider("p_ok_then_fail", prime_hook=prime_fail))
    monkeypatch.setitem(mp.PROVIDERS, "p_bind_fail", _StubProvider("p_bind_fail", bind_hook=bind_fail))
    with pytest.raises(mp.MemoryError) as exc_bp:
        await mp.prime("org", [_mem("m0", "p_ok_then_fail"), _mem("m1", "p_bind_fail")], 100)
    assert exc_bp.value.code == "prime_e0"

    # (ii) m0 fails in bind (`bind_e1`) while m1 binds OK -> m0's bind error raises; m1's read may
    # already have started and is cancelled if still running.
    p_never = _StubProvider("p_never")
    monkeypatch.setitem(mp.PROVIDERS, "p_never", p_never)
    with pytest.raises(mp.MemoryError) as exc_bf:
        await mp.prime("org", [_mem("m0", "p_bind_fail"), _mem("m1", "p_never")], 100)
    assert exc_bf.value.code == "bind_e1"

    # Outer cancellation leaves zero pending child tasks in prime, recall, and _other_sides.
    entered = asyncio.Event()

    async def hang(*_a, **_kw):
        entered.set()
        await asyncio.Future()

    monkeypatch.setitem(
        mp.PROVIDERS,
        "p_hang",
        _StubProvider("p_hang", prime_hook=hang, recall_hook=hang, get_hook=hang),
    )
    mems = [_mem("m0", "p_hang"), _mem("m1", "p_hang", workspace="ws2")]
    other_results = [
        {"memory_id": "m0", "score": 0.9, "record": _rec("h0", refs=[{"rel": "contradicts", "memory_id": "m0", "record_id": "c0"}])},
        {"memory_id": "m1", "score": 0.8, "record": _rec("h1", refs=[{"rel": "contradicts", "memory_id": "m1", "record_id": "c1"}])},
    ]
    p_hang_get = _StubProvider(
        "p_hang_get",
        recall_map={("m0",): {"results": [other_results[0]]}, ("m1",): {"results": [other_results[1]]}},
        get_hook=hang,
    )
    monkeypatch.setitem(mp.PROVIDERS, "p_hang_get", p_hang_get)
    mems_get = [_mem("m0", "p_hang_get"), _mem("m1", "p_hang_get", workspace="ws2")]

    for coro_fn in (
        lambda: mp.prime("org", mems, 100),
        lambda: mp.recall("org", mems, {"query": "q"}),
        lambda: mp.recall("org", mems_get, {"query": "q"}),
    ):
        entered.clear()
        baseline = set(asyncio.all_tasks())
        task = asyncio.create_task(coro_fn())
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0)
        assert set(asyncio.all_tasks()) == baseline


async def test_first_error_cancels_and_drains_unfinished_siblings_promptly(monkeypatch):
    never = asyncio.Event()

    def _blocker():
        started = asyncio.Event()
        cancelled = False

        async def wait(*_a, **_kw):
            nonlocal cancelled
            started.set()
            try:
                await never.wait()
            except asyncio.CancelledError:
                cancelled = True
                raise

        return started, lambda: cancelled, wait

    # 1. Repro from review: m0 fails immediately while m1 blocks on a never-set Event -> must
    # raise immediately without waiting for m1.
    async def prime_immediate_fail(mid: str, budget: int):
        if mid == "m0":
            raise mp.MemoryError(503, "memory_unavailable", "down")
        await never.wait()

    monkeypatch.setitem(mp.PROVIDERS, "p_fast_fail", _StubProvider("p_fast_fail", prime_hook=prime_immediate_fail))
    baseline = set(asyncio.all_tasks())
    with pytest.raises(mp.MemoryError) as exc_imm:
        await asyncio.wait_for(
            mp.prime("org", [_mem("m0", "p_fast_fail"), _mem("m1", "p_fast_fail")], 100),
            timeout=0.25,
        )
    assert exc_imm.value.code == "memory_unavailable"
    assert set(asyncio.all_tasks()) == baseline

    # Same prime case when slow sibling is guaranteed in-flight before m0 raises: verify cancellation runs.
    m1_started, m1_cancelled, wait_m1 = _blocker()

    async def prime_wait_then_fail(mid: str, budget: int):
        if mid == "m0":
            await m1_started.wait()
            raise mp.MemoryError(503, "memory_unavailable", "down")
        await wait_m1()

    monkeypatch.setitem(mp.PROVIDERS, "p_inflight_fail", _StubProvider("p_inflight_fail", prime_hook=prime_wait_then_fail))
    with pytest.raises(mp.MemoryError) as exc_inf:
        await asyncio.wait_for(
            mp.prime("org", [_mem("m0", "p_inflight_fail"), _mem("m1", "p_inflight_fail")], 100),
            timeout=0.25,
        )
    assert exc_inf.value.code == "memory_unavailable"
    assert m1_cancelled() is True
    assert set(asyncio.all_tasks()) == baseline

    # 2. prime(): m0 fails in prime while m1's bind() hangs on a never-set Event -> bind is cancelled/drained.
    bind_started, bind_cancelled, wait_bind = _blocker()

    async def prime_wait_bind_fail(mid: str, budget: int):
        await bind_started.wait()
        raise mp.MemoryError(503, "memory_unavailable", "prime failed")

    monkeypatch.setitem(mp.PROVIDERS, "p_fail_prime", _StubProvider("p_fail_prime", prime_hook=prime_wait_bind_fail))
    monkeypatch.setitem(mp.PROVIDERS, "p_hang_bind", _StubProvider("p_hang_bind", bind_hook=wait_bind))
    with pytest.raises(mp.MemoryError) as exc_pb:
        await asyncio.wait_for(
            mp.prime("org", [_mem("m0", "p_fail_prime"), _mem("m1", "p_hang_bind")], 100),
            timeout=0.25,
        )
    assert exc_pb.value.code == "memory_unavailable"
    assert bind_cancelled() is True
    assert set(asyncio.all_tasks()) == baseline

    # 3. recall(): Group 0 fails in recall_many() while Group 1 hangs; and Group 0 fails in bind() while Group 1 bind hangs.
    g1_started, g1_cancelled, wait_g1 = _blocker()

    async def recall_fast_fail(mids: list[str], req: dict):
        if mids == ["m0"]:
            await g1_started.wait()
            raise mp.MemoryError(503, "memory_unavailable", "g0 down")
        await wait_g1()

    monkeypatch.setitem(mp.PROVIDERS, "p_r_fast", _StubProvider("p_r_fast", recall_hook=recall_fast_fail))
    monkeypatch.setitem(mp.PROVIDERS, "p_r_slow", _StubProvider("p_r_slow", recall_hook=recall_fast_fail))
    with pytest.raises(mp.MemoryError) as exc_rec:
        await asyncio.wait_for(
            mp.recall("org", [_mem("m0", "p_r_fast"), _mem("m1", "p_r_slow")], {"query": "q"}),
            timeout=0.25,
        )
    assert exc_rec.value.code == "memory_unavailable"
    assert g1_cancelled() is True
    assert set(asyncio.all_tasks()) == baseline

    b1_started, b1_cancelled, wait_b1 = _blocker()

    async def bind_fast_fail(org: str, ws: str):
        await b1_started.wait()
        raise mp.MemoryError(422, "bind_err", "b0 failed")

    monkeypatch.setitem(mp.PROVIDERS, "p_b_fast", _StubProvider("p_b_fast", bind_hook=bind_fast_fail))
    monkeypatch.setitem(mp.PROVIDERS, "p_b_hang", _StubProvider("p_b_hang", bind_hook=wait_b1))
    with pytest.raises(mp.MemoryError) as exc_rb:
        await asyncio.wait_for(
            mp.recall("org", [_mem("m0", "p_b_fast"), _mem("m1", "p_b_hang")], {"query": "q"}),
            timeout=0.25,
        )
    assert exc_rb.value.code == "bind_err"
    assert b1_cancelled() is True
    assert set(asyncio.all_tasks()) == baseline

    # 4. _other_sides() (via recall()): (a) Pair 0 fails while Pair 1 hangs -> prompt fail & cancel;
    # (b) Pair 0 satisfies `k` as active while skipped Pair 1 hangs -> prompt success & cancel.
    get1_started, get1_cancelled, wait_get1 = _blocker()

    async def get_fast_fail(mid: str, rid: str):
        if rid == "c0":
            await get1_started.wait()
            raise mp.MemoryError(503, "memory_unavailable", "c0 down")
        await wait_get1()

    p_other_fail = _StubProvider(
        "p_other_fail",
        recall_map={
            ("m0", "m1"): {
                "results": [
                    {"memory_id": "m0", "score": 0.9, "record": _rec("h0", refs=[{"rel": "contradicts", "memory_id": "m0", "record_id": "c0"}])},
                    {"memory_id": "m1", "score": 0.8, "record": _rec("h1", refs=[{"rel": "contradicts", "memory_id": "m1", "record_id": "c1"}])},
                ],
                "degraded": [],
                "abstain": False,
            }
        },
        get_hook=get_fast_fail,
    )
    monkeypatch.setitem(mp.PROVIDERS, "p_other_fail", p_other_fail)
    with pytest.raises(mp.MemoryError) as exc_of:
        await asyncio.wait_for(
            mp.recall("org", [_mem("m0", "p_other_fail"), _mem("m1", "p_other_fail")], {"query": "q"}),
            timeout=0.25,
        )
    assert exc_of.value.code == "memory_unavailable"
    assert get1_cancelled() is True
    assert set(asyncio.all_tasks()) == baseline

    skip_started, skip_cancelled, wait_skip = _blocker()

    async def get_hang_skipped(mid: str, rid: str):
        if mid == "m_slow":
            await wait_skip()
        await skip_started.wait()

    p_other_skip = _StubProvider(
        "p_other_skip",
        recall_map={
            ("m_fast", "m_slow"): {
                "results": [
                    {
                        "memory_id": "m_fast",
                        "score": 0.9,
                        "record": _rec(
                            "hit",
                            refs=[
                                {"rel": "contradicts", "memory_id": "m_fast", "record_id": "k"},
                                {"rel": "contradicts", "memory_id": "m_slow", "record_id": "k"},
                            ],
                        ),
                    }
                ],
                "degraded": [],
                "abstain": False,
            }
        },
        records={"m_fast:k": _rec("k", status="active", text="fast active side")},
        get_hook=get_hang_skipped,
    )
    monkeypatch.setitem(mp.PROVIDERS, "p_other_skip", p_other_skip)
    out_skip = await asyncio.wait_for(
        mp.recall("org", [_mem("m_fast", "p_other_skip"), _mem("m_slow", "p_other_skip")], {"query": "q"}),
        timeout=0.25,
    )
    got_skip = [r for r in out_skip["results"] if r.get("why") == ["contradicts"]]
    assert [(r["record"]["id"], r["memory_id"]) for r in got_skip] == [("k", "m_fast")]
    assert skip_cancelled() is True
    assert set(asyncio.all_tasks()) == baseline

    # 5. AnyIO cancel scope (used by FastAPI): cancelling prime() must still cancel and drain m1's bind().
    import anyio

    anyio_started, anyio_cancelled, wait_anyio_bind = _blocker()
    monkeypatch.setitem(mp.PROVIDERS, "p_anyio_ok", _StubProvider("p_anyio_ok"))
    monkeypatch.setitem(mp.PROVIDERS, "p_anyio_hang", _StubProvider("p_anyio_hang", bind_hook=wait_anyio_bind))
    with anyio.move_on_after(0.05):
        await mp.prime("org", [_mem("m0", "p_anyio_ok"), _mem("m1", "p_anyio_hang")], 100)
    await asyncio.sleep(0)
    assert anyio_started.is_set()
    assert anyio_cancelled() is True
    assert set(asyncio.all_tasks()) == baseline


async def test_prime_reads_at_most_prime_concurrency_memories_at_once(monkeypatch):
    """A set of many memories is read in overlap, but never more than PRIME_CONCURRENCY at once: one turn does not
    send an engine every read of a 200-memory set together."""
    state = {"now": 0, "peak": 0}

    async def hook(mid, budget):
        state["now"] += 1
        state["peak"] = max(state["peak"], state["now"])
        await asyncio.sleep(0.01)
        state["now"] -= 1

    n = mp.PRIME_CONCURRENCY * 3
    prov = _StubProvider("p_cap", prime_rows={f"m{i}": [] for i in range(n)}, prime_hook=hook)
    monkeypatch.setitem(mp.PROVIDERS, "p_cap", prov)
    await asyncio.wait_for(mp.prime("org", [_mem(f"m{i}", "p_cap") for i in range(n)], 4000), timeout=5.0)
    assert len(prov.prime_calls) == n
    assert state["peak"] == mp.PRIME_CONCURRENCY          # overlapped, and capped
