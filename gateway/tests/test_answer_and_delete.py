"""An answer to a question whose response is deleted while the answer is taken, through the request itself: it is refused
as the same request is once the delete is done, no turn starts, nothing is charged or held, and nothing of it is written.
"""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest
import test_input_requests as asked
from test_input_requests import api  # noqa: F401  (a fixture)

import app as gw
import control_store

ORG = asked.ORG


async def _response(first: dict) -> None:
    """DELETE /v1/responses/{id}."""
    from starlette.requests import Request
    await gw.delete_response(first["id"], Request({"type": "http", "method": "DELETE", "path": "/", "query_string": b"",
                                                   "headers": [], "client": ("127.0.0.1", 1)}))


async def _task(first: dict) -> None:
    """As the task's delete goes: marked first, then what it left removed."""
    sid = first["metadata"]["session_id"]
    await gw.BACKING.graph.upsert("HarnessSession", sid, {"status": "deleted"})
    await gw._session_purge(sid, await gw._vertex_get(sid))


GOES = {"response": _response, "task": _task}


@pytest.fixture
def seen(api, monkeypatch):  # noqa: F811
    """A question asked, and all an answer may do: turns run, usage reported, sessions admitted and given back, claims."""
    s = SimpleNamespace(turns=asked._FakeRunner(), usage=[], claims={}, keys=set())
    monkeypatch.setattr(gw, "_resp_execute", s.turns)
    s.hid = asked._harness(api)
    s.first = api.post("/v1/responses", json={"input": "ask me which language", "metadata": {"harness_id": s.hid}}).json()
    assert s.first["status"] == "incomplete" and len(s.turns.calls) == 1
    # the turn's own end, which the stand-in for the runner leaves out
    asyncio.run(gw.BACKING.graph.upsert("HarnessSession", s.first["metadata"]["session_id"],
                                        {"status": "incomplete", "turn_status": "incomplete"}))

    async def claim(_org, rid, _id, state, _ttl):
        if state != "pending" and s.claims.get(rid, "pending") != "pending":
            return False
        s.claims[rid] = state
        return True

    async def lock(_name, _ttl):
        return True

    async def nothing(*_a, **_k):
        return None

    async def reserve(_org, sha, *_a):
        s.keys.add(sha)

    async def unreserve(_org, sha, _rid):
        s.keys.discard(sha)

    for name, f in (("resp_claim_input", claim), ("try_lock", lock), ("unlock", nothing), ("idem_reserve", reserve), ("idem_release", unreserve), ("idem_get", nothing)):
        monkeypatch.setattr(control_store, name, f, raising=False)
    monkeypatch.setattr(control_store, "enabled", lambda: True)
    monkeypatch.setattr(gw, "_report_usage", lambda *a, **k: s.usage.append(a))
    yield s


def _answer(api, s, key: str):  # noqa: F811
    r = api.post("/v1/responses", headers={"Idempotency-Key": key} if key else {}, json={
        "input": [{"type": "input_response", "input_request_id": s.first["output"][-1]["id"], "answer": "zh"}],
        "metadata": {"harness_id": s.hid}, "previous_response_id": s.first["id"]})
    return r.status_code, r.json().get("error")


async def _kept(first: dict) -> tuple:
    sid, rid = first["metadata"]["session_id"], first["id"]
    rows = await gw.BACKING.graph.get(sid), await gw.BACKING.graph.get(rid, "HarnessResponse")
    return await gw._blob_get(f"responses/{rid}.json", kb=gw.RESP_BLOB_KB), *(
        {k: v for k, v in (r or {}).items() if k != "deleted_at"} for r in rows)


def _refused(api, s, how: str, once) -> None:  # noqa: F811
    """The answer during which `once` had a delete land: refused in the words the next one gets, and nothing else."""
    put, made = gw.BACKING.blob.put, []

    async def watch(kb, file_id, data):
        if file_id.startswith("responses/") and s.first["id"] not in file_id:
            made.append(file_id)
        return await put(kb, file_id, data)
    gw.BACKING.blob.put = watch
    try:
        got = _answer(api, s, "one")
        assert once, "no delete landed"
        kept = asyncio.run(_kept(s.first))
        after = _answer(api, s, "two")
    finally:
        gw.BACKING.blob.put = put
    assert got[0] == 404 and got[1]["code"] == "session_not_found", got
    assert got == after
    assert len(s.turns.calls) == 1 and not made and not s.usage and not s.keys
    assert s.claims.get(s.first["id"], "pending") == "pending"
    assert kept == asyncio.run(_kept(s.first))
    body, session, _row = kept
    if how == "response":
        rec = json.loads(body)
        assert rec["_deleted"] is True and session["status"] != "running"
        assert rec["_pending_input"]["state"] == "pending"     # restored, it still asks
    else:
        assert b"Which language" not in (body or b"") and session.get("status", "deleted") == "deleted"


@pytest.mark.parametrize("how", list(GOES))
def test_a_delete_before_the_answer_s_look(api, seen, monkeypatch, how):  # noqa: F811
    """The answer is checked, then the delete runs whole, then the question is taken."""
    real, once = gw._input_request_settle, []

    async def settle(*a, **k):
        if not once:
            once.append(1)
            await GOES[how](seen.first)
        return await real(*a, **k)
    monkeypatch.setattr(gw, "_input_request_settle", settle)
    _refused(api, seen, how, once)
    assert not seen.claims                       # looked at before it is claimed


def _at_the_write(monkeypatch, s, then, late: bool) -> list:
    """`then` happens as the answer's write of the question is under way; late: the write outlasts its hold."""
    real, once = gw.BACKING.blob.put, []

    async def put(kb, file_id, data):
        if file_id == f"responses/{s.first['id']}.json" and not once:
            once.append(1)
            await then()
            if late:
                await asyncio.sleep(1.1)
        return await real(kb, file_id, data)
    monkeypatch.setattr(gw.BACKING.blob, "put", put)
    if late:
        monkeypatch.setattr(gw, "_RESP_LOCK_S", 1)
    return once


def test_a_task_s_delete_that_waits_for_the_answer_s_write(api, seen, monkeypatch):  # noqa: F811
    """The delete has marked its task and waits for the record the answer writes."""
    going = []

    async def then():
        going.append(asyncio.ensure_future(_task(seen.first)))
        await asyncio.sleep(0.3)
    once = _at_the_write(monkeypatch, seen, then, False)
    real = gw._input_request_settle

    async def settle(*a, **k):
        try:
            return await real(*a, **k)
        finally:
            for t in going:
                await t
    monkeypatch.setattr(gw, "_input_request_settle", settle)
    _refused(api, seen, "task", once)


@pytest.mark.parametrize("how", list(GOES))
def test_a_delete_under_an_answer_s_write_that_outlasted_its_hold(api, seen, monkeypatch, how):  # noqa: F811
    async def then():
        await GOES[how](seen.first)
    once = _at_the_write(monkeypatch, seen, then, True)
    _refused(api, seen, how, once)


def _unread_once(monkeypatch, s) -> None:
    """The store can't answer the next strict read of the question's record."""
    real, once = gw.BACKING.blob.get_or_raise, []

    async def get(kb, file_id, *a):
        if file_id == f"responses/{s.first['id']}.json" and not once:
            once.append(1)
            raise gw.backing.BlobUnavailable("down")
        return await real(kb, file_id, *a)
    monkeypatch.setattr(gw.BACKING.blob, "get_or_raise", get)


@pytest.mark.parametrize("how", list(GOES))
def test_a_delete_before_a_look_that_cannot_read(api, seen, monkeypatch, how):  # noqa: F811
    """The question is written unlooked at, and what was deleted is found right after."""
    real, once = gw._input_request_settle, []

    async def settle(*a, **k):
        if not once:
            once.append(1)
            await GOES[how](seen.first)
            _unread_once(monkeypatch, seen)
        return await real(*a, **k)
    monkeypatch.setattr(gw, "_input_request_settle", settle)
    _refused(api, seen, how, once)


def test_a_record_gone_with_its_entry_and_not_written_takes_no_answer(seen, monkeypatch):
    """Nothing says it was removed, and nothing of it is there."""
    async def go():
        rid = seen.first["id"]
        rec = await gw._resp_get(rid)
        await gw._blob_delete(f"responses/{rid}.json", kb=gw.RESP_BLOB_KB)
        await gw.BACKING.graph.delete(rid, "HarnessResponse")
        _unread_once(monkeypatch, seen)

        async def refused(*_a):
            return False
        monkeypatch.setattr(gw.BACKING.blob, "put", refused)
        assert await gw._input_request_settle(ORG, rid, rec, "answered", claim=True) is None
        assert seen.claims[rid] == "pending"
    asyncio.run(go())


def test_a_question_given_back_brings_nothing_back_that_was_removed_under_it(seen, monkeypatch):
    async def go():
        rid = seen.first["id"]
        pend = (await gw._resp_get(rid))["_pending_input"]
        assert await gw._resp_write(rid, {**await gw._resp_get(rid), "_pending_input": {**pend, "state": "answered"}})
        once = _at_the_write(monkeypatch, seen, lambda: _task(seen.first), True)
        await gw._input_claim_back(ORG, rid, pend)
        body = await gw._blob_get(f"responses/{rid}.json", kb=gw.RESP_BLOB_KB)
        assert once and b"Which language" not in (body or b"")
    asyncio.run(go())


def test_a_response_restored_after_the_refusal_takes_its_answer(api, seen, monkeypatch):  # noqa: F811
    async def then():
        await _response(seen.first)
    late = _at_the_write(monkeypatch, seen, then, True)
    assert _answer(api, seen, "one")[0] == 404 and late

    async def restore():
        await gw.retention_restore(gw.RetentionRestoreBody(kind="responses", id=seen.first["id"]))
    asyncio.run(restore())
    assert _answer(api, seen, "two") == (200, None) and len(seen.turns.calls) == 2


def test_a_claim_that_cannot_be_decided_says_so_at_once_and_lets_the_record_go(api, seen, monkeypatch):  # noqa: F811
    """The record is held while the question is claimed: a store in trouble is told within the second, never after a
    wait for the hold the same request has."""
    real, asked_for = control_store.resp_claim_input, []

    async def down(_org, _rid, _id, state, _ttl):
        asked_for.append(state)
        raise RuntimeError("down")
    monkeypatch.setattr(control_store, "resp_claim_input", down)
    t = time.monotonic()
    status, _err = _answer(api, seen, "one")
    took = time.monotonic() - t
    assert status == 503 and took < 1, took
    assert asked_for == ["answered"] and not gw._RESP_HELD
    assert len(seen.turns.calls) == 1 and not seen.usage and not seen.keys
    monkeypatch.setattr(control_store, "resp_claim_input", real)
    assert _answer(api, seen, "one") == (200, None)


@pytest.mark.parametrize("shared", [True, False])
def test_a_response_deleted_after_its_answer_was_taken_still_asks_once_restored(api, seen, monkeypatch, shared):  # noqa: F811
    """The answer is taken, the response is deleted, and then the turn doesn't start: the question is given back in what
    the delete left, so that the response, restored, takes its answer. shared: with a control store, or without."""
    monkeypatch.setattr(control_store, "enabled", lambda: shared)
    rid, sid = seen.first["id"], seen.first["metadata"]["session_id"]
    stamp, make, once = gw._vertex_upsert, gw._RespTranslator, []

    async def stamping(at, props, *a, **k):
        if props.get("running_response_id") and not once:
            once.append(json.loads(await gw._blob_get(f"responses/{rid}.json", kb=gw.RESP_BLOB_KB))["_pending_input"]["state"])
            await _response(seen.first)
        return await stamp(at, props, *a, **k)

    def making(*_a, **_k):
        raise gw.uhp_error(503, "server_error", "not now")
    monkeypatch.setattr(gw, "_vertex_upsert", stamping)
    monkeypatch.setattr(gw, "_RespTranslator", making)
    assert _answer(api, seen, "one" if shared else "")[0] == 503 and once == ["answered"]
    monkeypatch.setattr(gw, "_RespTranslator", make)
    kept = json.loads(asyncio.run(_kept(seen.first))[0])
    assert kept["_deleted"] is True and kept["_pending_input"]["state"] == "pending"
    assert len(seen.turns.calls) == 1 and seen.claims.get(rid, "pending") == "pending"

    async def restore():
        await gw.retention_restore(gw.RetentionRestoreBody(kind="responses", id=rid))
        await stamp(sid, {"status": "incomplete", "turn_status": "incomplete", "running_response_id": ""})
    asyncio.run(restore())
    assert _answer(api, seen, "two" if shared else "") == (200, None) and len(seen.turns.calls) == 2


def test_an_answer_with_no_delete_runs_its_turn(api, seen):  # noqa: F811
    assert _answer(api, seen, "one") == (200, None)
    assert len(seen.turns.calls) == 2 and seen.claims[seen.first["id"]] == "answered"
    assert seen.keys                             # what a refused one gives back


@pytest.mark.parametrize("state", ["voided", "expired", "pending"])
@pytest.mark.parametrize("how", list(GOES))
def test_any_other_settle_of_a_deleted_response_goes_on(seen, how, state):
    async def go():
        rec = await gw._resp_get(seen.first["id"])
        await GOES[how](seen.first)
        assert await gw._input_request_settle(ORG, seen.first["id"], rec, state) is True
    asyncio.run(go())


# ── the answer's Idempotency-Key ─────────────────────────────────────────────────────────────────

@pytest.fixture
def held(seen, monkeypatch):
    """The keys as the control store holds them: key -> the response it was reserved for, and its request."""
    kept: dict = {}

    async def reserve(_org, sha, resp_id, req_hash, _ttl):
        if sha in kept:
            return kept[sha]
        kept[sha] = {"resp_id": resp_id, "req_hash": req_hash}
        return None

    async def get(_org, sha):
        return kept.get(sha)

    async def release(_org, sha, resp_id):
        if (kept.get(sha) or {}).get("resp_id") == resp_id:
            del kept[sha]
    for name, f in (("idem_reserve", reserve), ("idem_get", get), ("idem_release", release)):
        monkeypatch.setattr(control_store, name, f)
    return kept


def _asks(s) -> bool:
    rid = s.first["id"]
    stored = json.loads(asyncio.run(_kept(s.first))[0])["_pending_input"]["state"]
    return stored == "pending" and s.claims.get(rid, "pending") == "pending"


@pytest.mark.parametrize("landed", [True, False])
def test_an_answer_whose_key_cannot_be_kept_can_be_sent_again(api, seen, held, monkeypatch, landed):  # noqa: F811
    """landed: the key was kept, and only the store's word of it was lost."""
    real = control_store.idem_reserve

    async def down(*a):
        if landed:
            await real(*a)
        raise RuntimeError("down")
    monkeypatch.setattr(control_store, "idem_reserve", down)
    assert _answer(api, seen, "one")[0] == 503
    assert _asks(seen) and not seen.claims and not held and len(seen.turns.calls) == 1
    monkeypatch.setattr(control_store, "idem_reserve", real)
    assert _answer(api, seen, "one") == (200, None) and len(seen.turns.calls) == 2


@pytest.mark.parametrize("late", [True, False])
@pytest.mark.parametrize("sends", ["the answer", "something else"])
def test_a_key_of_another_request_leaves_the_question_asking(api, seen, held, monkeypatch, sends, late):  # noqa: F811
    """late: the other request takes the key after this one looked."""
    held[gw._idem_sha("one")] = {"resp_id": "resp_other", "req_hash": "another"}
    if late:
        async def nothing(*_a):
            return None
        monkeypatch.setattr(control_store, "idem_get", nothing)
    if sends == "the answer":
        assert _answer(api, seen, "one")[0] == 409
    else:
        assert api.post("/v1/responses", headers={"Idempotency-Key": "one"}, json={
            "input": "never mind", "metadata": {"harness_id": seen.hid},
            "previous_response_id": seen.first["id"]}).status_code == 409
    assert _asks(seen) and not seen.claims and len(seen.turns.calls) == 1
    assert held[gw._idem_sha("one")]["resp_id"] == "resp_other"
    assert _answer(api, seen, "two") == (200, None) and len(seen.turns.calls) == 2


@pytest.mark.parametrize("late", [True, False])
def test_the_same_answer_with_the_same_key_is_told_the_first_one_s_result(api, seen, held, monkeypatch, late):  # noqa: F811
    """late: it looked before the first took the key, and is still told that one's result."""
    def send():
        return api.post("/v1/responses", headers={"Idempotency-Key": "one"}, json={
            "input": [{"type": "input_response", "input_request_id": seen.first["output"][-1]["id"], "answer": "zh"}],
            "metadata": {"harness_id": seen.hid}, "previous_response_id": seen.first["id"]})
    first = send()
    if late:
        async def nothing(*_a):
            return None
        monkeypatch.setattr(control_store, "idem_get", nothing)
    again = send()
    assert first.status_code == again.status_code == 200 and first.json()["id"] == again.json()["id"]
    assert again.json()["status"] == "completed" and len(seen.turns.calls) == 2


def test_an_answer_refused_after_its_key_was_kept_gives_the_key_back(api, seen, held, monkeypatch):  # noqa: F811
    """Before the question is claimed, and after it: then the question is given back with the key."""
    real, once = gw._answer_prompt, []

    def broke(*_a, **_k):
        once.append(dict(held))
        raise gw.uhp_error(503, "server_error", "not now")
    monkeypatch.setattr(gw, "_answer_prompt", broke)
    assert _answer(api, seen, "one")[0] == 503
    assert once[0] and not held and _asks(seen) and seen.claims and len(seen.turns.calls) == 1
    monkeypatch.setattr(gw, "_answer_prompt", real)
    asked_id, seen.first["output"][-1]["id"] = seen.first["output"][-1]["id"], "inreq_other"
    assert _answer(api, seen, "one")[0] == 409 and not held
    seen.first["output"][-1]["id"] = asked_id
    assert _answer(api, seen, "one") == (200, None) and len(seen.turns.calls) == 2


@pytest.mark.parametrize("claim", ["cannot be decided", "is another's"])
def test_an_answer_whose_claim_fails_gives_its_key_back(api, seen, held, monkeypatch, claim):  # noqa: F811
    """The key is kept, then the question can't be claimed: the same key is a new request again, never the replay of a
    turn that did not run."""
    real, kept = control_store.resp_claim_input, []

    async def fails(*_a):
        kept.append(dict(held))
        if claim == "cannot be decided":
            raise RuntimeError("down")
        return False
    monkeypatch.setattr(control_store, "resp_claim_input", fails)
    status, _err = _answer(api, seen, "one")
    assert status == (503 if claim == "cannot be decided" else 409)
    assert kept[0] and not held and _asks(seen) and len(seen.turns.calls) == 1
    monkeypatch.setattr(control_store, "resp_claim_input", real)
    assert _answer(api, seen, "one") == (200, None) and len(seen.turns.calls) == 2


def test_a_typed_turn_beside_a_live_call_gives_its_key_back(api, seen, held, monkeypatch):  # noqa: F811
    """Refused while the call lives, and the same request again once it has ended is a new one."""
    asyncio.run(gw.BACKING.graph.upsert("Harness", seen.hid, {"base": gw.realtime_plane.KIND}))
    real, kept, live = gw._realtime_typed_turn, [], []

    async def call(_v):
        kept.append(dict(held))
        return True

    async def typed(sid, prompt):
        await gw.BACKING.graph.upsert("HarnessSession", sid, {"rt_call": "rtc_1"})
        live.append(sid)
        return await real(sid, prompt)
    monkeypatch.setattr(gw.REALTIME, "live_call", call)
    monkeypatch.setattr(gw, "_realtime_typed_turn", typed)

    def send():
        return api.post("/v1/responses", headers={"Idempotency-Key": "typed"}, json={
            "input": "and the second one?", "metadata": {"harness_id": seen.hid}})
    r = send()
    assert r.status_code == 409 and r.json()["error"]["code"] == "session_busy", r.text
    assert live and kept[0] and not held and len(seen.turns.calls) == 1

    async def ended(_v):
        return False
    monkeypatch.setattr(gw.REALTIME, "live_call", ended)
    assert send().status_code == 200 and len(seen.turns.calls) == 2 and held
