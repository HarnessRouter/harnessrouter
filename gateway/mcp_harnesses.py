"""Harness tools of the public MCP endpoint (#916).

The tools share REST's functions. A harness can carry secrets, and tool results enter a model's context.
Each result includes only named fields so a field added to REST stays out until explicitly selected here.
"""
from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable

from backing import SecretsNotConfigured
from fastapi import HTTPException, Request
from mcp_control import CallToolResult, MCPRegistry, text_result
from pydantic import BaseModel, ValidationError

# As REST names them. `systemPrompt`, `env`, `source`, `member`, `notLoaded` and the memory's reason are free text or
# values, so they are left out or told only by name or presence (_harness).
_HARNESS = ("id", "name", "kit", "base", "baseLabel", "defaultModel", "maxStep", "timeoutSeconds", "reasoningEffort",
            "voice", "askUser", "brainModel", "whenContextIsFull", "contextWindowTokens", "contextReservePercent",
            "contextTargetPercent", "calibrates", "environment", "workspace", "createdAt", "disabledTools")
# What a replacement clears when the call leaves it out, by the name a call gives it and the name REST answers it with.
_CLEARED = (("system_prompt", "systemPrompt"), ("env", "env"), ("environment", "environment"),
            ("mcp_servers", "mcpServers"), ("skills", "skills"), ("plugins", "plugins"),
            ("disabled_tools", "disabledTools"), ("additional_headers", "additionalHeaders"))
_MEMORY = ("id", "name", "engine", "scope", "provisioned")
_MODELS = ("harness_id", "backend", "default", "fallback")
_MODEL = ("id", "label", "backend", "available", "default", "needs",
          "provider_storage_days", "storage_note")
# A header's name and nothing after it: a stored "Authorization: Bearer ..." is not a name.
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")

_NO_INPUT = {"type": "object", "additionalProperties": False}
_BY_ID = {"type": "object", "additionalProperties": False, "required": ["harness_id"], "properties": {
    "harness_id": {"type": "string", "maxLength": 37, "pattern": "^chrn_[0-9a-f]{32}$",
                   "description": "The harness's id, as harness_list gives it (chrn_...)."}}}
_READS = [
    {"name": "harness_list", "inputSchema": _NO_INPUT, "annotations": {"readOnlyHint": True},
     "description": "List the harnesses this API key can see, newest first, with each one's id, base, default model "
                    "and what it is set up with. Credentials, environment values and the system prompt are not included."},
    {"name": "harness_get", "inputSchema": _BY_ID, "annotations": {"readOnlyHint": True},
     "description": "Read one harness's configuration by id. Credentials, environment values and the system prompt "
                    "are not included."},
    {"name": "harness_list_models", "inputSchema": _BY_ID, "annotations": {"readOnlyHint": True},
     "description": "List the models of one harness: which of them can run now, its default and its fallback."},
]


def _writes(model: type[BaseModel]) -> list[dict]:
    """Use the public request model's canonical field names. The id is a path parameter on PUT."""
    create = {**model.model_json_schema(by_alias=False), "additionalProperties": False}
    update = {**create, "required": ["harness_id", *create["required"]],
              "properties": {**_BY_ID["properties"], **create["properties"]}}
    return [
        {"name": "harness_create", "inputSchema": create,
         "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
         "description": "Create a harness in the caller's workspace. Supply name and base. Returns the new id "
                        "and configuration with secrets, environment values and the system prompt omitted."},
        {"name": "harness_update", "inputSchema": update,
         "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True},
         "description": "Replace a harness configuration by id. Supply name, the same base and the complete desired "
                        "settings. Start from your original configuration, since harness_get omits sensitive fields. An "
                        "update that leaves out a prompt, variables, an environment, servers, skills, plugins, disabled "
                        "tools or header names the harness has is refused and names them. Send an empty value to clear one. "
                        "An update leaves memory and source unchanged."},
        {"name": "harness_delete", "inputSchema": _BY_ID,
         "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True},
         "description": "Delete a harness by id. The harness is kept for 30 days for restoration. "
                        "Existing sessions and responses remain."},
    ]


def _pick(source: dict, fields: tuple[str, ...]) -> dict:
    return {f: source[f] for f in fields if f in source}


def _entries(value) -> list[dict]:
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def _named(e: dict) -> dict:
    """A server, skill or plugin of a harness by its name and its switch alone."""
    return {"name": str(e.get("name") or e.get("id") or ""), "enabled": str(e.get("enabled")) not in ("False", "false", "0")}


def _transport(e: dict) -> str:
    said = e.get("transport") or "http"
    return said if said in ("http", "sse", "stdio") else "other"      # stored as written, so not passed on as written


def _harness(h: dict) -> dict:
    """A harness as a tool answers it, from the REST one."""
    out = {**_pick(h, _HARNESS),
           "hasSystemPrompt": bool(h.get("systemPrompt")),
           "additionalHeaders": [n for n in h.get("additionalHeaders") or [] if _HEADER_NAME.fullmatch(n)],
           "envNames": sorted(h.get("env") or {}),
           "mcpServers": [{**_named(e), "transport": _transport(e)} for e in _entries(h.get("mcpServers"))],
           "skills": [_named(e) for e in _entries(h.get("skills"))],
           "plugins": [_named(e) for e in _entries(h.get("plugins"))]}
    if "memories" in h:
        out["memories"] = _pick(h["memories"], ("count",))
    if "memory" in h:
        out["memory"] = _pick(h["memory"], _MEMORY) if h["memory"] else None
    return out


def _model(row: dict) -> dict:
    out = _pick(row, _MODEL)
    for field, keys in (("voices", ("id", "label", "default")), ("brains", ("id", "label", "provider"))):
        if field in row:
            out[field] = [_pick(entry, keys) for entry in _entries(row[field])]
    if "runs_on" in row:
        out["runs_on"] = _pick(row["runs_on"], ("provider",))
    return out


def _models(view: dict) -> dict:
    return {**_pick(view, _MODELS), "models": [_model(m) for m in view["models"]]}


def _result(body: dict, is_error: bool = False) -> CallToolResult:
    """The body as structured content, and the same as text for a client that reads only that."""
    return {**text_result(json.dumps(body, ensure_ascii=False), is_error), "structuredContent": body}


def _refusal(exc: HTTPException) -> CallToolResult | None:
    """A failure the protocol names (app.uhp_error), in REST's words. None for any other: its text was not written to
    be shown here, so the dispatcher answers it as an internal error."""
    said = exc.detail
    if not isinstance(said, dict) or not said.get("__uhp__"):
        return None
    return _result({"error": _pick(said, ("type", "code", "message", "param"))}, True)


def _left_out(body: BaseModel, stored: dict) -> CallToolResult | None:
    """The refusal of a replacement that says nothing about a setting the harness has. None when every one is named:
    an empty value or null clears it, as over REST. harness_get doesn't show most of these values, so a caller who
    sends back what it read would lose them without a word."""
    missing = [name for name, shown in _CLEARED if stored.get(shown) and name not in body.model_fields_set]
    if not missing:
        return None
    return _result({"error": {"type": "invalid_request_error", "code": "settings_missing", "param": missing[0],
                              "message": f"This harness has settings the update leaves out: {', '.join(missing)}. "
                                         "Send each one, or an empty value to clear it. Nothing was changed."}}, True)


def _write_refusal(exc: HTTPException, model: type[BaseModel]) -> CallToolResult | None:
    """Write errors may quote submitted values or upstream details. Only return known field names."""
    said = exc.detail
    if not isinstance(said, dict) or not said.get("__uhp__"):
        if 400 <= exc.status_code < 500:
            return text_result("The gateway refused the harness configuration.", True)
        return None
    # These errors have fixed messages. Other UHP messages can contain the rejected value.
    if said["code"] in ("harness_not_found", "harness_mismatch", "precondition_failed", "idempotency_key_reused"):
        return _refusal(exc)
    param = said.get("param")
    return _result({"error": {**_pick(said, ("type", "code")), "message": "The gateway refused the harness write.",
                              "param": param if param in model.model_fields else None}}, True)


def register(registry: MCPRegistry, *, listed: Callable[[dict], Awaitable[dict]],
             one: Callable[[dict, str], Awaitable[dict]], models: Callable[[dict, str], Awaitable[dict]],
             body_model: type[BaseModel], create: Callable[[BaseModel, Request], Awaitable[dict]],
             update: Callable[[str, BaseModel, Request], Awaitable[dict]],
             delete: Callable[[str, Request], Awaitable[dict]]) -> None:
    """The public write handlers use the same request-scoped caller as the reads."""
    writes = _writes(body_model)
    write_names = {tool["name"] for tool in writes}

    async def handle(request: Request, name: str, arguments: dict) -> CallToolResult:
        caller = request.state.hr_principal
        try:
            if name == "harness_list":
                return _result({"harnesses": [_harness(h) for h in (await listed(caller))["harnesses"]]})
            if name == "harness_get":
                return _result(_harness(await one(caller, arguments["harness_id"])))
            if name == "harness_list_models":
                return _result(_models(await models(caller, arguments["harness_id"])))
            if name == "harness_delete":
                removed = await delete(arguments["harness_id"], request)
                return _result(_pick(removed, ("id", "deleted", "memory_kept")))
            try:
                body = body_model.model_validate({k: v for k, v in arguments.items() if k != "harness_id"})
            except ValidationError:
                return text_result("Invalid harness configuration. Check the input schema.", True)
            if name == "harness_create":
                return _result(_harness(await create(body, request)))
            if name == "harness_update":
                if refusal := _left_out(body, await one(caller, arguments["harness_id"])):
                    return refusal
                return _result(_harness(await update(arguments["harness_id"], body, request)))
            raise ValueError("Unknown harness tool")
        except HTTPException as exc:
            refusal = _write_refusal(exc, body_model) if name in write_names else _refusal(exc)
            if refusal is None:
                raise
            return refusal
        except SecretsNotConfigured:
            return _result({"error": {"type": "server_error", "code": "secrets_not_configured", "param": None,
                                      "message": "A stored credential this needs could not be opened. The server's "
                                                 "operator has to check HR_SECRET_KEY."}}, True)

    registry.register_tools([*_READS, *writes], handle)
