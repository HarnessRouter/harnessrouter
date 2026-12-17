"""PUT /v1/harnesses/{hid} returns live memory fields matching GET (#925)."""
from __future__ import annotations

import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as gw  # noqa: E402
import memory_fixture  # noqa: E402
import memory_plane  # noqa: E402

ORG = "putmemorg"
ADA = {
    "x-harness-internal": "test-internal-key",
    "x-harness-org": ORG,
    "x-harness-member": "ada@example.com",
}


@pytest.fixture(scope="module")
def client():
    memory_plane.PROVIDERS["fixture"] = memory_fixture.FixtureProvider()
    with TestClient(gw.app) as c:
        yield c


def test_put_harness_returns_live_memory_fields_and_deleted_reason(client):
    mem_res = client.post(
        "/v1/memories",
        headers=ADA,
        json={"provider": "fixture", "name": "Scratchpad", "description": "Agent scratchpad."},
    )
    assert mem_res.status_code == 200, mem_res.text
    mid = mem_res.json()["id"]

    created = client.post(
        "/v1/harnesses",
        headers=ADA,
        json={"name": "Worker", "base": "claude-code", "system_prompt": "v1"},
    )
    assert created.status_code == 200, created.text
    hid = created.json()["id"]

    attached = client.put(
        f"/v1/harnesses/{hid}/memory",
        headers=ADA,
        json={"memory": {"id": mid}},
    )
    assert attached.status_code == 200, attached.text

    got_before = client.get(f"/v1/harnesses/{hid}", headers=ADA)
    assert got_before.status_code == 200, got_before.text
    body_before = got_before.json()
    assert body_before["memory"] is not None
    assert body_before["memory"]["id"] == mid

    put_before = client.put(
        f"/v1/harnesses/{hid}",
        headers=ADA,
        json={**body_before, "systemPrompt": "v2"},
    )
    assert put_before.status_code == 200, put_before.text
    put_json_before = put_before.json()
    got_after_put = client.get(f"/v1/harnesses/{hid}", headers=ADA).json()
    assert set(put_json_before) == set(got_after_put)
    assert put_json_before["memory"] == got_after_put["memory"]

    deleted = client.delete(f"/v1/memories/{mid}", headers=ADA)
    assert deleted.status_code == 200, deleted.text

    got_deleted = client.get(f"/v1/harnesses/{hid}", headers=ADA)
    assert got_deleted.status_code == 200, got_deleted.text
    got_deleted_json = got_deleted.json()
    assert got_deleted_json["memory"] is None
    assert got_deleted_json["memory_reason"] == "Its memory was deleted."

    put_deleted = client.put(
        f"/v1/harnesses/{hid}",
        headers=ADA,
        json={**got_deleted_json, "systemPrompt": "v3"},
    )
    assert put_deleted.status_code == 200, put_deleted.text
    put_deleted_json = put_deleted.json()
    got_after_deleted_put = client.get(f"/v1/harnesses/{hid}", headers=ADA).json()
    assert set(put_deleted_json) == set(got_after_deleted_put)
    assert put_deleted_json["memory"] is None
    assert put_deleted_json["memory_reason"] == got_after_deleted_put["memory_reason"]
