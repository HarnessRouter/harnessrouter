"""Wan 3.0, Kling 3.0, Veo 3.1 Fast and Grok Imagine Video 1.5 make video through Vercel AI Gateway.

Measured 2026-12-17: each from text and from a starting picture, with sound and without (17 short clips). What these pin:
  the request is the one that was measured, field by field: the picture ITSELF in it ({type: file, mediaType, data}), so a
  deployment with no public https address makes a film too;
  the picture is sent as it is when it is a PNG or JPEG of at most 200 KB, else as a JPEG of the same picture that is, since
  Vercel takes at most 300 KiB for a start; what is no still picture is refused and nothing is sent;
  the clip's shape: Wan is told "adaptive", Kling and Grok keep the picture's told nothing, Veo is told the nearest of its two
  and crops;
  each is sold at its own price, with sound and silent, and Grok's starting picture costs a cent;
  a deployment with no public address is not told that a model which fetches a link is one it can use.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import media_plane  # noqa: E402

VERCEL = "https://ai-gateway.vercel.sh/v1"
PROVIDERS = {"vercel": {"api_key": "k", "base_url": VERCEL, "byok": False}}
WAN, VEO, GROK = "alibaba/wan-v3.0-video", "google/veo-3.1-fast-generate-001", "spacexai/grok-imagine-video-1.5"
KLING_T, KLING_I = "klingai/kling-v3.0-t2v", "klingai/kling-v3.0-i2v"


def _c(cap: str, model: str) -> dict:
    return next(c for c in media_plane.capability(cap)["candidates"] if c["model"] == model and c["provider"] == "vercel")


def _picture(w=846, h=484, fmt="JPEG", noise=False, mode="RGB") -> bytes:
    im = Image.effect_noise((w, h), 90).convert(mode) if noise else Image.new(mode, (w, h), 120)
    out = io.BytesIO()
    im.save(out, format=fmt)
    return out.getvalue()


FRAME = _picture()


def _ask(data=FRAME, **more) -> dict:
    return {"prompt": "rain", "seconds": 4, "image": base64.b64encode(data).decode(), "image_mime": "image/jpeg",
            "image_small": media_plane.small_picture(data), **more}


SENT = {"type": "file", "mediaType": "image/jpeg", "data": base64.b64encode(FRAME).decode()}


# ── the catalog ─────────────────────────────────────────────────────────────────────────────
def test_they_come_after_minimax_h3_so_automatic_selection_is_the_one_it_was():
    for cap, kling in (("text_to_video", KLING_T), ("image_to_video", KLING_I)):
        models = [c["model"] for c in media_plane.capability(cap)["candidates"]]
        at = models.index("minimax/minimax-h3") + 1
        assert models[at:at + 4] == [WAN, kling, VEO, GROK]
    connected = {"vercel", "tokenrouter"}
    assert media_plane.resolve("text_to_video", {"seconds": 5}, connected)[0]["model"] == "bytedance/seedance-2.5"
    assert media_plane.resolve("image_to_video", {"seconds": 5, "image": "x"}, connected)[0]["model"] == "kling-v3"


@pytest.mark.parametrize("cap,model,no,yes", [
    ("text_to_video", WAN, 1, 2), ("image_to_video", WAN, 1, 15), ("text_to_video", KLING_T, 2, 3),
    ("image_to_video", KLING_I, 2, 15), ("text_to_video", VEO, 5, 6), ("image_to_video", VEO, 10, 8),
    ("text_to_video", GROK, 0.5, 1), ("image_to_video", GROK, 16, 15)])
def test_a_length_it_does_not_make_is_refused_before_a_call(cap, model, no, yes):
    ask = _ask() if cap == "image_to_video" else {"prompt": "p"}
    assert media_plane.can_serve(_c(cap, model), {**ask, "seconds": yes}) == ""
    assert model in media_plane.can_serve(_c(cap, model), {**ask, "seconds": no})


# ── the request, as it was measured ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("model,said,body", [
    (WAN, {"aspect": "9:16"}, {"resolution": "720p", "aspectRatio": "9:16"}),
    (WAN, {"aspect": "16:9", "audio": False}, {"resolution": "720p", "aspectRatio": "16:9", "generateAudio": False}),
    (KLING_T, {"aspect": "9:16"}, {"aspectRatio": "9:16"}),
    (KLING_T, {"aspect": "16:9", "audio": True}, {"aspectRatio": "16:9", "generateAudio": True}),
    (VEO, {"aspect": "9:16"}, {"aspectRatio": "9:16"}),
    (VEO, {"aspect": "16:9", "audio": False}, {"aspectRatio": "16:9", "generateAudio": False}),
    (GROK, {"aspect": "9:16"}, {"resolution": "480p", "aspectRatio": "9:16"}),
    (GROK, {"aspect": "16:9", "audio": False}, {"resolution": "480p", "aspectRatio": "16:9", "generateAudio": False}),
])
def test_the_start_from_text(model, said, body):
    sub = media_plane.build_submit(_c("text_to_video", model), VERCEL, {"prompt": "rain", "seconds": 4, **said})
    assert sub.url == "https://ai-gateway.vercel.sh/v4/ai/video-model/start" and sub.headers["ai-model-id"] == model
    assert sub.body == {"prompt": "rain", "duration": 4, **body}


CROP = {"providerOptions": {"vertex": {"resizeMode": "crop"}}}


@pytest.mark.parametrize("model,said,body", [
    (WAN, {}, {"resolution": "720p", "aspectRatio": "adaptive"}),
    (WAN, {"audio": False, "aspect": "16:9"}, {"resolution": "720p", "aspectRatio": "adaptive", "generateAudio": False}),
    (KLING_I, {"aspect": "16:9"}, {}),
    (KLING_I, {"audio": True}, {"generateAudio": True}),
    (VEO, {}, {"aspectRatio": "16:9", **CROP}),
    (VEO, {"audio": False, "aspect": "9:16"}, {"aspectRatio": "9:16", "generateAudio": False, **CROP}),
    (GROK, {}, {"resolution": "480p"}),
    (GROK, {"audio": False}, {"resolution": "480p", "generateAudio": False}),
])
def test_the_start_from_a_picture_carries_the_picture_and_no_link(model, said, body):
    sub = media_plane.build_submit(_c("image_to_video", model), VERCEL, _ask(**said))
    assert sub.headers["ai-model-id"] == model
    assert sub.body == {"prompt": "rain", "duration": 4, "image": SENT, **body}


def test_veo_is_told_the_shape_the_picture_is_nearest_to():
    for size, shape in (((720, 1280), "9:16"), ((700, 1000), "9:16"), ((1200, 900), "16:9"), ((1344, 768), "16:9")):
        sub = media_plane.build_submit(_c("image_to_video", VEO), VERCEL, _ask(_picture(*size)))
        assert sub.body["aspectRatio"] == shape
    assert "Veo" not in media_plane.can_serve(_c("image_to_video", VEO), _ask(aspect="16:9"))
    assert media_plane.can_serve(_c("image_to_video", VEO), _ask(aspect="1:1")) != "", "it makes no square clip"


@pytest.mark.parametrize("small", [None, {}, {"data": ""}, "x"])
def test_with_no_picture_made_ready_nothing_is_sent(small):
    with pytest.raises(media_plane.MediaRefused):
        media_plane.build_submit(_c("image_to_video", WAN), VERCEL, _ask(image_small=small))


# ── the picture ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("fmt,mime", [("JPEG", "image/jpeg"), ("PNG", "image/png")])
def test_a_picture_within_the_limit_is_sent_byte_for_byte(fmt, mime):
    data = _picture(fmt=fmt)
    assert media_plane.small_picture(data) == {"data": base64.b64encode(data).decode(), "mime": mime, "width": 846, "height": 484}


def test_a_larger_one_is_the_same_picture_as_a_jpeg_that_fits_the_start():
    data = _picture(1600, 900, "PNG", noise=True)
    assert len(data) > 1_000_000
    got = media_plane.small_picture(data)
    sent = base64.b64decode(got["data"])
    assert got["mime"] == "image/jpeg" and len(sent) <= media_plane.PICTURE_BYTES_MAX
    with Image.open(io.BytesIO(sent)) as im:
        assert im.format == "JPEG" and im.size == (got["width"], got["height"])
        assert abs(im.width / im.height - 16 / 9) < 0.01 and min(im.size) >= 300
    body = media_plane.build_submit(_c("image_to_video", WAN), VERCEL, _ask(data, prompt="x" * 8000)).body
    assert len(json.dumps(body)) < 300 * 1024, "the most Vercel takes for a start"


def test_webp_and_transparency_become_a_jpeg_on_white():
    assert media_plane.small_picture(_picture(fmt="WEBP"))["mime"] == "image/jpeg"
    clear = Image.new("RGBA", (400, 400), (255, 0, 0, 0))
    out = io.BytesIO()
    clear.save(out, format="PNG")
    got = media_plane.small_picture(out.getvalue(), limit=len(out.getvalue()) - 1 if len(out.getvalue()) > 4000 else 4000)
    assert got["width"] == 400
    out = io.BytesIO()
    clear.save(out, format="WEBP", lossless=True)
    with Image.open(io.BytesIO(base64.b64decode(media_plane.small_picture(out.getvalue())["data"]))) as im:
        assert min(im.convert("RGB").getpixel((200, 200))) > 250


def _animated() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 64), 1).save(out, format="WEBP", save_all=True, append_images=[Image.new("RGB", (64, 64), 200)])
    return out.getvalue()


def _bomb() -> bytes:
    out = io.BytesIO()
    Image.new("1", (9000, 9000)).save(out, format="PNG")
    return out.getvalue()


@pytest.mark.parametrize("data", [b"", b"not a picture", b"GIF89a" + b"\0" * 40, FRAME[:200], _animated(), _bomb()])
def test_what_is_not_one_still_picture_is_refused(data):
    with pytest.raises(media_plane.MediaRefused):
        media_plane.small_picture(data)


# ── the price ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cap,model,secs,silent,loud", [
    ("text_to_video", WAN, 3, 0.30, 0.30), ("image_to_video", WAN, 3, 0.30, 0.30),
    ("text_to_video", KLING_T, 3, 0.504, 0.756), ("image_to_video", KLING_I, 3, 0.504, 0.756),
    ("text_to_video", VEO, 4, 0.40, 0.60), ("image_to_video", VEO, 4, 0.40, 0.60),
    ("text_to_video", GROK, 3, 0.24, 0.24), ("image_to_video", GROK, 3, 0.25, 0.25)])
def test_each_is_sold_at_what_was_charged_with_sound_and_without(cap, model, secs, silent, loud):
    c, ask = _c(cap, model), {"seconds": secs, **({"image": "x"} if cap == "image_to_video" else {})}
    assert media_plane.estimated_usd(c, {**ask, "audio": False}) == pytest.approx(silent)
    assert media_plane.estimated_usd(c, {**ask, "audio": True}) == pytest.approx(loud)
    assert media_plane.estimated_usd(c, ask) == pytest.approx(loud if c["sound"]["default"] else silent)
    assert media_plane.limits_of(c)["sound"] == {"default": c["sound"]["default"], "can_be_set": True}
    assert media_plane.estimated_usd(c, {}) is None, "no length, no price"


# ── the walk and the listing on a deployment with no public address ─────────────────────────
def _walk(monkeypatch, params, link=None):
    calls: list = []

    async def call(cand, prov, params, budget):
        calls.append((cand["model"], media_plane.build_submit(cand, prov["base_url"], params).body))
        return "task_1", None, {}
    monkeypatch.setattr(app, "_media_call", call)
    app._media_quarantine.clear()
    return asyncio.run(app._media_chain("image_to_video", params, PROVIDERS, app._MediaBudget(), link=link)), calls


def test_with_no_link_to_give_the_clip_is_made_by_a_model_that_takes_the_picture_itself(monkeypatch):
    params = {"prompt": "rain", "seconds": 4, "image": base64.b64encode(FRAME).decode(), "image_mime": "image/jpeg"}
    (cand, *_), calls = _walk(monkeypatch, params)
    assert cand["model"] == WAN and [m for m, _ in calls] == [WAN]
    assert calls[0][1]["image"] == SENT
    assert "image_small" not in app._media_params_stored(params), "no picture in a job's record"


def test_a_picture_that_cannot_be_read_buys_nothing_anywhere(monkeypatch):
    params = {"prompt": "rain", "seconds": 4, "image": base64.b64encode(b"not a picture").decode(), "image_mime": "image/png"}
    with pytest.raises(app._MediaNoModel) as e:
        _walk(monkeypatch, params)
    assert "could not be read" in e.value.text


def _listed(monkeypatch, base: str, args: dict) -> dict:
    async def providers():
        return PROVIDERS
    monkeypatch.setattr(app, "_media_providers", providers)
    monkeypatch.setattr(app, "PUBLIC_BASE_URL", base)
    app._media_quarantine.clear()
    out = asyncio.run(app._media_tool_call("list_capabilities", args, "h", "", "o", ""))
    doc = json.loads(out["content"][0]["text"])
    return next(c for c in doc["capabilities"] if c["name"] == "image_to_video")


def test_the_listing_offers_what_this_deployment_can_really_use(monkeypatch):
    row = _listed(monkeypatch, "", {"seconds": 5})
    models = {m["model"]: m for m in row["models"]}
    assert row["available"] and row["model"] == WAN, "not Seedance, which would be refused at the first clip"
    for model in ("bytedance/seedance-2.5", "minimax/minimax-h3-max", "minimax/minimax-h3"):
        assert models[model]["available"] is False and "no public https address" in models[model]["reason"]
    for model in (WAN, KLING_I, GROK):
        assert models[model]["available"] is True
    assert row["checked_parameters"] == {"seconds": 5}
    public = _listed(monkeypatch, "https://gw.example", {"seconds": 5})
    assert public["model"] == "bytedance/seedance-2.5"
    silent = _listed(monkeypatch, "https://gw.example", {"seconds": 5, "audio": False})
    h3 = next(m for m in silent["models"] if m["model"] == "minimax/minimax-h3")
    assert h3["available"] is False and "always makes a sound track" in h3["reason"]
