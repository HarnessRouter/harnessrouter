"""A runner that takes a request and never answers, while a turn finishes: the task still ends, and its webhook says how.

Real gateway, real runner behind a TCP proxy that swallows chosen requests, real delivery loop and receiver. The
gateway's calls keep the read timeout of its own clients (an hour); only its limits on a silent runner are scaled down.
"""
from __future__ import annotations

import asyncio
import contextlib
import json

import httpx
import pytest

from test_response_branching import RunnerHTTP, gw, runner_url, synthetic_harness  # noqa: F401
from test_response_webhook import receiver  # noqa: F401


class GatewayTimeouts(RunnerHTTP):
    async def request(self, method, url, **kwargs):
        timeout = httpx.Timeout(connect=30, read=3600, write=120, pool=300)
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            return await client.request(method, url, **kwargs)


@contextlib.asynccontextmanager
async def silent_from(runner, request):
    """The runner behind a proxy that accepts the first request starting with `request`, and every one after it, and
    says nothing: (the proxy's address, the requests it swallowed)."""
    port, swallowed, calls = int(runner.rsplit(":", 1)[1]), [], set()

    async def copy(source, sink):
        while block := await source.read(65536):
            sink.write(block)
            await sink.drain()

    async def serve(reader, writer):
        calls.add(asyncio.current_task())
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            if swallowed or head.decode("latin-1").startswith(request):
                swallowed.append(head.decode("latin-1").split("?")[0])
                await asyncio.sleep(3600)
            upstream, up = await asyncio.open_connection("127.0.0.1", port)
            up.write(head.replace(b"\r\n\r\n", b"\r\nConnection: close\r\n\r\n"))
            sending = asyncio.create_task(copy(reader, up))
            await copy(upstream, writer)
            sending.cancel()
            up.close()
        except (ConnectionError, asyncio.IncompleteReadError, asyncio.CancelledError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", swallowed
    finally:
        server.close()
        for call in calls:
            call.cancel()


@pytest.mark.asyncio
@pytest.mark.parametrize("request_,ends,chain", [
    pytest.param("GET /checkpoint", "completed", ["one"], id="at-the-checkpoint"),
    pytest.param("GET /produced", "completed", ["one"], id="from-the-produced-files"),
    pytest.param("GET /turn/", "failed", ["one"], id="from-the-first-poll"),
    pytest.param("GET /turn/", "failed", ["one", "two"], id="from-the-first-poll-with-a-second-connection"),
])
async def test_a_silent_runner_ends_the_turn_and_its_webhook_says_so(monkeypatch, runner_url, receiver,  # noqa: F811
                                                                     request_, ends, chain):
    url, calls = receiver
    monkeypatch.setattr(gw, "_RECONCILE_STALE_S", 4)
    monkeypatch.setattr(gw, "_RECONCILE_EVERY_S", 0.5)
    monkeypatch.setattr(gw, "_RUNNER_ASK_S", 1)
    monkeypatch.setattr(gw, "_RUNNER_FINISH_S", 3, raising=False)
    monkeypatch.setattr(gw.webhook_plane, "RETRY_DELAYS_S", (0, 0.2, 0.2))
    async with silent_from(runner_url, request_) as (address, swallowed):
        hid = await synthetic_harness(monkeypatch, address)

        async def connections(*_, **__):
            return chain
        monkeypatch.setattr(gw, "_resolve_chain", connections)
        monkeypatch.setattr(gw, "_client", GatewayTimeouts)
        monkeypatch.setattr(gw, "_relay_client", GatewayTimeouts)
        loop = asyncio.create_task(gw._webhook_loop())
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gw.app), base_url="http://gateway") as client:
                started = await client.post("/v1/responses", json={
                    "input": "COMMAND:one", "background": True, "webhook_url": url, "metadata": {"harness_id": hid}})
                assert started.status_code == 200, started.text
                rid = started.json()["id"]
                # the stored record is watched directly: a GET would reconcile it by itself
                seen, clock = [], asyncio.get_running_loop().time
                give_up = clock() + 25
                while clock() < give_up and (not seen or seen[-1] == "running"):
                    status = json.loads(await gw._blob_get(f"responses/{rid}.json", kb=gw.RESP_BLOB_KB))["status"]
                    if not seen or seen[-1] != status:
                        seen.append(status)
                    await asyncio.sleep(0.1)
                await asyncio.sleep(2)        # the receiver refuses the first call: its retry, and any second event
                assert swallowed and seen == ["running", ends], f"stored={seen} swallowed={swallowed}"
                assert "POST /turn" not in swallowed        # the task is never started a second time
                got = (await client.get(f"/v1/responses/{rid}")).json()
                assert got["status"] == ends
                if ends == "failed":
                    assert got["error"]["message"] == gw._RUNNER_SILENT_MESSAGE
        finally:
            loop.cancel()
            for task in list(gw._inflight):
                task.cancel()
    events = {headers["webhook-id"]: json.loads(body) for headers, body in calls}
    assert [(e["type"], e["data"]["status"]) for e in events.values()] == [(f"response.{ends}", ends)]
