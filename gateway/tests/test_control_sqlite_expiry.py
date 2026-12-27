"""Expiry and concurrent reuse of self-hosted control-store reservations.

The container methods are async in signature but do synchronous SQLite work.
Use separate threads for competing workers so their transactions can overlap.
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import control_sqlite as store  # noqa: E402


KEY = "idem::org::request"
ORIGINAL = {"id": KEY, "pk": "org", "response": "first", "ts": 100, "ttl": 10}


@pytest.fixture
def clock(monkeypatch):
    # Keep the event loop and pytest on their real clocks.
    clock = SimpleNamespace(now=100)
    monkeypatch.setattr(store, "time", SimpleNamespace(time=lambda: clock.now))
    return clock


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "control.db")


@pytest.fixture
def container(path):
    return store.SqliteContainer(path)


def stored_ids(path):
    # A public read can itself sweep the row, masking a missing cleanup.
    con = sqlite3.connect(path)
    try:
        return {row[0] for row in con.execute("SELECT id FROM control")}
    finally:
        con.close()


@pytest.mark.parametrize("operation", ["read_item", "delete_item"])
@pytest.mark.parametrize("renewal", ["create_item", "upsert_item"])
@pytest.mark.parametrize("expiry", [{"ts": 110, "ttl": 10}, {}], ids=["renewed", "permanent"])
async def test_late_sweep_spares_new_reservation(
    container, path, clock, monkeypatch, operation, renewal, expiry
):
    await container.create_item(ORIGINAL)
    writer = store.SqliteContainer(path)
    clock.now = 110
    fresh = {"id": KEY, "pk": "org", "response": "second", **expiry}

    # _live has fetched the old row when it checks the clock. Finish the
    # other worker's write here, before the expired row can be swept.
    def renew_before_sweep():
        monkeypatch.setattr(store.time, "time", lambda: clock.now)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(asyncio.run, getattr(writer, renewal)(fresh)).result(timeout=10)
        return clock.now

    monkeypatch.setattr(store.time, "time", renew_before_sweep)
    with pytest.raises(store.CosmosResourceNotFoundError):
        await getattr(container, operation)(KEY)

    assert (await writer.read_item(KEY))["response"] == "second"
    with pytest.raises(store.CosmosResourceExistsError):
        await container.create_item(ORIGINAL)


@pytest.mark.parametrize("operation", ["read_item", "delete_item"])
async def test_expiry_at_deadline_sweeps_only_requested_row(container, path, clock, operation):
    await container.create_item(ORIGINAL)
    await container.create_item({**ORIGINAL, "id": "other"})
    clock.now = 109.999
    assert (await container.read_item(KEY))["response"] == "first"

    clock.now = 110
    with pytest.raises(store.CosmosResourceNotFoundError):
        await getattr(container, operation)(KEY)
    assert stored_ids(path) == {"other"}


@pytest.mark.parametrize("ttl", [None, 0, -1])
async def test_removing_expiry_survives_old_deadline(container, clock, ttl):
    old = await container.create_item(ORIGINAL)
    clock.now = 109
    permanent = {"id": KEY, "pk": "org", "response": "kept", "ttl": ttl}
    saved = await container.replace_item(KEY, permanent, etag=old["_etag"])

    clock.now = 1000
    assert await container.read_item(KEY) == saved
    await container.delete_item(KEY)
    with pytest.raises(store.CosmosResourceNotFoundError):
        await container.read_item(KEY)


async def test_renewal_without_timestamp_counts_from_write(container, clock):
    await container.create_item(ORIGINAL)
    clock.now = 109
    renewed = await container.upsert_item({"id": KEY, "pk": "org", "ttl": 10})

    clock.now = 118
    assert await container.read_item(KEY) == renewed
    clock.now = 119
    with pytest.raises(store.CosmosResourceNotFoundError):
        await container.read_item(KEY)


async def test_expired_reservation_cannot_be_replaced_even_with_matching_etag(container, clock):
    old = await container.create_item(ORIGINAL)
    clock.now = 110
    fresh = {**ORIGINAL, "ts": 110, "response": "second"}
    with pytest.raises(store.CosmosResourceNotFoundError):
        await container.replace_item(KEY, fresh, etag=old["_etag"])

    saved = await container.create_item(fresh)
    assert await container.read_item(KEY) == saved


async def test_failed_reclaim_rolls_back_sweep_and_releases_writer(container, path, clock):
    await container.create_item(ORIGINAL)
    clock.now = 110
    # Serialization fails after create_item has swept the old row inside
    # its transaction. Neither the sweep nor the write should commit.
    with pytest.raises(store.CosmosHttpResponseError) as error:
        await container.create_item({**ORIGINAL, "ts": 110, "response": object()})
    assert isinstance(error.value.__cause__, TypeError)
    assert stored_ids(path) == {KEY}

    other = store.SqliteContainer(path)
    saved = await other.create_item({**ORIGINAL, "ts": 110, "response": "retry"})
    assert await container.read_item(KEY) == saved


async def test_only_one_worker_can_reclaim_expired_reservation(container, path, clock):
    await container.create_item(ORIGINAL)
    clock.now = 110
    start = Barrier(2, timeout=10)

    def reserve(response):
        worker = store.SqliteContainer(path)
        start.wait()
        try:
            return asyncio.run(worker.create_item({**ORIGINAL, "response": response, "ts": 110}))
        except store.CosmosResourceExistsError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, ["second", "third"]))

    winners = [result for result in results if result is not None]
    assert len(winners) == 1
    assert await container.read_item(KEY) == winners[0]
