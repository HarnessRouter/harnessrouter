"""A voice call relayed by a Realtime Harness: the plane's second provider, on ports a test owns.

The harness and Azure are one httpx MockTransport that tells them apart by host. What is asserted is what
the harness was asked and with which key, what Azure was asked and when, what the caller was answered,
what was recorded, what was billed and which words were kept. The gateway's own wiring of this (the
per-call token, the route, the plugs server's address) is tested at the end, on the app.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import os
import pathlib
import re
import sys
import time

import httpx
import pytest
from fastapi import HTTPException

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import realtime_plane as rp  # noqa: E402
from test_realtime_plane import AZURE_KEY, HID, HV, MCP_TOOLS, NOW_T0, ORG, P, PROMPT, SECRET, T0, World  # noqa: E402

OPERATOR_KEY = "SENTINEL-operator-key"
UPSTREAM_TOKEN = "SENTINEL-upstream-token"
PLUGS_CRED = "SENTINEL-plugs-credential"
CONNECT_TOKEN = "connect-token-for-the-device"
BASE, PUBLIC = "http://rth.internal:8790", "wss://voice.example"
SERVERS = [{"name": "plugs", "url": "http://127.0.0.1:8080/v1/mcp/plugs", "transport": "http",
            "headers": {"Authorization": f"Bearer {PLUGS_CRED}"}}]
TURNS = [
    {"id": "resp_1", "object": "response", "status": "completed",
     "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Any open pull requests?"}]}],
     "output": [{"type": "function_call", "call_id": "c1", "name": "github__list_pull_requests", "arguments": "{}"},
                {"type": "function_call_output", "call_id": "c1", "output": "2 open"},
                {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Two are open."}]}],
     "usage": {"input_tokens": 1000, "output_tokens": 300, "total_tokens": 1300, "cache_read_tokens": 200,
               "input_audio_tokens": 600, "output_audio_tokens": 250}},
    {"id": "resp_2", "object": "response", "status": "cancelled", "input": [], "output": [], "usage": None},
]
# 1000 in: 600 audio, 400 text, 200 cached (counted against the text). 300 out: 250 audio, 50 text.
TURNS_USD = (200 * 4.00 + 600 * 32.00 + 200 * 0.40 + 50 * 24.00 + 250 * 64.00) / 1_000_000


class Harness:
    """The Realtime Harness's API as this gateway uses it."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.create_status, self.turns, self.down = 201, [dict(t) for t in TURNS], False
        self.order: list[str] = []
        # fields of the call's record beside its turns: a harness that keeps the call's own usage total says
        # {"usage": ..., "unanswered_input": [...]}; an older one says neither
        self.record: dict = {}
        # what GET /v1/sessions/{id}/events streams, as written on the wire
        self.events_status, self.events_body = 200, ""

    def handle(self, r: httpx.Request) -> httpx.Response:
        self.calls.append(r)
        if self.down:
            raise httpx.ConnectError("no route to the harness")
        if r.method == "POST" and r.url.path == "/v1/realtime/sessions":
            self.order.append("create")
            if self.create_status != 201:
                return httpx.Response(self.create_status, json={"error": {"code": "invalid_input",
                                                                           "message": f"no, and {OPERATOR_KEY}"}})
            return httpx.Response(201, json={"id": "hsess_relay1", "object": "session", "kind": "realtime", "status": "connecting",
                                             "connect": {"transport": "websocket", "url": "ws://rth.internal:8790/v1/realtime/connect",
                                                         "token": CONNECT_TOKEN, "expires_at": "2030-03-17T17:47:40Z"}})
        if r.method == "POST" and r.url.path == "/v1/sessions/hsess_relay1/cancel":
            self.order.append("cancel")
            return httpx.Response(200, json={"id": "hsess_relay1", "status": "ended"})
        if r.method == "GET" and r.url.path == "/v1/sessions/hsess_relay1/events":
            self.order.append("events")
            if self.events_status != 200:
                return httpx.Response(self.events_status, json={"error": {"code": "session_not_found"}})
            return httpx.Response(200, content=self.events_body.encode(), headers={"content-type": "text/event-stream"})
        if r.method == "GET" and r.url.path == "/v1/sessions/hsess_relay1":
            self.order.append("read")
            return httpx.Response(200, json={"id": "hsess_relay1", "status": "ended", "responses": self.turns,
                                             **self.record})
        return httpx.Response(404, json={"error": {"code": "session_not_found"}})

    def body(self, i: int = 0) -> dict:
        return json.loads(self.calls[i].content)


class Relay(World):
    """The plane's ports with the harness as the provider, and Azure behind it."""

    def __init__(self, monkeypatch, base=BASE, public=PUBLIC, key=OPERATOR_KEY):
        super().__init__(monkeypatch)
        self.rth, self.kept = Harness(), []
        self.servers_for: list[tuple] = []
        monkeypatch.setattr(rp, "transport", httpx.MockTransport(
            lambda r: self.rth.handle(r) if r.url.host == "rth.internal" else self.az.handle(r)))
        self.azure = self.provider
        self.provider = rp.HarnessRealtime(self.azure, key=lambda: key, base=base, public=public,
                                           upstream=lambda sid: (f"http://127.0.0.1:8080/v1/realtime/upstream?for={sid}", UPSTREAM_TOKEN))
        ports = self.svc.ports
        ports.servers, ports.turns = self.servers, self.turns
        self.svc = rp.Service(self.provider, ports)

    async def servers(self, hid, sid, until):
        self.servers_for.append((hid, sid, until))
        return [dict(s) for s in SERVERS]

    async def turns(self, sid, rec, responses):
        self.kept.append((sid, dict(rec), responses))

    def upstream(self, sid):
        return asyncio.run(self.svc.upstream(sid))


@pytest.fixture
def r(monkeypatch):
    relay = Relay(monkeypatch)
    relay.waited = []

    async def pause(s):                     # a wait for a call's credential passes on the test's clock
        relay.waited.append(round(s, 2))
        relay.now[0] += s
    monkeypatch.setattr(rp, "pause", pause)

    async def claim_pause(s):               # a wait for the claim: a turn of the loop, so the claim's holder runs
        await asyncio.sleep(0)
    monkeypatch.setattr(rp, "claim_pause", claim_pause)
    return relay


def _refused(fn) -> HTTPException:
    with pytest.raises(HTTPException) as e:
        fn()
    return e.value


# ── placing the call ────────────────────────────────────────────────────────────────────────────
def test_a_relayed_call_is_created_on_the_harness_with_the_gateways_configuration_and_its_two_credentials(r):
    out = r.create(voice="cedar", max_minutes=7)
    sid = out["session_id"]
    (req,) = r.rth.calls
    assert str(req.url) == BASE + "/v1/realtime/sessions" and req.headers["authorization"] == f"Bearer {OPERATOR_KEY}"
    body = r.rth.body()
    assert body["transport"] == "websocket" and body["model"] == rp.MODEL
    h = body["harness"]
    assert h["id"] == HID and h["name"] == "Neo" and h["voice"] == "cedar" and h["max_call_minutes"] == 7
    assert h["instructions"] == f"{PROMPT}\n\n{rp.CALL_NOTE}\n\n{NOW_T0}" and h["mcp_servers"] == SERVERS
    assert body["upstream"] == {"url": f"http://127.0.0.1:8080/v1/realtime/upstream?for={sid}", "token": UPSTREAM_TOKEN}
    assert r.servers_for == [(HID, sid, T0 + 7 * 60)]                   # its credential lasts as long as the call
    assert r.az.calls == []                                   # the provider is asked when the harness connects, not now
    # the caller is answered the harness's connect token and the address a device reaches the harness at
    assert out["transport"] == "websocket" and out["connect_url"] == PUBLIC + "/v1/realtime/connect"
    assert out["client_secret"] == CONNECT_TOKEN and "webrtc_url" not in out
    assert out["tools"] == ["github__list_pull_requests", "github__merge_pull_request"] and out["voice"] == "cedar"
    rec = r.records[sid]
    assert rec["status"] == "live" and rec["rt_provider"] == "harness" and rec["rt_relayed"] == "1"
    assert json.loads(rec["rt_tools"]) == [] and json.loads(rec["rt_ref"]) == {"provider": "harness", "session": "hsess_relay1",
                                                                              "model": rp.MODEL}
    kept = json.dumps(out) + json.dumps(r.records) + json.dumps(r.cards, default=str)
    for secret in (OPERATOR_KEY, UPSTREAM_TOKEN, PLUGS_CRED, AZURE_KEY):
        assert secret not in kept
    assert CONNECT_TOKEN not in json.dumps(r.records) + json.dumps(r.cards, default=str)


def test_the_plugs_credential_of_a_call_with_a_cost_limit_lasts_until_that_limit(r):
    sid = r.create(max_minutes=30, max_cost_usd=0.2)["session_id"]        # two minutes at the clock's rate
    assert r.servers_for == [(HID, sid, T0 + 120)] == [(HID, sid, float(r.records[sid]["rt_deadline"]))]


def test_the_transcription_deployment_is_the_harnesss_to_set_when_the_instance_names_one(r, monkeypatch):
    r.create()
    assert "transcription_model" not in r.rth.body()["harness"]
    monkeypatch.setattr(rp, "TRANSCRIBE", "gpt-4o-transcribe")
    r.create()
    assert r.rth.body(1)["harness"]["transcription_model"] == "gpt-4o-transcribe"


def test_page_tools_cannot_join_a_relayed_call_and_nothing_is_started(r):
    e = _refused(lambda: r.create(client_tools=[{"name": "page_make_company"}]))
    assert e.status_code == 422 and "client_tools" in str(e.detail)
    assert r.records == {} and r.rth.calls == []


@pytest.mark.parametrize("missing", ["base", "public", "key"])
def test_a_harness_the_instance_does_not_name_starts_nothing(monkeypatch, missing):
    r = Relay(monkeypatch, **{missing: ""})
    e = _refused(r.create)
    assert e.status_code == 503 and rp.HARNESS_NOT_SET_UP in str(e.detail)
    (rec,) = r.records.values()
    assert rec["status"] == "failed" and rec["rt_open"] == "0" and r.rth.calls == [] and r.posted == []


def test_a_harness_that_refuses_or_cannot_be_reached_starts_nothing_and_its_words_are_not_passed_on(r):
    r.rth.create_status = 400
    e = _refused(r.create)
    assert e.status_code == 503 and "HTTP 400, invalid_input" in str(e.detail) and OPERATOR_KEY not in str(e.detail)
    r.rth.create_status, r.rth.down = 201, True
    e = _refused(r.create)
    assert e.status_code == 502 and "could not be reached (ConnectError)" in str(e.detail)
    assert [v["status"] for v in r.records.values()] == ["failed", "failed"] and r.posted == []


def test_a_relayed_call_whose_record_cannot_be_marked_live_is_hung_up_and_its_token_not_handed_out(r):
    n, put = [0], r.svc.ports.put

    async def flaky(sid, props):
        n[0] += 1
        return False if n[0] == 2 else await put(sid, props)
    r.svc.ports.put = flaky
    e = _refused(r.create)
    assert e.status_code == 503 and CONNECT_TOKEN not in str(e.detail)
    assert r.rth.order == ["create", "cancel"]                          # what the harness started, it was told to end
    (rec,) = r.records.values()
    assert rec["status"] == "failed" and rec["rt_open"] == "0" and r.posted == []


# ── tools ───────────────────────────────────────────────────────────────────────────────────────
def test_the_tool_calls_route_runs_nothing_for_a_relayed_call(r):
    sid = r.create()["session_id"]
    out = r.tool(sid)
    assert out["status"] == "refused" and "run by the harness" in out["detail"] and r.ran == []


# ── the call's way to the provider ──────────────────────────────────────────────────────────────
def test_the_harness_is_given_a_provider_credential_per_connection_and_only_so_many(r):
    sid = r.create(voice="cedar")["session_id"]
    out = r.upstream(sid)
    assert out == {"client_secret": SECRET, "webrtc_url": "https://voice-res.openai.azure.com/openai/v1/realtime/calls",
                   "deployment": "gpt-realtime-2-1"}
    sess = r.az.body()["session"]
    assert sess["instructions"] == "" and "tools" not in sess       # the harness sets both on its connection
    assert sess["audio"]["output"]["voice"] == "cedar" and r.az.calls[0].headers["api-key"] == AZURE_KEY
    first_minute = rp.UPSTREAM_BASE + rp.UPSTREAM_PER_MINUTE
    for _ in range(first_minute - 1):
        r.now[0] += rp.UPSTREAM_PACE_S                       # each at the pace: only the count is reached
        r.upstream(sid)
    r.now[0] += rp.UPSTREAM_PACE_S
    e = _refused(lambda: r.upstream(sid))
    assert e.status_code == 429 and len(r.az.calls) == first_minute
    assert r.records[sid]["rt_upstream"] == str(first_minute)


def test_the_bound_grows_with_every_minute_the_call_has_started(r):
    """A GPT-Live call opens a new voice each time the caller cuts in while the old one talks (Realtime Harness
    0.4.2): no fixed count covers a long call."""
    sid = r.create(max_minutes=5)["session_id"]
    first_minute = rp.UPSTREAM_BASE + rp.UPSTREAM_PER_MINUTE
    for _ in range(first_minute):
        r.now[0] += rp.UPSTREAM_PACE_S
        r.upstream(sid)
    r.now[0] += rp.UPSTREAM_PACE_S
    assert _refused(lambda: r.upstream(sid)).status_code == 429
    r.now[0] = T0 + 61                                     # the second minute has started
    for _ in range(rp.UPSTREAM_PER_MINUTE):
        r.now[0] += rp.UPSTREAM_PACE_S
        r.upstream(sid)
    r.now[0] += rp.UPSTREAM_PACE_S
    assert _refused(lambda: r.upstream(sid)).status_code == 429
    assert r.records[sid]["rt_upstream"] == str(first_minute + rp.UPSTREAM_PER_MINUTE)


def test_credentials_come_in_bursts_of_two_and_one_asked_for_too_soon_waits_its_turn_and_is_never_refused_for_it(r):
    sid = r.create()["session_id"]
    assert rp.UPSTREAM_BURST == 2
    r.upstream(sid)
    r.now[0] += 0.5
    assert r.upstream(sid)["client_secret"] == SECRET       # a burst of two: the second at once (a cut-in's voice)
    assert r.waited == []
    r.now[0] += 0.5
    assert r.upstream(sid)["client_secret"] == SECRET       # the third waits for the bucket's next one, then is given:
    assert r.waited == [round(rp.UPSTREAM_PACE_S - 1.0, 2)]  # one pace after the first, 1.0 s after it was asked
    assert r.records[sid]["rt_upstream"] == "3"
    r.now[0] += rp.UPSTREAM_PACE_S + 1
    r.upstream(sid)
    assert r.waited == [round(rp.UPSTREAM_PACE_S - 1.0, 2)]  # one that comes after the pace does not wait


def test_a_drop_right_after_two_quick_cut_ins_waits_and_is_served(r):
    """A dropped connection's replacement that is refused ends the call (Realtime Harness 0.4.2): so the drop that
    follows two cut-ins at once waits for the pace, at most UPSTREAM_PACE_S, and is given its credential."""
    sid = r.create()["session_id"]
    r.upstream(sid)                                          # the call's first connection
    r.now[0] += 30
    r.upstream(sid)                                          # a cut-in's new voice
    r.now[0] += 0.1
    r.upstream(sid)                                          # another cut-in at once
    r.now[0] += 0.1
    assert r.upstream(sid)["client_secret"] == SECRET       # then the connection drops: its replacement waits, served
    assert len(r.waited) == 1 and 0 < r.waited[0] <= rp.UPSTREAM_PACE_S
    assert r.records[sid]["rt_upstream"] == "4" and r.records[sid]["rt_open"] == "1"


def test_a_request_that_finds_the_claim_held_waits_for_it(r):
    sid = r.create()["session_id"]
    claim = f"realtime-upstream::{sid}"
    r.locks.add(claim)                                       # another connection's ask holds it
    released = []

    polls = []

    async def claim_pause(s):
        polls.append(s)
        if len(polls) == 3 and not released:
            r.locks.discard(claim)                           # ... and lets it go
            released.append(True)
    rp.claim_pause, keep = claim_pause, rp.claim_pause
    try:
        assert r.upstream(sid)["client_secret"] == SECRET and released == [True] and r.waited == []
        r.locks.add(claim)
        polls.clear()
        e = _refused(lambda: r.upstream(sid))               # held past UPSTREAM_CLAIM_WAIT_S: 409, as before
        assert e.status_code == 409 and sum(polls) == pytest.approx(rp.UPSTREAM_CLAIM_WAIT_S)
    finally:
        rp.claim_pause = keep
        r.locks.discard(claim)


def test_a_record_written_before_the_burst_refills_from_empty(r):
    sid = r.create()["session_id"]
    r.upstream(sid)
    r.records[sid].pop("rt_upstream_bucket", None)            # as the last release wrote it: no bucket
    r.now[0] += 0.5
    assert r.upstream(sid)["client_secret"] == SECRET
    assert r.waited == [round(rp.UPSTREAM_PACE_S - 0.5, 2)]   # one every UPSTREAM_PACE_S, as before


def test_no_credential_for_a_call_that_is_over_past_its_time_unknown_or_not_relayed(r, monkeypatch):
    sid = r.create(max_minutes=1)["session_id"]
    r.now[0] = T0 + 61
    assert _refused(lambda: r.upstream(sid)).status_code == 403            # past its time
    r.now[0] = T0
    r.end(sid)
    assert _refused(lambda: r.upstream(sid)).status_code == 403            # over
    assert _refused(lambda: r.upstream(rp.SID_PREFIX + "0" * 32)).status_code == 403
    assert _refused(lambda: r.upstream("not an id")).status_code == 403
    # a call placed directly before the instance moved to a harness is still not a relayed one
    sid3 = r.create()["session_id"]
    r.records[sid3]["rt_relayed"] = "0"
    assert _refused(lambda: r.upstream(sid3)).status_code == 403 and r.az.calls == []
    direct = World(monkeypatch)                                           # a call the browser holds with Azure itself
    sid2 = direct.create()["session_id"]
    n = len(direct.az.calls)
    assert _refused(lambda: asyncio.run(direct.svc.upstream(sid2))).status_code == 403
    assert len(direct.az.calls) == n and r.az.calls == []


def test_requests_that_arrive_together_are_not_given_more_than_a_call_can_need(r):
    sid = r.create()["session_id"]
    put = r.svc.ports.put

    async def slow_put(s, props):                          # a store's write awaits its I/O
        await asyncio.sleep(0.01)
        return await put(s, props)
    r.svc.ports.put = slow_put

    async def together(n):
        return await asyncio.gather(*[r.svc.upstream(sid) for _ in range(n)], return_exceptions=True)
    answers = asyncio.run(together(12)) + asyncio.run(together(12))
    given = [o for o in answers if isinstance(o, dict)]
    refused = [o for o in answers if isinstance(o, HTTPException)]
    assert len(given) + len(refused) == len(answers)
    for _ in range(rp.UPSTREAM_BASE + rp.UPSTREAM_PER_MINUTE):
        try:
            given.append(r.upstream(sid))
        except HTTPException as e:
            refused.append(e)
    # the count holds: at most a first minute's were ever given, and the record counts exactly those given
    assert 1 <= len(given) <= rp.UPSTREAM_BASE + rp.UPSTREAM_PER_MINUTE and len(r.az.calls) == len(given)
    assert r.records[sid]["rt_upstream"] == str(len(given))
    assert {e.status_code for e in refused} <= {409, 429}
    assert f"realtime-upstream::{sid}" not in r.locks        # and the claim was let go


def test_a_credential_count_whose_claim_cannot_be_taken_gives_nothing(r):
    sid = r.create()["session_id"]
    r.lock_fails = True
    assert _refused(lambda: r.upstream(sid)).status_code == 503
    r.lock_fails = False
    r.locks.add(f"realtime-upstream::{sid}")                 # another request holds it
    assert _refused(lambda: r.upstream(sid)).status_code == 409
    assert r.az.calls == [] and "rt_upstream" not in r.records[sid]
    r.locks.clear()
    assert r.upstream(sid)["client_secret"] == SECRET and r.records[sid]["rt_upstream"] == "1"


def test_a_credential_that_cannot_be_counted_or_minted_is_not_given(r):
    sid = r.create()["session_id"]
    r.put_ok = False
    assert _refused(lambda: r.upstream(sid)).status_code == 503 and r.az.calls == []
    r.put_ok, r.az.status = True, 404
    e = _refused(lambda: r.upstream(sid))
    assert e.status_code == 503 and "DeploymentNotFound" in str(e.detail) and AZURE_KEY not in str(e.detail)


# ── the end ─────────────────────────────────────────────────────────────────────────────────────
def test_ending_hangs_up_on_the_harness_first_then_bills_by_its_tokens_and_keeps_what_was_said(r):
    sid = r.create()["session_id"]
    r.rth.order.clear()
    r.now[0] = T0 + 90
    out = r.end(sid)
    assert r.rth.order[0] == "cancel" and set(r.rth.order[1:]) == {"read"}        # hung up before it was asked
    assert out == {"minutes": 1.5, "spend_usd": round(TURNS_USD, 6)} and out["spend_usd"] != 0.15   # not the clock's figure
    rec = r.records[sid]
    assert rec["status"] == "done" and rec["rt_billed_by"] == "tokens" and rec["rt_turns"] == "2"
    assert [(u[0], u[1], u[2]) for u in r.posted] == [(ORG, rp.METRIC, round(TURNS_USD, 6))]
    ((kept_sid, kept_rec, responses),) = r.kept
    assert kept_sid == sid and kept_rec["status"] == "done" and [t["id"] for t in responses] == ["resp_1", "resp_2"]
    assert r.end(sid) == out and len(r.posted) == 1 and len(r.kept) == 1          # once


def test_the_log_says_what_a_call_was_billed_by_and_how_many_turns_it_had(r, capsys):
    sid = r.create()["session_id"]
    r.end(sid)
    assert f"ended sid={sid} reason=ended minutes=0.0 usd={round(TURNS_USD, 6)} billed_by=tokens turns=2" in capsys.readouterr().out


HEAVY = [{"id": "resp_x", "status": "completed", "input": [], "output": [],
          "usage": {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "cache_read_tokens": 0,
                    "input_audio_tokens": 1_000_000, "output_audio_tokens": 1_000_000}}]


def test_a_relayed_call_is_billed_what_it_used_whatever_its_cap_and_the_harness_is_told_where_it_stops(r):
    # a caller's max_cost_usd of $0.0001 is a call of 0.001 minutes at the clock's rate: what the harness is
    # told, and the record's deadline. The tokens it used are billed, never cut down to the cap
    sid = r.create(max_cost_usd=0.0001, max_minutes=30)["session_id"]
    assert r.rth.body()["harness"]["max_call_minutes"] == pytest.approx(0.001)
    assert float(r.records[sid]["rt_deadline"]) == pytest.approx(T0 + 0.06)
    r.rth.turns = [dict(t) for t in HEAVY]
    r.now[0] = T0 + 29 * 60
    out = r.end(sid)
    assert out["spend_usd"] == 96.0 and r.records[sid]["rt_end_reason"] == "max_cost_usd"
    assert [(u[1], u[2]) for u in r.posted] == [(rp.METRIC, 96.0)]


def test_a_relayed_call_with_no_cap_is_told_its_max_minutes(r):
    r.create(max_minutes=12)
    assert r.rth.body()["harness"]["max_call_minutes"] == 12


def test_the_sweep_hangs_up_a_relayed_call_whose_tokens_reached_its_cap(r):
    sid = r.create(max_cost_usd=0.05, max_minutes=30)["session_id"]        # half a minute at the clock's rate
    r.rth.turns = []
    r.rth.order.clear()
    r.now[0] = T0 + 10
    assert asyncio.run(r.svc.sweep()) == 0 and r.rth.order == ["read"]     # nothing used yet: it goes on
    assert r.records[sid]["status"] == "live"
    r.rth.turns = [dict(t) for t in HEAVY]                                  # it talked: $96 so far
    r.rth.order.clear()
    assert asyncio.run(r.svc.sweep()) == 1
    assert r.rth.order[:2] == ["read", "cancel"]                            # read, then hung up
    rec = r.records[sid]
    assert rec["status"] == "done" and rec["rt_end_reason"] == "max_cost_usd" and rec["rt_billed_by"] == "tokens"
    assert [(u[1], u[2]) for u in r.posted] == [(rp.METRIC, 96.0)]          # what it used, not the cap
    assert asyncio.run(r.svc.sweep()) == 0 and len(r.posted) == 1


def test_the_sweep_reads_no_harness_for_a_call_with_no_cap_and_goes_on_under_it(r):
    r.create(max_minutes=30)
    sid = r.create(max_cost_usd=10.0, max_minutes=30)["session_id"]
    r.rth.order.clear()
    r.now[0] = T0 + 60
    assert asyncio.run(r.svc.sweep()) == 0
    assert r.rth.order == ["read"] and r.records[sid]["status"] == "live"  # one read: the capped call, under its cap


def test_the_sweeps_spend_reads_are_bounded_in_number_and_in_time(r, monkeypatch):
    monkeypatch.setattr(rp, "SPEND_CHECKS", 2)
    monkeypatch.setattr(rp, "SPEND_READ_S", 0.05)
    sids = [r.create(max_cost_usd=10.0, max_minutes=30)["session_id"] for _ in range(3)]
    read: list[str] = []

    async def usage(ref):
        read.append(ref["session"])
        await asyncio.sleep(1)                                              # a harness slower than the bound
        return rp.Usage(99.0)
    for i, sid in enumerate(sids):
        r.records[sid]["rt_ref"] = json.dumps({"provider": "harness", "session": f"h{i}"})
    monkeypatch.setattr(r.provider, "usage", usage)
    r.now[0] = T0 + 60
    t = time.monotonic()
    assert asyncio.run(r.svc.sweep()) == 0                                  # unread in time: nothing is ended
    assert time.monotonic() - t < 0.5 and len(read) == 2                    # the reads ran together, each cut off
    r.now[0] += 60
    asyncio.run(r.svc.sweep())
    assert len(read) == 4 and "h2" in read[2:]                              # the one not read last time is read first
    assert all(r.records[s]["status"] == "live" for s in sids)


def test_a_call_whose_turns_report_no_usage_is_billed_by_the_clock(r):
    r.rth.turns = [{**TURNS[1]}]
    sid = r.create()["session_id"]
    r.now[0] = T0 + 60
    assert r.end(sid) == {"minutes": 1.0, "spend_usd": 0.1}
    assert r.records[sid]["rt_billed_by"] == "clock" and len(r.kept) == 1


def test_a_call_in_which_nothing_was_said_or_used_is_billed_nothing(r):
    # the record says so in full: no turn, nothing the caller said left unanswered, and no usage on the call
    r.rth.turns, r.rth.record = [], {"usage": None, "unanswered_input": []}
    sid = r.create(max_minutes=1)["session_id"]
    r.now[0] = T0 + 60
    assert r.end(sid) == {"minutes": 1.0, "spend_usd": 0.0}                # not the clock's $0.10
    rec = r.records[sid]
    assert rec["rt_billed_by"] == "tokens" and rec["rt_turns"] == "0" and r.kept == []
    assert [(u[1], u[2]) for u in r.posted] == [(rp.METRIC, 0.0)]


CALL_USAGE = {"input_tokens": 4000, "output_tokens": 900, "total_tokens": 4900, "cache_read_tokens": 0,
              "input_audio_tokens": 3500, "output_audio_tokens": 800}
CALL_USAGE_USD = (500 * 4.00 + 3500 * 32.00 + 100 * 24.00 + 800 * 64.00) / 1_000_000
SAID = [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Read me the list."}]}]


def test_a_caller_who_cancels_every_answer_on_a_harness_that_keeps_no_call_total_is_billed_by_the_clock(r):
    # no turn opened (each answer was cut off before its first word), so the harness dropped the usage and the
    # record holds no turn: the provider still transcribed and generated, and the call is not free
    r.rth.turns = []
    sid = r.create(max_minutes=30)["session_id"]
    r.now[0] = T0 + 30 * 60
    assert r.end(sid) == {"minutes": 30.0, "spend_usd": 3.0}
    assert r.records[sid]["rt_billed_by"] == "clock"


def test_a_caller_who_cancels_every_answer_is_billed_the_calls_own_usage(r):
    r.rth.turns, r.rth.record = [], {"usage": dict(CALL_USAGE), "unanswered_input": SAID}
    sid = r.create(max_minutes=30)["session_id"]
    r.now[0] = T0 + 30 * 60
    assert r.end(sid) == {"minutes": 30.0, "spend_usd": round(CALL_USAGE_USD, 6)}
    assert r.records[sid]["rt_billed_by"] == "tokens"


def test_words_waiting_for_an_answer_with_no_usage_reported_are_billed_by_the_clock(r):
    r.rth.turns, r.rth.record = [], {"usage": None, "unanswered_input": SAID}
    sid = r.create()["session_id"]
    r.now[0] = T0 + 60
    assert r.end(sid) == {"minutes": 1.0, "spend_usd": 0.1} and r.records[sid]["rt_billed_by"] == "clock"


def test_the_calls_own_total_is_billed_when_it_is_more_than_its_turns(r):
    r.rth.record = {"usage": dict(CALL_USAGE), "unanswered_input": []}
    sid = r.create()["session_id"]
    assert r.end(sid)["spend_usd"] == round(max(CALL_USAGE_USD, TURNS_USD), 6)
    r2_sid = r.create()["session_id"]
    r.rth.record = {"usage": {"input_tokens": 1, "output_tokens": 0}, "unanswered_input": []}
    assert r.end(r2_sid)["spend_usd"] == round(TURNS_USD, 6)                # never under what the turns say


@pytest.mark.parametrize("record", [{"usage": "junk", "unanswered_input": []}, {"unanswered_input": []},
                                    {"usage": None}, {"usage": None, "unanswered_input": "no"}],
                         ids=["junk-usage", "no-usage-field", "no-unanswered-field", "junk-unanswered"])
def test_a_record_that_cannot_say_nothing_happened_is_billed_by_the_clock(r, record):
    r.rth.turns, r.rth.record = [], record
    sid = r.create()["session_id"]
    r.now[0] = T0 + 60
    assert r.end(sid) == {"minutes": 1.0, "spend_usd": 0.1} and r.records[sid]["rt_billed_by"] == "clock"


def test_a_record_that_does_not_say_it_has_no_turns_is_not_read_as_a_silent_call(r):
    class NoList(type(r.rth)):
        def handle(self, req):
            out = super().handle(req)
            if req.method == "GET":
                return httpx.Response(200, json={"id": "hsess_relay1", "status": "ended"})     # no `responses` at all
            return out
    r.rth.__class__ = NoList
    sid = r.create()["session_id"]
    r.now[0] = T0 + 60
    assert r.end(sid) == {"minutes": 1.0, "spend_usd": 0.1} and r.records[sid]["rt_billed_by"] == "clock"


def test_a_record_the_harness_will_not_give_is_not_read_as_a_silent_call(r):
    class Gone(type(r.rth)):
        def handle(self, req):
            out = super().handle(req)
            return httpx.Response(500, json={"error": {"code": "server_error"}}) if req.method == "GET" else out
    r.rth.__class__ = Gone
    sid = r.create()["session_id"]
    r.now[0] = T0 + 60
    assert r.end(sid) == {"minutes": 1.0, "spend_usd": 0.1} and r.records[sid]["rt_billed_by"] == "clock" and r.kept == []


def test_a_harness_that_is_away_at_the_end_leaves_a_call_that_is_ended_and_billed_by_the_clock(r, capsys):
    sid = r.create()["session_id"]
    r.rth.down = True
    r.now[0] = T0 + 60
    assert r.end(sid) == {"minutes": 1.0, "spend_usd": 0.1}
    assert r.records[sid]["status"] == "done" and r.records[sid]["rt_billed_by"] == "clock" and r.kept == []
    said = capsys.readouterr().out
    assert "provider end failed" in said and "provider usage or transcript failed" in said and OPERATOR_KEY not in said


def test_a_call_nobody_ended_is_hung_up_at_its_max_minutes(r):
    sid = r.create(max_minutes=1)["session_id"]
    r.rth.order.clear()
    r.now[0] = T0 + 200
    assert asyncio.run(r.svc.sweep()) == 1
    assert r.rth.order[0] == "cancel"                                    # the gateway can hang up a relayed call
    assert r.records[sid]["rt_end_reason"] == "max_minutes" and r.records[sid]["rt_billed_by"] == "tokens"


def test_a_call_whose_session_is_being_deleted_is_hung_up_and_billed_and_its_words_are_not_kept(r):
    sid = r.create()["session_id"]
    r.rth.order.clear()
    out = asyncio.run(r.svc.settle(sid, r.records[sid], "deleted"))
    assert out["spend_usd"] == round(TURNS_USD, 6) and r.rth.order[0] == "cancel"
    assert r.kept == [] and len(r.posted) == 1


def test_words_that_cannot_be_kept_do_not_undo_the_end(r, capsys):
    async def broken(sid, rec, responses):
        raise RuntimeError("store down")
    r.svc.ports.turns = broken
    sid = r.create()["session_id"]
    assert r.end(sid)["spend_usd"] == round(TURNS_USD, 6) and r.records[sid]["status"] == "done"
    assert "transcript not kept" in capsys.readouterr().out


# ── the price of a call's tokens ────────────────────────────────────────────────────────────────
def test_tokens_are_priced_by_kind_and_cached_ones_are_counted_against_the_text_first():
    usd, t = rp.tokens_usd(TURNS)
    assert usd == round(TURNS_USD, 6) and t["input_tokens"] == 1000 and t["output_audio_tokens"] == 250
    # more cached than there is text: the rest were audio
    usd, _ = rp.tokens_usd([{"usage": {"input_tokens": 1000, "input_audio_tokens": 900, "cache_read_tokens": 300, "output_tokens": 0}}])
    assert usd == round((0 * 4.00 + 700 * 32.00 + 300 * 0.40) / 1_000_000, 6)
    # figures a provider could not mean are held to what the totals allow
    usd, _ = rp.tokens_usd([{"usage": {"input_tokens": 100, "input_audio_tokens": 500, "cache_read_tokens": 900,
                                       "output_tokens": 10, "output_audio_tokens": 50}}])
    assert usd == round((100 * 0.40 + 10 * 64.00) / 1_000_000, 6)
    assert rp.tokens_usd([{"usage": {"input_tokens": "x", "output_tokens": -5}}]) == (0.0, {
        "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "input_audio_tokens": 0, "output_audio_tokens": 0,
        "input_image_tokens": 0, "cache_read_image_tokens": 0})


def test_the_prices_are_the_vendors_published_ones():
    assert rp.USD_PER_M == {"text_in": 4.00, "audio_in": 32.00, "image_in": 5.00, "cached_in": 0.40,
                            "cached_image_in": 0.50, "text_out": 24.00, "audio_out": 64.00}
    assert rp.USD_PER_M_GEMINI == {"text_in": 0.75, "audio_in": 3.00, "image_in": 1.00, "cached_in": 0.75,
                                   "cached_image_in": 1.00, "text_out": 4.50, "audio_out": 12.00}


def test_image_tokens_are_priced_at_the_image_rate_not_as_text():
    u = {"input_tokens": 1000, "input_audio_tokens": 600, "input_image_tokens": 300, "cache_read_tokens": 200,
         "cache_read_image_tokens": 100, "output_tokens": 500, "output_audio_tokens": 400}
    # 100 text (all cached), 300 image (100 cached), 600 audio; out 100 text, 400 audio
    want = (200 * 5.00 + 600 * 32.00 + 100 * 0.40 + 100 * 0.50 + 100 * 24.00 + 400 * 64.00) / 1_000_000
    assert rp.tokens_usd([{"usage": u}])[0] == round(want, 6)
    # a voice service before 0.2.2 reports no image tokens: the image is read as text, as before
    old = {k: v for k, v in u.items() if "image" not in k}
    assert rp.tokens_usd([{"usage": old}])[0] == round((200 * 4.00 + 600 * 32.00 + 200 * 0.40 + 100 * 24.00
                                                         + 400 * 64.00) / 1_000_000, 6)
    # cached tokens whose kind is not said go against the text, then the images, then the audio
    u2 = {"input_tokens": 1000, "input_audio_tokens": 600, "input_image_tokens": 300, "cache_read_tokens": 250,
          "output_tokens": 0}
    assert rp.tokens_usd([{"usage": u2}])[0] == round((150 * 5.00 + 600 * 32.00 + 250 * 0.40) / 1_000_000, 6)
    # Gemini Live: image/video in at 1.00
    g = {"input_tokens": 1000, "input_image_tokens": 1000, "output_tokens": 0}
    assert rp.tokens_usd([{"usage": g}], rp.USD_PER_M_GEMINI)[0] == round(1000 * 1.00 / 1_000_000, 6)


def test_no_usage_reported_is_no_figure_not_zero():
    assert rp.tokens_usd([]) is None and rp.tokens_usd([{"usage": None}, {"id": "r"}, "junk"]) is None


# ── the instance's choice of provider ───────────────────────────────────────────────────────────
def test_calls_are_relayed_by_a_harness_unless_the_instance_says_azure():
    saved = {k: os.environ.pop(k, None) for k in ("HR_REALTIME_PROVIDER", "HR_REALTIME_HARNESS_URL", "HR_REALTIME_HARNESS_PUBLIC_URL")}
    try:
        m = importlib.reload(rp)
        assert m.PROVIDER == "harness" and m.HARNESS_URL == "" and m.HARNESS_PUBLIC_URL == ""
        os.environ.update({"HR_REALTIME_PROVIDER": " Azure "})
        assert importlib.reload(rp).PROVIDER == "azure"
        os.environ.update({"HR_REALTIME_PROVIDER": " Harness ", "HR_REALTIME_HARNESS_URL": "http://rth:8790/",
                           "HR_REALTIME_HARNESS_PUBLIC_URL": "wss://voice.example/"})
        m = importlib.reload(rp)
        assert (m.PROVIDER, m.HARNESS_URL, m.HARNESS_PUBLIC_URL) == ("harness", "http://rth:8790", "wss://voice.example")
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
        importlib.reload(rp)


def test_the_direct_provider_still_answers_a_webrtc_address_and_runs_tools_here(monkeypatch):
    w = World(monkeypatch)
    out = w.create()
    assert out["transport"] == "webrtc" and out["webrtc_url"] == out["connect_url"]
    rec = w.records[out["session_id"]]
    assert rec["rt_provider"] == "azure" and rec["rt_relayed"] == "0" and len(json.loads(rec["rt_tools"])) == 2
    assert w.tool(out["session_id"])["status"] == "done"
    assert MCP_TOOLS and w.end(out["session_id"])["minutes"] == 0.0 and w.records[out["session_id"]]["rt_billed_by"] == "clock"


# ── the call as it happens: the harness's events, read and turned into a text turn's ────────────
def _sse(*events, comments=True) -> str:
    out = ": keep-alive\n\n" if comments else ""
    for e in events:
        # one event over two data lines, as SSE allows: the reader joins them
        text = json.dumps(e)
        half = len(text) // 2
        out += f"data: {text[:half]}\ndata: {text[half:]}\n\n"
    return out


def test_the_harness_events_are_read_with_the_operator_key_comments_skipped_and_lines_joined(r):
    r.create()
    r.rth.events_body = _sse({"type": "realtime.session.live", "sequence_number": 0},
                             {"type": "realtime.session.ended", "reason": "hangup", "sequence_number": 1})

    async def read():
        return [e async for e in r.provider.events({"session": "hsess_relay1"})]
    assert [e["type"] for e in asyncio.run(read())] == ["realtime.session.live", "realtime.session.ended"]
    req = r.rth.calls[-1]
    assert str(req.url) == BASE + "/v1/sessions/hsess_relay1/events" and req.headers["authorization"] == f"Bearer {OPERATOR_KEY}"
    r.rth.events_status = 404
    with pytest.raises(rp.ProviderError) as e:
        asyncio.run(read())
    assert e.value.status == 404
    r.rth.down = True
    with pytest.raises(rp.ProviderError) as e:
        asyncio.run(read())
    assert e.value.status == 502 and OPERATOR_KEY not in e.value.text


def _feed(cs, *events):
    out = []
    for e in events:
        out += cs.feed(e)
    return out


def test_a_turn_in_which_the_model_said_and_called_nothing_is_not_streamed():
    cs = rp.CallStream("hsess_s", "hrrt_c", rp.MODEL)
    out = _feed(cs, {"type": "response.created", "response": {"id": "r1", "input": []}},
                {"type": "response.failed", "response": {"id": "r1", "status": "cancelled", "output": []}})
    assert out == []


def test_a_turn_cut_off_by_the_caller_ends_as_a_failed_response_with_status_cancelled():
    cs = rp.CallStream("hsess_s", "hrrt_c", rp.MODEL, prev="resp_before")
    msg = {"id": "m1", "type": "message", "role": "assistant", "status": "incomplete",
           "content": [{"type": "output_text", "text": "Well,"}]}
    out = _feed(cs, {"type": "response.created", "response": {"id": "r1", "input": []}},
                {"type": "response.output_item.added", "response_id": "r1", "output_index": 0, "item": {**msg, "content": []}},
                {"type": "realtime.output_transcript.delta", "response_id": "r1", "item_id": "m1", "delta": "Well,"},
                {"type": "response.failed", "response": {"id": "r1", "status": "cancelled", "output": [msg]}})
    assert out[0]["response"]["previous_response_id"] == "resp_before"
    end = out[-1]
    assert end["type"] == "response.failed" and end["response"]["status"] == "cancelled" and end["response"]["error"] is None
    assert end["response"]["output"][0]["content"][0]["text"] == "Well,"
    failed = _feed(cs, {"type": "response.created", "response": {"id": "r2"}},
                   {"type": "response.failed", "response": {"id": "r2", "status": "failed", "output": [msg]}})
    assert failed[-1]["response"]["status"] == "failed" and failed[-1]["response"]["error"]["code"] == "turn_failed"
    assert failed[0]["response"]["previous_response_id"] == rp.turn_id("hrrt_c", "r1")


def test_words_the_caller_typed_during_the_call_reach_the_tasks_stream_marked_typed():
    cs = rp.CallStream("hsess_s", "hrrt_c", rp.MODEL)
    typed = cs.feed({"type": "realtime.input_transcript.done", "item_id": "t1", "transcript": "Move it to Friday.",
                     "typed": True})
    said = cs.feed({"type": "realtime.input_transcript.done", "item_id": "u2", "transcript": "Thanks."})
    assert typed[0]["transcript"] == "Move it to Friday." and typed[0]["typed"] is True
    assert "typed" not in said[0]                                     # spoken words carry no mark
    odd = cs.feed({"type": "realtime.input_transcript.done", "item_id": "u3", "transcript": "x", "typed": "yes"})
    assert "typed" not in odd[0]                                      # only a true boolean is passed on


def test_the_callers_words_while_they_speak_pass_to_the_tasks_stream_as_they_come():
    cs = rp.CallStream("hsess_s", "hrrt_c", rp.MODEL)
    out = _feed(cs, {"type": "realtime.input_transcript.delta", "item_id": "u1", "delta": "Hello,"},
                {"type": "realtime.input_transcript.delta", "item_id": "u1", "delta": " build it."},
                {"type": "realtime.input_transcript.delta", "item_id": "", "delta": "no message"},
                {"type": "realtime.input_transcript.delta", "item_id": "u1", "delta": ""})
    assert [(e["type"], e["item_id"], e["delta"]) for e in out] == [
        ("realtime.input_transcript.delta", "u1", "Hello,"), ("realtime.input_transcript.delta", "u1", " build it.")]
    assert [e["sequence_number"] for e in out] == sorted(e["sequence_number"] for e in out)
    # the words whole are on the same message, and only they name a turn
    done = cs.feed({"type": "realtime.input_transcript.done", "item_id": "u1", "transcript": "Hello, build it."})
    assert done[0]["item_id"] == "u1" and "response_id" in done[0] and "response_id" not in out[0]


def test_what_the_caller_said_names_the_turn_it_is_the_input_of_as_the_harness_assigns_it():
    cs = rp.CallStream("hsess_s", "hrrt_c", rp.MODEL)
    said = lambda t: {"type": "realtime.input_transcript.done", "item_id": t, "transcript": t}      # noqa: E731
    g1, g2 = rp.turn_id("hrrt_c", "r1"), rp.turn_id("hrrt_c", "r2")
    # said before any answer: it waits, and the turn that answers it takes it
    assert cs.feed(said("a"))[0]["response_id"] is None
    _feed(cs, {"type": "response.created", "response": {"id": "r1", "input": [{"type": "message"}]}})
    # the turn has its words: what is said now waits for the next
    assert cs.feed(said("b"))[0]["response_id"] is None
    _feed(cs, {"type": "response.completed", "response": {"id": "r1", "status": "completed", "output": [{"type": "message"}]}})
    # transcribed after the model began answering it: the answering turn takes it
    _feed(cs, {"type": "response.created", "response": {"id": "r2", "input": []}})
    assert cs.feed(said("c"))[0]["response_id"] == g2
    _feed(cs, {"type": "response.completed", "response": {"id": "r2", "status": "completed", "output": [{"type": "message"}]}})
    assert cs.feed(said("d"))[0]["response_id"] is None                     # r2 has its words
    # a turn that ended with no words of its own takes the next ones said
    _feed(cs, {"type": "response.created", "response": {"id": "r3", "input": []}},
          {"type": "response.completed", "response": {"id": "r3", "status": "completed", "output": [{"type": "message"}]}})
    assert cs.feed(said("e"))[0]["response_id"] == rp.turn_id("hrrt_c", "r3")
    assert g1 != g2


def test_the_calls_own_events_name_the_gateways_session_and_an_error_reads_as_a_text_turns():
    cs = rp.CallStream("hsess_s", "hrrt_c", rp.MODEL)
    live = cs.feed({"type": "realtime.session.live", "session_id": "hsess_harness", "model": rp.MODEL, "tools": ["t"],
                    "sequence_number": 7})[0]
    assert live == {"type": "realtime.session.live", "sequence_number": 0, "model": rp.MODEL, "tools": ["t"],
                    "session_id": "hsess_s"}
    err = cs.feed({"type": "error", "error": {"type": "harness_error", "code": "call_failed", "message": "It stopped."}})[0]
    assert err == {"type": "error", "sequence_number": 1, "code": "call_failed", "message": "It stopped.", "param": None}
    assert cs.feed({"type": "something.new"}) == []
    assert cs.feed({"type": "realtime.session.ended", "reason": "budget"})[0]["reason"] == "budget"


def test_a_turn_id_is_the_same_from_every_reader_and_differs_by_call():
    a = rp.turn_id("hrrt_" + "a" * 32, "resp_1")
    assert a == rp.turn_id("hrrt_" + "a" * 32, "resp_1") and re.fullmatch(r"resp_[0-9a-f]{32}", a)
    assert a != rp.turn_id("hrrt_" + "b" * 32, "resp_1") and a != rp.turn_id("hrrt_" + "a" * 32, "resp_2")


def test_keeping_a_live_calls_turns_stops_at_the_one_still_in_progress(r):
    sid = r.create()["session_id"]
    r.rth.turns = [dict(TURNS[0]), {"id": "resp_2", "status": "in_progress", "output": []}, dict(TURNS[0], id="resp_3")]
    assert asyncio.run(r.svc.keep(sid)) == 1
    ((kept_sid, kept_rec, responses),) = r.kept
    assert kept_sid == sid and [t["id"] for t in responses] == ["resp_1"] and kept_rec["status"] == "live"
    r.end(sid)
    assert asyncio.run(r.svc.keep(sid)) == 0                             # an ended call is kept by its end


@pytest.mark.parametrize("said, reason", [("hangup", "hangup"), ("budget", "max_minutes"), ("device_lost", "device_lost"),
                                          ("provider_closed", "provider_closed"), ("error", "error"), ("other", "ended")])
def test_the_follower_ends_the_call_for_the_reason_the_harness_gives(r, said, reason):
    sid = r.create()["session_id"]
    r.rth.events_body = _sse({"type": "response.completed", "response": {"id": "resp_1", "status": "completed"}},
                             {"type": "realtime.session.ended", "reason": said})
    asyncio.run(r.svc.follow(sid))
    rec = r.records[sid]
    assert rec["status"] == "done" and rec["rt_end_reason"] == reason and len(r.posted) == 1
    assert len(r.kept) == 2                                              # as the turn completed, and at the end


def test_a_follower_of_a_call_that_is_over_does_nothing(r):
    sid = r.create()["session_id"]
    r.end(sid)
    r.rth.calls.clear()
    asyncio.run(r.svc.follow(sid))
    assert r.rth.calls == [] and len(r.posted) == 1


def test_a_call_that_continues_a_session_is_told_all_that_was_said_in_it():
    assert rp.instructions(PROMPT) == f"{PROMPT}\n\n{rp.CALL_NOTE}"
    long = "user: the oldest words " + "x" * 24_000 + "\nassistant: the newest words"
    out = rp.instructions(PROMPT, long)
    assert out.startswith(f"{PROMPT}\n\n{rp.CALL_NOTE}\n\nThis call continues a conversation")
    assert out.endswith(long) and "the oldest words" in out                   # whole
    assert rp.instructions("", "  ") == rp.CALL_NOTE


# ── the date and time a session is told ─────────────────────────────────────────────────────────
# At 23:19 Pacific on 30 November, "what's on my calendar tomorrow" was booked on 2 December by one model (the UTC
# date's tomorrow) and on 1 December by the other: neither was told the date. A session's instructions now say it.
LATE_ON_NOV_30 = 1_796_109_540.0          # 2026-12-01 07:19 UTC: 23:19 on Monday 30 November in California


def test_a_session_is_told_the_date_and_time_where_the_caller_is_in_one_line():
    assert rp.now_line("America/Los_Angeles", LATE_ON_NOV_30) == "Now: Monday 30 November 2026, 23:19 (America/Los_Angeles)."
    assert rp.now_line("Asia/Kolkata", LATE_ON_NOV_30) == "Now: Tuesday 1 December 2026, 12:49 (Asia/Kolkata)."
    assert rp.now_line(None, LATE_ON_NOV_30) == rp.now_line("UTC", LATE_ON_NOV_30) == "Now: Tuesday 1 December 2026, 07:19 (UTC)."
    # a call's: after its own line, before what was said earlier in its task
    out = rp.instructions(PROMPT, "user: hi", now=rp.now_line("America/Los_Angeles", LATE_ON_NOV_30))
    assert out.startswith(f"{PROMPT}\n\n{rp.CALL_NOTE}\n\nNow: Monday 30 November 2026, 23:19 (America/Los_Angeles).\n\n"
                          "This call continues a conversation")


@pytest.mark.parametrize("zone", ["", "  ", "Mars/Olympus", "america/los_angeles", "../../etc/passwd", "/etc/localtime",
                                  "America/Los_Angeles/..", "x" * 5000])
def test_a_time_zone_this_instance_does_not_know_is_utc(zone):
    assert rp.time_zone_of(zone) == "UTC"
    assert rp.now_line(zone, LATE_ON_NOV_30) == "Now: Tuesday 1 December 2026, 07:19 (UTC)."


def test_a_call_placed_on_a_session_records_it_and_cards_that_session(r):
    out = asyncio.run(r.svc.create(P, HID, HV, rp.SessionBody(), session_id="hsess_task", context="user: hi",
                                   prev="resp_last", workspace="ws9"))
    call = out["call_id"]
    assert out["session_id"] == "hsess_task" and call.startswith(rp.SID_PREFIX)
    assert out["connect"]["token"] == CONNECT_TOKEN and out["connect"]["transport"] == "websocket"
    rec = r.records[call]
    assert rec["session_id"] == "hsess_task" and rec["rt_prev"] == "resp_last" and rec["workspace"] == "ws9"
    assert r.cards[-1][0] == "hsess_task"
    assert "user: hi" in r.rth.body()["harness"]["instructions"]
    r.now[0] += 60
    asyncio.run(r.svc.end(P, call))
    assert r.posted[0][3]["task_id"] == "hsess_task" and r.cards[-1][0] == "hsess_task"


def test_a_follower_whose_stream_broke_reads_it_again_and_handles_no_event_twice(r, monkeypatch):
    sid = r.create()["session_id"]
    waits, keeps = [], []
    first = [{"type": "response.completed", "sequence_number": 0, "response": {"id": "resp_1"}},
             {"type": "realtime.input_transcript.done", "sequence_number": 1, "transcript": "hi"}]
    bodies = [_sse(*first), _sse(*first, {"type": "response.completed", "sequence_number": 2, "response": {"id": "resp_2"}},
                                 {"type": "realtime.session.ended", "sequence_number": 3, "reason": "hangup"})]

    async def wait(s):
        waits.append(s)
        r.rth.events_body = bodies.pop(0)
    real = r.svc.keep

    async def keep(call, v=None):
        keeps.append(call)
        return await real(call, v)
    monkeypatch.setattr(rp, "sleep", wait)
    monkeypatch.setattr(r.svc, "keep", keep)
    r.rth.events_body = bodies.pop(0)
    asyncio.run(r.svc.follow(sid))
    assert waits == [1.0] and len(keeps) == 3                           # 0 and 1 once, then 2; then the end
    assert r.records[sid]["rt_end_reason"] == "hangup"


@pytest.mark.parametrize("run_sweep,body,advance", [(True, {"max_cost_usd": 0.0001}, 1.0),
                                                    (False, {"max_minutes": 1}, 61.0)])
def test_a_relayed_call_settled_or_past_deadline_during_mint_is_cancelled(r, monkeypatch, run_sweep, body, advance):
    real_mint = r.provider.mint

    async def slow_mint(spec):
        out = await real_mint(spec)
        r.now[0] = T0 + advance
        if run_sweep:
            assert await r.svc.sweep() == 0
        return out

    monkeypatch.setattr(r.provider, "mint", slow_mint)
    with pytest.raises(HTTPException) as e:
        r.create(**body)
    assert e.value.status_code == 503 and "time limit passed" in str(e.value.detail)
    assert CONNECT_TOKEN not in str(e.value.detail) and r.rth.order == ["create", "cancel"]
    (sid, rec), = r.records.items()
    assert rec["status"] == "failed" and rec["rt_open"] == "0" and rec["rt_end_reason"] == "not started"
    assert r.cards == [] and r.posted == [] and asyncio.run(r.svc.sweep()) == 0
