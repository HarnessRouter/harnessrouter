"""Stateless JSON-RPC dispatch for the public MCP control plane (#906).

The gateway must authenticate and check Origin before calling dispatch. No session
or principal is kept here: handlers receive the request that made the call.
"""
from __future__ import annotations

import base64
import json
import logging
import re

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from mcp_control import MCPRegistry

MODERN = "2026-07-28"
LEGACY = "2025-06-18"
_VERSION = "io.modelcontextprotocol/protocolVersion"
_SERVER = {"name": "harnessrouter", "version": "1"}
_BODY_MAX = 1024 * 1024
_log = logging.getLogger(__name__)


class InvalidParams(Exception):
    """Handlers may reject an unknown URI or cursor without exposing its value."""


class _ProtocolError(Exception):
    def __init__(self, code: int, message: str, status: int = 200, data: dict | None = None):
        self.status = status
        self.error = {"code": code, "message": message}
        if data is not None:
            self.error["data"] = data


def _reject_constant(value: str) -> None:
    # json.loads otherwise accepts NaN and infinities as JSON numbers.
    raise ValueError("invalid JSON number")


def _header_name(value: str | None) -> str | None:
    if value and value.startswith("=?base64?") and value.endswith("?="):
        try:
            return base64.b64decode(value[9:-2], validate=True).decode("utf-8")
        except ValueError:
            return None
    return value


def _version(request: Request, method: str, params: dict) -> str:
    headers = request.headers
    version = headers.get("mcp-protocol-version")
    meta = params.get("_meta", {})
    if not isinstance(meta, dict):
        raise InvalidParams
    # Legacy clients negotiate with initialize before they have a version header.
    if version is None and method == "initialize" and _VERSION not in meta:
        version = LEGACY
    mismatch = _ProtocolError(-32020, "Missing or mismatched MCP headers", 400)
    if not version or len(headers.getlist("mcp-protocol-version")) > 1:
        raise mismatch
    if version not in (MODERN, LEGACY):
        raise _ProtocolError(-32022, "Unsupported protocol version", 400,
                             {"supported": [MODERN, LEGACY], "requested": version})
    if _VERSION in meta and meta[_VERSION] != version:
        raise mismatch
    if version == MODERN:
        if _VERSION not in meta or not isinstance(meta.get("io.modelcontextprotocol/clientCapabilities"), dict):
            raise InvalidParams
        info = "io.modelcontextprotocol/clientInfo"
        if info in meta and not _client_info(meta[info]):
            raise InvalidParams
    if (version == MODERN or "mcp-method" in headers) and headers.getlist("mcp-method") != [method]:
        raise mismatch
    field = {"tools/call": "name", "prompts/get": "name", "resources/read": "uri"}.get(method)
    if field and (version == MODERN or "mcp-name" in headers):
        if not isinstance(params.get(field), str):
            raise InvalidParams
        if len(headers.getlist("mcp-name")) != 1 or _header_name(headers.get("mcp-name")) != params[field]:
            raise mismatch
    return version


async def _resources(registry: MCPRegistry, request: Request, params: dict) -> dict:
    # Return one provider page at a time. Never send one lister's private cursor
    # to a different module or retain a caller's listing between HTTP requests.
    listers = registry.resource_listers()
    schemes = list(listers)
    scheme = schemes[0]
    local = dict(params)
    if "cursor" in local:
        cursor = local.pop("cursor")
        if not isinstance(cursor, str):
            raise InvalidParams
        scheme, sep, token = cursor.partition(":")
        if not sep or scheme not in listers:
            raise InvalidParams
        if token:
            local["cursor"] = token
    page = await listers[scheme](request, local)
    if not isinstance(page.get("resources"), list):
        raise TypeError("invalid resource page")
    result = {"resources": page["resources"]}
    if "nextCursor" in page:
        token = page["nextCursor"]
        if not isinstance(token, str) or not token:
            raise TypeError("invalid resource cursor")
        result["nextCursor"] = scheme + ":" + token
    else:
        following = schemes.index(scheme) + 1
        if following < len(schemes):
            result["nextCursor"] = schemes[following] + ":"
    return result


def _client_info(info: object) -> bool:
    return isinstance(info, dict) and all(isinstance(info.get(k), str) for k in ("name", "version"))


async def _invoke(registry: MCPRegistry, request: Request, version: str, method: str, params: dict) -> dict:
    modern = version == MODERN
    if modern and method == "server/discover":
        return {"supportedVersions": [MODERN, LEGACY], "capabilities": registry.capabilities()}
    if not modern and method == "initialize":
        if (not isinstance(params.get("protocolVersion"), str) or not isinstance(params.get("capabilities"), dict)
                or not _client_info(params.get("clientInfo"))):
            raise InvalidParams
        caps = registry.capabilities()
        caps.pop("extensions", None)
        return {"protocolVersion": LEGACY, "serverInfo": _SERVER, "capabilities": caps}
    if not modern and method == "ping":
        return {}
    if method == "tools/list":
        if "cursor" in params:
            raise InvalidParams
        return {"tools": registry.tools()}
    if method == "tools/call":
        name, arguments = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or registry.tool_handler(name) is None or not isinstance(arguments, dict):
            raise InvalidParams
        return await registry.call_tool(request, name, arguments)
    if method.startswith("resources/") and "resources" in registry.capabilities():
        if method == "resources/list":
            return await _resources(registry, request, params)
        if method == "resources/templates/list":
            if "cursor" in params:
                raise InvalidParams
            return {"resourceTemplates": registry.resource_templates()}
        if method == "resources/read":
            reader = registry.resource_reader(params.get("uri"))
            if reader is None:
                raise InvalidParams
            result = await reader(request, params)
            if not result.get("contents"):
                raise InvalidParams
            return result
    if modern:
        handler = registry.extension_handler(method)
        if handler is not None:
            return await handler(request, params)
    raise _ProtocolError(-32601, "Method not found", 404 if modern else 200)


def _format_result(method: str, result: dict) -> dict:
    result = {**result, "resultType": "complete"}
    if method in ("server/discover", "tools/list", "resources/list", "resources/templates/list", "resources/read"):
        # Discovery and listings can depend on the caller. Do not share cached results across keys.
        result.update(ttlMs=0, cacheScope="private")
    return result


async def _read_body(request: Request) -> bytes:
    """Read the JSON-RPC body with an enforced cap before allocating more than the limit."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _BODY_MAX:
        raise _ProtocolError(-32001, "Request body too large", 413)
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > _BODY_MAX:
            raise _ProtocolError(-32001, "Request body too large", 413)
    return bytes(buf)


async def dispatch(registry: MCPRegistry, request: Request) -> Response:
    """Handle a single, already authenticated Streamable HTTP POST."""
    envelope = {"jsonrpc": "2.0"}
    method = "-"
    tool_name = ""
    try:
        raw = await _read_body(request)
        try:
            message = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            raise _ProtocolError(-32700, "Parse error", 400) from None
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            raise _ProtocolError(-32600, "Invalid request", 400)
        if "id" in message:
            rid = message["id"]
            if type(rid) not in (int, str) or (isinstance(rid, str) and re.search(r"[\ud800-\udfff]", rid)):
                raise _ProtocolError(-32600, "Invalid request", 400)
            envelope["id"] = rid
        method = message.get("method")
        if not isinstance(method, str) or not method or "result" in message or "error" in message:
            raise _ProtocolError(-32600, "Invalid request", 400)
        tool_name = message.get("params", {}).get("name", "") if method == "tools/call" and isinstance(message.get("params"), dict) else ""
        if "id" not in message:
            # Never execute a tool or an extension method as a notification.
            return Response(status_code=202)
        params = message.get("params", {})
        if not isinstance(params, dict):
            raise InvalidParams
        version = _version(request, method, params)
        result = await _invoke(registry, request, version, method, params)
        if version == MODERN:
            result = _format_result(method, result)
        return JSONResponse({**envelope, "result": result})
    except _ProtocolError as exc:
        return JSONResponse({**envelope, "error": exc.error}, status_code=exc.status)
    except InvalidParams:
        return JSONResponse({**envelope, "error": {"code": -32602, "message": "Invalid params"}})
    except Exception as exc:
        # Handler and schema exceptions can contain request data. Do not echo them to clients.
        _log.error("MCP internal error method=%s tool=%s type=%s", method, tool_name or "-", type(exc).__name__)
        return JSONResponse({**envelope, "error": {"code": -32603, "message": "Internal error"}})
