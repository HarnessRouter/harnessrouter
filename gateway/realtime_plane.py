"""Realtime voice sessions on a harness: a speech-to-speech call that keeps the harness's own
instructions and its plug tools, spoken directly between the caller's browser and the provider.

THE GATEWAY'S HALF IS THIN ON PURPOSE. It mints a short-lived client secret for one call, bridges the
call's tool calls to the plugs server as the harness, and meters the call as a session of the harness.
Audio never passes through here: the browser speaks WebRTC to the provider with the client secret, and
the provider key never leaves this process.

THREE PIECES, so a second provider or a realtime harness takes one of them over without a rewrite:

  Provider     mint(spec) -> Minted, end(ref), usage(ref) -> Usage | None. The one place a vendor's
               API is spoken. AzureRealtime is the first: Azure OpenAI's GA realtime surface on the
               instance's Azure OpenAI connection. GeminiRealtime is the second: Gemini Live, with an
               ephemeral token minted on the instance's Google AI Studio connection.
  Ports        what the gateway lends the service: its plugs server (one MCP call, made as the
               agent's CLI makes it), its session record and card, its usage meter and a one-holder
               lock. app.py builds them from functions it already has and wires three routes.
  Service      the contract: create, tool_call, end; settle, for a call whose session is deleted
               while open; and the sweep that meters a call nobody ended.

Money: a call is metered by the clock, elapsed minutes times HR_REALTIME_USD_PER_MIN (the list
price, below), posted once as `media.usd` (dollars at the provider's price, which the ledger counts as
model usage) and written on the session record as its spend_usd. A provider that can say what a call
used (a server sideband on the call, a realtime harness) answers `usage()` and is billed by that
instead. The bill is what the call used, never cut down to a figure: the call's max_cost_usd is where
the call STOPS, not a ceiling on its bill (limit_minutes, and the sweep's spend check on a relayed call).

OFF BY DEFAULT. HR_REALTIME=1 turns the routes that place a call and run its tools on; without it each
answers 403 `realtime_not_enabled` and no call is minted. A call that started is always ended and metered,
whatever the switch says by then: the end route takes no switch, and the sweep runs on every instance.

THE CALL'S MODEL picks its provider: a Gemini Live model (gemini-…) is minted by GeminiRealtime, every other
by AzureRealtime. It is the one the call asks for (SessionBody.model), else the setup's own model when that is one
of PRICES, else MODEL, the instance's: so each call of a task may run on its own model, as each typed turn may.

TWO WAYS A CALL IS CARRIED. AzureRealtime hands the caller's browser a client secret and the browser talks to Azure
itself: nothing sits on the call, so the browser can change its own call's instructions and tools, and
nothing here can hang up. HarnessRealtime (HR_REALTIME_PROVIDER=harness, the default) places the call on a
Realtime Harness instead, which relays it: the device talks to the harness, the harness to Azure. The
harness keeps the configuration the gateway handed it, runs the call's tools itself against the plugs
server, hangs up when told, and knows what each turn said and used. So a relayed call is ended for real,
billed by its tokens and leaves a transcript. The provider key still never leaves this process: the harness
asks for a short-lived credential per connection, with a token good for its one call.

GPT-LIVE (LIVE_MODEL): a relayed call whose voice hands its reasoning to the setup's brain model. Two connections, both
this gateway's to give and both good for that one call: the voice's, a socket on this gateway's own relay
(app.realtime_live, a token per connection: Azure mints nothing narrower than the account's own sign-in for the Live
API), and the brain's, this gateway's model door with a credential for the call's one model (app._brain_door). Its
voice is billed by the voice service's count of its seconds (the clock when that count falls behind), at its end; its
brain's tokens at the model door, each answer as it ends, as a typed turn's are, on the brain model's own rows. Its
max_cost_usd holds its voice, as every call's clock does.

A CALL IS A TASK OF A REALTIME SETUP. The gateway's routes place a call only on a setup whose base is
`realtime`, and only through a provider that relays it (the harness): a call is a session of that setup like
a typed task, listed at once, whose conversation streams while it happens and is kept turn by turn as each
spoken exchange completes. The call itself has a record of its own (an `hrrt_` id: its limits, its provider
ref, its meter), and the session it belongs to is named on that record (`session_id`). A call may also start
a new session or continue one, and one session may hold typed turns and calls one after another.

  follow       for each live relayed call, one task reads the harness's event stream, keeps each turn as it
               completes (ports.turns, with an id derived from the call and the harness's turn) and ends
               the call here the moment the harness says it ended (the device hung up or went away, its
               limit, the provider).
  stream       what a client watching the session is sent: the harness's events for the call, from its
               first, as the same Responses events a streamed text turn sends (CallStream).
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime
import functools
import hashlib
import json
import math
import os
import re
import time
import typing
import urllib.parse
import uuid
import zoneinfo

import httpx
from fastapi import HTTPException
from pydantic import BaseModel

import call_shell

# ── settings ─────────────────────────────────────────────────────────────────────────────────────
# Voice calls are served unless the operator turns them off (HR_REALTIME=0): what a call needs besides is a connection
# saved on the Integrations page, and the console says which one is missing.
ENABLED = os.environ.get("HR_REALTIME", "").strip().lower() not in ("0", "false", "no", "off")
# The instance's Azure OpenAI connection by its name; empty: the first enabled Azure OpenAI
# connection that has a credential (a key, or a Microsoft Entra sign-in) and an Azure endpoint.
INTEGRATION = os.environ.get("HR_REALTIME_INTEGRATION", "").strip()
MODEL = os.environ.get("HR_REALTIME_MODEL", "gpt-realtime-2.1").strip()
# A deployment is named by whoever made the resource. Its name is read, in this order, from the
# connection's own model row for MODEL (the row every other base reads), from this setting, and
# last from MODEL itself.
DEPLOYMENT = os.environ.get("HR_REALTIME_DEPLOYMENT", "").strip()
# Azure takes the input transcription model as the name of a transcription DEPLOYMENT on the same
# resource (its documented deviation from OpenAI's reference), gpt-4o-transcribe for one. Empty:
# the caller's speech is not transcribed by the provider (the model's own spoken answers still are).
#
# What a call is set to here is its start, not a lock: the browser holds the client secret and may send
# session.update (instructions, tools) for its own call, and neither Azure nor OpenAI's client-secret
# mint has a setting that forbids it. What the gateway runs does not move with it: the tool calls route
# runs only the harness's plug tools recorded at the mint, under the same consent gate. Measured on Azure
# gpt-realtime-2.1 (2026-10-27): a client's session.update replaced the tools (with none) and the
# instructions, both confirmed by session.updated; a model change was confirmed and ignored.
TRANSCRIBE = os.environ.get("HR_REALTIME_TRANSCRIBE_DEPLOYMENT", "").strip()


def _env_float(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, "") or default)
        return v if v > 0 else default
    except ValueError:
        return default


# The list price per minute of call (OpenAI's published price for gpt-realtime-2.1, read 2026-10-26:
# audio in $32 and audio out $64 per million tokens, text in $4, cached input $0.40). A minute of the
# caller's speech is about 600 audio tokens ($0.0192) and a minute of the model's about 1,200 ($0.0768):
# both directions full is $0.096, rounded up to cover the instructions and tools each answer re-reads.
USD_PER_MIN = _env_float("HR_REALTIME_USD_PER_MIN", 0.10)
DEFAULT_MINUTES = 10
MAX_MINUTES = 30
# How long the client secret may be used to START the call (Azure: 10 to 7200 s). The call itself then
# lasts until it is hung up or reaches max_minutes; this bounds only how long a minted secret is worth
# stealing.
# The secret's lifetime bounds starting a call only loosely: one minted with expires_after 120 s still opened a
# session at 135 s (Azure, 2026-10-27). Nothing may treat it as a hard window, a revocation among them.
SECRET_TTL_S = int(min(max(_env_float("HR_REALTIME_SECRET_TTL_S", 120), 10), 7200))
# A CALL SPEAKS IN ONE OF ITS MODEL'S VOICES, named as the model's vendor names them. The two vendors' lists differ,
# so a voice is chosen per model (voices, voice_of), never from one list for every model.
#   OpenAI's realtime models (the instance's MODEL, on Azure OpenAI): "Current voice options are alloy, ash, ballad,
#     coral, echo, sage, shimmer, verse, marin, and cedar. For best quality, we recommend using marin or cedar."
#     (developers.openai.com/api/docs/guides/realtime-conversations, read 2026-12-01). The API's own default is alloy
#     (the client-secret reference, audio.output.voice); a call here that names none speaks in marin, the first of the
#     two it recommends.
#   Gemini Live: native audio models "support any of the voices available for our Text-to-Speech (TTS) models"
#     (aistudio.google.com/docs/live-api/capabilities), the thirty prebuilt voices of the speech generation guide
#     (aistudio.google.com/docs/speech-generation#voices), in its order, read 2026-12-01, each passed to the session as
#     speechConfig.voiceConfig.prebuiltVoiceConfig.voiceName as written there. "If you don't specify a response voice,
#     the default is Puck" (firebase.google.com/docs/ai-logic/live-api/configuration): a call here that names none
#     speaks in Puck, named, so its record says which.
OPENAI_VOICES = ("alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse", "marin", "cedar")
OPENAI_DEFAULT_VOICE = "marin"
GEMINI_VOICES = ("Zephyr", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe", "Autonoe",
                 "Enceladus", "Iapetus", "Umbriel", "Algieba", "Despina", "Erinome", "Algenib", "Rasalgethi",
                 "Laomedeia", "Achernar", "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird", "Zubenelgenubi",
                 "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat")
GEMINI_DEFAULT_VOICE = "Puck"
VOICES = OPENAI_VOICES               # the instance's own model's (MODEL is an OpenAI realtime model)
# The voice of a call that names none, on a setup that names none its model has: where it is one of the model's voices
# (default_voice). The voice an instance sets here that a model does not have leaves that model on its own default.
DEFAULT_VOICE = os.environ.get("HR_REALTIME_VOICE", OPENAI_DEFAULT_VOICE).strip() or OPENAI_DEFAULT_VOICE
MAX_TOOLS = 128                 # the provider's ceiling on a session's tools: a call over it is refused (tools_fit)
# A tool's description, its parameters, its answer, a call's page tools and the conversation a call continues have no
# length or count of ours. What the provider cannot take is refused before the call starts, naming its limit and the
# size asked (tools_fit, instructions_fit), never cut.
TOOLS_TOO_MANY = ("This call would carry {n} tools, and the voice model takes at most {most} in one session. Turn some of "
                  "the agent's tools off, or send fewer client_tools.")
# What a model takes of a session's instructions at most, in tokens: over it the provider drops the set-up whole and the
# model runs with none of it and no tools. The conversation a call continues goes there whole (instructions), so a call
# whose instructions are over it is refused (instructions_fit), naming both. A model not named here has no such check of
# ours: the voice service and its provider say what they refuse.
INSTRUCTIONS_TOKENS = {MODEL: 16_384}
INSTRUCTIONS_TOO_LONG = ("This call's instructions are longer than its model takes: about {asked} tokens, and the model takes "
                         "{most}: the agent's instructions, its skills and the conversation the call continues among them. "
                         "Start the call in a new task, or shorten the agent's instructions.")
SWEEP_EVERY_S = 60               # a call nobody hung up on the gateway's side ends within this of its limit
# A relayed call with a max_cost_usd is hung up once the tokens its harness has recorded reach it. Each sweep reads
# the harness's record of at most SPEND_CHECKS such calls (the ones read least lately first), each read given at
# most SPEND_READ_S, so a sweep stays short however many calls are open and however slow the harness is.
SPEND_CHECKS = 32
SPEND_READ_S = 5.0
END_CLAIM_S = 30 * 86400         # how long the claim that one replica meters a call is kept
HANG_UP_S = 300                  # how long a hang-up during a call's placing is remembered, longer than a placing takes
HUNG_UP = "This call was hung up while it was being placed."
KIND = "realtime"
METRIC = "media.usd"
LIVE, ENDED = "live", "done"
SID_PREFIX = "hrrt_"

# The one line every call adds to the harness's own instructions.
CALL_NOTE = ("This is a spoken call. Keep your answers short. Say so when you use a tool, and when an "
             "action waits for a person's approval.")
NOT_OPEN = "Voice calls are not turned on for this instance. Its operator sets HR_REALTIME=1 to serve them."
NOT_SET_UP = ("Voice calls need an Azure OpenAI connection with a realtime deployment, and this instance "
              "has none.")
ENDED_DETAIL = "This call has ended."

# Which provider carries a call: "harness" (a Realtime Harness relays it, the default) or "azure" (the browser
# and Azure, directly). The harness is reached by this gateway at HARNESS_URL and by the caller's device at
# HARNESS_PUBLIC_URL, a ws:// or wss:// address: a device connects to the harness itself, and the console's
# own port carries no WebSocket. A call of a realtime setup streams its conversation and keeps it turn by
# turn, which only a relayed call can: an instance set to "azure" places none (NEEDS_HARNESS).
PROVIDER = os.environ.get("HR_REALTIME_PROVIDER", "harness").strip().lower() or "harness"
HARNESS_URL = os.environ.get("HR_REALTIME_HARNESS_URL", "").strip().rstrip("/")
HARNESS_PUBLIC_URL = os.environ.get("HR_REALTIME_HARNESS_PUBLIC_URL", "").strip().rstrip("/")
# Where a device connects when no address of the harness's own is named: a path on this API's own base, which the console
# passes on to the harness beside it (ui/next.config.ts), on the port and behind the sign-in the console already has.
CONNECT_PATH = "/v1/realtime/connect"
HARNESS_NOT_SET_UP = ("Voice calls are set to run on a Realtime Harness, and this instance does not say where it "
                      "is: HR_REALTIME_HARNESS_URL and HR_REALTIME_HARNESS_KEY, and HR_REALTIME_HARNESS_PUBLIC_URL for one "
                      "that is not on this machine.")
NEEDS_HARNESS = ("Calls on this instance are set to go straight to the provider, which cannot show the call's "
                 "conversation as it happens. Its operator sets HR_REALTIME_PROVIDER=harness to place them.")
BASE_ONLY = "Calls are for Realtime setups."
CALL_BUSY = "A call is already live on this task."
TURN_BUSY = "This task is running a turn. Call once it has finished."
# The statuses of a harness's turn that are final: a turn is kept in the session's conversation once it has one.
TURN_FINAL = ("completed", "cancelled", "failed", "incomplete")
# What the harness says ended a call, as this gateway's reason for it (its own end route says "ended").
HARNESS_END_REASON = {"hangup": "hangup", "budget": "max_minutes", "device_lost": "device_lost",
                      "provider_closed": "provider_closed", "error": "error",
                      # Realtime Harness 0.4.8 on: a call whose setup drops none of its conversation (when_context_is_full
                      # end_call, the harness's default) ends so when the model's context is full; its error event says so
                      "context_full": "context_full",
                      # 0.4.19 on: a GPT-Live call whose brain model cannot be used at all; the voice said so first
                      "brain_refused": "brain_refused"}
# What the harness answers (0.4.8 on) for a session it has dropped, a finished one past its retention (410
# session_expired): it no longer holds it, as for 404. Read once, never asked again.
GONE = (404, 410)
FOLLOW_RETRY_MAX_S = 30.0        # the longest a follower waits before it reads the harness's events again
# A call's note (the skills it left out, and why) opens its thread as a turn of its own, under this id of the call's
# (turn_id): a harness's turns are named resp_..., so none is named this.
NOTICE_TURN = "notice"
# How many provider credentials one relayed call may be given, and how often. A connection asks for one: the first, the
# harness's replacements when the provider drops (it makes at most two), and on GPT-Live a new voice each time the caller
# cuts in while the old one still talks (Realtime Harness 0.4.2), which no fixed count covers. So the bound grows with
# the call: UPSTREAM_BASE, and UPSTREAM_PER_MINUTE more for every minute it has started. They come in bursts of at most
# UPSTREAM_BURST, the burst refilling one every UPSTREAM_PACE_S (a cut-in opens its new voice before it closes the old
# one, and a dropped connection's replacement may follow it at once). One asked for sooner than the burst allows WAITS
# for the next to refill (at most UPSTREAM_PACE_S) and is given then: never refused for its pace, because the voice
# service ends a call whose dropped connection's replacement is refused (Realtime Harness 0.4.2: a cut-in's refused new
# voice keeps the old one, a drop's has nothing to keep). Only past the count is it refused, 429.
UPSTREAM_BASE = 2
UPSTREAM_PER_MINUTE = 4
UPSTREAM_PACE_S = 2.0
UPSTREAM_BURST = 2
# A request that finds another holding the call's claim waits for it this long, a little at a time, before it is
# refused 409: a cut-in's new voice and a drop's replacement may ask together, and the first may be waiting its pace.
UPSTREAM_CLAIM_WAIT_S = 5.0
UPSTREAM_CLAIM_POLL_S = 0.05
pause = asyncio.sleep                                # the pace's wait (tests pass it on their clock)
claim_pause = asyncio.sleep                          # the wait for the claim, a little at a time
UPSTREAM_CLAIM_S = 30            # the most a claim on a call's credential count is held, should its holder die
MINT_CLAIM_S = 60                # the most a claim on a call's minting -> live commit is held, should its holder die
MINT_WRITE_S = 30                # the most a start that broke off waits, under that claim, for its write of "live" to end
# Dollars per million tokens, OpenAI's published Standard prices for gpt-realtime-2.1 (re-read 2026-12-02): what a
# relayed call is billed by, from the usage the provider reports for each turn. Text in 4.00, cached 0.40, out 24.00;
# audio in 32.00, cached 0.40, out 64.00; image in 5.00, cached 0.50. Azure's Global meters are the same figures.
USD_PER_M = {"text_in": 4.00, "audio_in": 32.00, "image_in": 5.00, "cached_in": 0.40, "cached_image_in": 0.50,
             "text_out": 24.00, "audio_out": 64.00}
# Gemini Live: Google's published paid-tier prices for gemini-3.8-live (aistudio.google.com/docs/pricing and the
# model's page, read 2026-11-30, re-read 2026-12-02): text in $0.75, audio in $3.00, image/video in $1.00, text out
# $4.50 (thinking tokens included), audio out $12.00 per million tokens. Google lists no cached price, and the model has no context caching: a cached
# token, should one be reported, is billed as a text token, never below what Google charges for it. Each turn's
# input is the whole context the model re-read that turn, which Google bills, and so is billed here.
GEMINI_MODEL = "gemini-3.8-live"
USD_PER_M_GEMINI = {"text_in": 0.75, "audio_in": 3.00, "image_in": 1.00, "cached_in": 0.75, "cached_image_in": 1.00,
                    "text_out": 4.50, "audio_out": 12.00}
# Google's own per-minute equivalents for the same model: audio in $0.005 and audio out $0.018 a minute, both
# directions full $0.023. The clock rate of a Gemini call (where no usage is read, and what a max_cost_usd's
# limit is first set by); a relayed call is billed by its tokens.
USD_PER_MIN_GEMINI = 0.023
# The realtime models a call can be placed on, and each one's prices: MODEL (the instance's, on Azure OpenAI)
# and Gemini Live. A setup whose model is one of these calls on it; any other setup calls on MODEL.
PRICES = {MODEL: USD_PER_M, GEMINI_MODEL: USD_PER_M_GEMINI}


def _pairs(name: str) -> dict[str, str]:
    """`a=b,c=d` in the environment as {a: b, c: d}; an entry without both halves is skipped."""
    out: dict[str, str] = {}
    for part in os.environ.get(name, "").split(","):
        key, _, val = part.partition("=")
        if key.strip() and val.strip():
            out[key.strip()] = val.strip()
    return out


# GPT-LIVE: a voice model that hands its reasoning to a second model, the brain, picked beside it. The voice only
# speaks and listens: what the caller asks is worked out by the setup's brain model (its `brain_model`), which holds the
# call's tools. The Realtime Harness runs both; this gateway gives it, per call, the voice's connection (`upstream`, as
# for every relayed call) and the brain's (`brain`: this gateway's model door and a credential good for that one call
# and its one model).
#   LIVE_MODEL: the GPT-Live model a call may be placed on.
#   LIVE_DEPLOYMENT: this instance's deployment of it, on the Azure OpenAI connection LIVE_INTEGRATION (the voice's own,
#     INTEGRATION, unless named). Unset: GPT-Live is not offered here.
#   LIVE_USD_PER_MIN: its clock rate. The provider counts a GPT-Live session in seconds, not tokens, at $0.05 a minute
#     active (developers.openai.com/api/docs/models/gpt-live-1, read 2026-12-19: "Active $0.05 minute", "Standby $0.02
#     minute", billed per second). Silence and the wait for the brain count as active there, so the clock bills them.
#   BRAIN_INTEGRATION: the Azure OpenAI connection, by name, the brains run on (the voice's own unless named). Only an
#     Azure connection on an Azure endpoint is taken, as for the voice (pick_integration).
#   BRAIN_DEPLOYMENTS: the brain models offered here, each to its deployment on that connection
#     ("gpt-6.1-sol=my-sol-deployment"). The voice service names the model; the door sends the deployment. Unset: no
#     brain, so no GPT-Live call.
LIVE_PREFIX = "gpt-live"
LIVE_MODEL = os.environ.get("HR_REALTIME_LIVE_MODEL", "gpt-live-1.2").strip() or "gpt-live-1.2"
LIVE_DEPLOYMENT = os.environ.get("HR_REALTIME_LIVE_DEPLOYMENT", "").strip()
LIVE_INTEGRATION = os.environ.get("HR_REALTIME_LIVE_INTEGRATION", "").strip() or INTEGRATION
LIVE_USD_PER_MIN = _env_float("HR_REALTIME_LIVE_USD_PER_MIN", 0.05)
# The voice's own count of its seconds is billed only while it keeps up with the call: a count more than this far behind
# the call's own time (a connection that dropped stops reporting its seconds) is stale, and the call is billed by the
# clock instead, never less than it ran. It covers the moments between the call's record and its session starting.
LIVE_STALE_S = _env_float("HR_REALTIME_LIVE_STALE_S", 60.0)
BRAIN_INTEGRATION = os.environ.get("HR_REALTIME_BRAIN_INTEGRATION", "").strip() or LIVE_INTEGRATION
BRAIN_DEPLOYMENTS = _pairs("HR_REALTIME_BRAIN_DEPLOYMENTS")
# The brain models offered besides those: each model, and the kinds of connection it was measured on as a brain, with the
# instance's own connection of that kind (Integrations). A model is added when, on that kind of connection, real calls
# used a tool and answered from what it gave back, and every answer said what it used. On any other kind it is not offered.
BRAINS_MEASURED: dict[str, frozenset[str]] = {
    **{m: frozenset({"azure-foundry"}) for m in ("gpt-6.1-sol", "gpt-6-luna")},
    **{m: frozenset({"vercel"}) for m in ("claude-opus-5.5", "claude-sonnet-5.5", "claude-haiku-5.5", "grok-4.7")}}
# how hard the brain thinks, as the voice service takes it: the setup's reasoning_effort when it is one of these, else
# the voice service's own (low: the caller is waiting on the line)
BRAIN_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
# the fields of an answer's request the voice service sends (Pipecat 1.19's Responses client, as the Realtime Harness sets
# it up), and the only ones the model door passes on: a gateway to many makers reads others that would undo what the
# call's credential fixes (another model or maker, a search or a plugin on the owner's account)
BRAIN_FIELDS = frozenset({"model", "input", "instructions", "stream", "store", "tools", "reasoning", "include",
                          "temperature", "top_p", "max_output_tokens"})
BRAIN_API = "responses"           # the brain is asked on the Responses API: a reasoning model takes tools and an effort there
# the brain's tokens, read by the model door off each of its answers (app._brain_door), each billed as a typed turn's
# tokens are (llm.<model>.<kind>, by the thousand), with input_tokens FRESH input, the cached part its own row
BRAIN_COUNTED = (("input_tokens", "input_1k"), ("output_tokens", "output_1k"), ("cache_read_tokens", "cache_read_1k"))
LIVE_PROVIDER = "openai-live"     # the voice connection's wire, as the voice service's upstream answer names it
# At most this many of one call's voice connections are open on the gateway's relay at once: a cut-in opens its new one
# before it closes the old, and one more for a socket the voice service has left that has not closed yet.
LIVE_OPEN_MAX = 3
LIVE_NOT_SET_UP = ("Calls on GPT-Live need an Azure OpenAI connection with a deployment of gpt-live-1.2, and a brain model "
                   "that a connection here serves. Add them on the Integrations page.")
BRAIN_UNREAD = ("This call has to end now: the brain model it thinks with does not report what it uses. Another brain model "
                "can be chosen in the agent's settings.")
BRAIN_NEEDED = ("This agent's voice model hands its thinking to a brain model, and the agent has none. Choose its brain "
                "model (brain_model) in the agent's settings.")
BRAIN_NOT_HERE = "Only a harness on the realtime base takes a brain model."
BRAIN_SAID = "brain_model names one model, as text."
LIVE_TYPED_REFUSED = ("GPT-Live takes calls only: its voice speaks and listens, and a typed message has no voice to "
                      "answer it. Call this agent, or type on another realtime model.")
GEMINI_NOT_SET_UP = ("Calls on a Gemini Live model need a Google AI Studio connection with an API key, and this "
                     "instance has none.")
GEMINI_HOST = "generativelanguage.googleapis.com"
# the Live API's WebSocket method an ephemeral token opens (the key's own method takes only a key)
GEMINI_LIVE_URL = (f"wss://{GEMINI_HOST}/ws/google.ai.generativelanguage.v1beta.GenerativeService."
                   "BidiGenerateContentConstrained")

# GEMINI LIVE ON GOOGLE CLOUD (Vertex AI), for an instance whose calls must be processed in one place: at the location `eu`
# Google processes a call inside the European Union, which the Gemini API (a Google AI Studio key) does not promise.
#   VERTEX_PROJECT, VERTEX_LOCATION: the Google Cloud project and the location (`eu`, `us`, or a region). With both set
#     every Gemini Live call here runs there and nowhere else: a Google AI Studio connection is never used instead, and a
#     sign-in that fails is a call refused. With neither, Gemini Live is the Gemini API's, as before.
# Google Cloud mints no credential of a call's reach (its access token is the account's), so, as for GPT-Live, the voice
# service opens this gateway's relay (app.realtime_live) with a token for one connection, and the relay signs in.
VERTEX_PROJECT = os.environ.get("HR_REALTIME_VERTEX_PROJECT", "").strip()
VERTEX_LOCATION = os.environ.get("HR_REALTIME_VERTEX_LOCATION", "").strip().lower()
VERTEX_PROVIDER = "gemini-vertex"      # the voice connection's wire, as the voice service's upstream answer names it (0.4.17)
VERTEX_PATH = "/ws/google.cloud.aiplatform.v1.LlmBidiService/BidiGenerateContent"
VERTEX_NOT_SET_UP = ("Calls on a Gemini Live model run on Google Cloud here, and this instance's sign-in to it is not "
                     "working. Check HR_REALTIME_VERTEX_PROJECT, HR_REALTIME_VERTEX_LOCATION and the Google Cloud credentials.")
VERTEX_TYPED_REFUSED = ("This instance takes calls only on Gemini Live: a typed message on it would not stay in the "
                        "place its calls are processed. Call this agent, or type on another realtime model.")
_VERTEX_PROJECT = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
_VERTEX_LOCATION = re.compile(r"^(eu|us|[a-z]+-[a-z]+[0-9]+)$")

clock = time.time                                     # tests move it


def _upstream_allowed(v: dict) -> int:
    """How many provider credentials the call `v` may have been given by now: UPSTREAM_BASE, and UPSTREAM_PER_MINUTE for
    each minute it has started (at least one), from when its record was made."""
    started = max(1, math.ceil(max(clock() - _f(v.get("created_at")), 0.0) / 60.0))
    return UPSTREAM_BASE + UPSTREAM_PER_MINUTE * started
sleep = asyncio.sleep                                 # tests: a follower's wait before it reads the harness again
transport: httpx.AsyncBaseTransport | None = None     # tests: the provider's API

_SID_RE = re.compile(r"^hrrt_[0-9a-f]{32}$")
_TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_CLIENT_TOOL_NAME = re.compile(r"^page_[A-Za-z0-9_-]{1,59}$")
_AZURE_HOSTS = (".openai.azure.com", ".cognitiveservices.azure.com", ".services.ai.azure.com")


def enabled() -> bool:
    """Whether this instance serves voice calls (the switch)."""
    return ENABLED


def is_gemini(model: str) -> bool:
    return str(model or "").strip().lower().startswith("gemini-")


def is_live(model: str) -> bool:
    """A GPT-Live model: a voice that hands its reasoning to a brain model (the voice service's live.is_live)."""
    return str(model or "").strip().lower().startswith(LIVE_PREFIX)


def vertex_on() -> bool:
    """Whether Gemini Live runs on Google Cloud here. Either name set is the wish; a name that is missing or is not one
    Google Cloud has refuses calls (vertex_target), and never falls back to the Gemini API."""
    return bool(VERTEX_PROJECT or VERTEX_LOCATION)


def vertex_target(model: str) -> tuple[str, str]:
    """(the Live API's address at VERTEX_LOCATION, the model as Google Cloud names it)."""
    if not (_VERTEX_PROJECT.match(VERTEX_PROJECT) and _VERTEX_LOCATION.match(VERTEX_LOCATION) and model in PRICES
            and is_gemini(model)):
        raise ProviderError(503, VERTEX_NOT_SET_UP)
    host = (f"aiplatform.{VERTEX_LOCATION}.rep.googleapis.com" if VERTEX_LOCATION in ("eu", "us")
            else f"{VERTEX_LOCATION}-aiplatform.googleapis.com")
    return (f"wss://{host}{VERTEX_PATH}",
            f"projects/{VERTEX_PROJECT}/locations/{VERTEX_LOCATION}/publishers/google/models/{model}")


def relayed_live(model: str) -> bool:
    """Whether a call's voice connections are this gateway's relay: GPT-Live, and Gemini Live on Google Cloud."""
    return is_live(model) or (is_gemini(model) and vertex_on())


def live_on() -> bool:
    """Whether this instance serves GPT-Live calls: wherever it serves calls. Its deployment is the connection's
    (live_deployment), and whether a call can be placed now is the connection's to say (app._realtime_live_ready)."""
    return enabled()


def placeable(model: str) -> bool:
    """Whether a call can be placed on `model` here at all: a model whose tokens are priced (PRICES), or LIVE_MODEL where
    this instance serves it (its voice is billed by its seconds, LIVE_USD_PER_MIN, never by PRICES)."""
    return model in PRICES or (model == LIVE_MODEL and live_on())


def call_model(hv: dict | None, asked: str | None = None) -> str:
    """The realtime model a call runs: the one the call asked for (SessionBody.model, which the route has checked
    this instance serves), else the setup's own when it is one a call can be placed on (placeable), else the
    instance's MODEL. A model asked for that no call can be placed on is refused (model_unavailable), never
    swapped for another: the caller said which model the call is on."""
    a = str(asked or "").strip()
    if a:
        if not placeable(a):
            raise _err(422, "model_unavailable", model_unavailable(a), "model")
        return a
    m = str((hv or {}).get("default_model") or "").strip()
    return m if placeable(m) else MODEL


def brain_of(hv: dict | None) -> str:
    """The brain model a setup names (`brain_model` on its record), "" for none."""
    return str((hv or {}).get("brain_model") or "").strip()


def brain_effort(level) -> str:
    """The setup's reasoning_effort as the brain takes it (BRAIN_EFFORTS), "" to leave the voice service's own."""
    e = str(level or "").strip().lower()
    return e if e in BRAIN_EFFORTS else ""


def brain_appends_tools(provider: str, base_url: str, model: str) -> bool:
    """Whether a brain is given the tools its servers add during a call at the end of what it already has (the voice
    service's appends_tools): an OpenAI model on Azure OpenAI or on OpenAI itself, which take them so. Any other maker or
    gateway might pass over such an item without a word, so there the whole list is sent again."""
    if not str(model or "").lower().startswith("gpt-"):
        return False
    kind = str(provider or "").lower()
    if kind.startswith("azure"):
        return bool(azure_host(base_url))
    try:
        u = urllib.parse.urlsplit(base_url or "")
    except ValueError:
        return False
    return kind == "openai" and u.scheme == "https" and (u.hostname or "").lower() == "api.openai.com"


# the kinds of item the voice service puts in an answer's `input`: what was said, a call of a tool and its result, the
# model's own reasoning handed back, and the tools added during the call. A message may come without a type.
BRAIN_ITEMS = frozenset({"message", "function_call", "function_call_output", "reasoning", "additional_tools"})


# how deep a brain's request may be nested. A tool's inputs are its deepest part, and no real one comes near this.
BRAIN_DEPTH = 100


def brain_depth_ok(doc) -> bool:
    """Whether a request is nested no deeper than BRAIN_DEPTH. Read level by level, not by a function calling itself: a
    body nested past what the interpreter allows is refused like any other the voice service does not send."""
    level, depth = [doc], 0
    while level:
        if depth > BRAIN_DEPTH:
            return False
        level = [v for part in level for v in (part.values() if isinstance(part, dict) else part)
                 if isinstance(v, (dict, list))]
        depth += 1
    return True


def _functions(tools) -> bool:
    return isinstance(tools, list) and all(isinstance(t, dict) and t.get("type") == "function" for t in tools)


def _names_tools(part) -> bool:
    """Whether `tools` stands anywhere in a part of an item (one brain_depth_ok let through)."""
    if isinstance(part, dict):
        return "tools" in part or any(_names_tools(v) for v in part.values())
    return isinstance(part, list) and any(_names_tools(v) for v in part)


def brain_tools_ok(doc: dict) -> bool:
    """Whether an answer's request holds only what the voice service sends: items of its own kinds (BRAIN_ITEMS), and
    functions as the only tools, in `tools` and in the items that add some during the call. A provider's own tools (a
    search, a remote server) would run on this instance's account outside the call's tools."""
    if not brain_depth_ok(doc):
        return False
    if doc.get("tools") is not None and not _functions(doc["tools"]):
        return False
    said = doc.get("input")
    if said is None or isinstance(said, str):
        return True
    if not isinstance(said, list):
        return False
    for item in said:
        if not isinstance(item, dict):
            return False
        kind = item.get("type", "message" if "role" in item else None)
        if not isinstance(kind, str) or kind not in BRAIN_ITEMS:
            return False
        rest = item
        if kind == "additional_tools":
            if not _functions(item.get("tools")):
                return False
            rest = {k: v for k, v in item.items() if k != "tools"}
        if _names_tools(rest):
            return False
    return True


def brain_unavailable(model: str) -> str:
    """What a setup or a call naming a brain model this instance does not offer is told (422 model_unavailable)."""
    return (f"Model '{model[:80]}' is not available as a brain model here. GET /v1/models lists the brain models each of "
            "the realtime base's models takes (brains).")


# ── when the model's context is full (Realtime Harness 0.4.8 and 0.4.9) ─────────────────────────
# What a call does when its conversation fills its model's window: the harness's `when_context_is_full`, the setup's own
# choice, exactly one of these two. `end_call` (the harness's default) drops nothing, and a call whose context is full
# ends with reason `context_full`; `drop_oldest` has the harness drop the oldest of the conversation and go on. A setup
# that names none sends nothing, and the harness keeps its own way. The source is the setup (a harness of the realtime
# base) and nothing else: never a number this gateway keeps per model.
CONTEXT_FULL = ("end_call", "drop_oldest")
CONTEXT_FULL_SAID = 'when_context_is_full is "end_call" or "drop_oldest".'
CONTEXT_FULL_NOT_HERE = "Only a harness on the realtime base takes when_context_is_full."


def context_full_valid(asked) -> str | None:
    """A setup write's when_context_is_full: exactly "end_call" or "drop_oldest", None for none; anything else (another
    word, a different case, a number) is refused 422 naming both, never read as one of them."""
    if asked is None:
        return None
    if isinstance(asked, str) and asked in CONTEXT_FULL:
        return asked
    raise _err(422, "invalid_input", CONTEXT_FULL_SAID, "when_context_is_full")


def context_full_of(hv: dict | None) -> str:
    """The setup's when_context_is_full as its record keeps it, "" for none (then nothing is sent)."""
    v = str((hv or {}).get("when_context_is_full") or "")
    return v if v in CONTEXT_FULL else ""


# The sizes of a call's context a setup on the realtime base may give (Realtime Harness 0.4.9): the harness's fields of
# these names, each a whole number, sent beside when_context_is_full, each only when the setup gives it (null or left
# out: not given, nothing sent, the harness keeps its own). A harness before 0.4.9 ignores them (fields it does not
# know). Field -> (the name a read shows it by, camelCase as the setup's other fields; the least; the most, None for no
# most):
#   context_window_tokens: the model's window as the harness counts it, in tokens; 0 is not given.
#   context_reserve_percent: the share of the window kept free for what comes next (the harness's default 20).
#   context_target_percent: the share a drop_oldest call drops down to when it drops (its default 60); with the reserve,
#     at most 100: the target is at most 100 minus the reserve, each read as its default when the setup gives none.
# One more field is one more entry here and one more field on app.HarnessBody: validated, stored, read, versioned and
# sent as these are, with nothing else to write.
CONTEXT_SIZES = {"context_window_tokens": ("contextWindowTokens", 0, None),
                 "context_reserve_percent": ("contextReservePercent", 1, 99),
                 "context_target_percent": ("contextTargetPercent", 1, 99)}
CONTEXT_RESERVE, CONTEXT_TARGET = "context_reserve_percent", "context_target_percent"
CONTEXT_DEFAULTS = {CONTEXT_RESERVE: 20, CONTEXT_TARGET: 60}       # the harness's own, for one the setup leaves unset
CONTEXT_SIZES_NOT_HERE = "Only a harness on the realtime base takes {field}."
CONTEXT_PAIR_SAID = ("context_target_percent is at most 100 minus context_reserve_percent: with a reserve of {reserve}, at "
                     "most {most}.")


def context_size_said(field: str) -> str:
    """The words a refused context size `field` is refused in."""
    _shown, least, most = CONTEXT_SIZES[field]
    if most is None:
        return f"{field} is a whole number of tokens, {least} or more ({least}: not given)."
    return f"{field} is a whole number from {least} to {most}."


def context_size_valid(asked, field: str) -> int | None:
    """A setup write's context size `field`: a whole number within its range (CONTEXT_SIZES; the window's 0 is not given);
    None for null. Anything else (out of range, a fraction, a string, true or false) is refused 422 naming the field,
    never read as a number."""
    if asked is None:
        return None
    _shown, least, most = CONTEXT_SIZES[field]
    if isinstance(asked, bool) or not isinstance(asked, int) or asked < least or (most is not None and asked > most):
        raise _err(422, "invalid_input", context_size_said(field), field)
    return asked


def context_pair_valid(reserve: int | None, target: int | None, field: str) -> None:
    """The reserve and the target a setup would have together (each the harness's default when it gives none): the target
    at most 100 minus the reserve, else 422 naming `field` (the one the write named)."""
    r = reserve or CONTEXT_DEFAULTS[CONTEXT_RESERVE]
    t = target or CONTEXT_DEFAULTS[CONTEXT_TARGET]
    if t > 100 - r:
        raise _err(422, "invalid_input", CONTEXT_PAIR_SAID.format(reserve=r, most=100 - r), field)


def context_sizes_of(hv: dict | None) -> dict[str, int]:
    """The setup's context sizes as its record keeps them: {field: value} for each it gives, {} for none. A kept value
    outside its range reads as none (nothing is sent for it)."""
    out: dict[str, int] = {}
    for field, (_shown, least, most) in CONTEXT_SIZES.items():
        raw = str((hv or {}).get(field) or "").strip()
        if raw.isdigit() and max(least, 1) <= int(raw) and (most is None or int(raw) <= most):
            out[field] = int(raw)
    return out


def context_settings_of(hv: dict | None) -> dict:
    """What the setup says of its model's context, as the harness's own fields take them: when_context_is_full and each
    size it gives, {} for none. A call's set-up sends them in its harness block; a typed turn on the setup runs with them
    too (app._resp_execute, runner/realtime_driver.py), so a call and a typed turn of one setup have one configuration."""
    full = context_full_of(hv)
    return {**({"when_context_is_full": full} if full else {}), **context_sizes_of(hv)}


def model_unavailable(model: str) -> str:
    """What a call placed on a model this instance cannot call on is told (422 model_unavailable)."""
    return (f"Model '{model[:80]}' is not available for calls on this instance: it is not one of the realtime "
            "base's models, or no connected provider serves it. GET /v1/models lists the realtime base's models, "
            "each marked available or not.")


def usd_per_min(model: str) -> float:
    """The clock rate of a call on `model`: Google's per-minute figure for Gemini Live, the provider's for GPT-Live's
    voice (LIVE_USD_PER_MIN), else USD_PER_MIN."""
    if is_live(model):
        return LIVE_USD_PER_MIN
    return USD_PER_MIN_GEMINI if is_gemini(model) else USD_PER_MIN


def _plain_error(status: int, code: str, message: str, param: str | None = None,
                 detail: dict | None = None) -> HTTPException:
    return HTTPException(status, message)


# The gateway's protocol error (app.uhp_error), installed by the app; a plain HTTPException without it.
error: typing.Callable[..., HTTPException] = _plain_error


def _err(status: int, code: str, message: str, param: str | None = None, detail: dict | None = None) -> HTTPException:
    return error(status, code, message, param, detail) if detail is not None else error(status, code, message, param)


# ── voices ───────────────────────────────────────────────────────────────────────────────────────
def voices(model: str) -> tuple[str, ...]:
    """The voices a call on `model` can speak in, as its vendor names them, in the vendor's order: Gemini Live's for a
    Gemini model, OpenAI's for every other (the realtime base's other models are OpenAI's)."""
    return GEMINI_VOICES if is_gemini(model) else OPENAI_VOICES


def voice_named(name: str | None, model: str) -> str:
    """`name` as `model`'s vendor writes it ("Cedar" is cedar, "puck" is Puck) when it is one of that model's voices;
    else ""."""
    n = str(name or "").strip().lower()
    return next((v for v in voices(model) if v.lower() == n), "") if n else ""


def default_voice(model: str) -> str:
    """The voice of a call on `model` that neither it nor its setup chose: the instance's (HR_REALTIME_VOICE) where
    the model has it, else the vendor's own default for it (OpenAI: marin; Gemini Live: Puck)."""
    return voice_named(DEFAULT_VOICE, model) or (GEMINI_DEFAULT_VOICE if is_gemini(model) else OPENAI_DEFAULT_VOICE)


def voice_label(voice: str) -> str:
    """A voice as a person reads it: its vendor's name, capitalised (marin is Marin; Puck stays Puck)."""
    v = str(voice or "")
    return v[:1].upper() + v[1:]


def voice_catalog(model: str) -> list[dict]:
    """`model`'s voices as the model catalog lists them (GET /v1/models, /v1/bases): {id, label, default} each, `id`
    the value a call's and a setup's `voice` takes."""
    d = default_voice(model)
    return [{"id": v, "label": voice_label(v), "default": v == d} for v in voices(model)]


def voice_unavailable(voice: str, model: str) -> str:
    """What a voice the model does not have is told (422 voice_unavailable, `param: voice`)."""
    return (f"'{str(voice)[:40]}' is not one of {str(model)[:80]}'s voices. It speaks in: "
            + ", ".join(voices(model)) + ".")


def voice_of(asked: str | None, model: str = "", setup: str | None = None) -> str:
    """The voice a call on `model` speaks in: the one it asked for, which must be one of the model's voices (any case;
    anything else is refused 422 `voice_unavailable` naming `voice`, with the model's voices in `detail.available`),
    else the setup's own when the model has it, else default_voice(model). A setup's voice the model does not have
    (one chosen for another model) is passed over, never refused: the call is on the model it asked for."""
    m = model or MODEL
    a = str(asked or "").strip()
    if a:
        v = voice_named(a, m)
        if not v:
            raise _err(422, "voice_unavailable", voice_unavailable(a, m), "voice",
                       {"model": m, "available": list(voices(m))})
        return v
    return voice_named(setup, m) or default_voice(m)


# ── the languages the caller speaks ──────────────────────────────────────────────────────────────
# What the caller says reaches the model as audio, and the model understands it in whatever language it is said. The
# words on screen are another matter: they are Gemini Live's own transcript of the caller, and with nothing to go on it
# guesses the language of each line, so a short one can come out in another language (measured on gemini-3.8-live: an
# English caller's "Perfect, thanks for confirming everything" came out as "perfecto Gracias. Por confirmar todo.").
# So a call may say the languages its caller speaks (SessionBody.languages: the console sends the device's, as it
# sends its time zone), and a Realtime Harness (0.2.5 and later) hands them to Gemini Live as
# inputAudioTranscription.languageCodes: a hint, which a caller speaking another language still overrides. An OpenAI
# call is given none: its transcription takes one firm `language`, and a device's language is not always the one its
# caller speaks. The rule for a code is the harness's own (realtime_harness.config.languages_of), so what is handed on
# is what it takes.
_LANGUAGE = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*")
# Every language a call names is handed on, in its order: the Realtime Harness takes as many (a Gemini Live call's
# transcript is asked for in each), and none is dropped. What a request may send at all, read before any code is: a
# device lists a handful of languages, so a list longer than this, a string longer than this, or a code longer than any
# real one is refused whole. Without these bounds a
# single request naming 100,000 distinct codes held the event loop for seconds (CAT and HR2, 2026-12-03).
MAX_LANGUAGE_ITEMS = 32
MAX_LANGUAGES_TEXT = 512
MAX_LANGUAGE_CODE = 35


def languages_of(value) -> list[str]:
    """Languages as a list of BCP-47 codes, or one string of them separated by commas: each kept as written, once, in
    order; an empty one skipped. A code that is not one raises ValueError naming it, so a typo is never handed on; so
    do more than MAX_LANGUAGE_ITEMS of them, a string longer than MAX_LANGUAGES_TEXT, or a code longer than
    MAX_LANGUAGE_CODE, each checked before the codes are read one by one."""
    if isinstance(value, str):
        if len(value) > MAX_LANGUAGES_TEXT:
            raise ValueError(f"languages is at most {MAX_LANGUAGES_TEXT} characters.")
        items = value.split(",")
    else:
        items = value or []
    if not isinstance(items, (list, tuple)):
        raise ValueError("languages is a list of language codes such as en-US.")
    if len(items) > MAX_LANGUAGE_ITEMS:
        raise ValueError(f"languages names at most {MAX_LANGUAGE_ITEMS} codes; this names {len(items)}.")
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item is None:
            continue
        if not isinstance(item, str) or len(item) > MAX_LANGUAGE_CODE + 64:
            raise ValueError("each language is a code such as en-US or es.")
        code = item.strip()
        if not code:
            continue
        if len(code) > MAX_LANGUAGE_CODE or not _LANGUAGE.fullmatch(code):
            raise ValueError(f"'{code[:40]}' is not a language code such as en-US or es.")
        if code not in seen:
            seen.add(code)
            out.append(code)
    return out


def call_languages(asked) -> list[str]:
    """The languages a call says its caller speaks (SessionBody.languages), every one of them, in order; [] for none. A
    code that is not one, or more than MAX_LANGUAGE_ITEMS, is refused 422 `invalid_input` naming `languages`, before
    anything is made; none is dropped."""
    try:
        return languages_of(asked)
    except ValueError as e:
        raise _err(422, "invalid_input", str(e), "languages") from None


# ── the request bodies ───────────────────────────────────────────────────────────────────────────
class SessionBody(BaseModel):
    # the session (task) of this setup the call continues; none: the call starts a new one
    session_id: str | None = None
    # a reply (response id) of one of this setup's tasks: the call starts a new task branched from it, as a typed
    # branch is made (the files as they stood when it ended, and the conversation up to it), and goes on from there.
    # Not with session_id
    branch_from: str | None = None
    # the realtime model this call runs on, one of the realtime base's that this instance serves; none: the setup's
    # own (call_model). Each call of a task may name its own, as each typed turn may: a call continuing a task on
    # another model starts from what was said in it all the same
    model: str | None = None
    # the caller's IANA time zone ("America/Los_Angeles"), so the model is told the date and time where the caller
    # is (now_line); one this instance does not know, or none, is UTC
    time_zone: str | None = None
    # the languages the caller speaks, as their device lists them (BCP-47, the most likely first; a list or one
    # comma-separated string), a hint for the transcript of what they say on a Gemini Live call (call_languages: the
    # first 8, a code that is not one refused); none: each line's language is detected
    languages: list | str | None = None
    # the voice this call speaks in, one of its model's (voices; any case); none: the setup's own where the model has
    # it, else the model's default (voice_of). One the model does not have is refused before anything is made
    voice: str | None = None
    max_minutes: int | None = None
    max_cost_usd: float | None = None
    metadata: dict | None = None
    # function tools the caller's own page runs (creating a company by voice): put in the call's tools at the
    # mint, beside the harness's, and never run here (client_tools_of)
    client_tools: list | None = None


class ToolCallBody(BaseModel):
    call_id: str
    name: str
    arguments: str | dict = "{}"


# ── the provider interface ───────────────────────────────────────────────────────────────────────
MEMORIES_PATH = "/v1/mcp/memories"      # where this gateway serves a call its memory tools


class MemoryClosed(Exception):
    """Whom a call is for could not be written on its record, so it is given no memory: neither the section nor the tools,
    which would otherwise reach the memory everybody shares (Ports.memory)."""


@dataclasses.dataclass(frozen=True)
class CallSpec:
    """What a call is: the harness's instructions, its tools as function definitions, the voice, and
    how long it may last. Provider-neutral: every adapter takes the same one."""
    instructions: str
    tools: list[dict]
    voice: str
    max_minutes: float               # how long the call may last: its max_minutes, or less under a max_cost_usd
    # for a provider that carries the call itself (runs_tools): the gateway's own ids for it, and the MCP
    # servers it reaches the call's tools at, each {name, url, headers}
    session_id: str = ""
    harness_id: str = ""
    harness_name: str = ""
    servers: tuple = ()
    model: str = ""                  # the call's realtime model (call_model); "" is the provider's own
    # how long the harness waits for one of the call's tools, when the call needs longer than the harness's own
    # default: a call that offers run_command (Ports.shell). None leaves the harness's.
    tool_timeout_seconds: float | None = None
    # the languages the caller speaks, the most likely first (call_languages); () leaves the language of each line to
    # be detected
    languages: tuple[str, ...] = ()
    # whether the model may put a question on the caller's screen during the call (the harness's askUser, UHP Tasks
    # §3.2.2): a harness that carries the call offers its ask_user only when this is true
    ask_user: bool = True
    # a GPT-Live call's brain, as the voice service's create body takes it: {base_url, api_key, model, api,
    # reasoning_effort?} (Service.create, Ports.brain). None on every other call, which is created exactly as before.
    brain: dict | None = None
    # the setup's when_context_is_full (context_full_of): sent in a call's harness block only when the setup names one
    when_context_is_full: str = ""
    # the setup's context sizes (context_sizes_of), each (name, value): sent in the call's harness block beside
    # when_context_is_full, only those the setup gives. () sends none.
    context_sizes: tuple = ()


@dataclasses.dataclass(frozen=True)
class Minted:
    client_secret: str               # handed to the caller once, never stored or logged
    expires_at: float                # epoch seconds: the secret starts no call after this
    webrtc_url: str                  # where the device connects: its SDP offer (webrtc), or its socket (websocket)
    deployment: str
    model: str
    voice: str
    ref: dict = dataclasses.field(default_factory=dict)   # the provider's own ids for end/usage; no secret
    transport: str = "webrtc"        # how the device connects there


@dataclasses.dataclass(frozen=True)
class Usage:
    usd: float                       # what the call cost at the provider's price
    detail: dict = dataclasses.field(default_factory=dict)


class ProviderError(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status, self.text = status, text


class Provider(typing.Protocol):
    name: str
    # True: the provider carries the call and runs its tools itself, at the servers in the CallSpec. The tool
    # calls route then runs nothing for the call, and a caller's page tools cannot join it.
    runs_tools: bool

    async def mint(self, spec: CallSpec) -> Minted: ...

    async def end(self, ref: dict) -> None: ...

    async def usage(self, ref: dict) -> Usage | None: ...

    async def transcript(self, ref: dict) -> list[dict] | None:
        """The call's turns once it has ended, as response objects (input: what the person said, output: the
        model's tool calls and what it said); None from a provider that does not know."""


# ── Azure OpenAI ─────────────────────────────────────────────────────────────────────────────────
def azure_host(url: str) -> str:
    """The resource's host when `url` is one of Azure's AI endpoints over https, else ""."""
    try:
        u = urllib.parse.urlsplit((url or "").strip())
    except ValueError:
        return ""
    host = (u.hostname or "").lower()
    ok = u.scheme == "https" and any(host.endswith(h) and len(host) > len(h) for h in _AZURE_HOSTS)
    return host if ok else ""


_ENTRA_FIELDS = ("tenant_id", "client_id", "client_secret")


def signs_in_with_entra(cfg: dict) -> bool:
    return str((cfg or {}).get("auth") or "").strip().lower() == "entra"


def has_credential(cfg: dict) -> bool:
    """A key, or for a connection that signs in with Microsoft Entra its three sign-in fields."""
    if signs_in_with_entra(cfg):
        return all(str(cfg.get(f) or "").strip() for f in _ENTRA_FIELDS)
    return bool(str((cfg or {}).get("api_key") or "").strip())


def deployment_of(integ: dict, model: str, fallback: str = "") -> str:
    """The name of the deployment that serves `model` on this connection: the connection's own model
    row for it, else `fallback`, else the model's name."""
    for row in integ.get("models") or []:
        if isinstance(row, dict) and str(row.get("canonical") or "").strip() == model:
            pid = str(row.get("provider_id") or "").strip()
            if pid:
                return pid
    return fallback or model


def live_deployment(integ: dict) -> str:
    """The deployment of LIVE_MODEL on this connection: its own model row, else HR_REALTIME_LIVE_DEPLOYMENT, else the
    model's name, as for MODEL."""
    return deployment_of(integ, LIVE_MODEL, LIVE_DEPLOYMENT)


def pick_integration(integrations: list[dict], name: str = "") -> dict | None:
    """The Azure OpenAI connection a call is minted on: the one named, else the first enabled Azure
    connection (`azure` or `azure-foundry`) with a credential and an Azure endpoint."""
    for integ in integrations or []:
        if not isinstance(integ, dict) or integ.get("enabled") is False:
            continue
        if name and str(integ.get("name") or "") != name:
            continue
        provider = str(integ.get("provider") or "").strip().lower()
        if provider not in ("azure", "azure-foundry"):
            continue
        cfg = integ.get("config") or {}
        if not has_credential(cfg):
            continue
        if azure_host(str(cfg.get("base_url") or "")):
            return integ
    return None


def session_body(spec: CallSpec, deployment: str, transcribe: str, ttl_s: int) -> dict:
    """The client-secret request (POST /openai/v1/realtime/client_secrets, GA, no api-version): the
    session the browser's call will run, fixed here so the browser cannot choose its own."""
    audio_in: dict = {"turn_detection": {"type": "server_vad", "create_response": True, "interrupt_response": True}}
    if transcribe:
        audio_in["transcription"] = {"model": transcribe}
    session: dict = {"type": "realtime", "model": deployment, "instructions": spec.instructions,
                     "output_modalities": ["audio"],
                     "audio": {"input": audio_in, "output": {"voice": spec.voice}}}
    if spec.tools:
        session["tools"] = spec.tools
        session["tool_choice"] = "auto"
    return {"expires_after": {"anchor": "created_at", "seconds": int(ttl_s)}, "session": session}


class AzureRealtime:
    """Azure OpenAI's realtime API on the instance's Azure OpenAI connection, read from the
    instance's connections at every mint (a rotated key is used at once). The key is sent to Azure's
    own hosts only, in the `api-key` header, and appears in no answer, record or line.

    A connection that signs in with Microsoft Entra holds no key. `sign_in` (the gateway's own, which
    keeps a token until it ages) turns the connection into a token, sent as a Bearer in the key's
    place. Without `sign_in` such a connection cannot be used and the mint says so."""

    name = "azure"
    runs_tools = False

    def __init__(self, integrations: typing.Callable[[], typing.Awaitable[list[dict]]], *, integration: str = "",
                 deployment: str = "", model: str = "", transcribe: str | None = None, ttl_s: int = 0,
                 sign_in: typing.Callable[[dict], typing.Awaitable[str]] | None = None):
        self._integrations = integrations
        self._sign_in = sign_in
        self.integration = integration or INTEGRATION
        self.deployment = deployment or DEPLOYMENT
        self.model = model or MODEL
        self.transcribe = TRANSCRIBE if transcribe is None else transcribe
        self.ttl_s = ttl_s or SECRET_TTL_S

    async def _conn(self, name: str | None = None) -> tuple[str, dict, str]:
        """The resource's host, the one credential header, and the deployment's name, on the connection `name` names
        (the voice's own, `integration`, when none is given)."""
        integ = pick_integration(await self._integrations(), self.integration if name is None else name)
        if not integ:
            raise ProviderError(503, NOT_SET_UP)
        cfg = integ.get("config") or {}
        host = azure_host(str(cfg.get("base_url") or ""))
        deployment = deployment_of(integ, self.model, self.deployment)
        if not signs_in_with_entra(cfg):
            return host, {"api-key": str(cfg.get("api_key") or "").strip()}, deployment
        if not self._sign_in:
            raise ProviderError(503, NOT_SET_UP)
        try:
            token = await self._sign_in({**cfg, "provider": integ.get("provider")})
        except HTTPException as e:
            # the gateway's sign-in words its own refusals for the person who fixes the connection,
            # and none of them carries the secret or a token
            raise ProviderError(503 if e.status_code == 401 else 502, str(e.detail)) from None
        return host, {"authorization": f"Bearer {token}"}, deployment

    async def mint(self, spec: CallSpec) -> Minted:
        host, credential, deployment = await self._conn()
        url = f"https://{host}/openai/v1/realtime/client_secrets"
        body = session_body(spec, deployment, self.transcribe, self.ttl_s)
        try:
            async with httpx.AsyncClient(transport=transport, timeout=15.0) as c:
                r = await c.post(url, json=body, headers={**credential, "content-type": "application/json"})
        except httpx.HTTPError as e:
            raise ProviderError(502, f"The voice service could not be reached ({type(e).__name__}).") from None
        if r.status_code >= 400:
            # Azure's own error code, never its body: a message can quote the request, never our key, but
            # what a caller needs is whether to try again
            try:
                code = str(((r.json() or {}).get("error") or {}).get("code") or "")[:64]
            except ValueError:
                code = ""
            raise ProviderError(502 if r.status_code >= 500 or r.status_code == 429 else 503,
                                f"The voice service refused to start the call (HTTP {r.status_code}"
                                + (f", {code}" if code else "") + ").")
        try:
            doc = r.json()
        except ValueError:
            doc = {}
        secret = str((doc or {}).get("value") or "")
        if not secret:
            raise ProviderError(502, "The voice service answered without a client secret.")
        try:
            expires = float(doc.get("expires_at") or 0) or clock() + self.ttl_s
        except (TypeError, ValueError):
            expires = clock() + self.ttl_s
        sess = doc.get("session") if isinstance(doc.get("session"), dict) else {}
        voice = str(((sess.get("audio") or {}).get("output") or {}).get("voice") or spec.voice)
        return Minted(client_secret=secret, expires_at=expires,
                      webrtc_url=f"https://{host}/openai/v1/realtime/calls",
                      deployment=deployment, model=self.model, voice=voice,
                      ref={"provider": self.name, "session": str(sess.get("id") or "")[:80]})

    async def live_name(self) -> str:
        """The deployment a GPT-Live connection names in session.start (live_deployment), on the live connection."""
        integ = pick_integration(await self._integrations(), LIVE_INTEGRATION)
        if not integ or not live_on():
            raise ProviderError(503, LIVE_NOT_SET_UP)
        return live_deployment(integ)

    async def live_socket(self) -> tuple[str, dict]:
        """Where this gateway opens one GPT-Live connection for a call it relays (app.realtime_live), and how it signs in
        there: (wss://<the live connection's host>/openai/v1/live/sessions, its one credential header), the key in
        `api-key` or the Entra token as the bearer, exactly as `mint` signs in. Azure mints no credential of any narrower
        reach for the Live API (measured 2026-12-19: /openai/v1/live/client_secrets 404, the realtime client-secret mint
        400 for a GPT-Live deployment), so this header never leaves this process: the voice service is handed a token for
        one connection to this gateway's relay instead (live_answer)."""
        if not live_on():
            raise ProviderError(503, LIVE_NOT_SET_UP)
        host, credential, _deployment = await self._conn(LIVE_INTEGRATION)
        return f"wss://{host}/openai/v1/live/sessions", dict(credential)

    async def end(self, ref: dict) -> None:
        # The call is addressed by the call id Azure gives the browser's SDP answer (its Location
        # header), which this gateway never sees: there is nothing here to hang up. The caller hangs up;
        # the record and the meter stop at the call's limit whatever it does.
        return None

    async def usage(self, ref: dict) -> Usage | None:
        # Azure reports a call's tokens in its `response.done` events, on the call's own channels; a server
        # reads them only through a sideband on the call id (above). Until then the clock meters.
        return None

    async def transcript(self, ref: dict) -> list[dict] | None:
        return None                      # what was said went between the browser and Azure


# ── Gemini Live ──────────────────────────────────────────────────────────────────────────────────
def pick_google(integrations: list[dict], name: str = "") -> dict | None:
    """The Google AI Studio connection a Gemini call's token is minted with: the one named, else the first
    enabled `google` connection with a key."""
    for integ in integrations or []:
        if not isinstance(integ, dict) or integ.get("enabled") is False:
            continue
        if name and str(integ.get("name") or "") != name:
            continue
        if str(integ.get("provider") or "").strip().lower() != "google":
            continue
        if str((integ.get("config") or {}).get("api_key") or "").strip():
            return integ
    return None


def _rfc3339(t: float) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def gemini_token_body(model: str, now: float, session_until: float, start_within_s: float) -> dict:
    """The ephemeral token's request (POST /v1beta/auth_tokens): one session (`uses: 1`) that must start within
    `start_within_s`, whose messages are taken until `session_until`, and that runs `model` whatever its setup
    names (`fieldMask: model` over `bidiGenerateContentSetup`). Measured on gemini-3.8-live, 2026-11-30: the
    token opens one session and no second (1011 "Token has been used too many times"); the session resumes on it
    after its connection ends; and a setup that named another model was answered by the token's."""
    return {"uses": 1, "expireTime": _rfc3339(session_until), "newSessionExpireTime": _rfc3339(now + start_within_s),
            "bidiGenerateContentSetup": {"model": f"models/{model}"}, "fieldMask": "model"}


class GeminiRealtime:
    """Gemini Live on the instance's Google AI Studio connection, read at every mint (a rotated key is used at
    once). The key is sent to Google's API host only, in the `x-goog-api-key` header, and appears in no answer,
    record or line: what leaves here is the ephemeral token, good for one session of one model.

    It is a relayed call's provider credential (HarnessRealtime.credential), never a browser's: Gemini has no
    WebRTC, and a Realtime Harness carries every Gemini call.

    Which connection: the one the instance routes the call's model to (`routed`, the gateway's model map: the
    Keys page's "Which key serves each model"), so a call and a typed turn on the same setup use the same key.
    HR_REALTIME_GOOGLE_INTEGRATION names one instead; with neither, the first Google connection with a key."""

    name = "gemini"
    runs_tools = False

    def __init__(self, integrations: typing.Callable[[], typing.Awaitable[list[dict]]], *, integration: str = "",
                 ttl_s: int = 0, routed: typing.Callable[[str], typing.Awaitable[str]] | None = None):
        self._integrations = integrations
        self._routed = routed
        self.integration = integration or os.environ.get("HR_REALTIME_GOOGLE_INTEGRATION", "").strip()
        self.ttl_s = ttl_s or SECRET_TTL_S

    async def _connection(self, model: str) -> dict | None:
        integrations = await self._integrations()
        if self.integration or self._routed is None:
            return pick_google(integrations, self.integration)
        try:
            name = str(await self._routed(model or GEMINI_MODEL) or "")
        except Exception:  # noqa: BLE001 — unread is not a route: nothing is minted on a guess
            return None
        # no route: no connection serves the model (none has a key, or the model is switched off), as for a typed turn
        return pick_google(integrations, name) if name else None

    async def configured(self, model: str = "") -> bool:
        """Whether a token can be minted for `model`: a Google AI Studio connection with a key serves it. On Google Cloud
        (vertex_on), whether its names make an address."""
        if vertex_on():
            try:
                return bool(vertex_target(model or GEMINI_MODEL))
            except ProviderError:
                return False
        return await self._connection(model) is not None

    async def mint(self, spec: CallSpec) -> Minted:
        if vertex_on():
            raise ProviderError(503, VERTEX_NOT_SET_UP)      # its connections are the relay's; never the Gemini API instead
        integ = await self._connection(spec.model)
        if not integ:
            raise ProviderError(503, GEMINI_NOT_SET_UP)
        key = str((integ.get("config") or {}).get("api_key") or "").strip()
        model = spec.model or GEMINI_MODEL
        now = clock()
        # the session's messages are taken for as long as the call may last, and a minute more: a resumed
        # connection uses the same token
        body = gemini_token_body(model, now, now + max(spec.max_minutes, 1) * 60 + 60, min(self.ttl_s, 600))
        try:
            async with httpx.AsyncClient(transport=transport, timeout=15.0) as c:
                r = await c.post(f"https://{GEMINI_HOST}/v1beta/auth_tokens", json=body,
                                 headers={"x-goog-api-key": key, "content-type": "application/json"})
        except httpx.HTTPError as e:
            raise ProviderError(502, f"The voice service could not be reached ({type(e).__name__}).") from None
        if r.status_code >= 400:
            # Google's own status word, never its message: a message can quote the request
            try:
                code = str(((r.json() or {}).get("error") or {}).get("status") or "")[:64]
            except (ValueError, AttributeError):
                code = ""
            raise ProviderError(502 if r.status_code >= 500 or r.status_code == 429 else 503,
                                f"The voice service refused to start the call (HTTP {r.status_code}"
                                + (f", {code}" if code else "") + ").")
        try:
            doc = r.json()
        except ValueError:
            doc = {}
        token = str((doc or {}).get("name") or "") if isinstance(doc, dict) else ""
        if not token.startswith("auth_tokens/"):
            raise ProviderError(502, "The voice service answered without a token.")
        return Minted(client_secret=token, expires_at=now + min(self.ttl_s, 600), webrtc_url=GEMINI_LIVE_URL,
                      deployment=model, model=model, voice=spec.voice, ref={"provider": self.name},
                      transport="websocket")

    async def end(self, ref: dict) -> None:
        return None                      # the harness that carries the call hangs up

    async def usage(self, ref: dict) -> Usage | None:
        return None                      # the harness's record of the call says what it used

    async def transcript(self, ref: dict) -> list[dict] | None:
        return None


# ── a Realtime Harness ───────────────────────────────────────────────────────────────────────────
_COUNTED = ("input_tokens", "output_tokens", "cache_read_tokens", "input_audio_tokens", "output_audio_tokens",
            "input_image_tokens", "cache_read_image_tokens")


def tokens_usd(responses: list[dict], prices: dict | None = None) -> tuple[float, dict] | None:
    """What a call's turns cost at `prices` (the call's model's, PRICES; USD_PER_M when not given), and the tokens
    counted; None when no turn reported usage (the clock meters then: a figure is never made up from nothing).

    Input tokens are text, audio or image (input_audio_tokens and input_image_tokens are counted inside
    input_tokens; Realtime Harness 0.2.2 reports the image ones), each at its own rate: an image priced as text was
    the gap this closes. A cached token is billed at the cached rate of its kind: a cached image at cached_image_in
    where the voice service says how many cached ones were images (cache_read_image_tokens); the rest at cached_in,
    counted against the text first, then images, then audio, so the figure is never under what the provider charges
    for the same tokens."""
    seen = False
    t = {k: 0 for k in _COUNTED}
    for r in responses or []:
        u = r.get("usage") if isinstance(r, dict) else None
        if not isinstance(u, dict):
            continue
        seen = True
        for k in t:
            try:
                t[k] += max(0, int(u.get(k) or 0))
            except (TypeError, ValueError):
                pass
    if not seen:
        return None
    p = {**USD_PER_M, **prices} if prices else USD_PER_M
    inp = t["input_tokens"]
    audio_in = min(t["input_audio_tokens"], inp)
    image_in = min(t["input_image_tokens"], inp - audio_in)
    text_in = inp - audio_in - image_in
    cached = min(t["cache_read_tokens"], inp)
    cached_image = min(t["cache_read_image_tokens"], cached, image_in)
    rest = cached - cached_image                       # cached tokens whose kind was not said
    on_text = min(rest, text_in)
    on_image = min(rest - on_text, image_in - cached_image)
    on_audio = rest - on_text - on_image
    audio_out = min(t["output_audio_tokens"], t["output_tokens"])
    usd = ((text_in - on_text) * p["text_in"] + (image_in - cached_image - on_image) * p["image_in"]
           + (audio_in - on_audio) * p["audio_in"] + rest * p["cached_in"] + cached_image * p["cached_image_in"]
           + (t["output_tokens"] - audio_out) * p["text_out"] + audio_out * p["audio_out"]) / 1_000_000
    return round(usd, 6), t


def live_usage(doc: dict) -> Usage | None:
    """What a GPT-Live call's voice used, from the voice service's record of it: the session's time with listening
    included (`voice_seconds` in the call's top-level `usage`, its total, readable while the call runs; never the turns'
    sum, since the last seconds come after the last turn), at LIVE_USD_PER_MIN. The tokens the record also counts are its
    brain's, and are never read here: the model door bills each of the brain's answers as it ends (app._brain_door), so
    a record that cannot be read leaves nothing of the brain unbilled, and no token is priced as a voice's.
    detail["seconds"] is None where the record says no seconds (the clock bills the voice then). None only for no record
    at all (unread)."""
    if not isinstance(doc, dict):
        return None
    usage = doc.get("usage") if isinstance(doc.get("usage"), dict) else {}
    secs = usage.get("voice_seconds")
    if isinstance(secs, bool) or not isinstance(secs, (int, float)) or not 0 <= secs < float("inf"):
        secs = None
    usd = round(float(secs) / 60.0 * LIVE_USD_PER_MIN, 6) if secs is not None else 0.0
    return Usage(usd, {"tokens": {}, "seconds": round(float(secs), 3) if secs is not None else None})


def live_answer(url: str, token: str, deployment: str) -> dict:
    """The upstream answer for one GPT-Live connection, in the shape the voice service takes it (Realtime Harness 0.4.2,
    credentials._minted): the wire, the socket it opens (this gateway's relay of the call, app.realtime_live: ws:// on
    loopback for the voice service beside it, which Realtime Harness 0.4.4 takes, else wss://), the bearer that opens it
    (good for that one connection of that one call), and the deployment it names in session.start."""
    return {"provider": LIVE_PROVIDER, "url": url, "token": token, "deployment": deployment}


def _live_parts(v: dict) -> dict:
    """What a GPT-Live call's end answer says of its two parts, from its ended record: {"voice_usd", "brain_model"} (the
    brain's tokens were billed at the model door, each answer as it ended); {} for every other call, whose answer is as
    before."""
    if not is_live(str(v.get("model") or "")) or v.get("rt_voice_usd") in (None, ""):
        return {}
    return {"voice_usd": _f(v.get("rt_voice_usd")), "brain_model": str(v.get("rt_brain_model") or "")}


def _on_this_machine(url: str) -> bool:
    """Whether a harness's address is this machine's own loopback, where the console can pass a device on to it."""
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return host in ("localhost", "127.0.0.1", "::1")


class HarnessRealtime:
    """A Realtime Harness (github.com/HarnessRouter/RealtimeHarness) that relays the call: the device talks to
    the harness, the harness to the provider. This gateway is the harness's operator: it creates each call
    there with the call's own configuration (the gateway harness's instructions and voice, the MCP servers
    the call's tools are reached at, how long it may last) and the call's own way to the provider (`upstream`:
    a URL on this gateway and a token good for that one call).

    `inner` is the provider that holds the key for the instance's model (AzureRealtime), and `gemini` the one
    for a Gemini Live model (GeminiRealtime): the harness never holds either key. `key` answers the operator key
    this gateway calls the harness with, read when asked and sent to the harness's own address only. `upstream`
    answers (url, token) for one call's id."""

    name = "harness"
    runs_tools = True

    def __init__(self, inner, *, key: typing.Callable[[], str],
                 upstream: typing.Callable[[str], tuple[str, str]], base: str = "", public: str = "", model: str = "",
                 gemini=None, live: typing.Callable[[str, float], tuple[str, str]] | None = None):
        self._inner, self._key, self._upstream, self._gemini = inner, key, upstream, gemini
        # live(call, until): where one GPT-Live connection of `call` is opened (this gateway's relay, app.realtime_live)
        # and a token for that one connection, good until `until`. None: no GPT-Live connection is given.
        self._live = live
        self.base = (base or HARNESS_URL).rstrip("/")
        self.public = (public or HARNESS_PUBLIC_URL).rstrip("/")
        self.model = model or MODEL

    async def _ask(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        key = (self._key() or "").strip()
        if not (self.base and key and (self.public or _on_this_machine(self.base))):
            raise ProviderError(503, HARNESS_NOT_SET_UP)
        try:
            async with httpx.AsyncClient(transport=transport, timeout=30.0) as c:
                r = await c.request(method, self.base + path, json=body,
                                    headers={"authorization": f"Bearer {key}", "content-type": "application/json"})
        except httpx.HTTPError as e:
            raise ProviderError(502, f"The voice service could not be reached ({type(e).__name__}).") from None
        try:
            doc = r.json()
        except ValueError:
            doc = {}
        return r.status_code, doc if isinstance(doc, dict) else {}

    async def mint(self, spec: CallSpec) -> Minted:
        url, token = self._upstream(spec.session_id)
        harness = {"id": spec.harness_id, "name": spec.harness_name or spec.harness_id,
                   "instructions": spec.instructions, "voice": spec.voice, "max_call_minutes": spec.max_minutes,
                   "mcp_servers": [dict(s) for s in spec.servers], "ask_user": spec.ask_user,
                   # what the call does when its context is full, and the sizes it is read by (Realtime Harness 0.4.8,
                   # 0.4.9): only what the setup gives, so a setup that gives none is placed exactly as before
                   **({"when_context_is_full": spec.when_context_is_full} if spec.when_context_is_full else {}),
                   **dict(spec.context_sizes)}
        if spec.tool_timeout_seconds:
            harness["tool_timeout_seconds"] = spec.tool_timeout_seconds
        if TRANSCRIBE:
            harness["transcription_model"] = TRANSCRIBE
        model = spec.model or self.model
        # the caller's languages, a hint for Gemini Live's transcript of them; never on an OpenAI call, whose
        # transcription would take the first as a firm setting (the languages the caller speaks, above)
        if spec.languages and is_gemini(model):
            harness["languages"] = list(spec.languages)
        # a Gemini call is refused here, before the harness is asked, when no token could be minted for it
        if is_gemini(model) and (self._gemini is None or not await self._gemini.configured(model)):
            raise ProviderError(503, VERTEX_NOT_SET_UP if vertex_on() else GEMINI_NOT_SET_UP)
        if is_live(model):
            # GPT-Live: the brain it hands its reasoning to rides in the create body, its credential for this call alone
            # (never on a record or a line); the harness names the model too, as the voice service's setup reads it
            if not spec.brain:
                raise ProviderError(422, BRAIN_NEEDED)
            harness["brain_model"] = str(spec.brain.get("model") or "")
        # `brain` only on a GPT-Live call: any other call is created exactly as before
        status, doc = await self._ask("POST", "/v1/realtime/sessions", {
            "transport": "websocket", "model": model, "harness": harness, "upstream": {"url": url, "token": token},
            **({"brain": dict(spec.brain)} if spec.brain and is_live(model) else {})})
        connect = doc.get("connect") if isinstance(doc.get("connect"), dict) else {}
        secret, rid = str(connect.get("token") or ""), str(doc.get("id") or "")
        if status != 201 or not secret or not rid:
            # the harness's own error code, never its message: a message may quote the request
            code = str((doc.get("error") or {}).get("code") or "")[:64] if isinstance(doc.get("error"), dict) else ""
            raise ProviderError(502 if status >= 500 or status == 201 else 503,
                                f"The voice service refused to start the call (HTTP {status}" + (f", {code}" if code else "") + ").")
        try:
            expires = datetime.datetime.fromisoformat(str(connect.get("expires_at") or "").replace("Z", "+00:00")).timestamp()
        except ValueError:
            expires = clock() + 60
        return Minted(client_secret=secret, expires_at=expires, webrtc_url=self.public + CONNECT_PATH,
                      deployment=model, model=model, voice=spec.voice, transport="websocket",
                      # the call's model rides in the ref, so its usage is priced at that model's prices
                      ref={"provider": self.name, "session": rid[:80], "model": model[:80]})

    async def credential(self, voice: str, model: str = "", minutes: float = 1) -> dict:
        """A provider credential for one connection of a relayed call, in the mint answer's shape, for the call's
        model (its record's, never the harness's word for it). The session it is minted with says nothing: the
        harness sets the call's instructions and tools on the connection.

        - Azure OpenAI: a client secret, the resource's realtime address and the deployment.
        - Gemini Live: an ephemeral token (`provider: "gemini"`) for one session of the model, whose messages are
          taken for `minutes` (what is left of the call) and a minute more, so a resumed connection keeps it."""
        if is_live(model):
            raise ProviderError(503, LIVE_NOT_SET_UP)       # its connections are this gateway's relay (live_credential)
        if is_gemini(model):
            if self._gemini is None:
                raise ProviderError(503, GEMINI_NOT_SET_UP)
            m = await self._gemini.mint(CallSpec("", [], voice or default_voice(model), max(minutes, 1), model=model))
            return {"provider": "gemini", "client_secret": m.client_secret, "url": m.webrtc_url, "model": m.model,
                    "deployment": m.deployment}
        m = await self._inner.mint(CallSpec("", [], voice or default_voice(self.model), 1))
        return {"client_secret": m.client_secret, "webrtc_url": m.webrtc_url, "deployment": m.deployment}

    def vertex_credential(self, call: str, until: float, model: str) -> dict:
        """One Gemini Live connection of relayed call `call` on Google Cloud: this gateway's relay of the call, a token for
        that one connection good until the call's deadline, and the model as Google Cloud names it (Realtime Harness 0.4.17,
        gemini.handed_vertex)."""
        name = vertex_target(model)[1]
        if self._live is None:
            raise ProviderError(503, VERTEX_NOT_SET_UP)
        url, token = self._live(call, until)
        return {"provider": VERTEX_PROVIDER, "url": url, "token": token, "model": name}

    async def live_credential(self, call: str, until: float) -> dict:
        """One GPT-Live connection of relayed call `call` (Service.upstream): live_answer with this gateway's relay of the
        call and a token for that one connection, good until the call's deadline `until`. No provider credential: the
        Live API has none of a call's reach (AzureRealtime.live_socket), so the relay signs in upstream itself."""
        if self._live is None or not live_on():
            raise ProviderError(503, LIVE_NOT_SET_UP)
        deployment = await self._inner.live_name()
        url, token = self._live(call, until)
        return live_answer(url, token, deployment)

    async def _session(self, ref: dict) -> dict | None:
        """The harness's record of the call, or None for any other answer: 404, 410 session_expired (0.4.8 on: a session
        it has dropped) and every other refusal read as a record that cannot be read, once (never asked again here): its
        usage is then the clock's, never nothing."""
        rid = str((ref or {}).get("session") or "")
        if not rid:
            return None
        status, doc = await self._ask("GET", f"/v1/sessions/{urllib.parse.quote(rid)}")
        return doc if status == 200 else None

    async def end(self, ref: dict) -> None:
        rid = str((ref or {}).get("session") or "")
        if rid:
            await self._ask("POST", f"/v1/sessions/{urllib.parse.quote(rid)}/cancel")      # hangs up: the device's socket closes

    async def tell(self, ref: dict, text: str) -> bool:
        """Have the call's voice tell the caller something, in its own words and without its brain (POST
        /v1/sessions/{id}/items). Whether it went in."""
        rid = str((ref or {}).get("session") or "")
        if not rid:
            return False
        status, _ = await self._ask("POST", f"/v1/sessions/{urllib.parse.quote(rid)}/items",
                                    {"tool": "call_notice", "text": text})
        return status < 300

    async def usage(self, ref: dict) -> Usage | None:
        """What the call used, from the harness's record of it. None (the clock meters) unless the record
        says, one of two ways:

        - tokens were used: the call's own total (`usage`, which a harness that keeps one counts whether or
          not a turn was open to take it) or its turns' sum, whichever is more;
        - nothing at all happened: no turn, nothing the caller said waiting for an answer
          (`unanswered_input`), and the call's total present and empty. Only then is a call billed nothing.

        A record that cannot be read, or that says neither, is billed by the clock: a call is never free
        because a read failed or a record could not tell. That is the case for a caller who cuts off every
        answer before its first word on a harness that keeps no call total: no turn opens, the provider still
        transcribed and generated, and the record holds no turn and no usage."""
        doc = await self._session(ref)
        if doc is None:
            return None
        if is_live(str((ref or {}).get("model") or "")):
            return live_usage(doc)                    # its voice's seconds and its brain's tokens, never voice prices
        turns = [r for r in doc.get("responses") or [] if isinstance(r, dict)]
        total = doc.get("usage") if isinstance(doc.get("usage"), dict) else None
        # priced at the call's model's prices: the gateway's own word for the model (the ref it minted), else USD_PER_M
        prices = PRICES.get(str((ref or {}).get("model") or ""), USD_PER_M)
        priced = [x for x in (tokens_usd(turns, prices), tokens_usd([{"usage": total}], prices) if total is not None else None)
                  if x and any(x[1].values())]
        if priced:
            usd, counted = max(priced, key=lambda x: x[0])
            return Usage(usd, {"tokens": counted, "turns": len(turns)})
        unanswered = doc.get("unanswered_input")
        silent = (isinstance(doc.get("responses"), list) and not turns
                  and "usage" in doc and (doc["usage"] is None or total is not None)
                  and isinstance(unanswered, list) and not unanswered)
        return Usage(0.0, {"tokens": {}, "turns": 0}) if silent else None

    async def transcript(self, ref: dict) -> list[dict] | None:
        doc = await self._session(ref)
        if doc is None:
            return None
        return [r for r in doc.get("responses") or [] if isinstance(r, dict)]

    async def events(self, ref: dict) -> typing.AsyncIterator[dict]:
        """The call's events as the harness streams them (GET /v1/sessions/{id}/events): every one from the
        call's first, then each as it happens, ending with `realtime.session.ended`. A harness that no longer
        holds the call answers 404, or 410 session_expired for one it has dropped (0.4.8 on): both ProviderError 404,
        never asked again. One that cannot be reached, ProviderError 502."""
        rid = str((ref or {}).get("session") or "")
        key = (self._key() or "").strip()
        if not (rid and self.base and key):
            raise ProviderError(503, HARNESS_NOT_SET_UP)
        url = f"{self.base}/v1/sessions/{urllib.parse.quote(rid)}/events"
        # the harness writes a keep-alive every 15 s, so a read that waits 60 s for anything is a stream gone quiet
        timeout = httpx.Timeout(10.0, read=60.0)
        try:
            async with httpx.AsyncClient(transport=transport, timeout=timeout) as c:
                async with c.stream("GET", url, headers={"authorization": f"Bearer {key}",
                                                         "accept": "text/event-stream"}) as r:
                    if r.status_code in GONE:
                        raise ProviderError(404, "The voice service no longer holds this call.")
                    if r.status_code != 200:
                        raise ProviderError(502, f"The voice service would not stream the call (HTTP {r.status_code}).")
                    data: list[str] = []
                    async for line in r.aiter_lines():
                        if line.startswith("data:"):
                            data.append(line[5:].strip())
                        elif not line.strip() and data:
                            try:
                                ev = json.loads("".join(data))
                            except ValueError:
                                ev = None
                            data = []
                            if isinstance(ev, dict):
                                yield ev
        except httpx.HTTPError as e:
            raise ProviderError(502, f"The voice service could not be reached ({type(e).__name__}).") from None


def answer_of(output) -> str:
    """A tool's answer in a relayed call, as a typed turn on the Realtime base shows it (runner/realtime_driver.py
    _tool_output). The harness records each answer as its executor's object: {"status": "done", "output": the tool's
    text}, or {"error": what kind, "detail": why}. The thread shows the tool's text, or "<kind>: <why>", as the typed
    turn's does, so a memory search reads as one there too (the console reads the memory tool's own answer). Anything
    else as it came."""
    doc = output
    if isinstance(output, str):
        try:
            doc = json.loads(output)
        except ValueError:
            return output
    if isinstance(doc, dict):
        if doc.get("error") and set(doc) <= {"error", "detail"}:
            return f"{doc.get('error')}: {doc.get('detail') or ''}".strip(": ")
        if doc.get("output") is not None and set(doc) <= {"status", "output"}:
            return doc["output"] if isinstance(doc["output"], str) else json.dumps(doc["output"], default=str)
    return output if isinstance(output, str) else json.dumps(output, default=str)


def turn_id(call_id: str, harness_turn: str) -> str:
    """The id one of a call's turns has in this gateway: the same from every reader of the harness's record (the
    follower that keeps it, the end that keeps the rest, every client's stream), so a turn is one response however
    many times it is seen, and a stream and the session's conversation name it alike."""
    return "resp_" + hashlib.sha256(f"{call_id}\x00{harness_turn}".encode()).hexdigest()[:32]


# ── a call's events as a streamed text turn's ────────────────────────────────────────────────────
SERVED_MODEL_NOT_REPORTED = "not_reported"
SERVED_MODEL_NO_CALL = "no_model_call"
SERVED_MODEL_UNCONFIRMED = "unconfirmed"
_SETTLED = frozenset({"completed", "failed", "cancelled", "incomplete"})
_MODEL_MADE = ("message", "reasoning", "function_call")

# Gives a served model id its vendor prefix where it has none and the vendor is known (the gateway sets this to
# its own table lookup; a stream built without it keeps ids as they came).
qualify_served_model = lambda served: served  # noqa: E731


def _counted(v) -> bool:
    """A positive token count anywhere in a usage record, nested counts (`output_tokens_details`) included. A
    record of zeros, or one only holding an empty or zero-valued detail, counts nothing: the gateway writes such
    a record for a turn whose provider never answered."""
    if isinstance(v, dict):
        return any(_counted(x) for x in v.values())
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0


def call_evidence(usage, output) -> bool | None:
    """Whether a model call is known to have happened: True when the turn has a usage count or anything a model
    produced (a tool's own output is not that), None when neither is there and the turn was dispatched, so nothing
    shows whether a provider was reached. (False, known not to have been dispatched, is the caller's to say.)"""
    if _counted(usage):
        return True
    return True if any(isinstance(i, dict) and i.get("type") in _MODEL_MADE for i in output or ()) else None


def served_model_reason(served: str | None, status: str, call: bool | None) -> str | None:
    """Why `served_model` is null, as a code a client can branch on; None when a model is named or the turn
    is still running (nothing is known to be missing yet).

    The field is a model id or nothing: the model a turn asked for is never put in its place, since that would
    say the requested model ran. Each reason says only what is known of the call (`call`):
      False: known not to have been made, the turn ended before it was dispatched to a harness (`no_model_call`);
      True:  known to have been made, and neither the CLI nor the relay named the model (`not_reported`);
      None:  dispatched, and nothing shows whether a provider was reached, as when a turn failed or was cut off
             with neither usage nor output (`unconfirmed`)."""
    if served or status not in _SETTLED:
        return None
    if call is False:
        return SERVED_MODEL_NO_CALL
    return SERVED_MODEL_NOT_REPORTED if call else SERVED_MODEL_UNCONFIRMED


class CallStream:
    """The harness's events for one call, as the events this gateway streams for a text turn (POST /v1/responses
    with stream: true), so a client draws a call with what draws a typed task.

    Fed every event of the call from its first (the harness streams each reader the call from the start), so what
    it knows of each turn is the harness's own. Per turn of the model: response.created and response.in_progress,
    then per item response.output_item.added (a message, a function_call, a function_call_output), for a message
    response.content_part.added, response.output_text.delta for each piece of what the model says aloud,
    response.output_text.done and response.content_part.done, for a function call
    response.function_call_arguments.delta and .done, then response.output_item.done; and the turn's end,
    response.completed, or response.failed (status cancelled when the caller cut it off, or failed) or
    response.incomplete. Each carries `response_id`, the turn's id in the session (turn_id), and each response's
    `metadata.voice` the voice the call speaks in.

    What the caller is saying, as it is transcribed: realtime.input_transcript.delta {item_id, delta}, on the message the
    final words then are. What the caller said: realtime.input_transcript.done {item_id, transcript, response_id, and
    typed: true for words they typed during the call}, where response_id
    is the turn the words are the input of, or None while they wait for the model's answer (the turn that answers
    them takes them), as the harness assigns them. And the call's own events, realtime.session.live, .paused,
    .resumed, .provider_reconnected, realtime.speech_started, realtime.context.dropped (what a drop_oldest call
    dropped, counts and tokens only), and last realtime.session.ended {reason}; realtime.session.live also says the
    call's `voice`.

    `sequence_number` counts this stream's events from 0, and is the same for every reader of the call."""

    PASS = ("realtime.session.live", "realtime.session.paused", "realtime.session.resumed",
            "realtime.session.provider_reconnected", "realtime.speech_started",
            # Realtime Harness 0.4.9: what a call that may drop the oldest of its conversation (when_context_is_full
            # drop_oldest) dropped, as counts and tokens: handed on as the harness says it, nothing taken out
            "realtime.context.dropped")

    def __init__(self, session_id: str, call_id: str, model: str, prev: str | None = None, notice: str = "",
                 started: float = 0.0, voice: str = ""):
        self.session_id, self.call_id, self.model, self.prev = session_id, call_id, model, prev or None
        self.voice = voice or ""
        self.notice, self.started = notice or "", started
        self.seq = 0
        self.turns: dict[str, dict] = {}      # harness turn id: {gid, prev, created, opened, has_input, status, items}
        self.order: list[str] = []
        self.current: str | None = None
        self.last_out: str | None = None      # the last turn that said or called anything: the next one's previous

    def _ev(self, type_: str, **f) -> dict:
        e = {"type": type_, "sequence_number": self.seq, **f}
        self.seq += 1
        return e

    def _response(self, t: dict, status: str, src: dict | None = None) -> dict:
        src = src or {}
        served = qualify_served_model(str(src.get("model") or ""))   # what the harness says it ran, never the model the call asked for
        out = [self._item(i) for i in src.get("output") or [] if isinstance(i, dict)] if src else []
        u = src.get("usage") if isinstance(src.get("usage"), dict) else None
        return {"id": t["gid"], "object": "response", "created_at": int(t["created"]), "status": status,
                "error": ({"type": "harness_error", "code": "turn_failed", "message": "The model's turn failed."}
                          if status == "failed" else None),
                "incomplete_details": None, "previous_response_id": t["prev"], "model": self.model,
                "output": [i for i in out if i], "store": True,
                "usage": ({k: int(u.get(k) or 0) for k in ("input_tokens", "output_tokens", "total_tokens")} if u else None),
                "connection": "", "served_model": served or None,
                "served_model_reason": served_model_reason(served, status, call_evidence(u, out)), "reasoning": None,
                "metadata": {"session_id": self.session_id, "realtime": True, **({"voice": self.voice} if self.voice else {})}}

    @staticmethod
    def _item(i: dict) -> dict | None:
        kind = i.get("type")
        if kind == "message":
            text = "".join(str(c.get("text") or "") for c in i.get("content") or [] if isinstance(c, dict))
            return {"id": str(i.get("id") or ""), "type": "message", "status": str(i.get("status") or "completed"),
                    "role": "assistant", "content": [{"type": "output_text", "text": text, "annotations": []}]}
        if kind == "function_call":
            args = i.get("arguments")
            return {"id": str(i.get("id") or ""), "type": "function_call", "call_id": str(i.get("call_id") or ""),
                    "name": str(i.get("name") or ""), "status": "completed",
                    "arguments": args if isinstance(args, str) else json.dumps(args or {}, default=str)}
        if kind == "function_call_output":
            return {"id": str(i.get("id") or ""), "type": "function_call_output", "call_id": str(i.get("call_id") or ""),
                    "output": answer_of(i.get("output")), "status": "completed"}
        return None

    def _turn(self, hid: str, src: dict | None = None) -> dict:
        t = self.turns.get(hid)
        if t is None:
            src = src or {}
            t = {"gid": turn_id(self.call_id, hid), "prev": None, "created": _f(src.get("created_at")) or 0.0,
                 "opened": False, "has_input": bool(src.get("input")), "status": "in_progress", "items": {}}
            self.turns[hid] = t
            self.order.append(hid)
        return t

    def opening(self) -> list[dict]:
        """The call's note (`notice`: the skills it left out, and why), as the thread's first turn: one message, said
        before anything the model says, under its own id (turn_id(call, NOTICE_TURN)), as the session's
        conversation keeps it. Nothing for a call with no note. Once."""
        if not self.notice:
            return []
        text, self.notice = self.notice, ""
        t = {"gid": turn_id(self.call_id, NOTICE_TURN), "prev": self.last_out or self.prev, "created": self.started,
             "opened": True, "has_input": True, "status": "completed", "items": {}}
        self.last_out = t["gid"]
        gid, iid = t["gid"], "msg_" + t["gid"].removeprefix("resp_") + "_0"
        item = {"id": iid, "type": "message", "status": "completed", "role": "assistant",
                "content": [{"type": "output_text", "text": text, "annotations": []}]}
        part = {"type": "output_text", "text": text, "annotations": []}
        snap = self._response(t, "in_progress")
        return [self._ev("response.created", response_id=gid, response=snap),
                self._ev("response.in_progress", response_id=gid, response=snap),
                self._ev("response.output_item.added", response_id=gid, output_index=0,
                         item={**item, "status": "in_progress", "content": []}),
                self._ev("response.content_part.added", response_id=gid, item_id=iid, output_index=0, content_index=0,
                         part={**part, "text": ""}),
                self._ev("response.output_text.delta", response_id=gid, item_id=iid, output_index=0, content_index=0,
                         delta=text),
                self._ev("response.output_text.done", response_id=gid, item_id=iid, output_index=0, content_index=0,
                         text=text),
                self._ev("response.content_part.done", response_id=gid, item_id=iid, output_index=0, content_index=0,
                         part=part),
                self._ev("response.output_item.done", response_id=gid, output_index=0, item=item),
                self._ev("response.completed", response_id=gid, response=self._response(t, "completed", {"output": [item]}))]

    def _open(self, t: dict) -> list[dict]:
        """A turn is shown from its first item: one the model said or called nothing in is not a turn here."""
        if t["opened"]:
            return []
        t["opened"] = True
        t["prev"] = self.last_out or self.prev
        self.last_out = t["gid"]
        snap = self._response(t, "in_progress")
        return [self._ev("response.created", response_id=t["gid"], response=snap),
                self._ev("response.in_progress", response_id=t["gid"], response=snap)]

    def feed(self, ev: dict) -> list[dict]:
        kind = str(ev.get("type") or "")
        if kind == "response.created":
            resp = ev.get("response") if isinstance(ev.get("response"), dict) else {}
            hid = str(resp.get("id") or "")
            if hid:
                self._turn(hid, resp)
                self.current = hid
            return []
        if kind == "realtime.input_transcript.delta":
            # the caller's words while they speak (Realtime Harness 0.2.3, CallRecord.user_saying): shown, never kept
            iid, piece = str(ev.get("item_id") or ""), str(ev.get("delta") or "")
            return [self._ev("realtime.input_transcript.delta", item_id=iid, delta=piece)] if iid and piece else []
        if kind == "realtime.input_transcript.done":
            # as the harness gives the words a turn (realtime_harness CallRecord.user_said)
            target = None
            cur = self.turns.get(self.current or "")
            last = self.turns.get(self.order[-1]) if self.order else None
            if cur is not None and not cur["has_input"]:
                target = cur
            elif cur is None and last is not None and not last["has_input"] and last["status"] == "completed":
                target = last
            if target is not None:
                target["has_input"] = True
            # words the caller typed during the call (Realtime Harness 0.2.4, realtime.input.text) say so
            return [self._ev("realtime.input_transcript.done", item_id=str(ev.get("item_id") or ""),
                             transcript=str(ev.get("transcript") or ""),
                             response_id=target["gid"] if target is not None else None,
                             **({"typed": True} if ev.get("typed") is True else {}))]
        if kind in ("response.output_item.added", "response.output_item.done", "realtime.output_transcript.delta",
                    "realtime.output_transcript.done", "response.function_call_arguments.done"):
            hid = str(ev.get("response_id") or "")
            if not hid:
                return []
            t = self._turn(hid)
            out = self._open(t)
            gid = t["gid"]
            if kind == "response.output_item.added":
                item = self._item(ev.get("item") if isinstance(ev.get("item"), dict) else {})
                if not item:
                    return out
                oi = int(_f(ev.get("output_index")))
                t["items"][item["id"]] = oi
                if item["type"] == "message":
                    out.append(self._ev("response.output_item.added", response_id=gid, output_index=oi,
                                        item={**item, "status": "in_progress", "content": []}))
                    out.append(self._ev("response.content_part.added", response_id=gid, item_id=item["id"], output_index=oi,
                                        content_index=0, part={"type": "output_text", "text": "", "annotations": []}))
                elif item["type"] == "function_call":
                    out.append(self._ev("response.output_item.added", response_id=gid, output_index=oi,
                                        item={**item, "arguments": "", "status": "in_progress"}))
                    out.append(self._ev("response.function_call_arguments.delta", response_id=gid, item_id=item["id"],
                                        output_index=oi, delta=item["arguments"]))
                else:
                    out.append(self._ev("response.output_item.added", response_id=gid, output_index=oi, item=item))
                return out
            if kind == "realtime.output_transcript.delta":
                iid = str(ev.get("item_id") or "")
                out.append(self._ev("response.output_text.delta", response_id=gid, item_id=iid,
                                    output_index=t["items"].get(iid, 0), content_index=0, delta=str(ev.get("delta") or "")))
                return out
            if kind == "realtime.output_transcript.done":
                iid, text = str(ev.get("item_id") or ""), str(ev.get("transcript") or "")
                oi = t["items"].get(iid, 0)
                out.append(self._ev("response.output_text.done", response_id=gid, item_id=iid, output_index=oi,
                                    content_index=0, text=text))
                out.append(self._ev("response.content_part.done", response_id=gid, item_id=iid, output_index=oi,
                                    content_index=0, part={"type": "output_text", "text": text, "annotations": []}))
                return out
            if kind == "response.function_call_arguments.done":
                iid = str(ev.get("item_id") or "")
                out.append(self._ev("response.function_call_arguments.done", response_id=gid, item_id=iid,
                                    output_index=t["items"].get(iid, int(_f(ev.get("output_index")))),
                                    arguments=str(ev.get("arguments") or "")))
                return out
            item = self._item(ev.get("item") if isinstance(ev.get("item"), dict) else {})       # output_item.done
            if item:
                out.append(self._ev("response.output_item.done", response_id=gid,
                                    output_index=t["items"].get(item["id"], int(_f(ev.get("output_index")))), item=item))
            return out
        if kind in ("response.completed", "response.failed", "response.incomplete"):
            resp = ev.get("response") if isinstance(ev.get("response"), dict) else {}
            hid = str(resp.get("id") or "")
            if not hid:
                return []
            t = self._turn(hid, resp)
            status = str(resp.get("status") or {"response.completed": "completed",
                                                  "response.incomplete": "incomplete"}.get(kind, "failed"))
            t["status"] = status
            if self.current == hid:
                self.current = None
            if not t["opened"] and not resp.get("output"):
                return []                                    # nothing said or called: not a turn of the conversation
            out = self._open(t)
            out.append(self._ev(kind, response_id=t["gid"], response=self._response(t, status, resp)))
            return out
        if kind == "realtime.session.ended":
            return [self._ev("realtime.session.ended", reason=str(ev.get("reason") or "hangup"),
                             session_id=self.session_id)]
        if kind == "error":
            err = ev.get("error") if isinstance(ev.get("error"), dict) else {}
            return [self._ev("error", code=str(err.get("code") or "call_failed"),
                             message=str(err.get("message") or "The call could not continue."), param=None)]
        if kind in self.PASS:
            f = {k: v for k, v in ev.items() if k not in ("type", "sequence_number", "session_id")}
            if kind == "realtime.session.live" and self.voice:
                f["voice"] = self.voice                   # the voice the call speaks in, as this gateway placed it
            return [self._ev(kind, **f, session_id=self.session_id)]
        return []


# ── what a call is made of ───────────────────────────────────────────────────────────────────────
# A realtime model is told no date by its provider. Asked at 23:19 Pacific on 30 November for "tomorrow", one model
# booked 2 December, counting from the UTC date. So a realtime session's instructions say when it
# starts, in one line: in the caller's time zone where a call names one (SessionBody.time_zone, which the console reads
# from the browser), else in UTC, as on a typed turn, whose request names none.
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")


@functools.lru_cache(maxsize=1)
def _zones() -> frozenset[str]:
    """The IANA time zones this instance knows (its time zone database), read once."""
    return frozenset(zoneinfo.available_timezones())


def time_zone_of(asked: str | None) -> str:
    """The IANA time zone a call names, when it is one this instance knows; else UTC."""
    z = str(asked or "").strip()
    return z if z in _zones() else "UTC"


def now_line(zone: str | None = None, now: float | None = None) -> str:
    """The date and time a realtime session starts, as one line of its instructions, in `zone` (time_zone_of: UTC
    when it is none or unknown): "Now: Monday 30 November 2026, 23:19 (America/Los_Angeles)."."""
    zone = time_zone_of(zone)
    try:
        tz: datetime.tzinfo = datetime.timezone.utc if zone == "UTC" else zoneinfo.ZoneInfo(zone)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        zone, tz = "UTC", datetime.timezone.utc
    t = datetime.datetime.fromtimestamp(clock() if now is None else now, tz)
    return f"Now: {_DAYS[t.weekday()]} {t.day} {_MONTHS[t.month - 1]} {t.year}, {t:%H:%M} ({zone})."


def instructions(system_prompt: str, context: str = "", skills: str = "", now: str = "", environment: str = "",
                 memory: str = "") -> str:
    """The harness's instructions, the list of its skills (`skills`, call_skills.catalog: the names and what each is
    for, loaded with load_skill), what its environment is when run_command runs with one (`environment`,
    call_shell.environment_section: a typed turn's section, in its words), its memory (`memory`: a typed turn's Memory
    section), the call's own line, when it starts
    (`now`, now_line), and for a call that continues a session what was said in it so far (`context`, the gateway's
    block of it: the session's turns, oldest first). The Realtime Harness takes a call's earlier conversation only for
    a session it holds itself, and the session is this gateway's, so it reaches the model here, where the model reads
    it before the caller says anything."""
    base = "\n\n".join(x for x in ((system_prompt or "").strip(), (skills or "").strip(), (environment or "").strip(),
                                    (memory or "").strip()) if x)
    out = "\n\n".join(x for x in (base, CALL_NOTE, (now or "").strip()) if x)
    ctx = (context or "").strip()
    if ctx:
        out += ("\n\nThis call continues a conversation you already had with the caller in this session. Do not "
                "repeat it; take it up from where it stands.\n" + ctx)
    return out


_TOKEN_PIECES = re.compile(r"[A-Za-z]+|[0-9]{1,3}|[\u0400-\u052f]+|[\u0370-\u03ff\u0530-\u1fff]+|[\u3040-\u30ff]+|[\uac00-\ud7ff]+"
                           r"|[\u2e80-\u9fff\uf900-\ufaff]+|[^\sA-Za-z0-9]|\n+|[ \t]{2,}")


def tokens_about(text: str) -> int:
    """About how many tokens a text is to the model, and not fewer: against the provider's own tokenizer (o200k_base) on
    prose, code, JSON, ids, names and many languages, 1.01 to 1.7 times the real count."""
    n = 0.0
    for piece in _TOKEN_PIECES.findall(text):
        c, size = piece[0], len(piece)
        if c.isascii():
            n += 1 + (size - 1) // 6 if c.isalpha() else 1
        elif "\u0400" <= c <= "\u052f":
            n += max(1.0, size * 0.28)
        elif "\u0370" <= c <= "\u1fff":
            n += max(1.0, size * 0.45)
        elif "\u3040" <= c <= "\u30ff":
            n += size * 0.8
        elif "\uac00" <= c <= "\ud7ff":
            n += size * 0.65
        elif "\u2e80" <= c <= "\u9fff" or "\uf900" <= c <= "\ufaff":
            n += size * 0.9
        else:
            n += 3 if c > "\uffff" else 1.2
    return int(n * 1.12) + 1


def instructions_fit(instructions: str, model: str) -> None:
    """Refuses (422) a call whose instructions are longer than its model takes of them (INSTRUCTIONS_TOKENS): the
    provider would drop the set-up whole and the model would answer with none of it. A token is a byte or more, so
    instructions within that many bytes fit without counting. Nothing is cut to fit."""
    most = INSTRUCTIONS_TOKENS.get(model or MODEL)
    if most is None or len(instructions.encode()) <= most:
        return
    asked = tokens_about(instructions)
    if asked > most:
        raise _err(422, "invalid_input", INSTRUCTIONS_TOO_LONG.format(asked=f"{asked:,}", most=f"{most:,}"), "session_id")


def function_tools(mcp_tools: list[dict]) -> list[dict]:
    """The plugs server's tools as the realtime API's function definitions, in its order: a name the API
    cannot take is left out (the provider's own rule for a name); every description whole, every tool (tools_fit
    refuses a call over the provider's MAX_TOOLS)."""
    out: list[dict] = []
    for t in mcp_tools or []:
        if not isinstance(t, dict):
            continue
        name = str(t.get("name") or "")
        if not _TOOL_NAME.match(name) or any(f["name"] == name for f in out):
            continue
        params = t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {}
        params = {k: v for k, v in params.items() if k != "$schema"} or {"type": "object", "properties": {}}
        params.setdefault("type", "object")
        out.append({"type": "function", "name": name,
                    "description": str(t.get("description") or ""), "parameters": params})
    return out


def tools_fit(tools: list[dict]) -> None:
    """Refuses a call with more tools than the provider takes in one session (422 naming `client_tools`), rather than
    leave some out without a word."""
    if len(tools) > MAX_TOOLS:
        raise _err(422, "invalid_input", TOOLS_TOO_MANY.format(n=len(tools), most=MAX_TOOLS), "client_tools")


def client_tools_of(raw: list | None) -> list[dict]:
    """The caller's page tools as function definitions, as many as it sends (with the harness's, at most the
    provider's MAX_TOOLS: tools_fit), each named page_<name>, its parameters a JSON schema object of any size, its
    description whole. They are the caller's page's to run: the call's tool calls route never runs
    one (only the harness's plug tools are recorded as the call's). A session.update of `tools` from the browser
    replaces the whole list, the harness's tools with it, which is why they are put in at the mint."""
    if not raw:
        return []
    if not isinstance(raw, list):
        raise _err(422, "invalid_input", "client_tools is a list of function tools.", "client_tools")
    out: list[dict] = []
    for t in raw:
        name = str((t or {}).get("name") or "") if isinstance(t, dict) else ""
        if not _CLIENT_TOOL_NAME.match(name) or any(f["name"] == name for f in out):
            raise _err(422, "invalid_input", "Each client tool has its own name, starting page_ (letters, digits, "
                                             "_ and -, at most 64).", "client_tools")
        if str(t.get("type") or "function") != "function":
            raise _err(422, "invalid_input", "A client tool is a function tool.", "client_tools")
        params = t.get("parameters") if t.get("parameters") is not None else {"type": "object", "properties": {}}
        if not isinstance(params, dict) or str(params.get("type") or "object") != "object":
            raise _err(422, "invalid_input", "A client tool's parameters are a JSON schema object.", "client_tools")
        out.append({"type": "function", "name": name, "description": str(t.get("description") or ""),
                    "parameters": {"type": "object", **params}})
    return out


def minutes_of(asked: int | None) -> int:
    if asked is None:
        return DEFAULT_MINUTES
    if asked < 1:
        raise _err(422, "invalid_input", "max_minutes is at least 1.", "max_minutes")
    return min(int(asked), MAX_MINUTES)


def cap_of(asked: float | None) -> float | None:
    if asked is None:
        return None
    if not asked > 0:
        raise _err(422, "invalid_input", "max_cost_usd is a positive dollar figure.", "max_cost_usd")
    return float(asked)


def limit_minutes(max_minutes: float, rate: float, cap: float | None) -> float:
    """How long a call may last: its max_minutes, or less when its max_cost_usd would be reached sooner at the
    clock's rate. That is where a call stops: its record's deadline, the most the clock meters, and for a
    relayed call the harness's own max_call_minutes."""
    if cap is None or not rate > 0:
        return max_minutes
    return min(max_minutes, cap / rate)


def meter(started: float, ended: float, limit: float, rate: float) -> tuple[float, float]:
    """(minutes, dollars) for a call by the clock: the minutes it was open, never more than its limit (where
    the gateway stopped metering it and running its tools), at the rate it was minted with."""
    minutes = max(0.0, min(ended - started, limit * 60.0)) / 60.0
    return round(minutes, 3), round(minutes * rate, 6)


def _cap(v: dict) -> float | None:
    return _f(v.get("rt_max_cost_usd")) if v.get("rt_max_cost_usd") not in (None, "") else None


def _limit_of(v: dict) -> float:
    """A call's limit in minutes, from its record (what create wrote, for a call minted before limits too)."""
    return limit_minutes(_f(v.get("rt_max_minutes"), DEFAULT_MINUTES), _f(v.get("rt_usd_per_min"), USD_PER_MIN), _cap(v))


def _time_up(v: dict) -> str:
    """Why a call past its deadline ended: the limit its max_cost_usd set, or its max_minutes."""
    by_cost = _cap(v) is not None and _limit_of(v) < _f(v.get("rt_max_minutes"), DEFAULT_MINUTES)
    return "max_cost_usd" if by_cost else "max_minutes"


def parse_arguments(raw) -> dict | None:
    if isinstance(raw, dict):
        return raw
    try:
        doc = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def result_text(result: dict) -> str:
    parts = []
    for c in (result or {}).get("content") or []:
        if isinstance(c, dict) and c.get("type") == "text":
            parts.append(str(c.get("text") or ""))
        elif isinstance(c, dict):
            parts.append(f"[{c.get('type') or 'content'}]")
    return "\n".join(parts)


def tool_answer(result: dict, parked: dict | None) -> dict:
    """The plugs server's answer to one call, in the contract's three words."""
    text = result_text(result)
    if parked:
        return {"status": "held", "approval_id": str(parked.get("run") or ""), "says": text}
    if (result or {}).get("isError"):
        return {"status": "refused", "detail": text or "The tool refused this call."}
    return {"status": "done", "output": text}


def _iso(t: float) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _f(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def card_of(sid: str, rec: dict) -> dict:
    """The session's card in the harness's and the organization's session lists, from its record."""
    status = str(rec.get("status") or LIVE)
    minutes = rec.get("rt_minutes")
    return {"session_id": sid, "org_id": rec.get("tenant"), "tenant": rec.get("tenant"), "kind": KIND,
            "member_id": rec.get("member_id") or "", "started_by": rec.get("member_id") or "",
            "harness_id": rec.get("harness_id") or "", "harness_name": rec.get("harness_name") or "",
            "workspace": rec.get("workspace") or "", "task_ref": rec.get("task_ref") or "",
            "source": rec.get("source") or "", "backend": KIND, "model": rec.get("model") or "",
            "title": "Voice call", "user_prompt": "", "status": status, "trace_blob": rec.get("trace_blob"),
            "chunks": [], "finished_at": _f(rec.get("rt_ended_at")) or _f(rec.get("created_at")),
            "schema_version": 1, "usage": {}, "spend_usd": _f(rec.get("spend_usd")),
            "elapsed": round(_f(minutes) * 60.0, 1) if minutes not in (None, "") else None,
            "result": (f"Voice call, {_f(minutes):.1f} min" if status == ENDED else "")}




# ── what the gateway lends ───────────────────────────────────────────────────────────────────────
@dataclasses.dataclass
class Ports:
    # one MCP call on the harness's plugs server as the harness, for this session: (result, parked), where
    # parked is {"run": the consent run} when the call waits for a person's approval, else None
    plugs: typing.Callable[[str, str, str, dict], typing.Awaitable[tuple[dict, dict | None]]]
    put: typing.Callable[[str, dict], typing.Awaitable[bool]]          # session record fields (`tenant`: the create)
    get: typing.Callable[[str], typing.Awaitable[dict | None]]         # the record, or None; raises when unread
    card: typing.Callable[[str, dict], typing.Awaitable[None]]         # the card (card_of) in the session lists
    prefix: typing.Callable[[str, str, float], str]                    # the session's trace prefix, '{org}/{inv}_{sid}'
    reach: typing.Callable[[dict, dict], typing.Awaitable[bool]]       # the caller may use this session
    usage: typing.Callable[..., None]                                  # post usage, fire and forget
    lock: typing.Callable[[str, int], typing.Awaitable[bool]]          # one holder across replicas, for ttl seconds
    unlock: typing.Callable[[str], typing.Awaitable[None]]
    live: typing.Callable[[], typing.Awaitable[list[dict]]]            # every realtime record not yet metered (rt_open)
    # for a provider that carries the call (runs_tools). servers(harness, session, until): the MCP servers the
    # call's tools are reached at, [{name, url, headers}], with a credential for this harness and this call that
    # lasts until `until` (epoch seconds: the call's limit).
    # turns(session, record, responses): the ended call's turns, kept in the session's conversation.
    servers: typing.Callable[[str, str, float], typing.Awaitable[list[dict]]] | None = None
    # turns(call, record, responses): a relayed call's turns, kept in the conversation of the session the record
    # names, each as it completes; written again unchanged costs no write. Called by the follower during the call
    # and once more at its end.
    turns: typing.Callable[[str, dict, list[dict]], typing.Awaitable[None]] | None = None
    # spawn(coroutine): runs it beside the request that placed the call (the call's follower); None: no follower,
    # and a call is kept and ended only by its end, the sweep and the delete
    spawn: typing.Callable[[typing.Coroutine], None] | None = None
    # for a provider that carries the call (runs_tools). skills(harness, call, until): the setup's skills as the call
    # offers them (call_skills.py): {"offered": [names], "left_out": [{name, reason}], "catalog": the list for the
    # instructions, "note": what the thread says of those left out, "server": the MCP server {name, url, transport,
    # headers} that serves load_skill to the call until `until`, or None when no skill is offered}. None: no skills.
    skills: typing.Callable[[str, str, float], typing.Awaitable[dict]] | None = None
    # for a provider that carries the call (runs_tools). shell(harness, call, session, until): run_command as the call
    # offers it (call_shell.py): {"server": the MCP server {name, url, transport, headers} that runs a command in the
    # task's sandbox for this call until `until`, or None when the call does not offer it; "note": what the thread
    # says when it is not offered for a reason (an instance with no sandbox), "" when the setup disabled it;
    # "tool_timeout_seconds": the harness's tool timeout the call then needs; "environment": what the call's
    # instructions say of the setup's environment, which its commands run with, "" for none}. A call that offers it
    # is asked of its skills with shell=True (Ports.skills), so a skill that carries scripts is offered. None: no
    # run_command.
    shell: typing.Callable[[str, str, str, float], typing.Awaitable[dict]] | None = None
    # workspace(call, record): once a call has ended, the task's workspace its commands changed is kept as the task's
    # (a checkpoint, as a turn's end takes one). Not for a call whose session is being deleted. None: nothing kept.
    workspace: typing.Callable[[str, dict], typing.Awaitable[None]] | None = None
    # A GPT-Live call's. brain(record, setup): its brain, (the fields its record keeps of it, the create body's `brain`
    # with a credential for this call alone, good until its deadline). Raises ProviderError when none can be given.
    # None: no GPT-Live call is placed.
    brain: typing.Callable[[dict, dict], typing.Awaitable[tuple[dict, dict]]] | None = None
    # for a provider that carries the call (runs_tools). memory(harness, call, who, context): the Memory section of the
    # call's instructions, "" for none; `who` is whom the call is for, {"org", "person"}, as the route worked it out.
    memory: typing.Callable[[str, str, dict | None, str], typing.Awaitable[str]] | None = None


# The longest a call's end waits for its workspace to be kept: a command still running (at most call_shell's
# MAX_TIMEOUT_S) and the checkpoint after it.
WORKSPACE_WAIT_S = 90.0


# a revoked key's call that is being marked live just then: asked again this often, this many times
KEY_END_TRIES, KEY_END_STEP_S = 6, 2.0
_key_end_wait = asyncio.sleep


class Service:
    def __init__(self, provider: Provider, ports: Ports):
        self.provider, self.ports = provider, ports
        self._answers: dict[tuple[str, str], dict] = {}     # (session, call id): a retried call's answer
        self._spend_read: dict[str, float] = {}             # session: when the sweep last read its spend
        self._following: set[str] = set()                   # the calls this process follows

    # ── what a client is told ──
    def offered(self) -> dict | None:
        """This instance's voice calls as a client is told of them (GET /v1/bases `voiceCalls`): None while the
        switch is off or while calls cannot be placed (a provider that does not relay them), else how a device
        carries a call and which bases take one. `websocket`: a Realtime Harness relays it, and the device speaks
        the harness's device protocol (the console's Call does). Read from the provider the calls are placed on,
        so it says what the first route will answer."""
        if not enabled() or not self.relays():
            return None
        return {"transport": "websocket", "bases": ["realtime"]}

    def relays(self) -> bool:
        """Whether the provider carries the call (a Realtime Harness): the one kind whose conversation streams
        and is kept as it happens, so the one a realtime setup's call is placed on."""
        return bool(getattr(self.provider, "runs_tools", False))

    # ── create ──
    async def create(self, p: dict, hid: str, hv: dict, body: SessionBody, acting_for: str = "", *,
                     session_id: str = "", context: str = "", prev: str | None = None,
                     workspace: str | None = None, who: dict | None = None) -> dict:
        """Place a call. `who`: whom it is for, as its memory needs it (ports.memory). `session_id`: the session it belongs to, which the route has made or checked (a new task
        of the setup, or one it continues); `context`, what was said in that session before, and `prev`, its last
        response, which the call's first turn follows; `workspace`, that session's (else the harness's). Without a
        session_id the call is a session of its own, under its own id (a direct call, as this plane placed them
        first)."""
        org = str(p.get("org") or "")
        model = call_model(hv, body.model)
        voice = voice_of(body.voice, model, str(hv.get("voice") or ""))
        languages = tuple(call_languages(body.languages))
        minutes, cap = minutes_of(body.max_minutes), cap_of(body.max_cost_usd)
        rate = usd_per_min(model)
        # where the call stops: max_minutes, or sooner when max_cost_usd would be reached sooner at the clock's rate
        limit = limit_minutes(minutes, rate, cap)
        page = client_tools_of(body.client_tools)
        relayed = bool(getattr(self.provider, "runs_tools", False))
        if page and relayed:
            raise _err(422, "invalid_input", "client_tools are not offered on this instance: its calls run on a "
                                             "harness, which runs a call's tools itself.", "client_tools")
        # a GPT-Live call thinks with the setup's brain model, or is not placed: refused before anything is written
        live_call = is_live(model)
        if live_call:
            if self.ports.brain is None or not relayed or getattr(self.provider, "live_credential", None) is None:
                raise _err(503, "realtime_not_enabled", LIVE_NOT_SET_UP)
            if not brain_of(hv):
                raise _err(422, "brain_model_required", BRAIN_NEEDED, "brain_model")
        meta = body.metadata or {}
        sid = SID_PREFIX + uuid.uuid4().hex
        session_id = session_id or sid
        created = clock()
        deadline = created + limit * 60
        member = str(p.get("member") or "")
        person = member if p.get("via") == "person" and member else ""
        prefix = self.ports.prefix(org, sid, created)
        rec = {"tenant": org, "kind": KIND, "status": "minting", "backend": KIND, "model": model,
               "member_id": member, "person": person, "acting_for": acting_for,
               "source": "person" if person else "api" if p.get("via") == "api_key" else "",
               "harness_id": hid, "harness_name": str(hv.get("name") or ""),
               "workspace": str(hv.get("workspace") or "") if workspace is None else workspace,
               "task_ref": str(meta.get("task_ref") or "")[:120],
               # the harness's owner pays, as for a turn (and a harness runs only for its own organization)
               "billing_org": str(hv.get("org") or "") or org,
               "created_at": str(created), "created_at_inv": prefix.rsplit("/", 1)[-1].split("_", 1)[0],
               "trace_blob": prefix, "rt_max_minutes": str(minutes), "rt_deadline": str(deadline),
               "rt_usd_per_min": repr(rate), "rt_voice": voice, "spend_usd": "0.0",
               # "1" until the call is metered: what the sweep looks for, a deleted session's call included
               "rt_open": "1", "rt_provider": str(getattr(self.provider, "name", "")), "rt_relayed": "1" if relayed else "0",
               # the session (task) the call belongs to, and the response its first turn follows
               "session_id": session_id, "rt_prev": prev or "",
               # the API key that placed it, so revoking that key ends it (end_calls_of_key)
               **({"rt_key": str(p.get("key_id") or "")[:128]} if p.get("via") == "api_key" and p.get("key_id") else {}),
               **({"rt_max_cost_usd": repr(cap)} if cap is not None else {}),
               **({"rt_brain_model": brain_of(hv)} if live_call else {})}
        # the record first: no call is minted that nothing would meter
        if not await self.ports.put(sid, rec):
            raise _err(503, "server_error", "The call could not be recorded just now, so it was not started.")
        try:
            listed, _ = await self.ports.plugs(hid, sid, "tools/list", {})
            tools = function_tools((listed or {}).get("tools") or [])
            tools_fit(tools + page)
            if any(t["name"] == c["name"] for t in tools for c in page):
                raise _err(422, "invalid_input", "A client tool has the name of one of the harness's tools.",
                           "client_tools")
            servers = await self.ports.servers(hid, sid, deadline) if relayed and self.ports.servers else []
            shell = await self._shell(hid, sid, session_id, deadline) if relayed else {}
            if shell.get("server"):
                # said on the record before the harness is handed the call: the skills server reads it for every
                # request, the harness's first listing of its tools included, and offers scripts by it
                if not await self.ports.put(sid, {"rt_shell": "1"}):
                    raise _err(503, "server_error", "The call could not be recorded just now, so it was not started.")
            kit = await self._skills(hid, sid, deadline, shell=bool(shell.get("server"))) if relayed else {}
            # the skills' server, then the shell's, first, each under a name no other server of the call has: their
            # load_skill and run_command are the ones the instructions name (the harness gives a later server's tool of
            # the same name its server's prefix)
            ours = []
            # run_command is told what the conversation has left for its answer, in the window of the model that reads
            # it: a GPT-Live call's brain, else the voice's own. No other server is told
            window = call_shell.WINDOWS.get(brain_of(hv) if live_call else model)
            for own, default_name in ((kit.get("server"), "skills"), (shell.get("server"), "shell")):
                if not own:
                    continue
                srv, n = dict(own), 2
                taken = {str(x.get("name") or "") for x in [*ours, *servers]}
                base_name = str(srv.get("name") or default_name)
                while str(srv.get("name") or "") in taken:
                    srv["name"], n = f"{base_name}-{n}", n + 1
                if own is shell.get("server") and window:
                    srv["answer_window_tokens"] = window
                ours.append(srv)
            servers = [*ours, *servers]
            brain = None
            if live_call:
                # its brain's connection on the record before its credential is handed out: the model door holds every
                # use of the credential to it (app._brain_door)
                kept, brain = await self.ports.brain({**rec, "id": sid}, hv)
                if not await self.ports.put(sid, kept):
                    raise _err(503, "server_error", "The call could not be recorded just now, so it was not started.")
                rec.update(kept)
            memory = await self._memory(hid, sid, who, context) if relayed else ""
            if memory is None:
                servers = [x for x in servers if not str(x.get("url") or "").rstrip("/").endswith(MEMORIES_PATH)]
            parts = (str(hv.get("system_prompt") or ""), context, str(kit.get("catalog") or ""), now_line(body.time_zone),
                     str(shell.get("environment") or "") if shell.get("server") else "")
            spec = CallSpec(instructions(*parts, memory),
                            tools + page, voice, limit, session_id=sid, harness_id=hid,
                            harness_name=str(hv.get("name") or ""), servers=tuple(servers), model=model,
                            tool_timeout_seconds=(shell.get("tool_timeout_seconds") if shell.get("server") else None),
                            languages=languages,
                            ask_user=str(hv.get("ask_user") or "true").strip().lower() != "false", brain=brain,
                            when_context_is_full=context_full_of(hv), context_sizes=tuple(context_sizes_of(hv).items()))
            # instructions the model can't take are refused in words (the provider would drop them whole), never cut
            try:
                instructions_fit(spec.instructions, spec.model)
            except HTTPException:
                # what its memory adds never costs the setup a call it had without it: the memory's tools stay
                if not memory:
                    raise
                spec = dataclasses.replace(spec, instructions=instructions(*parts))
                instructions_fit(spec.instructions, spec.model)
                print(f"[realtime] a call of {hid} starts without its Memory section: too long with it", flush=True)
            if clock() >= deadline:
                raise _err(503, "server_error", "The call's time limit passed before it could start, so it was not started.")
            minted = await self.provider.mint(spec)
        except ProviderError as e:
            await self._close_unstarted(sid)
            raise _err(e.status, "provider_error", e.text) from None
        except BaseException:
            await self._close_unstarted(sid)
            raise
        names = [t["name"] for t in tools]
        # rt_tools: the tools the tool calls route may run, the harness's alone; page tools are only listed.
        # None for a relayed call: the harness runs them, at the plugs server, and that route runs nothing.
        note = "\n\n".join(x for x in (str(kit.get("note") or ""), str(shell.get("note") or "")) if x)
        # rt_open="1" stays explicit so a merged write never leaves status=live with rt_open="0".
        live = {"status": LIVE, "rt_open": "1", "rt_deployment": minted.deployment, "rt_voice": minted.voice,
                "rt_expires_at": str(minted.expires_at), "rt_tools": json.dumps([] if relayed else names),
                "rt_client_tools": json.dumps([c["name"] for c in page]),
                "rt_ref": json.dumps(minted.ref),
                # what the call's thread opens with: the skills it left out, and why (CallStream, ports.turns)
                **({"rt_notice": note} if note else {})}
        # Only a call still minting, open, and within its deadline becomes live; the claim orders this with settle().
        claim, mine, recorded, writing = f"realtime-mint::{sid}", False, False, None
        try:
            mine = await self.ports.lock(claim, MINT_CLAIM_S)
        except Exception:  # noqa: BLE001 — claim store did not answer: cannot safely mark live
            mine = False
        try:
            if mine:
                cur = await self._read_mint(sid)
                still_minting = bool(cur) and str(cur.get("status")) == "minting" and str(cur.get("rt_open")) == "1"
                if still_minting and clock() < deadline:
                    writing = asyncio.ensure_future(self.ports.put(sid, live))
                    recorded = bool(await asyncio.shield(writing))
                if bool(cur) and str(cur.get("status")) == "minting" and not recorded:
                    await self._put_unstarted(sid)
        except BaseException:
            await asyncio.shield(asyncio.create_task(self._broken_off(sid, minted.ref, writing)))
            raise
        finally:
            if mine:
                await self._unlock_mint(sid, claim)
        if not recorded:
            await self._end_minted(sid, minted.ref)
            msg = ("The call's time limit passed before it could start, so it was not started."
                   if clock() >= deadline else "The call could not be recorded just now, so it was not started.")
            raise _err(503, "server_error", msg)
        rec.update(live)
        await self.ports.card(session_id, {**rec, "id": sid})
        if await self._hung_up(session_id):
            await self._end_unjoined(sid, session_id, rec, minted.ref)
            raise _err(409, "call_ended", HUNG_UP, "session_id")
        offered, left = list(kit.get("offered") or []), list(kit.get("left_out") or [])
        print(f"[realtime] started sid={sid} harness={hid} provider={self.provider.name} model={model} tools={len(names)} "
              f"max_minutes={minutes}" + (f" max_cost_usd={cap} limit_minutes={round(limit, 3)}" if cap is not None else "")
              + (f" skills={len(offered)} skills_left_out={len(left)}" if offered or left else "")
              + (" run_command=1" if shell.get("server") else "")
              + (f" continues={session_id}" if context else "")
              + (f" brain={str(rec.get('rt_brain_model') or '')}" if live_call else ""), flush=True)
        if note and self.ports.turns is not None:
            try:
                await self.ports.turns(sid, {**rec, "id": sid}, [])      # the thread says it from the start
            except Exception as e:  # noqa: BLE001 — written again with the call's first turn
                print(f"[realtime] the call's note not kept yet sid={sid}: {type(e).__name__}", flush=True)
        self._spawn_follower(sid)
        return {"session_id": session_id, "call_id": sid,
                "connect": {"transport": minted.transport, "url": minted.webrtc_url, "token": minted.client_secret,
                            "expires_at": _iso(minted.expires_at)},
                "client_secret": minted.client_secret, "expires_at": _iso(minted.expires_at),
                "transport": minted.transport, "connect_url": minted.webrtc_url,
                **({"webrtc_url": minted.webrtc_url} if minted.transport == "webrtc" else {}),
                "deployment": minted.deployment, "model": model, "voice": minted.voice,
                "tools": names, "client_tools": [c["name"] for c in page], "max_minutes": minutes,
                "skills": offered, "skills_unavailable": left, "run_command": bool(shell.get("server")),
                # a GPT-Live call says the model it thinks with (its credential is the voice service's alone)
                **({"brain_model": str(rec.get("rt_brain_model") or "")} if live_call else {})}

    async def _end_minted(self, sid: str, ref: dict) -> None:
        try:
            await self.provider.end(ref)
        except Exception as e:  # noqa: BLE001 — the secret is not handed out either way
            print(f"[realtime] provider end failed sid={sid}: {type(e).__name__}", flush=True)

    async def _broken_off(self, sid: str, ref: dict, writing: asyncio.Future | None) -> None:
        """The request ended while its call was being marked live: nobody has its credential, so it is ended, and closed
        on its record with nothing to bill, whether or not that write went through (it is let finish first, for
        MINT_WRITE_S at most: one that lands later still is ended by the sweep at the call's limit)."""
        await self._end_minted(sid, ref)
        if writing is not None:
            await asyncio.wait([writing], timeout=MINT_WRITE_S)
            if writing.done() and not writing.cancelled():
                writing.exception()                    # said by the request already
        cur = await self._read_mint(sid)
        if cur and str(cur.get("status")) in ("minting", LIVE):
            await self._put_unstarted(sid)

    async def _read_mint(self, sid: str) -> dict | None:
        try:
            return await self.ports.get(sid)
        except Exception:  # noqa: BLE001 — unread is not still minting
            return None

    async def _put_unstarted(self, sid: str) -> None:
        try:
            if not await self.ports.put(sid, {"status": "failed", "rt_open": "0", "rt_end_reason": "not started",
                                              "rt_billed_by": "none"}):
                print(f"[realtime] unstarted call record not closed sid={sid}", flush=True)
        except Exception as e:  # noqa: BLE001 — the sweep closes it once its deadline passes
            print(f"[realtime] unstarted call record not closed sid={sid}: {type(e).__name__}", flush=True)

    async def _close_unstarted(self, sid: str) -> None:
        cur = await self._read_mint(sid)
        if cur and str(cur.get("status")) in ("minting", "failed"):
            await self._put_unstarted(sid)

    async def _unlock_mint(self, sid: str, claim: str) -> None:
        try:
            await self.ports.unlock(claim)
        except Exception as e:  # noqa: BLE001 — the claim lapses on its own within MINT_CLAIM_S
            print(f"[realtime] mint claim not let go sid={sid}: {type(e).__name__}", flush=True)

    # ── a hang-up while the call is being placed ──
    # Until the voice service has named the call there is nothing to end there, and the session names no call. One claim
    # per session says which came first, across replicas: taken by the hang-up, the placing finds it taken once its call
    # is named and ends it; taken by the placing, the hang-up finds it taken, reads the session again and ends the call.
    async def placing(self, session_id: str) -> None:
        """A call is being placed on a session from here on: a hang-up of an earlier one is not this one's."""
        try:
            await self.ports.unlock(f"realtime-hangup::{session_id}")
        except Exception:  # noqa: BLE001
            e = _err(503, "server_error", "The call could not be checked just now. Try again in a moment.")
            e.headers = {"Retry-After": "5"}
            raise e from None

    async def _hung_up(self, session_id: str) -> bool:
        """The placing's side, once: whether the call it has just placed was hung up meanwhile. From here on a hang-up
        finds the call live."""
        try:
            return not await self.ports.lock(f"realtime-hangup::{session_id}", HANG_UP_S)
        except Exception as e:  # noqa: BLE001 — unread: the call goes on, and its caller can still end it
            print(f"[realtime] a hang-up during placing could not be read: {type(e).__name__}", flush=True)
            return False

    async def hang_up_placing(self, session_id: str, strict: bool = False) -> bool:
        """The hang-up's side, on a session with no live call: True when it is remembered for a call being placed there
        (with none, it lapses); False when the placing is past its look, so the session is to be read again. One that
        cannot be kept is refused with `strict` (its caller asks again), else said in the log and the rest goes on."""
        try:
            return await self.ports.lock(f"realtime-hangup::{session_id}", HANG_UP_S)
        except Exception as e:  # noqa: BLE001
            print(f"[realtime] a hang-up during placing could not be kept: {type(e).__name__}", flush=True)
            if strict:
                raise _err(503, "server_error", "The call could not be ended just now. Try again in a moment.") from None
            return True

    async def _end_unjoined(self, sid: str, session_id: str, rec: dict, ref: dict) -> None:
        """End a call hung up before its credential was handed out: once, whoever else ends it, and nothing is billed."""
        claim = f"realtime-end::{sid}"
        try:
            if not await self.ports.lock(claim, END_CLAIM_S):
                return                                 # another closer has it
        except Exception as e:  # noqa: BLE001 — ended all the same: nobody can join it
            print(f"[realtime] the end's claim could not be taken sid={sid}: {type(e).__name__}", flush=True)
        try:
            await self.provider.end(ref)
        except Exception as e:  # noqa: BLE001 — the connect token is never handed out either way
            print(f"[realtime] provider end failed sid={sid}: {type(e).__name__}", flush=True)
        ended = {"status": "failed", "rt_open": "0", "rt_end_reason": "hung up while placing", "rt_billed_by": "none",
                 "rt_ended_at": str(clock())}
        if not await self.ports.put(sid, ended):
            await self.ports.unlock(claim)             # still open on its record: the sweep ends it
        await self.ports.card(session_id, {**rec, **ended, "id": sid})
        print(f"[realtime] a call was hung up while it was being placed sid={sid}: ended once it was named", flush=True)

    async def _memory(self, hid: str, call: str, who: dict | None, context: str) -> str | None:
        """The Memory section of this call's instructions (ports.memory), "" for none: a call whose section could not be
        made is placed without it, and the log says so. None: the call must have no memory at all (MemoryClosed)."""
        if self.ports.memory is None:
            return ""
        try:
            return str(await self.ports.memory(hid, call, who, context) or "")
        except MemoryClosed as e:
            print(f"[realtime] a call of {hid} has no memory: whom it is for could not be written ({e})", flush=True)
            return None
        except Exception as e:  # noqa: BLE001
            print(f"[realtime] the memory of {hid} could not be read for a call: {type(e).__name__}", flush=True)
            return ""

    async def _skills(self, hid: str, call: str, until: float, shell: bool = False) -> dict:
        """The setup's skills as this call offers them (ports.skills), or none: a call whose skills could not be read
        is placed with its tools, and the log says so, as a call whose MCP servers could not be read is. `shell`: the
        call offers run_command, so a skill that carries scripts is offered too."""
        if self.ports.skills is None:
            return {}
        try:
            kit = await (self.ports.skills(hid, call, until, shell=True) if shell else self.ports.skills(hid, call, until))
        except Exception as e:  # noqa: BLE001
            print(f"[realtime] the skills of {hid} could not be read for a call: {type(e).__name__}", flush=True)
            return {}
        return kit if isinstance(kit, dict) else {}

    async def _shell(self, hid: str, call: str, session_id: str, until: float) -> dict:
        """run_command as this call offers it (ports.shell), or not at all: a call whose shell could not be set up is
        placed without it, and the log says so."""
        if self.ports.shell is None:
            return {}
        try:
            kit = await self.ports.shell(hid, call, session_id, until)
        except Exception as e:  # noqa: BLE001
            print(f"[realtime] run_command could not be set up for a call of {hid}: {type(e).__name__}", flush=True)
            return {}
        return kit if isinstance(kit, dict) else {}

    # ── a session the caller may use ──
    async def call_of(self, p: dict, sid: str) -> str:
        """The call a route's id names: a call's own id, or the id of a session (a task), whose call is the one it
        holds now or held last. "" for a session of the caller's that never held one; the same 404 as an unknown
        id for one that is not the caller's."""
        if _SID_RE.match(sid or ""):
            return sid
        try:
            v = await self.ports.get(sid) if sid else None
        except Exception:  # noqa: BLE001 — unread is not absent
            raise _err(503, "server_error", "The call could not be read just now. Try again.") from None
        if (not v or str(v.get("tenant") or "") != str(p.get("org") or "") or str(v.get("status") or "") == "deleted"
                or not await self.ports.reach(p, v)):
            raise _err(404, "session_not_found", "This session doesn't exist, or it was deleted.", "session_id")
        return str(v.get("rt_call") or "")

    async def live_call(self, session: dict | None, strict: bool = False) -> dict | None:
        """The call live on a session now (its record, with its id), or None: the session names a call that is
        being placed or is live, and within its time. An unread record is not live, or raises with `strict`, for
        whoever would start something beside the call."""
        call = str((session or {}).get("rt_call") or "")
        if not _SID_RE.match(call):
            return None
        try:
            v = await self.ports.get(call)
        except Exception:  # noqa: BLE001
            if strict:
                raise
            return None
        if (not v or str(v.get("kind") or "") != KIND or str(v.get("rt_open")) != "1"
                or str(v.get("status") or "") not in (LIVE, "minting") or clock() >= _f(v.get("rt_deadline"))):
            return None
        return {**v, "id": call}

    async def _own(self, p: dict, sid: str) -> dict:
        if not _SID_RE.match(sid or ""):
            raise _err(404, "session_not_found", "This session doesn't exist, or it was deleted.", "session_id")
        try:
            v = await self.ports.get(sid)
        except Exception:  # noqa: BLE001 — unread is not absent
            raise _err(503, "server_error", "The call could not be read just now. Try again.") from None
        if (not v or str(v.get("kind") or "") != KIND or str(v.get("tenant") or "") != str(p.get("org") or "")
                or str(v.get("status") or "") == "deleted" or not await self.ports.reach(p, v)):
            raise _err(404, "session_not_found", "This session doesn't exist, or it was deleted.", "session_id")
        return {**v, "id": sid}

    # ── tool calls ──
    async def tool_call(self, p: dict, sid: str, body: ToolCallBody) -> dict:
        call = await self.call_of(p, sid)
        if not call:
            return {"status": "refused", "detail": ENDED_DETAIL}
        v = await self._own(p, call)
        sid = call
        if str(v.get("status")) != LIVE:
            return {"status": "refused", "detail": ENDED_DETAIL}
        if clock() >= _f(v.get("rt_deadline")):
            await self._finish(v, _time_up(v))
            return {"status": "refused", "detail": ENDED_DETAIL}
        if str(v.get("rt_relayed")) == "1":
            return {"status": "refused", "detail": "This call's tools are run by the harness that carries it."}
        try:
            offered = json.loads(v.get("rt_tools") or "[]")
        except ValueError:
            offered = []
        if body.name not in offered:
            return {"status": "refused", "detail": f"No tool named {body.name!r} in this call."}
        args = parse_arguments(body.arguments)
        if args is None:
            return {"status": "refused", "detail": "The arguments are not a JSON object."}
        key = (sid, str(body.call_id or "")[:200])
        if key[1] and key in self._answers:
            return self._answers[key]                    # a retried call on this replica: answered, never run again
        result, parked = await self.ports.plugs(str(v.get("harness_id") or ""), sid, "tools/call",
                                                {"name": body.name, "arguments": args})
        answer = tool_answer(result, parked)
        if key[1]:
            if len(self._answers) > 5000:
                self._answers.clear()
            self._answers[key] = answer
        return answer

    # ── a relayed call's way to the provider ──
    async def upstream(self, sid: str) -> dict:
        """A provider credential for one connection of a relayed call. The caller is the harness that carries
        the call, already checked by the route against the token made for this one call; this checks the call:
        relayed, live, within its time, and not asking more often than a call's connections can need."""
        credential = getattr(self.provider, "credential", None)
        if credential is None or not _SID_RE.match(sid or ""):
            raise _err(403, "call_ended", ENDED_DETAIL)
        # The count is read, checked and written under the call's own claim, so requests that arrive together
        # cannot each read the same count (twelve at once were all given one). A request that finds the claim
        # held waits for it, up to UPSTREAM_CLAIM_WAIT_S, and is refused only past that.
        claim = f"realtime-upstream::{sid}"
        polls = max(1, round(UPSTREAM_CLAIM_WAIT_S / UPSTREAM_CLAIM_POLL_S))
        for polled in range(polls + 1):
            try:
                mine = await self.ports.lock(claim, UPSTREAM_CLAIM_S)
            except Exception:  # noqa: BLE001 — the claim's store did not answer: nothing is counted, so nothing is given
                raise _err(503, "server_error", "The call could not be checked just now. Try again.") from None
            if mine:
                break
            if polled == polls:
                raise _err(409, "session_busy", "This call is being given a provider credential. Ask again in a moment.")
            await claim_pause(UPSTREAM_CLAIM_POLL_S)
        try:
            try:
                v = await self.ports.get(sid)
            except Exception:  # noqa: BLE001 — unread is not absent
                raise _err(503, "server_error", "The call could not be read just now. Try again.") from None
            if (not v or str(v.get("kind") or "") != KIND or str(v.get("rt_relayed")) != "1"
                    or str(v.get("status")) != LIVE or clock() >= _f(v.get("rt_deadline"))):
                raise _err(403, "call_ended", ENDED_DETAIL)
            asked = int(_f(v.get("rt_upstream")))
            if asked >= _upstream_allowed(v):
                raise _err(429, "rate_limited", "This call has been given every provider credential a call can need.")
            # a burst of UPSTREAM_BURST, refilling one every UPSTREAM_PACE_S, read and spent under the call's claim like
            # the count; past it, the request waits for the next one (at most UPSTREAM_PACE_S) rather than being refused.
            # A record written before the burst (no rt_upstream_bucket) refills from empty.
            now, last = clock(), _f(v.get("rt_upstream_at"))
            left = (float(UPSTREAM_BURST) if not last else
                    min(float(UPSTREAM_BURST), _f(v.get("rt_upstream_bucket")) + max(now - last, 0.0) / UPSTREAM_PACE_S))
            if left < 1.0:
                await pause(min((1.0 - left) * UPSTREAM_PACE_S, UPSTREAM_PACE_S))
                now, left = clock(), 1.0
            if not await self.ports.put(sid, {"rt_upstream": str(asked + 1), "rt_upstream_at": repr(now),
                                              "rt_upstream_bucket": repr(round(left - 1.0, 6))}):
                raise _err(503, "server_error", "The call could not be recorded just now. Try again.")
        finally:
            try:
                await self.ports.unlock(claim)
            except Exception as e:  # noqa: BLE001 — the claim lapses on its own within UPSTREAM_CLAIM_S
                print(f"[realtime] upstream claim not let go sid={sid}: {type(e).__name__}", flush=True)
        try:
            if is_live(str(v.get("model") or "")):
                # a GPT-Live connection: this gateway's relay of the call, with a token for that one connection
                live = getattr(self.provider, "live_credential", None)
                if live is None:
                    raise ProviderError(503, LIVE_NOT_SET_UP)
                return await live(sid, _f(v.get("rt_deadline")))
            model = str(v.get("model") or MODEL)
            if relayed_live(model):                      # Gemini Live on Google Cloud: the relay too
                vertex = getattr(self.provider, "vertex_credential", None)
                if vertex is None:
                    raise ProviderError(503, VERTEX_NOT_SET_UP)
                return vertex(sid, _f(v.get("rt_deadline")), model)
            # the call's model is its record's, never the harness's word for it; a token lasts what is left of it
            return await credential(str(v.get("rt_voice") or ""), model=str(v.get("model") or MODEL),
                                    minutes=max((_f(v.get("rt_deadline")) - clock()) / 60.0, 1.0))
        except ProviderError as e:
            raise _err(e.status, "provider_error", e.text) from None

    # ── the end ──
    async def end(self, p: dict, sid: str) -> dict:
        """Hang up the call `sid` names (a call, or the session it belongs to). A session with no call live is
        answered with what its last call came to, or nothing: ending twice is ending once."""
        call = await self.call_of(p, sid)
        v = await self._own(p, call) if call else {}
        if str(v.get("status")) != LIVE and (call != sid or str(v.get("status")) == "minting"):
            # none live: one being placed on the session now is ended as soon as it is named
            if not await self.hang_up_placing(sid if call != sid else str(v.get("session_id") or sid), strict=True):
                call = await self.call_of(p, sid)
                v = await self._own(p, call) if call else {}
        if str(v.get("status")) == ENDED:
            return {"minutes": _f(v.get("rt_minutes")), "spend_usd": _f(v.get("spend_usd")), **_live_parts(v)}
        if str(v.get("status")) != LIVE:
            return {"minutes": 0.0, "spend_usd": 0.0}       # never started: nothing to meter
        return await self._finish(v, _time_up(v) if clock() >= _f(v.get("rt_deadline")) else "ended")

    async def _finish(self, v: dict, reason: str) -> dict:
        """End a live call once, whoever asks first (its caller, a tool call past its time, the sweep), on any
        replica: the claim decides who meters, and everyone else reads the figures it wrote."""
        sid = str(v["id"])
        claim = f"realtime-end::{sid}"
        try:
            mine = await self.ports.lock(claim, END_CLAIM_S)
        except Exception:  # noqa: BLE001 — the claim's store did not answer: nothing is metered twice, so nothing now
            raise _err(503, "server_error", "The call could not be ended just now. Try again.") from None
        if not mine:
            done = await self.ports.get(sid) or {}
            if str(done.get("status")) == ENDED:
                return {"minutes": _f(done.get("rt_minutes")), "spend_usd": _f(done.get("spend_usd")), **_live_parts(done)}
            raise _err(409, "session_ending", "This call is being ended. Ask again in a moment.", "session_id")
        try:
            now = clock()
            minutes, usd = meter(_f(v.get("created_at")), now, _limit_of(v), _f(v.get("rt_usd_per_min"), USD_PER_MIN))
            try:
                ref = json.loads(v.get("rt_ref") or "{}")
            except ValueError:
                ref = {}
            turns: list[dict] | None = None
            billed = "clock"
            try:
                # the hang-up first: a provider that carries the call knows its last turn only once it is over
                await self.provider.end(ref)
            except Exception as e:  # noqa: BLE001 — the record and the meter stop whatever the provider does
                print(f"[realtime] provider end failed sid={sid}: {type(e).__name__}", flush=True)
            live_call = is_live(str(v.get("model") or ""))
            said: Usage | None = None
            try:
                said = await self.provider.usage(ref)
                if said is not None and not live_call:
                    usd = round(said.usd, 6)                # what the call used, whatever its max_cost_usd
                    billed = "tokens"
                turns = await self.provider.transcript(ref)
            except Exception as e:  # noqa: BLE001 — the clock still meters
                print(f"[realtime] provider usage or transcript failed sid={sid}: {type(e).__name__}", flush=True)
            # A GPT-Live call is its voice and its brain. Its voice, here: the voice's own seconds while they keep up with
            # the call, else the clock (live_voice), its dollars. Its brain was billed at the model door, each answer as it
            # ended (app._brain_door), as a typed turn's tokens are: nothing of it is read or posted here.
            if live_call:
                usd, billed = self.live_voice(v, said, now)
            ended = {"status": ENDED, "rt_open": "0", "rt_ended_at": str(now), "rt_minutes": repr(minutes),
                     "spend_usd": repr(usd), "rt_end_reason": reason, "rt_billed_by": billed,
                     **({"rt_turns": str(len(turns))} if turns is not None else {}),
                     **({"rt_voice_usd": repr(usd)} if live_call else {})}
            if str(v.get("status")) != LIVE:
                ended.pop("status")                       # a session deleted or retired keeps its status; its call is billed
            if not await self.ports.put(sid, ended):
                # Unwritten, the call would read live for good while its usage was posted: so nothing is posted,
                # and the claim is let go below, for the caller's retry or the sweep to end it.
                raise _err(503, "server_error", "The call could not be ended just now. Try again.")
        except BaseException:
            await self.ports.unlock(claim)                # nothing was metered: the next asker ends it
            raise
        org = str(v.get("billing_org") or v.get("tenant") or "")
        session_id = str(v.get("session_id") or sid)
        self.ports.usage(org, METRIC, usd, workspace=str(v.get("workspace") or ""), task_id=session_id,
                         harness_id=str(v.get("harness_id") or ""), title="Voice call",
                         harness_name=str(v.get("harness_name") or ""))
        # what was said, kept in the session's conversation (the turns the follower has not kept yet, and the last
        # one, which the hang-up closed): not for a session that is being deleted
        if turns and self.ports.turns and str(v.get("status")) == LIVE and reason != "deleted":
            try:
                await self.ports.turns(sid, {**v, **ended}, turns)
            except Exception as e:  # noqa: BLE001 — the call is ended and metered; its words are the loss
                print(f"[realtime] transcript not kept sid={sid}: {type(e).__name__}", flush=True)
        try:
            await self.ports.card(session_id, {**v, **ended})
        except Exception as e:  # noqa: BLE001 — the record is the truth; the list takes the next write
            print(f"[realtime] card not written sid={sid}: {type(e).__name__}", flush=True)
        # the files its commands wrote, kept as the task's, as a turn's end keeps them: not for a session being deleted
        if self.ports.workspace is not None and str(v.get("rt_shell") or "") == "1" \
                and str(v.get("status")) == LIVE and reason != "deleted":
            try:
                # shielded: past the wait the checkpoint still finishes, rather than being cut between the runner's
                # tarball and the record of it
                await asyncio.wait_for(asyncio.shield(self.ports.workspace(sid, {**v, **ended})), WORKSPACE_WAIT_S)
            except Exception as e:  # noqa: BLE001 — the call is ended and metered; the live workspace still holds them
                print(f"[realtime] the workspace was not kept sid={sid}: {type(e).__name__}", flush=True)
        print(f"[realtime] ended sid={sid} reason={reason} minutes={minutes} usd={usd} billed_by={billed}"
              + (f" turns={len(turns)}" if turns is not None else ""), flush=True)
        return {"minutes": minutes, "spend_usd": usd, **_live_parts({**v, **ended})}

    # ── a GPT-Live call's voice: its own seconds, or the clock ──
    @staticmethod
    def live_voice(v: dict, said: Usage | None, now: float) -> tuple[float, str]:
        """(dollars, how) a GPT-Live call's voice is billed at its end: the voice's own seconds (live_usage) at the rate
        the call was placed at, when they keep up with the call's own time (no more than LIVE_STALE_S behind it, which
        never runs past its limit); else the clock, never less than it ran. "seconds" or "clock"."""
        rate = _f(v.get("rt_usd_per_min"), LIVE_USD_PER_MIN)
        _, by_clock = meter(_f(v.get("created_at")), now, _limit_of(v), rate)
        secs = (said.detail or {}).get("seconds") if said is not None else None
        ran = max(0.0, min(now - _f(v.get("created_at")), _limit_of(v) * 60.0))
        if isinstance(secs, (int, float)) and secs >= ran - LIVE_STALE_S:
            return round(secs / 60.0 * rate, 6), "seconds"
        return by_clock, "clock"

    @staticmethod
    def _live_voice_now(v: dict, said: Usage | None) -> float:
        """A live GPT-Live call's voice so far: by the clock at the rate it was placed at (never past its limit), or the
        voice's own count of its seconds where that is more. The clock stands beside the count mid-call: a count that
        has stopped coming never lets a call run past its cap."""
        rate = _f(v.get("rt_usd_per_min"), LIVE_USD_PER_MIN)
        _, voice_usd = meter(_f(v.get("created_at")), clock(), _limit_of(v), rate)
        secs = (said.detail or {}).get("seconds") if said is not None else None
        if isinstance(secs, (int, float)):
            voice_usd = max(voice_usd, round(secs / 60.0 * rate, 6))
        return voice_usd

    # ── calls nobody ended ──
    async def settle(self, sid: str, v: dict | None, reason: str) -> dict | None:
        """Meter a call that is still open now, for a reason other than its caller's end: its session is being
        deleted (the delete keeps only a marker, so this is the last moment its record can be read), or the
        sweep found it. A mint that never finished is closed with nothing to bill: its secret reached nobody.
        None when there was nothing to meter, or 409 while the call's mint commit holds its claim. `v` may be
        the session's record rather than the call's: the call it names is the one settled."""
        if v and reason == "deleted":
            # a call is being placed on the session now: ended as soon as it is named, or, live since `v` was read, read again
            # and ended below (a call deleted by its own id is settled under its own claim, below)
            kept = True
            if str(v.get("kind")) != KIND and str(v.get("backend")) == KIND:
                kept = await self.hang_up_placing(sid)
            if not kept:
                try:
                    v = await self.ports.get(sid) or v
                except Exception:  # noqa: BLE001 — unread: the sweep meters it at its limit
                    return None
        if v and str(v.get("kind")) != KIND and _SID_RE.match(str(v.get("rt_call") or "")):
            call = str(v["rt_call"])
            try:
                cv = await self.ports.get(call)
            except Exception:  # noqa: BLE001 — unread: the sweep meters it at its limit
                return None
            return await self.settle(call, cv, reason) if cv and str(cv.get("kind")) == KIND else None
        if not v or str(v.get("kind")) != KIND or str(v.get("rt_open")) != "1":
            return None
        status = str(v.get("status"))
        if status in ("minting", "failed"):
            claim = f"realtime-mint::{sid}"
            try:
                mine = await self.ports.lock(claim, MINT_CLAIM_S)
            except Exception:  # noqa: BLE001 — unread claim: the next sweep closes it once the store answers
                return None
            if not mine:
                raise _err(409, "session_ending", "This call is being started. Ask again in a moment.", "session_id")
            try:
                cur = await self._read_mint(sid)
                if not cur or str(cur.get("kind")) != KIND or str(cur.get("rt_open")) != "1":
                    return None
                cur_status = str(cur.get("status"))
                if cur_status in ("minting", "failed"):
                    await self.ports.put(sid, {"status": "failed", "rt_open": "0", "rt_end_reason": "not started"})
                    return None
                if cur_status == "deleted":
                    await self.ports.put(sid, {"rt_open": "0"})
                    return None
                if cur_status != LIVE:
                    return None
            finally:
                await self._unlock_mint(sid, claim)
            past = clock() >= _f(cur.get("rt_deadline"))
            if not past and reason in ("minting", "failed"):
                return None
            return await self._finish({**cur, "id": sid}, _time_up(cur) if past else reason)
        past = clock() >= _f(v.get("rt_deadline"))
        return await self._finish({**v, "id": sid}, _time_up(v) if past else reason)

    async def end_calls_of_key(self, key_id: str) -> int:
        """End and bill every open call the API key `key_id` placed: called when that key is revoked. All of them at once,
        so that none waits for another. Then the open calls are read again, for one that was being marked live and one
        whose record came after the first look: at least twice, until none is left, at most KEY_END_TRIES times."""
        if not key_id:
            return 0
        n = 0
        for again in range(KEY_END_TRIES):
            if again:
                await _key_end_wait(KEY_END_STEP_S)
            try:
                due = [v for v in await self.ports.live()
                       if _SID_RE.match(str(v.get("id") or "")) and str(v.get("rt_key") or "") == key_id
                       and str(v.get("status")) in (LIVE, "minting")]
            except Exception:  # noqa: BLE001 — unread is not none: looked at again
                if again + 1 == KEY_END_TRIES:
                    raise
                continue
            if again and not due:
                break
            for out in await asyncio.gather(*(self.settle(str(v["id"]), v, "key_revoked") for v in due), return_exceptions=True):
                if isinstance(out, dict):
                    n += 1
                elif isinstance(out, Exception) and not isinstance(out, HTTPException):
                    print(f"[realtime] a revoked key's call was not ended: {type(out).__name__}", flush=True)
        return n

    async def sweep(self, open_calls: list[dict] | None = None) -> int:
        """Meter every open call its caller will not end: one past its limit (metered at its limit, the most it
        could have run on our side), one whose session left `live` some other way, and close a mint that never
        finished once its time is up. And hang up a relayed call whose tokens so far reached its max_cost_usd.
        `open_calls`: the open calls already read, else read here."""
        n = 0
        spending: list[dict] = []
        for v in (await self.ports.live() if open_calls is None else open_calls):
            sid = str(v.get("id") or "")
            if not _SID_RE.match(sid):
                continue
            status, past = str(v.get("status")), clock() >= _f(v.get("rt_deadline"))
            if status in (LIVE, "minting") and not past:
                if status == LIVE and str(v.get("rt_relayed")) == "1" and _cap(v) is not None:
                    spending.append({**v, "id": sid})
                if status == LIVE and str(v.get("rt_relayed")) == "1":
                    self._spawn_follower(sid)              # a call placed by a process that has since stopped
                continue
            try:
                if await self.settle(sid, v, status or "closed"):
                    n += 1
            except HTTPException:
                pass                                       # another replica is ending it
        return n + await self._stop_spent(spending)

    async def _spend(self, v: dict) -> Usage | None:
        try:
            ref = json.loads(v.get("rt_ref") or "{}")
        except ValueError:
            return None
        try:
            return await asyncio.wait_for(self.provider.usage(ref), SPEND_READ_S)
        except Exception:  # noqa: BLE001 — unread: the next sweep reads it again, and the call's deadline holds
            return None

    async def _stop_spent(self, calls: list[dict]) -> int:
        """Hang up each live relayed call whose tokens so far, read from the harness's record of it as the end
        reads them, have reached its max_cost_usd. A relayed call is billed by its tokens and the harness hangs
        it up only at its max_call_minutes, so without this a call could talk on far past its cap. At most
        SPEND_CHECKS calls are read a sweep, the least lately read first, together, each for at most
        SPEND_READ_S. What it used since the last read is billed too: the cap is where it stops, not its bill."""
        open_ids = {v["id"] for v in calls}
        self._spend_read = {sid: t for sid, t in self._spend_read.items() if sid in open_ids}
        calls = sorted(calls, key=lambda v: self._spend_read.get(v["id"], 0.0))[:SPEND_CHECKS]
        for v in calls:
            self._spend_read[v["id"]] = clock()
        n = 0
        for v, said in zip(calls, await asyncio.gather(*(self._spend(v) for v in calls))):
            cap = _cap(v)
            if cap is not None and is_live(str(v.get("model") or "")):
                # a GPT-Live call: its voice (the clock beside its own count of seconds), never its brain's tokens
                if self._live_voice_now(v, said) < cap:
                    continue
            elif said is None or cap is None or said.usd < cap:
                continue
            try:
                await self._finish(v, "max_cost_usd")
                n += 1
            except HTTPException:
                pass                                       # another replica is ending it, or the end was not written
        return n

    # ── a relayed call, as it happens ──
    def _spawn_follower(self, call: str) -> None:
        if (self.ports.spawn is None or call in self._following or not self.relays()
                or getattr(self.provider, "events", None) is None):
            return
        self._following.add(call)
        try:
            self.ports.spawn(self.follow(call))
        except Exception as e:  # noqa: BLE001 — the end and the sweep still keep and end it
            self._following.discard(call)
            print(f"[realtime] follower not started sid={call}: {type(e).__name__}", flush=True)

    async def keep(self, call: str, v: dict | None = None) -> int:
        """Keep the call's turns that have completed, from the harness's record, in its session's conversation.
        A turn kept before and unchanged is not written again (ports.turns). The number of final turns."""
        if self.ports.turns is None:
            return 0
        v = v if v is not None else await self.ports.get(call)
        if not v or str(v.get("kind")) != KIND or str(v.get("status")) != LIVE:
            return 0
        try:
            ref = json.loads(v.get("rt_ref") or "{}")
        except ValueError:
            return 0
        responses = await self.provider.transcript(ref)
        final: list[dict] = []
        for r in responses or []:
            if str(r.get("status") or "") not in TURN_FINAL:
                break                                      # the turn in progress, and nothing after it, waits
            final.append(r)
        if final:
            await self.ports.turns(call, {**v, "id": call}, final)
        return len(final)

    async def follow(self, call: str) -> None:
        """While the call is live: read the harness's events for it, keep each turn the moment it ends (and again
        when words the caller said reach a turn that has ended), and when the harness says the call is over (the
        device hung up or did not come back, its limit, the provider), end it here: metered, its last turns kept,
        its task no longer running. A stream that breaks is read again, from where it was; a harness that no
        longer holds the call ends it here too (billed by the clock: the record that would say otherwise is gone)."""
        wait, seen = 1.0, -1
        try:
            while True:
                try:
                    v = await self.ports.get(call)
                except Exception:  # noqa: BLE001 — unread: try again
                    v = {}
                if v is None or (v and (str(v.get("kind")) != KIND or str(v.get("status")) != LIVE)):
                    return
                ended = ""
                if v:
                    try:
                        ref = json.loads(v.get("rt_ref") or "{}")
                    except ValueError:
                        return
                    try:
                        ended, seen, read = await self._read_events(call, ref, seen)
                        if read:
                            wait = 1.0
                    except ProviderError as e:
                        if e.status == 404:
                            ended = "provider_lost"
                    except Exception as e:  # noqa: BLE001 — the stream broke: read it again
                        print(f"[realtime] the call's events broke off sid={call}: {type(e).__name__}", flush=True)
                if ended:
                    v = await self.ports.get(call)
                    if v and str(v.get("kind")) == KIND and str(v.get("status")) == LIVE:
                        try:
                            await self._finish({**v, "id": call}, ended)
                        except HTTPException:
                            pass                           # its caller or the sweep is ending it
                    return
                await sleep(wait)
                wait = min(wait * 2, FOLLOW_RETRY_MAX_S)
        finally:
            self._following.discard(call)

    async def _read_events(self, call: str, ref: dict, seen: int) -> tuple[str, int, bool]:
        """One read of the harness's stream for a call, which starts from the call's first event: the events after
        `seen` are handled (a turn's end, or words that reached a turn: its turns are kept). Returns the reason the
        call ended for ("" while it goes on), the last event handled, and whether any event was new."""
        read = False
        async with contextlib.aclosing(self.provider.events(ref)) as stream:     # its connection let go at the end
            async for ev in stream:
                n = ev.get("sequence_number")
                if isinstance(n, int):
                    if n <= seen:
                        continue
                    seen = n
                read = True
                kind = str(ev.get("type") or "")
                if kind in ("response.completed", "response.failed", "response.incomplete",
                            "realtime.input_transcript.done"):
                    try:
                        await self.keep(call)
                    except Exception as e:  # noqa: BLE001 — kept at the next turn, or at the end
                        print(f"[realtime] turns not kept yet sid={call}: {type(e).__name__}", flush=True)
                elif kind == "realtime.session.ended":
                    return HARNESS_END_REASON.get(str(ev.get("reason") or ""), "ended"), seen, read
        return "", seen, read

    async def stream(self, p: dict, session_id: str, session: dict) -> typing.AsyncIterator[dict]:
        """What a client watching a session is sent (GET /v1/sessions/{id}/events): while a call is live on it, the
        call from its first event, as CallStream makes it, until realtime.session.ended. With none live, that one
        event at once, with the reason the last call ended for (`no_call` when it never had one)."""
        v = await self.live_call(session)
        events = getattr(self.provider, "events", None)
        if v is None or str(v.get("rt_relayed")) != "1" or events is None:
            last = str((session or {}).get("rt_call") or "")
            reason = ""
            if _SID_RE.match(last):
                try:
                    reason = str((await self.ports.get(last) or {}).get("rt_end_reason") or "")
                except Exception:  # noqa: BLE001
                    reason = ""
            yield {"type": "realtime.session.ended", "sequence_number": 0, "reason": reason or "no_call",
                   "session_id": session_id}
            return
        try:
            ref = json.loads(v.get("rt_ref") or "{}")
        except ValueError:
            ref = {}
        cs = CallStream(session_id, v["id"], str(v.get("model") or MODEL), prev=str(v.get("rt_prev") or "") or None,
                        notice=str(v.get("rt_notice") or ""), started=_f(v.get("created_at")),
                        voice=str(v.get("rt_voice") or ""))
        for out in cs.opening():
            yield out
        try:
            async with contextlib.aclosing(events(ref)) as stream:      # its connection let go when the call ends
                async for ev in stream:
                    for out in cs.feed(ev):
                        yield out
                    if str(ev.get("type") or "") == "realtime.session.ended":
                        return
        except ProviderError as e:
            if e.status == 404:                            # the harness holds the call no more: it is over
                for out in cs.feed({"type": "realtime.session.ended", "reason": "provider_lost"}):
                    yield out

    async def sweep_once(self) -> int:
        """One sweep, by one replica: the open calls are read first, and with none open nothing else is done (no
        lock, no provider, no harness), so an instance that serves no calls pays one read a minute."""
        open_calls = await self.ports.live()
        if not open_calls or not await self.ports.lock("realtime-sweep", SWEEP_EVERY_S - 5):
            return 0
        return await self.sweep(open_calls)

    async def sweep_forever(self) -> None:
        """Runs whatever the switch says: a call placed before the switch went off is still ended and metered."""
        while True:
            await asyncio.sleep(SWEEP_EVERY_S)
            try:
                await self.sweep_once()
            except Exception as e:  # noqa: BLE001
                print(f"[realtime] sweep failed: {type(e).__name__}", flush=True)
