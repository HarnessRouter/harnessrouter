"""The read-only harness tools of the public MCP endpoint (#916): list, get, and the models one can run.

The reads are the gateway's own, handed in by app.py, which are what the REST routes answer from. What they answer is
not passed on whole: a REST harness carries what its owner wrote on it, environment values and server addresses
included, and a tool's result goes into a model's context, where #906 lets no secret go. So each answer is built from
the fields named here, and a field added to REST stays out until it is named here too.
"""
from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable

from backing import SecretsNotConfigured
from fastapi import HTTPException, Request
from mcp_control import CallToolResult, MCPRegistry, text_result

# As REST names them. `systemPrompt`, `env`, `source`, `member`, `notLoaded` and the memory's reason are free text or
# values, so they are left out or told only by name or presence (_harness).
_HARNESS = ("id", "name", "kit", "base", "baseLabel", "defaultModel", "maxStep", "timeoutSeconds", "reasoningEffort",
            "voice", "askUser", "brainModel", "whenContextIsFull", "contextWindowTokens", "contextReservePercent",
            "contextTargetPercent", "calibrates", "environment", "workspace", "createdAt", "disabledTools")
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
_DEFINITIONS = [
    {"name": "harness_list", "inputSchema": _NO_INPUT, "annotations": {"readOnlyHint": True},
     "description": "List the harnesses this API key can see, newest first, with each one's id, base, default model "
                    "and what it is set up with. Credentials, environment values and the system prompt are not included."},
    {"name": "harness_get", "inputSchema": _BY_ID, "annotations": {"readOnlyHint": True},
     "description": "Read one harness's configuration by id. Credentials, environment values and the system prompt "
                    "are not included."},
    {"name": "harness_list_models", "inputSchema": _BY_ID, "annotations": {"readOnlyHint": True},
     "description": "List the models of one harness: which of them can run now, its default and its fallback."},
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


def register(registry: MCPRegistry, *, listed: Callable[[dict], Awaitable[dict]],
             one: Callable[[dict, str], Awaitable[dict]], models: Callable[[dict, str], Awaitable[dict]]) -> None:
    """Add the tools. Each read takes the caller first, which is the request's own and is never kept."""

    async def handle(request: Request, name: str, arguments: dict) -> CallToolResult:
        caller = request.state.hr_principal
        try:
            if name == "harness_list":
                return _result({"harnesses": [_harness(h) for h in (await listed(caller))["harnesses"]]})
            if name == "harness_get":
                return _result(_harness(await one(caller, arguments["harness_id"])))
            return _result(_models(await models(caller, arguments["harness_id"])))
        except HTTPException as exc:
            refusal = _refusal(exc)
            if refusal is None:
                raise
            return refusal
        except SecretsNotConfigured:
            return _result({"error": {"type": "server_error", "code": "secrets_not_configured", "param": None,
                                      "message": "A stored credential this needs could not be opened. The server's "
                                                 "operator has to check HR_SECRET_KEY."}}, True)

    registry.register_tools(_DEFINITIONS, handle)
