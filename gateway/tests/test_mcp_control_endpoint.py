"""Route-level coverage for the public control-plane endpoint."""
from __future__ import annotations

import pathlib
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as gw
import mcp_skills
from mcp_control import MCPRegistry, text_result


@pytest.fixture
def public(monkeypatch):
    registry = MCPRegistry()

    async def who(request, name, arguments):
        return text_result(f"{request.state.hr_principal['workspace']}:{name}")

    registry.register_tools([{
        "name": "whoami",
        "description": "Return the request workspace.",
        "annotations": {"readOnlyHint": True},
        "inputSchema": {"type": "object", "additionalProperties": False},
    }], who)
    monkeypatch.setattr(gw, "_PUBLIC_MCP", registry)
    async def resolve(token):
        return {
            "org": "org-1", "member": "member-1", "workspace": "ws-1",
            "workspace_default": False, "via": "api_key", "key_id": "hash-1",
        } if token == "good-key" else None

    monkeypatch.setattr(gw, "_key_principal", resolve)
    with TestClient(gw.app) as client:
        yield client


def modern(method="tools/call", params=None, rid=1, *, origin=None):
    params = dict(params or {})
    params.setdefault("_meta", {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
    })
    headers = {"Authorization": "Bearer good-key", "MCP-Protocol-Version": "2026-07-28",
               "Mcp-Method": method}
    if method == "tools/call":
        params.setdefault("name", "whoami")
        params.setdefault("arguments", {})
        headers["Mcp-Name"] = params["name"]
    if method == "resources/read":
        headers["Mcp-Name"] = params["uri"]
    if origin is not None:
        headers["Origin"] = origin
    return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, headers


def test_public_route_requires_api_key_and_does_not_leak_credentials(public):
    body, headers = modern()
    response = public.post("/v1/mcp", json=body, headers={**headers, "Authorization": "Bearer bad-key"})
    assert response.status_code == 401
    assert "bad-key" not in response.text
    response = public.post("/v1/mcp", json=body)
    assert response.status_code == 401


def test_public_route_uses_api_key_principal_and_is_stateless(public):
    body, headers = modern()
    response = public.post("/v1/mcp", json=body, headers=headers)
    assert response.status_code == 200
    assert response.json()["result"]["content"][0]["text"] == "ws-1:whoami"
    assert "mcp-session-id" not in response.headers
    assert public.get("/v1/mcp", headers=headers).status_code == 405
    assert public.delete("/v1/mcp", headers=headers).status_code == 405


def test_public_route_allows_cli_without_origin_and_checks_browser_origin(public, monkeypatch):
    body, headers = modern()
    assert public.post("/v1/mcp", json=body, headers=headers).status_code == 200
    monkeypatch.setenv("HARNESS_PUBLIC_BASE_URL", "https://gateway.example/api/harness")
    assert public.post("/v1/mcp", json=body, headers={**headers, "Origin": "https://gateway.example"}).status_code == 200
    for origin in ("https://evil.example", "null", "https://gateway.example:444", "https://gateway.example/path", "https://gateway.example\n",
                   "http://:80", "https://:443"):
        response = public.post("/v1/mcp", json=body, headers={**headers, "Origin": origin})
        assert response.status_code == 403
        assert "good-key" not in response.text


def test_public_route_dispatches_errors_after_authentication(public):
    body, headers = modern("tools/list", {})
    assert public.post("/v1/mcp", json=body, headers=headers).status_code == 200
    response = public.post("/v1/mcp", content=b"{", headers=headers)
    assert response.status_code == 400 and response.json()["error"]["code"] == -32700
    body, headers = modern("tools/list", {})
    body["params"]["_meta"] = {}
    response = public.post("/v1/mcp", json=body, headers=headers)
    assert response.status_code == 200 and response.json()["error"]["code"] == -32602


def test_gateway_registers_the_skills_extension_at_startup():
    capabilities = gw._PUBLIC_MCP.capabilities()
    assert capabilities["extensions"]["io.modelcontextprotocol/skills"] == {}
    assert "resources" in capabilities


@pytest.fixture
def with_skills(public, tmp_path):
    folder = tmp_path / "identify"
    folder.mkdir()
    (folder / "SKILL.md").write_text('---\nname: identify\ndescription: Find your workspace.\n'
                                     'metadata: {on: first, yes: second, "true": third}\n---\nCall whoami.',
                                     encoding="utf-8")
    (folder / "note.txt").write_bytes(b"Look for the workspace prefix.")
    mcp_skills.register(gw._PUBLIC_MCP, mcp_skills.SkillIndex.from_directory(tmp_path))
    return public


def test_discover_get_and_read_skills_through_the_authenticated_route(with_skills):
    def send(method, **params):
        body, headers = modern(method, params)
        response = with_skills.post("/v1/mcp", json=body, headers=headers)
        assert response.status_code == 200
        return response.json()

    body, headers = modern("skills/list")
    headers.pop("Authorization")
    assert with_skills.post("/v1/mcp", json=body, headers=headers).status_code == 401
    caps = send("server/discover")["result"]["capabilities"]
    assert caps == {"tools": {}, "resources": {}, "extensions": {"io.modelcontextprotocol/skills": {}}}
    listing = send("skills/list")["result"]
    skill, = listing["skills"]
    assert skill["frontmatter"]["metadata"] == {"on": "first", "yes": "second", "true": "third"}
    get = send("skills/get", uri=skill["uri"])["result"]
    assert get["skill"] == skill
    for result in (listing, get):
        assert result["resultType"] == "complete" and result["ttlMs"] == 0 and result["cacheScope"] == "private"
    files = send("resources/list")["result"]["resources"]
    assert {f["uri"] for f in files} == {r["uri"] for r in skill["resources"]}
    entry = send("resources/read", uri=skill["uri"])["result"]["contents"][0]
    assert entry["text"].endswith("Call whoami.")
    note = "skill://identify/note.txt"
    assert send("resources/read", uri=note)["result"]["contents"][0]["text"] == "Look for the workspace prefix."
    assert send("skills/get", uri=note)["error"]["code"] == -32602
    assert send("skills/list", cursor="missing")["error"]["code"] == -32602
    assert send("resources/read", uri="skill://identify/unknown")["error"]["code"] == -32602


def test_clients_without_the_extension_can_still_use_tools(with_skills):
    def send(method, **params):
        headers = {"Authorization": "Bearer good-key", "MCP-Protocol-Version": "2025-06-18"}
        body = {"jsonrpc": "2.0", "method": method, "id": 1, "params": params}
        return with_skills.post("/v1/mcp", json=body, headers=headers).json()

    init = send("initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={"name": "test", "version": "1"})
    assert "extensions" not in init["result"]["capabilities"]
    assert send("skills/list")["error"]["code"] == -32601
    assert [tool["name"] for tool in send("tools/list")["result"]["tools"]] == ["whoami"]
    assert send("tools/call", name="whoami")["result"]["content"][0]["text"] == "ws-1:whoami"


@pytest.mark.parametrize("method", ["GET", "DELETE", "PUT", "PATCH"])
def test_public_route_does_not_change_unsupported_http_methods(public, method):
    response = public.request(method, "/v1/mcp", headers={"Authorization": "Bearer good-key"})
    assert response.status_code == 405
