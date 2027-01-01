"""A harness made on the vimax base has the media server attached when it is made.

ViMax's pictures and clips are tool calls its driver makes on this gateway's media server, so a ViMax
harness without it plans a film and renders none of it. Nothing else attaches the media server to a
harness that was not launched from a kit or built by New setup with the media plugin chosen.

  a vimax harness is made with the media server's entry, the one a kit's launch writes
  what a turn of that harness is handed is what the runner's vimax backend finds, with the turn's credential,
      and the media server answers that credential
  a harness on another base is made as it always was
  an instance with no address an agent could reach it on still makes the harness, without the entry
  it happens when the harness is made and not after: an entry taken out stays out, one switched off stays off
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runner"))

_DATA = tempfile.mkdtemp(prefix="hr-vimaxattach-")
os.environ.update({
    "HR_BACKING": "local", "HR_DATA_DIR": _DATA,
    "HR_SECRET_KEY": "test-passphrase-not-a-real-one",
    "HARNESS_INTERNAL_KEY": "test-internal-key",
    "HARNESS_GLOBAL_TENANT": "global",
    "HARNESS_PUBLIC_BASE_URL": "https://gateway.example",
    "HR_POOL_AUTH": "none",
    "HR_IDENTITY_MODE": "off",
    "HR_MEDIA_SWEEP_S": "3600",
})

import app  # noqa: E402
import vimax_media  # noqa: E402  (the runner's module: what the vimax backend finds the media server with)
from fastapi.testclient import TestClient  # noqa: E402

ORG = "vimaxorg"
HEADERS = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG,
           "x-harness-member": "tester@example.com"}
MEDIA_URL = "https://gateway.example/v1/mcp/media"
ENTRY_ID = "mcp.media"


@pytest.fixture(scope="module")
def client():
    with TestClient(app.app) as c:
        yield c


def _make(client, base: str = "vimax", **body) -> dict:
    r = client.post("/v1/harnesses", json={"name": f"A {base} harness", "base": base, **body}, headers=HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def _stored(hid: str) -> list:
    return json.loads(asyncio.run(app.BACKING.graph.get(hid, label="Harness")).get("mcp_servers") or "[]")


def _media_entries(hid: str) -> list:
    return [e for e in _stored(hid) if str(e.get("id") or "") == ENTRY_ID]


@pytest.mark.parametrize("base", ["vimax", "deeptutor"])
def test_a_harness_whose_base_makes_pictures_is_made_with_the_media_server(client, base):
    hid = _make(client, base)["id"]
    entries = _media_entries(hid)
    assert len(entries) == 1
    e = entries[0]
    assert e["url"] == MEDIA_URL and e["transport"] == "http" and e["enabled"] is True
    assert str(e["auth"]).startswith("vault:")              # a binding to a record, and no secret
    rec = asyncio.run(app._hosted_record(ORG, app._vault_key(e["auth"])))
    assert rec.get("server") == "media" and rec.get("harness") == hid


def test_what_a_turn_is_handed_is_what_the_vimax_backend_finds_and_the_media_server_answers_it(client):
    hid = _make(client)["id"]
    sid = "sess_" + os.urandom(6).hex()
    asyncio.run(app._vg_upsert("HarnessSession", sid, {"tenant": ORG, "status": "idle", "turn_status": "idle",
                                                       "harness_id": hid}))
    v = asyncio.run(app._harness_vertex(hid))
    mcp, *_ = asyncio.run(app._harness_plugins(hid, ORG, hv=v, sid=sid))
    # the gateway says which server this is on the entry: after the runner's relay its address no longer does
    assert [m.get("platform") for m in mcp if m.get("name") == "media"] == ["media"]
    relayed = [{k: v for k, v in m.items() if k not in ("url", "auth", "headers")} | {"url": "http://127.0.0.1:1/hr-mcp-x/mcp"}
               for m in mcp]
    assert vimax_media.find_server(relayed) == {"url": "http://127.0.0.1:1/hr-mcp-x/mcp", "headers": {}}
    found = vimax_media.find_server(mcp)                     # the runner's own reading of a turn's servers
    assert found is not None and found["url"] == MEDIA_URL
    token = found["headers"]["Authorization"]
    assert token.startswith("Bearer hrs_")
    assert app._verify_hosted_cred(token[len("Bearer "):])[:2] == (hid, sid)
    r = client.post("/v1/mcp/media", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                           "params": {"name": "list_capabilities", "arguments": {}}},
                    headers={"authorization": token})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert result.get("isError") is not True, result
    assert "capabilities" in json.loads(result["content"][0]["text"])


@pytest.mark.parametrize("base", ["claude-code", "codex", "hermes"])
def test_a_harness_on_another_base_is_made_as_it_always_was(client, base):
    hid = _make(client, base)["id"]
    assert _media_entries(hid) == [] and _stored(hid) == []


def test_only_a_base_that_says_so_in_the_catalog_gets_it():
    wants = sorted(b for b, row in app._BASE_CATALOG.items() if row.get("media"))
    assert wants == ["deeptutor", "vimax"]


def test_with_no_address_an_agent_could_reach_the_harness_is_still_made_without_it(client, monkeypatch, capsys):
    monkeypatch.setattr(app, "_own_origins", lambda: [])
    made = _make(client)
    assert made["id"] and _media_entries(made["id"]) == []
    assert "media tools not attached to a new vimax harness (gateway_address_not_configured)" in capsys.readouterr().out


def test_the_servers_a_person_names_for_it_are_kept_beside_the_media_server(client):
    hid = _make(client, mcp_servers=[{"name": "weather", "url": "https://mcp.example.com/weather", "transport": "http"}])["id"]
    stored = _stored(hid)
    assert [e.get("name") for e in stored if e.get("id") != ENTRY_ID] == ["weather"]
    assert len(_media_entries(hid)) == 1


def test_it_is_attached_when_the_harness_is_made_and_not_again(client):
    hid = _make(client)["id"]
    assert asyncio.run(app._base_media_attach(ORG, hid)) is False       # already there: left as it is
    assert len(_media_entries(hid)) == 1
    # switched off by its owner: a later look does not switch it back on
    off = [{**e, "enabled": False} if e.get("id") == ENTRY_ID else e for e in _stored(hid)]
    asyncio.run(app._mcp_write(hid, off))
    assert asyncio.run(app._base_media_attach(ORG, hid)) is False
    assert _media_entries(hid)[0]["enabled"] is False
    # taken out by its owner through an update: the update does not put it back
    r = client.put(f"/v1/harnesses/{hid}", json={"name": "A vimax harness", "base": "vimax", "mcp_servers": []}, headers=HEADERS)
    assert r.status_code == 200, r.text
    assert _media_entries(hid) == []
