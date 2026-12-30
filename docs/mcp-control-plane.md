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

## Harness tools

Three tools read harnesses. `gateway/mcp_harnesses.py` defines them, and each answers from the code its REST route
answers from.

| Tool | Input | Answers | REST route |
|---|---|---|---|
| `harness_list` | none | `{"harnesses": [...]}`, newest first | `GET /v1/harnesses` |
| `harness_get` | `harness_id` | one harness | `GET /v1/harnesses/{hid}` |
| `harness_list_models` | `harness_id` | `harness_id`, `backend`, `default`, `fallback` and `models`, each with `available` | `GET /v1/harnesses/{hid}/models` |

Use the `id` returned by `harness_list`. This gateway generates IDs with the prefix `chrn_` followed by
32 lowercase hexadecimal digits. Both ID-based tools take only `harness_id`. A successful call returns the same
JSON in `structuredContent` and in the text content.

**Who can read what.** The endpoint resolves the API key once and the tools use that caller. A key held to a workspace
reads that workspace's harnesses. A Default Workspace key lists the Default Workspace, with the harnesses made before
workspaces existed, and reads any harness of its organization by id. A harness that is unknown, deleted or out of the
key's reach gives the same `harness_not_found`. A calibration credential can't use this endpoint.

**What a harness answers with.** A tool's result goes into a model's context, so a harness is not passed on as REST
returns it. These differ, and every other field a tool gives has its REST name and value:

| REST field | In the tools |
|---|---|
| `env` | `envNames`: the names, never a value, since a literal value can't be told from a secret |
| `systemPrompt` | `hasSystemPrompt` |
| `mcpServers` | `name`, `transport` (`other` when it is not `http`, `sse` or `stdio`) and `enabled`; no address, credential, header, command or argument |
| `skills`, `plugins` | `name` and `enabled`; no files or package |
| `additionalHeaders` | the entries that are header names |
| `memory` | `id`, `name`, `engine`, `scope` and `provisioned`; not the reason |
| `member`, `source`, `notLoaded`, `memory_reason` | not included |

A field added to the REST answer stays out of the tools until it is added in `gateway/mcp_harnesses.py`. Names are
given as they were written, so a secret typed into a name is not hidden. `GET /v1/harnesses/{hid}` also sends an
`ETag`; the tools don't yet.

**Errors.** Invalid tool arguments produce a text-only result with `isError: true`. For a known error such as
`harness_not_found`, the result also includes an `error` object with `type`, `code`, `message` and `param` in
`structuredContent`. Unexpected handler failures use JSON-RPC error `-32603`.

**`readOnlyHint`.** All three tools describe read operations. As on the REST routes, `harness_list` and
`harness_get` may trigger an existing migration of legacy tokens or database settings when the deployment supports it.

`harness_list` is not paged, as its route is not.

## Current scope

The harness tools above are the first to arrive. The others come with their platform modules:
harness changes, tasks, sessions and files (#916), capabilities (#917) and memory (#918). The
Skills extension is #919. The stdio shim, progress notifications for long-running tasks and the
OpenAPI coverage check are follow-up work.

Before any module registered tools, the shared path was checked with test-only `echo` and `whoami`
registrations against the official MCP `2026-07-28` schema, the official Python MCP SDK, and real
Claude Code and Codex CLI connections across recent client versions.
