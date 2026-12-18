"""The memory control plane's seam against this gateway: for the same key, each tool answers what its REST route
answers, and what the key cannot reach is refused through both.

Driven through the public routes with the fixture provider behind them, and the seam built as app.py builds it: the
key's principal, the workspace rule the plug routes use, and the gateway's own harness-memories answer.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as gw  # noqa: E402
import memory_control as mc  # noqa: E402
import memory_control_local  # noqa: E402
import memory_fixture  # noqa: E402
import memory_plane as mp  # noqa: E402

ORG = "ctlparorg"
ADA = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG, "x-harness-member": "ada@example.com"}
RES = {**ADA, "x-harness-workspace": "research"}
OPS = {**ADA, "x-harness-workspace": "ops"}
run = asyncio.run


def _request(headers: dict) -> Request:
    return Request({"type": "http", "method": "GET", "path": "/",
                    "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]})


@pytest.fixture(scope="module")
def client():
    mp.PROVIDERS.setdefault("fixture", memory_fixture.FixtureProvider())
    with TestClient(gw.app) as c:
        yield c


@pytest.fixture(scope="module")
def world(client):
    made = {}
    for headers, name in ((RES, "Lab notes"), (OPS, "Runbook")):
        r = client.post("/v1/memories", headers=headers, json={"provider": "fixture", "name": name})
        assert r.status_code == 200, r.text
        made[name] = r.json()["id"]
    r = client.post("/v1/harnesses", headers=RES, json={"name": "Researcher", "base": "claude-code", "memory": "none"})
    assert r.status_code == 200, r.text
    made["agent"] = r.json()["id"]
    return made


def _seam(headers: dict) -> memory_control_local.Local:
    """The seam as the gateway builds it for one call: the key's principal, its workspace, its own harness answer."""
    caller = run(gw._principal(_request(headers)))
    ws = gw._plug_workspace(_request(headers), caller)

    async def harness_memories_async(hid: str) -> dict:
        """The route's own answer, awaited in the caller's loop (the seam runs inside one)."""
        return await gw._harness_memories_out(hid, ORG, await gw._harness_for_route(hid, caller))

    return memory_control_local.Local(str(caller.get("org") or ""), caller, ws, harness_memories=harness_memories_async)


def _tool(seam, name: str, args: dict | None = None) -> tuple[str, bool]:
    return run(mc.run(seam, name, args or {}))


def test_each_tool_answers_exactly_what_its_route_answers(client, world):
    lab, agent = world["Lab notes"], world["agent"]
    seam = _seam(RES)
    cases = [
        ("memory_list", {"counts": False}, lambda: client.get("/v1/memories", headers=RES, params={"counts": "false"})),
        ("memory_list", {"parent": lab}, lambda: client.get("/v1/memories", headers=RES, params={"parent": lab})),
        ("memory_list", {"q": "lab", "sort": "recent"}, lambda: client.get("/v1/memories", headers=RES,
                                                                           params={"q": "lab", "sort": "recent"})),
        ("memory_list", {"granted": True}, lambda: client.get("/v1/memories", headers=RES, params={"granted": "true"})),
        ("memory_get", {"id": lab}, lambda: client.get(f"/v1/memories/{lab}", headers=RES)),
        ("memory_providers", {}, lambda: client.get("/v1/memories/providers", headers=RES)),
        ("memory_types", {}, lambda: client.get("/v1/memories/types", headers=RES)),
        ("memory_schema_get", {"id": lab}, lambda: client.get(f"/v1/memories/{lab}/schema", headers=RES)),
        ("memory_grants_list", {"id": lab}, lambda: client.get(f"/v1/memories/{lab}/grants", headers=RES)),
        ("harness_memories_list", {"harness": agent}, lambda: client.get(f"/v1/harnesses/{agent}/memories", headers=RES)),
    ]
    for name, args, route in cases:
        text, err = _tool(seam, name, args)
        r = route()
        assert r.status_code == 200, (name, args, r.text)
        assert not err, (name, args, text)
        assert json.loads(text) == r.json(), (name, args)


def test_a_memory_the_key_cannot_reach_is_refused_through_both(client, world):
    other = world["Runbook"]                       # made in ops, the key acts in research
    seam = _seam(RES)
    for tool, args, route in (("memory_get", {"id": other}, f"/v1/memories/{other}"),
                              ("memory_schema_get", {"id": other}, f"/v1/memories/{other}/schema"),
                              ("memory_grants_list", {"id": other}, f"/v1/memories/{other}/grants")):
        r = client.get(route, headers=RES)
        text, err = _tool(seam, tool, args)
        assert r.status_code in (403, 404) and r.json()["error"]["code"] in ("memory_not_found", "memory_forbidden"), (tool, r.text)
        assert err and text == "There is no such memory within your reach.", (tool, text)
        # the refusal never says which of the two it was, nor anything of the memory behind it
        assert other not in text and "Runbook" not in text


def test_a_bad_argument_is_refused_with_the_routes_own_reason(client, world):
    seam = _seam(RES)
    r = client.get("/v1/memories", headers=RES, params={"sort": "oldest"})
    text, err = _tool(seam, "memory_list", {"sort": "oldest"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "memory_invalid"
    assert err and text == r.json()["error"]["message"], text
