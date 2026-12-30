"""Startup registration for the public MCP endpoint (#906).

Register a module's tool definitions together, with one handler that receives
(request, tool name, arguments) and returns a CallToolResult. Extension methods
and resource readers take (request, params) and return the MCP result object.
The gateway owns authentication and JSON-RPC; handlers use the current request
for the same resource checks as their REST routes. Never bind a caller at startup.
"""
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import NotRequired, TypedDict
from urllib.parse import urlsplit

from fastapi import Request
from jsonschema import Draft202012Validator, SchemaError
from referencing import Registry
from referencing.exceptions import Unresolvable


class CallToolResult(TypedDict):
    content: list[dict]
    structuredContent: NotRequired[dict]
    isError: NotRequired[bool]
    _meta: NotRequired[dict]


def text_result(text: str, is_error: bool = False) -> CallToolResult:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


ToolHandler = Callable[[Request, str, dict], Awaitable[CallToolResult]]
MethodHandler = Callable[[Request, dict], Awaitable[dict]]

# Reserve whole namespaces, including methods added in later protocol revisions.
_CORE_PREFIXES = ("tools/", "resources/", "prompts/", "logging/", "completion/", "tasks/",
                  "server/", "notifications/", "rpc.")


@dataclass(frozen=True)
class _Tool:
    definition: dict
    handler: ToolHandler
    inputs: Draft202012Validator
    output: Draft202012Validator | None


@dataclass(frozen=True)
class _Resource:
    reader: MethodHandler
    lister: MethodHandler | None
    templates: list[dict]


class InvalidToolResult(RuntimeError):
    """A server-side contract violation, not a tool's isError result."""


def _name(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or value.strip() != value:
        raise ValueError(f"invalid MCP name: {value!r}")
    return value


def _validator(schema: dict, field: str, name: str) -> Draft202012Validator:
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError(f"expected an object {field} for {name}")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ValueError(f"invalid {field} for {name}") from exc
    # Allow local references, but never fetch a schema over the network.
    return Draft202012Validator(schema, registry=Registry())


class MCPRegistry:
    def __init__(self):
        self._tools: dict[str, _Tool] = {}
        self._extensions: dict[str, dict] = {}
        self._methods: dict[str, MethodHandler] = {}
        self._resources: dict[str, _Resource] = {}

    def register_tools(self, definitions: list[dict], handler: ToolHandler) -> None:
        """Validate the whole batch before publishing any of its tools."""
        if not callable(handler):
            raise ValueError("expected a tool handler")
        pending = {}
        for tool in definitions:
            if not isinstance(tool, dict):
                raise ValueError("expected a tool definition")
            name = tool.get("name")
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", name):
                raise ValueError(f"invalid tool name: {name!r}")
            if name in self._tools or name in pending:
                raise ValueError(f"duplicate tool: {name}")
            if not isinstance(tool.get("description"), str) or not tool["description"].strip():
                raise ValueError(f"expected a description for {name}")
            if not isinstance(tool.get("annotations"), dict):
                raise ValueError(f"expected annotations for {name}")
            definition = deepcopy(tool)
            inputs = _validator(definition.get("inputSchema"), "inputSchema", name)
            output = None
            if "outputSchema" in definition:
                output = _validator(definition["outputSchema"], "outputSchema", name)
            pending[name] = _Tool(definition, handler, inputs, output)
        self._tools.update(pending)

    async def call_tool(self, request: Request, name: str, arguments: dict) -> CallToolResult:
        """The dispatcher checks the call envelope and tool name before invoking this method."""
        tool = self._tools[name]
        error = next(tool.inputs.iter_errors(arguments), None)
        if error is not None:
            # A validation message can quote the caller's input, including credentials.
            return text_result(f"Invalid tool arguments: check {error.validator} in inputSchema", True)
        result = await tool.handler(request, name, arguments)
        self.validate_tool_result(name, result)
        return result

    def validate_tool_result(self, name: str, result: CallToolResult) -> None:
        """Check the handler's result before the dispatcher sends it to the client."""
        content = result.get("content") if isinstance(result, dict) else None
        if not isinstance(content, list) or any(not isinstance(block, dict) or not isinstance(block.get("type"), str)
                                                for block in content):
            raise InvalidToolResult(f"invalid content for {name}")
        if not isinstance(result.get("isError", False), bool):
            raise InvalidToolResult(f"invalid isError for {name}")
        structured = result.get("structuredContent")
        if "structuredContent" in result and not isinstance(structured, dict):
            raise InvalidToolResult(f"invalid structuredContent for {name}")
        output = self._tools[name].output
        if output is not None:
            try:
                if structured is None or not output.is_valid(structured):
                    raise InvalidToolResult(f"structuredContent does not match outputSchema for {name}")
            except Unresolvable:
                raise InvalidToolResult(f"unresolved outputSchema reference for {name}") from None

    def register_extension(self, name: str, capability: dict, methods: dict[str, MethodHandler]) -> None:
        if _name(name) in self._extensions:
            raise ValueError(f"duplicate extension: {name}")
        if not isinstance(capability, dict) or not isinstance(methods, dict) or not methods:
            raise ValueError(f"expected a capability and methods for {name}")
        for method, handler in methods.items():
            if _name(method) in ("initialize", "ping") or method.startswith(_CORE_PREFIXES):
                raise ValueError(f"reserved method: {method}")
            if method in self._methods:
                raise ValueError(f"duplicate method: {method}")
            if not callable(handler):
                raise ValueError(f"expected a handler for {method}")
        self._extensions[name] = deepcopy(capability)
        self._methods.update(methods)

    def register_resource(self, scheme: str, reader: MethodHandler, *, lister: MethodHandler | None = None,
                          templates: list[dict] | None = None) -> None:
        """Templates are public metadata. A lister returns only this caller's resources."""
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.\-]*", _name(scheme)):
            raise ValueError(f"invalid resource scheme: {scheme}")
        scheme = scheme.lower()
        if scheme in self._resources:
            raise ValueError(f"duplicate resource scheme: {scheme}")
        if not callable(reader) or (lister is not None and not callable(lister)):
            raise ValueError(f"invalid resource handler for {scheme}")
        if templates is None:
            templates = []
        if not isinstance(templates, list):
            raise ValueError(f"expected a list of templates for {scheme}")
        for template in templates:
            if not isinstance(template, dict) or not _name(template.get("uriTemplate")).lower().startswith(scheme + ":"):
                raise ValueError(f"invalid resource template for {scheme}")
            _name(template.get("name"))
        self._resources[scheme] = _Resource(reader, lister, deepcopy(templates))

    def resource_listers(self) -> dict[str, MethodHandler]:
        """Keep each scheme's cursor with its own lister when dispatching resources/list."""
        return {scheme: entry.lister for scheme, entry in self._resources.items() if entry.lister is not None}

    def resource_templates(self) -> list[dict]:
        return [deepcopy(template) for entry in self._resources.values() for template in entry.templates]

    def tools(self) -> list[dict]:
        return [deepcopy(tool.definition) for tool in self._tools.values()]

    def capabilities(self) -> dict:
        caps = {}
        if self._tools:
            caps["tools"] = {}
        if self._resources and all(entry.lister is not None for entry in self._resources.values()):
            caps["resources"] = {}
        if self._extensions:
            caps["extensions"] = deepcopy(self._extensions)
        return caps

    def tool_handler(self, name: str) -> ToolHandler | None:
        entry = self._tools.get(name)
        return entry.handler if entry else None

    def extension_handler(self, method: str) -> MethodHandler | None:
        return self._methods.get(method)

    def resource_reader(self, uri: object) -> MethodHandler | None:
        """Select a reader only. The reader must still check the complete URI."""
        if not isinstance(uri, str):
            return None
        try:
            scheme = urlsplit(uri).scheme
        except ValueError:
            return None
        entry = self._resources.get(scheme)
        return entry.reader if entry else None
