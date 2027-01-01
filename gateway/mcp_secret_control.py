"""The MCP secrets part of the capabilities control plane (#917): store and delete a stored MCP server secret.

A secret goes in and never comes back out. The two tools stand on PUT and DELETE /v1/mcp-secrets/{ref}: every call
goes through a `Seam` that answers as the caller's API key does on those routes, in its workspace, with the routes'
own refusals. This module is only the tools: their names, what each tells the model, and how an answer is shaped for
it. It does not know where secrets are kept or who is calling; app.py binds the seam to the routes, a test to a
stand-in.

No answer carries the token: a result names the reference and nothing else of the route's answer, a refusal is the
route's own words with the token taken out, and any other failure is one neutral line.
"""
from __future__ import annotations

import json
import logging
from typing import Protocol

from mcp_control import CallToolResult, text_result

_log = logging.getLogger(__name__)


class Refused(Exception):
    """A route's refusal: `code` is its error code (not_found, invalid_secret_use, invalid_credential, …)."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code, self.message = code, message


class Seam(Protocol):
    """The secret routes as the caller's API key reaches them. Each answer is the route's own."""

    async def store(self, ref: str, token: str, url: str | None, env: bool) -> dict:
        """`PUT /v1/mcp-secrets/{ref}`: {ref, tenant, other_workspaces_dropped}."""

    async def delete(self, ref: str) -> dict:
        """`DELETE /v1/mcp-secrets/{ref}`: {ref, deleted}."""


_REF = {"type": "string", "minLength": 1,
        "description": "The secret's name. A harness's MCP server names it as the `vault:` reference this tool answers."}
# A store replaces whatever value the name held, and a harness that names it gets the new value on its next task.
_WRITE = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False}

_TOOLS = [
    {"name": "mcp_secret_set",
     "description": ("Store a token for an MCP server under a name, in this key's workspace, and get back the `vault:` "
                      "reference a harness's MCP server uses as its `auth` or a header value. The token is never "
                      "returned by this or any other tool, only the reference. The token passes through this chat "
                      "and the model behind it, and stays in the chat's history. To avoid that, the user can enter it "
                      "in the console instead. Storing under a name that is already set replaces its value, which "
                      "changes what every harness naming it can reach: ask the user first. `url` binds the "
                      "secret to that server's fixed http(s) address; `env` lets a harness use it as an environment variable."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["ref", "token"], "properties": {
         "ref": _REF,
         "token": {"type": "string", "minLength": 1, "writeOnly": True,
                   "description": "The secret value. Write-only: no tool ever returns it."},
         "url": {"type": "string", "description": "The MCP server's address the secret is for."},
         "env": {"type": "boolean", "description": "Whether a harness may use it as an environment variable."}}}},
    {"name": "mcp_secret_delete",
     "description": ("Delete a stored MCP server secret, at once and for good. A harness that still names its `vault:` "
                     "reference runs without it from its next task, so this changes what a harness can reach: ask "
                     "the user first."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["ref"],
                     "properties": {"ref": _REF}}},
]

# What a result carries of each route's answer: never the tenant, never anything else the route may add later.
_SHOWN = {"mcp_secret_set": ("ref", "other_workspaces_dropped"), "mcp_secret_delete": ("ref", "deleted")}
NEUTRAL = "The secret store could not complete the call."


class _BadArgument(Exception):
    pass


def tools() -> list[dict]:
    """The MCP tools this module lists."""
    return [{**t, "annotations": dict(_WRITE)} for t in _TOOLS]


def _text(args: dict, key: str, *, required: bool) -> str | None:
    v = args.get(key)
    if v is None and not required:
        return None
    if not isinstance(v, str) or not v.strip():
        raise _BadArgument(f"`{key}` is a non-empty string.")
    try:
        v.encode()
    except UnicodeEncodeError:          # half of a surrogate pair, which JSON can write and nothing can store
        raise _BadArgument(f"`{key}` has a character that is not valid Unicode.") from None
    return v


def _without(text: str, token: str | None) -> str:
    return text.replace(token, "[redacted]") if token else text


async def run(seam: Seam, name: str, arguments) -> CallToolResult:
    """One call of an MCP secret tool, as the result the client reads."""
    if name not in _SHOWN:
        return text_result(f"No tool named {name!r} on this server.", True)
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError:
            return text_result("The arguments are not JSON.", True)
    if not isinstance(arguments, dict):
        return text_result("The arguments are not a JSON object.", True)
    token = arguments.get("token") if isinstance(arguments.get("token"), str) else None
    try:
        ref = _text(arguments, "ref", required=True)
        if name == "mcp_secret_set":
            token = _text(arguments, "token", required=True)
            url = _text(arguments, "url", required=False)
            env = arguments.get("env", False)
            if not isinstance(env, bool):
                raise _BadArgument("`env` is true or false.")
            got = await seam.store(ref, token, url, env)
        else:
            got = await seam.delete(ref)
    except _BadArgument as e:
        return text_result(f"The arguments do not make a call: {e}", True)
    except Refused as e:
        return text_result(_without(e.message or "The secret store refused the call.", token), True)
    except Exception as e:
        # the store's own failure: none of its words reach the caller or the log, since they may quote the token
        _log.error("MCP secret tool failed tool=%s type=%s", name, type(e).__name__)
        return text_result(NEUTRAL, True)
    shown = {k: got[k] for k in _SHOWN[name] if isinstance(got, dict) and k in got}
    # None of these is made from the token, so nothing is taken out: a short token would cut the reference itself.
    return text_result(json.dumps(shown))
