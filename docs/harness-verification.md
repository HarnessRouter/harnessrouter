# Verifying a harness

A harness that answers is not a harness that works. It has to run on the connection you chose, on
the model you asked for, keep a conversation across a model switch and a sandbox recycle, and show
the reader what it actually produced. This page says what a harness must prove, how each claim is
measured, and where the rule lives in code, so a change can be checked rather than believed.

The tool is [`scripts/support-matrix`](../scripts/support-matrix/README.md); that README says how to
run it. This page is about what it decides and why.

## What is measured

For every harness and every model its menu offers, one session runs five scenarios:

| Scenario | What it proves |
|---|---|
| First turn | the harness starts, on the model asked for, and answers |
| Follow-up | the session continues rather than starting again |
| Switch | a mid-session change of model runs on the new one and keeps the thread, then switches back |
| Artifact | a file the task must produce exists in the turn record and is shown to the reader |
| Recycle | the sandbox is let go on purpose, then a follow-up still recalls the first message |

One base is not a coding agent. `systemone` runs a decision loop over a typed action space rather
than a CLI over a workspace, so the artifact scenario's prompt does not apply to it; it is verified by
its own loop (its package's tests, its UHP conformance and its benchmark) and by the first-turn,
follow-up, switch and recycle scenarios here. See docs/support-matrix-notes.md, "systemone".

## The rules that decide a row

A scenario that "completed" is not a pass on its own. Four rules turn a run into a verdict, and each
is enforced in code rather than by eye.

**1. It ran where you said.** A turn served by a connection other than the one under test is a
finding, never a pass. Set `EXPECT_CONNECTION` for the run; every turn record's own connection stamp
is compared against it, so a pair served by two connections is visible.
Enforced in `scripts/support-matrix/run.mjs` and reported by `render.py`.

**2. It ran what you asked.** A served model other than the id asked for is a substitution and a
finding. The one exception is a provider's own name for the same model: an aggregator's vendor
prefix (`anthropic/claude-fable-5`) or a provider's dated or versioned suffix
(`claude-haiku-4-5-20251001`) is the same model, noted in the row and counted. A different family,
number or tier under any prefix (`google/gemini-3-flash-preview` for `gemini-3.8-flash`,
`gemini-2.5-flash-lite` for `gemini-2.5-flash`) is another model, and stays a finding.
Enforced in `scripts/support-matrix/samemodel.py`, pinned by `test_samemodel.py`.

Where the served model comes from is the CLI's choice, and some report none: goose reports one only
on a provider format it never uses, and cline and qwen report none either. That used to make this
rule unenforceable for those three — half the bar, on three harnesses. It no longer is. Every turn
on those backends rides the loopback relay and the provider's own answer names `model`, so the
relay reads it off the bytes as they pass and the runner stamps it on a result the CLI left
unlabelled (`_served_model_in` and `_relay_served_model` in `runner/server.py`, pinned by
`runner/tests/test_relay_served_model.py`); a CLI that reports its own keeps it. So the question to
ask of a new harness is not "does this CLI report a served model" but "does it ride the relay" — if
it does, rule 2 applies whether the CLI cooperates or not.

The served model id is kept as the provider reported it. The gateway adds the vendor prefix only where it is
missing and the vendor is known: a bare id gets one when the vendor tables name that exact model, or that model
plus a version suffix (`-20251001`, `-001`, `-v2`), under exactly one vendor (`gemini-3.8-flash` becomes
`google/gemini-3.8-flash`, `claude-haiku-4-5-20251001` becomes `anthropic/claude-haiku-4-5-20251001`). An id that
already has a vendor is never prefixed again, a dated or versioned suffix is never rewritten, and an id the tables
do not know, or know under two vendors (grok under `x-ai` and `spacexai`), stays as reported: a prefix is never
guessed. `model` (the model asked for, UHP's own field) is unchanged.

A turn that ran more than one model reports them joined by a comma (the runner's Gemini CLI and Pi result handling),
so `served_model` can hold several ids. Each is qualified on its own, in the order reported, and joined again:
`openai/gpt-5.4,gpt-5.4-mini` becomes `openai/gpt-5.4,openai/gpt-5.4-mini`, `gemini-3.8-flash,gemini-3.8-flash-lite`
gets a prefix on the id the tables know and none on the one they do not. Ids that already carry a vendor, unknown ids
and version suffixes are left exactly as reported. A client that wants one id splits on the comma.

When neither source names the model, `served_model` is `null` and `served_model_reason` says why. The field is a
model id or nothing: never the model the turn asked for (that would claim it ran), and never a placeholder string
such as `"unknown"`, which a client that prints or routes on the field would take for an id.
`served_model_reason` is `null` while the turn runs and whenever a model is named, then one of:

- `no_model_call`: we know no call was made. The turn is known to have ended before it was dispatched to a harness
  (a failure or a cancel at the start), and the earlier turns a task imports.
- `not_reported`: we know a call was made, and neither the CLI nor the relay identified the model. The turn has a
  usage count or something a model produced (a message, reasoning or a function call; a tool's own output is not
  that).
- `unconfirmed`: the turn was dispatched, then failed or was cancelled with no usage and no output, so nothing
  shows whether a provider was reached.

A realtime call's turns follow the same rule: the call's own model is what it asked for, so a turn the harness
named no model for is `not_reported` or `unconfirmed`, never that model. Pinned by `gateway/tests/test_served_model_reason.py` and
`gateway/tests/test_served_model_format.py`.

**3. What the reader sees is what was stored.** The artifact row requires the rendered file cards to
BE the turn's stored files: same names, same count. Asking only whether some card carried the
expected name let a file rendered twice pass as a produced artifact for months.
Enforced in `scripts/support-matrix/run.mjs`.

**4. The catalog does not promise what the harness cannot do.** A model a provider serves only on
the Responses API is not offered on a harness that speaks chat/completions, because listing it there
is a picker row that fails on send.
Enforced by `gateway/tests/test_catalog_chat_only_backends.py`.

## The custom-harness dimension

The five scenarios measure routing. They say nothing about the configuration a person actually
builds, which is where this product's own promise lives: your own skill, carrying your own script,
and control over the tools the runtime brought with it. A harness that answers on every model and
ignores the skill you wrote is not working.

[`scripts/support-matrix/custom-harness.mjs`](../scripts/support-matrix/custom-harness.mjs) creates
a harness per base, carrying a skill bundle whose `SKILL.md` tells the agent to run a script that
ships beside it, and with one inherited tool switched off. It runs one turn, then deletes the
harness. One turn per base, not per model: this measures what the harness carries, not where the
turn routed.

A row passes only if all five hold, each read from what the server stored:

| Claim | How it is proven |
|---|---|
| The skill was stored on the harness | it comes back on a read of the harness |
| The tool policy was stored | the disabled tool comes back too |
| The bundle reached the agent | the answer carries a token that exists ONLY inside the script |
| The script actually ran | the file the script writes is among the turn's produced files |
| The tool policy took effect | no disabled tool appears among the turn's tool calls. The tool it disables is THAT BASE'S OWN, from `custom-harness.mjs`'s `DISABLED_TOOL` table: a tool id matching nothing in a runtime is dropped on the way through and disables nothing, so a single fixed id made this claim vacuously true on eleven of the twenty bases. A base with no tool the task can spare (aider, whose catalog is one Shell) says the policy is not testable there rather than passing |
| The MCP server was stored, and called | it comes back on a read, and a second turn's tool calls name it. A call is named by its tool name, except omp, which dispatches MCP as a `write` to `xd://mcp__<server>_<tool>`: there the call's arguments name it |

The token is generated per run and never appears in `SKILL.md` or the prompt, so an answer carrying
it came from the bundle rather than from the model's imagination, and the written file separates a
script that ran from one that was merely read.

A harness's other kind of tool is an MCP server, and the same harness declares one. A self-contained
instance hosts only the database and media servers, one needing a database and the other costing
real money per call, so this half points at a public MCP server that needs no key and no account,
and a second turn in the same session must call it.

It is judged on the CALL, not on the answer: a public server's prose is not ours to pin, but a tool
call is a fact in the turn record. Backends name those calls differently, some recording the server
and tool (`deepwiki.read_wiki_structure`) and some only that an MCP tool was used (`mcp`), and since
the harness declares exactly one server either shape identifies it.

The third party is a dependency, so it is treated as one. The server is probed once before the run;
if it is unreachable the MCP half is skipped and the row says so, because a public service being
down is not evidence about this product. `MCP_URL=off` skips it outright, for an instance with no
egress, and any other URL overrides the default.

## The family tour

One conversation, one deliverable, every model family in turn. The first turn builds a small
deliverable (a one-page `.pptx`); each following turn switches the composer's model to the next
family (OpenAI, Anthropic, Google, xAI, Meta, DeepSeek, Moonshot, Qwen, Zhipu, Mistral, StepFun,
Tencent, NVIDIA, one model each) and asks for one more change to the same deck. A turn passes when
it completes and the deck is produced again; the tour passes when every family the instance
serves passes. Nothing about the harness is allowed to depend on which model answered the turn
before: the session file, the resume, the verdict on how the turn ended.

It exists because the matrix's five scenarios did not catch what a person found in five turns
on 2026-09-27: a CheetahClaws turn on muse-spark-1.1 that answered in full was reported as a
failure, because the model's smaller context made the CLI compact its history mid-turn and the
driver judged the turn by a position in that history. Every base runs the tour before its column
is published, and a base that changes how it reads its own history runs it again.

`scripts/support-matrix/family-tour.mjs` drives it through the console (`HARNESS=<base>`; `SID=`
continues an existing conversation, which is how a person's own failing session is retested) and
writes one record per family: model, served model, status, seconds, the files the turn produced,
and the failure text when there is one. The notes name the instance, the connections and the
result per family.

## The order a harness is tested in

A new harness is measured in THIS ORDER, one harness at a time, and each step runs only after the
one before it is green. The order is not taste: each step costs more than the last and each one
depends on what the last proved, so a failure found early is a failure not paid for five times.

1. **The support matrix on the first provider** (`run.mjs`): five scenarios per model. This is the
   step that proves the base can be driven at all — the connection, the model, the session, the
   files, the checkpoint. Nothing else is worth running until it passes.
2. **The custom-harness dimension** (`custom-harness.mjs`): the harness a PERSON configures — their
   own skill carrying their own script, their own MCP server, and a tool switched off. One turn per
   base. A base that routes perfectly and ignores the skill someone wrote is not working.
3. **The plugin matrix** (`plugins/run-matrix.py`): the same promise through an Agent Plugins
   package — a skill, a stdio MCP server, a stdio tool taking free-form rows, and the SSE and
   streamable-HTTP transports.
4. **The family tour** (`family-tour.mjs`): one conversation carried across every model family in
   turn, on one deliverable. This is where a session that cannot survive a family change shows up.
5. **The support matrix again on a SECOND provider**, from a fresh connection of that provider and
   nothing else (see "One provider at a time" below). A column is one connection's measurement; a
   second provider is what separates "this base works" from "this base works on that key".

6. **One pass through the console BY HAND**, in a browser, after the five scripted steps are green:
   create a harness, read the model menu, run a task, read the answer, switch a tool off, save, and
   run a task that needs it. Every step above is judged by a script against a token, a file or a
   tool name — true things, and blind to everything a person actually sees. The pass is quick (five
   minutes) and it is the only step where the question is "would someone paying for this be happy
   with what they got?" On the base this step was added for it found two things in one sitting that
   all five scripted steps had passed over: every answer came back in Chinese whatever language the
   task was written in (the package's own `preferred_language: zh`, which no token-matching judge
   can see), and the tools panel's own flow — toggle, then Save — had to be walked to confirm that
   what the console shows a person and what the server stores are the same thing. Write down what
   the console shows for a switched-off tool: that sentence is what a customer will quote back.
7. **A pass over the PULL REQUEST itself**, before the work is called done. Read the whole
   `git diff main...HEAD` — not the files you remember editing, the diff — and check four things.
   **Secrets and local identifiers**: grep the ADDED lines for key shapes (`sk-`, `AIza`, `ghp_`,
   bearer literals) and for traces of the machine the column ran on — the operator's username and
   email, `/Users/...` paths, scratchpad directories, rig-only hostnames and ports, the name of the
   file the keys live in. **Debug leftovers**: stray prints, `pdb`, TODO/FIXME, commented-out code,
   conflict markers, trailing whitespace — checking against a sibling driver first, because a
   driver that reports its own failure on stderr is doing its job. **Unrelated changes**: every
   changed file justified by this harness, every edit to a shared file (the dated catalog tests, a
   dimension's base list, the README's count) the minimum that passes, and nothing added to a list
   that already held it on main. **Comments and docs the later steps made stale**: a note written
   while step 1 was running can be false by step 3 — the comment beside a base in the plugin matrix
   saying only its stdio column had been measured, written before the run that measured all five,
   is the shape of this. Re-read every comment and every note the branch adds against what the
   steps actually produced, and re-verify the concrete numbers: the README's base count against
   `_BASE_CATALOG`, the console's version label against the installer's pin, the logo's real pixel
   size against what NOTICE claims.

   This step costs ten minutes and catches what no suite can: a suite passes happily on a stale
   comment, and the pull request is the only artifact a maintainer actually reads.

The other columns — browser, thinking, environments — are run when a base claims those surfaces.
Every step's findings go to `docs/support-matrix-notes.md` under that base, including the steps that
were NOT run, by name. A harness with step 1 green and nothing else is reported as exactly that.

**Stop on the first failure, and on anything that hangs past five minutes.** A step is not left
running past a failed row to "see how many pass": the run is paused there, the failure is debugged
to its cause, the cause is FIXED, and the step is then continued or re-run on the fixed build. The
same applies to silence — a scenario still running after five minutes is treated as a failure and
opened up rather than waited out, because a hang is a finding too (a turn that never answers, a
route that never returns, a session the pool has lost).

Two things that discipline is for. A column run to the end past a failure spends real money proving
the same break fifty times, and its rows cannot be read afterwards: the first failure often changes
what the later rows mean. And a fix applied without re-running the rows that preceded it leaves a
column assembled from two different builds — which is how a table ends up describing software
nobody shipped. When a fix lands mid-column, the pairs already recorded are re-run on the fixed
build unless the fix provably cannot touch them, and the write-up says which rows were measured on
which build.

Measured, this batch: vibe's first column failed on its first turn (a connection from the
environment had no endpoint), and that one row was worth more than the other fifty-five would have
been — the cause was in the gateway, on the documented scripted-deploy path, and it would have
failed every base. The second finding came the same way: two pairs PASSED all five scenarios while
running a model nobody asked for, and the four pairs touched by the fix were re-run on the fixed
build rather than kept.

## Rules for the run itself

- **One provider at a time, and isolation means deletion.** A column measures what a provider can
  actually drive, so the org holds that provider's integration and nothing else while it runs. A
  model map pointed at an integration is not isolation: another integration can still serve the turn.
- **A run owns the instance.** Do not deploy the console or a new image while a column is running.
  The live-turn check passes in the gap between a worker's turns, so "no turns running" is not
  "nothing is running", and a deploy in that gap kills a worker's session and costs the column.
- **Never inherit a verified list from another instance.** Each instance reaches providers by its own
  path and its own keys.
- **Retest a bare `incomplete` before excluding a model**, and record the reproduced provider error
  text on a row that fails.
- **A finding is never counted as a pass.** The tables report findings separately and leave those
  pairs out of the scenario counts.

## Adding a harness

A new harness is registered in the places below, and is not finished until it has a measured
column. Most of them fail SILENTLY when missed — the harness still builds, still answers, and loses
one capability without saying so.

Seven do not, and it is worth knowing which, because they are the cheapest ones to get right: the
console's backend union type fails the TYPE-CHECK (the only one a compiler will find for you), and
six fail in the TEST SUITE — `test_install_uid.py` on point 18, `test_console_placeholders.py` when
the console's placeholder list is not the catalog's own, `test_gpt_6_2.py` on the per-base defaults
it pins, `test_muse_wonder.py` on the count of bases offering the Meta family, and the two written
when points 19 and 20 were added, `test_guide_provider_table.py` and `test_readme_base_list.py`,
each holding its page to the source of truth it is derived from. Run the suite before reading the
rest of this list as the whole of the work: on the base added on 2026-11-18 those four were the only
registration points missed, and all four were named by a failing test rather than by a column.

The last two points are a pattern worth naming: both are PAGES, both were missing for a whole batch,
and neither broke anything. A documentation point is registered the same way a code one is — derived
from the source of truth in the list above, and held there by a test — or it is not registered at
all, because nothing will ever tell you.

**The runner** — `runner/server.py`:

1. `BACKENDS`: its providers, default model, and the normaliser that turns its output into the
   shape the gateway stores.
2. The `turn()` dispatch branch that builds its argv.
3. `_write_skills`: where a skill bundle has to land for THAT CLI's loader to find it. Prefer a
   path under `.harness/`: the workspace root is collected as produced files, so a skills folder
   written there is handed back to the user as a deliverable on every turn.
4. `_agent_doc_path`: `AGENTS.md` or `CLAUDE.md` — whichever the CLI actually reads. Getting it
   wrong writes the file and the agent never sees it, so the workspace contract never arrives.
5. `_resume_lost`: how a turn that could not continue the conversation says so, if this CLI can
   lose one. Silence here reads as a completed turn that has forgotten everything.
6. **How this CLI reports a provider failure — check, do not assume it has an error event.**
   Several narrate it as ordinary assistant text and then end the run normally: claude injects
   `API Error: …`, goose `Ran into this error: …`. Read as written, the turn completes with the
   failure as its answer, the run counts as a pass, and the next turn in that session answers from
   a history carrying the error prose. The normaliser must recognise the CLI's prefix, fail the
   turn, and keep the sentence as the reason — `_CLAUDE_ERR_RE` and `_GOOSE_ERR_RE`. Pin the
   prefix with a test, and take it from the pinned binary (`strings`), not from the docs.
   A harness can also report a failure NOWHERE. openhands' agent-server publishes an error event
   only for an exception that is not a `ConversationRunError`, on the assumption that the run
   already emitted its own — and an exception raised out of the run's error handling is exactly
   the case where nobody did: the status flips to error and the wire carries no reason at all.
   Where a backend writes a log, read its tail as the fallback, and take the EXCEPTION lines out
   of it rather than the last lines — a turn that dies in seconds and is then retried to
   exhaustion ends with `SIGTERM … Shutting down`, and putting that in the record is worse than
   silence, because it reads like a reason.
   A successful turn can also lose a configured MCP server. Goose 1.50.0 logs `Failed to start
   extension 'name' ..., continuing without it` on stderr, then emits a successful stream-json
   result. The runner must preserve this as `system/mcp_unavailable` so the gateway can tell the
   user which tools were absent. Do not copy the extension's raw stderr into that event; it may
   contain credentials.
7. `CHECKPOINT_EXCLUDE` and `_git_ensure`'s ignore list: any file the CLI writes that can hold a
   credential.

**The gateway** — `gateway/app.py`:

8. `_MODEL_CATALOG`: the ids it offers, honestly (see rule 4).
9. `_BASE_CATALOG`: label, system prompt, the tool list **in the CLI's own tool names**, and
   `tool_enforcement` — `hard` only where the runtime really can withhold a tool, per UHP §4.3,
   which forbids both overstating and understating it. A tool id that matches nothing is dropped
   on the way through and disables nothing while the console reports it as off.
10. `_INTEGRATION_WIRING`: which provider types can drive it.
11. `_CUSTOM_FORMAT_BACKENDS`: which custom endpoint formats it can actually speak.

`_HID_PREFIX_RE`, `_backend_of_builtin` and `_backend_of_harness` are DERIVED from `_BASE_CATALOG`
and need no edit — they were hand-written lists once, and each silently missed a base.

**The console** — and note only the first of these is caught by the type-check:

12. `ui/src/lib/harness.ts`: the `backend` union type, and `OOB`, the built-in harness the console
    lists with its mark and models.
13. `ui/src/components/HarnessLogo.tsx`: its brand mark, if there is one. A mapping to a file that
    does not exist renders a broken image — worse than the generic glyph it falls back to.
14. `ui/src/lib/harness.ts`'s `instructionFileLabel` (which `HarnessSettings.tsx` calls): the
    instruction-file label, which must agree with `_agent_doc_path` or the settings page names a
    file the runner does not write. It had drifted — qwen and gemini were labelled `AGENTS.md`
    while the runner wrote `QWEN.md` and `GEMINI.md` — so it is now one map held to the runner's
    function by `gateway/tests/test_instruction_file_label.py`.

**Install and measurement:**

15. `docker/entrypoint.sh`: `HR_BACKENDS`, `backend_bin`, an installer, and its call in
    `install_backends` — the CLI installed on first start, under its own licence, pinned exactly
    and VERIFIED. A pinned tag is not verification: a tag can be moved and a release asset
    re-uploaded. Where upstream publishes checksums, fetch and compare them (`install_omp`); where
    it does not, compute the digests yourself and pin them beside the version (`install_goose`).
    An override that skips the check must say so in the log rather than skip it quietly.
16. `scripts/support-matrix/custom-harness.mjs`, `BASES`: otherwise the custom-harness dimension
    never measures this harness at all.
17. `docs/support-matrix.md`, a column per provider, produced by the suite, with its notes in
    `docs/support-matrix-notes.md`.
18. `docker/entrypoint.sh`'s `INSTALL_UID_ORDER`: one install uid per base, and
    `install_as_uid` REFUSES a base that is not in the list, so a base missing from it cannot
    install at all. A uid is the base's PLACE in that list, so a new name goes on the END — an
    insertion renumbers every base after it on a volume that already holds them, and a base that is
    taken out leaves `-` in its place.
    `gateway/tests/test_install_uid.py` is what catches the omission, which is how this point was
    found: it was missing from this list while the list claimed to be complete.
19. `docs/self-hosting-guide.md`'s "Connection `provider`" table: the row for every provider type
    that can drive the base, in the operator's own vocabulary. Nothing fails when a base is missing
    from it — which is why it was missing for a whole batch: an operator reading that table to
    decide which key to buy is told the base cannot be driven at all. The wiring in point 10 is the
    source of truth, so the row list is derived from it, and `custom` carries the format the base
    speaks (point 11).
20. `README.md`'s "N harness bases today" sentence: the base's label among the names, and the count
    kept with them. Nothing fails when it is missing — the base installs, the console offers it, and
    the first page anyone reads says the product does not have it. Being opt-in is not a reason to
    leave it out: one opt-in base was added to this sentence in the pull request that added it
    (#588), while the base added on 2026-11-18 was not, which is how this point was found — on the
    day its own pull request was opened. `_BASE_CATALOG` (point 9) is the source of truth, and
    `gateway/tests/test_readme_base_list.py` holds the sentence to it in both directions.

Its models must be honest: every id the picker offers must run as itself, and a turn that ran on a
different model fails rather than quietly succeeding.

### Remote runtimes

A remote runtime is a harness whose agent loop runs somewhere this runner does not spawn it: a
hosted session reached over an API, with the turn process here an HTTP client to it. Qoder Cloud
Agent (`qoder`, `runner/qoder_driver.py`) is the first. The registry entry declares it —
`BACKENDS[...]["remote"] = True` — and that flag is what the runner keys the differences below on,
so the second one follows the same shape instead of rediscovering it. The per-turn contract does
not change: one process per turn, `__hr_init`, one `{"m","p"}` line per event, `__hr_result`, and
`server.py` unaware of the wire. What changes is that three things every local backend gets for
free have to be built, and several of the registration points above have no object.

**Not applicable, and the base says so rather than skipping it:**

- *15, the installer.* There is no binary of the runtime to install; what is installed is the
  CLIENT the driver speaks it with. qoder's driver runs on Qoder's own Python SDK (`qca-sdk`),
  which `docker/entrypoint.sh` installs into a venv of its own (`install_qoder`), pinned and
  verified the way cheetahclaws' wheel is (the wheel's sha256 beside the version, an import check
  of every method the driver calls), with `backend_bin` the venv's interpreter. The catalog
  entry's notes say the runtime is remote.
- *3 and 4, `_write_skills` and `_agent_doc_path` as places a loader looks.* Nothing on this box
  loads anything. Skills are staged under `.harness/skills/` for the DRIVER to publish (qoder:
  as Skill resources bound on the session's Agent, reused by content hash); the harness's
  instructions travel in the job and become the remote Agent's system prompt
  (`_write_agent_doc` writes nothing, the systemone precedent).
- *A plugin's stdio MCP servers.* They are processes on this box; a remote runtime cannot dial
  them. The driver reports each one as `system/mcp_unavailable` and the base lists no tool for
  them. URL servers are configured on the remote Agent, and their bearer travels to the vendor
  (qoder: a Vault credential, created per session and deleted with it); the base's description
  says so, because the harness owner's token then lives at the vendor.
- *Environments* (`runner/environments.py`). The layer is mounted read-only in THIS sandbox; the
  remote session sees only what the driver uploads. A turn that names one is refused before any
  process starts (`turn()`, 400), rather than run without it.
- *7, `CHECKPOINT_EXCLUDE` for credentials.* The driver writes none: it holds the relay's
  placeholder. What it does write is `.harness/<backend>/state.json`, the ids of everything it
  created remotely, and that file MUST travel in the checkpoint (continuation and deletion on
  another sandbox depend on it).

**Must be answered instead, each in the PR description and each with a test:**

- *Input files.* `_write_input_files` lands them in a workspace the runtime cannot see. The driver
  uploads what was staged and tells the model where it is mounted; what the vendor will not take
  (qoder: anything but a text-type file, 5 MB) fails the turn before anything is created, naming
  the file, and the base's description states the limit.
- *Artifacts.* Nothing under `.harness/` is a produced file (`_PRODUCED_EXCLUDE_PREFIX`). A
  delivered artifact is written to the workspace ROOT and rides the checkpoint, diff and download
  path unchanged. The driver keeps the list the stream declared and verifies every one landed with
  its declared size; one missing, expired or refused ends the turn `incomplete` naming it, even
  when the remote run reports success. **Artifact names are input**: only a plain file name is
  written — no path separator, no `..`, nothing opening a dot directory, no control characters —
  an existing file is never overwritten (the new one lands as `name (2).ext` and the record says
  so) and a symlink is never followed. `../x` and `.harness/x` are pinned refused.
- *Cancellation.* `_kill_proc_tree` is SIGSTOP then SIGKILL; neither runs a handler, and a killed
  client leaves the remote turn running and billing. For a `remote` backend `_stop_proc` sends
  SIGTERM first and waits `_REMOTE_STOP_GRACE_S` while the reader loop keeps draining stdout, so
  the driver's own line — "cancel accepted", or "cancel failed, session <id> may still be running"
  — reaches the record before the kill. The same path serves the wall-clock cap. A driver that
  dies without its result ends the turn with "the session may still be running" (`_qoder_eof`).
- *Continuation.* `_SESSION_PRESENT` has no probe for it: the driver itself asks the vendor
  whether the session the caller named is there and takes a message, emits `resume_lost` when it
  is not, and starts a new one. A session still running an earlier turn is a conflict and fails
  the turn; it is never retried blindly. `hard` has to hold across turns too: a session that
  pins its Agent's configuration at creation gets its tools replaced before every message
  (qoder: `POST /sessions/{id}` with `agent.tools`), pinned by a test that disables a tool
  between two turns.
- *Recovery.* The runner replays nothing. A dropped stream is the driver's to resume from its
  last event id inside the turn; the message is NEVER sent twice — when its acknowledgement is
  lost the session's history decides whether it arrived. A stream that ends without a terminal
  event asks the session's status before deciding.
- *Served model, usage, charge.* Rule 2 and the token columns read what the relay saw; on a
  pass-through route the relay sees nothing it may use, and the vendor reports what it reports.
  qoder's public API exposes neither token counts nor the model that served, so its rows read
  "served model unreported", the token cells are empty, and the result carries no `usage` and no
  `model`. What it does expose goes on the result as `charge: {amount, unit, basis}` — a shape
  that names no vendor, so the next runtime uses the same field — never folded into the token
  columns, and with `basis: "snapshot"` when the figure can lag the turn (qoder's sandbox charges
  settle after idle). A vendor figure that is the session's running total, as qoder's is, is
  charged per turn as what the turn added to it, with the total beside it (`session_total`);
  charging the total as it stands bills every earlier turn again. Every `stop_reason` other than the vendor's normal end is `incomplete` with
  the raw reason, and a typed error event with no retry left is `failed` with the vendor's
  sentence.
- *Deletion.* Since 0.32.0 a delete removes data for real, and for this backend the conversation,
  the input files, the artifacts and every Agent, Skill, Vault and Environment the driver created
  live at the vendor. `DELETE /workspace` takes the connection in its body (`WorkspaceDelete`) and
  runs the driver in purge mode before removing the folder (`_remote_purge`); each remote delete
  that fails is reported with its id in the answer and the log, never swallowed. The lifecycle is
  one of everything per session — created on the first turn, updated when the harness changed,
  deleted with the session — so nothing outlives it and the per-turn runner keeps no state at
  harness level.
- *The relay is still the credential boundary.* The vendor's API is HTTPS with a bearer, which is
  exactly what the loopback relay fronts: the base is registered as a PASS-THROUGH route
  (`_qoder_relay_route`, `_HermesRelayHandler._passthrough`) — no body rewrite, no retry ladder,
  and NONE of the taps, because a session object through the model-call taps would record the
  CONFIGURED model as the served one and the matrix would score a check the backend cannot make.
  A stalled pass-through stream is closed, not narrated with an error event the driver would read
  as the API's own. DELETE is forwarded WITH its body: a client that sends one (Qoder's SDK sends
  `{}`) left two bytes on the keep-alive socket when the relay did not read them, and the next
  request on that connection opened with `{}DELETE`, a 501 that three purge steps "failed" on. On
  the hosted service a sandbox never holds a vendor credential, so this is not optional there. A
  vendor SDK on the route changes none of this: it takes the relay as its base URL and the
  placeholder as its token, and the SDK's own guards (retrying a POST only under an
  `Idempotency-Key`, refusing a download link that is not a web address) are the driver's for free.

## What the matrix did not see, and what changed (2026-09-30)

A customer ran twelve of their production tasks across seven bases and nine models on a 2026-09-30
image and handed back twelve defects. Every scenario of this matrix had passed on the same code.
The matrix was not wrong about what it measured; these failures lived where it did not look.

**One route.** Every column ran through one aggregator. The customer brought the vendor's own key.
On that route Claude Code reported no served model (the CLI names none on its result; the relay,
which stamps one for the aggregator route, was not in the path), so a request for an unlisted
model ran on the harness default and nothing said so. goose and OpenHands reached the vendor over
its OpenAI-compatible surface, which cannot cache a prompt, and paid 6 to 8 times the Claude Code
price per task; hermes crashed on a fresh volume's SDK. None of this exists on the aggregator route.
*Changed:* a turn with no served model is a finding, never a pass (`unlabelled`, run.mjs and
render.py); a Claude pair that read no prompt cache across its turns is a finding (`tokens`); the
three bases take a Messages endpoint natively; hermes installs the SDK its own extra pins; and a
release's matrix runs the Claude pairs on the vendor's own route as well as the aggregator's.

**Short turns.** The longest scenario ends in a few minutes. The console's proxy cut every
synchronous turn at 800 s, and the customer's parsing tasks ran 13 to 15 minutes. *Changed:* the
proxy allows the gateway's hour and logs a dropped upstream with its elapsed time; a release check
holds one synchronous turn past 800 s through the console's port (`sleep 850`, then a word).

**Working, not priced.** The scenarios asked whether a turn completed, never what it cost. A pair
that completes at 7 times the price of another is a pass here and a defect to a customer paying for
it. *Changed:* the matrix records each pair's input tokens and cache reads and prints the cache
share; `scripts/benchmark` prices the same work across pairs.

**Nothing went wrong on purpose.** No scenario drops a provider stream, asks the exec policy about
a command, exceeds a Skill's description cap or omits a field a write requires. Each of those is a
unit test now (`runner/tests/test_codex_reconnect.py`, `gateway/tests/test_model_refusal.py`); a
matrix cannot produce a provider's 502 at will, and should not pretend to.

**The fresh volume.** The release check brought a fresh volume up and asked whether it answered,
not what it installed. *Changed:* the check reads the Hermes venv's SDK versions against the pins.

The rule behind all five: a scenario proves the path it takes, and only that path. A route, a
duration, a price, a failure mode or an installer that no scenario takes is unverified, whatever
the table says.

## Beyond working: the benchmark dimension

The matrix asks whether a harness works. `scripts/benchmark` asks how well a harness × model
does the same work, on public task suites whose grading is deterministic, one task per session,
every number read from the turn record. Its rules are the matrix's rules 1 and 2 plus three of
its own (a run that reached the network or searched the machine for the task is a finding, tokens
on one convention, no judge), stated and pinned in [scripts/benchmark/README.md](../scripts/benchmark/README.md).

## Console changes

Any change to a console surface must survive narrow widths. `scripts/responsive-audit.mjs` sweeps
every surface at every width that matters and flags content wider than the box that holds it; its
header records the last run and its result.
