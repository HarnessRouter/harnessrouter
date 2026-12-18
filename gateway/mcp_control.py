"""Startup registration for the public MCP endpoint (#906).

Register a module's tool definitions together, with one handler that receives
(request, tool name, arguments) and returns (text, is_error). Extension methods
and resource readers take (request, params) and return the MCP result object.
The gateway owns authentication and JSON-RPC; handlers use the current request
for the same resource checks as their REST routes. Never bind a caller at startup.
"""
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from copy import deepcopy
from urllib.parse import urlsplit

from fastapi import Request

ToolHandler = Callable[[Request, str, dict], Awaitable[tuple[str, bool]]]
MethodHandler = Callable[[Request, dict], Awaitable[dict]]

# Extensions add methods, not replacements for the server's protocol handlers.
_CORE_METHODS = frozenset({
    "initialize", "ping", "server/discover", "tools/list", "tools/call",
    "resources/list", "resources/templates/list", "resources/read",
    "resources/subscribe", "resources/unsubscribe", "prompts/list", "prompts/get",
    "logging/setLevel", "completion/complete",
})


def _name(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or value.strip() != value:
        raise ValueError(f"invalid MCP name: {value!r}")
    return value


class MCPRegistry:
    def __init__(self):
        self._tools: dict[str, tuple[dict, ToolHandler]] = {}
        self._extensions: dict[str, dict] = {}
        self._methods: dict[str, MethodHandler] = {}
        self._readers: dict[str, MethodHandler] = {}

    def register_tools(self, definitions: list[dict], handler: ToolHandler) -> None:
        """Validate the whole batch before publishing any of its tools."""
        if not callable(handler):
            raise ValueError("expected a tool handler")
        pending = {}
        for tool in definitions:
            if not isinstance(tool, dict):
                raise ValueError("expected a tool definition")
            name = _name(tool.get("name"))
            if name in self._tools or name in pending:
                raise ValueError(f"duplicate tool: {name}")
            schema = tool.get("inputSchema")
            if not isinstance(schema, dict) or schema.get("type") != "object":
                raise ValueError(f"expected an object inputSchema for {name}")
            if not isinstance(tool.get("description"), str) or not tool["description"].strip():
                raise ValueError(f"expected a description for {name}")
            if not isinstance(tool.get("annotations"), dict):
                raise ValueError(f"expected annotations for {name}")
            pending[name] = (deepcopy(tool), handler)
        self._tools.update(pending)

    def register_extension(self, name: str, capability: dict, methods: dict[str, MethodHandler]) -> None:
        if _name(name) in self._extensions:
            raise ValueError(f"duplicate extension: {name}")
        if not isinstance(capability, dict) or not isinstance(methods, dict) or not methods:
            raise ValueError(f"expected a capability and methods for {name}")
        for method, handler in methods.items():
            if _name(method) in _CORE_METHODS or method.startswith(("notifications/", "rpc.")):
                raise ValueError(f"reserved method: {method}")
            if method in self._methods:
                raise ValueError(f"duplicate method: {method}")
            if not callable(handler):
                raise ValueError(f"expected a handler for {method}")
        self._extensions[name] = deepcopy(capability)
        self._methods.update(methods)

    def register_resource(self, scheme: str, reader: MethodHandler) -> None:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.\-]*", _name(scheme)):
            raise ValueError(f"invalid resource scheme: {scheme}")
        scheme = scheme.lower()
        if scheme in self._readers:
            raise ValueError(f"duplicate resource scheme: {scheme}")
        if not callable(reader):
            raise ValueError(f"expected a reader for {scheme}")
        self._readers[scheme] = reader

    def tools(self) -> list[dict]:
        return [deepcopy(tool) for tool, _ in self._tools.values()]

    def capabilities(self) -> dict:
        caps = {}
        if self._tools:
            caps["tools"] = {}
        if self._readers:
            caps["resources"] = {}
        if self._extensions:
            caps["extensions"] = deepcopy(self._extensions)
        return caps

    def tool_handler(self, name: str) -> ToolHandler | None:
        entry = self._tools.get(name)
        return entry[1] if entry else None

    def extension_handler(self, method: str) -> MethodHandler | None:
        return self._methods.get(method)

    def resource_reader(self, uri: str) -> MethodHandler | None:
        """Select a reader only. The reader must still check the complete URI."""
        try:
            scheme = urlsplit(uri).scheme
        except ValueError:
            return None
        return self._readers.get(scheme)
