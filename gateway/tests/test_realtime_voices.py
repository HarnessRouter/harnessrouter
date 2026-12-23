"""A call's voice, chosen per model: the voices each realtime model speaks in, where a client reads them, the setup's own
voice, a call's, and what a call says it spoke in.

The two vendors' lists differ (realtime_plane: OpenAI's ten for its realtime models, Gemini Live's thirty prebuilt
voices), so a voice is one of the call's model's or it is refused, before anything is made. The ports are the
gateway's own, as test_realtime_routes.py stands them in (its World): the record is a dict, the harness and the
providers are one MockTransport.
"""
from __future__ import annotations

import asyncio

import pytest

from test_realtime_routes import (  # noqa: E402  (the gateway, its ports stood in; `w` is the fixture)
    GEMINI, _code, _refused, _spoken, _turn_events, _typed_session, _with_gemini, gw, rp, w,  # noqa: F401
)
from test_bases_schema import _bases, _validator  # noqa: E402

OPENAI = ("alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse", "marin", "cedar")


# ── each model's voices ─────────────────────────────────────────────────────────────────────────
def test_each_realtime_model_speaks_in_its_own_vendors_voices_by_the_vendors_names():
    assert rp.voices(rp.MODEL) == OPENAI and rp.default_voice(rp.MODEL) == "marin"
    g = rp.voices(GEMINI)
    assert len(g) == 30 and len(set(g)) == 30 and g[:4] == ("Zephyr", "Puck", "Charon", "Kore") and g[-1] == "Sulafat"
    assert rp.default_voice(GEMINI) == "Puck"
    assert not set(v.lower() for v in g) & set(OPENAI)            # no name in both: a voice says whose it is
    # a name in any case is the vendor's own spelling, on the model that has it, and nothing on one that does not
    assert rp.voice_named("Cedar", rp.MODEL) == "cedar" and rp.voice_named("kore", GEMINI) == "Kore"
    assert rp.voice_named("cedar", GEMINI) == "" and rp.voice_named("Kore", rp.MODEL) == "" and rp.voice_named("", GEMINI) == ""
    cat = rp.voice_catalog(GEMINI)
    assert cat[1] == {"id": "Puck", "label": "Puck", "default": True} and sum(v["default"] for v in cat) == 1
    assert rp.voice_catalog(rp.MODEL)[8] == {"id": "marin", "label": "Marin", "default": True}


@pytest.mark.parametrize("instance,openai,gemini", [("cedar", "cedar", "Puck"), ("Kore", "marin", "Kore"),
                                                    ("robot", "marin", "Puck")])
def test_the_instances_default_voice_is_a_models_default_only_where_that_model_has_it(monkeypatch, instance, openai,
                                                                                    gemini):
    monkeypatch.setattr(rp, "DEFAULT_VOICE", instance)
    assert (rp.default_voice(rp.MODEL), rp.default_voice(GEMINI)) == (openai, gemini)


def test_the_model_catalog_lists_each_realtime_models_voices_and_no_other_model_has_any(monkeypatch):
    every = {m for c in gw._MODEL_CATALOG.values() for m in c.get("models", [])}

    async def servable(_org, _backend):
        return set(every)

    async def org_member(_request):
        return "local", "owner"

    monkeypatch.setattr(gw, "_servable_models", servable)
    monkeypatch.setattr(gw, "_pub_org_member", org_member)
    doc = asyncio.run(gw.list_models(None))["backends"]
    rt = {m["id"]: m for m in doc[rp.KIND]["models"]}
    assert [v["id"] for v in rt[rp.MODEL]["voices"]] == list(OPENAI)
    assert [v["id"] for v in rt[GEMINI]["voices"]] == list(rp.GEMINI_VOICES)
    assert all(sum(v["default"] for v in m["voices"]) == 1 for m in rt.values())
    assert not any("voices" in m for b, c in doc.items() if b != rp.KIND for m in c["models"])
    # a harness's own models view says the same
    view = asyncio.run(gw._harness_models_view({"default_model": GEMINI}, rp.KIND, set(every)))
    assert {m["id"]: [v["id"] for v in m["voices"]] for m in view["models"]} == {
        rp.MODEL: list(OPENAI), GEMINI: list(rp.GEMINI_VOICES), rp.LIVE_MODEL: list(OPENAI)}


def test_the_bases_document_lists_a_realtime_models_voices_and_validates(monkeypatch):
    every = {m for c in gw._MODEL_CATALOG.values() for m in c.get("models", [])}
    doc = _bases(monkeypatch, lambda _b: True, lambda _b: set(every))
    (base,) = [b for b in doc["bases"] if b["backend"] == rp.KIND]
    assert {m["id"]: m["voices"][0]["id"] for m in base["models"]} == {rp.MODEL: "alloy", GEMINI: "Zephyr", rp.LIVE_MODEL: "alloy"}
    assert not any("voices" in m for b in doc["bases"] if b["backend"] != rp.KIND for m in b["models"])
    assert not list(_validator("BaseCatalog").iter_errors(doc))
    # the schema knows the field: a voice that is not an object, or names no id, does not validate
    bad = {**base, "models": [{**base["models"][0], "voices": ["marin"]}]}
    assert list(_validator("Base").iter_errors(bad))


# ── a call's voice ──────────────────────────────────────────────────────────────────────────────
def test_a_call_speaks_in_the_voice_it_asks_for_written_as_its_vendor_writes_it(w):
    _with_gemini(w)
    out = w.create(voice="Cedar")
    assert out["voice"] == "cedar" and w.rth.body()["harness"]["voice"] == "cedar"
    assert w.graph[out["call_id"]]["rt_voice"] == "cedar"
    w.end(out["session_id"])
    out = w.create(model=GEMINI, voice="kore")
    assert out["voice"] == "Kore" and w.rth.body()["harness"]["voice"] == "Kore"   # Google's name, as Google writes it
    assert w.graph[out["call_id"]]["rt_voice"] == "Kore"


@pytest.mark.parametrize("model,voice", [(None, "Puck"), (GEMINI, "marin"), (None, "robot"), (GEMINI, "x" * 500)])
def test_a_voice_the_calls_model_does_not_have_is_refused_naming_the_field_before_anything_is_made(w, model, voice):
    _with_gemini(w)
    on = model or rp.MODEL
    e = _refused(lambda: w.create(model=model, voice=voice))
    assert e.status_code == 422 and _code(e) == "voice_unavailable" and e.detail["param"] == "voice"
    assert e.detail["detail"] == {"model": on, "available": list(rp.voices(on))}
    assert on in e.detail["message"] and len(e.detail["message"]) < 600
    assert [k for k in w.graph if k.startswith("hsess")] == [] and w.calls() == {} and w.rth.requests == []
    assert w.cards == [] and gw._REALTIME_LOCKS == {} and w.azure == []
    # nor is a task it would have continued touched
    sid = _typed_session(w)
    before = dict(w.graph[sid])
    e = _refused(lambda: w.create(session_id=sid, model=model, voice=voice))
    assert e.status_code == 422 and _code(e) == "voice_unavailable" and w.graph[sid] == before and w.calls() == {}


def test_a_call_naming_no_voice_speaks_in_the_setups_own_where_its_model_has_it_else_in_the_models_default(w):
    _with_gemini(w)
    w.graph["chrn_a"]["voice"] = "cedar"
    assert w.create()["voice"] == "cedar"                                  # the setup's own
    assert w.create(model=GEMINI)["voice"] == "Puck"                      # Gemini has no cedar: its default
    assert w.create(voice="sage")["voice"] == "sage"                      # a call's own choice wins
    w.graph["chrn_a"].update({"voice": "Kore", "default_model": GEMINI})
    assert w.create()["voice"] == "Kore" and w.rth.body()["model"] == GEMINI
    assert w.create(model=rp.MODEL)["voice"] == "marin"
    w.graph["chrn_a"]["voice"] = ""
    assert w.create()["voice"] == "Puck" and w.create(model=rp.MODEL)["voice"] == "marin"


def test_the_call_its_live_events_and_the_tasks_turns_say_which_voice_it_spoke_in(w):
    out = w.create(voice="ash")
    sid, call = out["session_id"], out["call_id"]
    hc = w.harness_call(out)
    e1, turn = _turn_events("resp_h1", said="Any open pull requests?")
    hc["events"] = ([{"type": "realtime.session.live", "session_id": "hsess_relay1", "model": rp.MODEL}] + e1
                    + [{"type": "realtime.session.ended", "reason": "hangup"}])
    evs = [e for e in w.events(sid) if isinstance(e, dict)]
    assert evs[0]["type"] == "realtime.session.live" and evs[0]["voice"] == "ash" and evs[0]["model"] == rp.MODEL
    responses = [e["response"] for e in evs if "response" in e]
    assert responses and all(r["metadata"]["voice"] == "ash" for r in responses)
    hc["responses"] = [turn]
    w.now[0] += 20
    w.end(sid)
    (kept,) = w.turns(sid)
    assert kept["realtime"] is True and kept["voice"] == "ash"
    assert asyncio.run(gw._resp_get(kept["id"]))["metadata"]["voice"] == "ash"


def test_a_call_continuing_a_task_on_another_model_speaks_in_that_models_voice(w):
    _with_gemini(w)
    first = w.create(voice="cedar")
    sid = first["session_id"]
    _spoken(w, first, "resp_h1", "Hello?", "Hi there.", rp.MODEL)
    w.now[0] += 30
    w.end(sid)
    second = w.create(session_id=sid, model=GEMINI, voice="Aoede")
    assert second["voice"] == "Aoede" and w.rth.body()["harness"]["voice"] == "Aoede"
    _spoken(w, second, "resp_g1", "And now?", "Still here.", GEMINI)
    w.now[0] += 30
    w.end(sid)
    assert [(t["model"], t["voice"]) for t in w.turns(sid)] == [(rp.MODEL, "cedar"), (GEMINI, "Aoede")]


# ── a setup's own voice ─────────────────────────────────────────────────────────────────────────
def test_a_setup_keeps_its_own_voice_one_its_model_has_written_as_the_vendor_writes_it():
    assert gw._harness_voice("Cedar", "realtime", "") == "cedar"                # the base's default model: OpenAI's
    assert gw._harness_voice(" kore ", "realtime", GEMINI) == "Kore"
    assert gw._harness_voice("", "realtime", GEMINI) == "" and gw._harness_voice(None, "codex", "") == ""
    body = gw.HarnessBody(name="Front desk", base="realtime", default_model=GEMINI, voice="puck")
    assert body.voice == "puck"
    out = gw._harness_out({"id": "chrn_v", "name": "Front desk", "base": "realtime", "voice": "Puck"})
    assert out["voice"] == "Puck"
    # a different voice is a different version of the harness (If-Match)
    assert gw._harness_version({"voice": "Puck"}) != gw._harness_version({"voice": "Kore"})


@pytest.mark.parametrize("voice,base,model", [("cedar", "realtime", GEMINI), ("Puck", "realtime", ""),
                                              ("robot", "realtime", rp.MODEL), ("marin", "claude-code", "")])
def test_a_setup_voice_its_model_does_not_have_or_on_a_base_that_does_not_speak_is_refused_naming_the_field(
        voice, base, model):
    with pytest.raises(Exception) as e:
        gw._harness_voice(voice, base, model)
    assert e.value.status_code == 422 and e.value.detail["code"] == "voice_unavailable"
    assert e.value.detail["param"] == "voice"


def test_a_harness_read_and_sent_back_with_its_voice_still_saves():
    """`voice` is a field a harness has, under the one name it comes back with: the strict field check lets it in."""
    assert "voice" in gw._harness_field_names()
    back = gw.HarnessBody.model_validate({"name": "Front desk", "base": "realtime", "voice": "Kore",
                                          "defaultModel": GEMINI, "createdAt": 1})
    assert back.voice == "Kore" and back.default_model == GEMINI


def test_a_selfhosted_setup_carried_to_the_cloud_takes_its_voice_only_when_it_has_one(monkeypatch):
    """A cloud from before voices refuses a field it does not have, so a setup with no voice of its own sends none."""
    async def same(_org, _hid, v):
        return v

    monkeypatch.setattr(gw, "_mcp_migrate", same)
    v = {"id": "chrn_v", "name": "Front desk", "base": "realtime", "default_model": GEMINI}
    assert asyncio.run(gw._cloud_harness_body("org-a", "chrn_v", {**v, "voice": "Kore"}))["voice"] == "Kore"
    assert "voice" not in asyncio.run(gw._cloud_harness_body("org-a", "chrn_v", v))


# ── the published protocol says the same ────────────────────────────────────────────────────────
def test_the_protocol_describes_the_call_route_its_voice_and_what_a_call_answers(w):
    import yaml
    from test_bases_schema import _OPENAPI
    spec = yaml.safe_load(_OPENAPI.read_text())
    op = spec["paths"]["/v1/harnesses/{harness_id}/realtime/sessions"]["post"]
    assert op["requestBody"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/RealtimeSessionCreate"}
    assert "voice_unavailable" in op["responses"]["422"]["description"]
    assert "voice_unavailable" in spec["components"]["schemas"]["Error"]["properties"]["code"]["examples"]
    out = w.create(voice="Cedar", time_zone="Europe/Paris")
    assert not list(_validator("RealtimeSession").iter_errors(out))
    assert not list(_validator("RealtimeSessionCreate").iter_errors({"model": GEMINI, "voice": "Kore", "max_minutes": 5}))
    assert list(_validator("RealtimeSessionCreate").iter_errors({"voice": 7}))
    harness = gw._harness_out({"id": "chrn_v", "name": "Front desk", "base": "realtime", "voice": "cedar"})
    assert not list(_validator("Harness").iter_errors({**harness, "createdAt": 1}))
