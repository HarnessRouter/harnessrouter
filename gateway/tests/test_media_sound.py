"""A clip with sound or without, as the caller says (2026-12-06).

Asked the same way, the video models differ: Kling's clip is silent and Seedance's has a sound track. A film cut from
both had sound in some shots, and nothing the caller could say chose either. What these pin:
  generate_video and list_capabilities take `audio` (true or false); left out, every request is the one it was before;
  a catalogue entry says what its clip has by itself (`sound.default`) only where that was measured, and only such an
  entry is used when the caller says which it wants: an unmeasured one is skipped, never asked and hoped for;
  the provider is told only the state it does not give by itself, in the field measured for it (the relay's
  metadata.sound for Kling, Vercel's generateAudio for Seedance);
  the estimate is for the clip that was asked for: Kling with sound is its own rate, Seedance without sound costs what it costs with
  (the two were charged the same);
  a chain that advances holds the next candidate to the same answer.
"""
from __future__ import annotations

import asyncio
import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import media_plane  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
B64 = base64.b64encode(PNG).decode()
VERCEL = "https://ai-gateway.vercel.sh/v1"
RELAY = "https://api.tokenrouter.com/v1"
PROVIDERS = {"vercel": {"api_key": "k", "base_url": VERCEL, "byok": False},
             "tokenrouter": {"api_key": "k", "base_url": RELAY, "byok": False}}


def _cand(cap: str, model: str) -> dict:
    return next(c for c in media_plane.capability(cap)["candidates"] if c["model"] == model)


KLING = _cand("image_to_video", "kling-v3")
SEEDANCE = _cand("text_to_video", "bytedance/seedance-2.5")
FRAME = {"prompt": "the boat drifts", "seconds": 5, "image": B64, "image_mime": "image/png"}
TEXT = {"prompt": "a boat in a gutter", "seconds": 4}
SEEDANCE_FRAME = _cand("image_to_video", "bytedance/seedance-2.5")
LINKED = {"prompt": "the boat drifts", "seconds": 4, "image": B64, "image_mime": "image/png",
          "image_url": "https://gw.example/v1/media-input/t"}


# ── the catalogue ───────────────────────────────────────────────────────────────────────────
WAN, VEO, GROK = "alibaba/wan-v3.0-video", "google/veo-3.1-fast-generate-001", "spacexai/grok-imagine-video-1.5"


def test_the_measured_entries_say_what_their_clip_has_by_itself_and_no_other_entry_does():
    assert media_plane.sound_default(KLING) is False and media_plane.sound_default(SEEDANCE) is True
    declared = {(cap, c["model"], c["provider"])
                for cap in ("text_to_video", "image_to_video")
                for c in media_plane.capability(cap)["candidates"] if media_plane.sound_default(c) is not None}
    assert declared == {("image_to_video", "kling-v3", "tokenrouter"),
                        ("text_to_video", "klingai/kling-v3.0-t2v", "vercel"),
                        ("image_to_video", "klingai/kling-v3.0-i2v", "vercel"),
                        *((cap, m, "vercel") for cap in ("text_to_video", "image_to_video")
                          for m in ("bytedance/seedance-2.5", "minimax/minimax-h3-max", "minimax/minimax-h3", WAN, VEO, GROK))}
    for c in (KLING, SEEDANCE, SEEDANCE_FRAME):
        assert "audio" in media_plane.declared_params(c) and c["sound"]["measured"]
    assert media_plane.sound_default(SEEDANCE_FRAME) is True
    assert media_plane.limits_of(SEEDANCE_FRAME)["sound"] == {"default": True, "can_be_set": True}
    assert media_plane.limits_of(KLING)["sound"] == {"default": False, "can_be_set": True}
    assert media_plane.limits_of(SEEDANCE)["sound"] == {"default": True, "can_be_set": True}
    assert "sound" not in media_plane.limits_of(_cand("image_to_video", "kling-v2-6"))


@pytest.mark.parametrize("default", [None, "yes", 1, 0])
def test_a_default_that_is_not_true_or_false_is_no_measurement(default):
    assert media_plane.sound_default({"sound": {"default": default}}) is None
    assert media_plane.sound_default({"sound": default}) is None and media_plane.sound_default({}) is None


# ── the request ─────────────────────────────────────────────────────────────────────────────
def test_with_nothing_said_about_sound_both_requests_are_the_ones_they_were():
    kling = media_plane.build_submit(KLING, RELAY, dict(FRAME))
    assert "metadata" not in kling.body and "audio" not in kling.tunables
    seedance = media_plane.build_submit(SEEDANCE, VERCEL, dict(TEXT))
    assert seedance.body == {"prompt": "a boat in a gutter", "duration": 4, "resolution": "480p"}


def test_kling_is_told_only_when_sound_is_wanted_in_the_relays_metadata():
    on = media_plane.build_submit(KLING, RELAY, {**FRAME, "audio": True})
    assert on.body["metadata"] == {"sound": "on"} and on.tunables["audio"] is True
    assert on.url == f"{RELAY}/video/generations" and on.body["image"] == B64
    off = media_plane.build_submit(KLING, RELAY, {**FRAME, "audio": False})
    assert "metadata" not in off.body, "a silent clip is what it makes told nothing: the request it was measured with"
    assert off.body == media_plane.build_submit(KLING, RELAY, dict(FRAME)).body


def test_seedance_is_told_only_when_no_sound_is_wanted_at_the_top_of_the_body():
    off = media_plane.build_submit(SEEDANCE, VERCEL, {**TEXT, "audio": False})
    assert off.body["generateAudio"] is False and off.tunables["audio"] is False
    on = media_plane.build_submit(SEEDANCE, VERCEL, {**TEXT, "audio": True})
    assert "generateAudio" not in on.body and on.body == media_plane.build_submit(SEEDANCE, VERCEL, dict(TEXT)).body


def test_seedance_from_a_first_frame_is_told_only_when_no_sound_is_wanted_and_keeps_its_link():
    # measured 2026-12-11: told nothing its clip has a sound track, told false it has none
    plain = media_plane.build_submit(SEEDANCE_FRAME, VERCEL, dict(LINKED))
    assert "generateAudio" not in plain.body and "audio" not in plain.tunables
    assert plain.body["image"] == {"type": "url", "url": LINKED["image_url"], "mediaType": "image/png"}
    on = media_plane.build_submit(SEEDANCE_FRAME, VERCEL, {**LINKED, "audio": True})
    assert on.body == plain.body, "a clip with sound is what it makes told nothing: the request it was measured with"
    off = media_plane.build_submit(SEEDANCE_FRAME, VERCEL, {**LINKED, "audio": False})
    assert off.body == {**plain.body, "generateAudio": False} and off.tunables["audio"] is False
    for audio in (True, False):
        assert media_plane.can_serve(SEEDANCE_FRAME, {**LINKED, "audio": audio}) == ""
    with pytest.raises(media_plane.MediaRefused):
        media_plane.build_submit(SEEDANCE_FRAME, VERCEL, {**LINKED, "image_url": "", "audio": False})


def test_a_word_about_sound_that_is_not_true_or_false_is_no_word():
    for said in (None, "on", 1, 0, "false"):
        assert media_plane.sound_told(KLING, {"audio": said}) is None
        assert media_plane.can_serve(KLING, {**FRAME, "audio": said}) == ""


# ── which model ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("audio,word", [(True, "with"), (False, "without")])
def test_a_model_never_measured_for_sound_is_skipped_when_the_caller_says_which(audio, word):
    v26 = _cand("image_to_video", "kling-v2-6")
    assert media_plane.can_serve(v26, dict(FRAME)) == ""
    assert media_plane.can_serve(v26, {**FRAME, "audio": audio}) == (
        f"kling-v2-6 was never measured for sound, so it cannot be asked for a clip {word} it")
    assert media_plane.can_serve(KLING, {**FRAME, "audio": audio}) == ""
    assert media_plane.can_serve(SEEDANCE, {**TEXT, "audio": audio}) == ""


def test_an_entry_that_says_a_default_and_does_not_declare_the_field_is_not_used_either():
    undeclared = {**KLING, "params": ["prompt", "duration", "image", "mode"]}
    assert "never measured for sound" in media_plane.can_serve(undeclared, {**FRAME, "audio": True})
    assert "sound" not in media_plane.limits_of(undeclared)


def _walk(monkeypatch, cap, params):
    calls: list = []

    async def call(cand, prov, params, budget):
        calls.append((cand["model"], dict(params)))
        return "task_1", None, {}
    monkeypatch.setattr(app, "_media_call", call)
    app._media_quarantine.clear()
    out = asyncio.run(app._media_chain(cap, dict(params), PROVIDERS, app._MediaBudget()))
    return out, calls


@pytest.mark.parametrize("audio", [True, False])
def test_from_a_first_frame_the_walk_asks_kling_and_carries_the_word(monkeypatch, audio):
    (cand, *_rest), calls = _walk(monkeypatch, "image_to_video", {**FRAME, "audio": audio})
    assert cand["model"] == "kling-v3" and [m for m, _ in calls] == ["kling-v3"]
    assert calls[0][1]["audio"] is audio


def test_when_kling_fails_a_clip_that_was_to_have_sound_goes_only_to_models_measured_for_it(monkeypatch):
    asked: list = []

    async def call(cand, prov, params, budget):
        asked.append(cand["model"])
        raise media_plane.MediaRefused("the relay said no")
    monkeypatch.setattr(app, "_media_call", call)
    app._media_quarantine.clear()
    with pytest.raises(app._MediaNoModel) as e:
        asyncio.run(app._media_chain("image_to_video", {**FRAME, "audio": True}, PROVIDERS, app._MediaBudget()))
    # no link can be made in this test, so Seedance and MiniMax H3 are passed over before a call; Veo makes no 5 s clip
    assert asked == ["kling-v3", WAN, "klingai/kling-v3.0-i2v", GROK]
    assert "kling-v2-6 was never measured for sound" in e.value.text


def test_from_text_a_silent_clip_goes_to_seedance_and_no_unmeasured_model(monkeypatch):
    (cand, *_rest), calls = _walk(monkeypatch, "text_to_video", {**TEXT, "audio": False})
    assert cand["model"] == "bytedance/seedance-2.5" and len(calls) == 1


# ── the price ───────────────────────────────────────────────────────────────────────────────
def test_the_estimate_is_for_the_clip_that_was_asked_for():
    assert media_plane.estimated_usd(KLING, dict(FRAME)) == 0.56
    assert media_plane.estimated_usd(KLING, {**FRAME, "audio": False}) == 0.56
    assert media_plane.estimated_usd(KLING, {**FRAME, "audio": True}) == 0.84, "5 s at the measured 0.168 a second"
    assert media_plane.estimated_usd(SEEDANCE, dict(TEXT)) == media_plane.estimated_usd(SEEDANCE, {**TEXT, "audio": True})
    assert media_plane.estimated_usd(SEEDANCE, dict(TEXT)) == pytest.approx(0.410032)
    # Vercel charged the two measured clips the same, with sound and without (0.415481 each, read by generation id)
    assert media_plane.estimated_usd(SEEDANCE, {**TEXT, "audio": False}) == pytest.approx(0.410032), "the same rate"
    assert _cand("text_to_video", "bytedance/seedance-2.5")["sound"]["other_usd_per_second"] == SEEDANCE["usd_per_second"]
    assert media_plane.estimated_usd(KLING, {"audio": True}) is None, "no length, no price"
    for said in ({}, {"audio": True}, {"audio": False}):
        assert media_plane.estimated_usd(SEEDANCE_FRAME, {**LINKED, **said}) == pytest.approx(0.410032)
    assert SEEDANCE_FRAME["sound"]["other_usd_per_second"] == SEEDANCE_FRAME["usd_per_second"]


# ── the tools ───────────────────────────────────────────────────────────────────────────────
def _schema(name: str) -> dict:
    return next(t for t in app._MEDIA_MCP_TOOLS if t["name"] == name)["inputSchema"]


@pytest.mark.parametrize("tool", ["generate_video", "list_capabilities"])
def test_both_tools_take_audio_as_true_or_false_and_nothing_else(tool):
    schema = _schema(tool)
    assert schema["properties"]["audio"]["type"] == "boolean" and "audio" not in (schema.get("required") or [])
    base = {"prompt": "p", "seconds": 5} if tool == "generate_video" else {}
    assert app._mcp_argument_refusal(schema, {**base, "audio": True}) == ""
    assert app._mcp_argument_refusal(schema, {**base, "audio": False}) == ""
    assert app._mcp_argument_refusal(schema, base) == ""
    for bad in ("on", 1, None):
        assert app._mcp_argument_refusal(schema, {**base, "audio": bad}) != ""


def test_the_stored_job_keeps_what_was_asked_about_sound():
    assert app._media_params_stored({**FRAME, "audio": True}) == {"prompt": "the boat drifts", "seconds": 5, "audio": True}


SID = "hsess" + "ab12" * 8


def _tool(monkeypatch, name: str, args: dict):
    """One tool call as the server answers it, with the providers connected and nothing sent to either."""
    import json
    seen: dict = {}

    async def providers():
        return PROVIDERS

    async def spend(sid):
        return 0.0

    async def generate(cap, params, hid, sid, org, entry_id, budget, shot="", only=""):
        seen.update(cap=cap, params=dict(params))
        return {"id": "mjob_1", "model": "bytedance/seedance-2.5", "provider": "vercel", "status": "running"}
    monkeypatch.setattr(app, "_media_providers", providers)
    monkeypatch.setattr(app, "_media_spend", spend)
    monkeypatch.setattr(app, "_media_generate", generate)
    app._media_quarantine.clear()
    out = asyncio.run(app._media_tool_call(name, args, "h", SID, "o", "e"))
    return json.loads(out["content"][0]["text"]), seen


@pytest.mark.parametrize("audio,from_text,from_frame", [
    (None, 0.51254, 0.56), (True, 0.51254, 0.84), (False, 0.51254, 0.56)])
def test_list_capabilities_answers_for_the_sound_it_was_asked_about(monkeypatch, audio, from_text, from_frame):
    args = {"seconds": 5, **({} if audio is None else {"audio": audio})}
    doc, _seen = _tool(monkeypatch, "list_capabilities", args)
    rows = {r["name"]: r for r in doc["capabilities"]}
    text, frame = rows["text_to_video"], rows["image_to_video"]
    assert (text["model"], frame["model"]) == ("bytedance/seedance-2.5", "kling-v3")
    assert text.get("estimated_usd_per_unit") == (pytest.approx(from_text) if from_text else None)
    assert frame.get("estimated_usd_per_unit") == pytest.approx(from_frame)
    assert text["limits"]["sound"]["default"] is True and frame["limits"]["sound"]["default"] is False
    assert ("audio" in frame["checked_parameters"]) is (audio is not None)
    if audio is not None:
        assert frame["checked_parameters"]["audio"] is audio
        unmeasured = next(m for m in frame["models"] if m["model"] == "kling-v2-6")
        assert not unmeasured["available"] and "never measured for sound" in unmeasured["reason"]


def test_generate_video_carries_the_word_to_the_job_and_says_what_the_model_was_told(monkeypatch):
    doc, seen = _tool(monkeypatch, "generate_video", {"prompt": "p", "seconds": 4, "audio": False})
    assert seen["cap"] == "text_to_video" and seen["params"]["audio"] is False
    assert doc["audio"] is False and "bytedance/seedance-2.5 was asked for a clip without sound." in doc["note"]
    doc, seen = _tool(monkeypatch, "generate_video", {"prompt": "p", "seconds": 4, "audio": True})
    assert seen["params"]["audio"] is True and doc["audio"] is True
    assert "bytedance/seedance-2.5 makes a clip with sound by itself." in doc["note"]


def test_generate_video_with_nothing_said_about_sound_says_nothing_about_it(monkeypatch):
    doc, seen = _tool(monkeypatch, "generate_video", {"prompt": "p", "seconds": 4})
    assert "audio" not in seen["params"] and "audio" not in doc and "sound" not in (doc.get("note") or "")
