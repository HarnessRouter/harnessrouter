"""MiniMax H3 and H3 Max make video from text and from a starting picture, through Vercel AI Gateway.

Measured 2026-12-04 through build_submit and build_poll: both models took 768p, 16:9 and 9:16 and, from a picture by link,
aspectRatio adaptive; every clip came back with a sound track, a 5 s ask as 5.167 s and a 4 s ask as 4.458 s, and MiniMax's
usage counted the seconds ASKED (outputSeconds 5 / 4). Vercel charged $0.40 for each 5 s render, from text or from a picture
($0.08/s at 768p, its list for both), and its answer carries no providerMetadata.gateway.cost. What these pin:
  the catalog lists minimax/minimax-h3-max then minimax/minimax-h3 in text_to_video where Hailuo 2.3 stood (automatic
  selection unchanged) and after Seedance in image_to_video, and no MiniMax Hailuo model anywhere;
  each declares the tier, shapes, lengths and price that were measured; Max starts at 5 s, H3 at 4 s, both end at 15 s;
  the start carries the prompt, the length, 768p and the shape by name, and from a picture a link (never its bytes) and
  adaptive; with no https link nothing is sent;
  the price is $0.08 per second asked, and an unknown length has none;
  a finished answer shaped like the measured one lands.
"""
from __future__ import annotations

import base64
import json

import pytest

import media_plane

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
B64 = base64.b64encode(PNG).decode()
VERCEL = "https://ai-gateway.vercel.sh/v1"
LINK = "https://gateway.example/v1/media-input/tok.png"
H3, MAX = "minimax/minimax-h3", "minimax/minimax-h3-max"


def _c(cap: str, model: str) -> dict:
    return next(c for c in media_plane.capability(cap)["candidates"] if c["model"] == model)


def _models(cap: str) -> list[str]:
    return [c["model"] for c in media_plane.capability(cap)["candidates"]]


# ── the catalog ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_both_h3_models_are_listed_where_hailuo_stood_and_after_seedance():
    t2v = _models("text_to_video")
    assert t2v[:2] == ["bytedance/seedance-2.5", "dreamina-seedance-2-5-hc"], "automatic selection is unchanged"
    assert t2v[2:4] == [MAX, H3]
    assert _models("image_to_video")[:5] == ["kling-v3", "kling-v2-6", "bytedance/seedance-2.5", MAX, H3]


def test_only_the_newest_minimax_video_models_are_offered():
    for cap in ("text_to_video", "image_to_video"):
        old = [m for m in _models(cap) if "minimax" in m.lower() and m not in (H3, MAX)]
        assert old == [], f"{cap} still offers an older MiniMax model: {old}"


@pytest.mark.parametrize("cap", ["text_to_video", "image_to_video"])
@pytest.mark.parametrize("model,lo", [(MAX, 5), (H3, 4)])
def test_each_entry_declares_what_was_measured(cap, model, lo):
    c = _c(cap, model)
    assert c["provider"] == "vercel" and c["shape"] == "vercel-video" and c["verification"] == "verified"
    assert c["tier"] == "768p" and c["aspects"] == ["16:9", "9:16", "1:1"]
    assert c["duration_min_s"] == lo and c["duration_max_s"] == 15
    assert c["usd_per_second"] == 0.08 and c["quota_measured"] is True and "usd" not in c
    lim = media_plane.limits_of(c)
    assert lim["tier"] == "768p" and lim["aspects"] == ["16:9", "9:16", "1:1"]
    if cap == "image_to_video":
        assert c["accepts_input_image"] is True and c["input_image_encoding"] == "url"
        assert media_plane.declared_params(c) == {"prompt", "duration", "image", "aspect"}
    else:
        assert c["accepts_input_image"] is False
        assert media_plane.declared_params(c) == {"prompt", "duration", "aspect"}


# ── what each can be asked ─────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("model,secs,why", [
    (MAX, 4, "its shortest is 5 s"), (H3, 3, "its shortest is 4 s"), (H3, 16, "its longest is 15 s"),
    (MAX, 16, "its longest is 15 s"),
])
def test_a_length_outside_the_models_own_range_is_refused_before_any_call(model, secs, why):
    assert why in media_plane.can_serve(_c("text_to_video", model), {"seconds": secs})


@pytest.mark.parametrize("model", [MAX, H3])
def test_the_text_entries_do_not_take_a_picture_and_the_picture_entries_do(model):
    assert "ignores an input image" in media_plane.can_serve(_c("text_to_video", model), {"seconds": 5, "image": B64})
    assert media_plane.can_serve(_c("image_to_video", model), {"seconds": 5, "image": B64, "aspect": "9:16"}) == ""
    assert media_plane.can_serve(_c("text_to_video", model), {"seconds": 5, "aspect": "9:16"}) == ""


# ── its sound ─
@pytest.mark.parametrize("cap", ["text_to_video", "image_to_video"])
@pytest.mark.parametrize("model", [MAX, H3])
def test_it_always_has_sound_so_a_silent_clip_is_refused_before_anything_is_bought(cap, model):
    """Measured 2026-12-17, from text and from a picture: told generateAudio false, each clip came back with a sound
    track all the same, charged as any other."""
    c = _c(cap, model)
    ask = {"prompt": "p", "seconds": 5, **({"image": B64, "image_url": LINK} if cap == "image_to_video" else {})}
    assert media_plane.limits_of(c)["sound"] == {"default": True, "can_be_set": False}
    assert media_plane.can_serve(c, {**ask, "audio": True}) == "" and media_plane.can_serve(c, dict(ask)) == ""
    assert media_plane.can_serve(c, {**ask, "audio": False}) == (
        f"{model} always makes a sound track and cannot be asked for a silent clip")
    told = media_plane.build_submit(c, VERCEL, {**ask, "audio": True})
    assert "generateAudio" not in told.body and told.body == media_plane.build_submit(c, VERCEL, dict(ask)).body
    assert media_plane.estimated_usd(c, {**ask, "audio": True}) == pytest.approx(0.40)


# ── the start ──────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("model", [MAX, H3])
def test_the_text_start_carries_the_prompt_the_length_768p_and_the_shape(model):
    sub = media_plane.build_submit(_c("text_to_video", model), VERCEL, {"prompt": "a lake at dawn", "seconds": 5,
                                                                         "aspect": "9:16"})
    assert sub.url == "https://ai-gateway.vercel.sh/v4/ai/video-model/start"
    assert sub.headers["ai-model-id"] == model and sub.headers["ai-gateway-protocol-version"] == "0.0.1"
    assert sub.body == {"prompt": "a lake at dawn", "duration": 5, "resolution": "768p", "aspectRatio": "9:16"}
    plain = media_plane.build_submit(_c("text_to_video", model), VERCEL, {"prompt": "p", "seconds": 6})
    assert plain.body == {"prompt": "p", "duration": 6, "resolution": "768p"}, "no shape asked, none sent"


@pytest.mark.parametrize("model", [MAX, H3])
def test_the_picture_start_carries_a_link_and_adaptive_never_the_bytes(model):
    sub = media_plane.build_submit(_c("image_to_video", model), VERCEL, {
        "prompt": "mist drifts", "seconds": 5, "image": B64, "image_mime": "image/png", "image_url": LINK,
        "aspect": "16:9"})
    assert sub.headers["ai-model-id"] == model
    assert sub.body == {"prompt": "mist drifts", "duration": 5, "resolution": "768p",
                        "image": {"type": "url", "url": LINK, "mediaType": "image/png"}, "aspectRatio": "adaptive"}
    assert B64 not in json.dumps(sub.body)


@pytest.mark.parametrize("url", ["", "http://gateway.example/x.png", None])
@pytest.mark.parametrize("model", [MAX, H3])
def test_with_no_https_link_nothing_is_sent(model, url):
    params = {"prompt": "p", "seconds": 5, "image": B64, "image_mime": "image/png"}
    if url is not None:
        params["image_url"] = url
    with pytest.raises(media_plane.MediaRefused):
        media_plane.build_submit(_c("image_to_video", model), VERCEL, params)


# ── the price ──────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cap", ["text_to_video", "image_to_video"])
@pytest.mark.parametrize("model,secs,usd", [(MAX, 5, 0.40), (MAX, 15, 1.20), (H3, 4, 0.32), (H3, 10, 0.80)])
def test_a_clip_costs_eight_cents_a_second_asked(cap, model, secs, usd):
    assert media_plane.estimated_usd(_c(cap, model), {"seconds": secs}) == pytest.approx(usd, abs=1e-9)


@pytest.mark.parametrize("model", [MAX, H3])
def test_an_unknown_length_has_no_price(model):
    assert media_plane.estimated_usd(_c("text_to_video", model), {}) is None


# ── the finished answer ────────────────────────────────────────────────────────────────────────────────────────────────
MEASURED_DONE = {  # the shape of the 2026-12-04 status answers (handles and the file's address replaced)
    "status": "completed",
    "videos": [{"type": "url", "url": "https://files.example/clip.mp4", "mediaType": "video/mp4"}],
    "warnings": [],
    "providerMetadata": {"gateway": {"asyncJob": {"jobId": "job_x", "status": "completed"}, "generationId": "gen_x"},
                         "minimax": {"taskId": "t", "usage": {"inputSeconds": 0, "outputSeconds": 5, "totalSeconds": 5}}},
    "response": {"modelId": H3, "timestamp": "2026-12-04T19:20:00Z", "headers": {}},
}


@pytest.mark.parametrize("model", [MAX, H3])
def test_a_finished_render_lands_as_the_providers_file(model):
    st, pay, why, _ = media_plane.read_poll(_c("text_to_video", model), 200, MEASURED_DONE)
    assert st == "succeeded" and why == ""
    assert pay.url == "https://files.example/clip.mp4" and pay.mime == "video/mp4"
    assert media_plane.read_poll(_c("text_to_video", model), 200, {"status": "pending"})[0] == "running"
