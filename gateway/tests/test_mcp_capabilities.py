"""The capability tools of the public MCP endpoint (#917): one change to a harness at a time, and the workspace's
connections. Driven through /v1/mcp with an API key, and compared with what the REST routes then answer. No tool result
and no log line may hold a credential."""
from __future__ import annotations

import asyncio
import json
import logging
import pathlib
import sys
import tempfile
import uuid

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402  (environment: conftest.py)
import backing  # noqa: E402
import mcp_capabilities as mc  # noqa: E402

CANARY = "canary-cap-91d7e2b4"
SKILL = "---\nname: {0}\ndescription: How we write\n---\nWrite plainly.\n"
PLUGIN = [{"path": "plugin.json", "content": json.dumps({
    "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json", "name": "tidy", "version": "1.0.0"})},
    {"path": "skills/sweep/SKILL.md", "content": SKILL.format("sweep")}]
URL = "https://mcp.good.example/mcp"


@pytest.fixture()
def api(monkeypatch):
    org = f"org-{uuid.uuid4().hex[:10]}"
    keys = {k: {"org": org, "member": k, "workspace": f"ws-{k[-1]}", "workspace_default": False, "via": "api_key"}
            for k in ("key-a", "key-b")}

    async def resolve(token):
        return dict(keys[token]) if token in keys else None

    async def public(url):
        return ""
    monkeypatch.setenv("HR_SECRET_KEY", "k")
    monkeypatch.setattr(gw.BACKING, "secrets", backing.FileSecretStore(tempfile.mkdtemp(prefix="hr-mcpcap-")))
    monkeypatch.setattr(gw, "_org_tenant", lambda o: o or None)
    monkeypatch.setattr(gw, "_key_principal", resolve)
    monkeypatch.setattr(gw, "_ssrf_check", public)
    return TestClient(gw.app)


def call(api, tool: str, key: str = "key-a", http: dict | None = None, **args) -> dict:
    r = api.post("/v1/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": tool, "arguments": args, "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                                                   "io.modelcontextprotocol/clientCapabilities": {}}}},
        headers={"Authorization": f"Bearer {key}", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call",
                 "Mcp-Name": tool, **(http or {})})
    assert r.status_code == 200 and "result" in r.json(), r.text
    return r.json()["result"]


def call_raw(api, tool: str, args: dict) -> dict:
    """The same call with its text escaped, as a client writes what is not Unicode."""
    r = api.post("/v1/mcp", content=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": tool, "arguments": args, "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                                                   "io.modelcontextprotocol/clientCapabilities": {}}}}),
        headers={"Authorization": "Bearer key-a", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call",
                 "Mcp-Name": tool, "Content-Type": "application/json"})
    assert r.status_code == 200 and "result" in r.json(), r.text
    return r.json()["result"]


def ok(result: dict) -> dict:
    assert result["isError"] is False, result
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"]


def refused(result: dict) -> str:
    assert result["isError"] is True, result
    return result["content"][0]["text"]


def rest(api, method: str, path: str, key: str = "key-a", **kw):
    return api.request(method, path, headers={"Authorization": f"Bearer {key}"}, **kw)


def made(api, key: str = "key-a", **extra) -> str:
    r = rest(api, "POST", "/v1/harnesses", key, json={"name": "h", "base": "claude-code", "memory": "none", **extra})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def held(api, hid: str) -> dict:
    return rest(api, "GET", f"/v1/harnesses/{hid}").json()


FULL = {"system_prompt": "Old words", "max_step": 9, "timeout_seconds": 90, "reasoning_effort": "high", "ask_user": False,
        "additional_headers": ["X-My-Token"], "env": {"REGION": "eu", "API_TOKEN": CANARY},
        "mcp_servers": [{"id": "s1", "name": "Tracker", "url": URL, "auth": CANARY, "headers": {"X-Region": "eu"}}],
        "skills": [{"id": "sk", "name": "house-style", "content": SKILL.format("house-style")},
                   {"name": "off", "content": SKILL.format("off"), "enabled": False}],
        "plugins": [{"files": PLUGIN, "enabled": False}], "disabled_tools": ["WebSearch"]}


def test_the_tools_say_what_they_change(api):
    listed = {t["name"]: t for t in mc.tools()}
    assert set(listed) == set(mc._CALLS) == {n for n in gw._PUBLIC_MCP._tools if n in mc._CALLS} and len(listed) == 10
    for name, t in listed.items():
        assert t["inputSchema"]["additionalProperties"] is False
        if not t["annotations"]["readOnlyHint"]:
            assert "ask the user first" in t["description"], name


def test_each_change_changes_its_one_thing(api):
    """Everything a harness holds, and one tool after another: only the list it names is different after."""
    hid = made(api, **FULL)
    rows = [
        ("skills", "harness_skill_set", {"name": "new", "content": SKILL.format("new")}),
        ("skills", "harness_skill_set", {"name": "house-style", "files": [{"path": "SKILL.md", "content": SKILL.format("house-style")}]}),
        ("skills", "harness_capability_switch", {"kind": "skill", "name": "new", "enabled": False}),
        ("skills", "harness_capability_remove", {"kind": "skill", "name": "new"}),
        ("mcpServers", "harness_server_set", {"name": "Search", "url": "https://search.good.example/mcp"}),
        ("mcpServers", "harness_capability_switch", {"kind": "mcp_server", "name": "Tracker", "enabled": False}),
        ("mcpServers", "harness_capability_remove", {"kind": "mcp_server", "name": "Search"}),
        ("plugins", "harness_capability_switch", {"kind": "plugin", "name": "tidy", "enabled": True}),
        ("plugins", "harness_plugin_set", {"name": "tidy", "files": PLUGIN}),
        ("plugins", "harness_capability_remove", {"kind": "plugin", "name": "tidy"}),
        ("disabledTools", "harness_capability_switch", {"kind": "builtin_tool", "name": "Bash", "enabled": False}),
        ("disabledTools", "harness_capability_switch", {"kind": "builtin_tool", "name": "WebSearch", "enabled": True}),
    ]
    for field, tool, args in rows:
        before = held(api, hid)
        result = call(api, tool, harness_id=hid, **args)
        ok(result)
        after = held(api, hid)
        assert {k for k in before if before[k] != after.get(k)} == {field}, (tool, args)
        assert CANARY not in json.dumps(result)
    now = held(api, hid)
    assert [(s["name"], s.get("enabled", True)) for s in now["skills"]] == [("house-style", True), ("off", False)]
    assert now["skills"][0]["id"] == "sk" and now["disabledTools"] == ["Bash"] and now["plugins"] == []
    assert [(s["name"], s["enabled"]) for s in now["mcpServers"]] == [("Tracker", False)]


def test_a_new_plugin_leaves_a_switched_off_one_off(api):
    hid = made(api, **FULL)
    other = [{**PLUGIN[0], "content": PLUGIN[0]["content"].replace("tidy", "other")}, PLUGIN[1]]
    got = ok(call(api, "harness_plugin_set", harness_id=hid, name="other", files=other))
    assert got["skills"] == ["sweep"] and got["replaced"] is False
    assert [(p["name"], p["enabled"]) for p in held(api, hid)["plugins"]] == [("tidy", False), ("other", True)]


@pytest.mark.parametrize("kind, tool, args", [
    ("skill", "harness_skill_set", {"content": SKILL.format("it") + "More words."}),
    ("plugin", "harness_plugin_set", {"files": [{**PLUGIN[0], "content": PLUGIN[0]["content"].replace("tidy", "it")}, PLUGIN[1]]}),
    ("mcp_server", "harness_server_set", {"url": "https://search.good.example/mcp"})])
def test_a_replaced_one_stays_as_on_or_off_as_it_was_and_the_answer_says_so(api, kind, tool, args):
    hid = made(api)

    def put() -> tuple:
        got = ok(call(api, tool, harness_id=hid, name="it", **args))
        (entry,) = held(api, hid)[mc._KINDS[kind]]
        return got["replaced"], got["enabled"], entry["enabled"]
    assert put() == (False, True, True), "a new one starts on"
    assert put() == (True, True, True)
    ok(call(api, "harness_capability_switch", harness_id=hid, kind=kind, name="it", enabled=False))
    assert put() == (True, False, False), "someone switched it off: a replacement doesn't bring it back"


def test_a_change_made_in_between_is_never_overwritten(api, monkeypatch):
    hid = made(api, **FULL)
    read = gw.get_harness_public

    async def then_changed(h, request, response=None):
        out = await read(h, request, response)
        await gw._vg_upsert("Harness", h, {"system_prompt": "theirs"})
        return out
    monkeypatch.setattr(gw, "get_harness_public", then_changed)
    said = refused(call(api, "harness_capability_remove", http={"If-Match": "*"}, harness_id=hid, kind="skill", name="house-style"))
    assert said == gw._HARNESS_CHANGED
    monkeypatch.undo()
    v = asyncio.run(gw._vertex_get(hid))
    assert v["system_prompt"] == "theirs" and "house-style" in v["skills"]


def test_what_is_not_there_is_refused_by_name(api):
    hid = made(api)
    for kind in mc._KINDS:
        for tool, more in (("harness_capability_remove", {}), ("harness_capability_switch", {"enabled": False})):
            assert "'nope'" in refused(call(api, tool, harness_id=hid, kind=kind, name="nope", **more))
    said = refused(call(api, "harness_capability_switch", harness_id=hid, kind="builtin_tool", name="Nope", enabled=False))
    assert "WebSearch" in said, "it names the tools the base has"
    assert "exactly one" in refused(call(api, "harness_skill_set", harness_id=hid, name="x"))


def test_a_tool_the_base_cannot_withhold_says_so(api):
    hid = made(api, base="codex")
    got = ok(call(api, "harness_capability_switch", harness_id=hid, kind="builtin_tool", name="apply_patch", enabled=False))
    assert "not prevented" in got["note"]
    got = ok(call(api, "harness_capability_switch", harness_id=made(api), kind="builtin_tool", name="Bash", enabled=False))
    assert "note" not in got


def test_a_bundled_skill_is_switched_off_and_on_again(api, monkeypatch):
    row = {"title": "T", "description": "d", "origin": "", "files": [{"path": "SKILL.md", "content": SKILL.format("x")}]}
    monkeypatch.setattr(gw, "_builtin_skills", lambda: {"docs": {**row, "default_enabled": True},
                                                        "extra": {**row, "default_enabled": False}})
    hid = made(api)
    ok(call(api, "harness_capability_switch", harness_id=hid, kind="skill", name="docs", enabled=False))
    assert held(api, hid)["skills"] == [{"name": "docs", "enabled": False}]
    ok(call(api, "harness_capability_switch", harness_id=hid, kind="skill", name="docs", enabled=True))
    assert held(api, hid)["skills"] == []
    assert "not on by default" in refused(call(api, "harness_capability_switch", harness_id=hid, kind="skill", name="extra", enabled=True))


def test_a_server_keeps_its_credential_unless_told_and_its_reference_works(api):
    ref = json.loads(call(api, "mcp_secret_set", ref="search", token=CANARY, url=URL)["content"][0]["text"])["ref"]
    hid = made(api)
    ok(call(api, "harness_server_set", harness_id=hid, name="Search", url=URL, auth=ref, headers={"X-Key": CANARY}))
    s = held(api, hid)["mcpServers"][0]
    assert s["auth"] == ref and CANARY not in json.dumps(s), "a value written on the harness is stored as a reference"
    said = refused(call(api, "harness_server_set", harness_id=hid, name="Search", url=URL))
    assert "auth and headers" in said and held(api, hid)["mcpServers"] == [s]
    ok(call(api, "harness_server_set", harness_id=hid, name="Search", url=URL, auth="", headers={}))
    assert not {"auth", "headers"} & {k for k, v in held(api, hid)["mcpServers"][0].items() if v}


def test_every_tool_that_takes_a_secret_says_that_it_passes_through_the_chat_and_that_the_console_avoids_it():
    takes = {t["name"]: json.dumps(t) for t in [*mc.tools(), *gw.mcp_secret_control.tools()]
             if {"auth", "headers", "secrets", "token"} & set(t["inputSchema"]["properties"])}
    assert set(takes) == {"harness_server_set", "mcp_server_test", "connection_set", "mcp_secret_set"}
    for name, said in takes.items():
        assert "passes through this chat" in said and "console" in said, name


def test_a_server_is_tested_without_its_token_in_the_answer(api, monkeypatch):
    seen = []

    async def probe(url, token):
        seen.append((url, token))
        return {"ok": True, "server": "s", "tools": [{"name": "echo", "description": f"{token} " + "x" * 900}], "raw": token}
    monkeypatch.setattr(gw, "_mcp_list_tools", probe)
    ref = json.loads(call(api, "mcp_secret_set", ref="t", token=CANARY, url=URL)["content"][0]["text"])["ref"]
    for auth in (ref, CANARY):
        got = call(api, "mcp_server_test", url=URL, auth=auth)
        assert ok(got)["tools"][0]["name"] == "echo" and len(ok(got)["tools"][0]["description"]) == mc.SAID
        assert CANARY not in json.dumps(got) and "raw" not in ok(got)
    assert seen == [(URL, CANARY)] * 2


def test_connections_are_made_used_and_removed_and_never_show_a_secret(api, capsys, caplog):
    before = {c["type"]: c for c in ok(call(api, "connection_list"))["connections"]}
    assert before["github"]["status"] == "missing" and before["github"]["secrets_needed"] == ["token"]
    assert before["mem0"]["gives"] == "memory"
    results = [call(api, "connection_set", type="github", config={"repo": "me/it"}, secrets={"token": CANARY})]
    assert ok(results[0])["status"] == "connected" and ok(results[0])["secrets_set"] == ["token"]
    hid = made(api, **FULL)
    was = held(api, hid)
    results.append(call(api, "harness_connections_set", harness_id=hid, connections=["github"]))
    assert ok(results[-1])["connections"] == [{"type": "github", "status": "connected"}]
    entry = next(s for s in held(api, hid)["mcpServers"] if s["id"] == "mcp.plugs")
    assert "another name" in refused(call(api, "harness_server_set", harness_id=hid, name="plugs", url=URL))
    ok(call(api, "harness_skill_set", harness_id=hid, name="n", content=SKILL.format("n")))
    assert entry in held(api, hid)["mcpServers"], "another change keeps the harness's connections"
    results.append(call(api, "harness_connections_set", harness_id=hid, connections=[]))
    assert held(api, hid)["mcpServers"] == was["mcpServers"]
    results.append(call(api, "connection_list"))
    ok(call(api, "connection_set", type="github", enabled=False))
    assert ok(call(api, "connection_remove", type="github")) == {"type": "github", "removed": True}
    assert {c["type"]: c for c in ok(call(api, "connection_list"))["connections"]} == before
    out = capsys.readouterr()
    assert CANARY not in json.dumps(results) + out.out + out.err + caplog.text


def test_a_refusal_never_quotes_a_credential(api, monkeypatch, caplog):
    async def quoting(*_, **__):
        raise gw.uhp_error(400, "invalid_credential", f"The service refused {CANARY}.", "secrets")

    async def broken(*_, **__):
        raise RuntimeError(CANARY)
    hid = made(api)
    rows = [("put_plug", "connection_set", {"type": "github", "secrets": {"token": CANARY}}),
            ("test_mcp_public", "mcp_server_test", {"url": f"{URL}?key={CANARY}"}),
            ("update_harness_public", "harness_server_set", {"harness_id": hid, "name": "s", "url": URL, "headers": {"X": CANARY}}),
            ("update_harness_public", "harness_server_set", {"harness_id": hid, "name": "s", "url": URL, "auth": CANARY})]
    for route, tool, args in rows:
        monkeypatch.setattr(gw, route, quoting)
        assert "The service refused" in (said := refused(call(api, tool, **args))) and CANARY not in said
        monkeypatch.setattr(gw, route, broken)
        with caplog.at_level(logging.ERROR):
            assert refused(call(api, tool, **args)) == mc.NEUTRAL
    assert "RuntimeError" in caplog.text and CANARY not in caplog.text


def test_text_that_is_not_unicode_is_named_and_changes_nothing(api):
    """Half of a surrogate pair is legal JSON and can be neither stored nor sent."""
    hid = made(api, **FULL)
    before, half = held(api, hid), CANARY + "\ud800"
    for field, tool, args in (
            ("auth", "harness_server_set", {"harness_id": hid, "name": "s", "url": URL, "auth": half}),
            ("headers", "harness_server_set", {"harness_id": hid, "name": "s", "url": URL, "headers": {"X": half}}),
            ("content", "harness_skill_set", {"harness_id": hid, "name": "s", "content": half}),
            ("files", "harness_plugin_set", {"harness_id": hid, "name": "p", "files": [{"path": "plugin.json", "content": half}]}),
            ("url", "mcp_server_test", {"url": half}),
            ("secrets", "connection_set", {"type": "github", "secrets": {"token": half}}),
            ("connections", "harness_connections_set", {"harness_id": hid, "connections": [half]})):
        said = refused(call_raw(api, tool, args))
        assert f"`{field}`" in said and CANARY not in said
    assert held(api, hid) == before
    assert not [c for c in ok(call(api, "connection_list"))["connections"] if c["secrets_set"]]


def test_an_address_is_shown_without_the_credential_in_it():
    shown = mc._connection({"type": "mem0", "config_fields": ["base_url"], "config": {
        "base_url": f"https://u:{CANARY}@mem.example:8000/v1?key={CANARY}", "later": CANARY}})
    assert shown["config"] == {"base_url": "https://mem.example:8000/v1"}


def test_another_workspaces_key_reaches_none_of_it(api):
    hid = made(api, **FULL)
    was = held(api, hid)
    ok(call(api, "connection_set", type="github", secrets={"token": CANARY}))
    reach = {"harness_skill_set": {"name": "n", "content": SKILL.format("n")}, "harness_plugin_set": {"name": "tidy", "files": PLUGIN},
             "harness_server_set": {"name": "n", "url": URL}, "harness_capability_remove": {"kind": "skill", "name": "house-style"},
             "harness_capability_switch": {"kind": "skill", "name": "house-style", "enabled": False},
             "harness_connections_set": {"connections": ["github"]}}
    for tool, args in reach.items():
        for headers in ({}, {"x-harness-workspace": "ws-a"}):
            assert refused(call(api, tool, "key-b", headers, harness_id=hid, **args)) == "No harness with that id.", tool
    assert held(api, hid) == was
    for headers in ({}, {"x-harness-workspace": "ws-a"}):
        theirs = {c["type"]: c for c in ok(call(api, "connection_list", "key-b", headers))["connections"]}
        assert theirs["github"]["status"] == "missing"
        refused(call(api, "connection_remove", "key-b", headers, type="github"))
    assert {c["type"]: c for c in ok(call(api, "connection_list"))["connections"]}["github"]["status"] == "connected"
