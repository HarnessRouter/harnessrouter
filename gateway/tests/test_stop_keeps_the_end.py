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
import time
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


async def _turn_ends(rid: str, status: str = "cancelled", m=gw) -> None:
    await m._resp_put(rid, _end(rid, status), ORG, "hsess" + rid[5:], None, status, 1.0, True)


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


# ── deletions ──────────────────────────────────────────────────────────────────────────────────────

WORDS = "words of the person"


@pytest.fixture(scope="module")
def replica():
    """A second replica: the gateway loaded once more, with its own memory and its own locks in it, over the same stores."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("app_replica", gw.__file__)
    m = importlib.util.module_from_spec(spec)
    sys.modules["app_replica"] = m
    # the modules both share are wired to whichever gateway loaded last: put back as this one has them
    here = str(Path(gw.__file__).parent)
    own = [(x, dict(vars(x))) for x in list(sys.modules.values())
           if x is not m and str(getattr(x, "__file__", None) or "").startswith(here)]
    spec.loader.exec_module(m)
    for x, was in own:
        vars(x).update(was)
    m.BACKING = gw.BACKING
    yield m
    sys.modules.pop("app_replica", None)


@pytest.fixture
def task(monkeypatch, rid, replica):
    """The response as its task has it, on both replicas: its session on record, with its owner gone, and its index entry."""
    async def principal(_request):
        return {"org": ORG}

    async def reach(*_a):
        return True
    for m in (gw, replica):
        monkeypatch.setattr(m, "_principal", principal)
        monkeypatch.setattr(m, "_response_in_reach", reach)

    async def make():
        sid = "hsess" + rid[5:]
        await gw.BACKING.blob.put(gw.RESP_BLOB_KB, f"responses/{rid}.json", json.dumps(_record(rid, _input=WORDS)).encode())
        await gw.BACKING.graph.upsert("HarnessSession", sid, {"tenant": ORG, "status": "cancelled", "heartbeat": "1", "created_at": "1"})
        await gw.BACKING.graph.upsert("HarnessResponse", rid, {"org": ORG, "session_id": sid, "status": "running"})
    asyncio.run(make())
    return rid


async def _delete_response(m, rid: str) -> None:
    from starlette.requests import Request
    await m.delete_response(rid, Request({"type": "http", "method": "DELETE", "path": "/", "query_string": b"", "headers": []}))


async def _delete_task(m, rid: str) -> None:
    """As the task's delete goes: marked first, then what it left removed."""
    sid = "hsess" + rid[5:]
    await m.BACKING.graph.upsert("HarnessSession", sid, {"status": "deleted"})
    await m._session_purge(sid, await m._vertex_get(sid), marks=True)


async def _erase(m, rid: str) -> None:
    """Its 30 days are over: the sweep's removal for good."""
    assert await m._retention_remove("responses", {"id": rid, "row": {}}, {}) is None


GOES = {"response": _delete_response, "task": _delete_task, "erasure": _erase}


async def _gone(rid: str, how: str, *replicas) -> None:
    for m in replicas:
        assert await m._resp_get(rid) is None
    raw = await gw._blob_get(f"responses/{rid}.json", kb=gw.RESP_BLOB_KB)
    row = await gw.BACKING.graph.get(rid, "HarnessResponse")
    if how == "response":                       # kept for its 30 days, marked, and found by the sweep that ends them
        assert json.loads(raw)["_deleted"] is True and row["status"] == "deleted"
    else:
        assert WORDS.encode() not in (raw or b"") and b"Half of it" not in (raw or b"")
        assert row is None or row["status"] == "deleted"
        assert raw or how != "task", "no marker"
        assert not raw or set(json.loads(raw)) == {"id", "_deleted", "_task_deleted", "_deleted_at"}


@pytest.mark.parametrize("where", ["here", "on another replica"])
@pytest.mark.parametrize("how", list(GOES))
@pytest.mark.parametrize("way", list(WAYS))
def test_a_delete_between_the_stop_s_read_and_its_write_stands(monkeypatch, task, replica, way, how, where):
    async def go():
        m, going = gw if where == "here" else replica, []

        async def write(real, kb, file_id, data):
            going.append(asyncio.create_task(GOES[how](m, task)))
            await asyncio.sleep(0.3)                              # all the time the delete needs, were it let through
            return await real(kb, file_id, data)
        _at_the_store(monkeypatch, task, "put", write)
        await WAYS[way](task)
        assert going
        await asyncio.gather(*going)
        await _gone(task, how, gw, replica)
        await _turn_ends(task)                                    # and the turn's own end, landing after both
        if how != "erasure":                                      # (an erasure is of an organization with no turn left)
            await _gone(task, how, gw, replica)
    asyncio.run(go())


# (the 30 days' removal takes only what was deleted on its own long before: a stop leaves that alone from its first read)
@pytest.mark.parametrize("how", ["response", "task"])
def test_a_delete_under_a_stop_s_write_that_outlasted_its_hold_stands(monkeypatch, capsys, task, replica, how):
    """The store kept the stop's write longer than a record is ever held: the delete went ahead, the write landed after."""
    async def go():
        going = []
        for m in (gw, replica):
            monkeypatch.setattr(m, "_RESP_LOCK_S", 1)
        monkeypatch.setattr(gw, "_RESP_SLOW_WRITE_S", 1.0)

        async def write(real, kb, file_id, data):
            going.append(asyncio.create_task(GOES[how](replica, task)))
            await asyncio.wait(going)
            await asyncio.sleep(0.2)
            return await real(kb, file_id, data)
        _at_the_store(monkeypatch, task, "put", write)
        await _stop(task)
        assert going[0].done() and going[0].exception() is None
        await _gone(task, how, gw, replica)
    asyncio.run(go())
    assert f"s resp={task}" in capsys.readouterr().out


@pytest.mark.parametrize("way", list(WAYS))
def test_a_task_marked_deleted_between_the_stop_s_read_and_its_write_leaves_no_content(monkeypatch, task, way):
    """Its delete has marked the task and not come to its responses yet, or never does: what the stop wrote goes."""
    async def go():
        async def write(real, kb, file_id, data):
            await gw.BACKING.graph.upsert("HarnessSession", "hsess" + task[5:], {"status": "deleted"})
            return await real(kb, file_id, data)
        once = _at_the_store(monkeypatch, task, "put", write)
        await WAYS[way](task)
        assert once
        await _gone(task, "task", gw)
    asyncio.run(go())


# ── the index entry ────────────────────────────────────────────────────────────────────────────────

def _at_the_index(monkeypatch, rid: str, hook):
    """Runs `hook(write)` in place of the stop's own write of this response's index entry, once."""
    real, once = gw._vg_upsert, []

    async def upsert(label, vid, props, **k):
        if vid == rid and props == {"status": "cancelled"} and not once:
            once.append(1)
            return await hook(lambda: real(label, vid, props, **k))
        return await real(label, vid, props, **k)
    monkeypatch.setattr(gw, "_vg_upsert", upsert)
    return once


async def _index(rid: str) -> str:
    return str((await gw.BACKING.graph.get(rid, "HarnessResponse") or {}).get("status") or "")


@pytest.mark.parametrize("where", ["here", "on another replica"])
@pytest.mark.parametrize("way", list(WAYS))
def test_the_turn_ends_while_the_stop_writes_its_index_entry(monkeypatch, task, replica, way, where):
    async def go():
        m, ending = gw if where == "here" else replica, []

        async def late(write):
            ending.append(asyncio.create_task(_turn_ends(task, "completed", m)))
            await asyncio.sleep(0.3)                              # all the time the end needs, were it let through
            await write()
        once = _at_the_index(monkeypatch, task, late)
        await WAYS[way](task)
        await asyncio.gather(*ending)
        assert once and await _index(task) == "completed" and _whole(await _stored(task), "completed")
    asyncio.run(go())


@pytest.mark.parametrize("way", list(WAYS))
def test_a_stop_after_the_end_leaves_the_index_entry(monkeypatch, task, way):
    async def go():
        await _turn_ends(task, "completed")
        with monkeypatch.context() as m:
            _read_while_it_ran(m, task)
            await WAYS[way](task)
        assert await _index(task) == "completed"
    asyncio.run(go())


@pytest.mark.parametrize("then", ["end", *GOES])
def test_an_index_entry_that_outlasted_the_stop_s_hold_follows_the_record(monkeypatch, task, replica, then):
    """The stop's record was down in time, its index entry landed after another had ended or deleted the response."""
    async def go():
        for m in (gw, replica):
            monkeypatch.setattr(m, "_RESP_LOCK_S", 1)

        async def late(write):
            await (_turn_ends(task, "completed", replica) if then == "end" else GOES[then](replica, task))
            await write()
        once = _at_the_index(monkeypatch, task, late)
        rec = await gw._resp_end_if_live(task, gw._resp_stopped)
        assert once
        if then == "end":
            assert _whole(rec, "completed") and await _index(task) == "completed" and _whole(await _stored(task), "completed")
        else:
            assert rec is None
            await _gone(task, then, gw, replica)
    asyncio.run(go())


def test_a_stop_cancelled_while_it_writes_its_index_entry_still_comes_before_the_end(monkeypatch, task):
    async def go():
        writing = asyncio.Event()

        async def late(write):
            async def lands():
                await asyncio.sleep(0.2)
                await write()
            sent = asyncio.create_task(lands())                  # the store has it, whoever hangs up
            writing.set()
            await asyncio.shield(sent)
        _at_the_index(monkeypatch, task, late)
        stop = asyncio.create_task(_stop(task))
        await writing.wait()
        stop.cancel()
        await _turn_ends(task, "completed")
        with pytest.raises(asyncio.CancelledError):
            await stop
        await asyncio.sleep(0.3)
        assert await _index(task) == "completed"
    asyncio.run(go())


def _outlasts(monkeypatch, rid: str, then) -> None:
    """The stop's write of the record outlasts its hold; `then` has happened before it lands."""
    async def write(real, kb, file_id, data):
        await then()
        await asyncio.sleep(1.1)
        return await real(kb, file_id, data)
    monkeypatch.setattr(gw, "_RESP_LOCK_S", 1)
    _at_the_store(monkeypatch, rid, "put", write)


@pytest.mark.parametrize("told", ["nothing", "task deleted", "task gone"])
def test_a_missing_index_entry_alone_removes_nothing(monkeypatch, capsys, task, told):
    """Its write failed when the turn began, and the stop's own write was slow: the task is alive, its record stays."""
    sid = "hsess" + task[5:]
    kept = told in ("nothing", "unread", "retired")
    before = gw._turns_reads.counts["stop_entry_missing"]

    async def go():
        async def then():
            await gw.BACKING.graph.delete(task, "HarnessResponse")
            if told == "task gone":
                await gw.BACKING.graph.delete(sid, "HarnessSession")
            elif told == "task deleted":
                await gw.BACKING.graph.upsert("HarnessSession", sid, {"status": "deleted"})
        # the look at the task itself, right after the write, is not what is asked here
        async def no(*_a, **_k):
            return False
        monkeypatch.setattr(gw, "_resp_deleted_meanwhile", no)
        _outlasts(monkeypatch, task, then)
        rec = await gw._resp_end_if_live(task, gw._resp_stopped)
        raw = await gw._blob_get(f"responses/{task}.json", kb=gw.RESP_BLOB_KB)
        row = await gw.BACKING.graph.get(task, "HarnessResponse")
        if not kept:
            assert rec is None and raw is None and row is None
            return
        assert rec["status"] == "cancelled" and json.loads(raw)["_input"] == WORDS
        assert (row["status"], row["org"], row["session_id"], row["store"], row["created_at"]) == ("cancelled", ORG, sid, "1", "1")
        await _turn_ends(task, "completed")
        assert _whole(await _stored(task), "completed") and await _index(task) == "completed"
    asyncio.run(go())
    assert gw._turns_reads.counts["stop_entry_missing"] == before + kept
    assert (f"nothing says it was removed resp={task}" in capsys.readouterr().out) == kept


def _record_unread(monkeypatch, rid: str) -> None:
    """The store can't answer a read of this record; it takes a write."""
    soft, strict = gw.BACKING.blob.get, gw.BACKING.blob.get_or_raise

    async def get(kb, file_id, *a):
        return None if file_id == f"responses/{rid}.json" else await soft(kb, file_id, *a)

    async def get_or_raise(kb, file_id, *a):
        if file_id == f"responses/{rid}.json":
            raise gw.backing.BlobUnavailable("down")
        return await strict(kb, file_id, *a)
    monkeypatch.setattr(gw.BACKING.blob, "get", get)
    monkeypatch.setattr(gw.BACKING.blob, "get_or_raise", get_or_raise)


def test_a_turn_ending_on_a_deleted_response_it_cannot_read_leaves_it_deleted(monkeypatch, capsys, task):
    async def go():
        await _delete_response(gw, task)
        before = await _stored(task)
        with monkeypatch.context() as m:
            _record_unread(m, task)
            await _turn_ends(task, "completed")
        await _gone(task, "response", gw)
        assert await _stored(task) == before
    asyncio.run(go())
    assert f"its record unread resp={task}" in capsys.readouterr().out


@pytest.mark.parametrize("both", [True, False])
def test_a_turn_ending_with_its_record_unread_is_written(monkeypatch, capsys, task, both):
    """Its index entry says it still runs; or that can't be read either, which is counted and said."""
    before = gw._turns_reads.counts["end_unchecked"]
    name = "get"
    real = getattr(gw.BACKING.graph, name)

    async def down(vid, *a, **k):
        if vid == task:
            raise RuntimeError("down")
        return await real(vid, *a, **k)

    async def go():
        with monkeypatch.context() as m:
            _record_unread(m, task)
            if both:
                m.setattr(gw.BACKING.graph, name, down)
            await _turn_ends(task, "completed")
        assert _whole(await _stored(task), "completed") and await _index(task) == "completed"
    asyncio.run(go())
    assert gw._turns_reads.counts["end_unchecked"] == before + both
    assert (f"index entry read resp={task}: RuntimeError" in capsys.readouterr().out) == both


# ── a holder that doesn't let go ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("shared", [True, False])
@pytest.mark.parametrize("who", ["stop", "end", *GOES])
def test_one_that_never_lets_go_in_this_process_holds_no_one_up_for_good(monkeypatch, capsys, task, who, shared):
    if not shared:
        monkeypatch.setattr(control_store, "enabled", lambda: False)

    async def go():
        held, let_go = asyncio.Event(), asyncio.Event()

        async def holder():
            async with gw._resp_held(task, 15) as h:
                assert h.alone()
                held.set()
                await let_go.wait()
        keeps = asyncio.create_task(holder())
        await held.wait()
        with monkeypatch.context() as m:
            m.setattr(gw, "_RESP_STOP_WAIT_S", 0.3)
            m.setattr(gw, "_RESP_LOCK_S", 0.3)
            at = time.monotonic()
            if who == "stop":
                assert await asyncio.wait_for(gw._resp_end_if_live(task, gw._resp_stopped), 5) is None
                assert (await _stored(task))["status"] == "running"
            elif who == "end":
                await asyncio.wait_for(_turn_ends(task, "completed"), 5)
                assert _whole(await _stored(task), "completed") and await _index(task) == "completed"
            else:
                await asyncio.wait_for(GOES[who](gw, task), 5)
                await _gone(task, who, gw)
            assert time.monotonic() - at < 2 and not keeps.done()
        async with gw._resp_held(task, 0.1) as h:
            assert not h.alone()                                  # still the holder's: no one let it go for it
        let_go.set()
        await keeps
        assert not gw._RESP_HELD
        async with gw._resp_held(task, 1) as h:
            assert h.alone()
    asyncio.run(go())
    assert (f"not written resp={task}: busy" in capsys.readouterr().out) == (who == "stop")


@pytest.mark.parametrize("how", list(GOES))
def test_a_delete_is_not_held_up_for_good(monkeypatch, task, how):
    async def go():
        monkeypatch.setattr(gw, "_RESP_LOCK_S", 0.3)
        assert await control_store.try_lock(gw._resp_lock_name(task), 15)
        await GOES[how](gw, task)
        await _gone(task, how, gw)
        await control_store.unlock(gw._resp_lock_name(task))
    asyncio.run(go())


def test_a_response_deleted_while_it_runs_keeps_its_end_for_a_restore(task):
    async def go():
        await _delete_response(gw, task)
        await _turn_ends(task, "completed")
        await _gone(task, "response", gw)
        assert (await _stored(task))["output"] == OUTPUT
        await gw.retention_restore(gw.RetentionRestoreBody(kind="responses", id=task))
        assert _whole(await gw._resp_get(task), "completed")
    asyncio.run(go())


def test_a_delete_keeps_the_end_that_landed_since_it_read(monkeypatch, task):
    """The turn ended between the delete's read and its write: what is kept for a restore is the end."""
    async def go():
        async def read(rid, **_k):
            was = _record(rid, _input=WORDS)
            await _turn_ends(rid, "completed")
            return was
        with monkeypatch.context() as m:
            m.setattr(gw, "_resp_get", read)
            await _delete_response(gw, task)
        await _gone(task, "response", gw)
        assert (await _stored(task))["output"] == OUTPUT
    asyncio.run(go())


async def _restore(rid: str) -> int:
    """Its restore's answer: 200, or the refusal's status."""
    from fastapi import HTTPException
    try:
        out = await gw.retention_restore(gw.RetentionRestoreBody(kind="responses", id=rid))
    except HTTPException as e:
        assert e.detail["message"]
        return e.status_code
    assert out == {"kind": "responses", "id": rid, "restored": True}
    return 200


@pytest.mark.parametrize("how", ["task", "erasure"])
def test_a_removal_that_comes_while_a_response_is_restored_has_the_last_word(monkeypatch, task, replica, how):
    async def go():
        going = []
        await _delete_response(gw, task)

        async def write(real, kb, file_id, data):
            going.append(asyncio.create_task(GOES[how](replica, task)))
            await asyncio.sleep(0.3)                              # all the time the removal needs, were it let through
            return await real(kb, file_id, data)
        _at_the_store(monkeypatch, task, "put", write)
        assert await _restore(task) == 200 and going
        await asyncio.gather(*going)
        await _gone(task, how, gw, replica)
    asyncio.run(go())


@pytest.mark.parametrize("how", ["task", "erasure"])
def test_a_restore_after_a_removal_brings_nothing_back(task, how):
    async def go():
        await _delete_response(gw, task)
        await GOES[how](gw, task)
        assert await _restore(task) == 410
        await _gone(task, how, gw)
    asyncio.run(go())


def test_a_restore_of_a_deleted_task_s_response_not_removed_yet_brings_nothing_back(task):
    """The task's delete has marked it and not come to this response: its record still has its content."""
    async def go():
        await _delete_response(gw, task)
        await gw.BACKING.graph.upsert("HarnessSession", "hsess" + task[5:], {"status": "deleted"})
        before = await _stored(task)
        assert await _restore(task) == 410
        assert await _stored(task) == before and await _index(task) == "deleted"
    asyncio.run(go())


def test_a_restore_waits_for_the_turn_s_end_and_keeps_it(monkeypatch, task):
    async def go():
        going = []
        await _delete_response(gw, task)

        async def write(real, kb, file_id, data):
            going.append(asyncio.create_task(_restore(task)))
            await asyncio.sleep(0.3)
            return await real(kb, file_id, data)
        _at_the_store(monkeypatch, task, "put", write)
        await _turn_ends(task, "completed")
        assert [await x for x in going] == [200]
        assert _whole(await gw._resp_get(task), "completed")
    asyncio.run(go())


def test_a_restore_that_cannot_have_the_record_says_so_and_changes_nothing(monkeypatch, task):
    async def go():
        await _delete_response(gw, task)
        before = await _stored(task)
        monkeypatch.setattr(gw, "_RESP_STOP_WAIT_S", 0.2)
        assert await control_store.try_lock(gw._resp_lock_name(task), 15)
        assert await _restore(task) == 503
        assert await _stored(task) == before and await _index(task) == "deleted"
        await control_store.unlock(gw._resp_lock_name(task))
        assert await _restore(task) == 200
    asyncio.run(go())


def test_a_restore_that_cannot_read_the_record_changes_nothing(monkeypatch, task):
    async def go():
        await _delete_response(gw, task)
        before = await _stored(task)
        with monkeypatch.context() as m:
            _record_unread(m, task)
            assert await _restore(task) == 503
        assert await _stored(task) == before and await _index(task) == "deleted"
    asyncio.run(go())


# ── what is said ───────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("why", ["busy", "store", "unread", "refused"])
def test_a_stop_that_writes_nothing_is_counted_and_said(monkeypatch, capsys, task, why):
    async def no(*_a):
        return False

    async def down(*_a):
        raise gw.backing.BlobUnavailable("down")
    monkeypatch.setattr(gw, "_RESP_STOP_WAIT_S", 0.1)
    if why == "busy":
        monkeypatch.setattr(control_store, "try_lock", no)
    elif why == "store":
        monkeypatch.setattr(control_store, "try_lock", down)
    elif why == "unread":
        monkeypatch.setattr(gw.BACKING.blob, "get_or_raise", down)
    else:
        monkeypatch.setattr(gw.BACKING.blob, "put", no)
    before = gw._turns_reads.counts["stop_not_written"]
    asyncio.run(_stop(task))
    assert gw._turns_reads.counts["stop_not_written"] == before + 1
    assert f"[turns] a stop's record not written resp={task}: {why}\n" in capsys.readouterr().out


def test_a_stop_that_writes_says_nothing(capsys, task):
    before = gw._turns_reads.counts["stop_not_written"]
    asyncio.run(_stop(task))
    asyncio.run(_stop(task))                                      # and one of a turn already ended
    out = capsys.readouterr().out
    assert gw._turns_reads.counts["stop_not_written"] == before and "a stop's" not in out


# ── a question that waits for the person ───────────────────────────────────────────────────────────
# Its turn has ended (`incomplete`, for input): the record holds the question and is written once more when it is answered.

QUESTION = {"id": "inreq_1", "kind": "choice", "prompt": "Which one?", "option_ids": ["a", "b"], "state": "pending"}


async def _asks(rid: str) -> None:
    """The turn ends with a question to the person."""
    sid = "hsess" + rid[5:]
    await gw._resp_put(rid, {**_end(rid, "incomplete"), "_input": WORDS, "_pending_input": dict(QUESTION)}, ORG, sid, None,
                       "incomplete", 1.0, True)


async def _answer(rid: str, m=gw) -> int:
    """The answer as a request brings it, on the record as it is read then: 200, or the refusal's status."""
    from fastapi import HTTPException
    try:
        rec = await m._resp_get(rid)
        await m._input_response_accept(ORG, rid, rec, {"type": "input_response", "input_request_id": QUESTION["id"], "answer": "a"})
    except HTTPException as e:
        return e.status_code
    return 200


def _state(rec: dict | None) -> str:
    """What the question's record says of it, once the rest of the turn's end is seen to be all there."""
    assert _whole(rec, "incomplete"), rec
    return rec["_pending_input"]["state"]


@pytest.fixture
def claims(monkeypatch):
    """The control store's claim of a question, once across replicas."""
    states: dict[str, str] = {}

    async def claim(_org, rid, _id, state, _ttl):
        if state != "pending" and states.get(rid, "pending") != "pending":
            return False
        states[rid] = state
        return True
    monkeypatch.setattr(control_store, "resp_claim_input", claim)
    return states


@pytest.mark.parametrize("way", list(WAYS))
def test_a_stop_on_a_waiting_question_leaves_it_to_be_answered(monkeypatch, task, claims, way):
    async def go():
        await _asks(task)
        gw._resp_cache_forget(task)
        before = await _stored(task)
        with monkeypatch.context() as m:
            _read_while_it_ran(m, task)
            await WAYS[way](task)
        assert await _stored(task) == before and await _index(task) == "incomplete"
        assert await _answer(task) == 200
        assert _state(await _stored(task)) == "answered" and await _answer(task) == 409
    asyncio.run(go())


@pytest.mark.parametrize("where", ["here", "on another replica"])
@pytest.mark.parametrize("way", list(WAYS))
def test_an_answer_that_comes_while_a_stop_writes_is_taken_once_the_question_is_kept(monkeypatch, task, replica, claims, way, where):
    """The question was asked as the stop came: the stop's write is under way, the turn's end with the question waits for it."""
    m = gw if where == "here" else replica

    async def go():
        ended = []

        async def write(real, kb, file_id, data):
            ended.append(asyncio.create_task(_asks(task)))
            await asyncio.sleep(0.2)
            assert await _answer(task, m) == 409 and not claims   # not kept yet: refused, and nothing is used up
            return await real(kb, file_id, data)
        _at_the_store(monkeypatch, task, "put", write)
        await WAYS[way](task)
        assert ended
        await asyncio.gather(*ended)
        assert _state(await _stored(task)) == "pending"
        assert await _answer(task, m) == 200
        assert _state(await _stored(task)) == "answered" and _state(await gw._resp_get(task)) == "answered"
    asyncio.run(go())


@pytest.mark.parametrize("way", list(WAYS))
def test_a_stop_that_comes_while_an_answer_is_written_changes_nothing(monkeypatch, task, claims, way):
    async def go():
        await _asks(task)

        async def write(real, kb, file_id, data):
            going = asyncio.create_task(WAYS[way](task))
            await asyncio.sleep(0.2)
            out = await real(kb, file_id, data)
            stopping.append(going)
            return out
        stopping: list = []
        _at_the_store(monkeypatch, task, "put", write)
        assert await _answer(task) == 200
        await asyncio.gather(*stopping)
        assert stopping and _state(await _stored(task)) == "answered" and await _index(task) == "incomplete"
    asyncio.run(go())


@pytest.mark.parametrize("how", list(GOES))
def test_a_question_whose_response_is_deleted_takes_no_answer(task, replica, claims, how):
    async def go():
        await _asks(task)
        await GOES[how](replica, task)
        assert await _answer(task) == 409 and not claims
        await _gone(task, how, gw, replica)
    asyncio.run(go())


@pytest.mark.parametrize("where", ["here", "on another replica"])
@pytest.mark.parametrize("state", ["answered", "voided", "pending"])
@pytest.mark.parametrize("how", list(GOES))
def test_a_delete_that_comes_while_a_question_is_settled_stands(monkeypatch, task, replica, claims, how, state, where):
    """`pending`: an answer given back, its turn never ran."""
    async def go():
        m, going = gw if where == "here" else replica, []
        await _asks(task)
        rec = await gw._resp_get(task)

        async def write(real, kb, file_id, data):
            going.append(asyncio.create_task(GOES[how](m, task)))
            await asyncio.sleep(0.3)                              # all the time the delete needs, were it let through
            return await real(kb, file_id, data)
        _at_the_store(monkeypatch, task, "put", write)
        # an answer is told of a delete that has marked its task by then
        told = None if state == "answered" and how == "task" else True
        assert await gw._input_request_settle(ORG, task, rec, state, claim=state == "answered") is told
        assert going
        await asyncio.gather(*going)
        await _gone(task, how, gw, replica)
    asyncio.run(go())


@pytest.mark.parametrize("state", ["pending", "voided"])
@pytest.mark.parametrize("how", list(GOES))
def test_a_question_settled_after_its_response_was_deleted_brings_nothing_back(task, claims, how, state):
    """An answer given back when its turn never ran, or a question passed over, long after the record was read."""
    async def go():
        await _asks(task)
        rec = await gw._resp_get(task)
        await GOES[how](gw, task)
        left = await gw._blob_get(f"responses/{task}.json", kb=gw.RESP_BLOB_KB)
        assert await gw._input_request_settle(ORG, task, rec, state)
        assert await gw._blob_get(f"responses/{task}.json", kb=gw.RESP_BLOB_KB) == left
        await _gone(task, how, gw)
    asyncio.run(go())


# (not the 30 days' removal: it takes only what was deleted long before, which a settle leaves alone from its first look)
@pytest.mark.parametrize("how", ["response", "task"])
def test_a_delete_under_a_settle_s_write_that_outlasted_its_hold_stands(monkeypatch, task, replica, claims, how):
    """The store kept the settle's write longer than a record is ever held: the delete went ahead, the write landed after."""
    async def go():
        await _asks(task)
        rec = await gw._resp_get(task)

        async def then():
            await GOES[how](replica, task)
        monkeypatch.setattr(replica, "_RESP_LOCK_S", 1)
        _outlasts(monkeypatch, task, then)
        assert await gw._input_request_settle(ORG, task, rec, "voided")
        await _gone(task, how, gw, replica)
    asyncio.run(go())


@pytest.mark.parametrize("gone", [False, True])
def test_a_settle_that_cannot_read_the_record_still_writes_it_and_brings_back_no_removed_one(monkeypatch, task, claims, gone):
    async def go():
        await _asks(task)
        rec = await gw._resp_get(task)
        if gone:
            await _delete_task(gw, task)
        with monkeypatch.context() as m:
            _record_unread(m, task)
            assert await gw._input_request_settle(ORG, task, rec, "answered", claim=True) is (None if gone else True)
        if gone:
            await _gone(task, "task", gw)
        else:
            assert _state(await _stored(task)) == "answered" and await _index(task) == "incomplete"
    asyncio.run(go())


def test_a_settle_changes_only_the_question_in_what_is_stored_now(task, claims):
    async def go():
        await _asks(task)
        rec = dict(await gw._resp_get(task))
        await gw._resp_write(task, {**await _stored(task), "_branch_point": "later"})
        assert await gw._input_request_settle(ORG, task, rec, "voided")
        now = await _stored(task)
        assert _state(now) == "voided" and now["_branch_point"] == "later"
    asyncio.run(go())


def test_a_settle_of_a_question_with_no_index_entry_keeps_it_when_nothing_says_it_was_removed(monkeypatch, task, claims):
    """The entry's write had failed, and the settle's own outlasted its hold: the record stays, its entry is written."""
    async def go():
        await _asks(task)
        rec = await gw._resp_get(task)

        async def then():
            await gw.BACKING.graph.delete(task, "HarnessResponse")
        _outlasts(monkeypatch, task, then)
        assert await gw._input_request_settle(ORG, task, rec, "voided")
        assert _state(await _stored(task)) == "voided" and await _index(task) == "incomplete"
    asyncio.run(go())
