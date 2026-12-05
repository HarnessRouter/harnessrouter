"""What an agent is told when a render billed and delivered nothing: whose account it may have been charged to.

It said "the provider answered with no video — 1 model has now billed for this one request and nothing further was
bought": a charge with no subject, and agents repeated it to the person as a charge to THEM. Every key a render runs on
here is the deployment's own, so what a billed attempt may have cost is on that provider's account. The sentence now
says so, naming the provider as a person knows it (_provider_brand), never by the catalog's id:
  "<err> — the render failed. Vercel AI Gateway may have charged your Vercel AI Gateway account for the attempt.
   Nothing further was bought; ask again if you want another attempt."
The chain advances once after a billed failure, so a request can bill on two models from two providers; then it names
both, in order. The provider each attempt billed on is written on the attempt when it bills. What stays as it was: the
provider's own sentence (on the attempt and in the message), how many models billed, and that nothing further was bought.
Every exit that says it is covered: the poll's billed failure (chain-chosen and named), its one advance failing at
the resubmit (the next model bills too, or the budget refuses it), the age-out of a finished file that never came
down, and the submit walk's billed end.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import media_plane  # noqa: E402

VERCEL = "Vercel AI Gateway may have charged your Vercel AI Gateway account for the attempt."
RELAY = "TokenRouter may have charged your TokenRouter account for the attempt."
TAIL = "Nothing further was bought; ask again if you want another attempt."
SAID = "the provider reported the render failed: content moderation"
PROVIDERS = {"vercel": {"api_key": "k", "base_url": "https://ai-gateway.vercel.sh/v1"},
             "tokenrouter": {"api_key": "k", "base_url": "https://relay.example/v1"},
             "elevenlabs": {"api_key": "k", "base_url": "https://api.elevenlabs.io/v1"}}


def _job(provider="vercel", model="bytedance/seedance-2.5", **kw):
    return {"id": "mjob_w", "capability": "text_to_video", "model": model, "provider": provider,
            "provider_task_id": "op", "org": "org.x", "harness": "h1", "session": "hsess_x", "entry": "mcp.media",
            "status": "running", "usd": 0.51, "params": {"prompt": "a cat", "seconds": 5}, "attempts": [],
            "advances": 0, "billed_usd": 0.0, "created_at": time.time() * 1000, "poll_backoff_s": 20, **kw}


@pytest.fixture
def quiet(monkeypatch):
    async def nothing(j):
        return None

    async def providers():
        return PROVIDERS

    monkeypatch.setattr(app, "_media_job_save", nothing)
    monkeypatch.setattr(app, "_media_element_failed", nothing)
    monkeypatch.setattr(app, "_media_providers", providers)
    monkeypatch.setattr(app, "_media_quarantine", {})
    return app


def _billed(provider, model="m", err=SAID):
    return {"model": model, "error": err, "billed": True, "provider": provider}


def test_the_words_never_name_a_charge_without_saying_whose(quiet):
    one = app._media_billed_out(SAID, [_billed("vercel")])
    assert one == f"{SAID} — the render failed. {VERCEL} {TAIL}"
    assert app._media_billed_out(SAID, [_billed("elevenlabs")]).endswith(
        "the render failed. ElevenLabs may have charged your ElevenLabs account for the attempt. " + TAIL)
    # a candidate refused at submit cost nothing and is not counted or named
    free = {"model": "kling-v3", "error": "HTTP 400", "provider": "tokenrouter"}
    assert app._media_billed_out(SAID, [free, _billed("vercel")]) == one
    for said in (one, app._media_billed_out(SAID, [_billed("tokenrouter"), _billed("vercel")])):
        assert "now billed" not in said and "the provider charged" not in said.lower()
        assert "HarnessRouter" not in said, "this deployment charges nothing; only the provider's account is named"
        assert " vercel " not in said and "tokenrouter" not in said, "never the catalog's provider id"


def test_a_billed_poll_failure_that_cannot_advance_names_the_provider_it_ran_on(quiet):
    job = _job("tokenrouter", "kling-v3", advances=app._MEDIA_MAX_ADVANCES)
    asyncio.run(app._media_job_billable_failure(job, SAID, app._MediaBudget().for_job(job)))
    assert job["status"] == "failed" and job["error"] == f"{SAID} — the render failed. {RELAY} {TAIL}"
    assert job["attempts"][-1] == {"model": "kling-v3", "error": SAID, "billed": True, "provider": "tokenrouter"}


def test_a_billed_poll_failure_on_a_named_model_names_the_provider_it_ran_on(quiet):
    job = _job(params={"prompt": "a cat", "seconds": 5, "requested_model": "bytedance/seedance-2.5"})
    asyncio.run(app._media_job_billable_failure(job, SAID, app._MediaBudget().for_job(job)))
    assert job["status"] == "failed" and job["error"].startswith(SAID)
    assert job["error"].endswith(f"so no other model was tried — the render failed. {VERCEL} {TAIL}")
    assert job["attempts"][-1]["provider"] == "vercel" and job["attempts"][-1]["error"] == SAID


@pytest.mark.parametrize("provider,model,want", [("vercel", "bytedance/seedance-2.5", VERCEL),
                                                 ("tokenrouter", "kling-v3", RELAY)])
def test_a_finished_file_that_never_came_down_ages_out_in_the_same_words(quiet, provider, model, want):
    job = _job(provider, model, last_poll="fetch_failed",
               created_at=(time.time() - media_plane.JOB_MAX_S - 10) * 1000)
    asyncio.run(app._media_job_stalled(job, back_off=True))
    assert job["status"] == "failed"
    assert job["error"] == f"the finished file could not be fetched — the render failed. {want} {TAIL}"
    assert job["attempts"] == [{"model": model, "error": "the finished file could not be fetched", "billed": True,
                                "provider": provider}]


def _empty_submits(monkeypatch, seen):
    """Every submit answers 200 with nothing in it, which bills. The budget is claimed as `_media_call` claims it, so
    the walk stops where a real one would."""
    async def empty(cand, prov, params, budget):
        stopped = budget.claim()
        if stopped:
            raise app._MediaSpent(stopped)
        seen.append((cand["model"], cand["provider"]))
        raise media_plane.MediaEmpty(f"{cand['provider']} answered 200 with nothing in it")

    monkeypatch.setattr(app, "_media_call", empty)


@pytest.mark.parametrize("cap,connected,want", [
    ("text_to_music", ("elevenlabs",),
     "the render failed. ElevenLabs may have charged your ElevenLabs account for the attempt. "),
    ("text_to_image", ("vercel",),
     "the render failed on 2 models. Vercel AI Gateway may have charged your Vercel AI Gateway account for both "
     "attempts. "),
], ids=["one-model", "two-models-one-provider"])
def test_the_submit_walks_billed_end_says_whose_account(quiet, monkeypatch, cap, connected, want):
    seen: list = []
    _empty_submits(monkeypatch, seen)
    providers = {p: PROVIDERS[p] for p in connected}
    with pytest.raises(app._MediaNoModel) as e:
        asyncio.run(app._media_chain(cap, {"prompt": "x", "seconds": 10}, providers, app._MediaBudget()))
    assert e.value.text.endswith(" — " + want + TAIL), e.value.text
    assert [(a["model"], a["provider"]) for a in e.value.attempts if a.get("billed")] == seen
    assert all(a["error"].endswith("answered 200 with nothing in it") for a in e.value.attempts)


def test_a_walk_that_billed_on_two_providers_names_both_in_order(quiet, monkeypatch):
    seen: list = []
    _empty_submits(monkeypatch, seen)
    providers = {p: PROVIDERS[p] for p in ("vercel", "elevenlabs")}
    with pytest.raises(app._MediaNoModel) as e:
        asyncio.run(app._media_chain("text_to_speech", {"prompt": "hello"}, providers, app._MediaBudget()))
    assert [p for _m, p in seen] == ["vercel", "elevenlabs"]
    assert e.value.text.endswith(
        " — the render failed on 2 models. Vercel AI Gateway may have charged your Vercel AI Gateway account for the "
        "first attempt, and ElevenLabs your ElevenLabs account for the second. " + TAIL), e.value.text


def test_a_job_that_advanced_to_another_provider_and_failed_again_names_both(quiet, monkeypatch):
    """The poll path's one advance: a billed failure on Vercel moves the job to the relay's next model, and when that
    one bills and fails too, the request ends naming both providers in the order they billed."""
    async def started(cand, prov, params, budget):
        return "t2", None, {}

    monkeypatch.setattr(app, "_media_call", started)
    job = _job()
    assert asyncio.run(app._media_job_billable_failure(job, SAID, app._MediaBudget().for_job(job))) is True
    assert job["status"] == "running" and job["provider"] == "tokenrouter" and job["advances"] == 1
    relay_said = "the relay reported FAILURE: upstream timeout"
    assert asyncio.run(app._media_job_billable_failure(job, relay_said, app._MediaBudget().for_job(job))) is False
    assert job["status"] == "failed"
    assert job["error"] == (
        f"{relay_said} — the render failed on 2 models. Vercel AI Gateway may have charged your Vercel AI Gateway "
        f"account for the first attempt, and TokenRouter your TokenRouter account for the second. {TAIL}")
    assert [(a["provider"], a["error"]) for a in job["attempts"]] == [("vercel", SAID), ("tokenrouter", relay_said)]


def test_an_advance_whose_next_model_also_bills_and_gives_nothing_names_both(quiet, monkeypatch):
    """The poll's one advance can fail at the resubmit itself: the next model answers 200 with nothing, which bills.
    The request ends there, in the same sentence, over both billed attempts."""
    seen: list = []
    _empty_submits(monkeypatch, seen)
    job = _job()
    assert asyncio.run(app._media_job_billable_failure(job, SAID, app._MediaBudget().for_job(job))) is False
    assert [p for _m, p in seen] == ["tokenrouter"] and job["status"] == "failed"
    assert job["error"] == (
        f"{SAID} — the render failed on 2 models. Vercel AI Gateway may have charged your Vercel AI Gateway account "
        f"for the first attempt, and TokenRouter your TokenRouter account for the second. {TAIL}")
    assert [(a["provider"], a["error"]) for a in job["attempts"]] == [
        ("vercel", SAID), ("tokenrouter", "tokenrouter answered 200 with nothing in it")]


def test_an_advance_the_budget_refuses_names_only_what_billed(quiet, monkeypatch):
    """The request has made every submit it may make, so the advance is refused before anything is sent: the next
    model is not bought, and the sentence covers the one attempt that billed."""
    sent: list = []

    def handler(request):
        sent.append(str(request.url))
        return httpx.Response(200, json={"id": "t9"})

    monkeypatch.setattr(app, "_media_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    request = app._MediaBudget()
    request.submits = app._MEDIA_MAX_SUBMITS
    job = _job()
    assert asyncio.run(app._media_job_billable_failure(job, SAID, request.for_job(job))) is False
    assert sent == [], "the refused advance sent nothing"
    assert job["status"] == "failed" and job["error"] == f"{SAID} — the render failed. {VERCEL} {TAIL}"
    assert [(a["provider"], a["billed"]) for a in job["attempts"]] == [("vercel", True)]
