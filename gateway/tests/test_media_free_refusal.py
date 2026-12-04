"""A video render the provider refused before making it, and charged nothing for, is a refusal, not a billed failure.

Vercel ends a video render its provider turned away as `status: error`, with the provider's own sentence beside it:
Seedance's "the input image 'content[1]' may contain real person", or "the output ratio follows the first-frame image".
Its usage log carries those requests at $0, or not at all. Each one was read as a render that had billed:
  - the agent was told the request had billed, so it told the person they had been charged when nothing was;
  - the model was stood down for every caller of this gateway, so one person's photo switched it off for everybody
    else's shots too;
  - the catalog's estimate was banked as money spent;
  - and the chain then went on to buy the next model's render of the very request that had been refused.
What these pin: a Vercel video render that ends `error` and reports no cost above nothing is refused, not billed. The
job ends failed, the attempt says billed False, nothing is banked, the model stays up, nothing more is submitted (named
model or not), and the agent reads the provider's reason and that nothing was charged. A reported cost, any other
ending and the relay's renders keep the billed path.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import media_plane  # noqa: E402

VERCEL = "https://ai-gateway.vercel.sh/v1"
RELAY = "https://relay.example/v1"
SEEDANCE = "bytedance/seedance-2.5"
REAL = "The request failed because the input image 'content[1]' may contain real person. Request id: 0217x"
B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
SID = "hsess" + "cd34" * 8
PROVIDERS = {"vercel": {"api_key": "k", "base_url": VERCEL, "byok": False},
             "tokenrouter": {"api_key": "k", "base_url": RELAY, "byok": False}}


def _cand(cap, model, provider):
    for c in media_plane.capability(cap)["candidates"]:
        if c["model"] == model and c["provider"] == provider:
            return c
    raise AssertionError(f"{model} on {provider} is not in {cap}")


def _error(cost=None):
    doc = {"status": "error", "error": {"message": REAL}, "response": {}, "providerMetadata": {}}
    if cost is not None:
        doc["providerMetadata"] = {"gateway": {"cost": cost}}
    return doc


def _job(named: bool = False) -> dict:
    """A Seedance job started from a picture, as the start left it. Seedance is the last of image_to_video's models, so
    with both providers connected the two Kling models are still untried: an advance would have somewhere to go."""
    params = {"prompt": "she turns and smiles", "seconds": 5, "image": B64, "image_mime": "image/png"}
    if named:
        params["requested_model"] = SEEDANCE
    return {"id": "mjob_r", "capability": "image_to_video", "model": SEEDANCE, "provider": "vercel",
            "provider_task_id": json.dumps({"id": "op1"}), "org": "org.x", "harness": "h1", "session": SID,
            "entry": "mcp.media", "status": "running", "usd": 0.51254, "params": params, "attempts": [],
            "advances": 0, "billed_usd": 0.0, "element_id": "el1", "created_at": time.time() * 1000,
            "poll_backoff_s": 20}


def _wire(monkeypatch, doc, stub_billable: bool) -> dict:
    """Every provider request goes through one client: the Vercel poll answers `doc`, and anything else (a submit to
    the relay, which only a chain advance would make) is recorded and answered with a task id."""
    seen: dict = {"requests": [], "saved": [], "failed_el": [], "billable": []}

    def handler(request):
        seen["requests"].append((request.method, str(request.url)))
        if str(request.url).startswith("https://ai-gateway.vercel.sh/"):
            return httpx.Response(200, json=doc)
        tid = f"t{len(seen['requests'])}"
        return httpx.Response(200, json={"id": tid, "task_id": tid, "object": "video"})

    async def providers():
        return PROVIDERS

    async def save(j):
        seen["saved"].append(dict(j))

    async def element_failed(j):
        seen["failed_el"].append(j["id"])

    monkeypatch.setattr(app, "_media_providers", providers)
    monkeypatch.setattr(app, "_media_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(app, "_media_job_save", save)
    monkeypatch.setattr(app, "_media_element_failed", element_failed)
    monkeypatch.setattr(app, "_media_quarantine", {})
    if stub_billable:
        async def billable(j, err, budget):
            seen["billable"].append(err)
            j.update({"status": "failed", "error": err})
            return False
        monkeypatch.setattr(app, "_media_job_billable_failure", billable)
    return seen


def _poll(monkeypatch, doc, job=None, stub_billable=True):
    seen = _wire(monkeypatch, doc, stub_billable)
    return asyncio.run(app._media_job_poll(job or _job(), app._MediaBudget())), seen


# ── the reader ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_vercel_error_with_no_cost_is_a_refusal_that_charged_nothing():
    c = _cand("image_to_video", SEEDANCE, "vercel")
    assert media_plane.refused_unbilled(c, _error()) is True
    assert media_plane.refused_unbilled(c, _error(cost=0)) is True
    assert media_plane.refused_unbilled(c, _error(cost="0.0")) is True
    assert media_plane.refused_unbilled(c, dict(_error(), status="ERROR")) is True
    assert media_plane.refused_unbilled(_cand("text_to_video", SEEDANCE, "vercel"), _error()) is True


def test_a_reported_cost_or_any_other_ending_keeps_the_billed_path():
    c = _cand("image_to_video", SEEDANCE, "vercel")
    assert media_plane.refused_unbilled(c, _error(cost=0.51)) is False, "a reported cost means it billed"
    assert media_plane.refused_unbilled(c, dict(_error(), usage={"cost": 0.51})) is False, "reported the other way"
    for st in ("failed", "cancelled", "canceled", "completed", "pending", ""):
        assert media_plane.refused_unbilled(c, dict(_error(), status=st)) is False, st
    assert media_plane.refused_unbilled(c, None) is False
    assert media_plane.refused_unbilled(c, b"\x00\x00") is False
    relay = _cand("image_to_video", "kling-v3", "tokenrouter")
    assert media_plane.refused_unbilled(relay, {"data": {"status": "FAILURE", "message": "nope"}}) is False
    assert media_plane.refused_unbilled(relay, _error()) is False, "only the Vercel video shape is read this way"


# ── the poll ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_refused_render_ends_failed_with_nothing_charged_and_the_model_stays_up(monkeypatch):
    out, seen = _poll(monkeypatch, _error())
    assert not seen["billable"], "a refusal that charged nothing is not a billed failure"
    assert out["status"] == "failed" and seen["saved"] and seen["failed_el"] == ["mjob_r"]
    assert float(out.get("billed_usd") or 0) == 0, "nothing is banked for money nobody spent"
    assert out["attempts"] == [{"model": SEEDANCE, "error": out["attempts"][-1]["error"], "billed": False}]
    assert "may contain real person" in out["attempts"][-1]["error"]
    assert SEEDANCE not in app._media_quarantine, "one person's picture never stands the model down for everyone"
    assert out["error"].startswith("The provider refused this render before making it, and nothing was charged.")
    assert "may contain real person" in out["error"] and "ask for another model" in out["error"]
    assert "billed" not in out["error"]
    assert int(out.get("advances") or 0) == 0
    assert len(seen["requests"]) == 1, "the one poll and nothing more"

    reported = []
    monkeypatch.setattr(app, "_report_usage", lambda *a, **k: reported.append((a, k)))
    app._media_meter_once({k: v for k, v in out.items() if k != "metered"})
    assert not reported, "a refusal meters nothing"


def test_a_vercel_error_that_reports_a_cost_is_billed_as_before(monkeypatch):
    """The billed path, unchanged, and the control for the test below: through the same wiring, a render that reports
    a cost is billed, stood down, banked, and the chain buys its one next model."""
    assert media_plane.refused_unbilled(_cand("image_to_video", SEEDANCE, "vercel"), _error(cost=0.51)) is False
    out, seen = _poll(monkeypatch, _error(cost=0.51), stub_billable=False)
    assert out["attempts"][0] == {"model": SEEDANCE, "error": out["attempts"][0]["error"], "billed": True,
                                  "provider": "vercel"}
    assert "may contain real person" in out["attempts"][0]["error"]
    assert SEEDANCE in app._media_quarantine and out["billed_usd"] == 0.51254
    submits = [u for _m, u in seen["requests"][1:]]
    assert submits == [f"{RELAY}/video/generations"] and out["model"] == "kling-v3" and out["advances"] == 1


@pytest.mark.parametrize("named", [False, True], ids=["chain-chose", "named"])
def test_a_free_refusal_submits_nothing_more_named_model_or_not(monkeypatch, named):
    """The open-source chain advances once after a render that billed (_media_job_resubmit). A refusal that billed
    nothing must never let it buy or submit another candidate: the job is terminal at the refusal."""
    out, seen = _poll(monkeypatch, _error(), job=_job(named=named), stub_billable=False)
    assert seen["requests"][0][1].endswith("/v4/ai/video-model/status")
    after = seen["requests"][1:]
    assert after == [], f"submitted after the refusal: {after}"
    assert out["status"] == "failed" and out["model"] == SEEDANCE and out["provider"] == "vercel"
    assert out["provider_task_id"] == json.dumps({"id": "op1"}), "no new task was started"
    assert int(out.get("advances") or 0) == 0 and [a["billed"] for a in out["attempts"]] == [False]
    assert SEEDANCE not in app._media_quarantine and float(out.get("billed_usd") or 0) == 0
    assert "nothing was charged" in out["error"]


# ── what the agent reads ───────────────────────────────────────────────────────────────────────────────────────────────
def test_check_jobs_shows_the_refusal_and_that_it_was_not_billed(monkeypatch):
    seen = _wire(monkeypatch, _error(), stub_billable=False)
    start = _job()

    async def get(jid):
        return dict(start) if jid == start["id"] else None

    async def live(j):
        return True

    monkeypatch.setattr(app, "_media_job_get", get)
    monkeypatch.setattr(app, "_media_job_live", live)
    res = asyncio.run(app._media_tool_call("check_jobs", {"job_ids": [start["id"]]}, "h1", SID, "org.x", "mcp.media"))
    assert not res["isError"]
    row = json.loads(res["content"][0]["text"])["jobs"][0]
    assert row["status"] == "failed" and row["model"] == SEEDANCE
    assert "nothing was charged" in row["error"] and "may contain real person" in row["error"]
    assert [a["billed"] for a in row["attempts"]] == [False]
    assert len(seen["requests"]) == 1
    # and read back off the store, as a reload or the app's jobs route reads it
    back = app._media_job_out({"id": start["id"], **app._media_job_props(seen["saved"][-1])})
    assert back["status"] == "failed" and back["billed_usd"] == 0.0 and back["advances"] == 0
    assert [a["billed"] for a in back["attempts"]] == [False] and "nothing was charged" in back["error"]
