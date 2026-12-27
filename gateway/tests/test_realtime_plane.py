"""Voice calls on a harness: the plane's contract, on ports a test owns.

realtime_plane.py knows nothing of the gateway: it is handed a provider and the gateway's ports.
Here the ports are a dict of records, a list of posted usage and a one-holder lock, and Azure's
realtime API is an httpx MockTransport. So what is asserted is what Azure was asked, what the
caller was answered, what was recorded and what was metered. The routes and the real ports are
tested where they are wired.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import pathlib
import sys

import httpx
import pytest
from fastapi import HTTPException

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import realtime_plane as rp  # noqa: E402

ORG = "voiceorg"
HID = "har_1"
AZURE_KEY = "SENTINEL-azure-key-never-leaves"
SECRET = "ek_test_client_secret_1"
PROMPT = "You are Neo, the company's orchestrator."
T0 = 1_900_000_000.0
# the line a call placed at T0 is told the date by, in UTC (realtime_plane.now_line)
NOW_T0 = "Now: Sunday 17 March 2030, 17:46 (UTC)."
CONNECTIONS = [
    {"name": "OpenRouter", "provider": "openrouter", "config": {"api_key": "sk-or-not-this-one"}},
    {"name": "Azure OpenAI", "provider": "azure-foundry",
     "config": {"base_url": "https://voice-res.openai.azure.com/openai/v1", "api_key": AZURE_KEY}},
]
MCP_TOOLS = [
    {"name": "github__list_pull_requests", "description": "Open pull requests.",
     "inputSchema": {"$schema": "x", "type": "object", "properties": {"state": {"type": "string"}}}},
    {"name": "github__merge_pull_request", "description": "Merge one.", "inputSchema": {"type": "object"}},
    {"name": "not a name the API takes", "description": "", "inputSchema": {}},
]
P = {"org": ORG, "member": "founder@acme.test", "via": "person"}
HV = {"name": "Neo", "org": ORG, "workspace": "ws1", "system_prompt": PROMPT}


class Azure:
    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.status = 200

    def handle(self, r: httpx.Request) -> httpx.Response:
        self.calls.append(r)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"code": "DeploymentNotFound",
                                                               "message": f"no, and {AZURE_KEY}"}})
        sess = json.loads(r.content)["session"]
        return httpx.Response(200, json={"value": SECRET, "expires_at": T0 + 120,
                                         "session": {**sess, "id": "sess_abc", "object": "realtime.session"}})

    def body(self, i: int = -1) -> dict:
        return json.loads(self.calls[i].content)


class World:
    """The ports: records, cards, posted usage, a lock, and a plugs server that lists and runs tools."""

    def __init__(self, monkeypatch):
        self.az, self.now = Azure(), [T0]
        self.records: dict[str, dict] = {}
        self.cards: list[tuple[str, dict]] = []
        self.posted: list[tuple] = []
        self.locks: set[str] = set()
        self.ran: list[tuple] = []
        self.parked: dict | None = None
        self.tool_result: dict = {"content": [{"type": "text", "text": "2 open pull requests"}]}
        self.put_ok, self.lock_fails, self.reach_ok = True, False, True
        self.connections = [dict(c) for c in CONNECTIONS]
        monkeypatch.setattr(rp, "transport", httpx.MockTransport(self.az.handle))
        monkeypatch.setattr(rp, "clock", lambda: self.now[0])

        async def connections():
            return self.connections
        self.provider = rp.AzureRealtime(connections, deployment="gpt-realtime-2-1", transcribe="gpt-4o-transcribe")
        self.svc = rp.Service(self.provider, rp.Ports(
            plugs=self.plugs, put=self.put, get=self.get, card=self.card,
            prefix=lambda org, sid, created: f"{org}/0001_{sid}", reach=self.reach,
            usage=lambda org, metric, amount, **kw: self.posted.append((org, metric, amount, kw)),
            lock=self.lock, unlock=self.unlock, live=self.live))

    async def plugs(self, hid, sid, method, params):
        if method == "tools/list":
            return {"tools": MCP_TOOLS}, None
        self.ran.append((hid, sid, params))
        return self.tool_result, self.parked

    async def put(self, sid, props):
        if not self.put_ok:
            return False
        self.records.setdefault(sid, {}).update(props)
        return True

    async def get(self, sid):
        rec = self.records.get(sid)
        return dict(rec) if rec else None

    async def card(self, sid, rec):
        self.cards.append((sid, rp.card_of(sid, rec)))

    async def reach(self, p, v):
        return self.reach_ok

    async def lock(self, name, ttl):
        if self.lock_fails:
            raise RuntimeError("the claim store is away")
        if name in self.locks:
            return False
        self.locks.add(name)
        return True

    async def unlock(self, name):
        self.locks.discard(name)

    async def live(self):
        return [{**v, "id": k} for k, v in self.records.items() if v.get("rt_open") == "1"]

    def create(self, **body):
        return asyncio.run(self.svc.create(P, HID, HV, rp.SessionBody(**body)))

    def tool(self, sid, name="github__list_pull_requests", arguments="{}", call_id="call_1", p=P):
        return asyncio.run(self.svc.tool_call(p, sid, rp.ToolCallBody(call_id=call_id, name=name, arguments=arguments)))

    def end(self, sid, p=P):
        return asyncio.run(self.svc.end(p, sid))


@pytest.fixture
def w(monkeypatch):
    return World(monkeypatch)


@pytest.fixture
def plain_errors(monkeypatch):
    """The module on its own: a refusal is a plain HTTPException, whether or not the run loaded app.py."""
    monkeypatch.setattr(rp, "error", rp._plain_error)


def _refused(fn) -> HTTPException:
    with pytest.raises(HTTPException) as e:
        fn()
    return e.value


def test_calls_are_on_unless_the_instance_turns_them_off(monkeypatch, realtime_plane_put_back):
    monkeypatch.delenv("HR_REALTIME", raising=False)
    assert importlib.reload(rp).enabled() is True
    monkeypatch.setenv("HR_REALTIME", "1")
    assert importlib.reload(rp).enabled() is True
    monkeypatch.setenv("HR_REALTIME", "0")
    assert importlib.reload(rp).enabled() is False


def test_a_call_is_minted_with_the_harness_prompt_its_tools_server_vad_and_transcription(w, capsys):
    out = w.create()
    req = w.az.calls[0]
    assert str(req.url) == "https://voice-res.openai.azure.com/openai/v1/realtime/client_secrets"
    assert req.headers["api-key"] == AZURE_KEY and "authorization" not in req.headers
    body = w.az.body()
    assert body["expires_after"] == {"anchor": "created_at", "seconds": 120}
    s = body["session"]
    assert s["type"] == "realtime" and s["model"] == "gpt-realtime-2-1"        # the deployment, not the model id
    assert s["instructions"] == f"{PROMPT}\n\n{rp.CALL_NOTE}\n\n{NOW_T0}"
    assert s["output_modalities"] == ["audio"]
    assert s["audio"]["input"]["turn_detection"] == {"type": "server_vad", "create_response": True,
                                                     "interrupt_response": True}
    assert s["audio"]["input"]["transcription"] == {"model": "gpt-4o-transcribe"}
    assert s["audio"]["output"] == {"voice": "marin"}
    assert [t["name"] for t in s["tools"]] == ["github__list_pull_requests", "github__merge_pull_request"]
    assert "$schema" not in s["tools"][0]["parameters"] and s["tools"][1]["parameters"]["type"] == "object"
    assert s["tool_choice"] == "auto"
    # what the caller is answered: the secret once, where to offer its SDP, and what the call carries
    sid = out["session_id"]
    assert sid.startswith("hrrt_") and out["client_secret"] == SECRET
    assert out["webrtc_url"] == "https://voice-res.openai.azure.com/openai/v1/realtime/calls"
    assert out["deployment"] == "gpt-realtime-2-1" and out["voice"] == "marin" and out["max_minutes"] == 10
    assert out["tools"] == ["github__list_pull_requests", "github__merge_pull_request"] and out["client_tools"] == []
    assert out["expires_at"].endswith("Z")
    # the record: a session of the harness, live, with its deadline; neither the key nor the secret
    rec = w.records[sid]
    assert rec["kind"] == "realtime" and rec["status"] == "live" and rec["rt_open"] == "1"
    assert rec["harness_id"] == HID and rec["tenant"] == ORG and rec["billing_org"] == ORG
    assert rec["person"] == "founder@acme.test" and rec["source"] == "person"
    assert float(rec["rt_deadline"]) == T0 + 600
    everything = json.dumps([w.records, w.cards, out]) + capsys.readouterr().out
    assert AZURE_KEY not in everything
    assert SECRET not in json.dumps([w.records, w.cards]) + capsys.readouterr().out
    assert w.cards[-1][1]["status"] == "live" and w.cards[-1][1]["title"] == "Voice call"


def test_defaults_and_bounds(w):
    assert w.create(voice="Cedar", max_minutes=999)["max_minutes"] == rp.MAX_MINUTES
    assert w.az.body()["session"]["audio"]["output"]["voice"] == "cedar"
    for body, param in (({"voice": "robot"}, "voice"), ({"max_minutes": 0}, "max_minutes"),
                        ({"max_cost_usd": 0}, "max_cost_usd")):
        n = len(w.az.calls)
        assert _refused(lambda: w.create(**body)).status_code == 422, param
        assert len(w.az.calls) == n                       # refused before anything was minted


def test_a_refused_mint_starts_nothing_and_meters_nothing(w):
    w.az.status = 404
    e = _refused(w.create)
    assert e.status_code == 503 and "HTTP 404, DeploymentNotFound" in str(e.detail)
    assert AZURE_KEY not in str(e.detail)                 # Azure's code, never its body
    (rec,) = w.records.values()
    assert rec["status"] == "failed" and rec["rt_open"] == "0"
    w.az.status = 429
    assert _refused(w.create).status_code == 502          # worth trying again
    assert w.posted == [] and asyncio.run(w.svc.sweep()) == 0


def test_a_call_nothing_would_meter_is_not_minted(w):
    w.put_ok = False
    assert _refused(w.create).status_code == 503
    assert w.az.calls == []


def _failing_put(w, which):
    """The world's put, answering False on the writes numbered in `which` (1 is the first)."""
    n, put = [0], w.svc.ports.put

    async def flaky(sid, props):
        n[0] += 1
        return False if n[0] in which else await put(sid, props)
    w.svc.ports.put = flaky


def test_a_call_whose_record_cannot_be_marked_live_is_not_started_and_its_secret_is_not_handed_out(w):
    _failing_put(w, {2})                                  # the record, then the write that marks the call live
    e = _refused(lambda: w.create(max_minutes=5))
    assert e.status_code == 503 and SECRET not in str(e.detail)
    (sid, rec), = w.records.items()
    assert rec["status"] == "failed" and rec["rt_open"] == "0" and rec["rt_end_reason"] == "not started"
    w.now[0] = T0 + 600
    assert asyncio.run(w.svc.sweep()) == 0 and w.posted == []
    # and when the closing write fails too, the sweep closes the mint once its time is up, billing nothing
    _failing_put(w, {2, 3})
    with pytest.raises(HTTPException):
        asyncio.run(w.svc.create(P, HID, HV, rp.SessionBody(max_minutes=1)))
    (sid2,) = [k for k in w.records if k != sid]
    assert w.records[sid2]["status"] == "minting" and w.records[sid2]["rt_open"] == "1"
    w.svc.ports.put = w.put
    w.now[0] += 61
    asyncio.run(w.svc.sweep())
    assert w.records[sid2]["status"] == "failed" and w.records[sid2]["rt_open"] == "0" and w.posted == []


def _hung_up_at_the_mint(w):
    """The provider names the call only after its caller hung up. The list it returns gets each end it is told of."""
    real, ends = w.svc.provider.mint, []

    async def mint(spec):
        assert await w.svc.hang_up_placing(spec.session_id)
        return await real(spec)

    async def end(ref):
        ends.append(ref)
    w.svc.provider.mint, w.svc.provider.end = mint, end
    return ends


def test_a_hung_up_calls_end_that_cannot_be_written_is_left_to_the_sweep(w):
    ends, put = _hung_up_at_the_mint(w), w.svc.ports.put

    async def no_end(sid, props):
        return False if props.get("rt_end_reason") == "hung up while placing" else await put(sid, props)
    w.svc.ports.put = no_end
    e = _refused(w.create)
    (sid,) = w.records
    assert e.status_code == 409 and SECRET not in str(e.detail) and len(ends) == 1 and w.posted == []
    assert f"realtime-end::{sid}" not in w.locks                        # the sweep can still end it


def test_a_hung_up_call_another_closer_is_ending_is_told_to_end_once(w):
    ends, put = _hung_up_at_the_mint(w), w.svc.ports.put

    async def taken(sid, props):
        if props.get("status") == "live":
            w.locks.add(f"realtime-end::{sid}")
        return await put(sid, props)
    w.svc.ports.put = taken
    assert _refused(w.create).status_code == 409 and ends == []


def test_a_hang_up_that_cannot_be_kept_is_refused_never_answered_as_done(w):
    sid = w.create()["session_id"]
    w.records[sid]["status"] = "minting"
    w.lock_fails = True
    assert _refused(lambda: w.end(sid)).status_code == 503


def test_an_end_whose_record_cannot_be_written_posts_nothing_and_can_be_asked_again(w):
    sid = w.create()["session_id"]
    w.now[0] = T0 + 60
    w.put_ok = False
    e = _refused(lambda: w.end(sid))
    assert e.status_code == 503
    assert w.posted == [] and w.records[sid]["status"] == "live" and w.records[sid]["rt_open"] == "1"
    assert f"realtime-end::{sid}" not in w.locks          # the claim is let go: the next asker ends it
    w.put_ok = True
    assert w.end(sid) == {"minutes": 1.0, "spend_usd": 0.1}
    assert len(w.posted) == 1 and w.records[sid]["status"] == "done"


def test_no_azure_connection_means_not_set_up(w, plain_errors):
    w.connections = [w.connections[0]]
    e = _refused(w.create)
    assert e.status_code == 503 and str(e.detail) == rp.NOT_SET_UP
    assert w.az.calls == []


def test_the_picker_takes_either_azure_label_with_a_key_on_an_azure_host():
    def conn(**kw):
        cfg = {"base_url": "https://r.openai.azure.com", "api_key": "k", **kw.pop("config", {})}
        return {"name": "a", "provider": "azure-foundry", "config": cfg, **kw}
    assert rp.pick_integration([conn()])
    assert rp.pick_integration([conn(provider="azure")])
    assert rp.pick_integration([conn(config={"base_url": "https://r.services.ai.azure.com/x"})])
    assert not rp.pick_integration([conn(provider="openai")])
    assert not rp.pick_integration([conn(enabled=False)])
    assert not rp.pick_integration([conn(config={"api_key": ""})])
    assert not rp.pick_integration([conn(config={"base_url": "http://r.openai.azure.com"})])        # not https
    assert not rp.pick_integration([conn(config={"base_url": "https://openai.azure.com.evil.test"})])
    assert not rp.pick_integration([conn(config={"base_url": "https://.openai.azure.com"})])
    assert rp.pick_integration([conn(), conn(name="b")], "b")["name"] == "b"
    assert not rp.pick_integration([conn()], "b")


ENTRA = {"base_url": "https://voice-res.openai.azure.com/openai/v1", "auth": "entra",
         "tenant_id": "t-1", "client_id": "c-1", "client_secret": "SENTINEL-entra-secret-never-leaves"}


def _entra(w, sign_in):
    w.connections = [{"name": "Azure OpenAI", "provider": "azure-foundry", "config": dict(ENTRA)}]
    w.provider._sign_in = sign_in


def test_a_connection_that_signs_in_with_entra_mints_with_its_token_as_a_bearer(w, capsys):
    asked = []

    async def sign_in(conn):
        asked.append(conn)
        return "entra-token-1"
    _entra(w, sign_in)
    out = w.create()
    req = w.az.calls[0]
    assert req.headers["authorization"] == "Bearer entra-token-1" and "api-key" not in req.headers
    # the sign-in is handed the connection as the gateway's own sign-in reads it
    assert asked == [{**ENTRA, "provider": "azure-foundry"}]
    seen = req.content.decode() + json.dumps(out) + json.dumps(w.records) + "".join(capsys.readouterr())
    assert ENTRA["client_secret"] not in seen and "entra-token-1" not in seen


def test_a_key_left_on_an_entra_connection_is_not_sent(w):
    async def sign_in(conn):
        return "entra-token-2"
    _entra(w, sign_in)
    w.connections[0]["config"]["api_key"] = AZURE_KEY
    w.create()
    req = w.az.calls[0]
    assert req.headers["authorization"] == "Bearer entra-token-2" and "api-key" not in req.headers


def test_a_sign_in_entra_refuses_stops_the_call_before_azure_is_asked(w):
    async def refused(conn):
        raise HTTPException(401, "Microsoft Entra refused this connection's sign-in: AADSTS7000215")

    async def unreachable(conn):
        raise HTTPException(502, "Microsoft Entra could not be reached for this connection's sign-in: ConnectError")
    _entra(w, refused)
    e = _refused(w.create)
    assert e.status_code == 503 and "AADSTS7000215" in str(e.detail)
    _entra(w, unreachable)
    assert _refused(w.create).status_code == 502
    assert w.az.calls == []


def test_an_entra_connection_with_nobody_to_sign_it_in_is_not_set_up(w, plain_errors):
    _entra(w, None)
    e = _refused(w.create)
    assert e.status_code == 503 and str(e.detail) == rp.NOT_SET_UP
    assert w.az.calls == []


def test_the_picker_takes_an_entra_connection_only_with_all_three_of_its_fields():
    def conn(**drop):
        return {"name": "a", "provider": "azure", "config": {k: v for k, v in ENTRA.items() if k not in drop}}
    assert rp.pick_integration([conn()])
    for field in ("tenant_id", "client_id", "client_secret"):
        assert not rp.pick_integration([conn(**{field: 1})])
    # a key left on a connection that says it signs in with Entra is not used in its place
    keyed = conn(client_secret=1)
    keyed["config"]["api_key"] = "k"
    assert not rp.pick_integration([keyed])


def test_the_deployment_is_the_connections_own_row_then_the_setting_then_the_models_name(w):
    def asked_for():
        w.az.calls.clear()
        out = w.create()
        assert out["deployment"] == w.az.body()["session"]["model"]
        return out["deployment"]
    azure = w.connections[1]
    assert asked_for() == "gpt-realtime-2-1"                      # the setting
    azure["models"] = [{"canonical": "gpt-4o", "provider_id": "other"},
                       {"canonical": rp.MODEL, "provider_id": "voice-prod"}]
    assert asked_for() == "voice-prod"                            # the row, over the setting
    azure["models"] = [{"canonical": rp.MODEL, "provider_id": " "}]
    assert asked_for() == "gpt-realtime-2-1"                      # a row with no id says nothing
    del azure["models"]
    w.provider.deployment = ""
    assert asked_for() == rp.MODEL == "gpt-realtime-2.1"          # neither: the model's own name


def test_a_tool_call_runs_through_the_plugs_server_as_the_harness(w):
    sid = w.create()["session_id"]
    assert w.tool(sid, arguments='{"state": "open"}') == {"status": "done", "output": "2 open pull requests"}
    assert w.ran == [(HID, sid, {"name": "github__list_pull_requests", "arguments": {"state": "open"}})]


def test_a_tool_that_waits_for_a_person_is_held_and_names_its_request(w):
    sid = w.create()["session_id"]
    w.parked, w.tool_result = {"run": "run.0001"}, {"content": [{"type": "text", "text": "It waits."}]}
    assert w.tool(sid, "github__merge_pull_request") == {"status": "held", "approval_id": "run.0001",
                                                         "says": "It waits."}


def test_a_retried_call_id_is_answered_not_run_again(w):
    sid = w.create()["session_id"]
    first = w.tool(sid, call_id="call_7")
    assert w.tool(sid, call_id="call_7") == first and len(w.ran) == 1
    w.tool(sid, call_id="call_8")
    assert len(w.ran) == 2


def test_refusals(w):
    sid = w.create()["session_id"]
    assert w.tool(sid, "shell__run")["status"] == "refused"                    # not one of the call's tools
    assert w.tool(sid, arguments="[1]") == {"status": "refused", "detail": "The arguments are not a JSON object."}
    w.tool_result = {"isError": True, "content": [{"type": "text", "text": "GitHub said no."}]}
    assert w.tool(sid, call_id="c2") == {"status": "refused", "detail": "GitHub said no."}
    assert _refused(lambda: w.tool("hrrt_" + "0" * 32)).status_code == 404
    assert _refused(lambda: w.tool("sess_other")).status_code == 404


def test_a_session_is_only_its_organizations_and_its_callers_reach(w):
    sid = w.create()["session_id"]
    assert _refused(lambda: w.tool(sid, p={**P, "org": "another"})).status_code == 404
    assert _refused(lambda: w.end(sid, p={**P, "org": "another"})).status_code == 404
    w.reach_ok = False
    assert _refused(lambda: w.tool(sid)).status_code == 404
    assert w.ran == [] and w.posted == []


def test_end_meters_the_minutes_once_on_the_record_and_the_ledger(w):
    sid = w.create()["session_id"]
    w.now[0] = T0 + 150
    assert w.end(sid) == {"minutes": 2.5, "spend_usd": 0.25}
    rec = w.records[sid]
    assert rec["status"] == "done" and rec["rt_open"] == "0" and rec["rt_end_reason"] == "ended"
    assert float(rec["spend_usd"]) == 0.25
    (org, metric, amount, kw), = w.posted
    assert (org, metric, amount) == (ORG, "media.usd", 0.25)
    assert kw["task_id"] == sid and kw["harness_id"] == HID and kw["workspace"] == "ws1"
    assert w.cards[-1][1]["status"] == "done" and w.cards[-1][1]["spend_usd"] == 0.25
    w.now[0] = T0 + 900
    assert w.end(sid) == {"minutes": 2.5, "spend_usd": 0.25} and len(w.posted) == 1     # asked again: the same figures
    assert w.tool(sid) == {"status": "refused", "detail": rp.ENDED_DETAIL}


def test_max_cost_is_where_a_direct_call_stops_not_a_discount_on_its_bill(w):
    # $0.05 at $0.10 a minute is half a minute: the call's deadline, where its tools and its meter stop
    sid = w.create(max_cost_usd=0.05, max_minutes=30)["session_id"]
    assert float(w.records[sid]["rt_deadline"]) == T0 + 30
    w.now[0] = T0 + 20
    assert w.tool(sid)["status"] == "done"                # inside the limit
    w.now[0] = T0 + 31
    assert w.tool(sid, call_id="call_2") == {"status": "refused", "detail": rp.ENDED_DETAIL}
    assert len(w.ran) == 1
    rec = w.records[sid]
    assert rec["status"] == "done" and rec["rt_end_reason"] == "max_cost_usd"
    assert float(rec["rt_minutes"]) == 0.5 and w.posted[0][2] == 0.05
    # without a cap, or with one past max_minutes, the deadline is max_minutes
    assert float(w.records[w.create(max_minutes=3)["session_id"]]["rt_deadline"]) == T0 + 31 + 180
    assert float(w.records[w.create(max_minutes=3, max_cost_usd=50)["session_id"]]["rt_deadline"]) == T0 + 31 + 180


def test_a_direct_call_nobody_ended_is_metered_to_its_cost_limit_by_the_sweep(w):
    sid = w.create(max_cost_usd=0.2, max_minutes=30)["session_id"]
    w.now[0] = T0 + 119
    assert asyncio.run(w.svc.sweep()) == 0
    w.now[0] = T0 + 3600
    assert asyncio.run(w.svc.sweep()) == 1
    rec = w.records[sid]
    assert rec["rt_end_reason"] == "max_cost_usd" and float(rec["rt_minutes"]) == 2.0 and w.posted[0][2] == 0.2


def test_a_call_nobody_ends_ends_at_max_minutes(w):
    sid = w.create(max_minutes=2)["session_id"]
    w.now[0] = T0 + 60
    assert asyncio.run(w.svc.sweep()) == 0                # still inside its time
    w.now[0] = T0 + 3600
    assert asyncio.run(w.svc.sweep()) == 1
    rec = w.records[sid]
    assert rec["rt_end_reason"] == "max_minutes" and float(rec["rt_minutes"]) == 2.0
    assert w.posted[0][2] == 0.2                          # the most it could have run, not the hour
    assert asyncio.run(w.svc.sweep()) == 0 and len(w.posted) == 1


def test_a_tool_call_past_max_minutes_ends_the_call(w):
    sid = w.create(max_minutes=1)["session_id"]
    w.now[0] = T0 + 61
    assert w.tool(sid) == {"status": "refused", "detail": rp.ENDED_DETAIL}
    assert w.ran == [] and w.records[sid]["status"] == "done" and w.posted[0][2] == 0.1


def test_the_meter_and_the_limit():
    assert rp.meter(0, 90, 10, 0.10) == (1.5, 0.15)
    assert rp.meter(0, 9000, 10, 0.10) == (10.0, 1.0)
    assert rp.meter(100, 50, 10, 0.10) == (0.0, 0.0)
    assert rp.limit_minutes(10, 0.10, None) == 10
    assert rp.limit_minutes(10, 0.10, 0.5) == pytest.approx(5.0)       # the cap is reached at five minutes
    assert rp.limit_minutes(10, 0.10, 5.0) == 10                       # a cap past max_minutes changes nothing
    assert rp.meter(0, 600, rp.limit_minutes(10, 0.10, 0.5), 0.10) == (5.0, 0.5)


def test_a_provider_that_knows_what_a_call_used_is_billed_by_that(w, monkeypatch):
    ended = []

    async def usage(ref):
        return rp.Usage(usd=0.4321, detail={"tokens": 1})

    async def end(ref):
        ended.append(ref)
    monkeypatch.setattr(w.provider, "usage", usage)
    monkeypatch.setattr(w.provider, "end", end)
    sid = w.create(max_cost_usd=0.3)["session_id"]
    w.now[0] = T0 + 60
    assert w.end(sid)["spend_usd"] == 0.4321              # the provider's figure, never cut down to the call's cap
    assert ended == [{"provider": "azure", "session": "sess_abc"}]


def test_a_call_whose_session_is_deleted_while_open_is_still_metered(w):
    sid = w.create()["session_id"]
    w.now[0] = T0 + 120
    v = {**w.records[sid], "status": "deleted"}
    assert asyncio.run(w.svc.settle(sid, v, "deleted")) == {"minutes": 2.0, "spend_usd": 0.2}
    rec = w.records[sid]
    assert rec["rt_open"] == "0" and rec["rt_end_reason"] == "deleted" and rec["status"] == "live"   # status is the deleter's to write
    assert asyncio.run(w.svc.settle(sid, w.records[sid], "deleted")) is None
    assert len(w.posted) == 1


def test_a_claim_store_that_does_not_answer_ends_nothing_and_bills_nothing(w):
    sid = w.create()["session_id"]
    w.now[0] = T0 + 60
    w.lock_fails = True
    assert _refused(lambda: w.end(sid)).status_code == 503
    assert w.records[sid]["status"] == "live" and w.posted == []
    w.lock_fails = False
    assert w.end(sid) == {"minutes": 1.0, "spend_usd": 0.1}


def test_a_call_another_replica_is_ending_is_not_metered_here(w):
    sid = w.create()["session_id"]
    w.now[0] = T0 + 60
    w.locks.add(f"realtime-end::{sid}")                   # another replica holds the claim
    assert _refused(lambda: w.end(sid)).status_code == 409
    assert w.posted == [] and w.records[sid]["status"] == "live"
    # it finished: this replica's stale read of a live call answers with the figures that one wrote
    stale = {**w.records[sid], "id": sid}
    w.records[sid].update({"status": "done", "rt_minutes": "1.0", "spend_usd": "0.1"})
    assert asyncio.run(w.svc._finish(stale, "ended")) == {"minutes": 1.0, "spend_usd": 0.1}
    assert w.posted == []


def test_page_tools_join_the_call_at_the_mint_and_are_never_run_here(w):
    page = [{"name": "page_create_company", "description": "Create a company.",
             "parameters": {"properties": {"name": {"type": "string"}}}}]
    out = w.create(client_tools=page)
    assert out["client_tools"] == ["page_create_company"]
    names = [t["name"] for t in w.az.body()["session"]["tools"]]
    assert names == ["github__list_pull_requests", "github__merge_pull_request", "page_create_company"]
    assert w.tool(out["session_id"], "page_create_company")["status"] == "refused" and w.ran == []


def test_page_tools_are_checked(w):
    ok = {"name": "page_a", "parameters": {"type": "object"}}
    for bad in ([{"name": "create"}], [ok, ok], [{**ok, "type": "mcp"}], [{**ok, "parameters": {"type": "array"}}]):
        assert _refused(lambda: w.create(client_tools=bad)).status_code == 422
    assert w.az.calls == []


def test_page_tools_go_whole_in_any_number_and_past_the_providers_ceiling_are_refused_naming_it(w):
    """Any number of page tools, each schema and description whole; over the provider's own ceiling on a session's
    tools, the call is refused naming it and nothing is minted."""
    many = [{"name": f"page_{i}", "description": "d" * 3000, "parameters": {"type": "object", "description": "x" * 9000}}
            for i in range(12)]
    w.create(client_tools=many)
    sent = {t["name"]: t for t in w.az.body()["session"]["tools"]}
    assert sent["page_11"]["description"] == "d" * 3000 and sent["page_11"]["parameters"]["description"] == "x" * 9000
    calls = len(w.az.calls)
    e = _refused(lambda: w.create(client_tools=[{"name": f"page_{i}"} for i in range(rp.MAX_TOOLS + 1)]))
    assert e.status_code == 422 and str(rp.MAX_TOOLS) in str(e.detail) and "client_tools" in str(e.detail)
    assert len(w.az.calls) == calls


def test_a_call_whose_instructions_its_model_cannot_take_is_refused_naming_both_numbers(w, monkeypatch):
    """Over what the model takes of a session's instructions, the provider would drop them whole: the call is refused
    before anything is minted, naming the model's most and about how many were asked. One that fits goes whole."""
    rp.instructions_fit(rp.instructions(PROMPT, "user: hi\nassistant: hello"), rp.MODEL)
    long = rp.instructions(PROMPT, "user: " + " ".join(f"word{i}" for i in range(40_000)) + "\nassistant: ok")
    e = _refused(lambda: rp.instructions_fit(long, rp.MODEL))
    assert e.status_code == 422 and "16384" in str(e.detail).replace(",", "") and "tokens" in str(e.detail)
    rp.instructions_fit(long, "some-other-model")          # a model with no ceiling of ours named: not ours to refuse
    calls = len(w.az.calls)
    monkeypatch.setitem(HV, "system_prompt", PROMPT + " x" * 40_000)
    e = _refused(lambda: w.create())
    assert e.status_code == 422 and "16384" in str(e.detail).replace(",", "") and len(w.az.calls) == calls


def test_input_transcription_follows_its_setting(w):
    w.provider.transcribe = ""
    w.create()
    assert "transcription" not in w.az.body()["session"]["audio"]["input"]


def test_a_call_is_never_given_ask_user(w):
    """A typed turn on the realtime base can end on a question for the person (Tasks §3.2: `ask_user`, built into the
    runner's driver, runner/realtime_driver.py AskTool). A call is not given it: there is no turn to end and wait on,
    and on a call the model asks aloud. So a call offers the harness's own tools and the page's, and no ask_user."""
    out = w.create(client_tools=[{"name": "page_a", "parameters": {"type": "object"}}])
    s = w.az.body()["session"]
    assert [t["name"] for t in s["tools"]] == ["github__list_pull_requests", "github__merge_pull_request", "page_a"]
    assert "ask_user" not in out["tools"] and "ask_user" not in s["instructions"]


def _track_end(w, monkeypatch, *, fail=False):
    ended = []

    async def end(ref):
        ended.append(ref)
        if fail:
            raise RuntimeError("hang-up failed")

    monkeypatch.setattr(w.provider, "end", end)
    return ended


def test_a_call_settled_or_past_deadline_during_mint_is_never_left_live(w, monkeypatch):
    ended, real_mint = _track_end(w, monkeypatch), w.provider.mint
    # 1. Sweep settles "minting" -> failed/rt_open="0" while mint() is in flight
    async def settled_mid_mint(spec):
        w.now[0] = T0 + 1.0
        assert await w.svc.sweep() == 0
        return await real_mint(spec)

    monkeypatch.setattr(w.provider, "mint", settled_mid_mint)
    e = _refused(lambda: w.create(max_cost_usd=0.0001))
    assert e.status_code == 503 and "time limit passed" in str(e.detail) and SECRET not in str(e.detail)
    (sid1, rec1), = w.records.items()
    assert rec1["status"] == "failed" and rec1["rt_open"] == "0" and rec1["rt_end_reason"] == "not started"
    assert ended == [{"provider": "azure", "session": "sess_abc"}] and f"realtime-mint::{sid1}" not in w.locks

    # 2. Boundary clock() == deadline reached during mint() before any sweep ticks
    w.now[0] = T0
    async def boundary_mint(spec):
        w.now[0] = T0 + 60.0
        return await real_mint(spec)

    monkeypatch.setattr(w.provider, "mint", boundary_mint)
    e = _refused(lambda: w.create(max_minutes=1))
    assert e.status_code == 503 and "time limit passed" in str(e.detail) and len(ended) == 2
    (sid2,) = [k for k in w.records if k != sid1]
    assert w.records[sid2]["status"] == "failed" and w.records[sid2]["rt_open"] == "0"
    assert w.cards == [] and w.posted == [] and asyncio.run(w.svc.sweep()) == 0

    # 3. Deadline reached during pre-mint setup refuses before calling provider.mint
    w.now[0], calls_before = T0, len(w.az.calls)
    real_plugs = w.svc.ports.plugs
    async def slow_plugs(*a):
        w.now[0] = T0 + 60.0
        return await real_plugs(*a)

    w.svc.ports.plugs = slow_plugs
    e = _refused(lambda: w.create(max_minutes=1))
    assert e.status_code == 503 and "time limit passed" in str(e.detail) and len(w.az.calls) == calls_before
    (sid3,) = [k for k in w.records if k not in (sid1, sid2)]
    assert w.records[sid3]["status"] == "failed" and w.records[sid3]["rt_open"] == "0"


def test_a_call_deleted_before_or_during_mint_keeps_its_deleted_status(w, monkeypatch):
    ended, real_mint = _track_end(w, monkeypatch), w.provider.mint
    async def deleted_mid_mint(spec):
        w.records[spec.session_id].update({"status": "deleted", "rt_open": "0"})
        return await real_mint(spec)

    monkeypatch.setattr(w.provider, "mint", deleted_mid_mint)
    assert _refused(lambda: w.create(max_minutes=5)).status_code == 503
    (sid1, rec1), = w.records.items()
    assert rec1["status"] == "deleted" and rec1["rt_open"] == "0" and len(ended) == 1 and w.cards == []

    async def deleted_pre_mint(hid, call_sid, method, params):
        w.records[call_sid].update({"status": "deleted"})
        raise RuntimeError("plugs down")

    w.svc.ports.plugs = deleted_pre_mint
    with pytest.raises(RuntimeError, match="plugs down"):
        w.create(max_minutes=5)
    (sid2,) = [k for k in w.records if k != sid1]
    assert w.records[sid2]["status"] == "deleted"


def test_stale_minting_settle_handles_live_deleted_done_and_failed_records(w):
    sid = w.create(max_minutes=5)["session_id"]
    stale = {**w.records[sid], "status": "minting", "rt_open": "1"}
    assert asyncio.run(w.svc.settle(sid, stale, "minting")) is None
    assert w.records[sid]["status"] == "live" and w.records[sid]["rt_open"] == "1" and w.posted == []
    w.now[0] = T0 + 60.0
    assert asyncio.run(w.svc.settle(sid, stale, "deleted")) == {"minutes": 1.0, "spend_usd": 0.1}
    assert w.records[sid]["rt_open"] == "0" and w.records[sid]["rt_end_reason"] == "deleted" and len(w.posted) == 1
    # Never-started deleted, done, and failed records with rt_open="1" are never billed
    base = {"kind": rp.KIND, "rt_open": "1", "created_at": str(T0), "rt_deadline": str(T0 + 300), "rt_max_minutes": "5"}
    for suffix, cur_status, want_open in (("a", "deleted", "0"), ("b", rp.ENDED, "1"), ("c", "failed", "0")):
        k = "hrrt_" + suffix * 32
        w.records[k] = {**base, "status": cur_status}
        w.now[0] = T0 + 600.0
        assert asyncio.run(w.svc.settle(k, {**w.records[k], "status": "minting"}, "minting")) is None
        assert w.records[k]["status"] == cur_status and w.records[k]["rt_open"] == want_open
    assert len(w.posted) == 1


def test_mint_claim_contention_store_errors_and_cancellation(w, monkeypatch):
    ended, real_mint = _track_end(w, monkeypatch, fail=True), w.provider.mint
    # 1. Held mint claim blocks commit (503) and settle (409, swallowed by sweep)
    held = []
    async def held_mint(spec):
        held.append(spec.session_id)
        w.locks.add(f"realtime-mint::{spec.session_id}")
        return await real_mint(spec)

    monkeypatch.setattr(w.provider, "mint", held_mint)
    assert _refused(lambda: w.create(max_minutes=5)).status_code == 503 and len(ended) == 1
    sid_held = held[0]
    w.now[0] = T0 + 600.0
    assert _refused(lambda: asyncio.run(w.svc.settle(sid_held, w.records[sid_held], "minting"))).status_code == 409
    assert asyncio.run(w.svc.sweep()) == 0
    w.locks.discard(f"realtime-mint::{sid_held}")
    assert asyncio.run(w.svc.sweep()) == 0 and w.records[sid_held]["status"] == "failed"

    # 2. Claim store down ends minted session; orphan status="minting"/rt_open="0" is closed; ports.get error -> 503
    w.now[0] = T0
    async def store_down(spec):
        out = await real_mint(spec)
        w.lock_fails = True
        return out

    monkeypatch.setattr(w.provider, "mint", store_down)
    assert _refused(lambda: w.create(max_minutes=1)).status_code == 503 and len(ended) == 2
    w.lock_fails = False

    async def orphan_mint(spec):
        w.records[spec.session_id]["rt_open"] = "0"
        return await real_mint(spec)

    monkeypatch.setattr(w.provider, "mint", orphan_mint)
    seen = set(w.records)
    assert _refused(lambda: w.create(max_minutes=5)).status_code == 503 and len(ended) == 3
    (sid_orph,) = [k for k in w.records if k not in seen]
    assert w.records[sid_orph]["status"] == "failed" and f"realtime-mint::{sid_orph}" not in w.locks

    monkeypatch.setattr(w.provider, "mint", real_mint)
    real_get, real_put = w.svc.ports.get, w.svc.ports.put
    async def broken_get(sid):
        raise RuntimeError("store read failed")

    w.svc.ports.get = broken_get
    seen = set(w.records)
    assert _refused(lambda: w.create(max_minutes=5)).status_code == 503 and len(ended) == 4
    (sid_get,) = [k for k in w.records if k not in seen]
    assert f"realtime-mint::{sid_get}" not in w.locks
    w.svc.ports.get = real_get

    # 3. RuntimeError / CancelledError on put(live) ends minted session once and unlocks claim
    for exc_type in (RuntimeError, asyncio.CancelledError):
        seen, puts, before = set(w.records), [0], len(ended)
        async def raising_put(sid, props, _exc=exc_type, _puts=puts):
            _puts[0] += 1
            if _puts[0] == 2:
                raise _exc("boom")
            return await real_put(sid, props)

        w.svc.ports.put = raising_put
        with pytest.raises(exc_type):
            w.create(max_minutes=5)
        (sid_new,) = [k for k in w.records if k not in seen]
        assert len(ended) == before + 1 and f"realtime-mint::{sid_new}" not in w.locks
        w.svc.ports.put = real_put


@pytest.mark.parametrize("landed", ["before the break", "after the break"])
def test_a_call_whose_request_breaks_off_while_it_is_marked_live_is_closed_and_never_billed(w, monkeypatch, landed):
    ended, real_put = _track_end(w, monkeypatch), w.svc.ports.put
    order = []

    async def run():
        reached, go = asyncio.Event(), asyncio.Event()

        async def put(sid, props):
            if props.get("status") != rp.LIVE:
                return await real_put(sid, props)
            if landed == "before the break":
                await real_put(sid, props)
            reached.set()
            await go.wait()
            if landed == "after the break":
                await real_put(sid, props)
            order.append("written")
            return True

        w.svc.ports.put = put
        task = asyncio.create_task(w.svc.create(P, HID, HV, rp.SessionBody(max_minutes=5)))
        await reached.wait()
        task.cancel()
        for _ in range(5):
            await asyncio.sleep(0)
        go.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    w.svc.ports.put = real_put
    (sid, rec), = w.records.items()
    assert order == ["written"] and len(ended) == 1
    assert (rec["status"], rec["rt_open"], rec["rt_billed_by"]) == ("failed", "0", "none")
    assert f"realtime-mint::{sid}" not in w.locks
    w.now[0] = T0 + 600.0
    assert asyncio.run(w.svc.sweep()) == 0 and w.posted == []


def test_a_broken_off_start_waits_only_so_long_for_its_write(w, monkeypatch):
    assert rp.MINT_WRITE_S < rp.MINT_CLAIM_S
    monkeypatch.setattr(rp, "MINT_WRITE_S", 0.02)
    ended, real_put = _track_end(w, monkeypatch), w.svc.ports.put

    async def run():
        reached, never = asyncio.Event(), asyncio.Event()

        async def put(sid, props):
            if props.get("status") == rp.LIVE:
                reached.set()
                await never.wait()
            return await real_put(sid, props)

        w.svc.ports.put = put
        task = asyncio.create_task(w.svc.create(P, HID, HV, rp.SessionBody(max_minutes=5)))
        await reached.wait()
        task.cancel()
        done, _ = await asyncio.wait([task], timeout=5)
        assert done and task.cancelled()

    asyncio.run(run())
    (sid, rec), = w.records.items()
    assert len(ended) == 1 and (rec["status"], rec["rt_open"], rec["rt_billed_by"]) == ("failed", "0", "none")
    assert f"realtime-mint::{sid}" not in w.locks
