"""GPT Image 2 makes pictures from words and edits a starting picture, through Vercel AI Gateway.

Measured 2026-12-06. images/generations and images/edits (JSON, the picture as a data: URL in `images`) both answered 200
with b64_json. At quality medium a 28-token prompt rendered: 1024x1024 for 1756 output tokens ($0.05282), 1024x1536 and
1536x1024 for 1372 ($0.0413), 864x1536 for 1078 ($0.03248), 1152x2048 and 2048x1152 for 1413 ($0.04253). Vercel's
providerMetadata.gateway.cost matched $30/1M image out, $8/1M image in, $5/1M text in to the cent. Told no quality, the
model chose low (343 tokens). 1080x1920 was refused before rendering ("Width and height must both be divisible by 16") and
was not billed. What these pin:
  the model is listed after the models automatic selection already picks first, in both image capabilities;
  each entry says quality medium, the six sizes, the per-size prices (the edit's carry the largest starting picture
  measured, 1508 image tokens) and the measured render time;
  the generation carries the quality, the size and n=1; the edit goes to /images/edits as JSON with the picture as a
  data: URL and never as a form, and is refused with no picture;
  a size off its list is skipped before any call, and a shape is only ever asked as one of its own sizes;
  both answers are read the same way.
"""
from __future__ import annotations

import base64
import json

import pytest

import media_plane

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
B64 = base64.b64encode(PNG).decode()
VERCEL = "https://ai-gateway.vercel.sh/v1"
GI2 = "openai/gpt-image-2"
SIZES = ["1024x1024", "1024x1536", "1536x1024", "1152x2048", "2048x1152", "864x1536"]  # a 9:16 ask gets the sharper
T2I_USD = {"1024x1024": 0.056, "1024x1536": 0.044, "1536x1024": 0.044, "864x1536": 0.035,
           "1152x2048": 0.045, "2048x1152": 0.045}
I2I_USD = {"1024x1024": 0.068, "1024x1536": 0.056, "1536x1024": 0.056, "864x1536": 0.047,
           "1152x2048": 0.057, "2048x1152": 0.057}


def _c(cap: str) -> dict:
    return next(c for c in media_plane.capability(cap)["candidates"] if c["model"] == GI2)


def _chain(cap: str) -> list[tuple[str, str]]:
    return [(c["model"], c["provider"]) for c in media_plane.capability(cap)["candidates"]]


# ── the catalog ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_it_is_an_option_after_the_models_automatic_selection_already_picks():
    t2i = _chain("text_to_image")
    assert t2i[:4] == [("google/gemini-3.1-flash-lite-image", "vercel"), ("google/gemini-nano-banana-3", "vercel"),
                       ("google/gemini-2.5-flash-image", "vercel"),
                       ("bytedance/seedream-5.5", "vercel")], "automatic selection is unchanged"
    assert t2i[4] == (GI2, "vercel")
    i2i = _chain("image_to_image")
    assert i2i[:3] == [("google/gemini-2.5-flash-image", "vercel"), ("google/gemini-nano-banana-3", "vercel"),
                       ("google/gemini-3.1-flash-lite-image", "vercel")]
    assert i2i[3] == (GI2, "vercel")
    assert t2i.count((GI2, "vercel")) == 1 and i2i.count((GI2, "vercel")) == 1


@pytest.mark.parametrize("cap,shape,params,usd,top", [
    ("text_to_image", "image-generation", {"prompt", "n", "size"}, T2I_USD, 0.056),
    ("image_to_image", "image-edits", {"prompt", "size", "image"}, I2I_USD, 0.068),
])
def test_each_entry_declares_what_was_measured(cap, shape, params, usd, top):
    c = _c(cap)
    assert c["shape"] == shape and c["verification"] == "verified" and c["quality"] == "medium"
    assert media_plane.declared_params(c) == params
    assert c["sizes"] == SIZES and c["latency_s"] == 26.0
    assert c["quota_measured"] is True and c["usd_by_size"] == usd and c["usd"] == top == max(usd.values())
    assert c["accepts_input_image"] is (cap == "image_to_image")
    assert media_plane.limits_of(c)["sizes"] == SIZES


@pytest.mark.parametrize("cap,table", [("text_to_image", T2I_USD), ("image_to_image", I2I_USD)])
def test_each_size_is_sold_at_its_own_measured_price(cap, table):
    c = _c(cap)
    extra = {"image": B64} if cap == "image_to_image" else {}
    for size, usd in table.items():
        assert media_plane.estimated_usd(c, {"prompt": "x", "size": size, **extra}) == usd
    assert media_plane.estimated_usd(c, {"prompt": "x"}) == max(table.values()), "no size asked: its dearest"


def test_the_estimates_cover_what_vercel_reported():
    reported_t2i = {"1024x1024": 0.05282, "1024x1536": 0.0413, "1536x1024": 0.0413, "864x1536": 0.03248,
                    "1152x2048": 0.04253, "2048x1152": 0.04253}
    for size, rep in reported_t2i.items():
        assert rep <= T2I_USD[size] < 3 * rep
    # the two measured edits: a 1280x853 picture to 1024x1536, a 4032x1812 one to 1152x2048
    assert 0.04701 <= I2I_USD["1024x1536"] < 3 * 0.04701
    assert 0.054544 <= I2I_USD["1152x2048"] < 3 * 0.054544


# ── the requests ───────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_generation_carries_the_quality_the_size_and_one_image():
    sub = media_plane.build_submit(_c("text_to_image"), VERCEL, {"prompt": "two people under one umbrella",
                                                                 "size": "1152x2048"})
    assert sub.method == "POST" and sub.url == f"{VERCEL}/images/generations"
    assert sub.body == {"model": GI2, "quality": "medium", "prompt": "two people under one umbrella", "n": 1,
                        "size": "1152x2048"}
    assert set(sub.tunables) == {"prompt", "n", "size"}, "quality is the entry's own, never the caller's"
    assert sub.timeout >= 60


def test_the_edit_is_json_with_the_picture_as_a_data_url_never_a_form():
    sub = media_plane.build_submit(_c("image_to_image"), VERCEL, {
        "prompt": "a watercolor of the same scene", "size": "1024x1536", "image": B64, "image_mime": "image/png"})
    assert sub.url == f"{VERCEL}/images/edits"
    assert sub.body == {"model": GI2, "images": [{"image_url": "data:image/png;base64," + B64}], "quality": "medium",
                        "prompt": "a watercolor of the same scene", "size": "1024x1536"}
    assert set(sub.tunables) == {"prompt", "size", "image"}
    assert "n" not in sub.body


def test_the_edit_with_no_picture_sends_nothing():
    with pytest.raises(media_plane.MediaRefused, match="given none to start from"):
        media_plane.build_submit(_c("image_to_image"), VERCEL, {"prompt": "p", "size": "1024x1024"})


def test_other_vercel_image_entries_are_told_no_quality():
    seedream = next(c for c in media_plane.capability("text_to_image")["candidates"]
                    if c["model"] == "bytedance/seedream-5.5")
    assert "quality" not in media_plane.build_submit(seedream, VERCEL, {"prompt": "p"}).body


# ── sizes ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cap", ["text_to_image", "image_to_image"])
def test_a_size_off_its_list_is_skipped_before_any_call(cap):
    extra = {"image": B64} if cap == "image_to_image" else {}
    why = media_plane.can_serve(_c(cap), {"prompt": "p", "size": "1080x1920", **extra})
    assert "makes 1024x1024, 1024x1536, 1536x1024, 1152x2048, 2048x1152, 864x1536 only" in why
    assert "1080x1920 is none of them" in why
    for size in SIZES:
        assert media_plane.can_serve(_c(cap), {"prompt": "p", "size": size, **extra}) == ""
    assert media_plane.can_serve(_c(cap), {"prompt": "p", **extra}) == "", "no size asked: the model's own"


def test_a_shape_is_only_ever_asked_as_one_of_its_own_sizes():
    c = _c("text_to_image")
    assert media_plane.aspect_size(c, "1:1") == "1024x1024"
    assert media_plane.aspect_size(c, "9:16") == "1152x2048"
    assert media_plane.aspect_size(c, "16:9") == "2048x1152"
    assert set(media_plane.aspects_of(c)) == {"1:1", "9:16", "16:9"}


def test_an_entry_with_no_size_list_keeps_its_floor_and_derived_frames():
    s45 = next(c for c in media_plane.capability("text_to_image")["candidates"]
               if c["model"] == "bytedance-seed/seedream-4.5")
    assert media_plane.sizes_of(s45) == []
    assert media_plane.aspect_size(s45, "1:1") == "1920x1920"


# ── the answers ────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cap", ["text_to_image", "image_to_image"])
def test_both_answers_are_read_as_one_finished_picture(cap):
    doc = {"created": 1, "data": [{"b64_json": B64}],
           "usage": {"input_tokens": 28, "output_tokens": 1372},
           "providerMetadata": {"gateway": {"cost": "0.0413"}}}
    body = json.dumps(doc).encode()
    parsed = media_plane.response_doc("application/json", body)
    tid, pay = media_plane.read_submit(_c(cap), 200, parsed)
    assert tid == "" and pay.data == PNG, "rendered inside the request: nothing to poll"
