"""A checkpoint download owns its temporary file until the cache or a reader takes it."""
import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("before_headers", [True, False])
async def test_cancelled_download_releases_the_file(monkeypatch, tmp_path, before_headers):
    waiting = asyncio.Event()
    descriptors = []
    mkstemp = gw.tempfile.mkstemp

    def spool(**kwargs):
        fd, path = mkstemp(**kwargs)
        descriptors.append(fd)
        return fd, path

    class Response:
        status_code = 200
        closed = False

        async def aiter_bytes(self):
            yield b"partial checkpoint"
            waiting.set()
            await asyncio.Future()

        async def aclose(self):
            self.closed = True

    response = Response()

    async def stream(key):
        if before_headers:
            waiting.set()
            await asyncio.Future()
        return response

    monkeypatch.setattr(gw, "_WS_TAR_DIR", str(tmp_path))
    monkeypatch.setattr(gw.tempfile, "mkstemp", spool)
    monkeypatch.setattr(gw, "_blob_streaming", lambda: True)
    monkeypatch.setattr(gw, "_blob_open_stream", stream)
    task = asyncio.create_task(gw._workspace_tar("cancelled-download"))
    await asyncio.wait_for(waiting.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert before_headers or response.closed
    with pytest.raises(OSError):
        os.fstat(descriptors[0])
    assert not list(tmp_path.iterdir())
    assert "cancelled-download" not in gw._WS_TAR_CACHE


async def test_missing_checkpoints_do_not_accumulate_session_locks(monkeypatch, tmp_path):
    async def missing(key):
        raise FileNotFoundError(key)

    monkeypatch.setattr(gw, "_WS_TAR_DIR", str(tmp_path))
    monkeypatch.setattr(gw, "_blob_streaming", lambda: True)
    monkeypatch.setattr(gw, "_blob_open_stream", missing)
    for i in range(10):
        sid = f"missing-checkpoint-{i}"
        assert await gw._workspace_tar(sid) is None
        assert sid not in gw._WS_TAR_LOCKS
    assert not list(tmp_path.iterdir())
