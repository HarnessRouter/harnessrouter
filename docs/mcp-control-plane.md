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

The harness tools in `gateway/mcp_harnesses.py` share the gateway's public REST operations.
The gateway resolves the caller once per request and uses that caller for workspace and permission checks.

| Tool | Input | Answers | REST route |
|---|---|---|---|
| `harness_list` | none | `{"harnesses": [...]}`, newest first | `GET /v1/harnesses` |
| `harness_get` | `harness_id` | one harness | `GET /v1/harnesses/{hid}` |
| `harness_list_models` | `harness_id` | `harness_id`, `backend`, `default`, `fallback` and `models`, each with `available` | `GET /v1/harnesses/{hid}/models` |
| `harness_create` | `name`, `base` and optional settings | saved harness including its new `id` | `POST /v1/harnesses` |
| `harness_update` | `harness_id`, `name`, unchanged `base` and replacement settings | saved harness | `PUT /v1/harnesses/{hid}` |
| `harness_delete` | `harness_id` | `id`, `deleted` and, when applicable, `memory_kept` | `DELETE /v1/harnesses/{hid}` |

Use the `id` returned by `harness_list` or `harness_create` as `harness_id`. The gateway generates
IDs with the prefix `chrn_` followed by 32 lowercase hexadecimal digits. Successful calls return
the same JSON in `structuredContent` and in the text content.

### Creating, replacing and deleting a harness

Create and update take the snake_case fields from the gateway's `HarnessBody` model directly
in `arguments`. See `tools/list` for the generated schemas. For example, a `tools/call` request
can use these parameters to create a harness without attaching memory.

```json
{
  "name": "harness_create",
  "arguments": {"name": "Reviewer", "base": "codex", "memory": "none", "max_step": 8}
}
```

**Update replaces the configuration.** Start from your original settings. The result of
`harness_get` omits sensitive values. If the harness has a system prompt, environment variables,
an environment, servers, skills, plugins, disabled tools or header names and the call leaves one
out, the update fails with `settings_missing`, names what is missing and changes nothing. Send an
empty value (`""`, `[]`, `{}` or `null`) to clear a setting. The REST route has no such check and
clears what a request leaves out. The base cannot change. As with REST, updating
preserves the source and memory attachment, and omitting `ask_user` preserves its value.

Clients that can set HTTP headers per call can send `Idempotency-Key` with `harness_create`.
Within 24 hours, retrying the same request with the same key in the same workspace returns
the original harness. If the harness has been deleted, the retry creates a new one.

For `harness_update`, send the `ETag` from a REST read in the optional `If-Match` header.
A stale version fails with `precondition_failed` before replacement.

Deleting a harness again within its 30-day retention period keeps the original deletion time.
Sessions and responses remain. Update and delete carry both `destructiveHint` and
`idempotentHint`. Create has neither hint enabled.

### Access and responses

A workspace key can only manage harnesses in its workspace. A Default Workspace key lists
the Default Workspace, including harnesses made before workspaces existed, and can access
any harness in its organization by id. An unknown or out-of-scope id gives `harness_not_found`,
as does a read or update of a deleted harness. Calibration credentials cannot use this endpoint.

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
`structuredContent`. Write errors that could quote submitted values use a generic message.
Unexpected handler failures use JSON-RPC error `-32603`.

**`readOnlyHint`.** Only the first three tools describe read operations. As on the REST routes, `harness_list` and
`harness_get` may trigger an existing migration of legacy tokens or database settings when the deployment supports it.

`harness_list` is not paged, as its route is not.

## Built-in skills

`server/discover` advertises `resources` and the [Skills extension](https://modelcontextprotocol.io/extensions/skills/overview)
(`io.modelcontextprotocol/skills`). A client can learn how to use the tools without installing a
separate skill package:

1. Call `skills/list`. Pass `nextCursor` back as `cursor` while there are more pages. Each entry
   includes the URI of its `SKILL.md`, the frontmatter and a manifest of all its files.
2. To look up one skill again, call `skills/get` with that exact `uri`. The result's `skill`
   matches the entry in the list. Both methods return `ttlMs: 0` and `cacheScope: "private"`.
3. Call `resources/read` with a manifest URI, also sending it as `Mcp-Name`. Read `text` as UTF-8
   or decode `blob` from base64. The manifest's `size` and `sha256:` digest cover the original
   bytes. An unknown URI returns `-32602`.

`gateway/mcp_skills.py` takes a snapshot of `gateway/control_skills/<name>/` at startup. Each
folder needs a `SKILL.md` whose YAML `name` matches the directory and whose `description` says
when to use it. All files there are visible to **every authenticated control-plane client**.
Keep workspace data and credentials out. Links are rejected; a skill can contain up to 512 files
and 16 MiB in total. The gateway serves the files, never runs them. Restart to pick up changes.

Write each tool example as a fenced `mcp-tool-call` block containing one JSON `tools/call`
params object (`name` and `arguments`). `gateway/tests/test_mcp_skills.py` checks the examples
against registered tool names and input schemas without executing the calls.

## Current scope

The catalog is empty until the first built-in skills ship (#919). Workspace skills are not exposed.
Clients without the extension still use `tools/list` and `tools/call` as before.

Further tools will cover tasks, sessions and files (#916), capabilities (#917) and memory (#918).
The stdio shim, progress notifications for long-running tasks and the OpenAPI coverage check are
follow-up work.

Before any module registered tools, the shared path was checked with test-only `echo` and `whoami`
registrations against the official MCP `2026-07-28` schema, the official Python MCP SDK, and real
Claude Code and Codex CLI connections across recent client versions.
