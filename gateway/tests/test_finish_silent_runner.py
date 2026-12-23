"""A turn's finish against a runner that stops answering: what is kept, and that a slow runner is not a silent one.

The checkpoint and the collection run whole, over sockets, so the limit is met on the wire."""
import asyncio
import json
import os
import pathlib
import sys
import time

import httpx
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402

LIMIT_S = 0.6
SILENT = None                    # a chunk that never comes
GOOD = b"the last good checkpoint"


def _run(monkeypatch, answers: dict, work):
    """`work()` against a runner that answers each path (a file by its name) with its chunks, a number being a pause:
    (what it returned, the paths asked for). The gateway's own clients, their hour-long read timeout included."""
    asked: list[str] = []

    async def serve(reader, writer):
        try:
            url = httpx.URL("http://runner" + (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split(" ")[1])
            asked.append(url.path)
            chunks = answers[url.params.get("path") or url.path]
            size = sum(len(c) for c in chunks if isinstance(c, bytes)) + chunks.count(SILENT)
            head = f"HTTP/1.1 200 OK\r\ncontent-length: {size}\r\nconnection: close\r\n\r\n".encode()
            for chunk in chunks:
                if isinstance(chunk, bytes):
                    writer.write(head + chunk)
                    head = b""
                    await writer.drain()
                else:
                    await asyncio.sleep(3600 if chunk is SILENT else chunk)
        except (ConnectionError, asyncio.IncompleteReadError, asyncio.CancelledError):
            pass
        finally:
            writer.close()

    async def main():
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        monkeypatch.setattr(gw, "POOL_ENDPOINT", f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}")
        try:
            return await asyncio.wait_for(work(), 10)
        finally:
            server.close()
    monkeypatch.setattr(gw, "_RUNNER_FINISH_S", LIMIT_S, raising=False)
    monkeypatch.setattr(gw, "_http", None)
    monkeypatch.setattr(gw, "_relay_http", None)
    return asyncio.run(main()), asked


@pytest.fixture(params=["local", "streamed"])
def store(request, monkeypatch):
    """The workspace store, holding the last good checkpoint, on each of the relay's two ways to it. The streamed one
    keeps a body only once all of it has come, as the blob store does."""
    held = {"tar": GOOD}

    async def put(kb, file_id, data):
        held["tar"] = data
        return True

    async def receive(req: httpx.Request):
        held["tar"] = await req.aread()
        return httpx.Response(200)

    if request.param == "local":
        monkeypatch.setattr(gw.BACKING.blob, "put", put)
        return held

    class Relay(httpx.AsyncClient):
        async def put(self, url, **kw):
            async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as blob:
                return await blob.put(url, **kw)
    monkeypatch.setattr(gw, "_relay_client", lambda: Relay(timeout=httpx.Timeout(5, read=3600)))
    monkeypatch.setattr(gw, "_blob_streaming", lambda: True)
    monkeypatch.setattr(gw, "_blob_url", lambda *a, **k: "http://blob/workspace")
    monkeypatch.setattr(gw, "_blob_headers", lambda *a, **k: {})
    return held


def _checkpoint(monkeypatch, chunks):
    wrote, rec = {}, {}

    async def upsert(sid, props):
        wrote.update(props)
    monkeypatch.setattr(gw, "_vertex_upsert", upsert)
    _run(monkeypatch, {"/checkpoint": chunks}, lambda: gw._checkpoint("hsess_silent", rec))
    return rec, wrote


@pytest.mark.parametrize("chunks", [[SILENT], [b"half of ", SILENT]], ids=["before-its-first-byte", "halfway"])
def test_a_checkpoint_that_goes_silent_leaves_the_last_good_one(monkeypatch, store, chunks):
    rec, wrote = _checkpoint(monkeypatch, chunks)
    assert store["tar"] == GOOD and "ws_sha" not in wrote and "ws_sha" not in rec
    assert not rec.get("checkpointed")


def test_a_checkpoint_that_keeps_arriving_is_kept_however_long_it_takes(monkeypatch, store):
    pause, start = LIMIT_S / 2, time.time()
    rec, wrote = _checkpoint(monkeypatch, [pause, b"a ", pause, b"slow ", pause, b"live ", pause, b"tar"])
    assert time.time() - start > LIMIT_S
    assert store["tar"] == b"a slow live tar" and rec["checkpointed"] is True and wrote["ws_sha"] == rec["ws_sha"]


def _collect(monkeypatch, silent=()):
    async def put(*a, **k):
        return True
    monkeypatch.setattr(gw, "_blob_put", put)
    monkeypatch.setattr(gw, "_PRODUCED_CONCURRENCY", 1)
    names = ["new.txt", "mid.txt", "old.txt"]
    listing = json.dumps({"files": [{"path": n, "mtime": 9 - i, "size": 2} for i, n in enumerate(names)]}).encode()
    answers = {"/produced": [listing], "/produced/ack": [b"{}"], **{n: [b"ok"] for n in names},
               **dict.fromkeys(silent, [SILENT])}
    out, asked = _run(monkeypatch, answers, lambda: gw._collect_produced("hsess_silent"))
    return [f["filename"] for f in out], asked


def test_a_collection_that_goes_silent_ends_with_what_it_has(monkeypatch):
    assert _collect(monkeypatch, silent=["/produced"]) == ([], ["/produced"])
    kept, asked = _collect(monkeypatch, silent=["/produced/ack"])
    assert kept == ["new.txt", "mid.txt", "old.txt"] and asked[-1] == "/produced/ack"


def test_one_silent_file_ends_the_collection_and_leaves_it_unacknowledged(monkeypatch):
    """The rest are not asked for in turn, each for the whole limit; and the next turn's collection lists the files
    this one could not read."""
    assert _collect(monkeypatch, silent=["mid.txt"]) == (["new.txt"], ["/produced", "/file", "/file"])


def test_a_collection_the_runner_answers_is_acknowledged(monkeypatch):
    kept, asked = _collect(monkeypatch)
    assert kept == ["new.txt", "mid.txt", "old.txt"] and asked[-1] == "/produced/ack"
