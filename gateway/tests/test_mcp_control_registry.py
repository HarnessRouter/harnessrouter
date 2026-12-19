"""The shared control-plane interface, without the HTTP endpoint or a live memory service."""
from __future__ import annotations

import asyncio
import pathlib
import sys

import pytest
from fastapi import Request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from mcp_control import InvalidToolResult, MCPRegistry, text_result  # noqa: E402


def tool(name):
    return {"name": name, "description": f"Read {name}",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "destructiveHint": False}}


async def run(request, name, arguments):
    return text_result(name)


async def read(request, params):
    return {"contents": [{"uri": params["uri"], "text": "example"}]}


async def test_one_handler_per_module_gets_the_current_request_name_and_arguments():
    registry = MCPRegistry()
    calls = []

    async def memory_run(request, name, arguments):
        calls.append((request, name, arguments))
        return "not found", True

    async def memory(request, name, arguments):
        return text_result(*await memory_run(request, name, arguments))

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
    result = await registry.tool_handler(name)(request, name, arguments)
    registry.validate_tool_result(name, result)
    assert result == {"content": [{"type": "text", "text": "not found"}], "isError": True}
    assert calls == [(request, name, arguments)]


async def test_two_calls_to_the_same_tool_do_not_share_a_request():
    registry = MCPRegistry()
    started = asyncio.Event()

    async def who(request, name, arguments):
        if arguments["first"]:
            await started.wait()
        else:
            started.set()
        return text_result(request.state.workspace)

    registry.register_tools([tool("who")], who)
    a, b = Request({"type": "http"}), Request({"type": "http"})
    a.state.workspace, b.state.workspace = "a", "b"
    handler = registry.tool_handler("who")
    assert await asyncio.gather(handler(a, "who", {"first": True}), handler(b, "who", {"first": False})) == [
        text_result("a"), text_result("b")]
    assert text_result("a") == {"content": [{"type": "text", "text": "a"}], "isError": False}


async def test_tool_can_return_structured_content_and_a_resource_link():
    registry = MCPRegistry()
    schema = {"type": "object", "required": ["id"], "properties": {"id": {"$ref": "#/$defs/id"}},
              "$defs": {"id": {"type": "integer", "minimum": 1}}}
    link = {"type": "resource_link", "name": "Report", "uri": "harness-file://session/report"}

    async def report(request, name, arguments):
        return {"content": [link], "structuredContent": {"id": 1}}

    registry.register_tools([tool("report") | {"outputSchema": schema}], report)
    assert registry.tools()[0]["outputSchema"] == schema
    schema.clear()
    registry.tools()[0]["outputSchema"].clear()
    result = await registry.tool_handler("report")(Request({"type": "http"}), "report", {})
    registry.validate_tool_result("report", result)
    assert result == {"content": [link], "structuredContent": {"id": 1}}
    for invalid in [text_result("no id"), {"content": [], "structuredContent": {}},
                    {"content": [], "structuredContent": {"id": 0}},
                    {"content": [], "structuredContent": {"id": "private-value"}}]:
        with pytest.raises(InvalidToolResult, match="outputSchema") as exc:
            registry.validate_tool_result("report", invalid)
        assert "private-value" not in str(exc.value)


def test_unresolved_output_reference_is_a_server_error():
    registry = MCPRegistry()
    schema = {"type": "object", "$ref": "#/$defs/missing"}
    registry.register_tools([tool("report") | {"outputSchema": schema}], run)
    with pytest.raises(InvalidToolResult, match="unresolved outputSchema"):
        registry.validate_tool_result("report", {"content": [], "structuredContent": {}})


@pytest.mark.parametrize("result", [("old tuple", False), {}, {"content": "bad"}, {"content": [42]}, {"content": [{}]},
                                    {"content": [], "isError": 1}, {"content": [], "structuredContent": None}])
def test_bad_handler_result_is_a_server_error(result):
    registry = MCPRegistry()
    registry.register_tools([tool("example")], run)
    with pytest.raises(InvalidToolResult):
        registry.validate_tool_result("example", result)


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

    async def list_files(request, params):
        return {"resources": []}

    registry.register_extension(name="io.modelcontextprotocol/skills", capability={},
                                methods={"skills/list": list_skills, "skills/get": read})
    registry.register_resource(scheme="skill", reader=read, lister=list_files)
    registry.register_resource(scheme="harness-file", reader=read_session_file, lister=list_files)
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


@pytest.mark.parametrize("reserved", ["initialize", "ping", "server/discover", "server/new", "tools/new",
                                      "resources/new", "prompts/new", "logging/new", "completion/new",
                                      "tasks/get", "tasks/result", "tasks/list", "tasks/cancel",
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


@pytest.mark.parametrize("uri", [None, {}, 42, b"skill://file", ["skill://file"]])
def test_non_string_resource_uri_has_no_reader(uri):
    registry = MCPRegistry()
    registry.register_resource("skill", read)
    assert registry.resource_reader(uri) is None


@pytest.mark.parametrize("name", ["a", "A_1.b-c", "z" * 128])
def test_valid_tool_names(name):
    registry = MCPRegistry()
    registry.register_tools([tool(name)], run)
    assert registry.tool_handler(name) is run


@pytest.mark.parametrize("name", ["a" * 129, "a b", "a/b", "工具", "name\n", "a:b"])
def test_bad_tool_name_rejects_the_batch(name):
    registry = MCPRegistry()
    with pytest.raises(ValueError):
        registry.register_tools([tool("valid"), tool(name)], run)
    assert registry.tools() == []


@pytest.mark.parametrize("schema", [None, [], {}, {"type": "array"}, {"type": "object", "required": 42}])
def test_invalid_output_schema_rejects_the_batch(schema):
    registry = MCPRegistry()
    with pytest.raises(ValueError, match="outputSchema"):
        registry.register_tools([tool("valid"), tool("bad") | {"outputSchema": schema}], run)
    assert registry.tools() == []


async def test_listers_are_scoped_to_the_request_and_templates_merge_by_scheme():
    registry = MCPRegistry()

    async def files(request, params):
        return {"resources": [{"uri": f"file://{request.state.workspace}/report", "name": "report"}]}

    async def skills(request, params):
        return {"resources": [], "nextCursor": "more"}

    templates = [{"name": "report", "uriTemplate": "file://{workspace}/report"}]
    skill = {"name": "skill", "uriTemplate": "skill://{name}/SKILL.md"}
    registry.register_resource("file", read, lister=files, templates=templates)
    registry.register_resource("skill", read, lister=skills, templates=[skill])
    expected = [templates[0].copy(), skill]
    templates[0].clear()
    registry.resource_templates()[0].clear()
    assert registry.resource_templates() == expected
    assert registry.capabilities() == {"resources": {}}
    for workspace in ("one", "two"):
        request = Request({"type": "http"})
        request.state.workspace = workspace
        pages = {scheme: await lister(request, {}) for scheme, lister in registry.resource_listers().items()}
        assert pages["file"]["resources"] == [{"uri": f"file://{workspace}/report", "name": "report"}]
        assert pages["skill"]["nextCursor"] == "more"
    registry.register_resource("other", read)
    assert "resources" not in registry.capabilities()


@pytest.mark.parametrize("options", [{"lister": 42}, {"templates": {}}, {"templates": [{}]},
                                     {"templates": [{"name": "wrong", "uriTemplate": "file://{id}"}]}])
def test_invalid_listing_does_not_register_a_reader(options):
    registry = MCPRegistry()
    with pytest.raises(ValueError):
        registry.register_resource("skill", read, **options)
    assert registry.resource_reader("skill://example/SKILL.md") is None
    assert registry.resource_templates() == []


def test_reader_alone_does_not_advertise_listing():
    registry = MCPRegistry()
    registry.register_resource("skill", read)
    assert registry.capabilities() == {}
    assert registry.resource_reader("skill://example/SKILL.md") is read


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
