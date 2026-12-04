"""Pictures are made again (2026-12-04). Since 2026-12-03 TokenRouter answers its Gemini image routes not-found, or 200
with no image and bills for it, and Vercel AI Gateway no longer carries openai/gpt-image-1-mini, so most text-to-image
requests made nothing. What these pin:
  the Gemini image models and Seedream 5.5 are served through Vercel AI Gateway, ahead of the relay's copies, at the
  vendor's listed price per image; the relay's Gemini 2.5 (billed empties) and Vercel's gone gpt-image-1-mini stand down;
  an edit from a starting picture goes to Vercel's chat completions as the picture plus the words;
  the provider's own figure for a render (usage.cost, else Vercel's providerMetadata.gateway.cost) is what is read;
  a 200 with no picture in it is a failure, never a finished render.
"""
from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media_plane  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
VERCEL = "https://ai-gateway.vercel.sh/v1"


def _chain(cap):
    return media_plane.capability(cap)["candidates"]


def test_vercel_serves_the_image_models_first_at_their_listed_price():
    t2i = [(c["model"], c["provider"]) for c in _chain("text_to_image")][:3]
    assert t2i == [("google/gemini-3.1-flash-lite-image", "vercel"), ("google/gemini-2.5-flash-image", "vercel"),
                   ("bytedance/seedream-5.5", "vercel")]
    i2i = [(c["model"], c["provider"]) for c in _chain("image_to_image")][:2]
    assert i2i == [("google/gemini-2.5-flash-image", "vercel"), ("google/gemini-3.1-flash-lite-image", "vercel")]
    price = {(c["model"], c["provider"]): media_plane.estimated_usd(c, {"prompt": "x"}) for c in _chain("text_to_image")}
    assert price[("google/gemini-3.1-flash-lite-image", "vercel")] == 0.034
    assert price[("google/gemini-2.5-flash-image", "vercel")] == 0.039
    assert price[("bytedance/seedream-5.5", "vercel")] == 0.035
    assert all(c["accepts_input_image"] for c in _chain("image_to_image")[:2])


def test_the_routes_that_bill_for_nothing_or_are_gone_stand_down():
    down = {(c["model"], c["provider"]): media_plane.stood_down(c) for c in _chain("text_to_image")}
    assert "bills for it" in down[("google/gemini-2.5-flash-image", "tokenrouter")]
    assert "model_not_found" in down[("openai/gpt-image-1-mini", "vercel")]
    assert down[("google/gemini-3.1-flash-lite-image", "tokenrouter")] == "", "a free refusal stays in the chain"


def test_an_edit_goes_to_vercel_chat_completions_as_the_picture_and_the_words():
    c = _chain("image_to_image")[0]
    sub = media_plane.build_submit(c, VERCEL, {"prompt": "the same at sunset", "image": base64.b64encode(PNG).decode(),
                                               "image_mime": "image/png"})
    assert sub.url == f"{VERCEL}/chat/completions" and sub.body["model"] == "google/gemini-2.5-flash-image"
    parts = sub.body["messages"][0]["content"]
    assert parts[0] == {"type": "text", "text": "the same at sunset"}
    assert parts[1]["type"] == "image_url" and parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_the_picture_vercel_answers_is_read_and_its_cost_with_it():
    c = _chain("text_to_image")[0]
    doc = {"choices": [{"message": {"images": [{"type": "image_url", "image_url": {
        "url": "data:image/jpeg;base64," + base64.b64encode(PNG).decode()}}]}}],
           "usage": {"prompt_tokens": 18, "completion_tokens": 1120, "cost": 0.0340045}}
    _, pay = media_plane.read_submit(c, 200, doc)
    assert pay.data == PNG and pay.mime == "image/jpeg"
    assert media_plane.usage_usd(doc) == 0.0340045


def test_vercels_images_api_cost_is_read_from_its_provider_metadata():
    doc = {"data": [{"b64_json": "x"}], "usage": {"total_tokens": 0}, "providerMetadata": {"gateway": {"cost": 0.02}}}
    assert media_plane.usage_usd(doc) == 0.02
    assert media_plane.usage_usd({"providerMetadata": {"gateway": {"cost": "0.035"}}}) == 0.035
    for none in ({"usage": {"cost": True}}, {"data": []}, {"providerMetadata": {"gateway": {"cost": -1}}},
                 {"providerMetadata": {"gateway": {"cost": True}}}, {"providerMetadata": {"gateway": {"cost": "free"}}}):
        assert media_plane.usage_usd(none) is None, none


def test_a_200_with_no_picture_is_a_failure_never_a_finished_render():
    c = _chain("text_to_image")[0]
    with pytest.raises(media_plane.MediaEmpty):
        media_plane.read_submit(c, 200, {"choices": [{"message": {"content": "Here is your image!"}}],
                                         "usage": {"cost": 0.034}})
