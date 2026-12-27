"""Revoking an API key ends the voice calls it placed, of both kinds, and bills them once; no other call is touched."""
from __future__ import annotations

import asyncio
import os
import pathlib
import sys
import tempfile

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
os.environ.setdefault("HR_BACKING", "local")
os.environ.setdefault("HR_DATA_DIR", tempfile.mkdtemp(prefix="hr-revoked-"))
from test_realtime_harness import Relay  # noqa: E402
from test_realtime_plane import HID, HV, P, T0, World, rp  # noqa: E402
import app as gw  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

KEYED = {**P, "via": "api_key", "key_id": "key_1"}


@pytest.fixture(params=[World, Relay], ids=["direct", "relayed"])
def w(request, monkeypatch):
    return request.param(monkeypatch)


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    said = []

    async def wait(s):
        said.append(s)
    monkeypatch.setattr(rp, "_key_end_wait", wait)
    return said


def _call(w, p):
    before = set(w.records)
    asyncio.run(w.svc.create(p, HID, HV, rp.SessionBody()))
    (sid,) = [s for s in set(w.records) - before if s.startswith(rp.SID_PREFIX)]
    return sid


def test_the_calls_of_a_revoked_key_are_ended_and_billed_once_and_no_other(w, waits):
    mine, other, person = _call(w, KEYED), _call(w, {**KEYED, "key_id": "key_2"}), _call(w, P)
    assert w.records[mine]["rt_key"] == "key_1" and "rt_key" not in w.records[person]
    w.now[0] = T0 + 60
    assert asyncio.run(w.svc.end_calls_of_key("key_1")) == 1 and waits == [rp.KEY_END_STEP_S]
    rec = w.records[mine]
    assert (rec["status"], rec["rt_open"], rec["rt_end_reason"]) == ("done", "0", "key_revoked")
    assert len(w.posted) == 1
    assert [w.records[x]["status"] for x in (other, person)] == [rp.LIVE, rp.LIVE]
    assert asyncio.run(w.svc.end_calls_of_key("key_1")) == 0 and len(w.posted) == 1
    assert asyncio.run(w.svc.end_calls_of_key("")) == 0


def test_a_call_being_marked_live_as_its_key_is_revoked_is_asked_again(w, waits, monkeypatch):
    sid = _call(w, KEYED)
    claim, live = f"realtime-mint::{sid}", dict(w.records[sid])
    w.records[sid]["status"] = "minting"
    asyncio.run(w.svc.ports.lock(claim, 60))

    async def goes_live(s):
        waits.append(s)
        if len(waits) == 2:
            w.records[sid].update(live)
            await w.svc.ports.unlock(claim)
    monkeypatch.setattr(rp, "_key_end_wait", goes_live)
    assert asyncio.run(w.svc.end_calls_of_key("key_1")) == 1
    assert waits == [rp.KEY_END_STEP_S] * 3 and w.records[sid]["rt_end_reason"] == "key_revoked"


def test_a_call_another_server_is_ending_is_read_again_and_not_billed_twice(w, waits, monkeypatch):
    sid = _call(w, KEYED)
    w.now[0] = T0 + 60
    asyncio.run(w.svc.ports.lock(f"realtime-end::{sid}", 60))

    async def the_other_is_done(s):
        waits.append(s)
        w.records[sid].update(status="done", rt_open="0", rt_end_reason="hangup")
        await w.svc.ports.unlock(f"realtime-end::{sid}")
    monkeypatch.setattr(rp, "_key_end_wait", the_other_is_done)
    assert asyncio.run(w.svc.end_calls_of_key("key_1")) == 0
    assert len(waits) == 1 and w.posted == [] and w.records[sid]["rt_end_reason"] == "hangup"


def test_a_call_that_is_refused_every_time_holds_up_no_other(w, waits, monkeypatch):
    sid, after = _call(w, KEYED), _call(w, KEYED)
    w.records[sid]["status"] = "minting"
    asyncio.run(w.svc.ports.lock(f"realtime-mint::{sid}", 60))
    at_first_wait = []

    async def wait(s):
        if not waits:
            at_first_wait.append(w.records[after]["status"])
        waits.append(s)
    monkeypatch.setattr(rp, "_key_end_wait", wait)
    assert list(w.records).index(sid) < list(w.records).index(after)
    assert asyncio.run(w.svc.end_calls_of_key("key_1")) == 1 and at_first_wait == ["done"]
    assert len(waits) == rp.KEY_END_TRIES - 1 and w.records[sid]["status"] == "minting"


def test_a_call_whose_record_comes_just_after_the_revoke_is_ended_too(w, waits, monkeypatch):
    sid = _call(w, KEYED)
    late = w.records.pop(sid)

    async def comes(s):
        waits.append(s)
        if len(waits) == 1:
            w.records[sid] = late
    monkeypatch.setattr(rp, "_key_end_wait", comes)
    assert asyncio.run(w.svc.end_calls_of_key("key_1")) == 1
    assert w.records[sid]["rt_end_reason"] == "key_revoked" and len(waits) == 2


def test_a_look_that_fails_is_taken_again_and_one_failing_call_keeps_no_other(w, waits, monkeypatch, capsys):
    bad, good = _call(w, KEYED), _call(w, KEYED)
    live, settle, looks = w.svc.ports.live, w.svc.settle, []

    async def looked():
        looks.append(1)
        if len(looks) == 1:
            raise RuntimeError("the store is down")
        return await live()

    async def settles(sid, v, why):
        if sid == bad:
            raise RuntimeError("no")
        return await settle(sid, v, why)
    monkeypatch.setattr(w.svc.ports, "live", looked)
    monkeypatch.setattr(w.svc, "settle", settles)
    assert asyncio.run(w.svc.end_calls_of_key("key_1")) == 1
    assert w.records[good]["status"] == "done" and w.records[bad]["status"] == rp.LIVE
    assert "was not ended: RuntimeError" in capsys.readouterr().out


def test_open_calls_that_can_never_be_read_are_said_to_the_caller(w, waits, monkeypatch):
    async def down():
        raise RuntimeError("the store is down")
    monkeypatch.setattr(w.svc.ports, "live", down)
    with pytest.raises(RuntimeError):
        asyncio.run(w.svc.end_calls_of_key("key_1"))
    assert len(waits) == rp.KEY_END_TRIES - 1


@pytest.mark.parametrize("fails", [False, True], ids=["ended", "not reached"])
def test_the_revoke_route_ends_the_keys_calls_and_answers_either_way(monkeypatch, capsys, fails):
    monkeypatch.setattr(gw, "INTERNAL_KEY", gw.INTERNAL_KEY or "test-internal-key")
    asked = []

    async def ends(kid):
        asked.append(kid)
        if fails:
            raise RuntimeError("the store is down")
        return 1
    monkeypatch.setattr(gw.REALTIME, "end_calls_of_key", ends)
    head = {"x-harness-internal": gw.INTERNAL_KEY, "x-harness-org": "org-rk", "x-harness-member": "owner@local"}
    with TestClient(gw.app) as c:
        kid = c.post("/v1/orgs/org-rk/keys", headers=head, json={"name": "k"}).json()["id"]
        r = c.delete(f"/v1/orgs/org-rk/keys/{kid}", headers=head)
        assert r.status_code == 200 and r.json() == {"id": kid, "revoked": True}

        async def settle():
            await asyncio.gather(*list(gw._REALTIME_TASKS))
        c.portal.call(settle)
    assert asked == [kid]
    out = capsys.readouterr().out
    assert ("were not ended: RuntimeError" if fails else "key revoked: 1 call(s) ended") in out
