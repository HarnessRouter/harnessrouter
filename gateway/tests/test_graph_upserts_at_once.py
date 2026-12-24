"""Two writes to one record at the same moment both land: a session's heartbeat and its end, say. The local graph
store reads a record, merges the new values in and writes it back; with no lock held from the read, the second write
put back the values the first had just replaced (1,495 of 1,500 pairs, measured 2026-12-23)."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import backing  # noqa: E402

PAIRS = 200


def test_two_writes_to_one_record_at_once_are_both_kept(tmp_path):
    # two stores on one file, as two processes have: neither may rely on a lock the other can't see
    a, b = (backing.SqliteGraphStore(str(tmp_path / "graph.db")) for _ in range(2))

    async def pair(i: int) -> dict:
        vid = f"hsess{i}"
        await a.upsert("HarnessSession", vid, {"status": "running", "kept": "yes"}, raise_on_fail=True)
        await asyncio.gather(a.upsert("HarnessSession", vid, {"heartbeat": "1"}, raise_on_fail=True),
                             b.upsert("HarnessSession", vid, {"status": "done"}, raise_on_fail=True))
        return await a.get(vid)

    async def go() -> list[dict]:
        return [await pair(i) for i in range(PAIRS)]
    lost = [r for r in asyncio.run(go()) if (r["status"], r.get("heartbeat"), r["kept"]) != ("done", "1", "yes")]
    assert len(lost) == 0, f"{len(lost)} of {PAIRS} pairs lost a write"


def test_many_writes_to_one_record_at_once_are_all_kept(tmp_path):
    g = backing.SqliteGraphStore(str(tmp_path / "graph.db"))

    async def go() -> dict:
        await asyncio.gather(*(g.upsert("Harness", "h1", {f"f{i}": i}, raise_on_fail=True) for i in range(40)))
        return await g.get("h1")
    assert asyncio.run(go()) == {"id": "h1", **{f"f{i}": str(i) for i in range(40)}}
