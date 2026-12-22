"""Gemini Live on Google Cloud (Vertex AI), for an instance whose calls must be processed in one place (the location `eu`:
inside the European Union). Every connection of such a call is this gateway's relay, signed in as the instance's own
Google Cloud account; a Google AI Studio key beside it is never used instead."""
from __future__ import annotations

import json
import os
import pathlib
import sys

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402
import realtime_plane as rp  # noqa: E402
import test_realtime_routes as routes  # noqa: E402
from test_gpt_live import Upstream, _denied, _logged, _recv, client, run  # noqa: E402,F401
from test_realtime_routes import ORG, _Req, w  # noqa: E402,F401

MODEL = "gemini-3.8-live"
NAME = "projects/my-project/locations/eu/publishers/google/models/gemini-3.8-live"
TOKEN = "SENTINEL-google-cloud-token"
GOOGLE_KEY = "SENTINEL-ai-studio-key"
HID = "chrn_gem"
CALL, OTHER = rp.SID_PREFIX + "a" * 32, rp.SID_PREFIX + "b" * 32
SETUP = {"setup": {"model": NAME, "generationConfig": {"responseModalities": ["AUDIO"]},
                   "tools": [{"functionDeclarations": [{"name": "weather"}]}]}}


@pytest.fixture
def vw(w, monkeypatch):
    monkeypatch.setattr(rp, "VERTEX_PROJECT", "my-project")
    monkeypatch.setattr(rp, "VERTEX_LOCATION", "eu")
    # a Google AI Studio key is there too: it must never carry one of these calls
    w.connections.append({"name": "AI Studio", "provider": "google", "config": {"api_key": GOOGLE_KEY}})
    w.graph[HID] = {**routes._harness(HID), "default_model": MODEL}
    monkeypatch.setattr(gw.REALTIME, "provider", rp.HarnessRealtime(
        gw._REALTIME_AZURE, key=lambda: routes.OPERATOR_KEY, base=routes.RTH, public=routes.PUBLIC,
        upstream=lambda sid: gw._realtime_upstream_of(sid), gemini=gw._REALTIME_GEMINI,
        live=lambda call, until: gw._realtime_live_of(call, until)))
    monkeypatch.setattr(gw, "_LIVE_WATCH_S", 0.05)
    monkeypatch.setattr(gw, "_vertex_token", lambda: TOKEN)
    return w


@pytest.fixture
def up(vw, monkeypatch):
    u, real = Upstream(), gw._vertex_socket

    async def here(model):
        url, headers = await real(model)
        assert url == "wss://aiplatform.eu.rep.googleapis.com" + rp.VERTEX_PATH      # where it would have gone
        return f"ws://127.0.0.1:{u.port}{rp.VERTEX_PATH}", headers
    monkeypatch.setattr(gw, "_vertex_socket", here)
    yield u
    u.server.shutdown()


def _connection(vw) -> tuple[dict, dict]:
    out = vw.create(HID)
    return out, run(gw.realtime_upstream(_Req({"authorization": f"Bearer {vw.rth.body()['upstream']['token']}"})))


def test_a_connection_of_the_call_is_the_relay_with_a_token_for_it_and_the_model_in_the_eu(vw):
    out, got = _connection(vw)
    assert got == {"provider": "gemini-vertex", "url": "wss://gateway.example/v1/realtime/live", "token": got["token"],
                   "model": NAME}
    assert gw._verify_live_token(got["token"])["call"] == out["call_id"]
    assert TOKEN not in json.dumps(got) and GOOGLE_KEY not in json.dumps(got)


def test_the_relay_signs_in_as_the_instance_and_passes_the_call_both_ways(client, up, vw, capsys):
    _, got = _connection(vw)
    audio = json.dumps({"realtimeInput": {"audio": {"data": "AAAA", "mimeType": "audio/pcm;rate=24000"}}})
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {got['token']}"}) as ws:
        ws.send_text(json.dumps(SETUP))
        for _ in range(8):
            _recv(ws)
            if up.frames:
                break
        ws.send_text(audio)
        for _ in range(8):
            if _recv(ws).get("text") == audio:
                break
        else:
            pytest.fail("the audio never came back")
    assert [json.loads(f) for f in up.frames] == [SETUP, json.loads(audio)]
    assert up.headers[0]["authorization"] == f"Bearer {TOKEN}" and "x-goog-api-key" not in up.headers[0]
    said = _logged(capsys, "[live] closed")
    assert TOKEN not in said and got["token"] not in said and "my-project" not in said


@pytest.mark.parametrize("frame, first", [
    ({"setup": {"model": NAME.replace("my-project", "other")}}, True),
    ({"setup": {"model": NAME.replace("locations/eu", "locations/us")}}, True),
    ({"setup": {"model": NAME.replace("3.8-live", "3.8-pro")}}, True),
    ({"setup": {"generationConfig": {}}}, True),
    ({"setup": {"model": NAME, "tools": [{"googleSearch": {}}]}}, True),
    ({"setup": {"model": NAME, "tools": [{"functionDeclarations": [], "retrieval": {}}]}}, True),
    ({"setup": {"model": NAME, "tools": {"google_search": {}}}}, True),
    ({"setup": {"model": NAME, "cachedContent": "projects/x"}}, True),
    ({"setup": {"model": NAME}, "clientContent": {}}, True),
    ({"clientContent": {}}, True),
    (SETUP, False), ({"clientContent": {}, "setup": {}}, False), ({"somethingNew": 1}, False)])
def test_a_frame_that_would_move_the_session_or_use_the_account_is_refused(frame, first):
    assert gw._gemini_frame_refusal(json.dumps(frame), first, NAME, CALL)
    assert gw._gemini_frame_refusal(json.dumps(frame).encode(), first, NAME, CALL)


@pytest.mark.parametrize("raw", ['{"setup":{"model":"%s","model":"x"}}' % NAME, "not json", "[]", b"\xff\xfe", "[" * 100000])
def test_a_frame_that_is_not_one_plain_object_is_refused_first_or_later(raw):
    assert gw._gemini_frame_refusal(raw, True, NAME, CALL) and gw._gemini_frame_refusal(raw, False, NAME, CALL)


def test_what_a_call_sends_goes_on():
    assert gw._gemini_frame_refusal(json.dumps(SETUP), True, NAME, CALL) == ""
    for f in ({"clientContent": {"turns": []}}, {"client_content": {}}, {"realtime_input": {}}, {"toolResponse": {}}):
        assert gw._gemini_frame_refusal(json.dumps(f), False, NAME, CALL) == ""


@pytest.mark.parametrize("project, location", [("my-project", ""), ("", "eu"), ("my-project", "europe"),
                                               ("my-project", "global"), ("my/../project", "eu"), ("my-project", "eu.evil.example/")])
def test_half_a_setting_refuses_the_call_and_never_falls_back_to_the_other_google(vw, monkeypatch, project, location):
    monkeypatch.setattr(rp, "VERTEX_PROJECT", project)
    monkeypatch.setattr(rp, "VERTEX_LOCATION", location)
    assert rp.vertex_on() and run(gw._REALTIME_GEMINI.configured(MODEL)) is False
    with pytest.raises(HTTPException) as e:
        vw.create(HID)
    assert e.value.status_code in (422, 503)
    with pytest.raises(rp.ProviderError):
        run(gw._REALTIME_GEMINI.mint(rp.CallSpec("", [], "", 1, model=MODEL)))


def test_a_sign_in_that_fails_refuses_the_connection_and_opens_nothing(client, vw, monkeypatch, capsys):
    def broken():
        raise RuntimeError("SENTINEL-path-in-an-error")
    monkeypatch.setattr(gw, "_vertex_token", broken)
    _, got = _connection(vw)
    assert _denied(client, got["token"]).status_code == 503
    assert "SENTINEL" not in capsys.readouterr().out


def test_the_model_is_listed_as_available_by_the_setting_alone(vw, monkeypatch):
    def row():
        view = run(gw._harness_models_view({}, rp.KIND, run(gw._servable_models(ORG, rp.KIND))))
        return next(m for m in view["models"] if m["id"] == MODEL)
    vw.connections[:] = [c for c in vw.connections if c.get("provider") != "google"]
    assert row()["available"] is True
    monkeypatch.setattr(rp, "VERTEX_LOCATION", "nowhere!")
    assert row()["available"] is False


def test_with_neither_name_set_gemini_live_is_the_gemini_apis_as_before(vw, monkeypatch):
    monkeypatch.setattr(rp, "VERTEX_PROJECT", "")
    monkeypatch.setattr(rp, "VERTEX_LOCATION", "")
    assert not rp.vertex_on() and not rp.relayed_live(MODEL) and rp.relayed_live("gpt-live-1.2")


def _resuming(handle) -> dict:
    return {"setup": {"model": NAME, "sessionResumption": {"handle": handle}}}


def test_a_call_resumes_its_own_session_and_no_other_calls():
    mine, theirs = gw._resume_signed(CALL, "google.handle-1"), gw._resume_signed(OTHER, "google.handle-2")
    assert gw._gemini_frame_refusal(json.dumps(_resuming(mine)), True, NAME, CALL) == ""
    assert json.loads(gw._gemini_setup_out(json.dumps(_resuming(mine)), CALL)) == _resuming("google.handle-1")
    sig, _, _ = mine.partition(".")
    for bad in (theirs, "google.handle-1", sig + ".google.handle-2", mine + "x", "hrrs_.", "hrrs_", 7, ["x"], {"a": 1}, "\u00e9"):
        for spelled in ("sessionResumption", "session_resumption"):
            frame = {"setup": {"model": NAME, spelled: {"handle": bad}}}
            assert gw._gemini_frame_refusal(json.dumps(frame), True, NAME, CALL), bad
    both = {"setup": {"model": NAME, "sessionResumption": {"handle": mine}, "session_resumption": {"handle": theirs}}}
    assert gw._gemini_frame_refusal(json.dumps(both), True, NAME, CALL)
    for none in ({}, {"handle": ""}, {"handle": None}, {"transparent": True}):
        assert gw._gemini_frame_refusal(json.dumps({"setup": {"model": NAME, "sessionResumption": none}}), True, NAME, CALL) == ""


@pytest.mark.parametrize("raw", [str, str.encode])
def test_a_handle_leaves_the_gateway_signed_for_its_call_and_every_other_frame_as_it_came(raw):
    for k, h in (("sessionResumptionUpdate", "newHandle"), ("session_resumption_update", "new_handle")):
        out = gw._gemini_from_google(raw(json.dumps({k: {h: "g-1", "resumable": True}})), CALL)
        assert isinstance(out, type(raw("")))
        u = json.loads(out)[k]
        assert u["resumable"] is True and u[h] != "g-1" and gw._resume_handle(CALL, u[h]) == "g-1"
        assert gw._resume_handle(OTHER, u[h]) == ""
    for same in ('{"serverContent":  {"turnComplete": true}}', '{"sessionResumptionUpdate": {"resumable": false}}',
                 'not json, resumption'):
        assert gw._gemini_from_google(raw(same), CALL) == raw(same)


def test_through_the_relay_a_calls_own_handle_reopens_its_session_and_anothers_does_not(client, up, vw):
    """The stand-in sends every frame after the first back as it came, so a frame of the voice service's returns as if
    Google had sent it: enough to see a handle signed on its way out and taken back on the next connection."""
    out, got = _connection(vw)
    call = out["call_id"]
    signed = gw._resume_signed(call, "g-7")
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {got['token']}"}) as ws:
        ws.send_text(json.dumps(_resuming(signed)))
        _recv(ws)
    assert json.loads(up.frames[0]) == _resuming("g-7")
    seen = len(up.frames)
    again = run(gw.realtime_upstream(_Req({"authorization": f"Bearer {vw.rth.body()['upstream']['token']}"})))
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {again['token']}"}) as ws:
        ws.send_text(json.dumps(_resuming(gw._resume_signed(OTHER, "g-7"))))
        msg = _recv(ws)
        while msg.get("type") != "websocket.close":
            msg = _recv(ws)
        assert msg["code"] == gw._LIVE_REFUSED
    assert len(up.frames) == seen


FILE = {"fileData": {"fileUri": "gs://someone/else.txt", "mimeType": "text/plain"}}


@pytest.mark.parametrize("part", [FILE, {"file_data": {"file_uri": "gs://x/y"}}, {"text": "hi", **FILE}, {"executableCode": {}}])
def test_a_file_named_by_its_address_is_refused_wherever_a_frame_could_carry_it(part):
    said = {"role": "user", "parts": [{"text": "hello"}, part]}
    result = {"id": "1", "name": "t", "response": {}, "parts": [part]}
    for f in ({"clientContent": {"turns": [said]}}, {"client_content": {"turns": [said]}},
              {"clientContent": {"turns": []}, "client_content": {"turns": [said]}},
              {"clientContent": {"turns": said}},
              {"clientContent": {"turns": [{"role": "user", "parts": [{"functionResponse": result}]}]}},
              {"toolResponse": {"functionResponses": [result]}}, {"tool_response": {"function_responses": [result]}},
              {"realtimeInput": part}):
        assert gw._gemini_frame_refusal(json.dumps(f), False, NAME, CALL), f
    for k in ("systemInstruction", "system_instruction"):
        assert gw._gemini_frame_refusal(json.dumps({"setup": {"model": NAME, k: said}}), True, NAME, CALL)


def test_words_that_only_mention_a_file_and_a_tools_own_result_go_on():
    ok = {"toolResponse": {"functionResponses": [{"id": "1", "name": "t", "response": {"fileData": "gs://a/b"}}]}}
    assert gw._gemini_frame_refusal(json.dumps(ok), False, NAME, CALL) == ""
    turn = {"clientContent": {"turns": [{"role": "user", "parts": [{"text": "see gs://a/b"}, {"inlineData": {"data": "AA"}}]}],
                              "turnComplete": True}}
    assert gw._gemini_frame_refusal(json.dumps(turn), False, NAME, CALL) == ""


def test_a_sign_in_that_never_answers_is_a_503_in_its_time(client, vw, monkeypatch):
    import time
    monkeypatch.setattr(gw, "_VERTEX_SIGN_IN_S", 0.2)
    monkeypatch.setattr(gw, "_vertex_token", lambda: time.sleep(1.5) or TOKEN)
    _, got = _connection(vw)
    assert _denied(client, got["token"]).status_code == 503


def test_the_voice_service_never_receives_a_bare_handle_through_the_relay(client, up, vw, monkeypatch):
    import test_gpt_live
    monkeypatch.setattr(test_gpt_live, "SCRIPT", [json.dumps({"sessionResumptionUpdate": {"newHandle": "g-9", "resumable": True}})])
    out, got = _connection(vw)
    with client.websocket_connect("/v1/realtime/live", headers={"authorization": f"Bearer {got['token']}"}) as ws:
        ws.send_text(json.dumps(SETUP))
        u = json.loads(_recv(ws)["text"])["sessionResumptionUpdate"]
    assert u["newHandle"] != "g-9" and gw._resume_handle(out["call_id"], u["newHandle"]) == "g-9"


@pytest.mark.parametrize("raw", [
    '{"clientContent": {"turns": [{"parts": [{"fileData": {"fileUri": "gs://a/b"}}]}]}, "clientContent": {"turns": []}}',
    '{"clientContent": {"turns": [{"parts": [{"fileData": {"fileUri": "gs://a/b"}}], "parts": [{"text": "hi"}]}]}}',
    '{"toolResponse": {"functionResponses": [{"id": "1", "parts": [{"fileData": {}}], "parts": []}]}}'])
def test_a_key_named_twice_at_any_depth_is_refused_since_google_may_read_the_other_copy(raw):
    assert gw._gemini_frame_refusal(raw, False, NAME, CALL) and gw._gemini_frame_refusal(raw.encode(), False, NAME, CALL)
