"""An answer to a question whose response is deleted while the answer is taken, through the request itself: it is refused
as the same request is once the delete is done, no turn starts, nothing is charged or held, and nothing of it is written.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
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
    await gw._session_purge(sid, await gw._vertex_get(sid), marks=True)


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


def test_without_a_control_store_an_answer_is_not_taken(api, seen, monkeypatch):  # noqa: F811
    """No session can be held without one, so nothing starts, and the question stays open."""
    monkeypatch.setattr(control_store, "enabled", lambda: False)
    assert _answer(api, seen, "")[0] == 503 and len(seen.turns.calls) == 1
    kept = json.loads(asyncio.run(gw._blob_get(f"responses/{seen.first['id']}.json", kb=gw.RESP_BLOB_KB)))
    assert kept["_pending_input"]["state"] == "pending"
    monkeypatch.setattr(control_store, "enabled", lambda: True)
    assert _answer(api, seen, "") == (200, None) and len(seen.turns.calls) == 2


def test_a_response_deleted_after_its_answer_was_taken_still_asks_once_restored(api, seen, monkeypatch):  # noqa: F811
    """The answer is taken, the response is deleted, and then the turn doesn't start: the question is given back in what
    the delete left, so that the response, restored, takes its answer."""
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
    assert _answer(api, seen, "one")[0] == 503 and once == ["answered"]
    monkeypatch.setattr(gw, "_RespTranslator", make)
    kept = json.loads(asyncio.run(_kept(seen.first))[0])
    assert kept["_deleted"] is True and kept["_pending_input"]["state"] == "pending"
    assert len(seen.turns.calls) == 1 and seen.claims.get(rid, "pending") == "pending"

    async def restore():
        await gw.retention_restore(gw.RetentionRestoreBody(kind="responses", id=rid))
        await stamp(sid, {"status": "incomplete", "turn_status": "incomplete", "running_response_id": ""})
    asyncio.run(restore())
    assert _answer(api, seen, "two") == (200, None) and len(seen.turns.calls) == 2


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

    async def call(_v, strict=False):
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

    async def ended(_v, strict=False):
        return False
    monkeypatch.setattr(gw.REALTIME, "live_call", ended)
    assert send().status_code == 200 and len(seen.turns.calls) == 2 and held


# ── two requests with one key, both in flight ────────────────────────────────────────────────────

def _both(api, s, held, monkeypatch, late: bool, first_ends, stream=False):  # noqa: F811
    """The same answer sent twice with one key: the second waits on the first, whose claim of the question then ends as
    `first_ends` does. late: both looked at the key before either had it. The two replies, and how long the second took
    once the first had gone on."""
    real_get, real_claim = control_store.idem_get, control_store.resp_claim_input
    waits, goes, looks, claims = threading.Event(), threading.Event(), [], []

    async def get(org, sha):
        looks.append(bool(held))
        if late and len(looks) <= 2:
            return None
        if len(looks) > 4:
            waits.set()                                       # it has looked, and paused, and looked again
        return await real_get(org, sha)

    async def claim(*a):
        claims.append(a[3])
        if len(claims) == 1:
            while not goes.is_set():
                await asyncio.sleep(0.01)
            if first_ends is not None:
                return first_ends()
        return await real_claim(*a)
    monkeypatch.setattr(control_store, "idem_get", get)
    monkeypatch.setattr(control_store, "resp_claim_input", claim)

    def send(streamed=False):
        return api.post("/v1/responses", headers={"Idempotency-Key": "one"}, json={
            "input": [{"type": "input_response", "input_request_id": s.first["output"][-1]["id"], "answer": "zh"}],
            "metadata": {"harness_id": s.hid}, "previous_response_id": s.first["id"], "stream": streamed})
    with ThreadPoolExecutor(2) as pool:
        try:
            one = pool.submit(send)
            until = time.time() + 20
            while not claims and time.time() < until:
                time.sleep(0.01)
            assert claims and held
            two = pool.submit(send, stream)
            assert waits.wait(20) and not two.done()
        finally:
            goes.set()
        at = time.time()
        return one.result(30), two.result(30), time.time() - at


def _down():
    raise RuntimeError("down")


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("stream", [False, True])
def test_a_second_request_goes_on_when_the_first_with_its_key_is_refused(api, seen, held, monkeypatch, late, stream):  # noqa: F811
    one, two, took = _both(api, seen, held, monkeypatch, late, _down, stream)
    assert one.status_code == 503 and two.status_code == 200, two.text
    assert took < 8 and len(seen.turns.calls) == 2
    ran = held[gw._idem_sha("one")]["resp_id"]
    assert ran in two.text and api.get(f"/v1/responses/{ran}").json()["status"] == "completed"


def test_a_second_request_refused_as_the_first_was_says_the_same(api, seen, held, monkeypatch):  # noqa: F811
    async def no(*_a):
        return False
    monkeypatch.setattr(control_store, "resp_claim_input", no)
    one, two, took = _both(api, seen, held, monkeypatch, False, lambda: False)
    assert one.status_code == two.status_code == 409 and one.json()["error"]["code"] == two.json()["error"]["code"]
    assert took < 8 and not held and len(seen.turns.calls) == 1


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("stream", [False, True])
def test_a_second_request_is_told_the_first_s_result_when_it_runs(api, seen, held, monkeypatch, late, stream):  # noqa: F811
    one, two, took = _both(api, seen, held, monkeypatch, late, None, stream)
    assert one.status_code == two.status_code == 200 and one.json()["status"] == "completed"
    assert one.json()["id"] in two.text and took < 8 and len(seen.turns.calls) == 2, "one turn for the two"


def _ran(held, resp_id="resp_first", wait=5.0):  # noqa: F811
    return asyncio.run(gw._idem_ran(ORG, "k", resp_id, time.monotonic() + wait))


def test_the_wait_follows_the_key_to_the_response_that_has_it_now(seen, held):  # noqa: F811
    held["k"] = {"resp_id": "resp_first", "req_hash": "h"}

    async def go():
        waiting = asyncio.create_task(gw._idem_first(ORG, "k", "h", lambda: control_store.idem_get(ORG, "k")))
        await asyncio.sleep(0.2)
        held["k"] = {"resp_id": "resp_next", "req_hash": "h"}
        await asyncio.sleep(0.6)
        assert not waiting.done()                             # the next one hasn't started
        await gw._blob_put("responses/resp_next.json", b'{"id": "resp_next"}', kb=gw.RESP_BLOB_KB)
        assert await asyncio.wait_for(waiting, 5) == "resp_next"
        held["k"] = {"resp_id": "resp_other", "req_hash": "another"}
        with pytest.raises(gw.HTTPException) as e:
            await gw._idem_first(ORG, "k", "h", lambda: control_store.idem_get(ORG, "k"))
        assert e.value.status_code == 409
    asyncio.run(go())


def test_a_first_request_on_record_ran_even_when_its_key_is_gone(seen, held):  # noqa: F811
    asyncio.run(gw._blob_put("responses/resp_was.json", b'{"id": "resp_was"}', kb=gw.RESP_BLOB_KB))
    assert _ran(held, "resp_was") is True and _ran(held, "resp_never") is False


@pytest.mark.parametrize("which", ["the key", "the record"])
def test_a_store_that_cannot_be_read_does_not_say_the_first_was_refused(seen, held, monkeypatch, which):  # noqa: F811
    asyncio.run(gw._blob_put("responses/resp_was.json", b'{"id": "resp_was"}', kb=gw.RESP_BLOB_KB))
    at, name = (control_store, "idem_get") if which == "the key" else (gw, "_blob_get_or_raise")
    real, tries = getattr(at, name), []

    async def down(*a, **k):
        tries.append(a)
        if len(tries) < 3:
            raise RuntimeError("down")
        return await real(*a, **k)
    monkeypatch.setattr(at, name, down)
    assert _ran(held, "resp_was") is True and len(tries) == 3


def test_a_first_request_that_never_starts_is_waited_for_so_long_and_no_longer(api, seen, held, monkeypatch):  # noqa: F811
    """Its gateway went down between the key and the turn: nothing says it was refused, so nothing runs in its place."""
    monkeypatch.setattr(gw, "_IDEM_START_S", 1.0)
    real, looks = control_store.idem_get, []

    async def get(*a):
        looks.append(a)
        return await real(*a)
    body = {"input": [{"type": "input_response", "input_request_id": seen.first["output"][-1]["id"], "answer": "zh"}],
            "metadata": {"harness_id": seen.hid}, "previous_response_id": seen.first["id"]}
    held[gw._idem_sha("one")] = {"resp_id": "resp_lost", "req_hash": ""}
    monkeypatch.setattr(control_store, "idem_get", get)
    r = api.post("/v1/responses", headers={"Idempotency-Key": "one"}, json=body)
    assert r.status_code == 503 and "has not started" in r.text and r.headers["retry-after"]
    assert 3 <= len(looks) <= 8                               # each pause is longer than the last
    assert held[gw._idem_sha("one")]["resp_id"] == "resp_lost" and _asks(seen) and len(seen.turns.calls) == 1


def test_a_gateway_that_starts_again_knows_whose_key_it_was(api, seen, monkeypatch, tmp_path):  # noqa: F811
    """The keys and the responses are on disk: the same request to the next gateway is told the first one's result."""
    import importlib
    import control_sqlite
    fresh = importlib.util.spec_from_file_location("control_store_as_started", control_store.__file__)
    kept = importlib.util.module_from_spec(fresh)
    fresh.loader.exec_module(kept)

    def start():
        kept._cont = control_sqlite.SqliteContainer(str(tmp_path / "control.db"))
        gw._RESP_CACHE.clear()
        for name in ("idem_reserve", "idem_get", "idem_release"):
            monkeypatch.setattr(control_store, name, getattr(kept, name))

    def send(key):
        return api.post("/v1/responses", headers={"Idempotency-Key": key}, json={
            "input": "and then?", "metadata": {"harness_id": seen.hid}})
    start()
    first = send("one")
    start()
    again = send("one")
    assert first.status_code == again.status_code == 200 and first.json()["id"] == again.json()["id"]
    assert len(seen.turns.calls) == 2
    # reserved, and the gateway went down before the turn's record: not run twice, not waited for by the hour
    monkeypatch.setattr(gw, "_IDEM_START_S", 0.5)
    assert asyncio.run(kept.idem_reserve(ORG, gw._idem_sha("two"), "resp_lost", "", 3600)) is None
    start()
    assert send("two").status_code == 503 and len(seen.turns.calls) == 2


@pytest.mark.parametrize("ours", [False, True])
def test_a_key_given_back_under_a_reservation_is_reserved_again(monkeypatch, tmp_path, ours):
    """Taken when it was asked for and gone when it was read: this request has it only once it is kept for it. ours: the
    reservation landed and its answer was lost, so what is found is this request's own."""
    import control_sqlite
    cont = control_sqlite.SqliteContainer(str(tmp_path / "control.db"))
    monkeypatch.setattr(control_store, "_cont", cont)
    real = cont.read_item

    async def go():
        assert await control_store.idem_reserve(ORG, "k", "resp_first", "h", 60) is None

        async def read(*a, **k):
            cont.read_item = real
            await control_store.idem_release(ORG, "k", "resp_first")
            return await real(*a, **k)
        if ours:
            assert await control_store.idem_reserve(ORG, "k", "resp_first", "h", 60) is None
            return
        cont.read_item = read
        assert await control_store.idem_reserve(ORG, "k", "resp_next", "h", 60) is None
        assert (await control_store.idem_get(ORG, "k"))["resp_id"] == "resp_next"
        assert (await control_store.idem_reserve(ORG, "k", "resp_third", "h", 60))["resp_id"] == "resp_next"
    asyncio.run(go())


# ── a question a message passes over, when the message is then refused ───────────────────────────

def _says(api, s, key: str = "", **more):  # noqa: F811
    """A plain message on the task that asks."""
    r = api.post("/v1/responses", headers={"Idempotency-Key": key} if key else {}, json={
        "input": "never mind", "metadata": {"harness_id": s.hid}, "previous_response_id": s.first["id"], **more})
    return r.status_code, r.json()


def test_a_message_refused_beside_a_live_call_leaves_the_question_asking(api, seen, held, monkeypatch):  # noqa: F811
    asyncio.run(gw.BACKING.graph.upsert("Harness", seen.hid, {"base": gw.realtime_plane.KIND}))
    real, was = gw._realtime_typed_turn, []

    async def typed(sid, prompt):
        was.append(seen.claims.get(seen.first["id"]))
        await gw.BACKING.graph.upsert("HarnessSession", sid, {"rt_call": "rtc_1"})
        return await real(sid, prompt)

    async def call(_v, strict=False):
        return True
    monkeypatch.setattr(gw.REALTIME, "live_call", call)
    monkeypatch.setattr(gw, "_realtime_typed_turn", typed)
    status, said = _says(api, seen, "one", model=gw.realtime_plane.MODEL)
    assert status == 409 and said["error"]["code"] == "session_busy" and was == ["voided"]
    assert _asks(seen) and not held and len(seen.turns.calls) == 1


def test_a_message_whose_turn_cannot_be_made_leaves_the_question_asking(api, seen, held, monkeypatch):  # noqa: F811
    make, was = gw._RespTranslator, []

    def broke(*_a, **_k):
        was.append(seen.claims.get(seen.first["id"]))
        raise gw.uhp_error(503, "server_error", "not now")
    monkeypatch.setattr(gw, "_RespTranslator", broke)
    assert _says(api, seen, "one")[0] == 503 and was == ["voided"]
    assert _asks(seen) and not held and len(seen.turns.calls) == 1
    monkeypatch.setattr(gw, "_RespTranslator", make)
    assert _answer(api, seen, "two") == (200, None) and len(seen.turns.calls) == 2


def test_a_message_that_runs_passes_the_question_over(api, seen, held):  # noqa: F811
    status, said = _says(api, seen, "one")
    assert status == 200 and said["metadata"]["voided_input_requests"] == [seen.first["output"][-1]["id"]]
    assert not _asks(seen) and seen.claims[seen.first["id"]] == "voided"
    assert _answer(api, seen, "two")[0] == 409 and len(seen.turns.calls) == 2


def test_a_refused_message_opens_no_question_that_was_answered(api, seen, held, monkeypatch):  # noqa: F811
    """Answered elsewhere since it was read as open: that answer stands."""
    seen.claims[seen.first["id"]] = "answered"

    def broke(*_a, **_k):
        raise gw.uhp_error(503, "server_error", "not now")
    monkeypatch.setattr(gw, "_RespTranslator", broke)
    assert _says(api, seen)[0] == 503 and seen.claims[seen.first["id"]] == "answered"


@pytest.mark.parametrize("key, on_record, says", [("gone", False, "refused"), ("another's", False, "refused"),
                                                  ("its own", True, "ran"), ("gone", True, "ran"), ("its own", False, 503)])
def test_what_a_second_request_is_told_of_the_first_and_that_it_is_told(seen, held, key, on_record, says):  # noqa: F811
    """Each within its time: a wait that goes on is an answer too, and the wrong one."""
    first = gw._rid("resp")
    if key != "gone":
        held["k"] = {"resp_id": first if key == "its own" else "resp_next", "req_hash": "h"}

    async def go():
        if on_record:
            await gw._blob_put(f"responses/{first}.json", b'{"id": "resp_first"}', kb=gw.RESP_BLOB_KB)
        try:
            ran = await asyncio.wait_for(gw._idem_ran(ORG, "k", first, time.monotonic() + 0.5), 4)
        except asyncio.TimeoutError:
            return "still waiting"
        except gw.HTTPException as e:
            return e.status_code
        return "ran" if ran else "refused"
    assert asyncio.run(go()) == says


# ── the stamp of a turn that was then refused ────────────────────────────────────────────────────

def _stands(s) -> tuple:
    v = asyncio.run(gw._vertex_get(s.first["metadata"]["session_id"]))
    return v["status"], v["turn_status"], v.get("running_response_id") or ""


def _refuse_once_stamped(monkeypatch, s, between=None) -> list:
    """The next turn can't be made, once its task is stamped running for it. between: what happens to the task then."""
    make, was = gw._RespTranslator, []

    def broke(resp_id, *_a, **_k):
        was.append(resp_id)
        monkeypatch.setattr(gw, "_RespTranslator", make)
        if between:
            now = {"id": s.first["metadata"]["session_id"], **between}
            with ThreadPoolExecutor(1) as pool:               # as another request's write lands
                pool.submit(lambda: asyncio.run(gw.BACKING.graph.upsert("HarnessSession", now.pop("id"), now))).result()
        raise gw.uhp_error(503, "server_error", "not now")
    monkeypatch.setattr(gw, "_RespTranslator", broke)
    return was


@pytest.mark.parametrize("sends", ["an answer", "a message"])
def test_a_refused_turn_leaves_its_task_as_it_was(api, seen, held, monkeypatch, sends):  # noqa: F811
    was, before = _refuse_once_stamped(monkeypatch, seen), _stands(seen)
    assert (_answer(api, seen, "one") if sends == "an answer" else _says(api, seen, "one"))[0] == 503 and was
    assert before[:2] == ("incomplete", "incomplete") and _stands(seen) == ("incomplete", "incomplete", "")
    assert _asks(seen) and _answer(api, seen, "one" if sends == "an answer" else "two") == (200, None)
    assert len(seen.turns.calls) == 2


@pytest.mark.parametrize("between", [{"running_response_id": "resp_next"}, {"status": "cancelled", "turn_status": "cancelled"},
                                     {"status": "deleted"}])
def test_a_refused_turn_takes_back_only_its_own_stamp(api, seen, held, monkeypatch, between):  # noqa: F811
    """A later turn's stamp, a stop and a delete stand."""
    was = _refuse_once_stamped(monkeypatch, seen, between)
    assert _answer(api, seen, "one")[0] == 503 and was
    status, turn_status, running = _stands(seen)
    assert status == between.get("status", "running") and turn_status == between.get("turn_status", "starting")
    assert running == between.get("running_response_id", was[0])


def test_a_new_task_whose_first_turn_is_refused_ends_failed(api, seen, held, monkeypatch):  # noqa: F811
    was, sids = _refuse_once_stamped(monkeypatch, seen), []
    real = gw._resp_resolve_session

    async def resolve(*a, **k):
        got = await real(*a, **k)
        sids.append(got[0])
        return got
    monkeypatch.setattr(gw, "_resp_resolve_session", resolve)
    r = api.post("/v1/responses", json={"input": "hello", "metadata": {"harness_id": seen.hid}})
    assert r.status_code == 503 and was and len(sids) == 1
    v = asyncio.run(gw._vertex_get(sids[0]))
    assert (v["status"], v["turn_status"], v.get("running_response_id") or "") == ("failed", "failed", "")


def test_a_write_that_asks_first_lands_only_on_what_it_names(tmp_path):
    import backing
    g = backing.SqliteGraphStore(str(tmp_path / "graph.db"))

    async def go():
        await g.upsert("HarnessSession", "s", {"status": "running", "by": "a", "kept": "x"})
        assert not await g.update_if("HarnessSession", "s", {"by": "b"}, {"status": "failed"})
        assert not await g.update_if("Harness", "s", {"by": "a"}, {"status": "failed"})
        assert not await g.update_if("HarnessSession", "none", {}, {"status": "failed"}) and await g.get("none") is None
        assert (await g.get("s"))["status"] == "running"
        assert await g.update_if("HarnessSession", "s", {"by": "a", "status": "running"}, {"status": "failed", "by": ""})
        assert await g.get("s") == {"id": "s", "status": "failed", "by": "", "kept": "x"}
    asyncio.run(go())


# ── a repeat whose first response was deleted ────────────────────────────────────────────────────

@pytest.mark.parametrize("left", [b'{"id": "x", "status": "completed", "_deleted": true}', None])
def test_the_wait_for_a_deleted_response_ends(seen, left):
    """Marked deleted, or removed: the wait for it is over at once."""
    rid = gw._rid("resp")

    async def go():
        if left:
            await gw._blob_put(f"responses/{rid}.json", left, kb=gw.RESP_BLOB_KB)
        try:
            await asyncio.wait_for(gw._idem_replay(rid, False), 1)
        except asyncio.TimeoutError:
            return "still waiting"
        except gw.HTTPException as e:
            return e.status_code, e.detail["code"]
    assert asyncio.run(go()) == (404, "response_not_found")


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("ended", [True, False])
def test_a_repeat_of_a_deleted_response_is_told_so_at_once(api, seen, held, stream, ended):  # noqa: F811
    """As a read of it is told. ended: its turn was over, or still ran, when it was deleted."""
    body = {"input": "and then?", "metadata": {"harness_id": seen.hid}, "stream": stream}

    def send():
        return api.post("/v1/responses", headers={"Idempotency-Key": "one"}, json=body)
    assert send().status_code == 200
    rid = held[gw._idem_sha("one")]["resp_id"]
    asyncio.run(_response({"id": rid}))
    if not ended:
        rec = json.loads(asyncio.run(gw._blob_get(f"responses/{rid}.json", kb=gw.RESP_BLOB_KB)))
        asyncio.run(gw._resp_write(rid, {**rec, "status": "running"}))
    at = time.monotonic()
    read, again = api.get(f"/v1/responses/{rid}"), send()
    assert time.monotonic() - at < 3 and len(seen.turns.calls) == 2
    assert read.status_code == 404 and read.json()["error"]["code"] == "response_not_found"
    if stream:
        last = json.loads([x for x in again.text.splitlines() if x.startswith("data: ")][-1][6:])
        assert last["type"] == "response.failed" and last["response"]["error"]["code"] == "response_not_found"
    else:
        assert again.status_code == 404 and again.json()["error"]["code"] == "response_not_found"


def test_a_first_response_that_cannot_be_read_is_not_called_deleted(seen, monkeypatch):
    async def down(*_a, **_k):
        raise gw.backing.BlobUnavailable("down")
    monkeypatch.setattr(gw, "_blob_get_or_raise", down)
    assert asyncio.run(gw._resp_was_deleted("resp_x")) is False


@pytest.mark.parametrize("stream", [False, True])
def test_a_repeat_waits_for_a_first_request_that_has_no_record_yet(api, seen, held, stream):  # noqa: F811
    """The first request holds the key before its response is on record: the repeat waits for it. A response with no record
    is told as deleted only once it had one."""
    rid = gw._rid("resp")
    body = {"input": "and then?", "metadata": {"harness_id": seen.hid}, "stream": stream}
    held[gw._idem_sha("one")] = {"resp_id": rid, "req_hash": ""}
    with ThreadPoolExecutor(1) as pool:
        repeat = pool.submit(api.post, "/v1/responses", headers={"Idempotency-Key": "one"}, json=body)
        time.sleep(1)
        early = repeat.result() if repeat.done() else None
        asyncio.run(gw._resp_write(rid, {"id": rid, "object": "response", "status": "completed", "output": [], "_org": ORG}))
        r = repeat.result(20)
    assert early is None, (early.status_code, early.text)
    assert r.status_code == 200 and rid in r.text and "response_not_found" not in r.text
    assert len(seen.turns.calls) == 1


# ── a repeat, and every other reader, once the whole task was deleted ────────────────────────────

def _run_once(api, s, **more):  # noqa: F811
    """One task of its own, its turn done, asked for with the key "one"."""
    body = {"input": "and then?", "metadata": {"harness_id": s.hid}, **more}
    r = api.post("/v1/responses", headers={"Idempotency-Key": "one"}, json=body)
    assert r.status_code == 200, r.text
    return body


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("marker", ["written", "refused", "failed"])
def test_a_repeat_after_its_task_was_deleted_is_told_so_at_once(api, seen, held, monkeypatch, stream, marker):  # noqa: F811
    """Also when the marker can't be written: nothing of the response stays then, and its index entry says it."""
    body = _run_once(api, seen, stream=stream)
    rid = held[gw._idem_sha("one")]["resp_id"]
    sid = asyncio.run(gw._resp_stored(rid))["_session_id"]
    if marker != "written":
        async def no(_rid, _rec):
            if marker == "failed":
                raise gw.backing.BlobUnavailable("down")
            return False
        monkeypatch.setattr(gw, "_resp_write", no)
    assert api.delete(f"/v1/sessions/{sid}").status_code == 200
    assert bool(asyncio.run(gw._resp_stored(rid))) is (marker == "written")
    monkeypatch.setattr(gw, "_IDEM_START_S", 1.0)
    at = time.monotonic()
    again = api.post("/v1/responses", headers={"Idempotency-Key": "one"}, json=body)
    assert time.monotonic() - at < 3 and len(seen.turns.calls) == 2
    if stream:
        last = json.loads([x for x in again.text.splitlines() if x.startswith("data: ")][-1][6:])
        assert last["type"] == "response.failed" and last["response"]["error"]["code"] == "response_not_found"
    else:
        assert again.status_code == 404 and again.json()["error"]["code"] == "response_not_found", again.text


def test_a_marker_reads_as_nothing_everywhere(api, seen, held, monkeypatch):  # noqa: F811
    """Every reader answers with the marker there as it does with nothing there, and no list shows its task."""
    _run_once(api, seen)
    rid = held[gw._idem_sha("one")]["resp_id"]
    sid = asyncio.run(gw._resp_stored(rid))["_session_id"]

    async def shared(_token):
        return sid
    monkeypatch.setattr(gw, "_share_sid", shared)
    ask = {"input": "go on", "metadata": {"harness_id": seen.hid}, "previous_response_id": rid}

    monkeypatch.setattr(gw, "INTERNAL_KEY", "k", raising=False)
    inside = {"X-Harness-Internal": "k"}

    def reads() -> list:
        return [(how, url, r.status_code, r.text) for how, url, r in ((how, url, api.request(how, url, json=body, headers=inside)) for how, url, body in (
            ("GET", f"/v1/responses/{rid}", None), ("GET", f"/v1/responses/{rid}/input_items", None),
            ("POST", f"/v1/responses/{rid}/cancel", None), ("DELETE", f"/v1/responses/{rid}", None),
            ("GET", f"/v1/sessions/{sid}", None), ("GET", f"/v1/sessions/{sid}/turns", None),
            ("GET", f"/v1/sessions/{sid}/files", None), ("GET", f"/v1/sessions/{sid}/files/archive", None),
            ("GET", f"/v1/traces/{sid}", None), ("GET", "/v1/sessions", None), ("GET", f"/v1/traces?org={ORG}", None),
            ("GET", "/internal/storage-usage", None), ("GET", "/share/tok/turns", None), ("GET", "/share/tok/files", None),
            ("POST", "/v1/responses", ask),
            ("POST", "/v1/responses", {**ask, "input": [{"type": "input_response", "input_request_id": "x", "answer": "y"}]}),
            ("POST", "/v1/responses", {**ask, "branch": True}),
            ("POST", "/v1/responses", {"input": "go on", "metadata": {"harness_id": seen.hid, "session_id": sid}})))]
    assert api.get(f"/v1/responses/{rid}").status_code == 200 and len(api.get("/share/tok/turns").json()["turns"]) == 1
    assert api.delete(f"/v1/sessions/{sid}").status_code == 200
    marker = asyncio.run(gw._resp_stored(rid))
    assert marker.get("_task_deleted") is True
    marked = reads()
    assert asyncio.run(gw._resp_stored(rid)) == marker           # and none of them changed it
    asyncio.run(gw._resp_remove(rid))
    assert {code for _, url, code, _ in marked} == {200, 404}, marked     # each one reached its reader
    assert marked == reads()
    told = {(how, url): (code, text) for how, url, code, text in marked}
    assert told["GET", f"/v1/responses/{rid}"][0] == 404 and json.loads(told["GET", "/share/tok/turns"][1])["turns"] == []
    assert sid not in told["GET", "/v1/sessions"][1] and sid not in told["GET", f"/v1/traces?org={ORG}"][1]
    assert len(seen.turns.calls) == 2                            # and no turn ran on it
