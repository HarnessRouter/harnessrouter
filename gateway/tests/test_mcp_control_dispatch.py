"""Public MCP protocol tests. This test-only route supplies an already resolved caller."""
from __future__ import annotations

import asyncio
import base64
import logging
import pathlib
import sys

import httpx
import pytest
from fastapi import FastAPI, Request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from mcp_control import MCPRegistry, text_result
from mcp_dispatch import InvalidParams, dispatch

MODERN = "2026-07-28"
LEGACY = "2025-06-18"
META = {"io.modelcontextprotocol/protocolVersion": MODERN, "io.modelcontextprotocol/clientCapabilities": {}}


@pytest.fixture
def registry():
    return MCPRegistry()


@pytest.fixture
async def client(registry):
    app = FastAPI()

    @app.post("/v1/mcp")
    async def rpc(request: Request):
        request.state.workspace = request.headers.get("test-workspace", "one")
        return await dispatch(registry, request)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


def tool(name="memory_get"):
    return {"name": name, "description": "Read a memory", "annotations": {"readOnlyHint": True},
            "inputSchema": {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer"}}}}


async def call(client, method, params=None, *, version=MODERN, rid=1, headers=None):
    params = dict(params or {})
    h = {"MCP-Protocol-Version": version} if version else {}
    if version == MODERN:
        params.setdefault("_meta", META)
        h["Mcp-Method"] = method
        if method in ("tools/call", "resources/read"):
            h["Mcp-Name"] = str(params.get("name", params.get("uri", "")))
    body = {"jsonrpc": "2.0", "method": method, "params": params, "id": rid}
    return await client.post("/v1/mcp", headers={**h, **(headers or {})}, json=body)


def error(response, code):
    body = response.json()
    assert "result" not in body
    assert body["error"]["code"] == code


@pytest.mark.parametrize("version", [MODERN, LEGACY])
async def test_discover_and_invoke_a_shared_handler(client, registry, version):
    calls = []

    async def handle(request, name, args):
        calls.append((request.state.workspace, name, args))
        return text_result("found")

    definitions = [tool(), tool("other")]
    registry.register_tools(definitions, handle)
    if version == LEGACY:
        init = {"protocolVersion": LEGACY, "clientInfo": {"name": "fixture", "version": "1"}, "capabilities": {}}
        response = await call(client, "initialize", init, version=None)
        assert response.json()["result"]["protocolVersion"] == LEGACY
        assert "mcp-session-id" not in response.headers
        ready = await client.post("/v1/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert ready.status_code == 202 and not ready.content
        assert (await call(client, "ping", version=version)).json()["result"] == {}
    else:
        response = await call(client, "server/discover")
        assert response.json()["result"] == {"supportedVersions": [MODERN, LEGACY], "capabilities": {"tools": {}},
                                             "cacheScope": "private", "ttlMs": 0, "resultType": "complete"}
    assert response.json()["result"]["capabilities"] == {"tools": {}}
    listing = (await call(client, "tools/list", version=version, rid=0)).json()
    assert listing["id"] == 0 and listing["result"]["tools"] == definitions
    assert ("ttlMs" in listing["result"]) == (version == MODERN)
    result = await call(client, "tools/call", {"name": "memory_get", "arguments": {"id": 2}}, version=version, rid="r")
    expected = text_result("found")
    if version == MODERN:
        expected["resultType"] = "complete"
    assert result.json() == {"jsonrpc": "2.0", "id": "r", "result": expected}
    assert calls == [("one", "memory_get", {"id": 2})]


async def test_inline_calls_keep_their_own_workspace_without_a_handshake(client, registry):
    started = asyncio.Event()

    async def handle(request, name, args):
        if args["id"] == 1:
            await started.wait()
        else:
            started.set()
        return text_result(request.state.workspace)

    registry.register_tools([tool()], handle)
    responses = await asyncio.wait_for(asyncio.gather(*[
        call(client, "tools/call", {"name": "memory_get", "arguments": {"id": i}}, headers={"test-workspace": ws})
        for i, ws in [(1, "one"), (2, "two")]
    ]), 3)
    assert [r.json()["result"]["content"][0]["text"] for r in responses] == ["one", "two"]


async def test_invalid_input_is_a_tool_error_without_calling_the_handler(client, registry):
    async def handle(request, name, args):
        pytest.fail("invalid calls must not reach the handler")

    registry.register_tools([tool()], handle)
    for args in [{}, {"id": "private-input"}]:
        response = await call(client, "tools/call", {"name": "memory_get", "arguments": args})
        assert response.json()["result"]["isError"] is True
        assert "private-input" not in response.text
    error(await call(client, "tools/call", {"name": "missing"}), -32602)
    error(await call(client, "tools/call", {"name": "memory_get", "arguments": []}), -32602)
    notification = await client.post("/v1/mcp", json={"jsonrpc": "2.0", "method": "tools/call",
                                                      "params": {"name": "memory_get", "arguments": {"id": 1}}})
    assert notification.status_code == 202 and not notification.content


async def test_output_and_unexpected_errors_are_sanitized(client, registry):
    async def handle(request, name, args):
        if args["id"] == 1:
            return text_result("private-result")
        if args["id"] == 2:
            return {"content": [], "structuredContent": {"n": "private-result"}}
        if args["id"] == 3:
            raise RuntimeError("private-result")
        return {"content": [], "structuredContent": {"n": 4}}

    schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
    registry.register_tools([tool() | {"outputSchema": schema}], handle)
    for i in range(1, 4):
        response = await call(client, "tools/call", {"name": "memory_get", "arguments": {"id": i}}, rid=i)
        error(response, -32603)
        assert response.json()["id"] == i and "private-result" not in response.text
    ok = await call(client, "tools/call", {"name": "memory_get", "arguments": {"id": 4}})
    assert ok.json()["result"]["structuredContent"] == {"n": 4}


async def test_oversized_body_returns_413_and_does_not_run_the_tool(client, registry):
    async def handle(request, name, args):
        pytest.fail("oversized request must not reach the handler")

    registry.register_tools([tool()], handle)
    body = b"{" + b" " * (1024 * 1024) + b"}"
    response = await client.post("/v1/mcp", content=body, headers={"content-type": "application/json"})
    assert response.status_code == 413
    error(response, -32001)
    assert "x" * 128 not in response.text


async def test_oversized_declared_body_returns_413_without_reading_the_body(client, registry):
    response = await client.post("/v1/mcp", content=b"", headers={"content-length": str(1024 * 1024 + 1)})
    assert response.status_code == 413
    error(response, -32001)


async def test_internal_error_logs_method_tool_and_type_only(client, registry, caplog):
    async def handle(request, name, args):
        raise RuntimeError("private-result")

    registry.register_tools([tool()], handle)
    with caplog.at_level(logging.ERROR, logger="mcp_dispatch"):
        response = await call(client, "tools/call", {"name": "memory_get", "arguments": {"id": 1}})
    error(response, -32603)
    records = [r.getMessage() for r in caplog.records if r.name == "mcp_dispatch"]
    assert any("method=tools/call" in r and "tool=memory_get" in r and "type=RuntimeError" in r for r in records)
    assert all("private-result" not in r for r in records)


async def test_business_error_is_not_a_protocol_error(client, registry):
    async def handle(request, name, args):
        return text_result("not available", True)

    registry.register_tools([tool()], handle)
    response = await call(client, "tools/call", {"name": "memory_get", "arguments": {"id": 1}})
    assert response.json()["result"] == {**text_result("not available", True), "resultType": "complete"}


async def test_extension_discovery_and_dispatch(client, registry):
    async def skills(request, params):
        if params.get("cursor"):
            raise InvalidParams
        return {"skills": [], "ttlMs": 123, "cacheScope": "private"}

    registry.register_extension("io.modelcontextprotocol/skills", {}, {"skills/list": skills})
    discovery = (await call(client, "server/discover")).json()["result"]
    assert discovery["capabilities"]["extensions"] == {"io.modelcontextprotocol/skills": {}}
    result = await call(client, "skills/list")
    assert result.json()["result"] == {"skills": [], "ttlMs": 123, "cacheScope": "private", "resultType": "complete"}
    error(await call(client, "skills/list", {"cursor": "invalid"}), -32602)
    error(await call(client, "skills/list", version=LEGACY), -32601)


async def test_resource_pages_keep_provider_cursors_and_caller_separate(client, registry):
    async def read(request, params):
        if params["uri"].endswith("missing"):
            raise InvalidParams
        return {"contents": [{"uri": params["uri"], "text": request.state.workspace}]}

    async def files(request, params):
        if "cursor" not in params:
            return {"resources": [], "nextCursor": "a:b"}
        assert params["cursor"] == "a:b"
        return {"resources": [{"name": "log", "uri": "file://logs/1"}]}

    async def skills(request, params):
        assert "cursor" not in params
        return {"resources": [{"name": "skill", "uri": "skill://example/SKILL.md"}]}

    template = {"name": "log", "uriTemplate": "file://logs/{id}"}
    registry.register_resource("file", read, lister=files, templates=[template])
    registry.register_resource("skill", read, lister=skills)
    first = (await call(client, "resources/list")).json()["result"]
    second = (await call(client, "resources/list", {"cursor": first["nextCursor"]})).json()["result"]
    last = (await call(client, "resources/list", {"cursor": second["nextCursor"]})).json()["result"]
    assert second["resources"][0]["name"] == "log"
    assert last["resources"][0]["name"] == "skill" and "nextCursor" not in last
    templates = (await call(client, "resources/templates/list")).json()["result"]
    assert templates["resourceTemplates"] == [template]
    uri = "skill://example/说明.md"
    encoded = "=?base64?" + base64.b64encode(uri.encode()).decode() + "?="
    result = await call(client, "resources/read", {"uri": uri}, headers={"Mcp-Name": encoded, "test-workspace": "two"})
    assert result.json()["result"] == {"contents": [{"uri": uri, "text": "two"}],
                                       "resultType": "complete", "ttlMs": 0, "cacheScope": "private"}
    for bad in [42, {}, "unknown://test", "skill://example/missing"]:
        error(await call(client, "resources/read", {"uri": bad}), -32602)
    for bad in [1, "unknown:page", "invalid"]:
        error(await call(client, "resources/list", {"cursor": bad}), -32602)


@pytest.mark.parametrize("body", [[], 1, None, {"method": "ping"}, {"jsonrpc": "2.0", "method": 1},
                                  {"jsonrpc": "2.0", "id": True, "method": "ping"},
                                  {"jsonrpc": "2.0", "id": None, "method": "ping"}])
async def test_reject_invalid_envelopes(client, body):
    response = await client.post("/v1/mcp", content="null" if body is None else None, json=body)
    error(response, -32600)
    assert response.status_code == 400


@pytest.mark.parametrize("body", [b"{", b"\xff", b'{"number":NaN}', b'{"number":Infinity}'])
async def test_invalid_json_returns_a_parse_error(client, body):
    error(await client.post("/v1/mcp", content=body), -32700)


async def test_invalid_request_id_cannot_break_the_error_response(client):
    response = await client.post("/v1/mcp", content=br'{"jsonrpc":"2.0","id":"\ud800","method":"tools/list"}')
    error(response, -32600)
    assert "id" not in response.json()


async def test_protocol_errors_and_versions(client):
    response = await call(client, "unknown")
    assert response.status_code == 404
    error(response, -32601)
    unsupported = await call(client, "server/discover", version="1900-01-01")
    assert unsupported.status_code == 400
    error(unsupported, -32022)
    assert unsupported.json()["error"]["data"] == {"supported": [MODERN, LEGACY], "requested": "1900-01-01"}
    error(await call(client, "tools/list", {"_meta": {}}), -32602)
    error(await call(client, "tools/list", {"_meta": {"io.modelcontextprotocol/protocolVersion": MODERN}}), -32602)
    error(await call(client, "tools/list", version=None), -32020)
    error(await call(client, "tools/list", headers={"Mcp-Method": "tools/call"}), -32020)
    error(await call(client, "tools/list", headers={"MCP-Protocol-Version": LEGACY}), -32020)
    error(await call(client, "tools/call", {"name": "one"}, headers={"Mcp-Name": "two"}), -32020)
    error(await call(client, "tools/call", {"name": "one"}, headers={"Mcp-Name": "=?base64?@@?="}), -32020)
