"""Does the event a receiver gets say what the response finally reads?

Real gateway, real runner, real _resp_execute, real delivery loop, real receiver socket. The one thing changed is
time: the end-of-turn checkpoint takes SLOW_S, and the staleness window is scaled down in the same proportion.
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from test_response_branching import gw, runner_url, synthetic_harness  # noqa: F401
from test_response_webhook import receiver  # noqa: F401

STALE_S, SLOW_S = 3, 7


def slow_checkpoint(monkeypatch):
    entered = asyncio.Event()
    real = gw._checkpoint_relay

    async def slow(sid, commit=True):
        entered.set()
        await asyncio.sleep(SLOW_S)
        return await real(sid, commit=commit)
    monkeypatch.setattr(gw, "_checkpoint_relay", slow)
    return entered


async def stored(rid):
    b = await gw._blob_get(f"responses/{rid}.json", kb=gw.RESP_BLOB_KB)
    return json.loads(b)["status"]


async def run(monkeypatch, runner_url, url, *, during=None, body=None):
    hid = await synthetic_harness(monkeypatch, runner_url)
    monkeypatch.setattr(gw.webhook_plane, "RETRY_DELAYS_S", (0, 0.2, 0.2))
    entered = slow_checkpoint(monkeypatch)
    loop = asyncio.create_task(gw._webhook_loop())
    seen = []
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gw.app), base_url="http://gateway") as c:
            r = await c.post("/v1/responses", json={"input": "COMMAND:one", "background": True,
                                                    **({"webhook_url": url} if url else {}), "metadata": {"harness_id": hid}})
            assert r.status_code == 200, r.text
            rid = r.json()["id"]
            await asyncio.wait_for(entered.wait(), 30)
            if during:
                print("CANCEL ANSWERED:", (await during(c, rid)).json()["status"])
            # the stored record is watched directly: no GET, which would reconcile by itself
            for _ in range(int((SLOW_S + 5) / 0.1)):
                s = await stored(rid)
                if not seen or seen[-1] != s:
                    seen.append(s)
                await asyncio.sleep(0.1)
            final = (await c.get(f"/v1/responses/{rid}")).json()["status"]
    finally:
        loop.cancel()
    return seen, final


@pytest.mark.asyncio
@pytest.mark.parametrize("hooked", [False, True], ids=["control-no-webhook", "webhook"])
async def test_slow_finalize(monkeypatch, runner_url, receiver, hooked):  # noqa: F811
    url, calls = receiver
    monkeypatch.setattr(gw, "_RECONCILE_STALE_S", STALE_S)
    monkeypatch.setattr(gw, "_RECONCILE_EVERY_S", 0.5)
    seen, final = await run(monkeypatch, runner_url, url if hooked else "")
    events = [json.loads(b)["type"] for _, b in calls]
    print(f"\nRESULT slow_finalize hooked={hooked} stored={seen} GET={final} events={events}")
    assert seen == ["running", "completed"] and final == "completed"
    assert set(events) == ({"response.completed"} if hooked else set())


@pytest.mark.asyncio
async def test_cancel_during_finalize(monkeypatch, runner_url, receiver):  # noqa: F811
    url, calls = receiver
    seen, final = await run(monkeypatch, runner_url, url, during=lambda c, rid: c.post(f"/v1/responses/{rid}/cancel"))
    events = [json.loads(b)["type"] for _, b in calls]
    print(f"\nRESULT cancel_during_finalize stored={seen} GET={final} events={events}")
    assert set(events) == {f"response.{final}"}
