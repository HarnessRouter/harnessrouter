"""The store's own limit on one record is the one length a record's text has. The local store keeps a record's values as
one value, held to its length limit: a write past it is refused 413 too_long naming the record's size and the most, and
never dropped by a best-effort write. Nothing of ours refuses before it: a plugin's manifest past 24 KB is kept whole.
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as gw  # noqa: E402  (environment: conftest.py)
import backing  # noqa: E402

ORG = "org.store"


def _h(member="ada@example.com"):
    return {"x-harness-internal": "test-internal-key", "x-harness-org": ORG, "x-harness-member": member}


@pytest.fixture(scope="module")
def client():
    with TestClient(gw.app) as c:
        yield c


def _store_holding_at_most(monkeypatch, store, most: int):
    real = store._conn

    def conn():
        c = real()
        c.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, most)
        return c
    monkeypatch.setattr(store, "_conn", conn)


def test_a_record_past_the_stores_own_limit_is_refused_naming_both_sizes_and_never_dropped(monkeypatch, tmp_path):
    store = backing.SqliteGraphStore(str(tmp_path / "graph.db"))
    _store_holding_at_most(monkeypatch, store, 4_000)
    for raise_on_fail in (False, True):                     # a best-effort write never swallows it
        with pytest.raises(backing.StoreTooLong) as e:
            asyncio.run(store.upsert("Harness", "h1", {"system_prompt": "x" * 5_000}, raise_on_fail=raise_on_fail))
        assert "4,000" in e.value.said and "5,0" in e.value.said
    asyncio.run(store.upsert("Harness", "h1", {"system_prompt": "x" * 1_000}))
    assert asyncio.run(store.get("h1"))["system_prompt"] == "x" * 1_000


def test_the_stores_too_long_reaches_the_writer_as_a_413_in_its_words(client, monkeypatch):
    _store_holding_at_most(monkeypatch, gw.BACKING.graph, 60_000)
    r = client.post("/v1/harnesses", headers=_h(),
                    json={"name": "Long", "base": "claude-code", "system_prompt": "p" * 70_000})
    assert r.status_code == 413 and r.json()["error"]["code"] == "too_long"
    assert "60,000" in r.json()["error"]["message"]


def test_a_plugins_manifest_past_24_kb_is_kept_whole(client):
    long = "A plugin that does a great many things. " * 1_000               # about 40 KB of description
    files = [{"path": "plugin.json", "content": json.dumps({
        "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json", "name": "wide-plugin",
        "version": "1.0.0", "description": long, "author": {"name": "Tester"}})}]
    r = client.post("/v1/harnesses", headers=_h(), json={"name": "Wide", "base": "claude-code",
                                                         "plugins": [{"files": files}]})
    assert r.status_code == 200, r.text[:300]
    assert r.json()["plugins"][0]["manifest"]["description"] == long
    assert not hasattr(gw, "_PLUGIN_DERIVED_MAX")


def test_sqlite_graph_store_concurrent_upserts_preserve_all_properties(tmp_path):
    store = backing.SqliteGraphStore(str(tmp_path / "graph.db"))

    async def run():
        await store.upsert("HarnessSession", "hsess_1", {"status": "running"})
        await asyncio.gather(
            *(store.upsert("HarnessSession", "hsess_1", {f"k{i}": str(i)}) for i in range(20))
        )
        return await store.get("hsess_1")

    got = asyncio.run(run())
    assert got is not None
    assert got["status"] == "running"
    for i in range(20):
        assert got.get(f"k{i}") == str(i)
