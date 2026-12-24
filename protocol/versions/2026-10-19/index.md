# Unified Harness Protocol — specification `2026-10-19`

An open standard for running complete agent harnesses as shared infrastructure.

This is the normative specification. For an introduction to what UHP is and why it exists, start at
the [protocol README](../../README.md).

## Chapters

| # | Chapter | Defines |
|---|---|---|
| 1 | [Architecture](architecture.md) | Roles, conformance classes, object model, transport, authentication, design principles |
| 2 | [Lifecycle](lifecycle.md) | Version negotiation, capability discovery, task and session states, concurrency |
| 3 | [Harnesses](harnesses.md) | Discovering, selecting, configuring and managing harnesses; models and availability |
| 4 | [Plugins](plugins.md) | Packages of tools and skills, in the Agent Plugins format, installed into a harness; composition; export |
| 5 | [Environments](environments.md) | A project's files and installed dependencies, built once, read-only in every session that names it; builds, versions, attachment |
| 6 | [Memories](memories.md) | Memory that outlasts a session: a tree of memories with access granted per node, records, recall, providers, and when a harness reaches them |
| 7 | [Tasks](tasks.md) | Running work, the response object, model substitution, idempotency, voice calls |
| 8 | [Streaming](streaming.md) | The event vocabulary, ordering guarantees, reconnection |
| 9 | [Sessions](sessions.md) | Continuing, inspecting, cancelling, sharing, deleting |
| 10 | [Files](files.md) | File input, artifacts, download, retention and scope |
| 11 | [Errors](errors.md) | The error envelope, codes, retry rules, timeouts |
| 12 | [Security](security.md) | Credentials, object scope, artifacts, injection, exhaustion, plugins, environments, memories, error hygiene |
| 13 | [Schema](schema.md) | Machine-readable definitions and how to generate from them |

## Endpoint summary

| Method | Path | Class | Chapter |
|---|---|---|---|
| `GET` | `/v1/uhp` | Core | [Lifecycle](lifecycle.md) |
| `GET` | `/v1/harnesses` | Core | [Harnesses](harnesses.md) |
| `GET` | `/v1/harnesses/{id}` | Core | [Harnesses](harnesses.md) |
| `GET` | `/v1/models` | Core | [Harnesses](harnesses.md) |
| `GET` | `/v1/harnesses/{id}/models` | Core | [Harnesses](harnesses.md) |
| `POST` | `/v1/responses` | Core | [Tasks](tasks.md) |
| `GET` | `/v1/responses/{id}` | Core | [Tasks](tasks.md) |
| `GET` | `/v1/responses/{id}/input_items` | Core | [Tasks](tasks.md) |
| `POST` | `/v1/responses/{id}/cancel` | Core | [Sessions](sessions.md) |
| `DELETE` | `/v1/responses/{id}` | Core | [Tasks](tasks.md) |
| `GET` | `/v1/webhooks/secret` | Optional, capability `webhooks` | [Tasks](tasks.md#9-webhooks) |
| `POST` | `/v1/webhooks/secret/rotate` | Optional, capability `webhooks` | [Tasks](tasks.md#9-webhooks) |
| `POST` | `/v1/sessions/{id}/cancel` | Core | [Sessions](sessions.md) |
| `GET` | `/v1/sessions` | Extended | [Sessions](sessions.md) |
| `GET` | `/v1/sessions/{id}` | Extended | [Sessions](sessions.md) |
| `GET` | `/v1/sessions/{id}/turns` | Extended | [Sessions](sessions.md) |
| `POST` | `/v1/files` | Extended | [Files](files.md) |
| `GET` | `/v1/sessions/{id}/files` | Extended | [Files](files.md) |
| `GET` | `/v1/sessions/{id}/files/archive` | Extended | [Files](files.md) |
| `GET` | `/v1/containers/{cid}/files/{fid}/content` | Extended | [Files](files.md) |
| `GET` | `/v1/containers/{cid}/files/{fid}/pdf` | Extended | [Files](files.md) |
| `GET` | `/v1/bases` | Full, optional | [Harnesses](harnesses.md#32-bases) |
| `POST` | `/v1/harnesses/{id}/realtime/sessions` | Full, optional (`voiceCalls`) | [Tasks](tasks.md#8-voice-calls) |
| `POST` | `/v1/harnesses` | Full | [Harnesses](harnesses.md) |
| `PUT` | `/v1/harnesses/{id}` | Full | [Harnesses](harnesses.md) |
| `DELETE` | `/v1/harnesses/{id}` | Full | [Harnesses](harnesses.md) |
| `GET` | `/v1/harnesses/{id}/skills/{name}/files` | Full | [Harnesses](harnesses.md) |
| `GET` | `/v1/harnesses/{id}/plugins/{name}/files` | Full, `plugins` | [Plugins](plugins.md) |
| `GET` | `/v1/harnesses/{id}/plugin` | Full, `plugins` | [Plugins](plugins.md) |
| `POST` | `/v1/sessions/{id}/share` | Full | [Sessions](sessions.md) |
| `GET` | `/v1/sessions/{id}/share` | Full | [Sessions](sessions.md) |
| `DELETE` | `/v1/sessions/{id}` | Full | [Sessions](sessions.md) |
| `DELETE` | `/v1/traces/{id}` | Full | [Sessions](sessions.md) (older path, same operation) |
| `GET` | `/v1/environments` | Full, capability `environments` | [Environments](environments.md) |
| `POST` | `/v1/environments` | Full, capability `environments` | [Environments](environments.md) |
| `GET` `PUT` `DELETE` | `/v1/environments/{id}` | Full, capability `environments` | [Environments](environments.md) |
| `GET` | `/v1/environments/{id}/files` | Full, capability `environments` | [Environments](environments.md) |
| `GET` `PUT` `DELETE` | `/v1/environments/{id}/files/{path}` | Full, capability `environments` | [Environments](environments.md) |
| `POST` | `/v1/environments/{id}/directories` | Full, capability `environments` | [Environments](environments.md) |
| `POST` | `/v1/environments/{id}/import` | Full, capability `environments` | [Environments](environments.md) |
| `GET` | `/v1/environments/runtimes` | Full, capability `environments` | [Environments](environments.md) |
| `POST` | `/v1/environments/{id}/build` | Full, capability `environments` | [Environments](environments.md) |
| `GET` | `/v1/environments/{id}/builds/{version}` | Full, capability `environments` | [Environments](environments.md) |
| `GET` | `/v1/environments/{id}/versions` | Full, capability `environments` | [Environments](environments.md) |
| `POST` | `/v1/environments/{id}/versions/{version}/activate` | Full, capability `environments` | [Environments](environments.md) |
| `GET` | `/v1/environments/{id}/harnesses` | Full, capability `environments` | [Environments](environments.md) |
| `GET` `POST` | `/v1/memories` | Full, capability `memories` | [Memories](memories.md) |
| `GET` `PUT` `DELETE` | `/v1/memories/{id}` | Full, capability `memories` | [Memories](memories.md) |
| `GET` `POST` | `/v1/memories/{id}/grants` | Full, capability `memories` | [Memories](memories.md) |
| `DELETE` | `/v1/memories/{id}/grants/{grant_id}` | Full, capability `memories` | [Memories](memories.md) |
| `POST` | `/v1/memories/{id}/observe` | Full, capability `memories` | [Memories](memories.md) |
| `GET` | `/v1/memories/{id}/jobs/{job}` | Full, capability `memories` | [Memories](memories.md) |
| `GET` `POST` | `/v1/memories/{id}/records` | Full, capability `memories` | [Memories](memories.md) |
| `GET` `PATCH` `DELETE` | `/v1/memories/{id}/records/{rid}` | Full, capability `memories` | [Memories](memories.md) |
| `GET` | `/v1/memories/{id}/records/{rid}/history` | Full, capability `memories` | [Memories](memories.md) |
| `GET` | `/v1/memories/{id}/records/{rid}/content/{index}` | Full, capability `memories` | [Memories](memories.md) |
| `POST` | `/v1/memories/{id}/records/{rid}/operations/{name}` | Full, capability `memories` | [Memories](memories.md) |
| `POST` | `/v1/memories/{id}/recall` | Full, capability `memories` | [Memories](memories.md) |
| `POST` | `/v1/memories/{id}/graph` | Full, capability `memories` | [Memories](memories.md) |
| `POST` | `/v1/memories/{id}/erase` | Full, capability `memories` | [Memories](memories.md) |
| `GET` | `/v1/memories/{id}/queries` | Full, capability `memories` | [Memories](memories.md) |
| `PUT` `POST` | `/v1/memories/{id}/queries/{name}` | Full, capability `memories` | [Memories](memories.md) |
| `POST` | `/v1/memories/{id}/query` | Full, capability `memories` | [Memories](memories.md) |
| `GET` `POST` | `/v1/memories/{id}/snapshots` | Full, capability `memories` | [Memories](memories.md) |
| `GET` `POST` | `/v1/memories/{id}/consolidations` | Full, capability `memories` | [Memories](memories.md) |
| `GET` | `/v1/memories/{id}/consolidations/{run}` | Full, capability `memories` | [Memories](memories.md) |
| `GET` | `/v1/memories/{id}/consolidations/{run}/changes` | Full, capability `memories` | [Memories](memories.md) |
| `POST` | `/v1/memories/{id}/consolidations/{run}/revert` | Full, capability `memories` | [Memories](memories.md) |
| `GET` | `/v1/memories/providers` | Full, capability `memories` | [Memories](memories.md) |
| `GET` | `/v1/memories/types` | Full, capability `memories` | [Memories](memories.md) |
| `GET` `PUT` | `/v1/harnesses/{id}/memories` | Full, capability `memories` | [Memories](memories.md) |

The `plugins` column entries are served only by a server whose discovery document reports the
`plugins` capability; the capability is optional at every class.

The `memories` entries are served only by a server that reports the `memories` capability, which is
optional at every class as well; within it, named and free queries, types, the media a record may carry, snapshots,
consolidation runs and erase are declared per provider ([Memories §10.2](memories.md#102-the-capability-document)).

## What changed in this version

Against `2026-10-04`, one rule changes and the rest is additive.

- **Retiring a harness may retire its sessions with it, under a stated restore window**
  ([Harnesses §5.3](harnesses.md#53-delete)). A server that reports the new `harness_retirement`
  capability may remove a harness's sessions and responses with it once a restore window it stated
  when the harness was retired has passed; within the window a restore brings them back. It never
  retires a harness mid-task (`harness_busy`), and only a person's own erasure request removes
  their sessions sooner. A server
  that reports it `false`, or says nothing, keeps them, as every earlier version required. The
  delete response gains `sessions` and `restorableUntil`. This is the one change that is not
  additive: a client that relies on a retired harness's sessions staying readable checks the
  capability.
- **A new task may bring its earlier turns** ([Tasks §2.1](tasks.md#21-earlier-turns)), added after
  publication and additive: with the `input_history` capability, the messages before the last `user`
  message are the conversation so far, kept as the session's first turns marked `imported`. Beyond
  a server's bounds the request is read as without the capability, never refused.
- **A task can end by asking the person** ([Tasks §3.2](tasks.md#32-asking-the-person)), added
  after publication and additive: with the `input_requests` capability, a harness that needs one
  answer — a choice, a confirmation, a value, a secret — ends its turn `incomplete` with reason
  `input_required` and the question as an `input_request` item, and the answer is an
  `input_response` item on the next task, chained on that response. Three refusals name what went
  wrong with an answer (`input_not_pending`, `input_request_expired`, `input_response_invalid`),
  and a secret answer never enters the conversation. A server without the capability never asks.
- **Question sets, richer questions, and a harness that never asks**
  ([Tasks §3.2.1](tasks.md#321-question-sets-and-richer-questions)), added after publication and
  additive. With the `input_request_forms` capability:
  - a question may be a `form` of several, or a `number`;
  - a `choice` may take several options or the person's own words;
  - any question may be skipped;
  - a harness's `askUser: false` makes it autonomous, so its tasks never stop to ask.
- **An interrupted turn can be resumed** ([Tasks §3.3](tasks.md#33-resuming-an-interrupted-turn)),
  added after publication and additive: with the `resume` capability, a `resume` item in `input`,
  chained on a response the server itself cut short (`failed`, `error.detail.reason` `interrupted`),
  continues the session and tells the harness it was cut off. The interrupted response says what is
  left (`error.detail.workspace`: `kept`, `checkpoint` or `lost`) and whether the last step may run
  again (`effects_may_repeat`). A resume is single-use (`409 resume_not_pending`). A client sends the
  item only to a server that reports the capability.
- **A task can branch from an earlier response** ([Sessions §1.1](sessions.md#11-branching-from-an-earlier-response)),
  added after publication and additive: with the `session_branching` capability, `branch: true`
  beside `previous_response_id` starts a new session from that response's committed files and the
  transcript up to it, and leaves the original as it was. The response that branched carries
  `metadata.branched_from`, and the new session's detail names its origin. A point that can't be
  one is `409 branch_unavailable`. A server without the capability never branches.
- **Each turn says when it began and ended** ([Sessions §3](sessions.md#3-inspecting-a-session)),
  added after publication and additive: a session's turns carry `created_at` and `completed_at` in
  Unix seconds, `completed_at` `null` while the turn runs or when its end is not known.
- **A call's voice is chosen per model** ([Tasks §8](tasks.md#8-voice-calls)), added after
  publication and additive: a model that speaks lists its `voices` in the model catalog
  ([Harnesses §3](harnesses.md#3-models)), a harness may keep a `voice`, and the optional route that
  places a voice call, `POST /v1/harnesses/{id}/realtime/sessions`, is described with its `voice`
  field. A voice the call's model does not have is `422 voice_unavailable`, before anything is made.
- **A call may say the languages its caller speaks** ([Tasks §8](tasks.md#8-voice-calls)), added
  after publication and additive: `languages` on the call request, BCP-47 codes from the caller's
  device, a hint for the server's transcript of what the caller says. A code that is not one is
  `422 invalid_input`, `param: "languages"`.
- **A background task can call a webhook when it ends** ([Tasks §9](tasks.md#9-webhooks)), added after
  publication and additive: with the `webhooks` capability, `webhook_url` on a request or `webhookUrl` on
  its harness is called once when the response reaches a final state. The call is a small signed event in
  the Standard Webhooks format, retried until it is acknowledged, and never carries the result. A rotated
  secret keeps signing for 24 hours beside the new one.
- **The harness models view's `fallback` is deprecated** ([Harnesses §3](harnesses.md#3-models)),
  after publication: it only ever repeats `default`. Nothing changes on the wire, and it is removed
  no earlier than the second version after this one.
- **Harness writes refuse what they cannot store** ([Harnesses §5.1](harnesses.md#51-create)): a field
  the harness does not have, and a `default_model` its base does not run, are `422`. Both maintained
  servers have done this since 2026-10-10, inside `2026-10-04`; this version states it.

The [changelog](../../CHANGELOG.md) has the details.

## Conformance

A server is conformant at a class when it passes the [conformance suite](../../conformance/) at that
class. Nothing else is a conformance claim — not a self-assessment, not an implementation of the
endpoints, not passing "most" tests.

```bash
pip install -e protocol/conformance
uhp-conformance --base-url https://your-server --api-key "$KEY" --class extended
```

The suite is part of this specification. If the suite and this prose disagree, that is a bug in one
of them and MUST be resolved by changing whichever is wrong — never by leaving them inconsistent.

## Conventions

- MUST / SHOULD / MAY are used as defined in [RFC 2119](https://www.rfc-editor.org/rfc/rfc2119) and
  [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174).
- JSON examples are illustrative; the [schema](../../schema/) is authoritative for structure.
- Field names are `snake_case` on the task surface (inherited from the Responses-compatible shape)
  and `camelCase` on the harness object. This inconsistency is real, is called out here rather than
  hidden, and is retained because changing either would break existing clients for cosmetic gain.
  A future major version SHOULD unify them.
