"""The public harness update route, with the local backing and no model calls."""
import asyncio
import json
import os
import sys

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as gw  # noqa: E402
import memory_fixture  # noqa: E402

ORG = "org.harness-patch"
AUTH = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG, "x-harness-member": "ada@example.com"}
MERGE = "application/merge-patch+json"
SERVER = {"name": "tools", "url": "https://tools.example/mcp", "auth": "synthetic-mcp-secret"}
SKILL = [{"path": "SKILL.md", "content": "---\nname: patch-fixture\ndescription: A fixture.\n---\nAn offline skill."}]
PLUGIN = {"files": [{"path": "plugin.json", "content": json.dumps({
    "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
    "name": "fixture", "version": "1.0.0",
})}]}


@pytest.fixture(scope="module")
def client():
    with TestClient(gw.app, headers=AUTH) as c:
        yield c


@pytest.fixture
def harness(client):
    made = client.post("/v1/harnesses", json={
        "name": "original", "base": "hermes", "systemPrompt": "original prompt",
        "env": {"KEEP": "keep", "REMOVE": "remove"}, "disabledTools": ["shell", "web_search"],
        "additionalHeaders": ["X-Test"], "mcpServers": [SERVER], "plugins": [PLUGIN], "memory": "none",
        "skills": [{"name": "patch-fixture", "files": SKILL}],
    })
    assert made.status_code == 200, made.text
    url = f"/v1/harnesses/{made.json()['id']}"
    return url


def stored(url):
    return asyncio.run(gw._vertex_get(url.rsplit("/", 1)[1]))


def test_discovery_advertises_patch(client):
    caps = client.get("/v1/uhp").json()["capabilities"]
    assert caps["harness_patch"] is True
    assert caps["harness_management"] and caps["harness_idempotency"] and caps["input_requests"]


@pytest.mark.parametrize(("field", "media"), [("system_prompt", MERGE), ("systemPrompt", "application/json")])
def test_prompt_edit_preserves_configuration(client, harness, monkeypatch, field, media):
    hid = stored(harness)["id"]
    monkeypatch.setitem(gw.memory_plane.PROVIDERS, "patch-fixture", memory_fixture.FixtureProvider())
    made = client.post("/v1/memories", json={"name": "Patch memory", "provider": "patch-fixture"})
    assert made.status_code == 200, made.text
    attached = client.put(f"{harness}/memory", json={"memory": {"id": made.json()["id"]}})
    assert attached.status_code == 200, attached.text
    before = client.get(harness)
    row = stored(harness)
    assert before.json()["memory"]["id"] == made.json()["id"]
    assert any(gw._is_memories_entry(s) for s in json.loads(row["mcp_servers"]))
    ref = before.json()["mcpServers"][0]["auth"]
    assert ref.startswith("vault:")
    assert before.json()["plugins"][0]["blob"]

    async def no_new_blob(*args, **kwargs):
        pytest.fail("a prompt edit stored a plugin package again")

    monkeypatch.setattr(gw, "_blob_put", no_new_blob)
    got = client.patch(harness, content=json.dumps({field: "edited"}),
                       headers={"Content-Type": media, "If-Match": before.headers["etag"]})
    assert got.status_code == 200, got.text
    assert got.json() == {**before.json(), "systemPrompt": "edited"}
    assert SERVER["auth"] not in got.text
    assert got.headers["etag"] != before.headers["etag"]
    after = client.get(harness)
    assert after.json() == got.json()
    assert after.headers["etag"] == got.headers["etag"]
    new_row = stored(harness)
    assert new_row["id"] == hid
    assert {k: v for k, v in new_row.items() if k not in {"system_prompt", "updated_at"}} == {
        k: v for k, v in row.items() if k not in {"system_prompt", "updated_at"}
    }


def test_merge_and_clear_members(client, harness):
    r = client.patch(harness, json={
        "env": {"Added_Key": "added", "REMOVE": None},
        "disabledTools": ["new"], "mcp_servers": [{"name": "replacement", "url": "https://other.example/mcp"}],
        "plugins": [], "skills": [], "additionalHeaders": [], "systemPrompt": None,
    })
    assert r.status_code == 200, r.text
    assert r.json()["env"] == {"KEEP": "keep", "Added_Key": "added"}
    assert r.json()["disabledTools"] == ["new"]
    assert [s["name"] for s in r.json()["mcpServers"]] == ["replacement"]
    assert r.json()["plugins"] == r.json()["skills"] == r.json()["additionalHeaders"] == []
    assert r.json().get("systemPrompt") in (None, "")


def test_patches_from_the_same_snapshot_write_only_their_named_fields(client, harness, monkeypatch):
    hid = stored(harness)["id"]
    upsert = gw._vg_upsert
    writes = []

    async def concurrent_patches():
        ready = asyncio.Event()

        async def wait_for_both(label, key, props, **kwargs):
            if label == "Harness" and key == hid:
                writes.append(set(props) - {"updated_at"})
                if len(writes) == 2:
                    ready.set()
                await asyncio.wait_for(ready.wait(), timeout=5)
            return await upsert(label, key, props, **kwargs)

        monkeypatch.setattr(gw, "_vg_upsert", wait_for_both)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gw.app),
                                     base_url="http://testserver", headers=AUTH) as api:
            return await asyncio.gather(api.patch(harness, json={"name": "new name"}),
                                        api.patch(harness, json={"systemPrompt": "new prompt"}))

    first, second = asyncio.run(concurrent_patches())
    assert first.status_code == second.status_code == 200
    assert {frozenset(written) for written in writes} == {frozenset({"name"}), frozenset({"system_prompt"})}
    read = client.get(harness).json()
    assert read["name"] == "new name" and read["systemPrompt"] == "new prompt"


@pytest.mark.parametrize(("patch", "status", "code", "param"), [
    ({"systemPrompt": "a", "system_prompt": "b"}, 400, "invalid_input", "systemPrompt"),
    *[({k: None}, 400, "invalid_input", p) for k, p in [
        ("id", "id"), ("object", "object"), ("createdAt", "createdAt"), ("created_at", "createdAt"),
        ("workspace", "workspace"), ("member", "member"), ("kit", "kit"), ("notLoaded", "notLoaded"),
        ("not_loaded", "notLoaded"), ("memories", "memories"), ("memory", "memory"), ("name", "name"),
        ("source", "source"), ("memoryHint", "memoryHint"),
    ]],
    ({"base": "codex"}, 409, "harness_mismatch", "base"),
    ({"base": None}, 409, "harness_mismatch", "base"),
    *[(v, 400, "invalid_input", "body") for v in [[], "string", 1, True, None]],
])
def test_rejected_patch_writes_nothing(client, harness, patch, status, code, param):
    row = stored(harness)
    r = client.patch(harness, content=json.dumps(patch), headers={"Content-Type": MERGE})
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code
    assert r.json()["error"]["param"] == param
    assert stored(harness) == row


@pytest.mark.parametrize("edit", [
    {"maxStep": {}}, {"instructions": "task only"}, {"instructions": None}, {"unknown_patch_field": None},
])
def test_invalid_merge_uses_put_validation(client, harness, edit):
    row = stored(harness)
    baseline = client.get(harness).json()
    put = client.put(harness, json={**baseline, **edit})
    patch = client.patch(harness, json=edit)
    assert patch.status_code == put.status_code == 422
    assert patch.json() == put.json()
    assert stored(harness) == row


@pytest.mark.parametrize("env_patch", [{}, {"MISSING": None}])
def test_empty_env_edit_keeps_variables(client, harness, env_patch):
    before = client.get(harness)
    patched = client.patch(harness, json={"env": env_patch})
    assert patched.status_code == 200, patched.text
    assert patched.json()["env"] == before.json()["env"]
    assert patched.headers["etag"] == before.headers["etag"]


def test_invalid_env_edit_keeps_the_existing_plugin_package(client, harness):
    before = stored(harness)
    path = f"{harness}/plugins/fixture/files"
    original = client.get(path)
    assert original.status_code == 200, original.text

    refused = client.patch(harness, json={"env": {"INVALID-NAME": "value"}, "plugins": []})
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "invalid_env_name"
    assert stored(harness) == before
    after = client.get(path)
    assert after.status_code == 200 and after.json() == original.json()


def test_invalid_plugin_edit_creates_neither_mcp_secret_nor_skill_blob(client, harness, monkeypatch):
    before = stored(harness)
    written = []

    def record_write(name):
        original = getattr(gw, name)

        async def write(*args, **kwargs):
            written.append(name)
            return await original(*args, **kwargs)

        monkeypatch.setattr(gw, name, write)

    for name in ("_mcp_secret_store", "_mcp_refs_apply", "_blob_put"):
        record_write(name)
    refused = client.patch(harness, json={
        "mcpServers": [{**SERVER, "auth": "new-synthetic-secret"}],
        "skills": [{"name": "large-patch-skill", "files": [
            {"path": "SKILL.md", "content": "skill\n" + "x" * gw._SKILL_INLINE_MAX},
        ]}],
        "plugins": ["invalid"],
    })
    assert refused.status_code == 400 and refused.json()["error"]["param"] == "plugins"
    assert stored(harness) == before
    assert written == []


def test_failed_patch_graph_write_keeps_the_existing_plugin_package(client, harness, monkeypatch):
    before = stored(harness)

    async def unavailable(*args, **kwargs):
        raise OSError("synthetic graph outage")

    monkeypatch.setattr(gw.BACKING.graph, "upsert", unavailable)
    refused = client.patch(harness, json={"plugins": []})
    assert refused.status_code == 502, refused.text
    assert stored(harness) == before
    assert client.get(f"{harness}/plugins/fixture/files").status_code == 200


def test_plugin_only_patch_checks_collisions_with_the_hidden_memories_server(client, harness):
    row = stored(harness)
    servers = json.loads(row["mcp_servers"])
    servers.append({**gw._MEMORIES_ENTRY, "url": "https://gateway.example/v1/mcp/memories"})
    asyncio.run(gw._vg_upsert("Harness", row["id"], {"mcp_servers": json.dumps(servers)}))
    before = stored(harness)
    assert [s["name"] for s in client.get(harness).json()["mcpServers"]] == ["tools"]

    files = [*PLUGIN["files"], {"path": "mcp.json", "content": json.dumps({
        "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
        "mcpServers": {"memories": {"type": "stdio", "command": "fixture"}},
    })}]
    refused = client.patch(harness, json={"plugins": [{"files": files}]})
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "plugin_conflict"
    assert stored(harness) == before


@pytest.mark.parametrize("raw", ['{"name":"stale"}', '{"base":null}', '[', 'null', '{}'])
def test_stale_precondition_precedes_body_and_writes_nothing(client, harness, raw, monkeypatch):
    old = client.get(harness)
    assert client.put(harness, json={**old.json(), "name": "newer"}).status_code == 200
    row = stored(harness)

    async def no_write(*args, **kwargs):
        pytest.fail("a stale PATCH entered the update pipeline")

    for name in ("_vg_upsert", "_plugins_prepare", "_mcp_secret_store"):
        monkeypatch.setattr(gw, name, no_write)
    monkeypatch.setattr(gw.Request, "json", no_write)
    r = client.patch(harness, content=raw, headers={"If-Match": old.headers["etag"], "Content-Type": MERGE})
    assert r.status_code == 412, r.text
    assert r.json()["error"]["code"] == "precondition_failed"
    assert stored(harness) == row


def test_empty_patch_keeps_etag_and_avoids_update_pipeline(client, harness, monkeypatch):
    before = client.get(harness)
    row = stored(harness)

    async def no_write(*args, **kwargs):
        pytest.fail("an empty PATCH entered the update pipeline")

    for name in ("_vg_upsert", "_plugins_prepare", "_mcp_secret_store"):
        monkeypatch.setattr(gw, name, no_write)
    r = client.patch(harness, json={}, headers={"If-Match": before.headers["etag"]})
    assert r.status_code == 200, r.text
    assert r.json() == before.json()
    assert r.headers["etag"] == before.headers["etag"]
    assert stored(harness) == row


@pytest.fixture
def legacy_mcp(harness):
    row = stored(harness)
    server = {**SERVER, "headers": {"X-Mcp-Token": "synthetic-legacy-header"}}
    asyncio.run(gw._vg_upsert("Harness", row["id"], {"mcp_servers": json.dumps([server])}))
    return server


@pytest.mark.parametrize("patch", [{}, {"name": "renamed"}])
def test_patch_migrates_legacy_mcp_credentials_and_returns_the_get_view(
    client, harness, legacy_mcp, patch, monkeypatch, capsys,
):
    before = stored(harness)
    r = client.patch(harness, json=patch)
    assert r.status_code == 200, r.text
    after = stored(harness)
    (server,) = json.loads(after["mcp_servers"])
    assert r.json()["mcpServers"] == [server]
    token = legacy_mcp["auth"]
    header = legacy_mcp["headers"]["X-Mcp-Token"]
    log = capsys.readouterr()
    use = gw._mcp_use_of_url(legacy_mcp["url"])
    for literal, ref in ((token, server["auth"]), (header, server["headers"]["X-Mcp-Token"])):
        assert ref.startswith("vault:")
        assert literal not in r.text and literal not in after["mcp_servers"]
        assert literal not in log.out and literal not in log.err
        assert asyncio.run(gw._resolve_mcp_auth(ORG, ref, use=use, ws=after["workspace"])) == literal
    assert after["name"] == patch.get("name", before["name"])
    if not patch:
        assert after == {**before, "mcp_servers": after["mcp_servers"]}
    assert r.headers["etag"] == f'"{gw._harness_version(after)}"'

    async def no_reseal(*args, **kwargs):
        pytest.fail("already migrated credentials were stored again")

    monkeypatch.setattr(gw, "_mcp_secret_store", no_reseal)
    read = client.get(harness)
    assert read.json() == r.json() and read.headers["etag"] == r.headers["etag"]
    again = client.patch(harness, json={}, headers={"If-Match": r.headers["etag"]})
    assert again.status_code == 200 and again.json() == r.json()
    assert again.headers["etag"] == r.headers["etag"] and stored(harness) == after


def test_patch_checks_if_match_against_the_migrated_record(client, harness, legacy_mcp):
    before = stored(harness)
    old_tag = f'"{gw._harness_version(before)}"'
    refused = client.patch(harness, json={"name": "stale edit"}, headers={"If-Match": old_tag})
    assert refused.status_code == 412, refused.text
    assert refused.json()["error"]["code"] == "precondition_failed"

    migrated = stored(harness)
    assert migrated["mcp_servers"] != before["mcp_servers"]
    assert migrated == {**before, "mcp_servers": migrated["mcp_servers"]}
    assert legacy_mcp["auth"] not in migrated["mcp_servers"] and legacy_mcp["auth"] not in refused.text
    read = client.get(harness)
    assert read.headers["etag"] == f'"{gw._harness_version(migrated)}"' and read.headers["etag"] != old_tag
    retried = client.patch(harness, json={"name": "fresh edit"}, headers={"If-Match": read.headers["etag"]})
    assert retried.status_code == 200 and retried.json()["name"] == "fresh edit"
    assert stored(harness)["mcp_servers"] == migrated["mcp_servers"]


@pytest.mark.parametrize("deleted", [False, True])
def test_public_updates_match_get_live_memory_view(client, harness, monkeypatch, deleted):
    monkeypatch.setitem(gw.memory_plane.PROVIDERS, "patch-fixture", memory_fixture.FixtureProvider())
    made = client.post("/v1/memories", json={"name": "Live memory", "provider": "patch-fixture"})
    assert made.status_code == 200, made.text
    mid = made.json()["id"]
    attached = client.put(f"{harness}/memory", json={"memory": {"id": mid}})
    assert attached.status_code == 200, attached.text
    if deleted:
        removed = client.delete(f"/v1/memories/{mid}")
        assert removed.status_code == 200, removed.text

    read = client.get(harness)
    if deleted:
        assert read.json()["memory"] is None and read.json()["memory_reason"] == "Its memory was deleted."
    else:
        assert read.json()["memory"]["id"] == mid
    put = client.put(harness, json={**read.json(), "systemPrompt": "PUT edit"}, headers={"If-Match": read.headers["etag"]})
    assert put.status_code == 200, put.text
    after_put = client.get(harness)
    assert put.json() == after_put.json() and put.headers["etag"] == after_put.headers["etag"]
    patch = client.patch(harness, json={"systemPrompt": "PATCH edit"}, headers={"If-Match": put.headers["etag"]})
    assert patch.status_code == 200, patch.text
    after_patch = client.get(harness)
    assert patch.json() == {**put.json(), "systemPrompt": "PATCH edit"} == after_patch.json()
    assert patch.headers["etag"] == after_patch.headers["etag"]


def test_same_base_is_allowed_and_put_still_replaces(client, harness):
    r = client.patch(harness, json={"base": "hermes", "name": "renamed"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "renamed" and r.json()["systemPrompt"] == "original prompt"
    put = client.put(harness, json={"base": "hermes", "name": "replaced"})
    assert put.status_code == 200, put.text
    assert put.json()["systemPrompt"] == "" and put.json()["env"] == {} and put.json()["plugins"] == []


def test_authentication_and_resource_scope_precede_the_patch_body(client, harness):
    with TestClient(gw.app) as anonymous:
        assert anonymous.patch(harness, content="{").status_code == 401
    assert client.patch("/v1/harnesses/chrn_missing", content="{").status_code == 404
    assert client.patch(harness, content="{", headers={"x-harness-org": "org.outside"}).status_code == 404


def test_api_key_held_to_another_workspace_cannot_patch(client, harness, monkeypatch):
    async def resolve_key(token):
        assert token == "test-scoped-key"
        return {"org": ORG, "workspace": "another-workspace", "via": "api_key"}

    monkeypatch.setattr(gw, "_key_principal", resolve_key)
    row = stored(harness)
    with TestClient(gw.app) as scoped:
        r = scoped.patch(harness, headers={"Authorization": "Bearer test-scoped-key"}, json={"name": "outside"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "harness_not_found"
    assert stored(harness) == row


def test_calibration_credential_has_the_same_update_scope_as_put(client, harness):
    token = gw._mint_calibration_token("sess_patch", ORG, stored(harness)["id"], 60)
    with TestClient(gw.app, headers={"Authorization": f"Bearer {token}"}) as calibrator:
        denied = calibrator.patch(harness, json={"calibrates": "chrn_other"})
        assert denied.status_code == 403 and denied.json()["error"]["param"] == "calibrates"
        assert calibrator.patch("/v1/harnesses/chrn_other", json={}).status_code == 403
        updated = calibrator.patch(harness, json={"systemPrompt": "calibrated"})
        assert updated.status_code == 200 and updated.json()["systemPrompt"] == "calibrated"


def test_merge_copies_nested_objects_and_replaces_arrays():
    target = {"custom": {"leave_me": {"keep": "same", "drop": "old"}, "array": [1, 2]}}
    updated = gw._json_merge_patch(target, {"custom": {"leave_me": {"drop": None, "Add_Key": 3}, "array": [4]}})
    assert updated == {"custom": {"leave_me": {"keep": "same", "Add_Key": 3}, "array": [4]}}
    assert target == {"custom": {"leave_me": {"keep": "same", "drop": "old"}, "array": [1, 2]}}


def test_ask_user_patch_preserves_omitted_setting_and_clears_to_default(client, harness):
    changed = client.patch(harness, json={"askUser": False})
    assert changed.status_code == 200 and changed.json()["askUser"] is False
    renamed = client.patch(harness, json={"name": "autonomous"})
    assert renamed.status_code == 200 and renamed.json()["askUser"] is False
    cleared = client.patch(harness, json={"ask_user": None}, headers={"If-Match": renamed.headers["etag"]})
    assert cleared.status_code == 200 and cleared.json()["askUser"] is True
    assert cleared.headers["etag"] != renamed.headers["etag"]
    assert client.get(harness).json() == cleared.json()


def test_patch_realtime_context_settings_are_checked_and_can_be_cleared(client, monkeypatch):
    async def offered_brains():
        return ["openai/test-brain"]

    monkeypatch.setattr(gw, "_realtime_brains", offered_brains)
    made = client.post("/v1/harnesses", json={
        "name": "Voice", "base": "realtime", "brainModel": "openai/test-brain",
        "whenContextIsFull": "drop_oldest", "contextWindowTokens": 128000,
        "contextReservePercent": 25, "contextTargetPercent": 50,
    })
    assert made.status_code == 200, made.text
    path = f"/v1/harnesses/{made.json()['id']}"
    before = client.get(path)
    invalid = client.patch(path, json={"contextReservePercent": 60})
    assert invalid.status_code == 422, invalid.text
    assert client.get(path).json() == before.json()
    cleared = client.patch(path, json={"brainModel": None, "whenContextIsFull": None,
                                       "contextWindowTokens": None, "contextReservePercent": None},
                           headers={"If-Match": before.headers["etag"]})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json() == {**before.json(), "brainModel": None, "whenContextIsFull": None,
                              "contextWindowTokens": None, "contextReservePercent": None}
    assert cleared.headers["etag"] != before.headers["etag"]
    assert client.get(path).json() == cleared.json()
