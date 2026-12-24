"""A stop and the turn's own end write the same record. Whichever lands first, what the turn's end holds (its output, its
time, its usage) is what is stored and what every read answers.

Each order is forced here, at the store's own read and write, with the real routes' functions on both sides.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402  (environment: conftest.py)
import control_store  # noqa: E402

ORG = "stoporg"
OUTPUT = [{"type": "message", "content": [{"type": "output_text", "text": "Half of it", "annotations": []}]}]
USAGE = {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}


def _record(rid: str, status: str = "running", **more) -> dict:
    return {"id": rid, "object": "response", "status": status, "created_at": 1, "output": [], "usage": None,
            "_session_id": "hsess" + rid[5:], "_org": ORG, **more}


def _end(rid: str, status: str = "cancelled") -> dict:
    return _record(rid, status, output=OUTPUT, usage=USAGE, _elapsed=1.2)


async def _stored(rid: str) -> dict:
    return json.loads(await gw._blob_get(f"responses/{rid}.json", kb=gw.RESP_BLOB_KB))


async def _turn_ends(rid: str, status: str = "cancelled") -> None:
    await gw._resp_put(rid, _end(rid, status), ORG, "hsess" + rid[5:], None, status, 1.0, True)


def _whole(rec: dict | None, status: str = "cancelled") -> bool:
    return bool(rec) and (rec["status"], rec["output"], rec["usage"], rec.get("_elapsed")) == (status, OUTPUT, USAGE, 1.2)


@pytest.fixture
def rid():
    r = "resp_" + uuid.uuid4().hex
    asyncio.run(gw.BACKING.blob.put(gw.RESP_BLOB_KB, f"responses/{r}.json", json.dumps(_record(r)).encode()))
    yield r
    gw._resp_cache_forget(r)


async def _stop(rid: str) -> None:
    sid = "hsess" + rid[5:]
    await gw._stop_session(ORG, sid, {"id": sid, "running_response_id": rid, "status": "running"})


async def _cancel(rid: str) -> None:
    """POST /v1/responses/{id}/cancel on a turn not known to be the live one: it writes the record itself."""
    await gw.cancel_response(rid, None)


async def _settle(rid: str) -> None:
    """The reconciler, on a turn whose owner stopped beating and whose session says it was cancelled."""
    await gw._reconcile_response(rid, _record(rid))


WAYS = {"stop": _stop, "cancel": _cancel, "reconcile": _settle}


@pytest.fixture(params=list(WAYS))
def stops(request, monkeypatch):
    async def principal(_request):
        return {"org": ORG}

    async def reach(*_a):
        return True

    async def vertex(sid):
        return {"id": sid, "status": "cancelled", "heartbeat": "1", "created_at": "1"}
    monkeypatch.setattr(gw, "_principal", principal)
    monkeypatch.setattr(gw, "_response_in_reach", reach)
    monkeypatch.setattr(gw, "_vertex_get", vertex)
    return WAYS[request.param]


def _read_while_it_ran(m, rid: str) -> None:
    """Whoever stops the turn read its record a moment before, still running."""
    async def earlier(_rid, *, strict=False):
        return _record(rid)
    m.setattr(gw, "_resp_get", earlier)


def _at_the_store(monkeypatch, rid: str, name: str, hook):
    """Runs `hook(real, *call)` in place of the store's `name` on this record, once; every other call is the store's."""
    real, once = getattr(gw.BACKING.blob, name), []

    async def call(kb, file_id, *a):
        if file_id == f"responses/{rid}.json" and not once:
            once.append(1)
            return await hook(real, kb, file_id, *a)
        return await real(kb, file_id, *a)
    monkeypatch.setattr(gw.BACKING.blob, name, call)
    return once


# ── the record ─────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("shared", [True, False])
@pytest.mark.parametrize("status", ["cancelled", "completed"])
def test_the_turn_ends_between_the_stop_s_read_and_its_write(monkeypatch, rid, stops, status, shared):
    """`shared`: with a control store, and with none, where one process is all there is."""
    if not shared:
        monkeypatch.setattr(control_store, "enabled", lambda: False)

    async def go():
        ended = []

        async def write(real, kb, file_id, data):
            assert json.loads(data)["output"] == []               # the stop's own write, about to land
            ended.append(asyncio.create_task(_turn_ends(rid, status)))
            await asyncio.sleep(0.2)                              # all the time the turn's end needs, were it let through
            return await real(kb, file_id, data)
        once = _at_the_store(monkeypatch, rid, "put", write)
        await stops(rid)
        assert once and ended
        await asyncio.gather(*ended)
        assert _whole(await _stored(rid), status) and _whole(await gw._resp_get(rid), status)
    asyncio.run(go())


@pytest.mark.parametrize("status", ["cancelled", "completed", "incomplete", "failed"])
def test_a_stop_after_the_turn_s_end_changes_nothing(monkeypatch, rid, stops, status):
    async def go():
        await _turn_ends(rid, status)
        gw._resp_cache_forget(rid)
        before = await _stored(rid)
        with monkeypatch.context() as m:
            _read_while_it_ran(m, rid)
            await stops(rid)
        assert await _stored(rid) == before
        assert _whole(await gw._resp_get(rid), status)
    asyncio.run(go())


def test_a_stop_of_a_turn_that_never_ends_itself_is_kept(rid, stops):
    async def go():
        await stops(rid)
        rec = await gw._resp_get(rid)
        assert rec["status"] == "cancelled" and (await _stored(rid))["status"] == "cancelled"
        assert "_end_due" not in gw._public_response(rec)
        v = await gw.BACKING.graph.get(rid, label="HarnessResponse")
        assert v["status"] == "cancelled"
    asyncio.run(go())


def test_a_stop_cancelled_while_it_writes_still_comes_before_the_end(monkeypatch, rid):
    """Its caller hung up. The write is on its way and lands late: the turn's end is written after it all the same."""
    async def go():
        writing = asyncio.Event()

        async def lands_late(real, *call):
            await asyncio.sleep(0.2)
            return await real(*call)

        async def write(real, kb, file_id, data):
            sent = asyncio.create_task(lands_late(real, kb, file_id, data))      # the store has it, whoever hangs up
            writing.set()
            return await asyncio.shield(sent)
        _at_the_store(monkeypatch, rid, "put", write)
        stop = asyncio.create_task(_stop(rid))
        await writing.wait()
        stop.cancel()
        await _turn_ends(rid)
        with pytest.raises(asyncio.CancelledError):
            await stop
        await asyncio.sleep(0.3)
        assert _whole(await _stored(rid)) and not gw._RESP_HELD

    asyncio.run(go())


def test_a_settle_that_could_not_be_written_is_not_told(monkeypatch, rid):
    """The turn's end is being written elsewhere: a poll is not answered with an end that is not the turn's."""
    async def vertex(sid):
        return {"id": sid, "status": "failed", "heartbeat": "1", "created_at": "1"}

    async def go():
        monkeypatch.setattr(gw, "_vertex_get", vertex)
        monkeypatch.setattr(gw, "_RESP_STOP_WAIT_S", 0.1)
        assert await control_store.try_lock(gw._resp_lock_name(rid), 15)
        assert (await gw._reconcile_response(rid, _record(rid)))["status"] == "running"
        await control_store.unlock(gw._resp_lock_name(rid))
        assert (await gw._reconcile_response(rid, _record(rid)))["status"] == "failed"
    asyncio.run(go())


def test_a_deleted_record_is_not_brought_back_by_a_stop(rid, stops, monkeypatch):
    async def go():
        gone = json.dumps(_record(rid, _deleted=True)).encode()
        await gw._blob_put(f"responses/{rid}.json", gone, kb=gw.RESP_BLOB_KB)
        with monkeypatch.context() as m:
            _read_while_it_ran(m, rid)
            await stops(rid)
        assert await _stored(rid) == json.loads(gone)
    asyncio.run(go())


def test_a_record_the_stop_cannot_read_is_left_alone(monkeypatch, rid, stops):
    async def go():
        await _turn_ends(rid)

        async def unread(*_a):
            raise gw.backing.BlobUnavailable("down")

        async def none(*_a):
            return None
        with monkeypatch.context() as m:
            _read_while_it_ran(m, rid)
            m.setattr(gw.BACKING.blob, "get_or_raise", unread)
            m.setattr(gw.BACKING.blob, "get", none)
            await stops(rid)
        assert _whole(await _stored(rid))
    asyncio.run(go())


# ── what is read back ──────────────────────────────────────────────────────────────────────────────

def test_a_read_before_the_end_is_written_is_not_kept_past_it(monkeypatch, rid):
    """A poll in the moment before the write lands, of a record already final (an answered question's, a settled one)."""
    async def go():
        await gw._blob_put(f"responses/{rid}.json", json.dumps(_record(rid, "cancelled")).encode(), kb=gw.RESP_BLOB_KB)

        async def write(real, kb, file_id, data):
            assert (await gw._resp_get(rid))["output"] == []
            return await real(kb, file_id, data)
        assert _at_the_store(monkeypatch, rid, "put", write) == []
        await _turn_ends(rid)
        assert _whole(await gw._resp_get(rid))
    asyncio.run(go())


def test_a_read_under_way_while_the_end_is_written_keeps_nothing(monkeypatch, rid):
    """The read took the old bytes, the write landed, and only then does the read go on."""
    async def go():
        await gw._blob_put(f"responses/{rid}.json", json.dumps(_record(rid, "cancelled")).encode(), kb=gw.RESP_BLOB_KB)

        async def read(real, kb, file_id):
            old = await real(kb, file_id)
            await _turn_ends(rid)
            return old
        once = _at_the_store(monkeypatch, rid, "get", read)
        await gw._resp_get(rid)
        assert once and _whole(await gw._resp_get(rid))
        assert not gw._RESP_READING
    asyncio.run(go())


@pytest.mark.parametrize("way", ["stop", "cancel"])
def test_another_process_never_keeps_a_stop_s_record_in_place_of_the_end(monkeypatch, rid, way):
    """A process that wrote neither has nothing to tell it the record changed: it must not have kept the stop's."""
    async def go():
        async def principal(_request):
            return {"org": ORG}

        async def reach(*_a):
            return True
        monkeypatch.setattr(gw, "_principal", principal)
        monkeypatch.setattr(gw, "_response_in_reach", reach)
        await WAYS[way](rid)
        assert (await gw._resp_get(rid))["status"] == "cancelled"      # the other process's poll
        await gw.BACKING.blob.put(gw.RESP_BLOB_KB, f"responses/{rid}.json", json.dumps(_end(rid)).encode())
        assert _whole(await gw._resp_get(rid))
    asyncio.run(go())


def test_a_final_record_is_still_served_from_memory(monkeypatch, rid):
    async def go():
        await _turn_ends(rid)
        assert _whole(await gw._resp_get(rid))

        async def never(*_a):
            raise AssertionError("read again")
        monkeypatch.setattr(gw.BACKING.blob, "get", never)
        assert _whole(await gw._resp_get(rid))
        assert not gw._RESP_READING and not gw._RESP_HELD
    asyncio.run(go())


def test_a_read_that_fails_leaves_nothing_behind(monkeypatch, rid):
    async def go():
        async def unread(*_a):
            raise gw.backing.BlobUnavailable("down")
        monkeypatch.setattr(gw.BACKING.blob, "get_or_raise", unread)
        with pytest.raises(gw.backing.BlobUnavailable):
            await gw._resp_get(rid, strict=True)
        assert not gw._RESP_READING
    asyncio.run(go())


# ── across processes ───────────────────────────────────────────────────────────────────────────────

_OTHER = """
import asyncio, json, sys, time
sys.path.insert(0, {root!r})
import control_store
async def main():
    assert await control_store.try_lock({name!r}, 15)
    print("held", flush=True)
    await asyncio.sleep(0.6)
    with open({path!r}, "w") as f:
        f.write({bare!r})
    await control_store.unlock({name!r})
asyncio.run(main())
"""


def test_the_turn_s_end_waits_for_a_stop_in_another_process(rid):
    """Another process is between its read and its write of the stop: the end is written after it, never under it."""
    path = str(gw.BACKING.blob._p(gw.RESP_BLOB_KB, f"responses/{rid}.json"))
    code = _OTHER.format(root=str(Path(gw.__file__).parent), name=gw._resp_lock_name(rid), path=path,
                         bare=json.dumps(_record(rid, "cancelled")))
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, env=dict(os.environ))
    assert p.stdout.readline().strip() == "held"
    asyncio.run(_turn_ends(rid))
    assert p.wait(10) == 0
    assert _whole(asyncio.run(_stored(rid)))


def test_a_stop_that_cannot_have_the_record_writes_nothing(monkeypatch, rid, stops):
    async def go():
        monkeypatch.setattr(gw, "_RESP_STOP_WAIT_S", 0.1)
        assert await control_store.try_lock(gw._resp_lock_name(rid), 15)
        await stops(rid)
        assert (await _stored(rid))["status"] == "running"
        await control_store.unlock(gw._resp_lock_name(rid))
    asyncio.run(go())


def test_the_turn_s_end_is_written_though_the_record_was_never_let_go(monkeypatch, rid):
    async def go():
        monkeypatch.setattr(gw, "_RESP_LOCK_S", 0.3)
        assert await control_store.try_lock(gw._resp_lock_name(rid), 15)
        await _turn_ends(rid)
        assert _whole(await _stored(rid))
        assert not await control_store.try_lock(gw._resp_lock_name(rid), 15)     # still the other's, not let go for it
        await control_store.unlock(gw._resp_lock_name(rid))
    asyncio.run(go())


@pytest.mark.parametrize("down", [True, False])
def test_with_no_control_store_the_end_is_still_written_and_a_stop_only_where_it_is_alone(monkeypatch, rid, stops, down):
    """One that can't be reached: the stop can't know it is alone and writes nothing. None configured: one process."""
    async def go():
        async def broken(*_a):
            raise RuntimeError("down")
        if down:
            monkeypatch.setattr(control_store, "try_lock", broken)
        else:
            monkeypatch.setattr(control_store, "enabled", lambda: False)
        await stops(rid)
        assert (await _stored(rid))["status"] == ("running" if down else "cancelled")
        await _turn_ends(rid)
        assert _whole(await _stored(rid)) and _whole(await gw._resp_get(rid))
    asyncio.run(go())


def test_the_record_is_let_go_after_every_write(rid, stops):
    async def go():
        for write in (stops, _turn_ends):
            await write(rid)
            assert await control_store.try_lock(gw._resp_lock_name(rid), 15)
            await control_store.unlock(gw._resp_lock_name(rid))
        assert not gw._RESP_HELD
    asyncio.run(go())
