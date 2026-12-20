# MCP control plane

The shared MCP entry point turns HarnessRouter's control-plane modules into tools and
extensions for an external MCP client. A client connects to `/v1/mcp`, authenticates with
the same API key as the REST API, and discovers server capabilities through `server/discover`
or the legacy `initialize` handshake.

The endpoint is stateless: it assigns no session ID and answers `202` for notifications.
`GET` and `DELETE` return `405`. The server speaks MCP `2026-07-28` and accepts clients that
open with `initialize` on `2025-06-18`.

## Connecting

Clients behind the console use the same-origin proxy path:

```text
POST /api/harness/v1/mcp
Authorization: Bearer <API_KEY>
Content-Type: application/json
Accept: application/json, text/event-stream
MCP-Protocol-Version: 2026-07-28
```

A direct client may call the gateway at `/v1/mcp`. The gateway resolves the API key through
`_pub_principal(request)`, the same path used by the public REST routes, so workspace and key
restrictions remain in force. A request with an `Origin` header must match a configured gateway
origin; a non-browser CLI may omit `Origin`.

The console proxy forwards `Origin` and `Accept` for this path only. It does not grant access
to unrelated REST routes or to the existing internal `/v1/mcp/*` servers.

## Registration

A module registers definitions and handlers at startup through `MCPRegistry` in
`gateway/mcp_control.py`. Registration does not store a caller, a workspace or a credential;
each handler receives the current `Request` and reuses the corresponding REST route's access
checks.

| Registration | Provides | Handler |
|---|---|---|
| `register_tools()` | Name, description, input schema, annotations and optional output schema | Async handler returning a `CallToolResult` |
| `register_extension()` | Capability object and protocol method names | Async handler returning the MCP result object |
| `register_resource()` | URI scheme, optional lister and URI templates | Request-scoped reader and optional lister |

Tool names are 1–128 ASCII letters, digits, `_`, `-` or `.`. Tool inputs are validated against
their JSON Schema; when an `outputSchema` is declared, structured results must match it.
Duplicate names, reserved protocol namespaces and conflicting resource schemes are rejected at
registration.

The `resources` capability is advertised only when every registered scheme provides a lister.
Resource readers and listers remain responsible for checking the full URI and the caller's access
to it.

## Dispatch

`gateway/mcp_dispatch.py` handles a single authenticated request without session state. It
supports `server/discover`, `initialize`, `tools/list`, `tools/call`, `resources/list`,
`resources/templates/list`, `resources/read` and registered extension methods.

Malformed JSON, invalid requests, unknown methods, unknown tools and invalid resource URIs use
JSON-RPC errors. Tool execution failures return an MCP tool result with `isError: true`.
Unexpected handler errors are returned as `-32603` without exposing details.

## Tools

| Tool | Route it stands on | What it does |
|---|---|---|
| `mcp_secret_set` | `PUT /v1/mcp-secrets/{ref}` | Stores an MCP server's token under a name and answers its `vault:` reference |
| `mcp_secret_delete` | `DELETE /v1/mcp-secrets/{ref}` | Deletes a stored MCP server token |

A secret is write-only: no tool returns a stored token, only its reference, and a refusal or failure never
quotes it. Each tool calls its route with the current request, so the key, the workspace and every refusal
are the route's own.

## Current scope

This page describes the shared infrastructure. Individual tools arrive with the platform
modules: harnesses and tasks (#916), capabilities (#917) and memory (#918). The Skills extension
is #919. The stdio shim, progress notifications for long-running tasks and the OpenAPI coverage
check are follow-up work.

The production registry holds the tools listed above; the other modules add theirs. Local verification
used test-only `echo` and `whoami` registrations. The shared path was checked with the official
MCP `2026-07-28` schema, the official Python MCP SDK, and real Claude Code and Codex CLI
connections across recent client versions.
