# Realtime Harness

The `realtime` base runs a **text turn on a realtime speech model**, through the
[Realtime Harness](https://github.com/HarnessRouter/RealtimeHarness) (Apache-2.0, built on
Pipecat). A realtime model is the kind a voice call talks to. This base lets the same harness
that takes calls also answer a typed task, with the same instructions and the same tools, and
lets the verification suites drive it the way they drive every other base.

It is not a coding agent. The model has no shell and no file tools. What it can do is answer,
call the tools of the MCP servers the harness configures, and load the harness's skills.

Voice calls themselves are not part of this base. They are a separate piece of work.

## How a turn runs

Each turn starts one process, `runner/realtime_driver.py`, in the base's own Python
environment. It reads the harness's MCP servers, opens one connection to the model, runs the
turn, and exits. It prints the same event stream Claude Code prints, so nothing downstream is
special to this base.

A realtime model is reached over a WebSocket, which the runner's relay does not forward. The
connection's key still never reaches the turn's process:

1. The turn is given a relay placeholder (`HR_REALTIME_KEY`) and the relay's address.
2. The driver posts the placeholder to the relay. The relay does not forward what the driver
   sent: it makes the request itself, for the turn's model and nothing else, with the real key,
   to the provider's client-secret endpoint (`POST …/realtime/client_secrets`).
3. The provider answers with a short-lived secret for one session (120 seconds to start it).
4. The driver opens the provider's WebSocket with that secret.

The turn's relay route makes that one request, once, and nothing else. Any other path or method
sent with the placeholder, and a second mint, is answered 403 by the relay and never reaches
the provider. Whatever body, query string or headers the caller sends with the mint stay in the
relay.

## Connections

An **Azure OpenAI / Azure AI Foundry** connection **with an API key**. The model id is the
name of the deployment. The catalog holds one model, `gpt-realtime-2.1`, the one the Realtime
Harness was measured on.

A deployment is named by whoever made the resource. Where yours is not named
`gpt-realtime-2.1`, add a model row to the connection (**Keys**, the connection, **Add
model**): the model `gpt-realtime-2.1`, and your deployment's name as its id. The row applies
to a connection saved in the console or through the API. A connection set from the environment
(`HR_SECRET_GLOBAL_HARNESS_CONN_…`) has no rows, so its deployment must carry the model's name.

Not supported yet:

- **A connection that signs in with Microsoft Entra.** Such a connection is always sent
  through the gateway's model broker, and the broker carries neither the client-secret
  request nor a WebSocket. A turn on one is refused with that reason before it starts.
- **An instance that is not in owner trust** (`HR_SANDBOX_TRUST` other than `owner`), for the
  same reason.
- **Any other provider.** OpenAI speaks the same wire and is added when it has a measured
  column. No aggregator carries the realtime socket, and no custom endpoint format names it.

## Installation

`realtime` is opt-in: it is not in the default `HR_BACKENDS`. Add it to install it.

```sh
docker run -e HR_BACKENDS=claude,codex,realtime ...
```

The installer builds a virtual environment of its own at
`/data/agent-tools/realtime-venv` from `docker/locks/realtime.lock.txt`: 70 distributions,
each pinned by version and by the SHA-256 of its files (about 540 MB on arm64, measured
2026-11-25). The environment is separate because
the Realtime Harness's MCP SDK is a major version ahead of the runner's.

The Realtime Harness has no release yet, so the pin is a commit of its main branch, fetched
as a source archive whose digest the lock holds. Two distributions are built from source at
install time, by the unprivileged install user: that archive, and `docopt` (a dependency of
Pipecat's `num2words`), which publishes no wheel.

Set `HR_REALTIME_SPEC` to install the package from somewhere else (a fork, a mirror). Such an
install is not covered by the lock, and the start log says it is not verified.

A base the catalog lists and this instance has not installed is reported as not installed:
the console does not offer it, and a turn on it is refused with that reason.

`HR_REALTIME_PYTHON` selects an existing interpreter for development.

### Licences in the dependency tree

The Realtime Harness is Apache-2.0 and Pipecat is BSD-2-Clause. Two of Pipecat's
dependencies are LGPL: `num2words` (LGPL) and `soxr` (LGPL-2.1-or-later). They are
installed unchanged from PyPI into the base's own environment at first start, like every
other base's dependencies, and are not redistributed in the image.

## Sessions, instructions, tools

- **Sessions.** A provider's realtime session ends with its connection, so the conversation
  is kept in the workspace: `.harness/realtime/<session id>/items.json`. A follow-up turn
  replays it to a new connection. It rides the normal checkpoint. A turn that names a session
  whose file is gone, is not JSON or is not a list emits `system/resume_lost` and starts a new
  one under the same id.
- **The session file is written as the turn goes**, after each answer and each tool result,
  beside the old one and then renamed over it. A turn that is stopped or killed keeps what it
  finished, so a tool call that ran is not run again by the next turn. A turn whose prompt never
  reached the model (the mint was refused, the socket did not open) adds nothing to it, so a
  retry does not ask twice.
- **The session file is read as a claim.** Only the user's and the model's messages, and each
  tool call with its answer for a tool the turn offers, are replayed. A message from any other
  role, an item that is not well formed, and a call with no answer are left out, and so is a call
  to a tool this turn does not offer, with its answer (that pair stays in the file for a turn that
  offers the tool again). The reply carries a note with the counts (`system/notice`). An
  attachment is never written under `.harness/`.
- **Instructions.** The harness's instructions travel in the turn's job and become the
  session's instructions. This base reads no instruction file from the workspace, so the
  settings page calls the box "Instructions".
- **Tools.** Nothing is built in. The tools are those of the harness's MCP servers, read from
  the servers at the start of every turn and offered as `mcp__<server>__<tool>`.
- **A disabled tool** is left out of the session's tool list, so the model is never offered
  it. This holds on every turn of a session, because the list is rebuilt each turn.
- **MCP servers are reached by URL** (streamable HTTP or SSE). A server is reached over SSE
  when it says so or when its address's path ends in `/sse`, the rule the runner uses for every
  base. A stdio server, such as one a plugin declares, cannot be started by this base. It is
  named in `system/mcp_unavailable`, and so is a server that cannot be reached; the turn still
  runs with the rest.
- **Skills** are offered as instructions the model loads when it needs them. See
  [Skills](#skills) below.
- **Environments** are not mounted. A turn that names one is refused.
- **Step budget.** `max_turns` is the number of model steps the turn may take. A turn that
  reaches it ends incomplete at its budget, and a tool call it never answered is not kept in
  the session. A response the provider ends itself (`incomplete`: a content filter, its output
  limit) ends the turn incomplete with the provider's reason (`content_filter`,
  `max_output_tokens`), not at the budget.
- **Time.** The runner hands the driver the cap it enforces on the turn (`timeout_seconds`, at
  most `MAX_TURN_SECONDS`). The driver ends the turn 3 seconds before it (a quarter of the cap,
  for a cap under 12 seconds), counted from the start of its process, and the turn ends
  incomplete with the reason `timeout`.
- **A stop** (a cancel, or the runner's own cap) reaches the driver as SIGTERM, with the
  runner's grace (`HR_REMOTE_STOP_GRACE_S`, 5 seconds) before the kill. The driver cancels the
  response in flight, answers a tool call still running with "cancelled", saves the session and
  reports the turn, with the usage the provider reported before the stop.
- **Usage and the served model** come from the provider's own session events, because the
  relay sees no model call on this base. The driver reads them off the socket as the Realtime
  Harness reads it: the usage of each response as it finishes, and the model the provider's
  `session.created` names (on the pinned commit too, whose harness does not report it). When the
  provider reports no usage the turn carries none, rather than an estimate, and when it names no
  model the result names none, rather than the id that was asked for.

## Skills

A skill is a folder with a `SKILL.md`: a name and a description, then instructions, sometimes
with reference files and scripts beside it. An agent with a file tool reads the folder. A
realtime model reads no files, so this base does what the
[skill format's client guide](https://agentskills.io) gives for that case:

- The name and description of each skill are added to the session's instructions, after the
  harness's own.
- A tool, `load_skill`, returns one skill's instructions when the model asks for them. A skill
  longer than 12,000 characters comes in numbered parts, and nothing is cut.
- A second tool, `read_skill_resource`, returns a text reference file of a skill. It is offered
  only when a skill has one. A file is read only by a path the skill itself listed.

Nothing is executed. This base has no shell, so **a skill that carries scripts is not
offered**: any file under `scripts/`, or a file with a script's extension. That covers the
built-in skills that work by running code. A skill is also left out when its `SKILL.md` is
missing or empty, or when the list has no room for it. Each skill left out is named on the
reply with the reason, and the turn runs with the rest.

Limits to know:

- **The list is capped at 6,000 characters.** A realtime session's instructions and tools share
  one ceiling (16,384 tokens on `gpt-realtime-2.1`), which the harness's instructions and its
  MCP tools also draw on.
- **A loaded skill is part of the conversation, not of the instructions.** It is replayed with
  the session on a follow-up turn. When a long session fills the model's window the provider
  drops the oldest items, a loaded skill among them, and the model has to load it again.
- **Disabling `load_skill`** on the harness withdraws every skill, and the reply says so. So
  does an MCP server that already has a tool of that name: the server's tool keeps the name.
- No published implementation of skills on a realtime model was found to adopt (Pipecat,
  LiveKit Agents and OpenAI's realtime agents were checked on 2026-11-26), so this follows the
  format's guide directly.

Not measured yet: whether a live model loads the right skill unprompted. The tests below run
against a scripted provider.

## Verification

The unit and registration tests need no provider key:

```sh
python -m pytest runner/tests/test_realtime_backend.py runner/tests/test_realtime_route.py
python -m pytest runner/tests/test_realtime_skills.py
python -m pytest gateway/tests/test_realtime_catalog.py gateway/tests/test_instruction_file_label.py
```

The driver's tests run in an environment that has the Realtime Harness installed (they skip
anywhere else), against a scripted provider on the OpenAI realtime wire:

```sh
/data/agent-tools/realtime-venv/bin/python -m pip install pytest
/data/agent-tools/realtime-venv/bin/python -m pytest runner/tests/test_realtime_driver.py
```

These tests check the event stream, that the key never reaches the turn, the one-request
relay route, session replay, the session file read as a claim, tool policy, skills,
unavailable servers, the step budget, a response the provider ends incomplete, a refused mint, a
turn that reaches its time, one stopped by SIGTERM and one killed after a tool call. They do
**not** establish a live provider column. No support-matrix result exists for
this base yet, and none has been copied from another base.
