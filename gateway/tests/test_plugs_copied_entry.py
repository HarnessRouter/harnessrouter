"""A harness whose plugs entry was copied from another harness names that harness's record. Attaching
plugs to it, by hand or because a package it installs requires them, used to write into that record:
the other harness lost the plugs it had (and the second could take its tool list). The attach now
writes to the record only when it is the harness's own, and otherwise gives the harness its own
record and entry; the other harness's record is left exactly as it was.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

ORG = "copiedentryorg"
WS = "default"
HEADERS = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG,
           "x-harness-member": "m@copied", "x-harness-workspace": WS}
PLUGIN_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"


@pytest.fixture(scope="module")
def client():
    with TestClient(gw.app) as c:
        yield c


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(gw, "PLUGS_REGISTRY_URL", "")          # no engine: the local registry answers


def _req(client, method, path, body=None):
    return client.request(method, path, json=body, headers=HEADERS)


def _entry(hid: str) -> dict:
    return next(e for e in gw._mcp_list(asyncio.run(gw._vertex_get(hid))) if e.get("id") == "mcp.plugs")


def _record_of(entry: dict) -> dict:
    return asyncio.run(gw._hosted_record(ORG, gw._vault_key(entry["auth"]))) or {}


def _first(client) -> tuple[str, dict]:
    """Harness A, with two plugs and a narrowed tool list, and its entry."""
    a = _req(client, "POST", "/v1/harnesses", {"name": "First", "base": "claude-code"}).json()["id"]
    r = _req(client, "POST", f"/v1/harnesses/{a}/servers/plugs", {"plugs": ["github", "vercel"], "tools": {"github": ["get_repo"]}})
    assert r.status_code == 200, r.text
    return a, _entry(a)


def _untouched(a: str, a_entry: dict) -> None:
    rec = _record_of(a_entry)
    assert rec["harness"] == a and rec["plugs"] == ["github", "vercel"] and rec["tools_enabled"] == {"github": ["get_repo"]}


def test_attaching_by_hand_to_a_copied_entry_leaves_the_other_harness_record_alone(client, world):
    a, a_entry = _first(client)
    b = _req(client, "POST", "/v1/harnesses", {"name": "Second", "base": "claude-code"}).json()["id"]
    asyncio.run(gw._mcp_write(b, [dict(a_entry)]))
    r = _req(client, "POST", f"/v1/harnesses/{b}/servers/plugs", {"plugs": ["browser"]})
    assert r.status_code == 200, r.text
    _untouched(a, a_entry)
    b_entry = _entry(b)
    assert b_entry["auth"] == f"vault:{gw._hosted_secret_key(b, 'mcp.plugs')}" != a_entry["auth"]
    b_rec = _record_of(b_entry)
    assert b_rec["harness"] == b and b_rec["plugs"] == ["browser"]
    assert len(gw._mcp_list(asyncio.run(gw._vertex_get(b)))) == 1      # one entry: its own, in place of the copy


def test_a_package_that_requires_plugs_on_a_copied_entry_gets_its_own_record_and_no_tool_list(client, world):
    a, a_entry = _first(client)
    manifest = {"$schema": PLUGIN_SCHEMA, "name": "needs-browser", "version": "1.0.0", "requires": {"plugs": ["browser"]}}
    r = _req(client, "POST", "/v1/harnesses", {"name": "Packaged", "base": "claude-code",
                                               "plugins": [{"files": [{"path": "plugin.json", "content": json.dumps(manifest)}]}]})
    assert r.status_code == 200, r.text
    b = r.json()["id"]
    asyncio.run(gw._mcp_write(b, [dict(a_entry)]))                     # its entry replaced by A's
    assert asyncio.run(gw._plugs_ensure_required(ORG, b)) is True
    _untouched(a, a_entry)
    b_rec = _record_of(_entry(b))
    assert b_rec["harness"] == b and b_rec["plugs"] == ["browser"] and "tools_enabled" not in b_rec


def test_a_harness_own_entry_keeps_its_key_and_its_tool_list(client, world):
    a, a_entry = _first(client)
    r = _req(client, "POST", f"/v1/harnesses/{a}/servers/plugs", {"plugs": ["github", "vercel", "browser"],
                                                                 "tools": {"github": ["get_repo"]}})
    assert r.status_code == 200, r.text
    assert _entry(a)["auth"] == a_entry["auth"]
    assert _record_of(a_entry)["plugs"] == ["github", "vercel", "browser"]
