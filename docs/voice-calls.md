# Voice calls on a harness

> **Calls now belong to Realtime setups.** Since 2026-11-30 a call is placed only on a setup whose
> base is `realtime`, is relayed by the Realtime Harness (`HR_REALTIME_PROVIDER=harness`, now the
> default), and is a task of that setup: a new one, or one it continues. Its conversation streams
> on `GET /v1/sessions/{id}/events` while it happens and is kept turn by turn as each exchange
> completes. [docs/realtime.md, "Voice calls"](realtime.md#voice-calls) is the contract; what
> follows is the design this grew from, and where it says a call can be placed on any harness, or
> goes straight from the browser to Azure, it no longer holds.

A voice call is a spoken conversation with a harness: the caller's browser speaks to a
speech-to-speech model, and the model answers with the harness's own instructions and its plug
tools. This page is the design of record for the self-hosted server.

**Status.** The three routes are in the gateway, and calls are on unless the operator sets `HR_REALTIME=0`.
Calls have been placed through them on a live Azure resource with a Microsoft Entra sign-in, driven
by a script in typed text. A spoken call from a browser has not. The console places a call that a
Realtime Harness relays (a harness's **Call**, [below](#calling-from-the-console)); a direct call is
placed by a client written against the routes below. See
[What is verified, and what is not](#what-is-verified-and-what-is-not).

## What the gateway does, and what it does not

```
browser ── POST /v1/harnesses/{id}/realtime/sessions ──▶ gateway ── client_secrets ──▶ Azure OpenAI
browser ◀── client secret, WebRTC address ───────────── gateway
browser ══ audio and events, WebRTC ════════════════════════════════════════════════▶ Azure OpenAI
browser ── POST /v1/realtime/sessions/{sid}/tool-calls ─▶ gateway ──▶ the harness's plugs
browser ── POST /v1/realtime/sessions/{sid}/end ────────▶ gateway (the call is metered)
```

The gateway's part is three things (`gateway/realtime_plane.py`):

1. **It starts the call.** It asks the provider for a client secret that starts one call, set up
   with the harness's instructions and tools, and hands the secret to the caller once. The
   connection's own credential never leaves the gateway.
2. **It runs the call's tools.** The model asks for a tool over the call; the browser passes the
   request to the gateway, which runs it on the harness's plugs and answers.
3. **It meters the call**, as a session of the harness.

Audio never passes through the gateway. The browser speaks WebRTC to the provider directly.

The provider is Azure OpenAI's realtime API. It sits behind an interface of three calls (`mint`,
`end`, `usage`), so a second provider replaces one class.

## Turning it on

Calls are on. With `HR_REALTIME=0` on the container, placing a call and running a tool answer
`403 realtime_not_enabled`. Ending a call is never closed by the switch: a call that started is
ended and metered whatever the switch says by then, by its caller or by the sweep. The sweep runs on
every instance, the switch on or off; with no call open it reads the open calls once a minute and
does nothing else.

A call also needs, on the **Integrations** page, an **Azure OpenAI** connection that:

- is enabled, and has an endpoint on one of Azure's hosts (`*.openai.azure.com`,
  `*.cognitiveservices.azure.com`, `*.services.ai.azure.com`) over https;
- has a credential: an API key, or a Microsoft Entra sign-in (the self-hosting guide, "An Azure
  connection without an API key");
- reaches a realtime deployment on that resource.

The first connection that fits is used. `HR_REALTIME_INTEGRATION` names one when there are several.
A connection given through the environment (`HR_SECRET_GLOBAL_HARNESS_CONN_*`) is not read: only
connections saved on the Integrations page are.

With no such connection, placing a call answers `503 provider_error` and says so.

### The deployment's name

A deployment is named by whoever made the resource, so the gateway reads its name from the first of
these that says one:

1. the connection's own model row for the call's model (`HR_REALTIME_MODEL`, default
   `gpt-realtime-2.1`): a row that pairs that model with the deployment's name;
2. `HR_REALTIME_DEPLOYMENT`;
3. the model's name itself.

### Microsoft Entra

A connection that signs in with Microsoft Entra holds no key. The gateway signs in as the
connection's application, with the function every other model call on such a connection uses, and
sends the token in the key's place. A key left on such a connection is not sent. When the sign-in
is refused, placing a call answers with Entra's own reason and no call is started.

## The routes

All three take the caller's usual credential (a sign-in or an API key) and are not part of the
published protocol.

### `POST /v1/harnesses/{harness_id}/realtime/sessions`

Places a call. The harness is checked as a turn on it is: it belongs to the caller's organization,
is not deleted, and is in a workspace the caller reaches. A built-in base has no record, so it
takes no call.

| Field | Default | |
|---|---|---|
| `voice` | the setup's own, else the model's default | One of the call's model's voices, by the vendor's name, in any case: `GET /v1/models` lists them on each realtime model (`voices`). OpenAI's realtime models: `alloy`, `ash`, `ballad`, `coral`, `echo`, `sage`, `shimmer`, `verse`, `marin`, `cedar` (default `marin`, or `HR_REALTIME_VOICE`). Gemini Live: Google's thirty prebuilt voices, `Zephyr` … `Sulafat` (default `Puck`). Any other is 422 `voice_unavailable`, `param: "voice"`, with the model's voices in `error.detail.available`, before anything is made. See [Voices](#voices). |
| `languages` | none | The languages the caller speaks, as their device lists them (language codes such as `en-US`, the most likely first; a list or one comma-separated string). Every one is kept, in order; a code that is not one, or more than 32 codes, is `422` `invalid_input`, `param: "languages"`, before anything is made. See [The caller's language](#the-callers-language). |
| `max_minutes` | 10 | At least 1; more than 30 is read as 30. |
| `max_cost_usd` | none | Where the call stops, not a ceiling on its bill. See [Metering](#metering). |
| `metadata.task_ref` | none | Kept on the session, up to 120 characters. |
| `client_tools` | none | Function tools the caller's own page runs, each named `page_…`, any number within the model's own most of 128 tools a call. See [Tools](#tools). |

Answers `201`:

```json
{"session_id": "hrrt_…", "client_secret": "…", "expires_at": "2026-11-27T10:02:00Z",
 "webrtc_url": "https://<resource>.openai.azure.com/openai/v1/realtime/calls",
 "deployment": "…", "voice": "marin", "tools": ["github__list_pull_requests"],
 "client_tools": [], "max_minutes": 10}
```

### Voices

Each realtime model speaks in its vendor's voices, and the two vendors' lists share no name, so a call's voice is
one of its own model's:

| Model | Voices | Default | Source |
|---|---|---|---|
| `gpt-realtime-2.1`, `gpt-live-1.2` (and any OpenAI realtime model) | `alloy`, `ash`, `ballad`, `coral`, `echo`, `sage`, `shimmer`, `verse`, `marin`, `cedar` | `marin` | [OpenAI, Realtime conversations](https://developers.openai.com/api/docs/guides/realtime-conversations): "Current voice options are …", and "For best quality, we recommend using `marin` or `cedar`." |
| `gemini-3.8-live` | `Zephyr`, `Puck`, `Charon`, `Kore`, `Fenrir`, `Leda`, `Orus`, `Aoede`, `Callirrhoe`, `Autonoe`, `Enceladus`, `Iapetus`, `Umbriel`, `Algieba`, `Despina`, `Erinome`, `Algenib`, `Rasalgethi`, `Laomedeia`, `Achernar`, `Alnilam`, `Schedar`, `Gacrux`, `Pulcherrima`, `Achird`, `Zubenelgenubi`, `Vindemiatrix`, `Sadachbia`, `Sadaltager`, `Sulafat` | `Puck` | [Google, Live API capabilities](https://aistudio.google.com/docs/live-api/capabilities): native audio models "support any of the voices available for our Text-to-Speech (TTS) models", listed in [speech generation, Voices](https://aistudio.google.com/docs/speech-generation#voices); the default, [Firebase AI Logic](https://firebase.google.com/docs/ai-logic/live-api/configuration): "If you don't specify a response voice, the default is `Puck`." |

The voice cascades from the model, as the model does from the setup:

- a call that names a voice speaks in it, when it is one of the call's model's;
- a call that names none speaks in the setup's own voice (the setup's `voice`, kept in Settings › Agent harness
  under its default model) when the call's model has it;
- else in the model's default: `HR_REALTIME_VOICE` where the model has it, else the vendor's own default above.

A setup's voice chosen for one model is passed over, not refused, on a call placed on another model that lacks it.
The answer says the voice the call speaks in (`voice`), the call's record keeps it (`rt_voice`), its live events
carry it (`realtime.session.live` `voice`, each response's `metadata.voice`), and each of its turns in the task says
it (`voice`, beside `realtime: true`). A Realtime Harness is handed it as the call's `harness.voice`: on Azure
OpenAI it is the session's `audio.output.voice`, on Gemini Live the setup's `speechConfig.voiceConfig.prebuiltVoiceConfig.voiceName`.

A typed turn on a Realtime setup answers in text, so it has no voice: on the OpenAI wire it asks for text output, and
on Gemini Live, whose native audio models answer in audio only, the audio is dropped and the turn's text is Google's
transcript of it.

### The caller's language

Nothing to set. The model understands the caller in whatever language they speak; only the words shown for what the
caller said are a guess. They are Gemini Live's own transcript of the caller, and with nothing to go on it works out
the language of each line as it is said, so a short line can come out in another language: on `gemini-3.8-live`, an
English caller's "Perfect, thanks for confirming everything" was written down as "perfecto Gracias. Por confirmar
todo."

So the console sends the device's languages with every call (`languages`, the browser's list, the first four), as it
sends its time zone. An app placing calls through the API may pass `languages` on the call the same way. On a Gemini
Live call a Realtime Harness (0.2.5 or later) hands them to Google as the session's
`inputAudioTranscription.languageCodes`: a hint, not a lock. Measured on a test instance with the same recorded
English caller: with no hint the line ended "perfect Thanks.", with `en` "Perfect. Thanks.", and with `es` it was
still written in English. An OpenAI call is given none: its transcription takes one language as a firm setting, and a
device's language is not always the one its caller speaks.

`client_secret` is returned once and is stored and logged nowhere. It starts a call for a short
time only (`HR_REALTIME_SECRET_TTL_S`, default 120 seconds); the call then lasts until it is ended
or reaches its limit: `max_minutes`, or sooner under a `max_cost_usd` ([Metering](#metering)).

The session's record is written before the provider is asked, so no call is started that nothing
would meter. If the provider refuses, the record is closed as not started and nothing is billed. If the
record cannot then be marked live, the call is not started either: the secret is not handed out, a
Realtime Harness is told to hang up what it set up, and the answer is `503 server_error`.

| Answer | When |
|---|---|
| `403 realtime_not_enabled` | The switch is off. |
| `404` | The harness is not one the caller may use. |
| `422 invalid_input` | A field is out of range; `param` names it. |
| `503 provider_error` | No connection fits, the sign-in was refused, or Azure refused the request (its HTTP status and error code are in the message, never its body). |
| `502 provider_error` | Azure could not be reached, answered 5xx or 429, or answered without a secret. |
| `503 server_error` | The session's record could not be written, so the call was not started. |

### `POST /v1/realtime/sessions/{sid}/tool-calls`

Runs one tool the model asked for. Body: `{"call_id", "name", "arguments"}`, the three values of
the model's function call (`arguments` as the JSON string the model sent, or an object).

It answers `200` with one of:

```json
{"status": "done", "output": "…"}
{"status": "refused", "detail": "…"}
```

`output` and `detail` are text for the model to speak from, whole. A call is
refused, in words, when the call has ended or passed its limit, the tool is not one of the
call's, the arguments are not a JSON object, or the plugs server refused it. A `call_id` sent twice
is answered from the first answer and the tool is not run again (on the replica that ran it).

The contract has a third answer, `held`, for a tool that waits for a person's approval. This
gateway's plugs server has no such step, so it is never given here.

### `POST /v1/realtime/sessions/{sid}/end`

Ends the call and meters it. Answers `{"minutes": 1.5, "spend_usd": 0.15}`. Asked again, it answers
the same figures and meters nothing more. A call another request is ending at that moment answers
`409 session_ending`. When the end cannot be written on the session's record, it answers
`503 server_error` and nothing is metered; asking again, or the sweep, ends it.

Both session routes answer `404 session_not_found` for a session that is not a call, is not the
caller's, or is deleted.

## The browser's part

The exchange with Azure is Azure's own and is described in Microsoft's
[realtime audio over WebRTC](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/realtime-audio-webrtc)
guide (read 2026-11-27). What a client of these routes does:

1. Place the call (the first route).
2. Create a peer connection with the microphone's track and a data channel, and `POST` the SDP
   offer to `webrtc_url` with `Authorization: Bearer <client_secret>` and
   `Content-Type: application/sdp`. The answer is the SDP answer.
3. When the model's function call arrives on the data channel, send its `call_id`, `name` and
   `arguments` to the tool calls route, then hand the answer back to the model as that call's
   output and ask it to respond. A tool named `page_…` is the page's own: run it in the page.
4. End the call (the third route) when the caller hangs up, and close the peer connection.

Microsoft's sample adds `?webrtcfilter=on` to the offer's address, which limits what Azure sends
the browser over the data channel. Its list of the events that remain has no function call events,
so a client that runs tools does not use it.

## Tools

A call's tools are the harness's plugs. They are listed and run through the plugs server itself,
with the credential a text turn's agent is given for it, so a tool is listed, refused, recorded and
run exactly as on a text turn. A harness with no plugs has a call with no tools. Each description
reaches the model whole. The model takes at most 128 tools in one call: a call that would carry
more, its plugs and its `client_tools` together, answers **422** `invalid_input`
(`param: "client_tools"`), naming the number, before anything is made.

A direct call's tools are the plugs alone: the harness's other MCP servers, its skills and its files are not
part of it. A **relayed** call is also given the harness's own MCP servers, the ones its text turns are
given, resolved the same way (the address checked, a stored secret read for the harness's workspace), so
a call and a typed turn have the same tools. A server started as a process is left out; a tool the harness
disables is not offered, on any server, the plugs server included. A relayed call also has the harness's
skills, served by the gateway ([docs/realtime.md, "Skills in a call"](realtime.md#skills-in-a-call)), and
`run_command`: one shell command in the sandbox of the call's task, with no network and no credential, served
by the gateway and run by the runner, never by the harness ([docs/realtime.md, "run_command"](realtime.md#run_command)).
A command runs with the setup's environment, as a typed turn's does: its files and its installed packages, with
no network and no credential added, and the call's instructions say where the project is. The files a command
writes are the task's: the spoken turn that ran it shows them as file cards with a download, as a typed turn does,
and the turn can be branched ([docs/realtime.md, "Branching a call's turn"](realtime.md#run_command)).

`client_tools` are tools of the caller's own page, for a page that lets a call act on it. They are
put in the call's tools beside the harness's, and the gateway never runs one: the tool calls route
runs only the tools recorded for the call when it started.

**What the browser can change.** The browser holds the client secret, and the provider lets it
send `session.update` for its own call: it can replace the instructions and the tool list the model
sees. Neither Azure nor OpenAI offers a setting that forbids this. What the gateway runs does not
move with it: only the harness's own tools, under the plugs server's own checks. So a caller can
make the model say other things, and cannot make the gateway run anything the harness could not.

## Metering

A call is billed what it used, never a figure cut down to a cap. A direct call is metered by the
clock: the minutes it was open, never more than its limit (below), times `HR_REALTIME_USD_PER_MIN`
(default `0.10`). The default is OpenAI's list price for `gpt-realtime-2.1` with both directions
speaking the whole minute, rounded up; set your own if your resource is priced differently. The rate
is fixed on the call when it starts. A relayed call is billed by its tokens (see
[Billing](#a-call-relayed-by-a-realtime-harness), below).

**A call's limit.** A call stops at its `max_minutes`, or sooner when it has a `max_cost_usd`: at
`max_cost_usd / HR_REALTIME_USD_PER_MIN` minutes, when that is less. So `max_cost_usd` is a stop
condition, not a discount:

- A **direct** call's record ends at its limit: from then on the gateway runs none of its tools and
  meters none of its time. The gateway cannot hang a direct call up (below), so what the browser
  says after its limit is still spoken to the model, on the resource's account and on no bill here.
- A **relayed** call is placed on the harness with its limit as the harness's `max_call_minutes`,
  so the harness hangs it up there. And the sweep reads, once a minute, the tokens the harness has
  recorded for each live relayed call with a `max_cost_usd`, the same way the end reads them, and
  hangs the call up as soon as they reach it. The call is then billed all the tokens it used, so its
  bill can pass `max_cost_usd` by what it used since the sweep's last read. Each sweep reads at most
  32 such calls (the least lately read first), each read given at most five seconds; a read that
  fails or runs out of time is tried again by the next sweep, and the call's limit still holds.

The figure is posted once as usage of the harness (`media.usd`) and written on the session as its
spend. The session shows in the harness's and the organization's session lists as "Voice call".

A call is ended once, by whichever comes first:

- its caller (the end route);
- a tool call that arrives after its limit;
- the sweep, which runs every minute and ends a call past its limit that nobody ended, metered by
  the clock at its limit (a relayed call by its tokens), and a relayed call whose tokens reached its
  `max_cost_usd`;
- the deletion of its session, which meters the call before the session's record is reduced.

The session's `rt_end_reason` says why: `max_cost_usd` for a call stopped at a limit its
`max_cost_usd` set, `max_minutes` for one stopped at its `max_minutes`. A relayed call the harness
ended says the harness's reason: `hangup`, `device_lost`, `provider_closed`, `error`,
`context_full` (the model's context was full, and the setup drops none of it:
[docs/realtime.md](realtime.md#when-the-conversation-fills-the-models-window)), or `provider_lost`
when the harness no longer holds the call (it answers 404, or 410 `session_expired` for a finished
session past its retention), billed by the clock.

Across replicas one of them meters a call, decided by a lock; the others read the figures it wrote.

Two limits follow from the provider, not from this gateway:

- **The gateway cannot hang up.** Azure addresses a call by an id it gives the browser, which the
  gateway never sees. After its limit the gateway stops metering and runs no more tools, but a
  browser that keeps the connection keeps talking to the model on the resource's account.
- **The cost is an estimate.** Azure reports a call's tokens on the call's own channel, which the
  gateway does not read.

This gateway has no spend limit per organization for calls. `max_minutes` and `max_cost_usd` stop
one call each.

## A call relayed by a Realtime Harness

Everything above describes a **direct** call: the browser and Azure, with nothing between them. Its
two limits come from that. `HR_REALTIME_PROVIDER=harness` places calls on a
[Realtime Harness](https://github.com/HarnessRouter/RealtimeHarness) instead, which **relays** them:

```
device ══ audio and events, WebSocket ══▶ Realtime Harness ══ the provider's wire ══▶ Azure OpenAI
                                              │  ▲
              the call's tools, over MCP      │  │  a provider credential per connection
                                              ▼  │
                                            gateway (places the call, ends it, meters it, keeps what was said)
```

| | Direct | Relayed |
|---|---|---|
| Who can change the call's instructions and tools | The browser, with `session.update` | Nobody: the harness keeps what the gateway handed it, and a device can only mute, cancel an answer and hang up |
| Ending a call | The record and the meter stop; the gateway cannot hang up | The gateway tells the harness, and the device's connection closes |
| Tools | The browser passes each call to the tool calls route | The harness runs them at the plugs server; the tool calls route runs nothing |
| Billed by | The clock | The tokens the provider reported for the call; the clock when the harness's record does not report them |
| What was said | Not kept | Kept in the session's conversation |
| Page tools (`client_tools`) | Yes | Refused with `422` |
| The device connects over | WebRTC, to Azure | WebSocket, to the harness |

**Placing the call.** The first route is the same, with the same checks. The gateway creates the
call on the harness with the call's own configuration: the gateway harness's instructions and voice,
the call's limit as `max_call_minutes`, what the call does when the model's context is full
(`when_context_is_full` and the sizes it is read by, each only when the setup gives it; see
[docs/realtime.md](realtime.md#when-the-conversation-fills-the-models-window)), and the plugs
server's address with the credential a text turn's agent is given for it. That credential lasts until the call's limit, not a text turn's hours,
and the plugs server refuses it as soon as the call has ended (it reads the call's record for a
voice call's credential, and for no other), so no plug tool runs after the hang-up. The answer's
`transport` is `websocket`, `connect_url` is where the device opens its socket, and
`client_secret` is the harness's connect token, good for one connection within about a minute.
(A direct call answers `transport: "webrtc"`, and `webrtc_url` beside `connect_url`.) What the device
sends and receives on that socket is the harness's device protocol, in its README.

**The provider key stays here.** The harness holds no key and no harness of its own. Each time it
opens a connection to Azure, it asks `POST /v1/realtime/upstream` for a short-lived credential, with
a token the gateway made for that one call. The token names the call, opens that route only, and is
worth nothing at the model broker or the plugs server. A call is given at most four credentials: its
first connection, and the harness's replacements when the provider drops. The count is kept under a
lock on the call, so requests that arrive together cannot pass it: while one is being answered, another
for the same call is refused with `409 session_busy`.

**Billing.** A relayed call's turns each carry the provider's own usage. The gateway prices those
tokens at OpenAI's published prices for `gpt-realtime-2.1` (read 2026-11-27; Azure's page listed no
figure that day), per million: text in $4, audio in $32, cached input $0.40, text out $24, audio
out $64. Usage says how many input tokens were cached, not how many of those were audio, so the
cached ones are counted against the text first. The figure is therefore never under what the
provider charges for the same tokens, and can be over it. It is not cut down to `max_cost_usd`: that
is where the call is hung up (see [Metering](#metering)).

At the end of a relayed call the gateway reads the harness's record of it, and bills it one of three
ways:

- **By its tokens**, when the record reports some: the call's own usage total (`usage`, kept by a
  harness that counts usage whether or not a turn was open to take it) or the sum of its turns',
  whichever is more.
- **Nothing**, only when the record says nothing happened at all: no turn, nothing the caller said
  waiting for an answer (`unanswered_input` empty), and the call's usage total present and empty.
- **By the clock**, as a direct call, in every other case: the record cannot be read, or it holds
  turns or words with no usage, or it does not say whether anything was used. A harness that keeps
  no call total cannot say so: there, a caller who cuts off every answer before its first word leaves
  a record with no turn (though the provider may have transcribed and generated), and the call is
  billed by the clock. So a call is never free because a read failed or a record could not tell.

The line that logs a call's end says which (`billed_by=tokens` or `billed_by=clock`; a call billed
nothing logs `billed_by=tokens` with `turns=0`).

**What was said.** When the call ends, each turn is written as one of the session's response
records: the person's words, the model's, and each tool call with its answer. Audio is never kept.
A turn the hang-up cut off reads as cancelled. A session that is being deleted has its call metered
and its words not written.

**Running the harness.** The harness is a second process, started with the operator key and nothing
else (`rth serve`, in its README). It needs RealtimeHarness's operator support
(HarnessRouter/RealtimeHarness#4). Three addresses matter:

- the gateway reaches the harness at `HR_REALTIME_HARNESS_URL` (`http://127.0.0.1:8790` beside it);
- the harness reaches the gateway where a runner beside it does, for the plugs server and the
  credential route;
- a person's device reaches the harness through the console, whose port carries this one WebSocket to a
  harness beside it; or directly, at `HR_REALTIME_HARNESS_PUBLIC_URL`, a `wss://` address
  (plain `ws://` only on `localhost` or `127.0.0.1`) at which the harness's port is published behind TLS.

**The image starts it.** Unless `HR_REALTIME=0`, `HR_REALTIME_PROVIDER` is another than `harness` or
`HR_REALTIME_HARNESS_URL` names a harness of your own, an instance that has the realtime base installed (it is in
the default `HR_BACKENDS`) starts the harness beside the gateway: as an unprivileged user, with an operator key
made at that start and held by no file. It listens inside the container only, on `HR_REALTIME_HARNESS_PORT` (8790); with
`HR_REALTIME_HARNESS_PUBLIC_URL` set, on every interface. Of its routes
only `/v1/realtime/connect` is for a device; the gateway reaches the rest on loopback. A harness that exits is started again, and the console and text turns
go on without it.

The harness's other transport, WebRTC, is not used: its media library's wheels bundle GPL codecs.

## Calling from the console

A Realtime setup's page has a **Start call** button in the chat box's place where the instance serves
calls. The console learns that from `GET /v1/bases`, which it reads anyway:

```json
{"bases": […], "voiceCalls": {"transport": "websocket", "bases": ["realtime"]}}
```

`voiceCalls` is `null` while calls are off (`HR_REALTIME=0`), and while the instance is set to send calls straight to
the provider (it places none then). It is not under `capabilities`, which repeats the protocol's own list.
How the console draws the call as it happens is in [docs/realtime.md](realtime.md#voice-calls).

On a Realtime setup the task's composer is a **Start call** button. It asks for the microphone, places the
call (a new task, or the open task continued) with the model and voice chosen in the bar's picker (its menu has the
model, then that model's voices; the setup's own voice and the instance's `max_minutes` when nothing is chosen), and
connects to `connect_url?token=<client_secret>`; while the call is on, the same spot is the call bar
(timer, microphone level, Mute, Hang up) and the conversation streams into the task as it happens. It sends the microphone as PCM16
mono at 24 kHz in 100 ms frames, plays what comes back as it arrives, drops what it has not played on
`realtime.output_audio.cleared`, and shows what each side said and which tools ran. Mute sends
`realtime.input.mute` and stops sending audio. Hang up, leaving the task and leaving the page each send
`realtime.session.end`, close the socket with 1000 and call the end route, so the call is metered; the
microphone is let go with it. A socket that drops mid-call goes back to the same call with its resume
token, three times, before the call is said to be lost.

**A question during a call.** When the setup lets its agent ask (**Settings › Environment & limits › Allow asking user
questions**, on by default), the voice can put a question on the caller's screen while it asks it aloud. It arrives on
the call's socket as `realtime.input_request {item}`, the same item a task's question uses: a choice, a yes or no, a
number, a short answer, or a set of them. The console shows it on the task's own question card, right above the call
bar, and the call's controls stay usable. A tap sends `realtime.input_response {input_request_id, answer}`, or
`{input_request_id, answers}` for a set, with Skip sent as `null`. The caller may also just say the answer.
- `realtime.input_response.done` means the answer was taken. The card shows it answered, then closes.
- `realtime.input_response.refused` means it did not fit, and the card says why.
- `realtime.input_request.closed` means the voice asked something else in its place, and the card goes.
- The card also goes when the call ends.

With the switch off, the voice gets no way to put a question on the screen. A call never asks for a password or a
key.

What the browser needs:

- **The microphone.** The console's pages send `Permissions-Policy: microphone=(self)`; the relays, a
  task's files and a kit's framed app keep `microphone=()`. A browser gives a page the microphone only
  over https (or on `localhost`).
- **A way for the socket.** It goes to the console's own address, which carries it to the harness, so a proxy in
  front of the console has to pass WebSockets. Where `HR_REALTIME_HARNESS_PUBLIC_URL` is set it goes there, another
  origin than the console's; the console sends no `connect-src`, so nothing there blocks it. A console on https
  then needs a `wss://` address: a browser refuses `ws://` from an https page. The console itself connects over
  plain `ws://` only to `localhost` or `127.0.0.1`; any other `ws://` address places no call, so the token
  and the audio never cross a network unencrypted.

## Settings

| Variable | Default | |
|---|---|---|
| `HR_REALTIME` | on | `0` turns voice calls off. |
| `HR_REALTIME_INTEGRATION` | the first that fits | The name of the Azure OpenAI connection calls are placed on. |
| `HR_REALTIME_MODEL` | `gpt-realtime-2.1` | The model a call is recorded as, and the model row a deployment's name is read from. |
| `HR_REALTIME_DEPLOYMENT` | none | The deployment's name, when the connection has no row for the model. |
| `HR_REALTIME_TRANSCRIBE_DEPLOYMENT` | none | A transcription deployment on the same resource (`gpt-4o-transcribe`, for one). Without it the provider does not transcribe the caller's speech. |
| `HR_REALTIME_VOICE` | `marin` | The voice of a call when neither it nor its setup names one its model has, where the model has this one (else the model's own default, `Puck` on Gemini Live). |
| `HR_REALTIME_USD_PER_MIN` | `0.10` | What a minute of call is metered at. |
| `HR_REALTIME_PROVIDER` | `harness` | `harness` relays calls through a Realtime Harness. `azure` (the browser and Azure, directly) places no call of a Realtime setup. |
| `HR_REALTIME_HARNESS_URL` | none | Where the gateway reaches the harness. |
| `HR_REALTIME_HARNESS_PUBLIC_URL` | none | Where a device reaches it directly: `wss://`, or `ws://` on `localhost` / `127.0.0.1`. Unset, a device connects through the console, and a call placed with an API key gets that address (`wss://<console>/api/harness/v1/realtime/connect`), or the path on it alone ([The device](realtime.md#the-device)). |
| `HR_REALTIME_HARNESS_KEY` | none | The operator key the gateway calls the harness with. A secret: give it from your secret store, as you give the harness its `RTH_OPERATOR_KEYS`. |
| `HR_REALTIME_HARNESS_PORT` | `8790` | The port the image's own harness listens on, when it starts one. |
| `HR_REALTIME_SECRET_TTL_S` | `120` | How long a client secret may start a call, 10 to 7200 seconds. Azure has opened a call a few seconds past it, so it is not an exact window. |
| `HR_REALTIME_LIVE_DEPLOYMENT` | `gpt-live-1.2` | Your deployment of `gpt-live-1.2`, when it has another name and the connection has no row for the model. See [GPT-Live](realtime.md#gpt-live-a-voice-that-hands-its-thinking-to-a-brain-model). |
| `HR_REALTIME_VERTEX_PROJECT`, `HR_REALTIME_VERTEX_LOCATION` | none | Run Gemini Live calls on Google Cloud in one location, for example `eu`. See [Connections](realtime.md#connections). |
| `HR_REALTIME_LIVE_INTEGRATION` | `HR_REALTIME_INTEGRATION` | The Azure OpenAI connection that deployment is on. |
| `HR_REALTIME_LIVE_USD_PER_MIN` | `0.05` | What a minute of a GPT-Live call's voice is metered at. |
| `HR_REALTIME_BRAIN_DEPLOYMENTS` | none | Only these brain models on your Azure OpenAI connection, each to its deployment: `model=deployment,...`. Unset, the ones GPT-Live is tested with are offered on the connections you have ([which](realtime.md#gpt-live-a-voice-that-hands-its-thinking-to-a-brain-model)). |
| `HR_REALTIME_BRAIN_INTEGRATION` | the GPT-Live one | The Azure OpenAI connection the brains run on. |

## What is verified, and what is not

Run on 2026-11-27 against a live Azure OpenAI resource that takes only a Microsoft Entra sign-in
(deployment `gpt-realtime-2-1`), on an instance built from this change, by a script and with no
browser. The call itself was held over a WebSocket opened with the call's client secret, in typed
text:

- With no Azure connection, placing a call answers `503` and says why.
- A call is minted with the Entra sign-in. The scope the gateway uses for every Azure model call
  (`https://cognitiveservices.azure.com/.default`) is accepted on the client secret request;
  Microsoft's sample uses `https://ai.azure.com/.default`, which was not needed.
- The session Azure made holds the harness's instructions and the call's own line, and the model
  answered from the instructions.
- A tool that is not the call's is refused in words.
- Ending the call meters it by the clock (6 seconds: 0.103 minutes, $0.0103), ending it again
  answers the same figures, and the session reads as an ended voice call with its spend.
- A call whose session is deleted while it is open is metered at that moment.
- A call nobody ended is ended by the sweep, metered at its `max_minutes`, 110 seconds after a
  one-minute call started.
- The gateway's log holds no client secret and no Entra secret.

Run on 2026-11-30 on a test instance, as spoken calls through the console's call bar, in Chromium with
its fake microphone playing recorded speech. Each call was relayed by the Realtime Harness to the
provider:

- Calls on `gpt-realtime-2.1` (Azure OpenAI) and on `gemini-3.8-live` (Google AI Studio).
- A plugin's tools, two skills loaded one step after the other, and `run_command`.
- A call that reconnected and went on.
- A second call that continued the same task.

Not verified:

- **A GPT-Live call on this instance against the provider.** Its two connections (on loopback and
  at the public address), the frame checks, the brain's credential and the billing of each of its
  answers at the model route are covered by `gateway/tests/test_gpt_live.py`, with the provider
  stood in.

- **A relayed call's token figure against the provider's bill.**
- **A browser client of a direct call, over WebRTC.** None ships here; "The browser's part" is written
  from Microsoft's guide and the routes, not from a client run against them.
- **Echo with real speakers.** The console asks the browser for echo cancellation; the calls above used
  a fake microphone, so how well a browser cancels audio played aloud in a room has not been measured.
- The measurements quoted in `gateway/realtime_plane.py` (what `session.update` changes, the
  secret's lifetime) were taken on Azure with the same code in the hosted service, not here.
- **What changed after the 2026-11-27 run** is covered by the tests only: `max_cost_usd` as where a call
  stops (and the sweep's spend check on a relayed call), what makes a relayed call free, the plugs
  credential's lifetime and its refusal once the call has ended, the four credentials counted under
  a lock, a record that cannot be written refusing the call or its end, and the sweep on an instance
  with the switch off.
