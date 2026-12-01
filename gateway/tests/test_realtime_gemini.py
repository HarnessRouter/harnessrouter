"""A voice call on Gemini Live: a Realtime setup whose model is gemini-3.8-live, relayed by a Realtime Harness,
with Gemini's ephemeral token minted on the instance's Google AI Studio connection for each connection of the call.

The harness, Azure and Google are one httpx MockTransport that tells them apart by host (test_realtime_harness's
Relay, with Google added). What is asserted is the model each side is told, what Google was asked and with which
key, what the harness was answered, what was recorded and what was billed, and that the Google key leaves no
trace anywhere but on Google's own host.
"""
from __future__ import annotations

import asyncio
import datetime
import json
import pathlib
import sys

import httpx
import pytest
from fastapi import HTTPException

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import realtime_plane as rp  # noqa: E402
from test_realtime_harness import OPERATOR_KEY, TURNS, UPSTREAM_TOKEN, Relay  # noqa: E402
from test_realtime_plane import AZURE_KEY, HID, HV, P, T0  # noqa: E402

GOOGLE_KEY = "SENTINEL-google-key-never-leaves"
TOKEN = "auth_tokens/SENTINEL-ephemeral"
MODEL = "gemini-3.8-live"
GHV = {**HV, "default_model": MODEL}


class Google:
    """Google's token mint, as much as the plane reaches."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.status = 200

    def handle(self, r: httpx.Request) -> httpx.Response:
        self.calls.append(r)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"code": self.status, "status": "PERMISSION_DENIED",
                                                               "message": f"no, and {GOOGLE_KEY}"}})
        return httpx.Response(200, json={"name": TOKEN})

    def body(self, i: int = -1) -> dict:
        return json.loads(self.calls[i].content)


class GeminiRelay(Relay):
    def __init__(self, monkeypatch, google_connection: bool = True):
        super().__init__(monkeypatch)
        self.google = Google()
        if google_connection:
            self.connections.append({"name": "Gemini Live (test)", "provider": "google",
                                     "config": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                                                "api_key": GOOGLE_KEY}})

        async def connections():
            return self.connections
        monkeypatch.setattr(rp, "transport", httpx.MockTransport(
            lambda r: self.rth.handle(r) if r.url.host == "rth.internal"
            else self.google.handle(r) if r.url.host == rp.GEMINI_HOST else self.az.handle(r)))
        self.gemini = rp.GeminiRealtime(connections)
        self.provider._gemini = self.gemini

    def create_gemini(self, **body):
        return asyncio.run(self.svc.create(P, HID, GHV, rp.SessionBody(**body)))


@pytest.fixture
def g(monkeypatch):
    return GeminiRelay(monkeypatch)


def _refused(fn) -> HTTPException:
    with pytest.raises(HTTPException) as e:
        fn()
    return e.value


# ── the call's model ────────────────────────────────────────────────────────────────────────────
def test_a_setup_on_gemini_live_calls_on_it_and_any_other_model_calls_on_the_instances():
    assert rp.call_model({"default_model": MODEL}) == MODEL
    assert rp.call_model({"default_model": rp.MODEL}) == rp.MODEL
    assert rp.call_model({"default_model": "gemini-3.8-flash"}) == rp.MODEL       # a chat model is not a call's
    assert rp.call_model({}) == rp.MODEL and rp.call_model(None) == rp.MODEL


def test_a_call_that_asks_for_a_model_runs_on_it_whatever_the_setups_and_one_no_call_takes_is_refused():
    assert rp.call_model({"default_model": rp.MODEL}, MODEL) == MODEL
    assert rp.call_model({"default_model": MODEL}, rp.MODEL) == rp.MODEL
    assert rp.call_model({"default_model": MODEL}, "  ") == MODEL                   # nothing asked: the setup's own
    for asked in ("gemini-3.8-flash", "gpt-5.4", "nonsense"):
        e = _refused(lambda: rp.call_model({"default_model": MODEL}, asked))
        assert e.status_code == 422 and f"'{asked}'" in str(e.detail)               # never another model instead


def test_a_call_of_a_setup_on_the_instances_model_may_run_on_gemini_live_and_is_minted_and_billed_for_it(g):
    out = asyncio.run(g.svc.create(P, HID, HV, rp.SessionBody(model=MODEL, max_minutes=10)))
    sid = out["session_id"]
    assert out["model"] == MODEL and g.rth.body()["model"] == MODEL
    rec = g.records[sid]
    assert rec["model"] == MODEL and float(rec["rt_usd_per_min"]) == rp.USD_PER_MIN_GEMINI
    assert g.upstream(sid)["provider"] == "gemini" and g.google.body()["bidiGenerateContentSetup"]["model"] == f"models/{MODEL}"
    assert g.az.calls == []
    g.now[0] = T0 + 90
    want = (200 * 0.75 + 600 * 3.00 + 200 * 0.75 + 50 * 4.50 + 250 * 12.00) / 1_000_000   # TURNS at Google's prices
    assert g.end(sid)["spend_usd"] == pytest.approx(round(want, 6))


def test_a_gemini_call_is_placed_on_the_harness_for_its_model_with_its_clock_rate(g):
    out = g.create_gemini(max_minutes=10)
    sid = out["session_id"]
    assert g.rth.body()["model"] == MODEL and out["model"] == MODEL
    rec = g.records[sid]
    assert rec["model"] == MODEL and float(rec["rt_usd_per_min"]) == rp.USD_PER_MIN_GEMINI
    assert json.loads(rec["rt_ref"]) == {"provider": "harness", "session": "hsess_relay1", "model": MODEL}
    assert g.google.calls == [] and g.az.calls == []              # a provider is asked when the harness connects


def test_a_gemini_call_with_a_cost_limit_stops_where_googles_per_minute_figure_reaches_it(g):
    sid = g.create_gemini(max_minutes=30, max_cost_usd=0.115)["session_id"]
    assert float(g.records[sid]["rt_deadline"]) == pytest.approx(T0 + 0.115 / rp.USD_PER_MIN_GEMINI * 60)


def test_a_gemini_call_on_an_instance_with_no_google_key_starts_nothing(monkeypatch):
    g = GeminiRelay(monkeypatch, google_connection=False)
    e = _refused(g.create_gemini)
    assert e.status_code == 503 and rp.GEMINI_NOT_SET_UP in str(e.detail)
    assert g.rth.calls == [] and g.google.calls == []
    (rec,) = g.records.values()
    assert rec["status"] == "failed" and rec["rt_open"] == "0" and g.posted == []


# ── the call's way to Gemini ────────────────────────────────────────────────────────────────────
def test_each_connection_is_given_an_ephemeral_token_for_one_session_of_the_calls_model(g):
    sid = g.create_gemini(max_minutes=10)["session_id"]
    g.now[0] = T0 + 120                                             # two of its ten minutes gone
    out = g.upstream(sid)
    assert out == {"provider": "gemini", "client_secret": TOKEN, "model": MODEL, "deployment": MODEL,
                   "url": "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta."
                          "GenerativeService.BidiGenerateContentConstrained"}
    (req,) = g.google.calls
    assert str(req.url) == "https://generativelanguage.googleapis.com/v1beta/auth_tokens"
    assert req.headers["x-goog-api-key"] == GOOGLE_KEY and "authorization" not in req.headers
    body = g.google.body()
    at = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    # one session, started within the secret's minutes, of this model whatever the harness's setup says, taking
    # messages for what is left of the call and a minute more (a resumed connection keeps the same token)
    assert body == {"uses": 1, "expireTime": at(T0 + 120 + 8 * 60 + 60), "newSessionExpireTime": at(T0 + 120 + rp.SECRET_TTL_S),
                    "bidiGenerateContentSetup": {"model": f"models/{MODEL}"}, "fieldMask": "model"}
    assert g.az.calls == [] and g.records[sid]["rt_upstream"] == "1"
    kept = json.dumps(out) + json.dumps(g.records) + json.dumps(g.cards, default=str)
    assert GOOGLE_KEY not in kept and AZURE_KEY not in kept


def test_the_model_a_token_is_minted_for_is_the_calls_own_record_never_the_harnesss_word(g):
    sid = g.create_gemini()["session_id"]
    g.upstream(sid)
    azure_sid = g.create()["session_id"]                            # a call of a setup on the instance's model
    g.upstream(azure_sid)
    assert len(g.google.calls) == 1 and len(g.az.calls) == 1


def test_a_token_google_refuses_is_not_given_and_its_words_are_not_passed_on(g):
    sid = g.create_gemini()["session_id"]
    g.google.status = 403
    e = _refused(lambda: g.upstream(sid))
    assert e.status_code == 503 and "HTTP 403, PERMISSION_DENIED" in str(e.detail) and GOOGLE_KEY not in str(e.detail)
    g.google.status = 200
    g.connections = [c for c in g.connections if c["provider"] != "google"]
    e = _refused(lambda: g.upstream(sid))
    assert e.status_code == 503 and rp.GEMINI_NOT_SET_UP in str(e.detail)


def test_an_answer_without_a_token_is_not_handed_on(g, monkeypatch):
    sid = g.create_gemini()["session_id"]
    monkeypatch.setattr(g.google, "handle", lambda r: httpx.Response(200, json={"name": "not-a-token"}))
    e = _refused(lambda: g.upstream(sid))
    assert e.status_code == 502 and "without a token" in str(e.detail)


# ── which Google connection a call uses ─────────────────────────────────────────────────────────
OTHER_KEY = "SENTINEL-the-other-google-key"


def test_a_call_uses_the_connection_the_model_is_routed_to_as_a_typed_turn_does(g, monkeypatch):
    # two Google connections, the older one first: the model map routes gemini-3.8-live to the second
    g.connections.insert(0, {"name": "Google AI Studio", "provider": "google", "config": {"api_key": OTHER_KEY}})
    routes = {MODEL: "Gemini Live (test)"}

    async def routed(model):
        return routes.get(model, "")
    g.gemini._routed = routed
    sid = g.create_gemini()["session_id"]
    g.upstream(sid)
    assert g.google.calls[-1].headers["x-goog-api-key"] == GOOGLE_KEY
    routes[MODEL] = "Google AI Studio"                               # routed elsewhere: that key, from the next mint
    g.upstream(sid)
    assert g.google.calls[-1].headers["x-goog-api-key"] == OTHER_KEY


def test_a_model_no_connection_is_routed_for_starts_no_call(g):
    async def routed(model):
        return ""                                                    # switched off, or no Google key serves it
    g.gemini._routed = routed
    e = _refused(g.create_gemini)
    assert e.status_code == 503 and rp.GEMINI_NOT_SET_UP in str(e.detail) and g.rth.calls == []


def test_the_instance_may_name_the_connection_outright(monkeypatch):
    monkeypatch.setenv("HR_REALTIME_GOOGLE_INTEGRATION", "Gemini Live (test)")
    g = GeminiRelay(monkeypatch)
    g.connections.insert(0, {"name": "Google AI Studio", "provider": "google", "config": {"api_key": OTHER_KEY}})

    async def connections():
        return g.connections

    async def routed(model):
        return "Google AI Studio"
    g.gemini = g.provider._gemini = rp.GeminiRealtime(connections, routed=routed)
    sid = g.create_gemini()["session_id"]
    g.upstream(sid)
    assert g.google.calls[-1].headers["x-goog-api-key"] == GOOGLE_KEY


# ── what a Gemini call is billed ────────────────────────────────────────────────────────────────
def test_a_gemini_call_is_billed_its_tokens_at_googles_prices(g):
    sid = g.create_gemini()["session_id"]
    g.now[0] = T0 + 90
    out = g.end(sid)
    # TURNS: 1000 in (600 audio, 400 text, 200 of it cached); 300 out (250 audio, 50 text)
    want = (200 * 0.75 + 600 * 3.00 + 200 * 0.75 + 50 * 4.50 + 250 * 12.00) / 1_000_000
    assert out["spend_usd"] == pytest.approx(round(want, 6))
    assert g.records[sid]["rt_billed_by"] == "tokens" and g.posted[-1][2] == pytest.approx(round(want, 6))


def test_prices_follow_the_model_and_an_unknown_one_is_billed_at_the_instances():
    usd, _ = rp.tokens_usd(TURNS, rp.USD_PER_M_GEMINI)
    assert usd < rp.tokens_usd(TURNS)[0] == rp.tokens_usd(TURNS, rp.PRICES[rp.MODEL])[0]
    assert rp.PRICES[MODEL] is rp.USD_PER_M_GEMINI and rp.usd_per_min(MODEL) == rp.USD_PER_MIN_GEMINI
    assert rp.usd_per_min(rp.MODEL) == rp.USD_PER_MIN


def test_the_app_wires_gemini_live_into_the_relayed_calls(monkeypatch):
    import os
    os.environ.setdefault("HR_BACKING", "local")
    import app as gw
    assert isinstance(gw._REALTIME_GEMINI, rp.GeminiRealtime)
    # the call's connection is the model map's, the one a typed turn on the setup is given
    conns = [{"name": "Google AI Studio", "provider": "google", "config": {"api_key": "a"}},
             {"name": "Gemini Live (test)", "provider": "google", "config": {"api_key": "b"}}]

    async def docs(*_a, **_k):
        return conns

    async def stored():
        return {MODEL: "Gemini Live (test)"}
    monkeypatch.setattr(gw, "_integrations_doc", docs)
    monkeypatch.setattr(gw, "_model_map_doc", stored)
    assert asyncio.run(gw._REALTIME_GEMINI._connection(MODEL))["name"] == "Gemini Live (test)"
    assert asyncio.run(gw._mapped_integration_conn("realtime", MODEL))["name"] == "integration:Gemini Live (test)"
    if isinstance(gw.REALTIME.provider, rp.HarnessRealtime):
        assert gw.REALTIME.provider._gemini is gw._REALTIME_GEMINI
    assert OPERATOR_KEY and UPSTREAM_TOKEN          # (imported for the Relay world's own checks)
