"""Pictures through an OpenRouter connection: an instance with that one connection can make and edit them."""
from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media_plane  # noqa: E402

BASE = "https://openrouter.ai/api/v1"
MODELS = ["google/gemini-3.1-flash-lite-image", "google/gemini-nano-banana-3"]
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n picture").decode()


def _ours(cap):
    return [c for c in media_plane.capability(cap)["candidates"] if c["provider"] == "openrouter"]


@pytest.mark.parametrize("cap", ["text_to_image", "image_to_image"])
def test_the_request_asks_for_a_picture_in_openrouters_own_fields(cap):
    assert [c["model"] for c in _ours(cap)] == MODELS
    for c in _ours(cap):
        sub = media_plane.build_submit(c, BASE, {"prompt": "x", "size": "1344x768", "image": PNG, "image_mime": "image/png"})
        assert sub.url == f"{BASE}/chat/completions" and sub.body["model"] == c["model"]
        assert sub.body["modalities"] == ["image", "text"] and sub.body["image_config"] == {"aspect_ratio": "16:9"}
        assert "providerOptions" not in sub.body
        kinds = [part["type"] for part in sub.body["messages"][0]["content"]]
        assert kinds == (["text", "image_url"] if cap == "image_to_image" else ["text"])


def test_only_a_measured_price_is_quoted():
    quoted = {(cap, c["model"]): media_plane.estimated_usd(c, {"prompt": "x"}) for cap in ("text_to_image", "image_to_image") for c in _ours(cap)}
    assert quoted.pop(("text_to_image", "google/gemini-3.1-flash-lite-image")) == 0.034
    assert set(quoted.values()) == {None}


def test_vercels_request_keeps_its_own_fields():
    c = next(c for c in media_plane.capability("text_to_image")["candidates"] if c["provider"] == "vercel")
    body = media_plane.build_submit(c, "https://ai-gateway.vercel.sh/v1", {"prompt": "x", "size": "1344x768"}).body
    assert "modalities" not in body and "image_config" not in body and "providerOptions" in body
