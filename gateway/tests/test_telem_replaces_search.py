"""HR_TELEM_REPLACES_SEARCH: Telem as every harness's web search, an operator's choice, off by default.

With the setting, a harness created in a workspace that has Telem connected includes it (a save
never adds it), the way the platform memory is every agent's memory, and a turn on a harness that
includes it has its base's own web search and page reading switched off through the list of tools
the turn already turns off. Without it, nothing about a harness or a turn changes. The tool names
are the catalog's own, so a rename there cannot leave this list pointing at a tool no base has.
"""
from __future__ import annotations

import asyncio
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
import plugs_plane  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

ORG = "telemswitchorg"
WS = "default"
HEADERS = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG,
           "x-harness-member": "m@telemswitch", "x-harness-workspace": WS}
KEY = "tk_SENTINEL_switch_never_returned_6f6f"


@pytest.fixture(scope="module")
def client():
    with TestClient(gw.app) as c:
        yield c


@pytest.fixture
def world(monkeypatch, client):
    monkeypatch.setattr(gw, "PLUGS_REGISTRY_URL", "")          # no engine: the local registry answers
    monkeypatch.setattr(gw, "_report_usage", lambda *a, **kw: None)
    # Telem answers the key's try (one tools/list) and nothing here calls a tool
    monkeypatch.setattr(plugs_plane, "transport", httpx.MockTransport(lambda r: httpx.Response(
        200, json={"jsonrpc": "2.0", "id": 1, "result": {"tools": []}})))
    gw._plug_fields_cache.clear()
    r = _req(client, "PUT", "/v1/plugs/telem", {"enabled": True, "secrets": {"api_key": KEY}})
    assert r.status_code == 200 and r.json()["status"] == "connected", r.text


def _req(client, method, path, body=None, headers=None):
    return client.request(method, path, json=body, headers={**HEADERS, **(headers or {})})


def _harness(client, headers=None) -> str:
    r = _req(client, "POST", "/v1/harnesses", {"name": "Researcher", "base": "claude-code"}, headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _plugs_of(hid: str) -> list[str] | None:
    """The plug types on a harness's plugs record, or None when it has no plugs entry."""
    v = asyncio.run(gw._vertex_get(hid))
    entry = next((e for e in gw._mcp_list(v) if e.get("id") == "mcp.plugs"), None)
    if not entry:
        return None
    rec = asyncio.run(gw._hosted_record(ORG, gw._vault_key(entry.get("auth"))))
    return list((rec or {}).get("plugs") or [])


def test_the_names_it_turns_off_are_read_off_the_catalog():
    assert gw._telem_replaces("codex") == {"search": ("web_search",), "fetch": ()}
    assert gw._telem_replaces("claude") == {"search": ("WebSearch",), "fetch": ("WebFetch",)}
    assert gw._telem_replaces("gemini") == {"search": ("google_web_search",), "fetch": ("web_fetch",)}
    assert gw._telem_replaces("hermes") == {"search": ("web_search",), "fetch": ("web_extract",)}
    assert gw._telem_replaces("opencode") == {"search": ("websearch",), "fetch": ("webfetch",)}
    assert gw._telem_replaces("pi") == {"search": (), "fetch": ()}               # no web tools of its own
    assert gw._telem_replaces("no-such-base") == {"search": (), "fetch": ()}


def test_every_base_with_a_web_search_or_fetch_row_is_covered_by_its_own_names():
    covered = 0
    for base, entry in gw._BASE_CATALOG.items():
        rows = dict((lab, n) for n, lab in entry.get("tools") or [])
        got = gw._telem_replaces(str(entry.get("backend") or base))
        offered = {n for n, _ in entry.get("tools") or []}
        assert {n for ns in got.values() for n in ns} <= offered, base         # never a name the base does not have
        if "Web Search" in rows:
            assert got["search"], base
            covered += 1
        if "Web Fetch" in rows:
            assert got["fetch"], base
    assert covered >= 10                    # the catalog's labels are what this reads: a relabel would show here
    # the two named by hand are real rows of their bases
    for base, by_tool in gw._TELEM_LABELLED_OTHERWISE.items():
        offered = {n for n, _ in gw._BASE_CATALOG[base]["tools"]}
        assert {n for ns in by_tool.values() for n in ns} <= offered, base


def test_off_by_default_a_harness_and_a_turn_are_as_they_were(client, world, monkeypatch):
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", False)
    hid = _harness(client)
    assert _plugs_of(hid) is None
    hv = asyncio.run(gw._vertex_get(hid))
    assert asyncio.run(gw._telem_search_off(ORG, hv, "claude", ["telem"])) == []


def test_on_a_new_harness_in_a_workspace_with_telem_includes_it(client, world, monkeypatch):
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", True)
    hid = _harness(client)
    assert _plugs_of(hid) == ["telem"]
    # a workspace that has not connected Telem gets nothing, and its harness is saved all the same
    other = _harness(client, {"x-harness-workspace": "ws-without-telem"})
    assert _plugs_of(other) is None


def test_on_a_save_never_adds_telem_so_taking_it_off_a_harness_sticks(client, world, monkeypatch):
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", True)
    hid = _harness(client)
    assert _plugs_of(hid) == ["telem"]                                         # created: it has Telem
    r = _req(client, "POST", f"/v1/harnesses/{hid}/servers/plugs", {"plugs": ["github"]})       # a person takes it off
    assert r.status_code == 200, r.text
    assert asyncio.run(gw._plugs_ensure_required(ORG, hid)) is False          # what every save runs: nothing added
    assert _plugs_of(hid) == ["github"]
    read = client.get(f"/v1/harnesses/{hid}", headers=HEADERS).json()
    assert client.put(f"/v1/harnesses/{hid}", json=read, headers=HEADERS).status_code == 200      # a save, as the console makes it
    assert "telem" not in (_plugs_of(hid) or [])


def test_on_a_harness_from_before_the_setting_gets_telem_only_when_it_is_included(client, world, monkeypatch):
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", False)
    hid = _harness(client)
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", True)
    assert asyncio.run(gw._plugs_ensure_required(ORG, hid)) is False
    assert _plugs_of(hid) is None
    assert _req(client, "POST", f"/v1/harnesses/{hid}/servers/plugs", {"plugs": ["telem"]}).status_code == 200
    assert _plugs_of(hid) == ["telem"]


def test_the_console_is_told_telem_replaces_search_only_when_the_switch_is_on(client, world, monkeypatch):
    telem = lambda: next(p for p in _req(client, "GET", "/v1/plugs").json()["plugs"] if p["type"] == "telem")  # noqa: E731
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", False)
    assert "replaces_search" not in telem()
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", True)
    assert telem()["replaces_search"] is True
    others = [p for p in _req(client, "GET", "/v1/plugs").json()["plugs"] if p["type"] != "telem"]
    assert others and not [p for p in others if "replaces_search" in p]


def test_a_harness_plugs_read_names_the_built_in_tools_its_turns_turn_off(client, world, monkeypatch):
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", False)
    hid = _harness(client)                                                     # Claude Code
    r = _req(client, "POST", f"/v1/harnesses/{hid}/servers/plugs", {"plugs": ["github", "telem"]})
    assert r.status_code == 200 and "tools_replaced" not in r.json(), r.text    # off: nothing said
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", True)
    read = lambda: _req(client, "GET", f"/v1/harnesses/{hid}/servers/mcp.plugs").json()  # noqa: E731
    assert read()["tools_replaced"] == ["WebSearch", "WebFetch"]
    # narrowed to fetch: only the base's own page reading is replaced, and the attach answer says so too
    r = _req(client, "POST", f"/v1/harnesses/{hid}/servers/plugs", {"plugs": ["github", "telem"], "tools": {"telem": ["fetch"]}})
    assert r.json()["tools_replaced"] == ["WebFetch"] and read()["tools_replaced"] == ["WebFetch"]
    # Telem turned off in the workspace: the base's own tools are back, and nothing is said
    _req(client, "PUT", "/v1/plugs/telem", {"enabled": False})
    assert "tools_replaced" not in read()
    # a harness without Telem: nothing
    _req(client, "PUT", "/v1/plugs/telem", {"enabled": True})
    _req(client, "POST", f"/v1/harnesses/{hid}/servers/plugs", {"plugs": ["github"]})
    assert "tools_replaced" not in read()


@pytest.mark.parametrize("on, want", [(True, ["github", "telem"]), (False, ["github"])])
def test_a_new_setup_with_plugins_of_its_own_keeps_telem_when_the_switch_is_on(client, world, monkeypatch, on, want):
    """New setup's save creates the harness (which, with the switch on, includes Telem), then
    attaches the setup's own plugins in place of the list: Telem must be among them."""
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", on)
    p = {"org": ORG, "member": HEADERS["x-harness-member"], "workspace": WS, "workspace_default": False}
    cfg = {"name": f"Setup {uuid.uuid4().hex[:6]}", "base": "claude-code", "model": "", "instructions": "Find things.",
           "skills": [], "mcpServers": [], "plugins": [{"id": "github", "name": "GitHub"}], "connectionsNeeded": [],
           "environment": None}
    hid = "chrn_" + uuid.uuid4().hex
    out = asyncio.run(gw._setup_build_save(p, cfg, hid, {}))
    assert out["attached"].get("github") == "on", out
    assert _plugs_of(hid) == want


def test_on_a_re_run_of_a_setup_keeps_the_telem_it_has_and_never_adds_it_fresh(client, world, monkeypatch):
    """A build saved again under the id it already made (a retry) attaches the setup's plugins
    once more: Telem the first run gave it stays, and one a person took off is not put back."""
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", True)
    p = {"org": ORG, "member": HEADERS["x-harness-member"], "workspace": WS, "workspace_default": False}
    cfg = {"name": f"Setup {uuid.uuid4().hex[:6]}", "base": "claude-code", "model": "", "instructions": "Find things.",
           "skills": [], "mcpServers": [], "plugins": [{"id": "github", "name": "GitHub"}], "connectionsNeeded": [],
           "environment": None}
    hid = "chrn_" + uuid.uuid4().hex
    asyncio.run(gw._setup_build_save(p, cfg, hid, {}))
    assert _plugs_of(hid) == ["github", "telem"]
    out = asyncio.run(gw._setup_build_save(p, cfg, hid, {}))                  # the retry
    assert out["attached"].get("github") == "on", out
    assert _plugs_of(hid) == ["github", "telem"]
    assert _req(client, "POST", f"/v1/harnesses/{hid}/servers/plugs", {"plugs": ["github"]}).status_code == 200
    asyncio.run(gw._setup_build_save(p, cfg, hid, {}))                        # a retry after Telem was taken off
    assert _plugs_of(hid) == ["github"]


@pytest.mark.parametrize("on", [True, False])
def test_a_fresh_kit_launch_includes_telem_only_when_the_switch_is_on(client, world, monkeypatch, tmp_path, on):
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", on)
    kid = f"telem-kit-{uuid.uuid4().hex[:8]}"            # its own kit: a launch of a kit already made hands it back
    monkeypatch.setattr(gw, "_KITS_DIR", str(tmp_path))
    monkeypatch.setattr(gw, "_kits", lambda: {kid: {
        "id": kid, "title": "Demo", "app": {"route": "/kits/demo"},
        "harness": {"name": "Demo", "recommended": [{"base": "claude-code", "model": "claude-opus-5"}]}}})
    r = _req(client, "POST", f"/v1/kits/{kid}/launch", {})
    assert r.status_code == 200 and r.json()["created"] is True, r.text
    hid = r.json()["harnessId"]
    assert _plugs_of(hid) == (["telem"] if on else None)
    # a relaunch hands back the same harness and adds nothing (it is not a create)
    if on:
        assert _req(client, "POST", f"/v1/harnesses/{hid}/servers/plugs", {"plugs": ["github"]}).status_code == 200
        again = _req(client, "POST", f"/v1/kits/{kid}/launch", {}).json()
        assert again["created"] is False and again["harnessId"] == hid
        assert _plugs_of(hid) == ["github"]


def test_on_a_turn_turns_off_its_bases_own_search_while_telem_is_connected(client, world, monkeypatch):
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", True)
    hv = asyncio.run(gw._vertex_get(_harness(client)))
    off = lambda backend, types=("telem",): asyncio.run(gw._telem_search_off(ORG, hv, backend, list(types)))  # noqa: E731
    assert off("codex") == ["web_search"]
    assert off("claude") == ["WebSearch", "WebFetch"]
    assert off("gemini") == ["google_web_search", "web_fetch"]
    assert off("hermes") == ["web_search", "web_extract"]
    assert off("opencode") == ["websearch", "webfetch"]             # read off the catalog, not named by hand
    assert off("pi") == []                                         # a base with no web tools has none to turn off
    assert off("claude", ("github",)) == []                        # a harness without Telem keeps its own
    _req(client, "PUT", "/v1/plugs/telem", {"enabled": False})
    assert off("claude") == []                                     # Telem turned off: the base's own come back


def test_on_only_the_built_in_tools_whose_telem_tool_is_offered_go_off(client, world, monkeypatch):
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", True)
    hv = asyncio.run(gw._vertex_get(_harness(client)))
    off = lambda backend, tools: asyncio.run(gw._telem_search_off(ORG, hv, backend, ["telem"], tools))  # noqa: E731
    # fetch only: telem_search is never offered, so the base keeps its own search
    assert off("claude", {"telem": ["fetch"]}) == ["WebFetch"]
    assert off("codex", {"telem": ["fetch"]}) == []
    assert off("hermes", {"telem": ["fetch"]}) == ["web_extract"]
    # search only: the base keeps its own page reading
    assert off("claude", {"telem": ["search"]}) == ["WebSearch"]
    assert off("gemini", {"telem": ["search"]}) == ["google_web_search"]
    # both, by name or by no narrowing of Telem at all
    assert off("claude", {"telem": ["search", "fetch"]}) == ["WebSearch", "WebFetch"]
    assert off("claude", {"github": ["get_repo"]}) == ["WebSearch", "WebFetch"]
    assert off("claude", {}) == ["WebSearch", "WebFetch"]


def test_on_the_allow_list_is_read_from_the_harness_own_plugs_record(client, world, monkeypatch):
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", False)
    hid = _harness(client)
    r = _req(client, "POST", f"/v1/harnesses/{hid}/servers/plugs", {"plugs": ["telem"], "tools": {"telem": ["fetch"]}})
    assert r.status_code == 200, r.text
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", True)
    hv = asyncio.run(gw._vertex_get(hid))
    types, tools = asyncio.run(gw._harness_plugs_bound(hid, ORG, hv))
    assert types == ["telem"] and tools == {"telem": ["fetch"]}
    assert asyncio.run(gw._harness_plug_types(hid, ORG, hv)) == ["telem"]       # the other callers read the same
    assert asyncio.run(gw._telem_search_off(ORG, hv, "claude", types, tools)) == ["WebFetch"]


def test_on_the_turn_hands_the_runner_the_names_with_the_harness_own(client, world, monkeypatch):
    """_resp_execute up to its runner (the rig of test_memory_turn_start), on a harness that
    includes Telem: the runner's tools_disabled carries Claude Code's WebSearch and WebFetch."""
    monkeypatch.setattr(gw, "HR_TELEM_REPLACES_SEARCH", True)
    hid = _harness(client)
    assert _plugs_of(hid) == ["telem"]
    sid = "hsess" + uuid.uuid4().hex
    asyncio.run(gw._vg_upsert("HarnessSession", sid, {"tenant": ORG, "status": "idle", "turn_status": "idle",
                                                       "harness_id": hid}))
    hv = asyncio.run(gw._harness_vertex(hid))
    started: dict = {}

    async def nothing(*a, **kw):
        return None

    async def sandbox(path, sid, method="POST", body=None, **kw):
        if path == "/turn":
            started.setdefault("body", body)
            return {"turn_id": "t1", "status": "running"}
        if path.startswith("/turn/"):
            return {"done": True, "status": "done", "n_total": 1,
                    "events": [{"type": "result", "subtype": "success", "result": "Done."}]}
        return {}

    async def connection(org, name):
        return ({"provider": "anthropic", "base_url": "https://proxy.example/v1"}, "tenant-1")

    async def plugins(*a, **kw):
        return ([], [], [], ["Bash"], [])           # the harness's own list: Bash off

    async def env(*a, **kw):
        return ({}, [])

    async def no(*a, **kw):
        return False

    async def empty(*a, **kw):
        return []

    async def yes(*a, **kw):
        return True
    for name, fn in (("_sandbox_json", sandbox), ("_hydrate", nothing), ("_harness_plugins", plugins), ("_harness_env", env),
                     ("_image_auth", nothing), ("_get_connection", connection),
                     ("_auth_from_conn", lambda *a, **kw: {"token": "t", "base_url": "https://proxy.example/v1"}),
                     ("_turn_cancelled", no), ("_collect_produced", empty), ("_blob_put", nothing), ("_checkpoint", nothing),
                     ("_trace_finalize", nothing), ("_browser_close", nothing), ("_recover_trace_cursor", nothing),
                     ("_trace_flush", yes), ("_memories_observe", nothing), ("_memories_note_kept", nothing),
                     ("_write_running_card", nothing)):
        monkeypatch.setattr(gw, name, fn)
    monkeypatch.setattr(gw, "RESP_POLL_S", 0)
    monkeypatch.setattr(gw.control_store, "enabled", lambda: False)
    tr = gw._RespTranslator("resp_" + uuid.uuid4().hex[:16], "m", None, True, time.time())

    async def go():
        status, _, rec = await gw._resp_execute(
            tr, org=ORG, member="me@local", sid=sid, backend="claude", chain=["anthropic"], prompt="hi", files_in=[],
            resume=None, harness_id=hid, hv=hv, emit=lambda ev: asyncio.sleep(0), user_text="Find recent papers.")
        assert status == "completed", rec.get("tried")
    asyncio.run(go())
    assert started["body"]["tools_disabled"] == ["Bash", "WebFetch", "WebSearch"]
    assert "## Telem" in started["body"]["agent_doc"]
