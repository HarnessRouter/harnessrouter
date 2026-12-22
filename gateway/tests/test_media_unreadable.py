"""A render that nothing can check any more ends past the age every job gets, instead of "rendering" forever.

A poll opens by finding the job's model in the catalog and the connection it was started on. When either is gone (the
model left the catalog; the connection was removed or lost its key), the poll put the job off a minute and returned:
the one exit of the poll that never asked the job's age. So such a job stayed "running" for good, re-saved every
minute by the sweeper, and its placeholder rendered forever. On the hosted service, four videos stayed so for 16 hours.

What these pin:
  - past media_plane.JOB_MAX_S, such a job ends: failed, its placeholder failed, the attempt written down as billed on
    the provider it ran on (the submit answered, which is the only evidence that it billed) and its cost banked;
  - the model is NOT stood down: nothing says it failed, only that it could no longer be asked;
  - the words say why (the connection, or the model) and whose account may have been charged, in the sentence every
    billed failure ends in, naming the provider as a person knows it;
  - under the age limit it is put off a minute and stays running, as before, so a blip in reading the connections
    never ends a render; and once the same job is past the age, it ends.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import media_plane  # noqa: E402

TAIL = "Nothing further was bought; ask again if you want another attempt."
CONNECTION_GONE = ("This render could no longer be checked, because the connection it was started with is no longer "
                   "available")
MODEL_GONE = "This render could no longer be checked, because the model it was started with is no longer offered"


def _old_ms() -> float:
    return (time.time() - media_plane.JOB_MAX_S - 600) * 1000


def _job(**kw):
    return {"id": "mjob_unreadable1", "session": "hsess_u", "harness": "h1", "entry": "mcp.media",
            "capability": "text_to_video", "model": "bytedance/seedance-2.5", "provider": "vercel",
            "provider_task_id": "t1", "status": "running", "usd": 0.5182759, "billed_usd": 0.0, "metered": "",
            "created_at": _old_ms(), "next_poll_at": 0, "element_id": "el_1", "attempts": [], "advances": 0, **kw}


@pytest.fixture
def plane(monkeypatch):
    st = {"saved": [], "failed": [], "providers": {}}

    async def providers():
        return st["providers"]

    async def save(job):
        st["saved"].append(dict(job))

    async def failed(job):
        st["failed"].append(job.get("element_id"))

    def no_poll():
        raise AssertionError("a job with nothing to check it with was polled")

    monkeypatch.setattr(app, "_media_providers", providers)
    monkeypatch.setattr(app, "_media_job_save", save)
    monkeypatch.setattr(app, "_media_element_failed", failed)
    monkeypatch.setattr(app, "_media_client", no_poll)
    monkeypatch.setattr(app, "_media_quarantine", {})
    return st


def _poll(job):
    return asyncio.run(app._media_job_poll(job, app._MediaBudget()))


def test_an_old_job_whose_connection_is_gone_ends_failed_without_standing_the_model_down(plane):
    # Other providers are connected; the one this job was started on is not.
    plane["providers"] = {"tokenrouter": {"api_key": "k", "base_url": "https://relay.example/v1"}}
    out = _poll(_job())
    assert out["status"] == "failed", "it stayed running for good"
    assert plane["failed"] == ["el_1"], "its placeholder kept rendering"
    assert plane["saved"][-1]["status"] == "failed"
    assert out["attempts"] == [{"model": "bytedance/seedance-2.5", "error": CONNECTION_GONE, "billed": True,
                                "provider": "vercel"}]
    assert out["billed_usd"] == pytest.approx(0.5182759)
    assert "bytedance/seedance-2.5" not in app._media_quarantine, "the model was switched off for every request"
    assert out["error"] == (f"{CONNECTION_GONE} — the render failed. Vercel AI Gateway may have charged your Vercel AI "
                            f"Gateway account for the attempt. {TAIL}")


def test_an_old_job_whose_model_left_the_catalog_ends_failed_and_says_so(plane):
    plane["providers"] = {"tokenrouter": {"api_key": "k", "base_url": "https://relay.example/v1"}}
    out = _poll(_job(model="retired/video-model-1", provider="tokenrouter"))
    assert out["status"] == "failed", "it stayed running for good"
    assert plane["failed"] == ["el_1"], "its placeholder kept rendering"
    assert out["attempts"] == [{"model": "retired/video-model-1", "error": MODEL_GONE, "billed": True,
                                "provider": "tokenrouter"}]
    assert out["billed_usd"] == pytest.approx(0.5182759)
    assert app._media_quarantine == {}, "a model was switched off for every request"
    assert out["error"] == (f"{MODEL_GONE} — the render failed. TokenRouter may have charged your TokenRouter account "
                            f"for the attempt. {TAIL}")


def test_a_young_job_with_nothing_to_check_it_waits_a_minute_and_ends_once_past_the_age(plane):
    job = _job(created_at=time.time() * 1000 - 60_000)
    out = _poll(job)
    assert out["status"] == "running" and plane["failed"] == []
    assert out["next_poll_at"] / 1000 - time.time() == pytest.approx(60, abs=5)
    assert out["attempts"] == [] and out["billed_usd"] == 0.0 and app._media_quarantine == {}
    # The same job, once it is past the age every job gets.
    out["created_at"] = _old_ms()
    out = _poll(out)
    assert out["status"] == "failed", "past the age it was put off again, and would be for good"
    assert plane["failed"] == ["el_1"] and out["error"].startswith(CONNECTION_GONE + " — the render failed.")


def test_every_failure_a_provider_names_reaches_the_agent():
    """A validation error's list is said in full, not its first three."""
    import media_plane
    detail = [{"loc": ["body", f"field_{i}"], "msg": f"must be >= {i}"} for i in range(6)]
    said = media_plane.provider_message({"detail": detail}, 422)
    assert all(f"body.field_{i}: must be >= {i}" in said for i in range(6))
