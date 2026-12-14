"""Bounded concurrent fan-out and invariants for gateway._collect_produced:

  - multiple produced files overlap runner reads and blob writes up to _PRODUCED_CONCURRENCY;
  - output preserves newest-first order regardless of completion order;
  - each file's bytes land before its .meta sidecar, and failed data writes never write .meta;
  - mixed skip/error outcomes (oversized, 404, empty, exception, blob-put failure) stay isolated;
  - /produced/ack runs only after every capture settles, and never runs if cancelled mid-flight;
  - outer cancellation cancels and awaits unfinished siblings before unwinding.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402


class _Resp:
    def __init__(self, status: int, body: bytes):
        self.status_code, self.content = status, body

    def json(self):
        return json.loads(self.content)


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
        await asyncio.wait_for(self.ready.wait(), timeout=5.0)


def test_collect_produced_runs_concurrently_bounded_and_preserves_order(monkeypatch):
    sid = "hsessfan" + os.urandom(4).hex()
    limit = 4
    total_files = 8
    listed = [{"path": f"f{i}.txt", "mtime": 1_700_000_000 + i, "size": 5} for i in range(total_files)]

    barrier = _Barrier(limit)
    in_flight = 0
    peak_in_flight = 0
    done_files: set[str] = set()
    events: list[str] = []
    blob_order: dict[str, list[str]] = {}

    async def _sandbox(path, s, method, body=None, params=None):
        if path == "/produced":
            return _Resp(200, json.dumps({"files": listed}).encode())
        if path == "/produced/ack":
            # Every selected file must be completely persisted before the cursor advances.
            assert len(done_files) == total_files
            events.append("ack")
            return _Resp(200, b"{}")
        return _Resp(200, b"{}")

    async def _file(s, path, cap):
        nonlocal in_flight, peak_in_flight
        in_flight += 1
        peak_in_flight = max(peak_in_flight, in_flight)
        try:
            if barrier.arrived < limit:
                await barrier.wait()
            # Finish older files faster than newer ones to prove output keeps newest-first order.
            idx = int(path[1:-4])
            await asyncio.sleep(idx * 0.005)
            return 200, f"body-{idx}".encode(), "text/plain", len(f"body-{idx}")
        finally:
            in_flight -= 1

    async def _blob_put(key, data, kb=0):
        cfile = key.rsplit("/", 1)[-1].removesuffix(".meta")
        kind = "meta" if key.endswith(".meta") else "data"
        blob_order.setdefault(cfile, []).append(kind)
        if kind == "meta":
            done_files.add(json.loads(data)["filename"])
        return True

    monkeypatch.setattr(gw, "_PRODUCED_CONCURRENCY", limit, raising=False)
    monkeypatch.setattr(gw, "RESP_MAX_FILES", 25)
    monkeypatch.setattr(gw, "_sandbox", _sandbox)
    monkeypatch.setattr(gw, "_sandbox_file", _file)
    monkeypatch.setattr(gw, "_blob_put", _blob_put)

    out = asyncio.run(gw._collect_produced(sid))
    assert peak_in_flight == limit
    assert [o["filename"] for o in out] == [f"f{i}.txt" for i in reversed(range(total_files))]
    assert gw._produced_total[sid] == total_files
    assert events == ["ack"]
    assert len(blob_order) == total_files
    assert all(seq == ["data", "meta"] for seq in blob_order.values())


def test_collect_produced_handles_mixed_outcomes_without_stalling_siblings(monkeypatch):
    sid = "hsessmix" + os.urandom(4).hex()
    listed = [
        {"path": "ok_old.txt", "mtime": 1, "size": 4},
        {"path": "missing.txt", "mtime": 2, "size": 4},
        {"path": "empty.txt", "mtime": 3, "size": 0},
        {"path": "boom.txt", "mtime": 4, "size": 4},
        {"path": "put_fail.txt", "mtime": 5, "size": 4},
        {"path": "meta_fail.txt", "mtime": 5.5, "size": 4},
        {"path": "stream_big.bin", "mtime": 6},
        {"path": "listed_big.bin", "mtime": 7, "size": 9999},
        {"path": "ok_new.txt", "mtime": 8, "size": 4},
    ]
    asked: list[str] = []
    stored_keys: list[str] = []
    acked = 0

    async def _sandbox(path, s, method, body=None, params=None):
        nonlocal acked
        if path == "/produced":
            return _Resp(200, json.dumps({"files": listed}).encode())
        if path == "/produced/ack":
            acked += 1
            return _Resp(200, b"{}")
        return _Resp(200, b"{}")

    async def _file(s, path, cap):
        asked.append(path)
        if path == "missing.txt":
            return 404, None, "text/plain", None
        if path == "empty.txt":
            return 200, b"", "text/plain", 0
        if path == "boom.txt":
            raise RuntimeError("transient read failure")
        if path == "stream_big.bin":
            return 200, None, "application/octet-stream", 5000
        return 200, path.encode(), "text/plain", len(path)

    async def _blob_put(key, data, kb=0):
        if data == b"put_fail.txt":
            return False
        if key.endswith(".meta") and json.loads(data)["filename"] == "meta_fail.txt":
            raise RuntimeError("meta write failure")
        stored_keys.append(key)
        return True

    monkeypatch.setattr(gw, "RESP_MAX_FILE_BYTES", 1000)
    monkeypatch.setattr(gw, "RESP_MAX_FILES", 25)
    monkeypatch.setattr(gw, "_sandbox", _sandbox)
    monkeypatch.setattr(gw, "_sandbox_file", _file)
    monkeypatch.setattr(gw, "_blob_put", _blob_put)

    out = asyncio.run(gw._collect_produced(sid))
    assert "listed_big.bin" not in asked
    assert [o["filename"] for o in out] == ["ok_new.txt", "listed_big.bin", "stream_big.bin", "ok_old.txt"]
    assert out[1] == {"filename": "listed_big.bin", "bytes": 9999, "too_large": True}
    assert out[2] == {"filename": "stream_big.bin", "bytes": 5000, "too_large": True}
    # ok_new.txt and ok_old.txt write data + .meta; meta_fail.txt wrote data before failing .meta;
    # put_fail.txt wrote neither.
    assert len(stored_keys) == 5
    assert sum(k.endswith(".meta") for k in stored_keys) == 2
    assert gw._produced_total[sid] == len(listed)
    assert acked == 1


def test_collect_produced_cancellation_cancels_and_drains_siblings_without_ack(monkeypatch):
    sid = "hsesscan" + os.urandom(4).hex()
    limit = 3
    listed = [{"path": f"slow{i}.txt", "mtime": i, "size": 4} for i in range(limit)]
    started = _Barrier(limit)
    cleaned: set[str] = set()
    acked = 0

    async def _sandbox(path, s, method, body=None, params=None):
        nonlocal acked
        if path == "/produced":
            return _Resp(200, json.dumps({"files": listed}).encode())
        if path == "/produced/ack":
            acked += 1
            return _Resp(200, b"{}")
        return _Resp(200, b"{}")

    async def _file(s, path, cap):
        try:
            await started.wait()
            await asyncio.Event().wait()
        finally:
            # Yield once during cleanup to ensure outer cancellation truly awaits sibling unwinding.
            await asyncio.sleep(0)
            cleaned.add(path)

    async def _run():
        task = asyncio.create_task(gw._collect_produced(sid))
        await asyncio.wait_for(started.ready.wait(), timeout=5.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    monkeypatch.setattr(gw, "_PRODUCED_CONCURRENCY", limit, raising=False)
    monkeypatch.setattr(gw, "_sandbox", _sandbox)
    monkeypatch.setattr(gw, "_sandbox_file", _file)

    asyncio.run(_run())
    assert cleaned == {f"slow{i}.txt" for i in range(limit)}
    assert acked == 0


def test_collect_produced_empty_and_single_file(monkeypatch):
    sid = "hsessone" + os.urandom(4).hex()
    listed: list[dict] = []
    acked = 0

    async def _sandbox(path, s, method, body=None, params=None):
        nonlocal acked
        if path == "/produced":
            return _Resp(200, json.dumps({"files": listed}).encode())
        if path == "/produced/ack":
            acked += 1
            return _Resp(200, b"{}")
        return _Resp(200, b"{}")

    async def _file(s, path, cap):
        return 200, b"hello", "text/plain", 5

    async def _blob_put(key, data, kb=0):
        return True

    monkeypatch.setattr(gw, "_sandbox", _sandbox)
    monkeypatch.setattr(gw, "_sandbox_file", _file)
    monkeypatch.setattr(gw, "_blob_put", _blob_put)

    assert asyncio.run(gw._collect_produced(sid)) == []
    assert acked == 1

    listed[:] = [{"path": "only.txt", "mtime": 10, "size": 5}]
    out = asyncio.run(gw._collect_produced(sid))
    assert [o["filename"] for o in out] == ["only.txt"]
    assert acked == 2
