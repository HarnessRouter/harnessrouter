# Realtime Harness

The `realtime` base runs a **text turn on a realtime speech model**, through the
[Realtime Harness](https://github.com/HarnessRouter/RealtimeHarness) (Apache-2.0, built on
Pipecat). A realtime model is the kind a voice call talks to. This base lets the same harness
that takes calls also answer a typed task, with the same instructions and the same tools, and
lets the verification suites drive it the way they drive every other base.

It is not a coding agent: the model has no file tools. What it can do is answer, call the tools of
the MCP servers the harness configures, load the harness's skills, and run one shell command at a
time in the task's sandbox with its one built-in tool, `run_command` (see [run_command](#run_command)),
which has no network.

A setup on this base also takes **voice calls**. In the console, a Realtime setup has the same
message box as other setups, with a **Start call** button beside Send: a message typed there is a
typed turn, and once a call is on, the person talks, and the conversation streams into the task as
it happens (the caller's words while they speak, the steps and tool calls included), drawn the way
a typed task is drawn. During a call the bar's top line also takes typed words, which go out on the
call (`realtime.input.text`) and are answered aloud as speech is. Hanging up ends the call. Calls
exist only on this base. See [Voice calls](#voice-calls) below.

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
   to the provider's own mint: Azure's client-secret endpoint (`POST …/realtime/client_secrets`),
   or Gemini's ephemeral-token endpoint (`POST /v1beta/auth_tokens`, the key in `x-goog-api-key`).
3. The provider answers with a short-lived secret for one session (120 seconds to start it). A
   Gemini token is good for one session of the turn's model, which it holds whatever the session
   asks for.
4. The driver opens the provider's WebSocket with that secret: the OpenAI realtime wire on Azure,
   or the Live API's `BidiGenerateContentConstrained` method on Gemini.

The turn's relay route makes that one request, at most twice (the turn's connection and its one
retry, below), and nothing else. Any other path or method sent with the placeholder is answered 403
by the relay, and a third mint 401 `invalid_credential`; neither reaches the provider. Whatever
body, query string or headers the caller sends with the mint stay in the relay.

**A turn that fails before it begins is tried once more** (Realtime Harness 0.4.10). When its first
try fails for a reason a new connection may not meet, it mints again and opens a new connection:
the provider could not be reached (the mint or the socket failed, or the mint answered 5xx or 429),
or it failed on its own side (a `server_error`). Only before anything reached the turn's stream (no
text, so no tool ran) and with no tokens counted; never for a stop, a timeout, a full context or a
request the provider refused. The turn's `result` event says `attempts` (1 or 2), and after two,
`first_attempt_error`: the first try's `type`, `code` and `param`, never its words. A turn whose second
try fails too fails with the second one's reason.

## Connections

The catalog holds two models, each on its own kind of connection. `gpt-realtime-2.1` is the
default.

| Model | Connection | Measured |
|---|---|---|
| `gpt-realtime-2.1` | **Azure OpenAI / Azure AI Foundry**, with an API key | The Realtime Harness's eleven realtime checks, on Azure OpenAI (2026-10-27) |
| `gemini-3.8-live` | **Google AI Studio**, with a Gemini API key | The Realtime Harness's eleven realtime checks, on the Gemini API (2026-11-30) |
| `gemini-3.8-live` | **Google Cloud (Vertex AI)**, with the instance's Google Cloud credentials; calls only | The Realtime Harness's eleven realtime checks, at the location `eu` (2026-12-21) |

A setup's model picks the connection: a Gemini Live model is reached on the instance's Google AI
Studio connection, `gpt-realtime-2.1` on its Azure OpenAI one. With more than one connection of that
kind, the model is served by the one chosen under **Keys**, "Which key serves each model" (the
integrations document's `model_map`), else by the first that can serve it; a typed turn and a call on
the same setup use the same one. `HR_REALTIME_GOOGLE_INTEGRATION` names the Google connection for
calls outright.

**Azure OpenAI.** The model id is the name of the deployment.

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
- **Any other provider.** OpenAI speaks Azure's wire and is added when it has a measured
  column. No aggregator carries a realtime socket, and no custom endpoint format names one.

**Google Cloud (Gemini Live on Vertex AI), to keep calls in the European Union.** Set
`HR_REALTIME_VERTEX_PROJECT` to your Google Cloud project and `HR_REALTIME_VERTEX_LOCATION` to `eu`. Google
[processes the call inside EU member states](https://docs.cloud.google.com/gemini/platform/resources/data-residency)
there, which the Gemini API does not promise. `us` or a region that serves the model also works.

- **Sign-in:** the gateway uses Google's
  [Application Default Credentials](https://cloud.google.com/docs/authentication/application-default-credentials):
  mount a credentials file and name it in `GOOGLE_APPLICATION_CREDENTIALS`. The account needs the Vertex AI
  User role on the project, and nothing more.
- **On Azure, without a key file:** a managed identity of the gateway's app can sign in through a Google Cloud
  [workload identity pool](https://cloud.google.com/iam/docs/workload-identity-federation). Set all four:
  `HR_REALTIME_VERTEX_AZURE_CLIENT_ID` (the identity), `HR_REALTIME_VERTEX_AZURE_RESOURCE` (the app
  registration its token is for), `HR_REALTIME_VERTEX_POOL` (the pool's provider,
  `//iam.googleapis.com/projects/…/providers/…`) and `HR_REALTIME_VERTEX_SERVICE_ACCOUNT`. With only some of
  them set, calls are refused.
- **The credentials stay in the gateway.** Google Cloud has no short-lived token for one call, so the voice
  service opens each connection through this gateway, as for GPT-Live, and the gateway signs in.
- **One place only.** With either name set, a Google AI Studio connection is never used for a call. If the
  settings or the sign-in are wrong, the call is refused.
- **Calls only.** A typed message on `gemini-3.8-live` is refused on such an instance.
- It needs the Realtime Harness 0.4.17 or later.

**Google AI Studio (Gemini Live).** The connection's key is a Gemini API key (`AIza…`, or a
newer `AQ.` key); its base address stays Google's (`…/v1beta/openai`), and no model row is needed:
the id is Google's own. The key is sent to Google only, in `x-goog-api-key`, to mint each turn's
and each call's ephemeral token. A key restricted to IP addresses must allow the instance's
outbound address, over IPv6 as well when the instance reaches Google over IPv6.

What differs on Gemini Live, measured on `gemini-3.8-live` (Realtime Harness design §1.8):

- **It answers in audio only.** A typed turn's text is Google's transcript of what the model
  said, and the turn is billed as audio output.
- **A turn ends a few seconds after its answer.** The Live API closes a turn once its audio would
  have finished playing (about 4 s for one sentence), and the turn's usage comes then.
- **Tools are declared blocking**, so a tool call, its result and the answer are one turn.
- **The served model is not reported**: the Live API names none. The token holds the session to
  the turn's model.
- **Voices.** Gemini Live has voices of its own, Google's thirty prebuilt voices (`Puck` by default),
  and a call on it names one of them: `GET /v1/models` lists each realtime model's `voices`. The
  harness passes it to Google as the session's prebuilt voice. See
  [docs/voice-calls.md, "Voices"](voice-calls.md#voices).
- **The caller's words are transcribed by Google**, which guesses each line's language when it is
  given none, so a short English line can come out in Spanish. A call carries the caller's device
  languages as a hint (`languages`), and the harness (0.2.5 and later) hands them to Google. See
  [docs/voice-calls.md, "The caller's language"](voice-calls.md#the-callers-language).

## Installation

`realtime` is in the default `HR_BACKENDS`. Where you set `HR_BACKENDS` yourself, name it there to
install it, or leave it out for an instance with no voice.

The installer builds a virtual environment of its own at
`/data/agent-tools/realtime-venv` from `docker/locks/realtime.lock.txt`: 74 distributions,
each pinned by version and by the SHA-256 of its files. The environment is separate because
the Realtime Harness's MCP SDK is a major version ahead of the runner's.

The Realtime Harness is installed from its release wheel (0.4.26, `HR_REALTIME_VERSION`), named in
the lock by URL and SHA-256, as System One's is. Nothing is built at install time.

**What 0.4.8 to 0.4.26 change for an operator.**

- **Nothing is cut** (0.4.8). Text goes whole to the model, the caller and the record: what the
  caller types, a tool's result and every error a provider or a tool gives. And a long call's
  provider is no longer left to drop the oldest of its conversation on its own, which dropped what
  the call was placed with first and said nothing.
- **What a call does when the model's context is full** is the setup's choice (0.4.8, with three
  sizes in 0.4.9): `when_context_is_full`, `context_window_tokens`, `context_reserve_percent` and
  `context_target_percent`. By default (`end_call`) nothing is dropped, and a call whose context is
  full ends with the reason `context_full`: a setup whose long calls should go on says
  `drop_oldest`. See
  [When the conversation fills the model's window](#when-the-conversation-fills-the-models-window).
- **What a call dropped is said** (0.4.9): `realtime.context.dropped` on the call's events.
- **A session the harness no longer holds** (0.4.8): it answers `410 session_expired` for a finished
  session past its retention, and `409 call_ended` for a task result sent to a call that has ended.
  This gateway reads a 410 as a 404: the call is `provider_lost`, and billed by the clock where its
  record can no longer be read. It sends no task results to a call.
- **A typed turn that fails before it begins is tried once more** (0.4.10), on a new connection
  ([How a turn runs](#how-a-turn-runs)).
- **Every tool result gets an answer** (0.4.11), on an OpenAI or Azure realtime call: a result
  counts as answered only by a response that began after it arrived, so a result that lands while
  the model is speaking, or while it answers the caller's next question, is asked for once that
  answer ends. Each result's line in the log says how it was answered (`call.tool_result
  answered_by=response|rth`), and the session record counts the ones the harness asked for
  (`answered_by_harness`). From 0.4.12, an answer cut off before it says anything leaves its results
  owed again (`call.tool_result_requeued`), for the next answer to take in.
- **A tool call waits for the setup's tool time limit** (0.4.13), on Streamable HTTP and SSE alike: it
  was cut after 30 seconds of silence before. A tool server whose connection broke is connected to
  again before the next call (`call.tool_server_reconnect`). 0.4.14 requires the MCP SDK 2.4 or later.
- **While a call of the model's is still running, the caller hears only that the work is under way**
  (0.4.15): never which tools it uses, or what it has so far.
- **The latest mute or unmute is the one in force** (0.4.16). A page that muted and unmuted as its call
  began could leave the whole call muted. Up to two minutes of audio sent before the provider is ready
  is kept and reaches it in order.
- **A task's result sent again goes into its call once** (0.4.16): the items route reads
  `Idempotency-Key`.
- **Gemini Live runs on Google Cloud too** (0.4.17), in the location you choose, such as the EU.
- **On a GPT-Live call the caller's words are streamed once as they are said** (0.4.18). Each new word
  came with all the words before it. What the task keeps was right, and is unchanged.
- **A brain model that fails is said on the call** (0.4.19). When its provider refuses it, the call says
  the brain model can't be used, with the provider's HTTP status. When it is slow, the caller hears that
  the work is still under way.
- **Tools a server adds during a call can be used in that call** (0.4.20). When a tool server says its
  tools changed, they are listed again, and the next answer has the new ones. A tool that was taken
  away, or whose inputs changed, is refused with a plain reason.
- **If the voice doesn't say an answer, it is shown as text** (0.4.21), on a GPT-Live call: in the call
  and in what the task keeps.
- **A tool call whose answer never came says so** (0.4.23): the model is told that it isn't certain whether
  it was done, and to check before asking again.
- **A command's output is also kept to what the call still has room for** (0.4.25).

An instance pinned to an older release (`HR_REALTIME_VERSION`) runs as before: the context settings
are fields it does not know, and a typed turn is tried once.

**Its log.** The Realtime Harness writes one line to the container's log for each step of a call:
the set-up (the model, the size of the instructions, the number of tools), the provider accepting
or refusing it (with the provider's code), and the end (the reason, the minutes, the turns). From
0.4.9 the set-up line also says the call's `when_context_is_full` and `context_window_tokens`, and a
call that drops part of its conversation logs each drop with the event's numbers. Sizes and codes
only: no line holds what anyone said, the instructions or a tool's result. Before 0.4.7,
its library's debug lines, which hold the conversation, went to the log too; upgrading removes them.

It is installed with its `gemini` extra (Google's `google-genai`), which a call on Gemini Live runs
on. A Realtime Harness older than 0.2.0, set with `HR_REALTIME_VERSION` or `HR_REALTIME_SPEC`, does
not speak Gemini Live: on it, a typed turn on `gemini-3.8-live` fails at once with "The Realtime
Harness installed on this instance does not run Gemini Live models", before anything is minted,
and so does a call's first connection.

Set `HR_REALTIME_SPEC` to install the package from somewhere else (a fork, a mirror). Such an
install is not covered by the lock, and the start log says it is not verified.

A base the catalog lists and this instance has not installed is reported as not installed:
the console does not offer it, and a turn on it is refused with that reason.

`HR_REALTIME_PYTHON` selects an existing interpreter for development.

### Licences in the dependency tree

The Realtime Harness is Apache-2.0 and Pipecat is BSD-2-Clause. Pipecat's core install requires
two LGPL packages, `soxr` and `num2words` (with its `docopt`), which the harness does not use: it
stands in for `soxr` when that is absent (RealtimeHarness 0.1.0, `standins.py`), and never
imports `num2words`. The lock leaves all three out, and the venv is installed with `--no-deps`,
so it holds none of them. The `gemini` extra adds `google-genai`, `google-auth`, `requests`,
`tenacity` and `distro` (Apache-2.0), `urllib3` and `charset-normalizer` (MIT), and `pyasn1` and
`pyasn1-modules` (BSD-2-Clause).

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
- **The date and time.** A realtime model is told no date by its provider, so the session's
  instructions carry one line, after the harness's own, that says when the turn starts, in UTC, since
  a typed turn names no time zone: `Now: Tuesday 1 December 2026, 07:19 (UTC).` A call says it in the
  caller's time zone (`time_zone`, [below](#starting-a-call)).
- **Tools.** One is built in, `run_command` ([below](#run_command)). The rest are those of the
  harness's MCP servers, read from the servers at the start of every turn and offered as
  `mcp__<server>__<tool>`.
- **A disabled tool** is left out of the session's tool list, so the model is never offered
  it. This holds on every turn of a session, because the list is rebuilt each turn.
- **MCP servers are reached by URL** (streamable HTTP or SSE). A server is reached over SSE
  when it says so or when its address's path ends in `/sse`, the rule the runner uses for every
  base. A stdio server, such as one a plugin declares, cannot be started by this base. It is
  named in `system/mcp_unavailable`, and so is a server that cannot be reached; the turn still
  runs with the rest.
- **Skills** are offered as instructions the model loads when it needs them. See
  [Skills](#skills) below.
- **An environment** is what `run_command` runs with: the setup's project files, read-only at
  `/env/<name>`, and its installed packages (its Python virtualenv, its `node_modules`, its system
  packages) on the command's `PATH`, `PYTHONPATH` and `NODE_PATH`, as on every other base. The
  session's instructions carry the environment's section, where the project is and how it is run, as
  every other base's instruction file does, when the turn offers `run_command`. See
  [run_command](#run_command).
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
  longer than 250,000 characters (what the provider takes in one item, less room for the part's
  own line) comes in numbered parts: each part says which it is and how many there are, every part
  can be asked for by number, and nothing is cut.
- A second tool, `read_skill_resource`, returns a text reference file of a skill, whole, in parts
  the same way when it is long. It is offered only when a skill has one. A file is read only by a
  path the skill itself listed, and every file the skill holds is named.

**A skill that carries scripts** (any file under `scripts/`, or a file with a script's
extension) runs them with `run_command`. Where the turn has the tool, such a skill is offered like
any other: its scripts are among the files `read_skill_resource` reads, and `load_skill` adds the
folder the runner wrote the skill to in the workspace (`.harness/skills/<name>`, where every
typed turn on this base finds its skills), so the model can run them by path from the workspace
(`python3 .harness/skills/<name>/scripts/…`), where the files they write belong. A skill whose own instructions ask for its
folder is followed. A script has no network, like every command.
Where the turn has no `run_command` (the setup disables it, or the instance cannot run commands),
such a skill is not offered, with the reason "it runs scripts, and no commands can be run on this reply".

A skill is also left out when its `SKILL.md` is missing or empty. Each skill left out is named on
the reply with the reason, and the turn runs with the rest.

Limits to know:

- **Every skill is listed whole**, with its name, title and description. A realtime session's
  instructions and tools share one ceiling (16,384 tokens on `gpt-realtime-2.1`), which the
  harness's instructions and its MCP tools also draw on. A reply whose instructions, the list
  among them, are longer than its model takes fails before anything is opened, with an error that
  names the size asked and the model's ceiling; nothing is cut to fit. Turn some skills off, or
  shorten the agent's instructions.
- **A loaded skill is part of the conversation, not of the instructions.** It is replayed with
  the session on a follow-up turn. When a long session fills the model's window the provider
  drops the oldest items, a loaded skill among them, and the model has to load it again.
- **Disabling `load_skill`** on the harness withdraws every skill, and the reply says so. So
  does an MCP server that already has a tool of that name: the server's tool keeps the name.
  An MCP server's own `run_command` keeps that name the same way: the built-in is not offered on
  the turn, the reply says so, and the skills that carry scripts are left out.
- No published implementation of skills on a realtime model was found to adopt (Pipecat,
  LiveKit Agents and OpenAI's realtime agents were checked on 2026-11-26), so this follows the
  format's guide directly.

A voice call offers the same skills by the same rules: see [Skills in a call](#skills-in-a-call).

Measured once on `gpt-realtime-2.1` (2026-11-30): asked for a desk's code word, which one of its
skills held, a typed turn called `load_skill` for that skill unprompted and answered from it. The
tests below run against a scripted provider.

## run_command

One shell command in the task's sandbox, for a typed turn and for a call alike. The model sends
`{"command": "…", "timeout_seconds": n}` and reads back JSON: `exit_code`, `duration_ms`, `stdout`,
`stderr`, and `timed_out` with a note when the command passed its time.

**Where it runs.** In the sandbox the runner gives every base's agent: the session's own uid behind
the self-hosted write-wall (`HR_SESSION_UIDS`, what the image runs), or the session's own container
(`HR_SANDBOX_PER_SESSION`), in the task's workspace, as `bash -c` with nothing on stdin.

- On a **typed turn** the driver is that process already (the runner starts it as the session), so
  the command is the driver's own child, as a CLI agent's shell is.
- On a **call**, the Realtime Harness runs the call's tools beside the gateway, outside every
  sandbox, so it never runs a command: the gateway hands the call one more MCP server, `shell`
  (`POST /v1/mcp/call-shell`), with a credential that names the setup and the call. It lists the
  tool while the call is placed and runs a command only while the call is live; it opens nothing
  once the call has ended, and nothing of another setup. Each command goes to the runner
  (`POST /exec`), which runs it as the task's session in the task's workspace, restored from its
  checkpoint first as a turn's is. One command at a time per call; a command is refused while a
  typed turn of the task runs.

**With the setup's environment.** A Realtime setup's commands run with its environment, on a typed
turn and on a call alike: the project's files at `/env/<name>` (`$PROJECT_ROOT`), read-only and
shared, and its packages on `PATH`, `PYTHONPATH` and `NODE_PATH`, so `python3` is its virtualenv's
and a package it installed imports without installing anything. A command reads its own setup's
environment and no other. An environment adds no network and no credential: the command still has
no network (below), and the variables an environment sets pass the same scrub as the rest of the
command's environment. A typed turn naming an environment that has nothing built yet is refused
before it starts (`environment_not_ready`), as on every base; on a call, each command is refused
instead, and the model reads why ("this setup's environment has no built version yet"), so a
command never runs without the environment its setup names.

**Nothing falls back to a host.** The tool is offered only where the runner says commands can run:
in a sandbox, and where its network filter proves itself on the kernel (below). Otherwise it is not
offered, and the reason is said: on a typed reply as a note ("the run_command tool was not offered
on this reply: …"), and on a call as the note its thread opens with. A setup that disables
`run_command` (it is listed among the base's tools as **Shell**) is not offered it, and nothing is
said.

**No network.** What the model reads can be written by anyone (a calendar event, a page a tool
fetched), so a command must not be a way to send anything anywhere. Every command starts through
`runner/no_network.py`, which installs a seccomp filter on itself and then becomes the command; the
filter cannot be removed and is inherited by everything the command starts:

- `socket()` of any family but `AF_UNIX` fails (`EACCES`): no TCP or UDP to the internet or to this
  box's own loopback, where the gateway, the runner and a turn's relays listen, and so no DNS. Local
  `AF_UNIX` sockets stay, which programs use among their own processes (LibreOffice's pipe).
- `io_uring`, `ptrace`, `process_vm_readv`/`writev`, `pidfd_open` and `pidfd_getfd` fail (`EPERM`),
  so no other process's connection is borrowed; a system call of a 32-bit or x32 ABI kills the
  command; `no_new_privs` is set, so no setuid program gains a privilege.
- On a typed turn the command runs as the driver's own user, so the driver makes itself
  non-dumpable while it offers the tool: its `/proc/<pid>/environ` and `/proc/<pid>/mem` are closed
  to the command.

The platform keeps no egress allowlist for a sandbox, so a command has no network at all; a skill
script that needs the internet fails. Where the filter cannot be installed (not Linux, another
architecture than x86_64 or aarch64, a kernel without seccomp) the tool is not offered ("this
instance cannot keep a command off the network"), and a command that reached the launcher anyway is
not run.

**No credential.** A command's environment is the turn's (the runner's own, less every
secret-shaped name), less every credential-shaped name again (the turn's relay placeholders, a
platform token) and less every variable of the setup whose value came from a secret reference. A
call is never sent those values. The setup's plain variables stay.

**Limits.** At most 8,000 characters of command. A typed turn's command runs at most 300 seconds
(60 when it names none) and never past the turn's own end; a call's at most 25 (20 when it names
none), and a call that offers the tool gives the harness a 30-second tool timeout, so a command ends
and says so before the harness stops waiting. Both streams come back whole, as they came, up to
what one answer carries: 24,000 characters of output together, counted as the conversation has them, and
never more than the conversation has left, so that one answer never fills a call (at least 2,000, so the
exit code and the last error are always there). What is left is known for `gpt-realtime-2.1`,
`gemini-3.8-live` and a GPT-Live agent whose brain is `gpt-6.1-sol`. With a very small window of your own,
several commands in one call can still fill it. A command that prints more still runs to its end. Its answer has the beginning and a
larger part of the end, where errors and results stand, and between them, where the gap is, how many
bytes are not there (`bytes_not_carried` has the numbers too) and how to read them: send the output to
a file in the workspace and read the file in pieces. A long stdout never takes stderr's place, nor the
other way round. Whatever the command leaves running ends with it; one
past its time gets SIGTERM, then SIGKILL two seconds later.
At most 30 commands a minute and 200 a reply, or 200 a call.

**Files.** A command writes into the task's workspace. A typed turn's files are the task's as every
base's are, kept when the turn ends. A call's spoken turn that ran a command ends the same way, when
the turn is kept (as it completes, or at the hang-up for the last one): the files it created or
changed are attached to the turn as file cards (`files` in `GET /v1/sessions/{id}/turns`, each with
its download), and the task's workspace is checkpointed, so they are listed by
`GET /v1/sessions/{id}/files` and the next turn or call starts from them. A command still running
is waited for first. The call's end keeps the workspace again only when a command ran after the
last turn that kept it. Not for a call whose task is being deleted.

**Branching a call's turn.** Each spoken turn says whether it can be branched (`branchable`), as a
typed turn does. A turn that ran a command branches from its own checkpoint. A turn that ran none
changed no file, so it takes no checkpoint of its own (a call's quick exchanges cost nothing more):
a branch from it restores the files as the turn before it left them. A turn with no earlier point
in its task (a call's first exchanges in a new task, before any command) cannot be branched. A
branch is made as a typed branch is (`POST /v1/responses` with `branch: true`), or by a call placed
with `branch_from` (below); a new call in the branch starts from what was said up to that turn.

## Voice calls

A call is a task of a Realtime setup, like a typed one. It is carried by the
[Realtime Harness](https://github.com/HarnessRouter/RealtimeHarness), which runs beside the
gateway: the person's device sends its audio to the harness and hears the model from it, the
harness holds the provider's connection and runs the call's tools, and the gateway places the
call, follows it, keeps what was said and meters it. Audio is never kept.

```
device ── POST /v1/harnesses/{id}/realtime/sessions ──▶ gateway ──▶ Realtime Harness (the call is created)
device ◀── session_id, connect {url, token} ─────────── gateway
device ══ PCM16 audio and events over a WebSocket ═══════════════▶ Realtime Harness ══▶ the model
device ── GET /v1/sessions/{session_id}/events ───────▶ gateway ◀── the call's events
device ── GET /v1/sessions/{session_id}/turns ────────▶ gateway (each exchange, kept as it completes)
device ── POST /v1/realtime/sessions/{session_id}/end ▶ gateway ──▶ Realtime Harness (hung up)
```

### What a call needs

Calls are on in the image, with nothing to set. What one needs is a key:

- An Azure OpenAI connection with a realtime deployment, as for a typed turn on this base, or for a
  setup on `gemini-3.8-live`, a Google AI Studio connection with a key. The harness holds no key:
  for each connection it opens, it asks the gateway for a short-lived credential good for that one
  call. On Gemini that is an ephemeral token for one session of the call's model, taking the call's
  messages for as long as the call may last; Gemini closes a connection after about ten minutes,
  and the harness resumes the session on the same token. A Gemini call on an instance with no
  Google AI Studio key answers 503 `provider_error` when it is placed.

The rest is there already. The base's venv holds the harness, and the image starts it beside the gateway,
listening inside the container only. A device's connection to it goes over the console's own address
(`/api/harness/v1/realtime/connect`), signed in as every other request there is; a proxy in front of the
console has to pass WebSockets. A browser gives a page the microphone on `https://` or `localhost` only.

To have devices connect to the harness directly instead, give the `wss://` address they reach it at as
`HR_REALTIME_HARNESS_PUBLIC_URL`, and publish its port (`HR_REALTIME_HARNESS_PORT`, 8790) behind TLS.

`HR_REALTIME=0` turns calls off: placing one answers 403 `realtime_not_enabled`.

`HR_REALTIME_PROVIDER` is `harness`, the default. Set to `azure`, calls would go straight from
the browser to the provider, which cannot stream a call's conversation back or keep it, so an
instance set that way places no call (503 `realtime_needs_harness`).

`GET /v1/bases` says whether calls are on: `voiceCalls` is
`{"transport": "websocket", "bases": ["realtime"]}`, or `null` when they are off.

### Starting a call

`POST /v1/harnesses/{harness_id}/realtime/sessions`, as the setup's caller (the same checks as
a typed turn on it). The body is optional:

| Field | |
|---|---|
| `session_id` | A task of this setup to continue. Without it, the call starts a new task. |
| `branch_from` | A reply (response id) in one of this setup's tasks, with no `session_id`: the call starts a new task branched from it, made as a typed branch is (the files as they stood when the reply ended, the conversation up to it), and starts from what was said up to it. A reply that cannot be branched is **409** `branch_unavailable`, before anything is made; a call that then does not start leaves no branch. |
| `model` | The realtime model this call runs on: one of the realtime base's models that this instance serves (`GET /v1/models`, `backends.realtime`, each marked `available`). Without it, the setup's own model. |
| `time_zone` | The caller's IANA time zone, such as `America/Los_Angeles` (the console sends the browser's). The call's instructions say the date and time it starts there, in one line after the call's own: `Now: Monday 30 November 2026, 23:19 (America/Los_Angeles).` A zone this instance's time zone database does not list, or none, is UTC. |
| `languages` | The languages the caller speaks, as their device lists them (the console sends the browser's, the first four): language codes such as `en-US`, the most likely first, as a list or one comma-separated string. On a Gemini Live call they are a hint for Google's transcript of what the caller says; an OpenAI call is given none. Every one is kept, in order; a code that is not one, or more than 32 codes, is **422** `invalid_input` (`param: "languages"`), before anything is made. See [docs/voice-calls.md, "The caller's language"](voice-calls.md#the-callers-language). |
| `voice` | One of the call's model's voices, by the vendor's name, in any case (`GET /v1/models` lists each realtime model's `voices`). Without it, the setup's own voice where the model has it, else the model's default (`marin` on OpenAI's, `Puck` on Gemini Live). Any other is **422** `voice_unavailable` (`param: "voice"`, the model's voices in `error.detail.available`), before anything is made. See [docs/voice-calls.md, "Voices"](voice-calls.md#voices). |
| `max_minutes` | How long the call may last, 1 to 30 (default 10). |
| `max_cost_usd` | Where the call stops when its tokens reach this figure. |

- **A new task** (no `session_id`) is listed at once, as a running task titled "Voice call",
  while the call runs.
- **A task continued** (`session_id`): the model starts from what was said in it, typed turns and
  earlier calls alike. The session's turns, all of them and oldest first, are added to the call's
  instructions; the call's first turn follows the task's last response. A call whose instructions
  are longer than its model takes (16,384 tokens on `gpt-realtime-2.1`) answers **422**
  `invalid_input` (`param: "session_id"`), naming both numbers, before anything is made.
- **Each call picks its model**, as each typed turn does: a task may hold a call on `gpt-realtime-2.1` and
  then one on `gemini-3.8-live`. A call continuing a task on another model than its last call starts from
  what was said in it all the same, and its turns, its live events and its bill carry its own model.
  A `model` that is not one of the realtime base's models, or that no connection here serves, answers
  **422** `model_unavailable` (`param: "model"`) before anything is made.
- **Each call picks its voice**, one of its own model's, and the voice cascades from the model: the console's
  call bar has one picker whose menu lists the models and then the chosen model's voices; a model chosen that
  lacks the voice goes back to that model's default. Its turns and its live events say the voice it spoke in.
- A setup on another base answers **409** `realtime_base_only` ("Calls are for Realtime
  setups.").
- A task with a call already live, or a typed turn running, answers **409** `session_busy`.
  A task of another setup, or one the caller cannot reach, answers 404 `session_not_found`.

The answer, 201:

```json
{
  "session_id": "hsess…",
  "call_id": "hrrt_…",
  "continued": false,
  "connect": {"transport": "websocket", "url": "wss://<console>/api/harness/v1/realtime/connect",
              "token": "<one connection, within a minute>", "expires_at": "2026-11-30T18:00:00Z"},
  "model": "gpt-realtime-2.1", "voice": "marin", "max_minutes": 10, "tools": [],
  "skills": [], "skills_unavailable": [], "run_command": true,
  "client_secret": "<the same token>", "connect_url": "<the same url>", "transport": "websocket",
  "expires_at": "…", "deployment": "gpt-realtime-2.1", "client_tools": []
}
```

`tools` names the setup's plug tools the call was offered (the harness also reaches the setup's
own MCP servers). `run_command` says whether the call offers it ([run_command](#run_command)).
`skills` names the skills the call offers, and `skills_unavailable` each one it
leaves out, `{name, reason}` (see [Skills in a call](#skills-in-a-call)); both are `[]` for a setup
without skills. The last six fields repeat `connect` in the shape the first version answered.

### When the conversation fills the model's window

A long call can fill its model's context. A setup on the realtime base says what its calls do then
(`POST /v1/harnesses` or `PUT /v1/harnesses/{id}`, in snake_case or camelCase; a read shows each in
camelCase, `null` when it gives none):

| Field | Default | |
|---|---|---|
| `when_context_is_full` | `end_call` | `end_call` or `drop_oldest`. |
| `context_window_tokens` | none | The model's window in tokens, as you state it: nothing on this instance holds a figure for any model. Read by `drop_oldest` only. A whole number; `0` is none. |
| `context_reserve_percent` | 20 | With a window: dropping starts once what the model read for an answer passes the window less this share. 1 to 99. |
| `context_target_percent` | 60 | Dropping goes on until the conversation is about this share of the window. 1 to 99, and at most 100 less the reserve (each read as its default when the setup gives none). |

A field a write leaves out is kept; `null` removes it. Anything else (another word, a fraction, a
string, `true`, a pair over 100), or any value on a setup of another base, is **422**
`invalid_input` naming the field, and nothing of the write is kept. The source is the setup alone:
a setup that gives none is placed exactly as before, and the harness's defaults hold.

- **`end_call`**: nothing is dropped. When the provider says the conversation is longer than the
  model can read, the caller gets an `error` event with code `context_full`, and the call ends with
  the reason `context_full` (the task's end reason too). On Gemini Live there is no compression
  either, so a Gemini call ends at Google's own session limits.
- **`drop_oldest`**: the harness drops the oldest of the conversation and goes on, never what
  the call was placed with (its earlier conversation) and never the latest exchange. With a window
  given, once what the model read for an answer passes the window less the reserve, it drops the
  oldest before the next answer, down to the target; with or without one, an answer the provider
  refuses for a full context is asked again once after a drop. Each drop is a
  `realtime.context.dropped` event: `context`, `trigger` (`proactive` or `refused`), `items`,
  `freed_tokens_est`, `window_tokens`, `window_from`, `read_tokens`, `estimate_tokens` and
  `placed_items`, numbers only. The task's turns keep everything that was said; only the model no
  longer has it. On Gemini Live, which cannot delete an item, the provider's own
  sliding window compresses the context instead.

A typed turn on the setup is handed the same settings as its calls, so the two have one
configuration. A typed turn is read whole all the same, as before: a conversation longer than the
model reads fails with the provider's reason.

### Tools and skills in a call

A call has the tools a typed turn on the setup has: the tools of its MCP servers (its own and its
plugins'), its plugs through the plugs server, under the same consent, and `run_command`, served by
the gateway and run by the runner in the task's sandbox ([run_command](#run_command)). The Realtime Harness
runs them, and offers each by the tool's own name (`uhp_echo`, not `mcp__fixture__uhp_echo`). The
thread shows each call with its arguments and the tool's own answer, or `<kind>: <why>` for a
refusal, as a typed turn's does.

A tool the setup disables is neither offered to a call nor run for it, whichever server has it, the
plugs server included: disabled by the name a person sees (`mcp__<server>__<tool>`), it is that
server's; disabled by a bare name, it is every server's, as on a typed turn. The answer's `tools`
does not name a disabled plug tool.

### Memory in a call

A call on a setup with a memory reads and writes it as a typed turn does: its instructions carry the
same Memory section, recalled for the conversation the call continues (else for what the setup is
for), and it has the same memory tools. Where the setup keeps each person's memory apart, the call
reaches the memory of the person it is for, worked out as for a typed turn (`metadata.user`, or the
person calling from the console), and has none when no one is named.

What is said on a call is kept in its task, not sent to the memory when the call ends. The agent
keeps what the caller asks it to remember with `memory_remember`, and is told that nothing else is
kept.

### Skills in a call

The Realtime Harness knows nothing of skills, so the gateway serves them to the call itself, by the
rules a typed turn's driver uses ([Skills](#skills)): the setup's own skills, its enabled plugins'
skills and the image's built-ins.

- The name and description of each skill the call offers are added to the call's instructions,
  after the setup's own.
- The call is handed one more MCP server, `skills`, on the gateway (`POST /v1/mcp/call-skills`),
  which offers `load_skill`, and `read_skill_resource` when a skill has a reference file. It comes
  first among the call's servers, so its `load_skill` is the one the instructions name. Its
  credential names the setup and the call, and opens nothing once the call has ended.
- A skill that carries scripts is offered when the call offers `run_command`: `load_skill` names
  the folder it is written to in the task's workspace (the runner writes the setup's skills there
  with the call's first command), and its scripts run with `run_command`. Without the tool it is
  not offered.
- A skill that carries scripts on a call without `run_command`, and one whose `SKILL.md` is missing
  or empty, are not offered; disabling `load_skill` withdraws them all.
  Each one is named, with the reason, in the answer's `skills_unavailable`, and the call's thread
  opens with a note that says so (`_Note: the skill was not offered on this call: "…" (it runs
  scripts, and no commands can be run on this reply)._`): the first turn of the call, said before anything the
  model says, streamed and kept like any turn. A built-in left out is not named, as on a typed turn.
  When `run_command` is not offered for a reason, the same note says that too.

### The device

The device opens `connect.url?token=<connect.token>` as a WebSocket. The address is the one set as
`HR_REALTIME_HARNESS_PUBLIC_URL`. Without that setting, a request with an API key gets the address on
`HARNESS_PUBLIC_BASE_URL`, else on the `https://` address it was sent to, which a proxy in front has to pass on
(`Host` and `X-Forwarded-Proto`). Where neither is known, and for the console's own page, it is the path
`/v1/realtime/connect` alone: put the address you call the API at in front of it, with `wss://` for `https://`.
A client that takes both:
`const url = connect.url.startsWith('/') ? api.replace(/^http/, 'ws') + connect.url : connect.url`, where `api` is
for example `https://<console>/api/harness`. Binary messages are PCM16
mono audio at 24 kHz, both ways. Text messages are JSON events; the first one the device gets is
`realtime.session.resume_token`. The device may send four events, `realtime.input.mute`,
`realtime.input.unmute`, `realtime.response.cancel` and `realtime.session.end`; anything else is
ignored and counted. Closing the socket with code 1000 hangs up. Any other drop pauses the call
for 20 seconds, within which the device can come back at the same URL with its resume token.

### Watching the call: `GET /v1/sessions/{session_id}/events`

A server-sent event stream, read as the task's other reads are (its organization, its
workspace). It starts with a `: connected` comment and writes a `: keepalive` comment every 15
seconds. While a call is live on the task, it sends the call **from its first event**, then each
event as it happens, and ends with `realtime.session.ended`. With no call live it sends
`realtime.session.ended` at once, with the reason the last call ended for (`no_call` when the
task never had one).

Each model turn is sent as the events `POST /v1/responses` with `stream: true` sends for a typed
turn, in the same shapes, with `response_id` (the turn's id) added to each:

| Event | Carries |
|---|---|
| `response.created`, `response.in_progress` | `response`: `{id, object: "response", status: "in_progress", model, previous_response_id, output: [], metadata: {session_id, realtime: true}, …}` |
| `response.output_item.added` | `output_index`, `item`: a `message` (role assistant, `content: []`), a `function_call` (`call_id`, `name`, `arguments: ""`), or a `function_call_output` (`call_id`, `output`) |
| `response.content_part.added` | `item_id`, `output_index`, `content_index: 0`, `part: {type: "output_text", text: ""}` |
| `response.output_text.delta` | `item_id`, `output_index`, `content_index: 0`, `delta`: the next words of what the model is saying |
| `response.output_text.done`, `response.content_part.done` | the whole of what that message said (`text`, `part`) |
| `response.function_call_arguments.delta`, `.done` | `item_id`, `output_index`, `delta` / `arguments` |
| `response.output_item.done` | `output_index`, the finished `item` |
| `response.completed` | `response` with its `output` and `usage` (`input_tokens`, `output_tokens`, `total_tokens`) |
| `response.failed` | `response.status` is `cancelled` when the caller cut the model off, `failed` when the turn failed |
| `response.incomplete` | the provider ended the response itself |

A turn is sent from its first item: a turn in which the model said and called nothing is not
sent, and is not kept. A call that leaves a skill out starts with one more turn, before any of the
model's: the note that names it (one message, `metadata.notice` on the kept turn). Around the turns:

| Event | Carries |
|---|---|
| `realtime.input_transcript.done` | `item_id`, `transcript` (what the caller said, one utterance), `response_id`: the turn those words are the input of, or `null` while they wait for the model's answer (the next turn takes them) |
| `realtime.session.live` | the call is connected: `model`, `tools`, `max_call_minutes` |
| `realtime.speech_started` | the caller started speaking (over the model, when it was talking) |
| `realtime.session.paused`, `.resumed` | the device dropped and came back (`resume_within_seconds`) |
| `realtime.session.provider_reconnected` | the provider's connection was replaced mid-call |
| `realtime.context.dropped` | a `drop_oldest` call dropped the oldest of its conversation: the numbers of the drop, never what was dropped ([When the conversation fills the model's window](#when-the-conversation-fills-the-models-window)) |
| `error` | `code`, `message` (whole, as the provider or the tool gave it), as for a typed turn; `context_full` when the model's context is full |
| `realtime.session.ended` | `reason`, as the harness gives it for a live call: `hangup` (the device, the end route or Stop), `budget` (its time), `device_lost`, `provider_closed`, `error`, `context_full` (the model's context was full and nothing more of it may be dropped), or `provider_lost` (the harness no longer holds it: 404, or 410 `session_expired`). With no call live, the reason the task's last call was ended for: `ended`, `hangup`, `max_minutes`, `max_cost_usd`, `device_lost`, `context_full`, `deleted`, … or `no_call` |

`sequence_number` counts the stream's events from 0, and is the same for every reader of a call.
The transcription of what the caller said often arrives after the model has begun answering it,
which is what `response_id` on `realtime.input_transcript.done` is for: the words go before that
turn's answer.

A client that opens the task mid-call opens this stream first and then reads the turns: a turn in
both has the same id, and the client keeps one.

### What is kept: `GET /v1/sessions/{session_id}/turns`

Each spoken exchange is a turn of the task, written **as it completes**, not at the hang-up. Its
`user` is what the caller said, its `assistant` what the model said aloud, `tools` the tools it
called (the same fields a typed turn uses), each with what it answered as `output`: whole,
with credentials taken out, as a typed turn keeps a memory tool's answer (a typed turn keeps
no other tool's; a share link shows none), `model` the realtime model the call asked for and
`served_model` the model the harness reported for the turn, or `null` with a
`served_model_reason` (`not_reported` or `unconfirmed`; see
[harness-verification.md](harness-verification.md)), `status` `completed`, `cancelled` (cut off
by the caller or by the hang-up) or `failed`, and `realtime: true`.
Words the caller said that were transcribed after the turn was written are added
to it when they arrive. A reload mid-call shows the conversation so far, and after the hang-up the
task reads like any other. Each turn is also a response: `GET /v1/responses/{id}`.

### Ending a call

- `POST /v1/realtime/sessions/{session_id}/end` (the call's own id works too) hangs up: the
  harness closes the device's connection, the call is metered by the tokens its turns reported,
  and its last turns are kept. Asked again, it answers the same figures.
- **Stop** on the task (`POST /v1/sessions/{session_id}/cancel`) does the same.
- The device hanging up or going away, the call's `max_minutes`, its `max_cost_usd`, the
  provider closing and a full context (`context_full`, on `end_call`) all end it in the harness,
  and the gateway ends it the moment the harness says so.
- Deleting the task hangs the call up and meters it; nothing it said is kept.

Billing is by the tokens each turn reported (`media.usd`), with the clock only where the harness's
record cannot be read; the sweep ends a call nobody ended at its limit. The plug tools a call runs
go through the plugs server with the same consent as a typed turn's.

### A typed turn and a call share a task

A typed turn on a task is refused while a call is live on it (409 `session_busy`), and a call
while a typed turn runs. After a call, the next typed turn is given what was said in the calls
since the last typed turn, so the model answers from the whole conversation; a call after typed
turns starts from them.

### What a call is billed

A call is billed by the tokens its turns used, at the provider's list price for its model, and by
the clock only where the harness could not say what it used:

| Model | Per million tokens: text in, audio in, cached in, text out, audio out | Clock rate | Read on |
|---|---|---|---|
| `gpt-realtime-2.1` | $4.00, $32.00, $0.40, $24.00, $64.00 | $0.10 a minute (`HR_REALTIME_USD_PER_MIN`) | OpenAI's pricing, 2026-11-27 |
| `gemini-3.8-live` | $0.75, $3.00, none listed (billed as text), $4.50 (thinking included), $12.00 | $0.023 a minute: Google's $0.005 audio in and $0.018 audio out | [Gemini API pricing](https://aistudio.google.com/docs/pricing), 2026-11-30 |

On Gemini each turn's input is the whole conversation the model re-read for it, and Google bills
it each turn, so a long call's turns cost more than its first. The clock rate is also where a
`max_cost_usd` first sets the call's limit; the call's tokens hang it up when they reach the cap.

### GPT-Live: a voice that hands its thinking to a brain model

`gpt-live-1.2` is a voice model that only speaks and listens. What the caller asks is worked out
by a second model, the setup's **brain model**, which holds the call's tools. The Realtime Harness
runs both halves of the call; the gateway gives it two connections, each good for that one call
and nothing else:

- **The brain's**: this gateway's model route (`/v1/llm/responses`) with a credential made for the
  call. It opens `POST /v1/llm/responses` only, for the call's one brain model, with function
  tools only, and only while the call is open: it stops working at hang-up and at the call's
  limit. Where the model runs, and its name there, are the gateway's to say, never the request's,
  and a request with a field the harness does not send is refused. Every other use answers the same 401. The harness is handed it when the call is created;
  no answer, record or log line holds it.
- **The voice's**: a WebSocket on this gateway, `/v1/realtime/live`, with a token for one
  connection. The harness this image starts beside the gateway (`rth serve`) reaches it on the
  container's own loopback, `ws://127.0.0.1:<gateway port>/v1/realtime/live` (from
  `HARNESS_GATEWAY_URL`); a harness anywhere else reaches it at your public address,
  `wss://<your address>/v1/realtime/live`. The route takes a connection on either. A harness takes
  a `ws://` voice connection on a loopback address from Realtime Harness 0.4.4. The gateway opens the provider's socket on your own Azure OpenAI
  connection and passes every frame both ways as it came, after reading it: the first frame must
  start a session on your GPT-Live deployment, and no frame may name another model or hand the
  session's thinking to the provider. A frame that tries is not sent on, and the socket closes
  with 4401 "This connection's session is set by the server." A call may hold up to three of these
  connections at once: the harness opens a new voice each time the caller cuts in, before it
  closes the old one.

```
device ══ audio ══▶ Realtime Harness ══ ws(s) /v1/realtime/live ═▶ gateway ══▶ GPT-Live (your deployment)
                    Realtime Harness ── POST /v1/llm/responses ─▶ gateway ──▶ the brain model (your deployment or connection)
```

**What it needs.** An Azure OpenAI connection with a deployment of `gpt-live-1.2`, and one of the brain
models below on a connection you have. Nothing else has to be set. A deployment with another name than its model's
is said on the connection's model row under **Integrations**. For the rest there are settings:

| Variable | |
|---|---|
| `HR_REALTIME_LIVE_DEPLOYMENT` | Your deployment of `gpt-live-1.2`, where the connection has no row for the model. Default: `gpt-live-1.2`. |
| `HR_REALTIME_VERTEX_PROJECT`, `HR_REALTIME_VERTEX_LOCATION` | The Google Cloud project and location that Gemini Live calls run in (`eu`, `us` or a region). Unset, they run on the Google AI Studio connection. |
| `HR_REALTIME_LIVE_INTEGRATION` | The Azure OpenAI connection, by name, that deployment is on. Default: the one calls are placed on (`HR_REALTIME_INTEGRATION`). |
| `HR_REALTIME_BRAIN_DEPLOYMENTS` | Only these brain models on your Azure OpenAI connection, each to its deployment: `gpt-6.1-sol=my-sol-deployment,gpt-6.1-terra=my-terra`. Unset, the ones in the table below. |
| `HR_REALTIME_BRAIN_INTEGRATION` | The Azure OpenAI connection, by name, the brains run on. Default: the GPT-Live one. |
| `HR_REALTIME_LIVE_USD_PER_MIN` | The voice's rate, `0.05` a minute. |
| `HARNESS_PUBLIC_BASE_URL` | Only for a harness you run yourself (`HR_REALTIME_HARNESS_URL` set to an address off this machine): it must be `https://`, since such a harness takes the voice connection over `wss://` only, and a proxy in front of the gateway must pass WebSocket upgrades on `/v1/realtime/live`. Such an instance with no https address places no GPT-Live call (503). The harness the image starts needs none of this: it connects on loopback. |

`GET /v1/models` lists `gpt-live-1.2` on the realtime base with `brains`, the brain models it takes here; it is
`available` where a connection serves it and a brain is offered. Each brain says the `provider` of the connection it
runs on. A voice model with no connection for it says the kind that would serve it in `needs`.

**Which brain models.** A brain runs on a model connection you already have. The gateway offers a model as a brain only on a kind of connection it
was tested on in real calls: it ran a tool, answered from the result, and reported what it used.

| Connection | Brain models |
|---|---|
| Azure OpenAI | `gpt-6.1-sol`, `gpt-6-luna` |
| Vercel AI Gateway | `claude-opus-5.5`, `claude-sonnet-5.5`, `claude-haiku-5.5`, `grok-4.7` |

Turning a model off under Integrations takes it out of this list as well. A brain model that stops
reporting what it uses ends the call: the voice says why first, and the call's end reason is `error`.

**The setup.** A realtime setup on `gpt-live-1.2` names its brain model in `brain_model`
(`POST /v1/harnesses` or `PUT /v1/harnesses/{id}`): one of the `brains` `GET /v1/models` lists. A setup read
says it as `brainModel`. Left out of a write, the stored one stays; `null` or `""` removes it.
A setup on another base answers **422** `invalid_input`, and a brain this instance does not offer
**422** `model_unavailable` (`param: "brain_model"`). The setup's `reasoning_effort`, where it is
one the brain takes, is how hard the brain thinks; without it, the harness's own (low: the caller
is waiting on the line).

**A call.** Placed as any other. A setup with no brain model answers **422**
`brain_model_required` (`param: "brain_model"`), and a brain no longer offered **422**
`model_unavailable`, both before anything is made. The answer adds `brain_model`. GPT-Live takes no
typed message: a typed turn on it answers **422** `model_unavailable`.

**A long `input`.** The brain has all of a call's `input` and all of what was said, every time. The
voice starts with less: a GPT-Live session takes at most 128 messages and 8,192 tokens of earlier
conversation. So each voice, the first and every replacement, starts with the latest of the
conversation filled to both: the newest messages, each whole, and then the latest part of the one
before them when only part of it fits. Nothing is shortened in the middle. What the voice was not
given stays with the brain, and the voice hands it any request that needs it.

**What it is billed.** Its two halves apart:

- the voice by its own count of the seconds it ran, at `HR_REALTIME_LIVE_USD_PER_MIN`, posted as
  the call's spend. Where that count falls more than a minute behind the call's own time (a
  connection that dropped stops counting), or cannot be read at the end, the clock bills it, never
  less than the call ran;
- the brain's tokens as a typed turn's are, on the brain model's own price rows: fresh input,
  output and cached input, each by the thousand. The model route bills each of the brain's
  answers as it ends, from the usage the answer carries, so nothing of the brain waits on the
  call's end or on the harness's record of it. An answer cut off before its usage arrives (the
  caller cut in while it was being written) is billed only where the answer was already complete.

The end answer adds `voice_usd` and `brain_model`. A `max_cost_usd` holds the voice: the clock
sets the call's limit from it, and the call is hung up once its voice reaches it. The brain's
tokens do not count toward it: they are priced by your price list in credits, not in dollars.

**How often a call is given a connection.** Every relayed call asks the gateway for a credential
per connection: at most 2, and 4 more for each minute it has started, in bursts of 2 that refill
one every 2 seconds. An ask that comes sooner than the burst allows waits for the next, at most
2 seconds, and is then given: a call is never refused for its pace, since a connection that
dropped and is refused its replacement ends the call. Past the count, the ask answers **429**.
A GPT-Live call may also hold at most three voice connections open at once; a fourth is refused
with **429** before it opens anything, and its token stays unused.

## Verification

The unit and registration tests need no provider key:

```sh
python -m pytest runner/tests/test_realtime_backend.py runner/tests/test_realtime_route.py
python -m pytest runner/tests/test_realtime_skills.py
python -m pytest gateway/tests/test_realtime_catalog.py gateway/tests/test_instruction_file_label.py
python -m pytest gateway/tests/test_realtime_plane.py gateway/tests/test_realtime_harness.py gateway/tests/test_realtime_routes.py
python -m pytest gateway/tests/test_call_skills.py gateway/tests/test_call_shell.py
python -m pytest gateway/tests/test_realtime_gemini.py runner/tests/test_realtime_gemini_route.py
python -m pytest gateway/tests/test_gpt_live.py
python -m pytest runner/tests/test_realtime_shell.py
```

`runner/tests/test_realtime_shell.py` is `run_command`: how a command is run, timed, read and
paced, the runner's word and its `/exec` route, the command's environment variables, and a
call's command run with the setup's environment (a module and a program of the environment found,
with no credential and, on Linux, no network). Its network tests (no
connection out or to loopback, no DNS, `curl` and `getent` failing, `io_uring` and `ptrace` refused)
need Linux's seccomp and run in CI; elsewhere they skip, the filter's program is checked by
evaluating it, and the launcher's refusal to run unfiltered is checked.

The last four are the calls: the routes, the event stream, the turns kept as they complete and
the end, on a stand-in harness and provider, and a call's skills.

The driver's tests run in an environment that has the Realtime Harness installed (they skip
anywhere else), against a scripted provider on the OpenAI realtime wire:

```sh
/data/agent-tools/realtime-venv/bin/python -m pip install pytest
/data/agent-tools/realtime-venv/bin/python -m pytest runner/tests/test_realtime_driver.py
```

These tests check the event stream, that the key never reaches the turn, the one-request
relay route, session replay, the session file read as a claim, tool policy, skills, `run_command`
(its files in the workspace, a script skill run with it, the note without it, and on Linux the
driver's environment closed to a command),
unavailable servers, the step budget, a response the provider ends incomplete, a refused mint, a
turn that reaches its time, one stopped by SIGTERM and one killed after a tool call.
`runner/tests/test_realtime_gemini_driver.py` runs a typed turn on a scripted Gemini Live provider,
on the Realtime Harness the lock pins (it skips on one older than 0.2.0).

None of them establishes a live provider column. The Realtime Harness's own realtime checks ran
live on Azure OpenAI and on Gemini Live (its README); this instance's own column has not run for
either (docs/support-matrix-notes.md, "Realtime: Gemini Live").
