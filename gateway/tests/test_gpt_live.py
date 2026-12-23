"""GPT-Live calls on the realtime base: a voice model that hands its reasoning to the setup's brain model.

The Realtime Harness runs both halves of such a call; this gateway gives it two connections, each good for that one call:
  - the brain's: this gateway's model door (/v1/llm/responses) with a credential (hrb_) minted per call, which opens
    POST responses only, for the call's one brain model, only while the call's record is open, and is refused with the
    same 401 for every other use;
  - the voice's: a socket on this gateway's relay (/v1/realtime/live) with a token (hrlv_) for that one connection; the
    gateway opens the provider's socket on the instance's own connection and passes every frame both ways as it came,
    after reading it, so the session's target is the gateway's alone.
A GPT-Live call's voice is billed by the voice service's count of its seconds (the clock when that count falls behind),
its brain's tokens as a typed turn's are, on the brain model's own rows. Every other call is placed exactly as before.

The first half is the plane on ports a test owns (test_realtime_harness's Relay); the second is the gateway's own
routes and relay, on test_realtime_routes' World.
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys
import threading
import time

import httpx
import pytest
from fastapi import HTTPException
from starlette.testclient import TestClient, WebSocketDenialResponse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402
import realtime_plane as rp  # noqa: E402
import test_realtime_routes as routes  # noqa: E402
from test_realtime_harness import Relay  # noqa: E402
from test_realtime_plane import HID, HV, P, T0  # noqa: E402
from test_realtime_routes import ORG, _code, _Req, w  # noqa: E402,F401

run = asyncio.run
LIVE = "gpt-live-1.2"
DEPLOYMENT = "gpt-live-1-2-deployment"
BRAIN = "gpt-6.1-sol"
BRAIN_DEP = "sol-deployment"
BRAIN_KEY = "SENTINEL-brain-account-key"
BRAIN_HOST = "brain-res.openai.azure.com"
BRAIN_INTEG = {"name": "Brain OpenAI", "provider": "azure-foundry",
               "config": {"base_url": f"https://{BRAIN_HOST}/", "api_key": BRAIN_KEY}}
CONN = "integration:Brain OpenAI"
UNIT_CRED = "SENTINEL-unit-brain-credential"
UPSTREAM_KEY = "SENTINEL-live-account-key"


def _live_config(monkeypatch):
    monkeypatch.setattr(rp, "LIVE_DEPLOYMENT", DEPLOYMENT)
    monkeypatch.setattr(rp, "BRAIN_INTEGRATION", "Brain OpenAI")
    monkeypatch.setattr(rp, "BRAIN_DEPLOYMENTS", {BRAIN: BRAIN_DEP})


def _refused(fn) -> HTTPException:
    with pytest.raises(HTTPException) as e:
        fn()
    return e.value


# ══ the plane, on ports a test owns ═══════════════════════════════════════════════════════════════════════════════════
class LiveRelay(Relay):
    """The relayed plane with a GPT-Live call's brain port, and its relay handed out by a stand-in."""

    def __init__(self, monkeypatch):
        super().__init__(monkeypatch)
        _live_config(monkeypatch)
        self.brains: list[tuple[dict, dict]] = []
        self.svc.ports.brain = self.brain
        self.provider._live = lambda call, until: ("wss://gw.example/v1/realtime/live", f"relay-token-{call}-{int(until)}")

    async def brain(self, rec, hv):
        self.brains.append((dict(rec), dict(hv)))
        return ({"rt_brain_conn": CONN},
                {"base_url": "https://gw.example/v1/llm", "api_key": UNIT_CRED, "model": rp.brain_of(hv),
                 "api": rp.BRAIN_API})

    def place(self, hv=None, **body):
        return run(self.svc.create(P, HID, {**HV, "brain_model": BRAIN, **(hv or {})},
                                   rp.SessionBody(**{"model": LIVE, **body})))


@pytest.fixture
def lr(monkeypatch):
    relay = LiveRelay(monkeypatch)
    relay.waited = []

    async def pause(s):
        relay.waited.append(round(s, 2))
        relay.now[0] += s
    monkeypatch.setattr(rp, "pause", pause)
    return relay


def test_gpt_live_is_served_wherever_calls_are_with_no_deployment_named(monkeypatch):
    assert rp.LIVE_MODEL == LIVE and rp.is_live(LIVE) and not rp.is_live(rp.MODEL)
    monkeypatch.setattr(rp, "LIVE_DEPLOYMENT", "")
    monkeypatch.setattr(rp, "ENABLED", False)
    assert not rp.live_on() and not rp.placeable(LIVE)
    e = _refused(lambda: rp.call_model({}, LIVE))
    assert e.status_code == 422 and e.detail["code"] == "model_unavailable"
    assert rp.call_model({"default_model": LIVE}) == rp.MODEL          # a setup on it calls on the base's default
    monkeypatch.setattr(rp, "ENABLED", True)
    assert rp.placeable(LIVE) and rp.call_model({}, LIVE) == LIVE and rp.call_model({"default_model": LIVE}) == LIVE
    assert rp.usd_per_min(LIVE) == rp.LIVE_USD_PER_MIN


def test_the_live_deployment_is_the_connections_row_then_the_setting_then_the_models_name(monkeypatch):
    monkeypatch.setattr(rp, "LIVE_DEPLOYMENT", "")
    assert rp.live_deployment({}) == LIVE
    monkeypatch.setattr(rp, "LIVE_DEPLOYMENT", "from-setting")
    assert rp.live_deployment({}) == "from-setting"
    assert rp.live_deployment({"models": [{"canonical": LIVE, "provider_id": "mine"}]}) == "mine"


def test_a_gpt_live_call_is_created_with_its_brain_and_keeps_no_credential(lr):
    out = lr.place()
    body = lr.rth.body()
    assert body["model"] == LIVE and body["harness"]["brain_model"] == BRAIN
    assert body["brain"] == {"base_url": "https://gw.example/v1/llm", "api_key": UNIT_CRED, "model": BRAIN, "api": "responses"}
    rec = lr.records[out["call_id"]]
    assert rec["rt_brain_model"] == BRAIN and rec["rt_brain_conn"] == CONN and rec["model"] == LIVE
    assert out["brain_model"] == BRAIN and out["model"] == LIVE
    # the brain's credential rides in the create body alone: never on the record, a card or the answer
    assert UNIT_CRED not in json.dumps(lr.records) + json.dumps(lr.cards) + json.dumps(out)
    (seen, hv), = lr.brains
    assert seen["id"] == out["call_id"] and hv["brain_model"] == BRAIN


def test_every_other_call_is_created_exactly_as_before(lr):
    lr.place(model=rp.MODEL)
    body = lr.rth.body()
    assert "brain" not in body and "brain_model" not in body["harness"] and lr.brains == []
    assert "rt_brain_model" not in next(iter(lr.records.values()))


def test_a_gpt_live_call_without_a_brain_model_is_refused_before_anything_is_made(lr):
    e = _refused(lambda: lr.place(hv={"brain_model": ""}))
    assert e.status_code == 422 and e.detail["code"] == "brain_model_required" and e.detail["param"] == "brain_model"
    assert lr.records == {} and lr.rth.calls == [] and lr.brains == []


def test_an_instance_with_no_brain_port_places_no_gpt_live_call(lr):
    lr.svc.ports.brain = None
    e = _refused(lambda: lr.place())
    assert e.status_code == 503 and lr.records == {} and lr.rth.calls == []


def test_a_gpt_live_connection_is_the_gateways_relay_with_a_token_for_that_one_connection(lr):
    out = lr.place()
    got = lr.upstream(out["call_id"])
    assert got == {"provider": "openai-live", "url": "wss://gw.example/v1/realtime/live",
                   "token": f"relay-token-{out['call_id']}-{int(float(lr.records[out['call_id']]['rt_deadline']))}",
                   "deployment": DEPLOYMENT}
    assert not [c for c in lr.az.calls if "client_secrets" in str(c.url)]   # Azure mints nothing for it
    with pytest.raises(rp.ProviderError) as e:                              # nor does the provider's credential
        run(lr.provider.credential("marin", model=LIVE))
    assert e.value.status == 503


def test_a_gpt_live_calls_connections_are_paced_in_bursts_of_two_and_bounded_by_its_minutes(lr):
    out = lr.place(max_minutes=5)
    sid = out["call_id"]
    assert lr.upstream(sid)["provider"] == "openai-live" and lr.upstream(sid)["provider"] == "openai-live"
    assert lr.waited == []
    assert lr.upstream(sid)["provider"] == "openai-live"    # a third at once waits its pace and is given
    assert lr.waited == [rp.UPSTREAM_PACE_S] and lr.records[sid]["rt_open"] == "1"
    first_minute = rp.UPSTREAM_BASE + rp.UPSTREAM_PER_MINUTE
    for _ in range(first_minute - 3):
        lr.now[0] += rp.UPSTREAM_PACE_S
        assert lr.upstream(sid)["provider"] == "openai-live"
    lr.now[0] += rp.UPSTREAM_PACE_S
    e = _refused(lambda: lr.upstream(sid))                  # the first minute's count is reached: refused
    assert e.status_code == 429 and e.detail["code"] == "rate_limited"
    lr.now[0] = T0 + 61                                      # the second minute: four more
    for _ in range(rp.UPSTREAM_PER_MINUTE):
        lr.now[0] += rp.UPSTREAM_PACE_S
        assert lr.upstream(sid)["provider"] == "openai-live"


def _ended_with(lr, usage, ran_s=90.0, **record):
    out = lr.place()
    lr.rth.turns = []
    lr.rth.record = {"usage": usage, **record} if usage is not None else record
    lr.now[0] = T0 + ran_s
    return out, lr.end(out["session_id"])


def test_a_gpt_live_calls_voice_is_billed_by_its_seconds_and_its_brain_never_at_the_end(lr):
    """The voice is billed at the end, by its seconds; the brain's tokens the record also counts are never read there:
    the model door billed each answer as it ended (test_each_brain_answer_is_billed_at_the_door...)."""
    usage = {"input_tokens": 3000, "output_tokens": 800, "total_tokens": 3800, "cache_read_tokens": 1000,
             "brain_model": BRAIN, "voice_seconds": 90.0}
    out, end = _ended_with(lr, usage)
    voice = round(90.0 / 60.0 * rp.LIVE_USD_PER_MIN, 6)
    rec = lr.records[out["call_id"]]
    assert rec["rt_billed_by"] == "seconds" and float(rec["spend_usd"]) == pytest.approx(voice)
    assert not any(k.startswith("rt_brain_t") or k == "rt_brain_unread" for k in rec)
    assert [(m, a) for _o, m, a, _k in lr.posted] == [(rp.METRIC, pytest.approx(voice))]
    assert end["spend_usd"] == pytest.approx(voice) and end["voice_usd"] == pytest.approx(voice)
    assert end["brain_model"] == BRAIN and "brain_tokens" not in end
    again = lr.end(out["session_id"])                                         # the end answer reads the same again
    assert again["voice_usd"] == end["voice_usd"] and again["brain_model"] == BRAIN
    assert len(lr.posted) == 1                                               # billed once


def test_a_voice_whose_seconds_fall_behind_the_call_is_billed_by_the_clock(lr):
    out, end = _ended_with(lr, {"voice_seconds": 10.0, "input_tokens": 500}, ran_s=300.0)
    rec = lr.records[out["call_id"]]
    clock = round(300.0 / 60.0 * rp.LIVE_USD_PER_MIN, 6)
    assert rec["rt_billed_by"] == "clock" and end["spend_usd"] == pytest.approx(clock)
    assert [(m, a) for _o, m, a, _k in lr.posted] == [(rp.METRIC, pytest.approx(clock))]


def test_a_record_that_cannot_be_read_at_the_end_bills_the_voice_by_the_clock(lr, capsys):
    out = lr.place()
    lr.now[0] = T0 + 120
    lr.rth.down = True
    end = lr.end(out["session_id"])
    rec = lr.records[out["call_id"]]
    clock = round(120.0 / 60.0 * rp.LIVE_USD_PER_MIN, 6)
    assert rec["rt_billed_by"] == "clock" and end["voice_usd"] == pytest.approx(clock)
    assert [m for _o, m, _a, _k in lr.posted] == [rp.METRIC]
    assert "brain_tokens" not in capsys.readouterr().out


def test_the_voices_own_record_never_prices_or_bills_tokens_for_gpt_live():
    said = rp.live_usage({"usage": {"input_tokens": 10_000_000, "output_tokens": 10_000_000, "voice_seconds": 60.0}})
    assert said.usd == pytest.approx(rp.LIVE_USD_PER_MIN) and said.detail == {"tokens": {}, "seconds": 60.0}
    for bad in (True, -1, float("inf"), float("nan"), "60"):
        assert rp.live_usage({"usage": {"voice_seconds": bad}}).detail["seconds"] is None
    assert rp.live_usage(None) is None


def test_the_sweep_ends_a_gpt_live_call_on_its_voice_and_never_on_its_brains_tokens(lr):
    out = lr.place(max_cost_usd=0.5)
    sid = out["call_id"]
    lr.rth.record = {"usage": {"input_tokens": 50_000_000, "output_tokens": 9_000_000, "voice_seconds": 30.0}}
    lr.now[0] = T0 + 30
    v = {**lr.records[sid], "id": sid}
    assert run(lr.svc._stop_spent([v])) == 0 and lr.records[sid]["rt_open"] == "1"
    lr.rth.record = {"usage": {"voice_seconds": 0.5 / rp.LIVE_USD_PER_MIN * 60 + 1}}
    assert run(lr.svc._stop_spent([v])) == 1 and lr.records[sid]["rt_open"] == "0"


def test_a_gpt_live_calls_voice_so_far_is_its_seconds_or_the_clock_whichever_is_more(lr):
    out = lr.place()
    v = lr.records[out["call_id"]]
    lr.now[0] = T0 + 120
    clock = round(2.0 * rp.LIVE_USD_PER_MIN, 6)
    assert rp.Service._live_voice_now(v, None) == pytest.approx(clock)
    assert rp.Service._live_voice_now(v, rp.live_usage({"usage": {"voice_seconds": 30.0}})) == pytest.approx(clock)
    more = rp.live_usage({"usage": {"voice_seconds": 600.0}})
    assert rp.Service._live_voice_now(v, more) == pytest.approx(10 * rp.LIVE_USD_PER_MIN)


# ══ the gateway: setups, models, routes, the brain's door and the voice's relay ═══════════════════════════════════════
LIVE_HID = "chrn_live"


@pytest.fixture
def lw(w, monkeypatch):
    """The routes' world with this instance serving GPT-Live: its deployment named, a brain connection beside the
    voice's, a setup on it, and the brain's provider answering here."""
    _live_config(monkeypatch)
    w.connections.append(dict(BRAIN_INTEG))
    w.graph[LIVE_HID] = {**routes._harness(LIVE_HID), "default_model": LIVE, "brain_model": BRAIN}
    monkeypatch.setattr(gw.REALTIME, "provider", rp.HarnessRealtime(
        gw._REALTIME_AZURE, key=lambda: routes.OPERATOR_KEY, base=routes.RTH, public=routes.PUBLIC,
        upstream=lambda sid: gw._realtime_upstream_of(sid), live=lambda call, until: gw._realtime_live_of(call, until)))
    w.sent: list[httpx.Request] = []
    w.answer = (200, b"event: response.completed\ndata: {}\n\n", "text/event-stream")   # the brain's provider's answer
    w.billed = []
    monkeypatch.setattr(gw, "_report_usage", lambda org, metric, amount, **k: w.billed.append((org, metric, amount, k)))

    def provider(r: httpx.Request) -> httpx.Response:
        w.sent.append(r)
        status, answer, kind = w.answer
        return httpx.Response(status, stream=httpx.ByteStream(answer), headers={"content-type": kind})
    monkeypatch.setattr(gw, "_relay_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(provider)))
    monkeypatch.setattr(gw, "_LIVE_WATCH_S", 0.05)
    return w


@pytest.fixture
def client():
    return TestClient(gw.app)


def _place(lw, **body) -> tuple[dict, dict]:
    out = lw.create(LIVE_HID, **body)
    return out, lw.rth.body()


def test_the_realtime_base_lists_gpt_live_with_its_brains_only_where_the_instance_serves_it(lw, monkeypatch):
    def row():
        view = run(gw._harness_models_view({}, rp.KIND, run(gw._servable_models(ORG, rp.KIND))))
        return next((m for m in view["models"] if m["id"] == LIVE), None)
    live = row()
    assert live["available"] and live["brains"] == [{"id": BRAIN, "label": BRAIN, "provider": "azure-foundry"}] and live["voices"]
    # with nothing set but the saved connection: GPT-Live, and the brains measured on that kind of connection
    monkeypatch.setattr(rp, "BRAIN_DEPLOYMENTS", {})
    monkeypatch.setattr(rp, "LIVE_DEPLOYMENT", "")
    assert row()["available"] and [b["id"] for b in row()["brains"]] == ["gpt-6.1-sol", "gpt-6-luna"]
    monkeypatch.setattr(rp, "BRAINS_MEASURED", {})
    assert row()["available"] is False and row()["brains"] == []           # listed, and no call is placed on it
    monkeypatch.setattr(rp, "ENABLED", False)
    assert row() is None                                                      # not served here: not listed at all
    other = run(gw._harness_models_view({}, rp.KIND, run(gw._servable_models(ORG, rp.KIND))))["models"]
    assert all("brains" not in m for m in other)


def test_a_gpt_live_call_is_placed_with_its_brain_on_this_gateways_model_door(lw):
    out, body = _place(lw)
    assert out["model"] == LIVE and out["brain_model"] == BRAIN
    brain = body["brain"]
    assert brain["base_url"] == "https://gateway.example/v1/llm" and brain["model"] == BRAIN and brain["api"] == "responses"
    claims = gw._verify_brain_cred(brain["api_key"])
    assert claims == {"call": out["call_id"], "session": out["session_id"], "org": ORG, "conn": CONN, "model": BRAIN}
    rec = lw.graph[out["call_id"]]
    assert rec["rt_brain_model"] == BRAIN and rec["rt_brain_conn"] == CONN
    assert brain["api_key"] not in json.dumps(lw.graph) + json.dumps(lw.cards) + json.dumps(out)
    assert BRAIN_KEY not in json.dumps(body)                                  # the account's key never leaves


def test_the_setups_reasoning_effort_is_the_brains_when_it_takes_it(lw):
    lw.graph[LIVE_HID]["reasoning_effort"] = "high"
    _, body = _place(lw)
    assert body["brain"]["reasoning_effort"] == "high"
    lw.graph[LIVE_HID]["reasoning_effort"] = "turbo"
    _, body = _place(lw)
    assert "reasoning_effort" not in body["brain"]


@pytest.mark.parametrize("brain,code", [("", "brain_model_required"), ("gpt-unknown", "model_unavailable")])
def test_a_gpt_live_call_on_a_setup_whose_brain_is_missing_or_not_offered_is_refused_before_anything_is_made(lw, brain, code):
    lw.graph[LIVE_HID]["brain_model"] = brain
    e = routes._refused(lambda: lw.create(LIVE_HID))
    assert e.status_code == 422 and _code(e) == code and e.detail["param"] == "brain_model"
    assert lw.calls() == {} and lw.rth.requests == []


def test_a_typed_message_to_a_gpt_live_setup_is_refused_before_anything_is_reserved_or_run():
    import inspect
    src = inspect.getsource(gw.create_response)
    at = src.index("realtime_plane.LIVE_TYPED_REFUSED")
    assert src.index("model_req = await _resolve_model_policy(model_req, hv, backend, org)") < at
    assert at < src.index("control_store.idem_reserve(") and at < src.index("_resp_execute(")
    assert "backend == realtime_plane.KIND and realtime_plane.is_live(model_req)" in src[at - 300:at]


def test_a_brain_model_is_kept_on_a_realtime_setup_and_refused_elsewhere(lw):
    def prop(base, **kw):
        body = gw.HarnessBody(name="Neo", base=base, **kw)
        return gw._harness_brain_prop(body, base)
    assert prop("realtime", brain_model=BRAIN) == {"brain_model": BRAIN}
    assert prop("realtime", brain_model="") == {"brain_model": ""} and prop("realtime", brain_model=None) == {"brain_model": ""}
    assert prop("realtime") == {}                                             # left out: the stored one stays
    e = routes._refused(lambda: prop("claude-code", brain_model=BRAIN))
    assert e.status_code == 422 and e.detail["param"] == "brain_model"
    e = routes._refused(lambda: run(gw._brain_model_check(gw.HarnessBody(name="Neo", base="realtime", brain_model="nope"), "realtime")))
    assert e.status_code == 422 and _code(e) == "model_unavailable"
    run(gw._brain_model_check(gw.HarnessBody(name="Neo", base="realtime", brain_model=BRAIN), "realtime"))
    run(gw._brain_model_check(gw.HarnessBody(name="Neo", base="realtime", brain_model="gone"), "realtime", previous="gone"))
    assert gw._harness_out({**lw.graph[LIVE_HID], "id": LIVE_HID})["brainModel"] == BRAIN
    # every write builds its record in _harness_props: the brain model rides in it, and a write that leaves it out
    # writes nothing of it
    assert gw._harness_props(gw.HarnessBody(name="Neo", base="realtime", brain_model=BRAIN))["brain_model"] == BRAIN
    assert "brain_model" not in gw._harness_props(gw.HarnessBody(name="Neo", base="realtime"))
    assert "brain_model" in gw._HARNESS_VERSIONED


# ── the brain's door ──
def _brain_post(client, tok, body=None, path="/v1/llm/responses", method="POST"):
    body = {"model": BRAIN, "input": "When does my order ship?", "stream": True,
            "tools": [{"type": "function", "name": "lookup_order", "parameters": {"type": "object"}}]} if body is None else body
    return client.request(method, path, headers={"authorization": f"Bearer {tok}"},
                          json=body if method == "POST" else None)


def test_the_brain_credential_runs_the_brains_answers_on_the_instances_deployment(client, lw):
    out, body = _place(lw)
    r = _brain_post(client, body["brain"]["api_key"])
    assert r.status_code == 200 and "response.completed" in r.text
    (sent,) = lw.sent
    assert str(sent.url) == f"https://{BRAIN_HOST}/openai/v1/responses"
    assert json.loads(sent.content)["model"] == BRAIN_DEP                    # its deployment, in the model's place
    assert sent.headers["api-key"] == BRAIN_KEY and body["brain"]["api_key"] not in json.dumps(dict(sent.headers))


def _completed(usage: dict, model: str = BRAIN_DEP) -> bytes:
    """A brain answer's stream as the Responses API sends it: its text, the item done, then the closing event with the
    answer's usage."""
    events = [{"type": "response.created", "response": {"id": "resp_1", "model": model}},
              {"type": "response.output_text.delta", "delta": "It ships on Tuesday."},
              {"type": "response.output_item.done", "item": {"type": "message"}},
              {"type": "response.completed", "response": {"id": "resp_1", "model": model, "usage": usage}}]
    return b"".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events)


USAGE = {"input_tokens": 3000, "input_tokens_details": {"cached_tokens": 1000}, "output_tokens": 800,
         "output_tokens_details": {"reasoning_tokens": 300}, "total_tokens": 3800}


def test_each_brain_answer_is_billed_at_the_door_as_it_ends_as_a_typed_turns_tokens(client, lw, capsys):
    out, body = _place(lw)
    lw.answer = (200, _completed(USAGE, model="some-cheaper-model"), "text/event-stream")
    r = _brain_post(client, body["brain"]["api_key"])
    assert r.status_code == 200 and "It ships on Tuesday." in r.text
    # fresh input, the cached part its own row (the Responses API counts it inside input_tokens), on the CALL's brain
    # model's rows, whatever model the answer names; to the organization the call bills
    assert [(o, m, a) for o, m, a, _k in lw.billed] == [(ORG, f"llm.{BRAIN}.input_1k", 2.0),
                                                        (ORG, f"llm.{BRAIN}.output_1k", 0.8),
                                                        (ORG, f"llm.{BRAIN}.cache_read_1k", 1.0)]
    assert {k["task_id"] for _o, _m, _a, k in lw.billed} == {lw.graph[out["call_id"]]["session_id"]}
    logged = capsys.readouterr().out
    assert "[brain] answered call=" in logged and "input_tokens=2000 output_tokens=800 cache_read_tokens=1000" in logged
    assert body["brain"]["api_key"] not in logged and "Tuesday" not in logged
    r = _brain_post(client, body["brain"]["api_key"])                       # every answer, each billed once
    assert r.status_code == 200 and len(lw.billed) == 6


def test_the_brain_is_billed_at_the_door_whatever_becomes_of_the_voice_services_record(client, lw):
    out, body = _place(lw)
    lw.answer = (200, _completed({"input_tokens": 1200, "output_tokens": 90}), "text/event-stream")
    assert _brain_post(client, body["brain"]["api_key"]).status_code == 200
    lw.rth.calls.clear()                                                      # the record is gone at the end: unread
    lw.end(out["session_id"])
    assert lw.graph[out["call_id"]]["rt_billed_by"] == "clock"
    brain = [(m, a) for _o, m, a, _k in lw.billed if m.startswith("llm.")]
    assert brain == [(f"llm.{BRAIN}.input_1k", 1.2), (f"llm.{BRAIN}.output_1k", 0.09)]       # billed once, at the door
    assert [m for _o, m, _a, _k in lw.billed if not m.startswith("llm.")] == [rp.METRIC]       # and the voice at the end


def test_a_whole_json_answer_is_billed_and_one_with_no_usage_or_refused_bills_nothing(client, lw, capsys):
    out, body = _place(lw)
    tok = body["brain"]["api_key"]
    lw.answer = (200, json.dumps({"object": "response", "usage": {"input_tokens": 500, "output_tokens": 40}}).encode(),
                 "application/json")
    assert _brain_post(client, tok, body={"model": BRAIN, "input": "x"}).status_code == 200
    assert [(m, a) for _o, m, a, _k in lw.billed] == [(f"llm.{BRAIN}.input_1k", 0.5), (f"llm.{BRAIN}.output_1k", 0.04)]
    lw.billed.clear()
    lw.answer = (200, b"event: response.completed\ndata: {}\n\n", "text/event-stream")
    assert _brain_post(client, tok).status_code == 200 and lw.billed == []
    assert "usage=unread" in capsys.readouterr().out
    lw.answer = (429, json.dumps({"error": {"code": "rate_limit_exceeded"}}).encode(), "application/json")
    assert _brain_post(client, tok).status_code == 429 and lw.billed == []


def test_the_usage_reader_takes_a_stream_cut_anywhere_and_skips_what_is_not_its_closing_event():
    answer = _completed(USAGE)
    for size in (1, 7, 64, len(answer)):
        tap = gw._BrainUsage("text/event-stream; charset=utf-8")
        for i in range(0, len(answer), size):
            tap.feed(answer[i:i + size])
        assert tap.done() == {"input_tokens": 2000, "output_tokens": 800, "cache_read_tokens": 1000} and tap.answered
    tap = gw._BrainUsage("text/event-stream")
    tap.feed(b'data: {"type":"response.output_text.delta","delta":"\\"usage\\": 9"}\n')
    tap.feed(b"data: " + b"x" * (gw._BrainUsage.LINE_MAX + 10))           # a line past the bound is content, skipped
    assert tap.usage is None                                                 # a usage word in the text is not usage
    tap.feed(b"\n" + _completed({"input_tokens": 10, "output_tokens": 2}))
    assert tap.done() == {"input_tokens": 10, "output_tokens": 2, "cache_read_tokens": 0}
    for bad in ({"input_tokens": True, "output_tokens": -3}, {"input_tokens": 5, "input_tokens_details": {"cached_tokens": 9}}):
        t = gw._BrainUsage("text/event-stream")
        t._take(bad)
        assert all(n >= 0 for n in t.usage.values()) and not isinstance(t.usage["input_tokens"], bool)


def test_an_answer_cut_after_its_item_was_done_is_read_on_for_its_usage_and_billed():
    """The voice service hung up between the answer's last item and its closing event: the door reads on (nothing more
    is generated) and bills it."""
    tap = gw._BrainUsage("text/event-stream")
    answer = _completed({"input_tokens": 700, "output_tokens": 50})
    cut = answer.index(b"event: response.completed")
    tap.feed(answer[:cut])
    assert tap.answered and tap.usage is None

    async def rest():
        yield answer[cut:]

    class Up:
        closed = False

        async def aclose(self):
            Up.closed = True
    metered = []
    run(gw._brain_usage_tail(rest(), Up(), tap, lambda: metered.append(tap.done())))
    assert metered == [{"input_tokens": 700, "output_tokens": 50, "cache_read_tokens": 0}] and Up.closed


def test_the_brain_credential_opens_nothing_else_and_every_refusal_is_the_same(client, lw):
    out, body = _place(lw)
    tok = body["brain"]["api_key"]
    refusals = [
        _brain_post(client, tok, method="GET", path="/v1/llm/models"),
        _brain_post(client, tok, path="/v1/llm/chat/completions"),
        _brain_post(client, tok, body={"model": "gpt-other", "input": "x"}),
        _brain_post(client, tok, body={"input": "x"}),
        _brain_post(client, tok, body={"model": BRAIN, "input": "x", "tools": [{"type": "web_search"}]}),
        _brain_post(client, tok, body={"model": BRAIN, "input": "x", "tools": [{"type": "mcp", "server_url": "https://x"}]}),
        _brain_post(client, tok[:-4] + "0000"),
        _brain_post(client, "hrb_junk"),
    ]
    assert {r.status_code for r in refusals} == {401} and len({r.content for r in refusals}) == 1
    # the call's relay token is no credential of the model door's at all
    assert _brain_post(client, gw._mint_live_token(out["call_id"], T0 + 600)).status_code == 401
    assert lw.sent == []


def test_the_brain_credential_is_dead_at_hang_up_and_past_the_calls_limit(client, lw):
    out, body = _place(lw)
    tok = body["brain"]["api_key"]
    lw.now[0] = T0 + 31 * 60
    assert _brain_post(client, tok).status_code == 401
    lw.now[0] = T0
    assert _brain_post(client, tok).status_code == 200
    lw.end(out["session_id"])
    assert _brain_post(client, tok).status_code == 401 and len(lw.sent) == 1


def test_the_brain_credential_is_held_to_its_calls_task_organization_model_and_connection(client, lw):
    out, body = _place(lw)
    call = out["call_id"]
    for field, other in (("session_id", "hsess_other"), ("tenant", "org-x"), ("rt_brain_model", "gpt-other"),
                         ("rt_brain_conn", "integration:Azure OpenAI"), ("model", rp.MODEL), ("rt_relayed", "0")):
        kept = lw.graph[call][field]
        lw.graph[call][field] = other
        assert _brain_post(client, body["brain"]["api_key"]).status_code == 401, field
        lw.graph[call][field] = kept
    assert _brain_post(client, body["brain"]["api_key"]).status_code == 200


def test_a_brain_credential_whose_connection_is_no_longer_the_brain_connection_is_refused(client, lw, monkeypatch):
    out, body = _place(lw)
    monkeypatch.setattr(rp, "BRAIN_INTEGRATION", "Azure OpenAI")
    assert _brain_post(client, body["brain"]["api_key"]).status_code == 401 and lw.sent == []


@pytest.mark.parametrize("provider,base,model,appends", [
    ("azure-foundry", "https://acct.openai.azure.com/openai/v1", "gpt-6.1-sol", True),
    ("azure-foundry", "https://acct.services.ai.azure.com/openai/v1", "gpt-6-luna", True),
    ("openai", "https://api.openai.com/v1", "gpt-6.1-sol", True),
    ("openai", "https://api.openai.com.evil.example/v1", "gpt-6.1-sol", False),
    ("openai", "https://proxy.example/v1", "gpt-6.1-sol", False),                   # an endpoint that only speaks its API
    ("openai", "", "gpt-6.1-sol", False),
    ("azure-foundry", "https://proxy.example/v1", "gpt-6.1-sol", False),
    ("azure-foundry", "https://acct.services.ai.azure.com/openai/v1", "deepseek-v4-pro", False),      # another maker's
    ("vercel", "https://ai-gateway.vercel.sh/v1", "gpt-6.1-sol", False),
    ("openrouter", "https://openrouter.ai/api/v1", "gpt-6.1-sol", False),
    ("tokenrouter", "https://api.openai.com/v1", "gpt-6.1-sol", False)])
def test_added_tools_are_appended_only_for_an_openai_model_on_azure_or_openai(provider, base, model, appends):
    assert rp.brain_appends_tools(provider, base, model) is appends


def test_a_call_tells_the_voice_service_where_added_tools_can_be_appended(lw):
    _, body = _place(lw)
    assert body["brain"]["appends_tools"] is True                             # this brain runs on Azure OpenAI


# ── brain models of other makers, on the instance's own connections ──
OTHER = "claude-sonnet-5.5"
OTHER_KEY = "SENTINEL-aggregator-key"
OTHER_INTEG = {"name": "My Vercel", "provider": "vercel",
               "config": {"base_url": "https://ai-gateway.vercel.sh/v1", "api_key": OTHER_KEY}}


@pytest.fixture
def other(lw, monkeypatch):
    """The instance with a second connection, and one model measured on that kind of connection."""
    have = run(gw._integrations_doc())
    held = {"on": [*have, OTHER_INTEG], "map": {}}

    async def doc(*a, **kw):
        return held["on"]

    async def mapped():
        return held["map"]
    monkeypatch.setattr(gw, "_integrations_doc", doc)
    monkeypatch.setattr(gw, "_model_map_doc", mapped)
    monkeypatch.setattr(rp, "BRAINS_MEASURED", {OTHER: frozenset({"vercel"})})
    lw.graph[LIVE_HID]["brain_model"] = OTHER
    lw.held = held
    return lw


def test_a_measured_brain_is_offered_only_with_its_kind_of_connection_and_unless_turned_off(other, monkeypatch):
    assert run(gw._realtime_brains()) == [BRAIN, OTHER]
    assert run(gw._realtime_brain_rows()) == [(BRAIN, "azure-foundry"), (OTHER, "vercel")]      # each says its connection's maker
    on = other.held["on"]
    for gone in ([i for i in on if i is not OTHER_INTEG], [*on[:-1], {**OTHER_INTEG, "enabled": False}],
                 [*on[:-1], {**OTHER_INTEG, "config": {"base_url": "https://ai-gateway.vercel.sh/v1"}}],
                 [*on[:-1], {**OTHER_INTEG, "provider": "openrouter"}]):            # not a kind it was measured on
        other.held["on"] = gone
        assert run(gw._realtime_brains()) == [BRAIN]
    other.held["on"] = on
    other.held["map"] = {OTHER: ""}                                                 # turned off by the operator
    assert run(gw._realtime_brains()) == [BRAIN]
    other.held["map"] = {}
    monkeypatch.setattr(rp, "BRAIN_DEPLOYMENTS", {})
    assert run(gw._realtime_brains()) == [OTHER] and run(gw._realtime_live_ready())   # no Azure brain needed


def _added(*tools) -> dict:
    return {"type": "additional_tools", "role": "developer", "tools": list(tools)}


FUNCTION = {"type": "function", "name": "lookup", "parameters": {"type": "object"}}


def test_tools_added_during_a_call_reach_the_provider_as_they_were_sent(client, lw):
    _, body = _place(lw)
    named = {**FUNCTION, "name": "pick", "parameters": {"type": "object", "properties": {"tools": {"type": "array"}}}}
    said = [{"role": "user", "content": "Hi"}, _added(FUNCTION, named),
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Hello."}]},
            {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "x"},
            {"type": "function_call", "call_id": "c1", "name": "lookup", "arguments": '{"tools": ["a"]}'},
            {"type": "function_call_output", "call_id": "c1", "output": "done"}]
    assert _brain_post(client, body["brain"]["api_key"], body={"model": BRAIN, "input": said}).status_code == 200
    assert json.loads(lw.sent[-1].content)["input"] == said


@pytest.mark.parametrize("item", [
    _added({"type": "web_search"}), _added(FUNCTION, {"type": "mcp", "server_url": "https://other.example"}),
    _added("lookup"), {"type": "additional_tools", "tools": {"type": "web_search"}}, {"type": "additional_tools"},
    {"type": "another_item", "tools": [FUNCTION]}, {"type": "another_item"}, {"type": None, "role": "user"}, {"content": "Hi"},
    {"type": "message", "role": "user", "content": "Hi", "tools": [FUNCTION]},
    {"role": "user", "content": [{"type": "input_text", "text": "Hi", "more": {"tools": [{"type": "web_search"}]}}]},
    {**_added(FUNCTION), "more": [{"tools": []}]}, [_added({"type": "web_search"})], "Hi", {"type": ["message"], "role": "user"}])
def test_an_added_tool_that_is_not_a_function_is_refused_as_one_in_tools_is(client, lw, item):
    _, body = _place(lw)
    r = _brain_post(client, body["brain"]["api_key"], body={"model": BRAIN, "input": [{"role": "user", "content": "Hi"}, item]})
    assert r.status_code == 401 and lw.sent == []


@pytest.mark.parametrize("levels", [900, 200_000])
@pytest.mark.parametrize("where", ["said", "more", "tools"])
def test_a_request_nested_past_any_real_one_is_refused_and_never_an_error(client, lw, levels, where):
    _, body = _place(lw)
    deep = '{"a":' * levels + "1" + "}" * levels
    said = {"said": '[{"role":"user","content":%s}]', "more": '[{"type":"message","role":"user","content":"Hi","more":[%s]}]',
            "tools": '[{"type":"additional_tools","tools":[{"type":"function","name":"f","parameters":%s}]}]'}[where] % deep
    r = client.post("/v1/llm/responses", content='{"model":"%s","input":%s}' % (BRAIN, said),
                    headers={"authorization": f"Bearer {body['brain']['api_key']}", "content-type": "application/json"})
    assert r.status_code == 401 and lw.sent == []


def test_a_tool_with_inputs_as_deep_as_real_ones_get_goes_through(client, lw):
    _, body = _place(lw)
    inputs = {"type": "string"}
    for _ in range(40):
        inputs = {"type": "object", "properties": {"in": inputs}}
    said = [{"role": "user", "content": "Hi"}, _added({**FUNCTION, "parameters": inputs})]
    assert _brain_post(client, body["brain"]["api_key"], body={"model": BRAIN, "input": said}).status_code == 200
    assert json.loads(lw.sent[-1].content)["input"] == said


def test_an_input_that_is_neither_words_nor_a_list_is_refused(client, lw):
    _, body = _place(lw)
    assert _brain_post(client, body["brain"]["api_key"], body={"model": BRAIN, "input": _added(FUNCTION)}).status_code == 401
    assert lw.sent == []


def test_the_door_sends_a_measured_brain_to_its_own_connection_under_its_own_key_and_nowhere_else(client, other):
    out, body = _place(other)
    assert "appends_tools" not in body["brain"]                               # a gateway to many makers
    tok = body["brain"]["api_key"]
    assert gw._verify_brain_cred(tok)["conn"] == "integration:My Vercel" and OTHER_KEY not in json.dumps(body)
    assert _brain_post(client, tok, body={"model": OTHER, "input": "x"}).status_code == 200
    (sent,) = other.sent
    assert str(sent.url) == "https://ai-gateway.vercel.sh/v1/responses"
    assert json.loads(sent.content)["model"] == gw._integration_models(OTHER_INTEG)[OTHER]
    assert sent.headers["authorization"] == f"Bearer {OTHER_KEY}" and "api-key" not in sent.headers
    assert _brain_post(client, tok, body={"model": BRAIN, "input": "x"}).status_code == 401      # the other brain: another credential
    assert _brain_post(client, tok, body={"model": OTHER, "input": "x"}, path="/v1/llm/chat/completions").status_code == 401
    # the connection is taken away, or the model is mapped elsewhere, while the call is on: refused, never sent elsewhere
    other.held["on"] = [i for i in other.held["on"] if i is not OTHER_INTEG]
    assert _brain_post(client, tok, body={"model": OTHER, "input": "x"}).status_code == 401
    other.held["on"] = [*other.held["on"], {**OTHER_INTEG, "name": "Another Vercel"}]
    assert _brain_post(client, tok, body={"model": OTHER, "input": "x"}).status_code == 401 and len(other.sent) == 1


@pytest.mark.parametrize("field,value", [
    ("models", ["gpt-other"]), ("route", "fallback"), ("provider", {"order": ["other"]}), ("providerOptions", {"gateway": {}}),
    ("plugins", [{"id": "web"}]), ("transforms", ["middle-out"]), ("base_url", "https://evil.example/v1"),
    ("service_tier", "priority"), ("bad\nfield", 1)])
def test_a_request_with_a_field_the_voice_service_does_not_send_is_refused_by_name(client, other, capsys, field, value):
    out, body = _place(other)
    tok = body["brain"]["api_key"]
    assert _brain_post(client, tok, body={"model": OTHER, "input": "x", field: value}).status_code == 401 and other.sent == []
    logged = capsys.readouterr().out
    assert f"does not send: {field.replace(chr(10), '?')} (refused so:" in logged and "evil.example" not in logged
    # all the voice service does send goes on as it is
    sent = {"model": OTHER, "input": "x", "stream": True, "store": False, "instructions": "Be brief.", "tools": [],
            "reasoning": {"effort": "low"}, "include": ["reasoning.encrypted_content"]}
    assert _brain_post(client, tok, body=sent).status_code == 200
    assert {k: v for k, v in json.loads(other.sent[-1].content).items() if k != "model"} == {k: v for k, v in sent.items() if k != "model"}
    # the provider is told to keep nothing, whatever the request says
    for asked in ({"store": True}, {}):
        assert _brain_post(client, tok, body={"model": OTHER, "input": "x", **asked}).status_code == 200
        assert json.loads(other.sent[-1].content)["store"] is False


def test_a_call_whose_brain_does_not_say_what_it_used_is_ended_after_that_answer(lw, monkeypatch, capsys):
    monkeypatch.setattr(gw, "_BRAIN_UNREAD_TELL_S", 0.05)
    monkeypatch.setattr(gw, "_BRAIN_UNREAD_END_S", 0.0)
    with TestClient(gw.app) as c:                                                   # one loop, so what a request starts can finish
        for answer, over in ((_completed(USAGE), False),
                             (b'data: {"type":"response.failed","response":{"usage":null}}\n\n', False),
                             (b'data: {"type":"response.output_text.delta","delta":"It pr', False),      # cut in the middle
                             (b'data: {"type":"response.completed","response":{"usage":null}}\n\n', True)):
            out, body = _place(lw)
            lw.answer = (200, answer, "text/event-stream")
            for _ in range(2):                                                      # a second such answer while the first is dealt with
                assert _brain_post(c, body["brain"]["api_key"]).status_code == 200
            for _ in range(40):
                if lw.graph[out["call_id"]]["status"] == rp.ENDED:
                    break
                time.sleep(0.01)
            assert (lw.graph[out["call_id"]]["status"] == rp.ENDED) is over
            if not over:
                lw.end(out["session_id"])
        assert lw.graph[out["call_id"]]["rt_end_reason"] == "error"
        # the caller was told, once, before the hang-up, by the voice alone
        (told,) = [t for c2 in lw.rth.calls.values() for t in c2.get("told", [])]
        assert told[0] != "ended" and told[1]["text"] == rp.BRAIN_UNREAD
        assert _brain_post(c, body["brain"]["api_key"]).status_code == 401
        assert not gw._brain_ending
    log = capsys.readouterr().out
    assert log.count("does not say what it uses (the caller was told") == 1
    assert log.count("usage=unread (cut)") == 4 and log.count("usage=unread (whole)") == 2


def test_two_answers_that_say_no_usage_end_a_call_once_and_say_why_once(lw, monkeypatch):
    monkeypatch.setattr(gw, "_BRAIN_UNREAD_TELL_S", 0.3)
    monkeypatch.setattr(gw, "_BRAIN_UNREAD_END_S", 0.3)
    ended = []
    real = gw._brain_unread_end

    async def end(call):
        ended.append(call)
        await real(call)
    monkeypatch.setattr(gw, "_brain_unread_end", end)
    with TestClient(gw.app) as c:
        out, body = _place(lw)
        lw.answer = (200, b'data: {"type":"response.completed","response":{"usage":null}}\n\n', "text/event-stream")
        assert [_brain_post(c, body["brain"]["api_key"]).status_code for _ in range(2)] == [200, 200]
        until = time.monotonic() + 5
        while lw.graph[out["call_id"]]["status"] != rp.ENDED and time.monotonic() < until:
            time.sleep(0.02)
        assert lw.graph[out["call_id"]]["status"] == rp.ENDED and ended == [out["call_id"]]
        assert len([t for c2 in lw.rth.calls.values() for t in c2.get("told", [])]) == 1


def test_a_brain_credential_is_no_other_credential_and_no_other_is_it(lw):
    call = rp.SID_PREFIX + "a" * 32
    tok = gw._mint_brain_cred(call, "hsess_1", ORG, CONN, BRAIN, T0 + 60)
    assert tok.startswith("hrb_") and gw._verify_brain_cred(tok)["call"] == call
    assert gw._verify_live_token(tok) is None and gw._verify_realtime_upstream(tok) == ""
    assert gw._verify_hosted_cred(tok) is None
    live = gw._mint_live_token(call, T0 + 60)
    assert live.startswith("hrlv_") and gw._verify_live_token(live)["call"] == call and gw._verify_brain_cred(live) is None
    up = gw._mint_realtime_upstream(call)
    assert gw._verify_brain_cred(up) is None and gw._verify_live_token(up) is None
    # the other prefix on the same body is not that credential
    assert gw._verify_live_token("hrlv_" + tok[4:]) is None and gw._verify_brain_cred("hrb_" + live[5:]) is None
    past = gw._mint_brain_cred(call, "hsess_1", ORG, CONN, BRAIN, time.time() - 1)
    assert gw._verify_brain_cred(past) is None
    with pytest.raises(rp.ProviderError):
        gw._mint_brain_cred(call, "hsess|1", ORG, CONN, BRAIN, T0)          # a part that would split is never minted


def test_the_brain_credential_is_on_no_log_line(client, lw, capsys):
    out, body = _place(lw)
    tok = body["brain"]["api_key"]
    _brain_post(client, tok)
    _brain_post(client, tok, body={"model": "gpt-other"})
    lw.end(out["session_id"])
    logged = capsys.readouterr().out
    assert tok not in logged and tok[4:30] not in logged and "[brain] refused" in logged


# ── the voice's relay ──
SCRIPT = ['{"type":"session.created","session":{"id":"live_1"}}', b"\x00\x01pcm-out"]
START = json.dumps({"type": "session.start", "session": {"model": DEPLOYMENT, "delegation": {"type": "client"},
                                                          "instructions": "Ünïcode greeting"}})


class Upstream:
    """The provider's Live socket, on this machine: what it was sent, byte for byte, and how it was signed in to."""

    def __init__(self):
        from websockets.sync.server import serve
        self.frames: list = []
        self.headers: list[dict] = []
        self.closed = threading.Event()
        self.server = serve(self.handle, "127.0.0.1", 0)
        self.port = self.server.socket.getsockname()[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def handle(self, conn):
        from websockets.exceptions import ConnectionClosed
        self.headers.append({k.lower(): v for k, v in conn.request.headers.raw_items()})
        try:
            self.frames.append(conn.recv())
            for f in SCRIPT:
                conn.send(f)
            for msg in conn:
                self.frames.append(msg)
                conn.send(msg)                                    # every later frame comes back as it went
        except ConnectionClosed:
            pass
        finally:
            self.closed.set()


@pytest.fixture
def up(lw, monkeypatch):
    u = Upstream()

    async def socket():
        return f"ws://127.0.0.1:{u.port}/openai/v1/live/sessions", {"api-key": UPSTREAM_KEY}
    monkeypatch.setattr(gw._REALTIME_AZURE, "live_socket", socket)
    yield u
    u.server.shutdown()


def _relay_token(lw) -> tuple[dict, dict]:
    out, body = _place(lw)
    got = run(gw.realtime_upstream(_Req({"authorization": f"Bearer {body['upstream']['token']}"})))
    return out, got


def _recv(ws, wait=5.0) -> dict:
    """One message from the relay's socket, or a failure after `wait` seconds (never a hung test)."""
    got: list = []
    t = threading.Thread(target=lambda: got.append(ws.receive()), daemon=True)
    t.start()
    t.join(wait)
    assert got, "the relay said nothing"
    return got[0]


def _frame(msg: dict):
    return msg.get("text") if msg.get("text") is not None else msg.get("bytes")


def _denied(client, tok) -> WebSocketDenialResponse:
    with pytest.raises(WebSocketDenialResponse) as e:
        with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {tok}"}):
            pass
    return e.value


def _logged(capsys, what: str) -> str:
    logged = ""
    for _ in range(150):                                  # the relay's closing line comes once both sides are closed
        logged += capsys.readouterr().out
        if what in logged:
            break
        time.sleep(0.02)
    return logged


def test_the_upstream_answer_for_a_gpt_live_call_is_the_relay_and_a_token_for_one_connection(lw, monkeypatch):
    out, got = _relay_token(lw)
    assert set(got) == {"provider", "url", "token", "deployment"}
    assert got["provider"] == "openai-live" and got["deployment"] == DEPLOYMENT
    assert got["url"] == "wss://gateway.example/v1/realtime/live" and got["token"].startswith("hrlv_")
    assert gw._verify_live_token(got["token"])["call"] == out["call_id"]
    assert routes.AZURE_KEY not in json.dumps(got) and lw.azure == []


def test_an_external_voice_service_with_no_https_address_to_reach_gives_no_gpt_live_connection(lw, monkeypatch):
    monkeypatch.setattr(gw, "_own_origins", lambda: ["http://127.0.0.1:8080"])
    monkeypatch.setenv("HARNESS_GATEWAY_URL", "http://127.0.0.1:8080")
    assert not gw._loopback_url(gw.REALTIME.provider.base)            # the voice service is elsewhere
    with pytest.raises(rp.ProviderError) as e:
        gw._realtime_live_of(rp.SID_PREFIX + "b" * 32, T0 + 60)
    assert e.value.status == 503


@pytest.mark.parametrize("harness, gateway", [
    ("http://127.0.0.1:8790", "http://127.0.0.1:8080"),
    ("http://localhost:8790", "http://127.0.0.1:9123"),
    ("http://[::1]:8790", "http://127.0.0.2:8080"),
])
def test_the_voice_service_beside_the_gateway_reaches_the_relay_over_loopback(lw, monkeypatch, harness, gateway):
    """The image's own voice service (rth serve, reached at a loopback HR_REALTIME_HARNESS_URL) opens a GPT-Live
    connection at the gateway's own loopback address, ws://, never out and back in at the public one."""
    monkeypatch.setattr(gw.REALTIME.provider, "base", harness)
    monkeypatch.setenv("HARNESS_GATEWAY_URL", gateway)
    url, token = gw._realtime_live_of(rp.SID_PREFIX + "b" * 32, T0 + 60)
    assert url == "ws://" + gateway[len("http://"):] + "/v1/realtime/live" and token.startswith("hrlv_")
    monkeypatch.setattr(gw, "_own_origins", lambda: ["http://127.0.0.1:8080"])
    assert gw._realtime_live_of(rp.SID_PREFIX + "b" * 32, T0 + 60)[0].startswith("ws://")   # no https needed


@pytest.mark.parametrize("harness, gateway", [
    ("http://rth.internal:8790", "http://127.0.0.1:8080"),            # the voice service elsewhere
    ("http://127.0.0.1:8790", "http://gw.internal:8080"),             # the gateway reached away from loopback
    ("http://127.0.0.1:8790", "https://127.0.0.1:8443"),              # not plain http on loopback
    ("http://127.1.example:8790", "http://127.0.0.1:8080"),           # a name that only starts like loopback
])
def test_any_other_voice_service_gets_the_public_tls_address(lw, monkeypatch, harness, gateway):
    monkeypatch.setattr(gw.REALTIME.provider, "base", harness)
    monkeypatch.setenv("HARNESS_GATEWAY_URL", gateway)
    assert gw._realtime_live_of(rp.SID_PREFIX + "b" * 32, T0 + 60)[0] == "wss://gateway.example/v1/realtime/live"


def test_the_upstream_answer_names_the_loopback_relay_for_the_voice_service_beside_the_gateway(lw, monkeypatch):
    out, body = _place(lw)                                  # placed on the test's voice service, then
    monkeypatch.setattr(gw.REALTIME.provider, "base", "http://127.0.0.1:8790")   # that service is the one beside it
    monkeypatch.setenv("HARNESS_GATEWAY_URL", "http://127.0.0.1:8080")
    got = run(gw.realtime_upstream(_Req({"authorization": f"Bearer {body['upstream']['token']}"})))
    assert got["url"] == "ws://127.0.0.1:8080/v1/realtime/live" and got["token"].startswith("hrlv_")
    assert gw._verify_live_token(got["token"])["call"] == out["call_id"]


def test_the_relay_passes_every_frame_both_ways_as_it_came_on_the_instances_own_sign_in(client, up, lw, capsys):
    out, got = _relay_token(lw)
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {got['token']}"}) as ws:
        ws.send_text(START)
        said = [_frame(_recv(ws)) for _ in SCRIPT]
        ws.send_bytes(b"\x10\x00pcm\xfe")
        ws.send_text('{"type":"session.input_audio.append","audio":"AAEC"}')
        echoed = [_frame(_recv(ws)), _frame(_recv(ws))]
    assert said == SCRIPT
    assert echoed == [b"\x10\x00pcm\xfe", '{"type":"session.input_audio.append","audio":"AAEC"}']
    assert up.frames == [START, b"\x10\x00pcm\xfe", '{"type":"session.input_audio.append","audio":"AAEC"}']
    (h,) = up.headers
    assert h["api-key"] == UPSTREAM_KEY and got["token"] not in json.dumps(h)
    assert up.closed.wait(5)
    logged = _logged(capsys, "[live] closed")
    assert "frames_to_provider=3 frames_to_voice=4" in logged
    assert got["token"] not in logged and "AAEC" not in logged and "Ünïcode" not in logged


@pytest.mark.parametrize("address", ["ws://127.0.0.1:8080", "wss://gateway.example"])
def test_the_relay_takes_a_connection_at_either_address(up, lw, address):
    """The voice service beside the gateway connects at its loopback address over ws://, any other at the public one
    over wss://: the relay serves both the same."""
    out, got = _relay_token(lw)
    scheme, host = address.split("://")
    c = TestClient(gw.app, base_url=("http://" if scheme == "ws" else "https://") + host)   # no lifespan, as `client`
    with c.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {got['token']}"}) as ws:
        ws.send_text(START)
        assert [_frame(_recv(ws)) for _ in SCRIPT] == SCRIPT
    assert up.frames == [START] and up.closed.wait(5)


def test_every_refusal_of_the_relay_is_one_401_and_opens_nothing_upstream(client, up, lw):
    out, got = _relay_token(lw)
    tok = got["token"]
    refusals = [_denied(client, ""), _denied(client, tok[:-4] + "0000"), _denied(client, "hrb_x.y"),
                _denied(client, gw._mint_brain_cred(out["call_id"], out["session_id"], ORG, CONN, BRAIN, T0 + 60))]
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {tok}"}) as ws:
        ws.send_text(START)
        _recv(ws)
    refusals.append(_denied(client, tok))                                       # its one connection is used
    again = gw._mint_live_token(out["call_id"], T0 + 600)
    lw.now[0] = T0 + 31 * 60
    refusals.append(_denied(client, again))                                     # past the call's limit
    assert {r.status_code for r in refusals} == {401} and len({r.content for r in refusals}) == 1
    assert len(up.headers) == 1


def test_the_relay_closes_both_sides_when_the_call_is_hung_up(client, up, lw):
    out, got = _relay_token(lw)
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {got['token']}"}) as ws:
        ws.send_text(START)
        for _ in SCRIPT:
            _recv(ws)
        lw.end(out["session_id"])
        closed = _recv(ws)
    assert closed["type"] == "websocket.close" and closed["code"] == 1000
    assert up.closed.wait(5)


def test_the_relay_closes_both_sides_at_the_calls_limit(client, up, lw):
    out, got = _relay_token(lw)
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {got['token']}"}) as ws:
        ws.send_text(START)
        for _ in SCRIPT:
            _recv(ws)
        lw.now[0] = float(lw.graph[out["call_id"]]["rt_deadline"]) + 1
        closed = _recv(ws)
    assert closed["type"] == "websocket.close" and closed["code"] == 1000
    assert up.closed.wait(5)


@pytest.mark.parametrize("later", [
    {"type": "session.update", "session": {"model": "another-deployment"}},
    {"type": "session.update", "model": "another-deployment"},
    {"type": "session.start", "session": {"model": "another-deployment"}},
    {"type": "session.start", "session": {"audio": {}}},                              # a fork names no model
    {"type": "session.update", "session": {"delegation": {"type": "responses", "responses": {"model": "gpt-other"}}}},
    {"type": "session.update", "session": {"delegation": {"type": "decisions", "decisions": {"model": "x"}}}},
    {"type": "session.update", "session": {"delegation": "server"}},
    {"type": "response.create", "model": "gpt-other"},
])
def test_a_later_frame_that_moves_the_session_is_refused_and_never_reaches_the_provider(client, up, lw, later):
    out, got = _relay_token(lw)
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {got['token']}"}) as ws:
        ws.send_text(START)
        for _ in SCRIPT:
            _recv(ws)
        ws.send_text(json.dumps(later))
        closed = _recv(ws)
    assert closed["type"] == "websocket.close" and closed["code"] == 4401
    assert closed["reason"] == "This connection's session is set by the server."
    assert up.frames == [START]


def test_the_relay_token_reaches_the_voice_service_alone(client, up, lw, capsys):
    """It comes only in the upstream answer, to the voice service (the call's own operator token asks for it): no answer
    an app or a device reads holds it, nor any record or line."""
    out, got = _relay_token(lw)
    tok, sid, call = got["token"], out["session_id"], out["call_id"]
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {tok}"}) as ws:
        ws.send_text(START)
        _recv(ws)
    seen = [json.dumps(out), json.dumps(lw.turns(sid), default=str), json.dumps(lw.events(sid), default=str)]
    ended = lw.end(sid)
    seen += [json.dumps(ended, default=str), json.dumps(lw.graph, default=str), json.dumps(lw.cards, default=str),
             json.dumps(lw.usage, default=str), json.dumps(lw.rth.body(), default=str)]
    seen.append(_logged(capsys, "[live] closed"))
    blob = "\n".join(seen)
    assert tok not in blob and gw._LIVE_PREFIX not in blob
    assert tok.split(".")[0][len(gw._LIVE_PREFIX):] not in blob                  # not even its body


def test_each_connection_takes_a_fresh_token_from_the_upstream_mint_and_none_after_hang_up(client, up, lw):
    """A used token stays dead; a reconnect asks the same upstream mint (the call's operator token, the call open) for a
    fresh one, and is refused once the call is hung up."""
    out, body = _place(lw)
    ask = lambda: run(gw.realtime_upstream(_Req({"authorization": f"Bearer {body['upstream']['token']}"})))  # noqa: E731
    first = ask()["token"]
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {first}"}) as ws:
        ws.send_text(START)
        _recv(ws)
    assert _denied(client, first).status_code == 401                         # a second use of a token
    lw.now[0] += rp.UPSTREAM_PACE_S
    again = ask()["token"]
    assert again != first
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {again}"}) as ws:
        ws.send_text(START)
        assert _frame(_recv(ws)) == SCRIPT[0]
    lw.end(out["session_id"])
    lw.now[0] += rp.UPSTREAM_PACE_S
    e = routes._refused(ask)
    assert e.status_code == 403 and _code(e) == "call_ended"


def test_a_frame_that_names_a_key_twice_is_refused_and_a_frame_that_moves_nothing_goes_on(client, up, lw):
    out, got = _relay_token(lw)
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {got['token']}"}) as ws:
        ws.send_text(START)
        for _ in SCRIPT:
            _recv(ws)
        fine = json.dumps({"type": "session.update", "session": {"model": DEPLOYMENT, "voice": "marin"}})
        ws.send_text(fine)
        assert _frame(_recv(ws)) == fine
        ws.send_text('{"type":"session.update","model":"%s","model":"another"}' % DEPLOYMENT)
        closed = _recv(ws)
    assert closed["code"] == 4401 and up.frames == [START, fine]


@pytest.mark.parametrize("first", [
    json.dumps({"type": "session.update", "session": {"model": DEPLOYMENT}}),
    json.dumps({"type": "session.start", "session": {"model": "another-deployment"}}),
    json.dumps({"type": "session.start", "session": {}}),
    b"\x00not-json",
])
def test_a_first_frame_that_does_not_start_this_instances_deployment_is_closed_and_never_sent_on(client, up, lw, first):
    out, got = _relay_token(lw)
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {got['token']}"}) as ws:
        ws.send_bytes(first) if isinstance(first, bytes) else ws.send_text(first)
        closed = _recv(ws)
    assert closed["type"] == "websocket.close" and closed["code"] == 4401
    assert up.closed.wait(5) and up.frames in ([], [None])


def test_a_call_holds_up_to_three_open_connections_and_a_fourth_is_refused_until_one_closes(client, up, lw):
    out, _ = _relay_token(lw)
    call = out["call_id"]
    toks = [gw._mint_live_token(call, T0 + 600) for _ in range(5)]
    socks = []
    try:
        for t in toks[:3]:
            cm = client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {t}"})
            ws = cm.__enter__()
            ws.send_text(START)
            _recv(ws)
            socks.append((cm, ws))
        fourth = _denied(client, toks[3])
        assert fourth.status_code == 429
        cm, ws = socks.pop()
        cm.__exit__(None, None, None)
        for _ in range(100):
            if not any(k.endswith("::2") for k in gw._REALTIME_LOCKS):
                break
            time.sleep(0.02)
        with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {toks[4]}"}) as ws:
            ws.send_text(START)
            assert _recv(ws)
    finally:
        for cm, _ws in socks:
            cm.__exit__(None, None, None)
    # a refused fourth did not spend its token's one use
    assert any(k == f"realtime-live::{gw._verify_live_token(toks[4])['nonce']}" for k in gw._REALTIME_LOCKS)
    assert not any(k == f"realtime-live::{gw._verify_live_token(toks[3])['nonce']}" for k in gw._REALTIME_LOCKS)


def test_the_relays_frame_check_reads_without_changing():
    ok = json.dumps({"type": "session.start", "session": {"model": "d", "delegation": {"type": "client"}}})
    assert gw._live_frame_refusal(ok, True, "d") == ""
    assert gw._live_frame_refusal(b"\x00audio", False, "d") == ""             # audio as bytes names nothing
    assert gw._live_frame_refusal("[1,2]", False, "d") == ""                   # nor does a frame that is no object
    assert gw._live_frame_refusal("[1,2]", True, "d") != ""
    gw._live_frame_refusal("[" * 100_000, False, "d")                          # deep nesting never raises
    assert gw._live_frame_refusal(ok, True, "") != ""                          # no deployment named: nothing goes on


def test_a_voice_model_no_connection_serves_says_which_kind_would(monkeypatch):
    """`needs` is what a page names when it asks for a key: only for a model that cannot run for want of that kind."""
    have = []

    async def docs(*a, **k):
        return list(have)
    monkeypatch.setattr(gw, "_integrations_doc", docs)

    def needs(servable):
        view = asyncio.run(gw._harness_models_view({}, rp.KIND, servable))
        return {m["id"]: m.get("needs") for m in view["models"]}
    assert needs(set()) == {rp.MODEL: "azure-foundry", "gemini-3.8-live": "google", rp.LIVE_MODEL: "azure-foundry"}
    have.append({"name": "g", "provider": "google", "config": {}})
    assert needs({"gemini-3.8-live"})["gemini-3.8-live"] is None
    have.append({"name": "a", "provider": "azure-foundry", "config": {}})
    assert set(needs(set()).values()) == {None}                         # the keys are there: another one is not the answer
    view = asyncio.run(gw._harness_models_view({}, "codex", set()))
    assert not any("needs" in m for m in view["models"])
