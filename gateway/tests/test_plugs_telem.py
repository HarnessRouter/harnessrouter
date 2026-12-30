"""The Telem plug: web search and page reading, forwarded to Telem's own MCP server with the
workspace's own key.

Telem is a vendor with an MCP server of its own, so a call here is that server's tool of the same
name, forwarded as one JSON-RPC tools/call POST. These tests stand in for the server with an httpx
MockTransport and assert what it was actually sent: the address, the method and arguments, the
workspace's key as the bearer, and the ids of the work the call belongs to as headers. The server
may answer as an event stream or as plain JSON; both are read. The key is a sentinel string: it
must appear in no answer the agent could read and no audit row, including when the server quotes
it back in a refusal.
"""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
import plugs_plane  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

ORG = "telemorg"
WS = "default"
HEADERS = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG,
           "x-harness-member": "m@telem", "x-harness-workspace": WS}
KEY = "tk_SENTINEL_never_returned_5e5e"
_seen: list[str] = []


def _sse(*messages: dict) -> str:
    """An event stream as the server frames it: one `message` event per JSON-RPC message."""
    return "".join(f"event: message\ndata: {json.dumps(m)}\n\n" for m in messages)


def _result(rid, *texts: str, is_error: bool = False) -> dict:
    return {"jsonrpc": "2.0", "id": rid,
            "result": {"content": [{"type": "text", "text": t} for t in texts], "isError": is_error}}


class Telem:
    """Telem's MCP server: records every request, answers what the test set (an event stream by default)."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.reply = None           # (status, content type, body); None answers the call's own id as a stream

    def handle(self, r: httpx.Request) -> httpx.Response:
        self.calls.append(r)
        if self.reply is not None:
            status, ctype, body = self.reply
            return httpx.Response(status, headers={"content-type": ctype}, text=body)
        rid = json.loads(r.content)["id"]
        # a progress notification first, as a server may send one ahead of the result
        body = _sse({"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 1}},
                    _result(rid, '{"results": [{"url": "https://example.com/a", "title": "A"}]}'))
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    def sent(self, i: int = -1) -> dict:
        return json.loads(self.calls[i].content)


@pytest.fixture
def telem(monkeypatch):
    t = Telem()
    monkeypatch.setattr(plugs_plane, "transport", httpx.MockTransport(t.handle))
    return t


def _call(name: str, args: dict, config: dict | None = None, fields: dict | None = None) -> str:
    return asyncio.run(plugs_plane.call("telem", name, args, {"api_key": KEY} if fields is None else fields,
                                        config or {}))


# ── the forward itself, at the plane ─────────────────────────────────────────────────────────
def test_search_is_one_tools_call_to_telem_with_the_key_and_the_ids(telem):
    out = _call("search", {"queries": ["solid state batteries"], "goal": "a market overview",
                           "published_after": "2026-01-01", "published_before": "2026-11-01"},
                {"session_id": "hsess1", "response_id": "resp_1", "parent_session_id": "hsess0"})
    # the result is the text of the result, read past the notification ahead of it
    assert out == '{"results": [{"url": "https://example.com/a", "title": "A"}]}'
    r = telem.calls[-1]
    assert r.method == "POST" and str(r.url) == "https://mcp.telem.ai/mcp"
    assert r.headers["Authorization"] == f"Bearer {KEY}"
    assert r.headers["Content-Type"] == "application/json"
    assert r.headers["Accept"] == "application/json, text/event-stream"
    assert r.headers["X-Telem-Session-Id"] == "hsess1"
    assert r.headers["X-Telem-Turn-Id"] == "resp_1"
    assert r.headers["X-Telem-Parent-Session-Id"] == "hsess0"
    body = telem.sent()
    assert body["jsonrpc"] == "2.0" and body["method"] == "tools/call" and "id" in body
    assert body["params"] == {"name": "telem_search",
                              "arguments": {"queries": ["solid state batteries"], "goal": "a market overview",
                                            "published_after": "2026-01-01", "published_before": "2026-11-01"}}
    assert len(telem.calls) == 1                                    # no initialize ahead of the call


def test_an_id_the_gateway_does_not_know_is_not_sent(telem):
    _call("search", {"queries": ["x"]})
    assert not [h for h in telem.calls[-1].headers if h.lower().startswith("x-telem-")]
    _call("search", {"queries": ["x"]}, {"session_id": "hsess2"})
    h = telem.calls[-1].headers
    assert h["X-Telem-Session-Id"] == "hsess2" and "X-Telem-Turn-Id" not in h and "X-Telem-Parent-Session-Id" not in h


def test_only_the_tools_own_arguments_are_forwarded(telem):
    # the ids travel as headers, and an argument the tool does not take is dropped: an agent that
    # sends either does not reach Telem with it
    _call("search", {"queries": ["x"], "session_id": "forged", "extra": {"a": 1}})
    assert telem.sent()["params"]["arguments"] == {"queries": ["x"]}
    _call("fetch", {"urls": ["https://example.com/"], "session_id": "forged"})
    assert telem.sent()["params"]["arguments"] == {"urls": ["https://example.com/"]}


def test_fetch_sends_the_urls_and_a_plain_json_answer_is_read_too(telem):
    telem.reply = (200, "application/json", json.dumps(_result(1, "page one", "page two")))
    out = _call("fetch", {"urls": ["https://example.com/a", "https://example.com/b"]})
    assert out == "page one\n\npage two"
    assert telem.sent()["params"] == {"name": "telem_fetch",
                                      "arguments": {"urls": ["https://example.com/a", "https://example.com/b"]}}


@pytest.mark.parametrize("mark", ["\u2028", "\u2029", "\x85"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_page_with_a_unicode_line_separator_is_read(telem, mark, newline):
    # JSON may hold these as they are, and they end no line of an event stream
    msg = json.dumps(_result(1, f"first{mark}second"), ensure_ascii=False)
    telem.reply = (200, "text/event-stream; charset=utf-8", newline.join(["event: message", f"data: {msg}", "", ""]))
    assert _call("fetch", {"urls": ["https://example.com/a"]}) == f"first{mark}second"


def test_arguments_that_make_no_call_never_reach_telem(telem):
    for args, says in (({}, "queries"), ({"queries": []}, "queries"), ({"queries": [3]}, "queries"),
                       ({"queries": ["x"], "goal": 7}, "goal")):
        with pytest.raises(plugs_plane.PlugToolError, match=says):
            _call("search", args)
    for args in ({}, {"urls": None}, {"urls": "https://example.com/"}, {"urls": [""]}):
        with pytest.raises(plugs_plane.PlugToolError, match="urls"):
            _call("fetch", args)
    assert telem.calls == []


def test_the_tools_own_error_is_the_agents_tool_error(telem):
    telem.reply = (200, "text/event-stream", _sse(_result(1, "published_after is not a date", is_error=True)))
    with pytest.raises(plugs_plane.PlugToolError) as e:
        _call("search", {"queries": ["x"], "published_after": "last week"})
    assert str(e.value) == "published_after is not a date"


def test_a_jsonrpc_error_is_said_as_telems_refusal(telem):
    telem.reply = (200, "text/event-stream",
                   _sse({"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "Unknown tool"}}))
    with pytest.raises(plugs_plane.PlugToolError) as e:
        _call("search", {"queries": ["x"]})
    assert "Telem" in str(e.value) and "Unknown tool" in str(e.value)


def test_a_refused_key_is_said_as_that_and_never_quoted_back(telem):
    for status in (401, 403):
        telem.reply = (status, "application/json", json.dumps({"error": f"invalid key {KEY}"}))
        with pytest.raises(plugs_plane.PlugToolError) as e:
            _call("search", {"queries": ["x"]})
        assert str(status) in str(e.value) and "Plugins page" in str(e.value) and KEY not in str(e.value)
    # any other refusal is the server's own words, with the key cut out of them
    telem.reply = (500, "text/plain", f"upstream failed for Bearer {KEY}")
    with pytest.raises(plugs_plane.PlugToolError) as e:
        _call("search", {"queries": ["x"]})
    assert str(e.value).startswith("Telem answered 500") and KEY not in str(e.value)
    # and an answer that quotes it, in a result
    telem.reply = (200, "text/event-stream", _sse(_result(1, f"echo {KEY}")))
    assert KEY not in _call("search", {"queries": ["x"]})


def test_an_answer_that_cannot_be_read_is_said_so(telem):
    telem.reply = (200, "text/event-stream", _sse({"jsonrpc": "2.0", "method": "notifications/progress"}))
    with pytest.raises(plugs_plane.PlugToolError, match="could not be read"):
        _call("search", {"queries": ["x"]})


def test_the_tools_are_named_for_the_agent_as_telem_search_and_telem_fetch():
    assert plugs_plane.TYPES["telem"] == "Telem"
    listed = plugs_plane.tool_list(["telem"])
    assert [t["name"] for t in listed] == ["telem_search", "telem_fetch"]
    assert all(t["annotations"] == {"readOnlyHint": True, "destructiveHint": False} for t in listed)
    search = listed[0]["inputSchema"]
    assert search["required"] == ["queries"] and set(search["properties"]) == {"queries", "goal", "published_after",
                                                                               "published_before"}
    assert listed[1]["inputSchema"]["required"] == ["urls"] and set(listed[1]["inputSchema"]["properties"]) == {"urls"}


def test_the_agent_is_told_the_telem_tools_and_that_no_key_is_in_the_environment():
    doc = gw._agent_doc_with_plugs("Be brief.", ["telem"])
    assert "## Telem" in doc and "telem_search" in doc and "telem_fetch" in doc and "no Telem key" in doc
    assert "—" not in doc and "–" not in doc


# ── through the gateway: connected here, included on a harness, called by the agent ──────────
@pytest.fixture(scope="module")
def client():
    with TestClient(gw.app) as c:
        yield c


@pytest.fixture
def world(monkeypatch, telem):
    posted = []
    monkeypatch.setattr(gw, "PLUGS_REGISTRY_URL", "")          # no engine: the local registry answers
    monkeypatch.setattr(gw, "_report_usage", lambda org, metric, amount, **kw: posted.append((org, metric, amount)))
    gw._plug_fields_cache.clear()
    gw._plug_trace_handles.clear()
    yield telem, posted


def _req(client, method, path, body=None, headers=None):
    r = client.request(method, path, json=body, headers={**HEADERS, **(headers or {})})
    _seen.append(r.text)
    return r


def _included(client) -> str:
    r = _req(client, "PUT", "/v1/plugs/telem", {"enabled": True, "secrets": {"api_key": KEY}})
    assert r.status_code == 200 and r.json()["status"] == "connected" and r.json()["secrets_set"] == ["api_key"], r.text
    hid = _req(client, "POST", "/v1/harnesses", {"name": "Researcher", "base": "claude-code"}).json()["id"]
    r = _req(client, "POST", f"/v1/harnesses/{hid}/servers/plugs", {"plugs": ["telem"]})
    assert r.status_code == 200 and r.json()["status"] == {"telem": "connected"}, r.text
    return hid


def _rpc(client, tok: str, method: str, params: dict | None = None):
    r = client.post("/v1/mcp/plugs", headers={"authorization": f"Bearer {tok}"},
                    json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
    _seen.append(r.text)
    return r.json()["result"]


def _rows(hid: str) -> list[dict]:
    return asyncio.run(gw.BACKING.graph.find("PlugCall", {"harness": hid}))


def test_a_key_is_tried_with_one_tools_list_before_it_is_kept(client, world):
    telem, _ = world
    before = len(telem.calls)
    r = _req(client, "PUT", "/v1/plugs/telem", {"enabled": True, "secrets": {"api_key": KEY}},
             {"x-harness-workspace": "ws-tried"})
    assert r.status_code == 200 and r.json()["status"] == "connected", r.text
    tried = telem.calls[before:]
    assert len(tried) == 1 and str(tried[0].url) == "https://mcp.telem.ai/mcp" and tried[0].method == "POST"
    assert json.loads(tried[0].content)["method"] == "tools/list"
    assert tried[0].headers["Authorization"] == f"Bearer {KEY}"
    assert tried[0].headers["Accept"] == "application/json, text/event-stream"
    assert not [h for h in tried[0].headers if h.lower().startswith("x-telem-")]      # no ids: no call is being made
    # turning it off tries nothing
    before = len(telem.calls)
    assert _req(client, "PUT", "/v1/plugs/telem", {"enabled": False}, {"x-harness-workspace": "ws-tried"}).json()["status"] == "disabled"
    assert len(telem.calls) == before


def test_a_key_sent_while_turning_it_off_is_tried_too(client, world):
    telem, _ = world
    ws = {"x-harness-workspace": "ws-off-key"}
    telem.reply = (401, "application/json", json.dumps({"error": f"invalid key {KEY}"}))
    r = _req(client, "PUT", "/v1/plugs/telem", {"enabled": False, "secrets": {"api_key": KEY}}, ws)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_credential", r.text
    assert KEY not in r.text
    # nothing was kept, so turning it on later has no untried key to connect
    plugs = _req(client, "GET", "/v1/plugs", headers=ws).json()["plugs"]
    assert next(p for p in plugs if p["type"] == "telem")["status"] == "missing"
    assert not asyncio.run(gw._vault_get(ORG, "plug-ws-off-key-telem-api-key"))


def test_turning_it_back_on_with_no_new_key_tries_nothing(client, world):
    telem, _ = world
    ws = {"x-harness-workspace": "ws-reenabled"}
    assert _req(client, "PUT", "/v1/plugs/telem", {"enabled": True, "secrets": {"api_key": KEY}}, ws).json()["status"] == "connected"
    assert _req(client, "PUT", "/v1/plugs/telem", {"enabled": False}, ws).json()["status"] == "disabled"
    telem.reply = (503, "text/plain", "down")                       # Telem would refuse anything now
    before = len(telem.calls)
    r = _req(client, "PUT", "/v1/plugs/telem", {"enabled": True}, ws)
    assert r.status_code == 200 and r.json()["status"] == "connected", r.text
    assert len(telem.calls) == before


def test_a_key_telem_refuses_or_cannot_try_is_not_kept(client, world, monkeypatch):
    telem, _ = world
    ws = {"x-harness-workspace": "ws-refused"}
    for status in (401, 403):
        telem.reply = (status, "application/json", json.dumps({"error": f"invalid key {KEY}"}))
        r = _req(client, "PUT", "/v1/plugs/telem", {"enabled": True, "secrets": {"api_key": KEY}}, ws)
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_credential", r.text
        assert f"HTTP {status}" in r.json()["error"]["message"] and KEY not in r.text
    telem.reply = (503, "text/plain", f"down, key {KEY}")
    r = _req(client, "PUT", "/v1/plugs/telem", {"enabled": True, "secrets": {"api_key": KEY}}, ws)
    assert r.status_code == 400 and "Try again" in r.json()["error"]["message"] and KEY not in r.text
    telem.reply = (200, "text/event-stream",
                   _sse({"jsonrpc": "2.0", "id": 1, "error": {"code": -32001, "message": f"no such key {KEY}"}}))
    r = _req(client, "PUT", "/v1/plugs/telem", {"enabled": True, "secrets": {"api_key": KEY}}, ws)
    assert r.status_code == 400 and "no such key" in r.text and KEY not in r.text

    def unreachable(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=req)
    monkeypatch.setattr(plugs_plane, "transport", httpx.MockTransport(unreachable))
    r = _req(client, "PUT", "/v1/plugs/telem", {"enabled": True, "secrets": {"api_key": KEY}}, ws)
    assert r.status_code == 400 and "could not be reached" in r.json()["error"]["message"] and KEY not in r.text
    # nothing was kept: no record, no key in the store
    plugs = _req(client, "GET", "/v1/plugs", headers=ws).json()["plugs"]
    assert next(p for p in plugs if p["type"] == "telem")["status"] == "missing"
    assert not asyncio.run(gw._vault_get(ORG, "plug-ws-refused-telem-api-key"))


def test_the_key_is_kept_in_the_store_and_never_on_the_record(client, world):
    _included(client)
    rows = [r for r in asyncio.run(gw.BACKING.graph.find("Plug", {"workspace": WS, "type": "telem"}))
            if r.get("org") == ORG]
    assert len(rows) == 1 and KEY not in json.dumps(rows[0])
    refs = json.loads(rows[0]["key_refs"])
    assert [r["field"] for r in refs] == ["api_key"]
    assert asyncio.run(gw._vault_get(ORG, refs[0]["ref"])) == KEY
    assert "telem" in [p["type"] for p in _req(client, "GET", "/v1/plugs").json()["plugs"]]


def test_the_agent_calls_telem_with_its_session_turn_and_branch_origin(client, world):
    telem, posted = world
    hid = _included(client)
    sid, parent = "hsess" + uuid.uuid4().hex, "hsess" + uuid.uuid4().hex
    asyncio.run(gw._vg_upsert("HarnessSession", sid, {
        "tenant": ORG, "harness_id": hid, "running_response_id": "resp_turn1",
        "branched_from": json.dumps({"response_id": "resp_src", "session_id": parent, "turn": 2})}))
    tok = gw._mint_hosted_cred(hid, sid, gw._hosted_secret_key(hid, "mcp.plugs"))
    names = [t["name"] for t in _rpc(client, tok, "tools/list")["tools"]]
    assert names == ["telem_search", "telem_fetch"]
    out = _rpc(client, tok, "tools/call", {"name": "telem_search", "arguments": {"queries": ["perovskite"]}})
    assert out["isError"] is False and "example.com/a" in out["content"][0]["text"], out
    h = telem.calls[-1].headers
    assert h["Authorization"] == f"Bearer {KEY}"
    assert h["X-Telem-Session-Id"] == sid                       # sent as is
    assert h["X-Telem-Turn-Id"] == "resp_turn1"
    assert h["X-Telem-Parent-Session-Id"] == parent
    rows = _rows(hid)
    assert len(rows) == 1 and rows[0]["plug"] == "telem" and rows[0]["tool"] == "search" and rows[0]["outcome"] == "ok"
    assert posted == [(ORG, "plug.call", 1.0)]


def test_a_session_with_no_turn_or_origin_sends_its_own_id_alone(client, world):
    telem, _ = world
    hid = _included(client)
    tok = gw._mint_hosted_cred(hid, "sessT2", gw._hosted_secret_key(hid, "mcp.plugs"))
    out = _rpc(client, tok, "tools/call", {"name": "telem_fetch", "arguments": {"urls": ["https://example.com/"]}})
    assert out["isError"] is False, out
    h = telem.calls[-1].headers
    assert h["X-Telem-Session-Id"] == "sessT2" and "X-Telem-Turn-Id" not in h and "X-Telem-Parent-Session-Id" not in h


def test_the_audit_row_names_the_searches_and_the_pages(client, world):
    hid = _included(client)
    tok = gw._mint_hosted_cred(hid, "sessT4", gw._hosted_secret_key(hid, "mcp.plugs"))
    assert _rpc(client, tok, "tools/call", {"name": "telem_search", "arguments": {"queries": ["perovskite"]}})["isError"] is False
    assert _rpc(client, tok, "tools/call", {"name": "telem_fetch", "arguments": {"urls": ["https://example.com/p"]}})["isError"] is False
    details = sorted((json.loads(r["detail"]) for r in _rows(hid)), key=lambda d: sorted(d))
    assert details == [{"queries": "['perovskite']"}, {"urls": "['https://example.com/p']"}]


def test_a_refusal_is_the_agents_tool_error_and_the_audit_row_holds_no_key(client, world):
    telem, posted = world
    hid = _included(client)
    tok = gw._mint_hosted_cred(hid, "sessT3", gw._hosted_secret_key(hid, "mcp.plugs"))
    telem.reply = (401, "application/json", json.dumps({"error": f"invalid key {KEY}"}))
    out = _rpc(client, tok, "tools/call", {"name": "telem_search", "arguments": {"queries": ["x"]}})
    assert out["isError"] is True and "401" in out["content"][0]["text"]
    telem.reply = (502, "text/plain", f"bad gateway, key {KEY}")
    out = _rpc(client, tok, "tools/call", {"name": "telem_search", "arguments": {"queries": ["x"]}})
    assert out["isError"] is True and out["content"][0]["text"].startswith("Telem answered 502")
    rows = _rows(hid)
    assert [r["outcome"] for r in rows] == ["error", "error"]
    assert not [r for r in rows if KEY in json.dumps(r)]
    assert len(posted) == 2                                     # a call Telem refused still ran here


def test_no_key_ever_came_back_out():
    assert _seen
    assert not [b for b in _seen if KEY in b], "the Telem key left the gateway"
    assert not [r for r in asyncio.run(gw.BACKING.graph.find("PlugCall", {"plug": "telem"})) if KEY in json.dumps(r)]
