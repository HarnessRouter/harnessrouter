"""Nano Banana 3 makes pictures and edits through Vercel AI Gateway (2026-12-11).

Google released Nano Banana 3 (google/gemini-nano-banana-3) on 2026-12-08. It takes 9-12 s a picture where the chain's
head takes about 4, and an image here is almost always a frame on the way to a video, so it sits SECOND in both chains
and never at the head: it is the quality pick for a cover or an edit that must keep a character, reached by naming it.
What these pin:
  it is second in text_to_image and image_to_image, on Vercel, and the head of each chain is unchanged;
  its estimate before the call is Google's list for a 1K picture with its thinking and a prompt ($0.043), plus one
  starting picture for an edit ($0.045);
  it is told the shape (9:16 for a tall size) and never a background: Vercel refused a transparent ask before any call;
  an edit goes to Vercel's chat completions as the words and the picture, under the model's own id;
  the cost Vercel reports for the render is what is read.
"""
from __future__ import annotations

import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media_plane  # noqa: E402

NB3 = "google/gemini-nano-banana-3"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
VERCEL = "https://ai-gateway.vercel.sh/v1"


def _chain(cap):
    return media_plane.capability(cap)["candidates"]


def _nb3(cap):
    return next(c for c in _chain(cap) if c["model"] == NB3)


def test_it_is_second_in_both_chains_on_vercel_and_never_the_head():
    for cap, head in (("text_to_image", "google/gemini-3.1-flash-lite-image"),
                      ("image_to_image", "google/gemini-2.5-flash-image")):
        chain = _chain(cap)
        assert chain[0]["model"] == head, f"{cap}: the frame default is unchanged"
        assert (chain[1]["model"], chain[1]["provider"]) == (NB3, "vercel"), cap
        assert [c["provider"] for c in chain if c["model"] == NB3] == ["vercel", "openrouter"], cap
        assert chain[1]["verification"] == "verified" and chain[1]["quota_measured"] is True


def test_its_estimate_is_googles_list_for_a_1k_picture_with_its_thinking():
    assert media_plane.estimated_usd(_nb3("text_to_image"), {"prompt": "x"}) == 0.043
    assert media_plane.estimated_usd(_nb3("image_to_image"), {"prompt": "x"}) == 0.045
    assert _nb3("text_to_image")["accepts_input_image"] is False
    assert _nb3("image_to_image")["accepts_input_image"] is True


def test_it_is_told_the_shape_and_never_a_background():
    for cap in ("text_to_image", "image_to_image"):
        c = _nb3(cap)
        assert media_plane.image_aspect(c, {"size": "768x1344"}) == "9:16"
        sub = media_plane.build_submit(c, VERCEL, {"prompt": "x", "size": "768x1344",
                                                   "image": base64.b64encode(PNG).decode()})
        assert sub.body["model"] == NB3
        assert sub.body["providerOptions"] == {"google": {"imageConfig": {"aspectRatio": "9:16"}}}
        assert "background" not in c["params"] and "background" not in str(sub.body)


def test_an_edit_goes_to_vercel_chat_completions_as_the_words_and_the_picture():
    sub = media_plane.build_submit(_nb3("image_to_image"), VERCEL,
                                   {"prompt": "the same at sunset", "image": base64.b64encode(PNG).decode(),
                                    "image_mime": "image/png"})
    assert sub.url == f"{VERCEL}/chat/completions" and sub.body["model"] == NB3
    parts = sub.body["messages"][0]["content"]
    assert parts[0] == {"type": "text", "text": "the same at sunset"}
    assert parts[1]["type"] == "image_url" and parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_the_cost_vercel_reports_for_the_render_is_read():
    doc = {"choices": [{"message": {"images": [{"type": "image_url", "image_url": {
        "url": "data:image/png;base64," + base64.b64encode(PNG).decode()}}]}}],
           "usage": {"prompt_tokens": 512, "completion_tokens": 2245, "cost": 0.0402}}
    _, pay = media_plane.read_submit(_nb3("text_to_image"), 200, doc)
    assert pay.data == PNG and pay.mime == "image/png"
    assert media_plane.usage_usd(doc) == 0.0402
