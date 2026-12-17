"""A video is priced by its length on each vendor's own terms.

Before: Seedance (Vercel) was quoted every clip at the flat $0.5182759 one 5 s clip measured, MiniMax every clip at its
6 s price, Kling v3 every clip at its 15 s price ($1.68, so a 5 s clip at three times its cost) and HappyHorse at a flat
$1.00. A self-hosted deployment bills nothing, but these figures are what list_capabilities shows an agent planning a film
and what a job records, so they must be the vendor's. What these pin:
  Seedance per rendered second (Vercel's token price at 480p), MiniMax per its two listed lengths, Kling v3 per second at
  the relay's measured rate, HappyHorse per second at Alibaba's list; an unlisted length has no price;
  models with no known price stay unpriced;
  list_capabilities quotes the price of the length it was asked about;
  a named Seedance job whose render failed after it billed is never resubmitted to another model (#836).
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import media_plane  # noqa: E402


def _c(cap: str, model: str) -> dict:
    return next(c for c in media_plane.capability(cap)["candidates"] if c["model"] == model)


@pytest.mark.parametrize("cap,model,secs,usd", [
    ("text_to_video", "bytedance/seedance-2.5", 5, 0.51254),
    ("text_to_video", "bytedance/seedance-2.5", 10, 1.02508),
    ("image_to_video", "bytedance/seedance-2.5", 8, 0.820064),
    ("text_to_video", "minimax/minimax-h3-max", 5, 0.40),
    ("text_to_video", "minimax/minimax-h3", 10, 0.80),
    ("image_to_video", "minimax/minimax-h3-max", 15, 1.20),
    ("image_to_video", "minimax/minimax-h3", 4, 0.32),
    ("text_to_video", "kling-v3", 5, 0.56),
    ("text_to_video", "kling-v3", 15, 1.68),
    ("image_to_video", "kling-v3", 10, 1.12),
    ("text_to_video", "happyhorse-1.0-t2v", 4, 0.95),
])
def test_a_clip_is_priced_by_its_length_on_the_vendors_terms(cap, model, secs, usd):
    assert media_plane.estimated_usd(_c(cap, model), {"seconds": secs}) == pytest.approx(usd, abs=1e-6)


def test_no_flat_price_is_left_on_a_video_model_and_an_unlisted_length_has_none():
    for cap in ("text_to_video", "image_to_video"):
        for c in media_plane.capability(cap)["candidates"]:
            assert "usd" not in c, f"{c['model']} still carries one flat price for every length"
    # a vendor that lists clip lengths (MiniMax Hailuo 2.3 had 6 s and 10 s): an unlisted length has no price
    listed = {"model": "x", "quota_measured": True, "usd_by_duration": {"6": 0.28, "10": 0.56}}
    assert media_plane.estimated_usd(listed, {"seconds": 8}) is None
    assert media_plane.estimated_usd(listed, {"seconds": 10}) == 0.56
    assert media_plane.estimated_usd(_c("text_to_video", "kling-v3"), {}) is None
    assert media_plane.estimated_usd(_c("text_to_video", "kling-v3"), {"seconds": True}) is None
    for m in ("dreamina-seedance-2-5-hc", "kling-v2-6"):
        assert media_plane.estimated_usd(_c("text_to_video", m), {"seconds": 5}) is None, "unpriced stays unpriced"


def test_a_model_priced_per_unit_is_untouched():
    """Images and speech keep their one measured price: only video is priced by length."""
    for cap in ("text_to_image", "text_to_speech"):
        for c in media_plane.capability(cap)["candidates"]:
            if c.get("quota_measured") and isinstance(c.get("usd"), (int, float)):
                assert media_plane.estimated_usd(c) == float(c["usd"])
                assert media_plane.estimated_usd(c, {"seconds": 7}) == float(c["usd"])


def test_list_capabilities_quotes_the_length_it_was_asked_about(monkeypatch):
    """The discovery rows price the probe's seconds: a 4 s Seedance shot is not quoted at a 6 s price."""
    rows = app._media_video_models("text_to_video", {"seconds": 4.0},
                                   {"vercel": {"api_key": "k", "base_url": "https://ai-gateway.vercel.sh/v1"}})
    seedance = next(r for r in rows if r["model"] == "bytedance/seedance-2.5")
    assert seedance["available"] and seedance["estimated_usd_per_unit"] == pytest.approx(0.102508 * 4, abs=1e-6)


def test_a_named_seedance_jobs_billed_failure_never_reaches_another_model(monkeypatch):
    """A named job is that model or a failure (#836): a Seedance image-to-video render that billed and then failed is
    not handed to Kling, which is next in the chain."""
    asked: list = []

    async def call(*a, **k):
        asked.append(a)
        return "t", None, {}
    monkeypatch.setattr(app, "_media_call", call)
    job = {"id": "mjob_x", "capability": "image_to_video", "model": "bytedance/seedance-2.5", "provider": "vercel",
           "org": "o", "usd": 0.51254, "advances": 0, "attempts": [], "billed_usd": 0.0,
           "params": {"prompt": "p", "seconds": 5, "requested_model": "bytedance/seedance-2.5"}}
    moved = asyncio.run(app._media_job_billable_failure(job, "the render failed upstream", app._MediaBudget()))
    assert moved is False and asked == []
    assert "bytedance/seedance-2.5 was the model this request named, so no other model was tried" in job["error"]
