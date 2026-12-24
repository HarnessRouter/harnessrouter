# UHP conformance suite

**Passing this suite is what "UHP conformant" means.** Not implementing the endpoints, not a
self-assessment, not passing most of it. The suite is in this repository, it runs against any server
over HTTP, and anyone can run it against anyone's implementation.

For native servers, adapters, and remote services, see [Implement a server](../SERVING.md).
The guide compares open-source and closed-source paths, test layers, and the evidence needed
for a scoped conformance claim. Both source models use the same suite and acceptance criteria.

## Running it

```bash
pip install "git+https://github.com/HarnessRouter/harnessrouter.git#subdirectory=protocol/conformance"

uhp-conformance \
  --base-url https://your-uhp-server \
  --api-key "$UHP_API_KEY" \
  --class full \
  --json report.json
```

The installed package includes the schema for its UHP version; it can validate responses without
a repository checkout, and a package that has somehow lost it reports every schema-backed check as
an error of the suite rather than a skip. For development, run `pip install -e protocol/conformance`
from the repository root instead.

`--harness-id` takes the harness's id (`chrn_…` on HarnessRouter), never its name: an id that
matches nothing ends the run before the first task, as does a named harness with no default model
when `--model` is not given. The harness and model the tasks run on are printed before the first
check.

| Option | Meaning |
|---|---|
| `--base-url` | Server root. The suite appends `/v1/...` itself. |
| `--api-key` | Bearer token, or set `UHP_API_KEY`. On HarnessRouter, use a key that belongs to a person, such as one made on the console's API Key page. The memory checks save a standing instruction, which only a person may do. |
| `--class` | `core`, `extended` or `full`. Cumulative — `full` runs everything. |
| `--harness-id` | Run tasks against a specific harness instead of the first one listed. |
| `--model` | Run tasks with a specific model. Required when the harness named by `--harness-id` has no default model: the suite says so and stops before the first task rather than waiting out the task timeout on each. |
| `--task-timeout` | Seconds to allow one agent task. Default 300. |
| `--plugin-mcp-url` | A reachable streamable-HTTP MCP server the plugin checks point a plugin at, or set `UHP_PLUGIN_MCP_URL`. Defaults to the public copy of the suite's own fixture (below). |
| `--only` | Comma-separated check ids, for iterating on one failure. A subset is reported as a partial run, not a class conformance claim. |
| `--json` | Write a machine-readable report. |
| `--plain` | No ANSI colour, for CI logs. |

`--only` keeps the exit-code convention for debugging: `0` means the selected checks did not
fail or error. It does not certify the requested class. Use the JSON `conformant` and `coverage`
fields, or the terminal summary, when deciding whether to publish a class claim.

Exit code is `0` when nothing failed and `1` otherwise, so it drops into CI unchanged.

**The suite runs real agent tasks.** It sends about seven of them, which costs real model tokens and a
few minutes. That is deliberate: the defects worth catching — a stream that never flushes, a
cancellation that never terminates, an artifact that cannot be downloaded — are invisible to
anything that only inspects a schema.

## What it checks

101 checks across three classes.

| Class | Checks | Covers |
|---|---|---|
| **Core** | 41 | Discovery, version negotiation, authentication, the error envelope, harnesses, models, task execution (streaming and not), the event stream, sessions, cancellation, reserved request fields |
| **Extended** | +9 | Session listing and inspection, file input, artifacts, download headers, path-traversal probes |
| **Full** | +51 | Harness create / update / delete, refusal of an unsupported base, skill-folder round trip, MCP and disabled-tool persistence, session sharing, plugins (package round trip, derivation, refusals, export, and a tool call through a plugin's server), the step budget |

Every check names the section of the specification it enforces, so a failure points at the sentence
it violates rather than at a test name.

A few of them are worth calling out, because they catch things a schema check never will:

- **S-04** — `sequence_number` is gapless and monotonic. Without it a client cannot tell a dropped
  event from a server that simply skips numbers.
- **S-09** — the stream is progressive. It measures the spread of event arrival times and fails a
  server that buffers everything and flushes at the end. That is the single most common UHP
  deployment error, it is usually a proxy setting, and it is indistinguishable from a slow agent
  unless something measures it.
- **B-01…B-06** — explicit historical branching, on a server that reports `session_branching`
  (a server without it skips all six): a three-turn file fixture branches
  from its first response, checks the original bytes and absence of the later file, verifies
  the source's files and transcript remain unchanged, checks inspection provenance, and requires
  `branch_unavailable` for a response still running. B-05 sends `branch: true` with no previous
  response but the source session named, and requires `400 invalid_input` with no new turn in that
  session. B-06 continues the branch once and requires the continuation to stay in it without
  `branched_from`. B-01…B-03 and B-05 share four model tasks, B-06 adds one;
  B-04 uses one background task and cancels it after probing. Missing model-created fixtures
  are explicit skips; refusing the valid fresh fixture's branch fails a server that reports the
  capability. The good/defective servers in
  `tests/test_branching_checks.py` pin what each check actually detects.
- **C-03** — a running task really stops. It starts long work, cancels it, and waits for a terminal
  state. A cancel endpoint that returns `200` and leaves the agent running passes every other kind
  of test.
- **T-11** — a background task polled mid-turn reports `in_progress`. The lifecycle table names
  five statuses, and a server that answers with its own internal name for the state (`running`)
  leaves a strict client with nothing to wait for: it waits for `in_progress`, or treats the
  unknown status as an error. HarnessRouter answered a background POST and every poll until the
  turn ended with `running` while its own stream emitted `in_progress` for the same turn.
- **X-07** — artifacts download with `X-Content-Type-Options: nosniff`. Artifacts are
  attacker-influenceable content; served without it, an artifact is stored XSS against the client's
  own origin.
- **X-08** — artifact ids do not traverse out of their container. Probes for `../` and its
  percent-encoded form.
- **X-09** — `POST /v1/files` itself. X-05 sends its file inline, so a server whose upload
  endpoint fails outright still passed the files chapter: HarnessRouter CE 0.17.3 answered every
  upload with 500 and was green. X-09 uploads, holds the file object to the schema and to the byte
  count it was sent, and references the id from a task.
- **P-02/P-06** — a plugin package is derived, not copied, and a harness exports as a package
  that installs again. P-02 fails a server whose own `mcpServers` absorb a plugin's servers, the
  mistake that makes every read-then-write install them twice (an entry the server wrote there
  itself, such as an MCP server it hosts, is not the plugin's and is not counted); P-06 fails an export that carries
  the operator's credentials, and one that omits them without saying so. Both series skip, never
  fail, on a server that reports the `plugins` capability false, because the chapter is optional.
- **P-11** — the one plugin check that runs a task. It installs a plugin whose only server is the
  fixture the run was pointed at, asks the agent to call the fixture's tool with a nonce, and
  expects the fixture's answer back (a function of the nonce the agent cannot produce without
  calling it). P-02 to P-10 read what the server derived and refused; only this one shows an
  agent reaching a plugin's server at run time.
- **T-08/T-09/T-10** — the reserved fields `tools` and `include` are accepted, and reported as
  ignored. Both halves matter: before these, the suite sent neither field, so a server that
  rejected them outright and a server that silently acted on them scored the same as a correct
  one. T-10 covers the third mistake, a server that reports fields the request never sent.
- **T-12**: the step budget, measured. A task sent with `max_step: 1` whose work needs three tool
  calls must end `incomplete`, never `completed` or `failed`. Nothing in the suite sent `max_step`
  before this, so a server that ignored the budget scored as well as one that honoured it. The
  rounds are counted from the response's own items: the tool call and the answer to it are two
  items the server produced, so a model that only claims a call cannot make the count rise. A chain
  that stayed inside the budget says nothing about the rule, so it is skipped rather than failed. A
  server that cannot bound a base may name `max_step` in `metadata.ignored_fields`, which passes.
  The prompt names the three calls and asks for them one at a time: a tool's answer is data, not an
  instruction, so the fixture's "call again" is not what the check relies on.
- **T-13/T-14**: a question for the person (Tasks §3.2), on a server that reports
  `input_requests`. T-13 asks the harness, through the `ask_user` tool the chapter names, for a
  choice between two options, and requires the task to end `incomplete` with reason
  `input_required`, the question as an `input_request` item and in the last message's text; then it
  answers outside the options (`422`, the question stands), names a request the response does not
  hold (`409`), answers (a continuation that ends not failed), and answers again (`409`). T-14 asks
  for a `secret`, answers with a nonce, and reads the task back everywhere a client can, expecting
  the nonce nowhere. A model that never asked measured nothing, so both skip; so does a server
  without the capability. `tests/test_input_requests.py` runs both against a server that gets each
  rule wrong, one defect at a time. On a server whose choice takes the person's own words
  (`allow_other`, §3.2.1), T-13's answer that does not fit is two options on a single choice.
- **T-16/T-17**: question sets and a harness that never asks (Tasks §3.2.1, §3.2.2), on a server that
  reports `input_request_forms`.
  - T-16 asks for a form of a choice and a number from 1 to 5, and requires one `input_request` of
    kind `form`, its questions with their own ids. It then answers:
    - a question the form does not have (`422`);
    - a number outside its range (`422`, and the form stands);
    - the choice with the number skipped (a continuation that ends not failed);
    - again (`409`).
  - T-17 makes a harness with `askUser: false`, reads it back, and tells a task on it to ask. The task
    must not end on a question. The harness is deleted afterwards.
  - The same test file runs both against the stub with each defect.
- **T-18/T-19**: webhooks (Tasks §9), on a server that reports `webhooks`.
  - T-18 sends an `ftp` address and one with a password, on a task and on a harness, and requires `400
    invalid_input` naming `webhook_url`. It reads a harness's `webhookUrl` back, reads the signing secret
    twice, and requires a blocking task to name `webhook_url` in `metadata.ignored_fields`.
  - T-19 is a real delivery, and needs an address at which the server reaches the machine the suite runs
    on: `--webhook-receiver-url http://127.0.0.1:9555`, or `UHP_WEBHOOK_RECEIVER_URL`. The suite listens on
    that port, refuses the first call and accepts the next. It verifies the signature, the event, and that
    the retry has the same `webhook-id` and body. Without the address it skips.
  - That a server shared by several workspaces refuses an internal address (§9.5) is checked by the
    reference server's own tests: the suite cannot tell which kind of deployment it measures.
  - `tests/test_webhook_checks.py` runs both against a server with each defect.
- **T-15**: resuming an interrupted turn (Tasks §3.3). A black-box suite cannot make a server
  restart, so these measure what it can. T-15, on a server that reports `resume`, chains a `resume`
  on a response that is not interrupted and requires `409 resume_not_pending`, then sends a resume
  with no `previous_response_id`, with another item beside it, and twice, and requires `400
  invalid_input` each time, with the response named unchanged. A server without the capability is
  not judged: §3.3 asks it to refuse the item, but requiring that within the version would fail
  servers that conformed before it. That a resume of a real interrupted turn is single-use,
  idempotent and honoured on a lost workspace is checked by the reference server's own tests.
  `tests/test_resume_checks.py` runs T-15 against a server that gets each refusal wrong, one defect
  at a time.
- **R-01…R-08** — session sharing, which is mostly a set of refusals. Sessions §5 requires that a
  shared view be read-only, revocable, and free of credentials, and a check that merely opens a
  link and reads the conversation passes against a server that also lets that link continue the
  task, cancel the run, or upload into the working directory. §5 makes sharing optional, so these
  skip rather than fail on a server that does not implement it. Since §5 named the share object's
  `url` and `DELETE` on the mint endpoint, `R-01`, `R-02` and `R-06` assert both rather than
  discovering them — they used to skip with the missing sentence as the reason.
  `tests/test_session_sharing_checks.py` runs the series against a deliberately wrong server, one
  defect at a time, so each of them is known to fail on the mistake it describes.
- **R-08** — a bodyless `POST` publishes. The series mints through a helper that retries a 400/422
  with `{"enabled": true}`, because a server speaking only that dialect would otherwise skip all
  seven of the checks above — so the retry is what makes the series portable, and it is also what
  hides this sentence: a toggle-only server passes `R-01`…`R-07` on the strength of a request §5
  does not require anyone to accept, while refusing the one it does. `R-08` is the one check that
  does not retry. Its stub defect, `bodyless_rejected`, is what the reference implementation was
  before this series existed.
- **F-03/F-04** — a skill is a folder, and it survives an unrelated edit. A server that stores only
  `SKILL.md`, or that empties a bundle when the harness is renamed, passes every other check: the
  config still looks right, and the loss only shows up later as an agent behaving oddly.

## The plugin fixture

Every plugin check points a plugin at an MCP server, and a host is allowed to refuse a server it
cannot reach at configuration time and record that in `skipped`. Until 2026.9.12.post3 that server
was an unresolvable placeholder, so on such a host the checks measured the refusal instead of the
plugin. The suite now ships the server it needs:

```bash
pip install "uhp-conformance[fixture]"
uhp-conformance-fixture --host 0.0.0.0 --port 8080      # serves http://<host>:8080/mcp
uhp-conformance --base-url https://your-uhp-server --api-key "$UHP_API_KEY" --class full \
  --plugin-mcp-url https://fixture.example.com/mcp
```

It is a streamable-HTTP MCP server with three tools: `uhp_echo`, whose answer is a function of its
input (the prefix `UHP-FIXTURE:` and the text reversed), which is how P-11 proves the agent called
it; `uhp_time`; and `uhp_steps`, whose answer names the step of a chain it is on and asks for the
next one, which is how T-12's work runs one round longer than its budget.
A run defaults to a public copy of the same code at `https://uhp-fixture.harnessrouter.ai/mcp`
(`DEFAULT_PLUGIN_MCP_URL` in the package; `fixture/Dockerfile` is how it is built), reachable from
any host with outbound HTTPS.
A host under test whose agents cannot reach the public internet needs a copy it can reach, and the
address goes on `--plugin-mcp-url`.

The public copy is built from `fixture/Dockerfile`, so it has the tools of the commit it was built
from and not of the commit that runs the suite. A check that needs a tool the copy lacks skips
with the reason; T-12 needs `uhp_steps`, so the public copy has to be rebuilt and redeployed from
the commit that adds it before T-12 can run against the default URL.

## Outcomes

| Outcome | Meaning |
|---|---|
| **PASS** | The required behaviour was observed. |
| **FAIL** | The behaviour was observed to be wrong. A conformance defect. |
| **SKIP** | The check could not run, with the reason recorded. |
| **ERROR** | The check itself broke — a bug in the suite. |

**A skip is never a pass.** The report states skips separately and repeats that they were not
verified, because a suite that hides unrun checks behind a green summary is how a suite starts
lying about the thing it exists to establish.

The JSON report holds itself to the same rule, because it is the artifact published as evidence
for a conformance claim and its reader is frequently not the person who ran it:

- `conformant` is `true` only when every check required by the requested class ran and passed.
  A skipped or unselected check makes it `false`.
- `conformant_with_skips` is `true` only when every required check ran and none failed or errored;
  actual skips are enumerated in `skipped_not_verified`. A partial `--only` run sets this to
  `false` because unselected checks were not attempted.
- `coverage` reports whether all required checks ran, their counts, and the IDs that were not run
  or appeared more than once. A partial run can pass every selected check while still making no
  conformance claim. `highest_class_passed` credits only fully covered and passing classes.
- `suite_version` and `generated_at` (UTC) tie the report to the suite revision and the moment
  that produced it. A report without these fields predates suite `2026.8.11.post1`; the
  checked-in reports from earlier runs are of that older shape.

## Measured implementations

<!-- measured-implementations -->

A row here is evidence, not a certificate: the report linked in the row was produced by the
`conformance-measure` workflow in this repository, against the implementation named, and landed
by a pull request anyone can read. The badge is generated from that report at every site build
and exists only for a class that fully passed with no skips; it says the class, the protocol
version the server served, and nothing else. An implementation that did not pass has no badge.

To be measured, open an issue or comment on your listing pull request with either a reachable
server root or the commands that install and start your server, and a maintainer dispatches the
workflow. Never post a credential there: the maintainer arranges the test credential with you
privately and keeps it as a repository secret the workflow reads (see
[Implement a server](../SERVING.md)). A bring-your-own-key host can be measured too: the suite's
`--header` flag sends the header your server wants, with a key the measurer pays for. Each run
costs about six small model tasks. Re-measure whenever you release: the newest report wins, and
older ones stay as history.

```bash
# What the workflow runs, for a local or self-hosted target
uhp-conformance --base-url http://127.0.0.1:8787 --api-key "$KEY" --class core --plain \
  --label "My Server 1.2.0" --json report.json
# For a host that expects the caller's model key in a header of its own
uhp-conformance --base-url https://uhp.example.com --api-key "$KEY" --class core \
  --header "X-Provider-Api-Key: $MODEL_KEY" --json report.json
```

## Reference implementation results

<!-- conformance-recorded-run:start — regenerated by .github/workflows/conformance-remeasure.yml; do not edit by hand -->
HarnessRouter Community Edition 0.17.3, the reference implementation in this repository, run against a
live instance on 2026-09-15 (suite 2026.9.12):

```
  Summary
    74/74 passed · 0 failed · 0 skipped · 0 errored
    CONFORMANT — UHP 2026-09-12 (full)
```
<!-- conformance-recorded-run:end -->

Both new series were measured against the reference implementation directly, live on a
self-hosted instance, and both measured a real defect before passing:

- `R-01`…`R-07` all pass. Against the reference as it stood, all seven skipped (its share
  dialect wanted `{"enabled": true}` and published no view URL), and behind those skips sat a
  real Sessions §6 violation: a session's share link kept serving the full conversation after
  `DELETE /v1/traces/{id}`, verified live before the fix.
- `T-08`–`T-10` pass, with `T-09` failing against the reference as it stood: `tools` fed the
  idempotency hash and nothing reported it ignored — the silent drop §1.1 now forbids.

A suite that had shipped happy-path checks would have called that server conformant both times.

`R-08` was added afterwards, from a gap the PR that closed those two named in its own body rather
than left to be found: *"a body is OPTIONAL; no body means publish" has no dedicated check yet.*
It passes against the reference and against an independent Go implementation (63/63 `full`, zero
skipped, on the latter). Neither server can currently fail it — which is the argument for the
check, not against it: two implementations agreeing by coincidence is what a specification
sentence is supposed to stop being true by, and nothing in either tree would have noticed one of
them stopping.

The suite is developed against that implementation, which is exactly why the specification says
conformance is defined by the suite and not by the implementation: anything the reference does that
the suite does not require is a HarnessRouter behaviour, not a UHP requirement, and another
implementation is free to do it differently.

Writing and running the suite found four real defects, three in the reference implementation and one
in the suite itself:

1. No capability discovery at all — a client had to guess or learn from a `404`.
2. No protocol version on the wire.
3. Failures returned a bare human string, so a client had to match on prose to decide whether to
   retry.
4. `POST /v1/harnesses` accepted a base the server could not run, deferring the failure to the first
   task — after the client had committed to it. Caught by **F-02** on the first full run.

Testing the tool and skill surface against live agents found three more, none of which any
config-level check would have seen:

5. **Hermes could not use HTTP MCP servers at all.** The image installed an unpinned `mcp` SDK,
   which resolved to a version that removed the symbol Hermes gates HTTP transport on. Every remote
   MCP server configured for that backend was silently dropped, and the agent replied "I can't
   access that tool" — indistinguishable from a model refusal. The SDK is now pinned, verified on
   start-up, and repaired in place on volumes that already have the broken version.
6. **Hermes ignored `disabledTools` entirely.** Claude enforces them with a hard flag and Codex
   receives them as an instruction; Hermes had neither branch, so an operator who disabled a tool
   got no enforcement and no warning.
7. **The MCP URL policy was advisory.** It ran only on the console's "Test connection" button, so
   the console refused a URL that a turn then connected to anyway. It is now one function applied at
   both config time and run time.
8. **Claude's hard block was a no-op, and the product claimed it was hard.** Disabled tools were
   passed as `--disallowedTools`, which belongs to the permission-prompt system — and autonomous
   runs pass `--dangerously-skip-permissions`, which turns that system off. The flag was accepted
   and ignored, so an operator who disabled `Bash` watched the agent run `Bash`. The restriction is
   now written into the runtime's settings file as a deny rule, which the skip-permissions flag does
   not override. Proven both ways against a live agent: with the tool enabled it ran the command;
   with it disabled the agent reported having no such tool and did not run it.

### What these checks do not establish

The suite verifies that `disabledTools` **persists**, not that it is **enforced**. Enforcement is
deliberately not checked, because §4.3 permits instruction-level enforcement, and an agent that
obeys an instruction is indistinguishable over HTTP from a runtime that blocks the tool — so a
behavioural check would pass a server whose block does nothing whenever the model happened to
comply. Defect 8 was a no-op block that a behavioural check would have called conformant on most
runs. Enforcement is verified against the runtime, by disabling a tool and asserting the agent never
invokes it, and it belongs in an implementation's own test suite rather than here.

## Adding a check

A check is a function that asserts one requirement:

```python
@check("T-08", "Tasks reject an empty input", "core", f"{SPEC}/tasks.md#2-input")
def t08(ctx):
    r = ctx.client.post("/v1/responses", body={"input": ""})
    assert r.status == 400, f"empty input returned HTTP {r.status}, expected 400"
```

Rules for a good check:

- **Assert what the specification says, not what the reference implementation does.** Where the
  specification allows latitude, the check must allow it too — otherwise the suite enforces one
  implementation's preferences and every other implementation fails for being different rather than
  for being wrong.
- **Fail with the evidence.** The message should say what was expected, what happened, and why it
  matters. `assert r.status == 200` tells a maintainer nothing.
- **Skip loudly, never silently.** If a precondition is missing, `raise Skip("reason")`.
- **Clean up.** A check that creates a harness deletes it, including when it fails.

Per [GOVERNANCE.md](../GOVERNANCE.md), a specification change is not complete until a check enforces
it — a rule nothing tests is a wish.

## Testing the package

From the repository root:

```bash
pip install -e protocol/conformance pytest build "setuptools>=68" wheel
python -m pytest protocol/conformance/tests -q
```

Without `build`, `setuptools` and `wheel` the two distribution tests skip and say why; the rest of
the suite, the byte-for-byte schema comparison included, runs with the package alone.

The schema in `protocol/schema/` is the source of truth. The package carries an exact copy of the
version named by `UHP_VERSION` in `uhp_conformance/uhp-<version>.schema.json`; copy it again whenever
that schema changes. A byte-for-byte comparison in the tests prevents the packaged copy from
drifting. The distribution tests also build both a wheel and a source distribution, install each
outside the checkout, and check that valid data passes and invalid data fails schema validation.
They use the installed build dependencies and do not fetch packages or call an agent server.
