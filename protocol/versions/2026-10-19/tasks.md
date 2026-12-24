# Tasks

**Unified Harness Protocol, version `2026-10-19`**

A task is one unit of work: input in, a result out. It is the endpoint most clients spend all their
time in.

## 1. Run a task

```http
POST /v1/responses
Authorization: Bearer <token>
Content-Type: application/json
```

```json
{
  "input": "Summarise README.md in three bullets.",
  "model": "claude-sonnet-4.6",
  "metadata": { "harness_id": "chrn_08dae611630d467ab3e67ed792570ae5" },
  "stream": true
}
```

### 1.1 Request fields

| Field | Type | Required | Meaning |
|---|---|---|---|
| `input` | string \| item[] | yes | The work. A bare string is shorthand for one user message. See §2. |
| `model` | string | no | Canonical model id. Omitted means the harness's default. |
| `metadata` | object | no | Client metadata. `harness_id` selects the configured harness (§1.2). `environment` names the environment this task reads, overriding the harness's; refused with `environment_not_found` or `environment_not_ready` before the task starts, and requires the `environments` capability ([Environments §5](environments.md#5-attaching-an-environment)). `memory` names one more memory this task works with, on a server with the `memories` capability ([Memories §9](memories.md#9-an-agent-and-its-memories)). |
| `stream` | boolean | no | `true` streams Server-Sent Events; default `false` returns one JSON object. |
| `previous_response_id` | string | no | Continue the session that produced that response. See [Sessions](sessions.md). |
| `branch` | boolean | no | With `true`, start a **new** session from the end of the response named in `previous_response_id`, leaving its session as it was ([Sessions §1.1](sessions.md#11-branching-from-an-earlier-response)). Requires the `session_branching` capability. Default `false`. |
| `instructions` | string | no | Additional system guidance for this task only. |
| `store` | boolean | no | Whether the server retains the response for later reads. Default `true`. |
| `max_output_tokens` | integer | no | Upper bound on generated tokens. |
| `max_step` | integer | no | Upper bound on agent steps (tool-call rounds) for this task. |
| `timeout_seconds` | integer | no | Wall-clock budget for this task. |
| `tools` | array | no | **Reserved and ignored.** Accepted, never acted on. See §1.4. |
| `include` | string[] | no | **Reserved and ignored.** Accepted, never acted on. See §1.4. |
| `background` | boolean | no | Return as soon as the task is accepted; follow it with the events endpoint. |
| `webhook_url` | string | no | An address the server calls once when this `background` task ends (§9). It wins over the harness's `webhookUrl`; an empty string calls none. Requires the `webhooks` capability. |

A server MUST ignore request fields it does not understand rather than rejecting the request. A
client MUST NOT rely on an unknown field having an effect.

Ignoring MUST be observable. When a server does not act on a field the request carried, it MUST
name that field in `metadata.ignored_fields` on the response — an array of request-field names, in
any order. This is the same principle as model substitution in §1.3: where the server did not do
what the request literally said, the response says so. A silently ignored field is
indistinguishable from an honoured one, and a client cannot tell which it got.

`tools` and `include` are reserved and ignored (§1.4), so a server MUST name them in
`metadata.ignored_fields` whenever a request carries them. A server MUST NOT reject a request for
carrying either.

`max_step` and `timeout_seconds` are budgets, not guarantees of precision: a server MUST stop the
task at or after the budget, MUST report `incomplete`, and MUST NOT report `completed` for work it
truncated.

### 1.2 Selecting the harness

The configured harness is selected by `metadata.harness_id`:

```json
{ "metadata": { "harness_id": "chrn_…" } }
```

- If `harness_id` is absent, the server MUST use a default harness and MUST report which one it used
  in the response `metadata`.
- If `harness_id` names an unknown harness, or one outside the caller's scope, the server MUST fail
  with `404` and `code: "harness_not_found"`.
- If both `previous_response_id` and `harness_id` are present and disagree, the server MUST fail with
  `409` and `code: "harness_mismatch"` (see [Lifecycle §4](lifecycle.md)).

> **Why is the harness in `metadata` rather than a top-level field?**
> Because the task surface is deliberately Responses-compatible (see the
> [README](../../README.md)), and `metadata` is the extension point that surface already defines for
> caller-supplied context. A top-level `harness` field would be a second, conflicting convention for
> the same idea, and every existing Responses SDK would have to be patched to send it.

### 1.3 Model selection and substitution

`model` names a canonical model id, not a provider-specific one. Canonical ids are stable across
providers, so the same request works whether the server reaches a model directly or through an
aggregator.

If the requested model cannot be served for the selected harness, a server MUST NOT fail silently
and MUST NOT pretend it ran what was asked. It MUST do exactly one of:

1. **Fail** with `422` and `code: "model_unavailable"`; or
2. **Substitute** the harness's authorized default, and record the substitution in the response:

```json
{
  "model": "gpt-5.4",
  "metadata": {
    "requested_model": "gpt-5.6-sol",
    "model_fallback": true,
    "model_fallback_reason": "model 'gpt-5.6-sol' is not available for this harness's backend"
  }
}
```

A client can therefore always answer "did the model I asked for actually run?" by comparing `model`
with `metadata.requested_model`.

> This rule exists because its absence is expensive. A server that substitutes silently makes every
> measurement downstream wrong — benchmarks, cost attribution, quality comparisons — and the client
> has no way to detect it. Reporting the substitution costs two fields.

### 1.4 Reserved fields: `tools` and `include`

Both fields arrived with the OpenAI Responses wire shape this version stays compatible with. Neither
was designed for UHP, and neither has ever had defined semantics here. They are **reserved**: a
server accepts them, never acts on them, and reports them under `metadata.ignored_fields` (§1.1).

This is a decision rather than a gap left open, so implementers can stop carrying them as unfinished
work and client authors can stop building on them.

**`tools` cannot mean what it means in the Responses API.** There, the field exists because the
*client* executes tools: the model emits a `function_call`, the client runs it, and returns a
`function_call_output` as input on the next request. UHP puts both of those in `output` (§3.1). The
harness invokes and executes tools itself and reports them as observability. There is no input path
for a tool result, so the loop `tools` implies cannot be completed by a conformant server — not
because implementations are immature, but because the object model has no place for the return leg.
The one input item that answers an output item, `input_response` (§3.2), answers the harness's
question to the person, not a tool the client ran: the harness still executes every tool itself.

**`tools` also cannot mean "MCP servers for this task", which is the other plausible reading.**
[Harnesses](harnesses.md) §4.1 already specifies MCP servers on the harness, with a
field table and the semantics that matter: a disabled entry MUST NOT be contacted, an unreachable
server MUST NOT fail the task. A request-level form would be a second mechanism for one behaviour.

More importantly, it would be an **escalation primitive**. If a request can attach an MCP server,
anyone holding an API key can point the agent at an endpoint of their choosing, and the agent
executes tools server-side with the harness's credentials and workspace access. The harness owner
and the API caller are routinely different parties — a product configures a harness, and its end
users drive tasks against it. Request-level declaration silently moves a capability decision from
the accountable party to any caller. The configured harness is a first-class object precisely so
that decision is made once, deliberately, by whoever owns the consequences.

The durable rule underneath, which applies beyond this field: **narrowing is safe, widening is
escalation.** A future version could reasonably add a typed per-request tool *disable* list. It
should never add a per-request *grant*.

**`include` has no vocabulary.** It is `array of string` with no enumerated values, so any string a
server recognises is one that server named itself. Recognising a value would be inventing a
vocabulary no other implementation shares.

**How an agent gets tools:** configure them on the harness. See
[Harnesses](harnesses.md) §4.1 for MCP servers and §4.2 for skills.

Removal is a question for the next version. This one is additive-only and cannot drop a field, so
the honest form here is to say plainly that these two do nothing.

## 2. Input

`input` is either a string or an array of items.

```json
{ "input": "Summarise README.md" }
```

```json
{
  "input": [
    { "role": "user", "content": [
        { "type": "input_text", "text": "Summarise this report." },
        { "type": "input_file", "filename": "q3.pdf", "file_data": "data:application/pdf;base64,…" }
    ]}
  ]
}
```

| Item type | Purpose |
|---|---|
| `input_text` | Text |
| `input_file` | A file, inline as a data URL in `file_data`, or by `file_id` from a prior upload |
| `input_image` | An image, inline or by `file_id` |

A server at conformance class **Core** MUST accept `input_text`. A server at **Extended** MUST also
accept `input_file` and `input_image`. See [Files](files.md).

One item stands in the array on its own, with no `role`: `input_response`, the answer to a question
the previous response asked (§3.2). A request carries at most one, and only with
`previous_response_id`.

### 2.1 Earlier turns

A task can start from a conversation held somewhere else: a transcript the client kept, or a recorded
run it continues as a task of its own. On a request **without** `previous_response_id`, an `input`
array carries it the way the Responses API reads one: the `user` and `assistant` messages before the
last `user` message, in order, are the conversation so far, and the last `user` message is the work.

```json
{
  "input": [
    { "role": "user", "content": [{ "type": "input_text", "text": "Make a product image of a mug." }] },
    { "role": "assistant", "content": "Here is the mug on a light oak table." },
    { "role": "user", "content": [
        { "type": "input_text", "text": "Make the background white." },
        { "type": "input_file", "filename": "mug.png", "file_data": "data:image/png;base64,…" }
    ]}
  ]
}
```

An assistant message's `content` is a string or an array of `output_text` parts; files travel as
`input_file` in a `user` message, under the limits of [Files](files.md). A server that reports the
`input_history` capability:

- MUST give the harness the earlier messages as the conversation so far, and MUST treat only the last
  `user` message as the task's own message: it is what the task's turn records as the user's.
  `system` and `developer` messages stay instructions for the task, wherever they appear.
- MUST keep the earlier messages in the session as its first turns, before the task's own, each
  marked `imported: true` in [`/turns`](sessions.md#3-inspecting-a-session). An imported turn is
  `completed`, ran no model and costs nothing.
- MAY bound how many earlier messages and how much text it imports. Beyond a bound it MUST NOT
  import any of them and MUST NOT refuse the request for it: the request is read as it would be
  without the capability, so a client that sent such arrays before keeps working. A client that
  needs the turns kept checks that the first turn reads back `imported: true`.

With `previous_response_id`, the session already holds the conversation and this section does not
apply. A client that needs the earlier turns kept MUST check `capabilities.input_history` first: a
server without it may give the harness the last messages alone.

## 3. The response object

```json
{
  "id": "resp_a1b2c3",
  "object": "response",
  "created_at": 1786400000,
  "status": "completed",
  "error": null,
  "incomplete_details": null,
  "previous_response_id": null,
  "model": "claude-sonnet-4.6",
  "output": [
    { "id": "rs_1", "type": "reasoning", "summary": [ { "type": "summary_text", "text": "…" } ], "status": "completed" },
    { "id": "fc_1", "type": "function_call", "call_id": "call_1", "name": "read_file",
      "arguments": "{\"path\":\"README.md\"}", "status": "completed" },
    { "id": "fco_1", "type": "function_call_output", "call_id": "call_1", "output": "…", "status": "completed" },
    { "id": "msg_1", "type": "message", "role": "assistant", "status": "completed",
      "content": [ { "type": "output_text", "text": "- …\n- …\n- …", "annotations": [] } ] }
  ],
  "store": true,
  "usage": { "input_tokens": 5120, "output_tokens": 240, "total_tokens": 5360 },
  "metadata": { "session_id": "hsess7e78…" }
}
```

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes | `resp_`-prefixed |
| `object` | string | yes | Always `response` |
| `created_at` | integer | yes | Unix seconds |
| `status` | string | yes | See [Lifecycle §3](lifecycle.md) |
| `error` | object \| null | yes | Present and non-null only when `status` is `failed` |
| `incomplete_details` | object \| null | yes | Non-null only when `status` is `incomplete`: `reason` says what stopped the work. See [Lifecycle §3](lifecycle.md#3-task-lifecycle) |
| `output` | item[] | yes | Ordered; MAY be empty for a task that produced nothing |
| `model` | string | yes | The model that actually ran |
| `usage` | object \| null | yes | `null` when the server cannot account for usage — never a fabricated zero |
| `metadata` | object | yes | MUST include `session_id`; see §1.3 for substitution fields |
| `previous_response_id` | string \| null | yes | The response this one continues, if any |
| `store` | boolean | yes | Whether this response was retained |

### 3.1 Output items

| `type` | Meaning |
|---|---|
| `message` | Assistant text, in `content[].text`, with `annotations` for artifacts |
| `reasoning` | The agent's summarised thinking, in `summary[].text` |
| `function_call` | A tool the agent invoked, with `arguments` as a JSON string |
| `function_call_output` | The result of that tool call, matched by `call_id` |
| `input_request` | A question the harness asks the person; the task ended on it. See §3.2 |

A client MUST tolerate output item types it does not recognise, and MUST NOT assume any ordering
beyond the array order given. A client that renders only `message` items and ignores the rest is a
valid client.

### 3.2 Asking the person

A harness often needs one answer before it can go on: a choice between alternatives, a confirmation
before an action that cannot be undone, a value it must not guess, a secret it must not invent. On a
server that reports the `input_requests` capability, the harness asks, and the task ends on the
question:

- The response ends `incomplete`, with `incomplete_details.reason` `input_required`. Nothing waits:
  the turn is over and its working directory is kept as after any turn. The question stands until it
  is answered, passed over, or expires. A wait can last days, and a turn held open that long is a
  sandbox held open that long; ending the turn costs the server one resume, which it already does
  for every continuation.
- The question is the response's last `input_request` item.
- The turn's last `message` carries the question as text as well, so a client that renders only
  `message` items shows it (§3.1).

```json
{ "id": "inreq_7c1d", "type": "input_request", "status": "completed",
  "kind": "choice", "prompt": "Which invoice?",
  "options": [ { "id": "left", "label": "Top toolbar" }, { "id": "right", "label": "Sidebar" } ],
  "expires_at": 1760000000 }
```

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | string | yes | `inreq_`-prefixed; what the answer names |
| `kind` | string | yes | `choice`, `confirm`, `free_text` or `secret` |
| `prompt` | string | yes | The question, as the person reads it |
| `options` | object[] | for `choice` and `confirm` | `{ id, label }` each; the answer is one `id`. A `confirm` without options is answered `yes` or `no` |
| `expires_at` | integer | no | Unix seconds; an answer after it is refused |

The answer is an `input_response` item in the next request's `input`, chained on the response that
asked — a normal continuation ([Sessions §1](sessions.md#1-continuing-a-session)), the way a
`function_call_output` answers a `function_call`:

```json
{ "previous_response_id": "resp_a1b2c3",
  "input": [ { "type": "input_response", "input_request_id": "inreq_7c1d", "answer": "left" } ] }
```

| Field | Type | Required | Meaning |
|---|---|---|---|
| `type` | string | yes | `input_response` |
| `input_request_id` | string | yes | The `input_request` it answers |
| `answer` | string | yes | An option `id` for `choice` and `confirm`; any text for `free_text` and `secret` |

A server that reports `input_requests`:

- MUST run the answer as a continuation of the session, and MUST give the harness the answer as the
  person's reply, with the question it answers, so the harness does not depend on its own record of
  having asked.
- MUST refuse an answer with `409` and `code: "input_not_pending"` when the response has no pending
  request with that id: the id is unknown, the request was already answered, or a later task in the
  session passed it over. Not `404`: the response exists, and in this protocol a `404` says the
  addressed object does not.
- MUST refuse an answer after `expires_at` with `410` and `code: "input_request_expired"`. Nothing
  runs during the wait, so this is a check at answer time.
- MUST refuse an answer that does not fit the `kind` or the `options` with `422` and
  `code: "input_response_invalid"`, and MUST keep the request pending for a better one.
- MUST treat any other input chained on a response with a pending question as a normal task that
  voids the question, and MUST name the voided request's id in `metadata.voided_input_requests` on the
  new response. The same request, answered later, is `input_not_pending`.
- MUST keep a `secret` answer out of the conversation. It reaches the harness through a reference of
  the server's own — an environment variable the message names, an entry in the server's secret
  store — and MUST NOT appear in any event, in the stored response, in `GET /v1/responses/{id}`, or
  in its `input_items`.
- MUST refuse a request that carries an `input_response` and no `previous_response_id`, or more
  than one `input_response`, with `400` and `code: "invalid_input"`.

How a harness asks is the server's. A base with a question tool of its own maps it; a base without
one is given a tool, and that tool MUST be named `ask_user` and take the request's fields (`kind`,
`prompt`, `options`), so that a client — and the conformance suite — can ask any harness on a server
with the capability to put a question. Which bases can ask is the server's to say, beside the
capability; a base that cannot asks in prose and the task completes, as before.

This section is additive. A server without the capability never emits `input_request`, and a client
that does not know the item sees a terminal `incomplete` response with the question in its text
(§3.1: a client tolerates item types it does not recognise).

#### 3.2.1 Question sets and richer questions

Before a larger task a harness often needs several answers at once, such as scope, format and level
of detail. Some of them do not fit one option or one line of text. A server that reports the
`input_request_forms` capability (beside `input_requests`) may send these optional fields:

| Field | On | Meaning |
|---|---|---|
| `title` | any | A short line above the question or the set |
| `header` | a question | A short name for it (at most 40 characters), for a tab or a summary |
| `description` | a question | A helper line under it |
| `options[].description` | `choice`, `confirm` | A line under the option's label |
| `multiple` | `choice` | `true`: the answer is one or more option ids |
| `allow_other` | `choice` | `true`: the person may answer in their own words instead of an option |
| `placeholder` | `free_text`, `secret`, `number` | Example text for the answer |
| `min`, `max`, `step` | `number` | The range of the answer, and the step a control moves by |
| `questions` | `form` | 2 to 8 questions, each with its own `id` and the fields above; none is a `form` |

Kind `number` asks for a number. Kind `form` is a set: its `prompt` is the set's title or a one-line
summary, and its `questions` are asked together.

```json
{ "id": "inreq_9f2e", "type": "input_request", "status": "completed",
  "kind": "form", "prompt": "Before I start", "title": "Before I start",
  "questions": [
    { "id": "q1", "kind": "choice", "prompt": "Which kind of project?", "header": "Project",
      "options": [ { "id": "writing", "label": "Writing", "description": "Docs, emails, essays" },
                   { "id": "design", "label": "Design", "description": "Mockups, posters, slides" } ],
      "allow_other": true },
    { "id": "q2", "kind": "choice", "prompt": "Which formats?", "multiple": true,
      "options": [ { "id": "docs", "label": "Documents" }, { "id": "decks", "label": "Slide decks" } ] },
    { "id": "q3", "kind": "number", "prompt": "How detailed, from 1 to 10?", "min": 1, "max": 10 } ] }
```

The answers:

- A form is answered with `answers`, an object from question `id` to answer. A question left out, or
  given `null`, was **skipped**, and `answers: {}` skips them all. A plain-string `answer` to a form is
  the person's reply in their own words to the whole set, so a client that does not render forms
  can still answer one. A form with a `secret` question is not answered this way: the words would
  reach the conversation with the secret in them, so a server refuses them (`422`, below).
- A single question may be answered `null`: it was skipped.
- On a `multiple` choice, the answer is an array of option ids. With `allow_other` it may also hold,
  at most once, the person's own words.
- On an `allow_other` choice, an answer that is not an option id is the person's own words.
- A `number` is answered with a number, or a string that reads as one, within `min` and `max`.

```json
{ "previous_response_id": "resp_a1b2c3",
  "input": [ { "type": "input_response", "input_request_id": "inreq_9f2e",
               "answers": { "q1": "design", "q2": ["decks", "Charts for the board"], "q3": 7 } } ] }
```

A server that reports `input_request_forms`:

- MUST refuse with `422` and `code: "input_response_invalid"`, naming the field in `param`, an answer
  that names a question the form does not have, or that does not fit its question. The request stays
  pending.
- MUST give the harness every question with its answer, the options by their labels, the person's
  own words marked as theirs, and the questions that were skipped.
- MUST keep a `secret` inside a form out of the conversation, as a single `secret` is.
- MUST give the `ask_user` tool (§3.2) `title` and `questions` too. Each question takes `question`
  (or `prompt`), and optionally `header`, `kind`, `options` (each with a `label` and an optional
  `description`), `multiple`, `allow_other`, `placeholder`, `min`, `max` and `step`.

#### 3.2.2 A harness that never asks

A harness that runs unattended, in a pipeline or on a schedule, must never stop to wait for a person.
Its owner sets the harness field `askUser` to `false` ([Harnesses §2](harnesses.md#2-the-harness-object)).
On a server that reports `input_request_forms`, such a harness is **autonomous**:

- its agent is given no question tool, and its base's own question tool is withheld;
- the agent is told to decide for itself and go on, and to say what it chose;
- its tasks never end with reason `input_required`.

`askUser` is `true` when it was never set. A server that reports `input_requests` SHOULD let every
base that takes MCP servers ask; `GET /v1/bases` says which bases can (`takesInputRequests`).

These two sections are additive. A client that knows only §3.2 reads a form's `kind`, `prompt` and
the question text in the turn's last message, and can answer it with a plain string.

### 3.3 Resuming an interrupted turn

A server can end a turn itself: a restart, or a shutdown that drains its running turns. The turn did
not fail and was not stopped by a budget or a question; it was cut. Such a response is
**interrupted**. A server reports it as `failed`, with `error.detail.reason` `interrupted`
([Lifecycle §3](lifecycle.md#3-task-lifecycle)); a budget stop (`max_steps`, `timeout`) and a question
(`input_required`) are not interrupted, and a hard-cap stop keeps the reason `timeout`.

An interrupted response also says what the interruption left behind, beside the reason, in
`error.detail`:

| Field | Type | Meaning |
|---|---|---|
| `workspace` | string | `kept` (the working directory is as the turn left it), `checkpoint` (it is as of the last saved tool step) or `lost` (nothing of it survived) |
| `effects_may_repeat` | boolean | `true` when the step that was running when the turn was cut may run again. A checkpoint cannot tell whether a tool's outside effect happened, so a server MUST send `true` unless it knows no step was in flight |

A client deciding by itself whether to resume reads these two fields; the error's `message` says the
same in words.

On a server that reports the `resume` capability, the client asks for a resume with a `resume` item
in `input`, chained on the interrupted response the way an `input_response` answers a question (§3.2):

```json
{ "previous_response_id": "resp_a1b2c3",
  "input": [ { "type": "resume", "note": "carry on, but skip the tests" } ] }
```

| Field | Type | Required | Meaning |
|---|---|---|---|
| `type` | string | yes | `resume` |
| `note` | string | no | The person's words for the harness, given to it as they are, as an `input_response` answer is |

A server that reports `resume`:

- MUST run it as a continuation of the session ([Sessions §1](sessions.md#1-continuing-a-session)),
  and MUST tell the harness, in the server's own words, that the previous turn was cut off, using the
  base's own resume where it has one. The `note`, when present, reaches the harness as the person's
  words.
- MUST accept a resume whose `workspace` is `lost`. The harness is told the workspace is gone and
  carries on from the conversation alone; refusing it would leave the client nothing better to do.
- MUST refuse a resume with `409` and `code: "resume_not_pending"` when the named response is not
  interrupted, or when a later task in the session has already resumed it or passed it over. A
  resume is single-use and explicit; it never happens by itself.
- MUST honour an `Idempotency-Key` on a resume as on a task (§6): a retry of a request that timed out
  returns the first resume's result and does not start a second continuation.
- MUST refuse a request that carries `resume` and no `previous_response_id`, any other item beside
  `resume` in `input`, or more than one `resume`, with `400` and `code: "invalid_input"`.
- MUST treat any other input chained on an interrupted response as a normal task, as before.

A client MUST check the capability before sending the item. A server that does not report `resume`
SHOULD refuse a `resume` item with `400` and `code: "invalid_input"` rather than read it as an empty
or an ordinary task. It is not required to, since a server conformant before this section may read an
item type it does not know as part of an ordinary task, and a version does not tighten what a server
accepts ([Versioning](../../VERSIONING.md)).

This section is additive. A server without the capability is unchanged. A server MAY add
`workspace` and `effects_may_repeat` to an interrupted response without the capability, since a client
ignores fields it does not know ([Versioning](../../VERSIONING.md)). A later version moves an
interrupted turn from `failed` to `incomplete` with `incomplete_details.reason` `interrupted`, since a
client treats the two classes differently; these fields then move to `incomplete_details`.

## 4. Reading a task back

```http
GET /v1/responses/{response_id}
```

Returns the same response object. A server that retained the response (`store: true`) MUST return it
after completion; a server MAY return `404` with `code: "response_not_found"` for a response created
with `store: false`.

```http
GET /v1/responses/{response_id}/input_items
```

Returns the input the task was created with, for clients that need to reconstruct a transcript
without having stored it themselves.

## 5. Cancelling

```http
POST /v1/responses/{response_id}/cancel
```

See [Sessions §4](sessions.md).

## 6. Idempotency

A client MAY send an idempotency key:

```http
Idempotency-Key: <client-generated-unique-string>
```

A server that advertises `idempotency` MUST, for a repeated key:

- return the result of the **first** request, and
- **not** start a second execution.

If the first request is still running, the server MUST wait for it and return its result rather than
returning a partial or a conflict. Agent tasks are expensive and side-effecting: a retry that runs
the work twice is worse than a slow answer.

Idempotency keys SHOULD be retained for at least 24 hours.

## 7. Deleting

```http
DELETE /v1/responses/{response_id}
```

Deletes the stored response. A server MUST NOT let this cancel a running task — cancellation and
deletion are different intentions, and conflating them means a client cannot clean up history
without stopping work.

## 8. Voice calls

A harness whose model speaks (a realtime model, one that lists `voices` in
[Harnesses §3](harnesses.md#3-models)) can also be talked to: a **call** is a task placed by voice
instead of by `POST /v1/responses`. It is a session of the harness like a typed task, and each spoken
exchange is kept as one of its turns. The route is optional. A server that serves it says so in
`GET /v1/bases` (`voiceCalls`, [Harnesses §3.2](harnesses.md#32-bases)), and a client offers calls only
where `voiceCalls` names the harness's base.

```http
POST /v1/harnesses/{harness_id}/realtime/sessions
Authorization: Bearer <token>
Content-Type: application/json
```

```json
{ "session_id": "hsess_…", "model": "gemini-3.8-live", "voice": "Kore", "time_zone": "Europe/Paris" }
```

Every field is optional:

| Field | Type | Meaning |
|---|---|---|
| `session_id` | string | A session of this harness to continue. Without it, the call starts a new session. |
| `model` | string | The model the call runs on: one of the harness's models that speaks and is `available`. Without it, the harness's own. Anything else is `422` `model_unavailable`, `param: "model"`. |
| `voice` | string | The voice the call speaks in: one of **that model's** `voices`, by `id` (a server SHOULD accept any case). Without it, the harness's own `voice` where the call's model has it, else the model's default voice. Anything else is `422` `voice_unavailable`, `param: "voice"`. |
| `time_zone` | string | The caller's IANA time zone, so the model is told the date and time where the caller is. One the server does not know, or none, is UTC. |
| `languages` | string[] | The languages the caller speaks, as their device lists them: BCP-47 codes, the most likely first (a server SHOULD also accept one comma-separated string). A hint for the server's transcript of what the caller says; a server MAY use only some of them, or none. A code that is not one is `422` `invalid_input`, `param: "languages"`, before anything is made. |
| `max_minutes` | integer | How long the call may last. |
| `max_cost_usd` | number | Where the call stops once what it used reaches this figure. |
| `metadata` | object | The caller's own, as on a task. A server MAY keep only the keys it knows. |

The voice cascades from the model, as the model cascades from the harness: a call names a voice of
the model it runs on, or names none and gets the harness's voice for that model, or that model's
default. A harness's voice that the call's model does not have (one chosen for another model) is
passed over, never refused: the call runs on the model it asked for. A call continuing a session on
another model than the session's last call names a voice of its own model; nothing carries a voice
from one model to another.

A server MUST check `model` and then `voice` before it makes anything for the call: a refused call
creates no session, changes no session it named, and bills nothing. `voice_unavailable` carries
the model it was checked against and that model's voices:

```json
{ "error": { "type": "invalid_request_error", "code": "voice_unavailable", "param": "voice",
             "message": "'marin' is not one of gemini-3.8-live's voices. It speaks in: Zephyr, Puck, …",
             "detail": { "model": "gemini-3.8-live", "available": ["Zephyr", "Puck", "…"] } } }
```

The answer, `201`, says where the device connects and what the call is:

```json
{
  "session_id": "hsess_…", "call_id": "hrrt_…", "continued": true,
  "connect": { "transport": "websocket", "url": "wss://…/v1/realtime/connect", "token": "…",
               "expires_at": "2026-12-01T18:00:00Z" },
  "model": "gemini-3.8-live", "voice": "Kore", "max_minutes": 10
}
```

- `model` and `voice` are what the call runs on and speaks in, after the cascade above, as the
  model's vendor writes the voice. A client shows these, not what it asked for.
- `connect.token` is good for one connection, for a short time. How a device carries the call's
  audio and events over `connect` is the server's own in this version.
- A session with a task or a call already running is `409` `session_busy`. A `session_id` that is
  not one of this harness's sessions in the caller's scope is `404` `session_not_found`.

Each spoken exchange is a turn of the session: in its `turns`, `realtime: true` and `voice`, the
voice the call spoke in ([Sessions §3](sessions.md#3-inspecting-a-session)), and on its stored
response, `metadata.voice`. A typed task on the same session answers in text and names no voice.

## 9. Webhooks

A client that runs a task with `background: true` can be told when it ends instead of asking. A server
that reports the `webhooks` capability calls an address the client gives it. The capability is optional
at every class.

### 9.1 Setting the address

- `webhookUrl` on a harness ([Harnesses §2](harnesses.md#2-the-harness-object)) is called for every
  background task the harness runs.
- `webhook_url` on the request (§1.1) wins over the harness's for that task. An empty string calls none.

An answer to a question (§3.2) starts a new response, and its address is chosen as for any request: its own
`webhook_url`, else the harness's. A server MUST NOT carry over the address the answered response was sent
with.

The address is used only when `background` is `true`. A streaming or blocking caller already receives
the result, so a server MUST NOT call the harness's address for such a task, and MUST name a request's
`webhook_url` in `metadata.ignored_fields` (§1.1).

The address MUST be `http` or `https`, with no user name or password. A server MUST refuse an address it
will not call when it receives it, with `400`, `code: "invalid_input"` and `param: "webhook_url"`, and a
message that says why. A refused request starts no task, and a refused harness write changes nothing.

### 9.2 The event

The server calls the address when the response reaches a final state: `completed`, `failed`, `cancelled`
or `incomplete`. A task that ends by asking the person (§3.2) is in a final state, and the event names the
reason `input_required`.

```http
POST /hooks/harness
Content-Type: application/json
webhook-id: whd_9f2c51d07be84e6f8a3d1c20b7e4f951
webhook-timestamp: 1797552000
webhook-signature: v1,K5oZfzN95Z9UVu1EsfQmfVNQhnkZ2pj9o9NDN/H/pI4=
```

```json
{
  "type": "response.incomplete",
  "id": "whd_9f2c51d07be84e6f8a3d1c20b7e4f951",
  "created_at": 1797552000,
  "data": {
    "response_id": "resp_0b3e",
    "status": "incomplete",
    "incomplete_details": { "reason": "input_required" },
    "url": "https://harness.example.com/v1/responses/resp_0b3e"
  }
}
```

| Field | Type | Required | Meaning |
|---|---|---|---|
| `type` | string | yes | `response.` and the response's status |
| `id` | string | yes | The delivery's id, the same as the `webhook-id` header |
| `created_at` | integer | yes | When the response ended, Unix seconds |
| `data.response_id` | string | yes | The response that ended |
| `data.status` | string | yes | Its final status |
| `data.incomplete_details` | object \| null | yes | `reason`, when the status is `incomplete` and the reason is known; else `null` |
| `data.url` | string | no | Where the result is read. Left out by a server that has no public address configured |

The event says that a response ended. It MUST NOT carry the response's output, files or error: the client
reads those with its own credentials (§4).

`data.url` is made only from the public address the server's operator configured. A server MUST NOT build
it from anything in a request, such as `Host`, `X-Forwarded-Host` or `Forwarded`, since a caller who sets
those would point a receiver at an address of its choosing.

### 9.3 Verifying a call

The headers follow the [Standard Webhooks](https://www.standardwebhooks.com/) specification, so a receiver
can use an existing library.

- `webhook-signature` is one or more signatures separated by a space, one for each secret that signs at
  the time of the attempt. Each is `v1,` and the base64 HMAC-SHA256 of
  `{webhook-id}.{webhook-timestamp}.{body}`, over the body's exact bytes, keyed with the bytes that the
  base64 text after `whsec_` decodes to. A receiver MUST accept the call when any one signature matches a
  secret it holds.
- `webhook-timestamp` is the time of the attempt, in Unix seconds. A receiver SHOULD refuse a call whose
  timestamp is more than five minutes away from its own clock.

```http
GET /v1/webhooks/secret
POST /v1/webhooks/secret/rotate
```

Both answer `{ "object": "webhook.secret", "secret": "whsec_…", "previous_expires_at": 1797638400 }`.
`secret` is the workspace's current secret. Each workspace has one, made when it is first needed, and a server
MUST store it encrypted. An address is signed for the workspace that set it: the harness's for a harness's
address, the caller's for a request's.

Rotating makes a new current secret, and the one it replaces keeps signing for 24 hours.
`previous_expires_at` is when that ends, in Unix seconds, and `null` when no earlier secret signs. Every
attempt in those 24 hours, retries of earlier events included, carries a signature under each secret. The
window is longer than the reference server's whole retry schedule (§9.4), so a call already waiting when
the secret is rotated verifies under both, and a receiver has a day to take the new one. A second rotation
inside the window drops the oldest secret, so no more than two sign. Neither route ever returns the earlier
secret.

Reading or rotating the secret needs the rights that manage the workspace's API keys
([Architecture §5](architecture.md#5-authentication)): a caller of the organization, and a key held to one workspace reaches that
workspace's secret alone. A running agent's credential MUST NOT reach either route, since an agent that
holds the secret could sign an event of its own.

### 9.4 Delivery

- A receiver acknowledges with any `2xx`. Any other answer is a failure, a redirect included, and a server
  MUST NOT follow a redirect.
- A server MUST retry a failed call with increasing delays, and MAY give up after a bounded number of
  attempts. The reference server makes six over about 2.5 hours: at once, then 10 seconds, 1 minute,
  5 minutes, 30 minutes and 2 hours after the attempt before.
- Delivery is at least once. `webhook-id` and the body are the same on every attempt, so a receiver MUST
  expect a repeat and SHOULD drop it by `webhook-id`.
- A response has one event. A server MUST NOT send a second one with another `webhook-id` for the same
  response.
- A server MUST keep the deliveries it owes across a restart. A task that the server itself lost
  ([Lifecycle §3](lifecycle.md#3-task-lifecycle)) is owed its call too.

### 9.5 Addresses the server must not reach

A webhook address is typed by a user and called by the server. On a deployment that several workspaces
share, a server MUST refuse an address that resolves to a loopback, private, link-local, carrier-grade
NAT or other internal address, when it is set and again when it is called. On the call it MUST connect to
the address it checked, so that a name that changes its answer in between cannot reach the internal
network. A server that one operator runs for itself MAY allow its own network, where a receiver on
`localhost` is ordinary.
