"""The shared control-plane interface, without the HTTP endpoint or a live memory service."""
from __future__ import annotations

import asyncio
import pathlib
import sys

import pytest
from fastapi import Request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from mcp_control import MCPRegistry  # noqa: E402


def tool(name):
    return {"name": name, "description": f"Read {name}",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "destructiveHint": False}}


async def run(request, name, arguments):
    return name, False


async def read(request, params):
    return {"contents": [{"uri": params["uri"], "text": "example"}]}


async def test_one_handler_per_module_gets_the_current_request_name_and_arguments():
    registry = MCPRegistry()
    calls = []

    async def memory(request, name, arguments):
        calls.append((request, name, arguments))
        return "not found", True

    definitions = [tool("memory_list"), tool("memory_get")]
    registry.register_tools(definitions=definitions, handler=memory)
    registry.register_tools([tool("harness_list")], run)
    assert registry.tools() == definitions + [tool("harness_list")]
    assert registry.capabilities() == {"tools": {}}
    assert registry.tool_handler("memory_list") is memory
    assert registry.tool_handler("harness_list") is run
    assert registry.tool_handler("missing") is None

    request = Request({"type": "http"})
    name, arguments = "memory_get", {"id": "m1"}
    assert await registry.tool_handler(name)(request, name, arguments) == ("not found", True)
    assert calls == [(request, name, arguments)]


async def test_two_calls_to_the_same_tool_do_not_share_a_request():
    registry = MCPRegistry()
    started = asyncio.Event()

    async def who(request, name, arguments):
        if arguments["first"]:
            await started.wait()
        else:
            started.set()
        return request.state.workspace, False

    registry.register_tools([tool("who")], who)
    a, b = Request({"type": "http"}), Request({"type": "http"})
    a.state.workspace, b.state.workspace = "a", "b"
    handler = registry.tool_handler("who")
    assert await asyncio.gather(handler(a, "who", {"first": True}), handler(b, "who", {"first": False})) == [
        ("a", False), ("b", False)]


@pytest.mark.parametrize("conflict", ["already_registered", "in_batch"])
def test_duplicate_tool_rejects_the_whole_batch(conflict):
    registry = MCPRegistry()
    registry.register_tools([tool("already_registered")], run)
    with pytest.raises(ValueError, match="duplicate tool"):
        registry.register_tools([tool("in_batch"), tool(conflict)], run)
    assert registry.tools() == [tool("already_registered")]
    assert registry.tool_handler("in_batch") is None


@pytest.mark.parametrize("invalid", [None, {}, {"name": " "}, {"description": ""},
                                     {"inputSchema": {"type": "string"}}, {"annotations": []}])
def test_bad_definition_does_not_publish_the_other_tools(invalid):
    registry = MCPRegistry()
    bad = tool("bad") | invalid if invalid else invalid
    with pytest.raises(ValueError):
        registry.register_tools([tool("valid"), bad], run)
    assert registry.tools() == []
    assert registry.capabilities() == {}


def test_registrations_are_local_and_listing_does_not_mutate_the_registry():
    registry = MCPRegistry()
    definition = tool("memory_list")
    capability = {"directoryRead": False}
    registry.register_tools([definition], run)
    registry.register_extension("example/skills", capability, {"skills/get": read})
    definition["annotations"].clear()
    capability.clear()
    registry.tools()[0]["inputSchema"].clear()
    registry.capabilities()["extensions"]["example/skills"].clear()
    assert registry.tools() == [tool("memory_list")]
    assert registry.capabilities()["extensions"] == {"example/skills": {"directoryRead": False}}
    assert MCPRegistry().capabilities() == {}


async def test_skills_and_session_files_can_share_resources_read():
    registry = MCPRegistry()

    async def list_skills(request, params):
        return {"skills": []}

    async def read_session_file(request, params):
        return {"contents": [{"uri": params["uri"], "blob": "AQ=="}]}

    registry.register_extension(name="io.modelcontextprotocol/skills", capability={},
                                methods={"skills/list": list_skills, "skills/get": read})
    registry.register_resource(scheme="skill", reader=read)
    registry.register_resource(scheme="harness-file", reader=read_session_file)
    assert registry.capabilities() == {"extensions": {"io.modelcontextprotocol/skills": {}}, "resources": {}}
    assert registry.extension_handler("skills/get") is read
    assert registry.extension_handler("missing") is None
    request = Request({"type": "http"})
    assert await registry.extension_handler("skills/list")(request, {}) == {"skills": []}
    uri = "skill://create-harness/SKILL.md"
    assert await registry.resource_reader(uri)(request, {"uri": uri}) == {"contents": [{"uri": uri, "text": "example"}]}
    assert registry.resource_reader("harness-file://session/report") is read_session_file
    assert registry.resource_reader("unknown://file") is None
    assert registry.resource_reader("skill://[") is None


@pytest.mark.parametrize("reserved", ["initialize", "server/discover", "tools/call", "resources/read",
                                      "notifications/initialized", "rpc.example"])
def test_extensions_cannot_replace_protocol_methods(reserved):
    registry = MCPRegistry()
    with pytest.raises(ValueError, match="reserved method"):
        registry.register_extension("example/one", {}, {"example/list": read, reserved: read})
    assert registry.capabilities() == {}
    assert registry.extension_handler("example/list") is None


def test_conflicting_extensions_leave_the_original_registration_intact():
    registry = MCPRegistry()
    registry.register_extension("example/one", {}, {"example/list": read})
    with pytest.raises(ValueError, match="duplicate extension"):
        registry.register_extension("example/one", {}, {"other/get": read})
    with pytest.raises(ValueError, match="duplicate method"):
        registry.register_extension("example/two", {}, {"other/get": read, "example/list": read})
    assert registry.extension_handler("other/get") is None
    assert registry.capabilities() == {"extensions": {"example/one": {}}}


def test_resource_scheme_is_case_insensitive():
    registry = MCPRegistry()
    registry.register_resource("Skill", read)
    with pytest.raises(ValueError, match="duplicate resource scheme"):
        registry.register_resource("SKILL", read)
    assert registry.resource_reader("skill://example/SKILL.md") is read


def test_invalid_registrations_do_not_advertise_a_capability():
    registry = MCPRegistry()
    with pytest.raises(ValueError):
        registry.register_tools([tool("bad")], None)
    with pytest.raises(ValueError):
        registry.register_extension("example/one", {}, {"example/list": None})
    with pytest.raises(ValueError):
        registry.register_resource("skill://", read)
    with pytest.raises(ValueError):
        registry.register_resource("skill", None)
    assert registry.capabilities() == {}
