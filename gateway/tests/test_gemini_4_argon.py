"""Gemini 4 Argon is retired (2026-12-01). Google's deprecation notice: from 2026-12-15 every
gemini-4-argon request is redirected to gemini-4-carbon, which has the same price ($4 / $20, cached
$0.20 per 1M from 2026-12-01), the same API, context window and tools. So argon is offered nowhere
here, and a request, a saved setup or a conversation that still names it runs on gemini-4-carbon, the
same redirect Google makes: the turn's served model and its bill say gemini-4-carbon.

(Argon was announced 2026-10-14 and served by Google AI Studio, OpenRouter and Vercel; TokenRouter and
LLMTR never listed it. Its measured rows stay in docs/support-matrix.md as the record.)"""
import asyncio
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402

ARGON, CARBON = "gemini-4-argon", "gemini-4-carbon"
HARNESS_TS = Path(__file__).resolve().parents[2] / "ui" / "src" / "lib" / "harness.ts"
ORG = "org_argon"


def test_argon_is_offered_nowhere():
    for p, table in gw._VENDOR_MODELS.items():
        assert ARGON not in table and not any("gemini-4-argon" in str(v) for v in table.values()), p
    assert ARGON not in gw._MODEL_ORDER
    for b, c in gw._MODEL_CATALOG.items():
        assert ARGON not in c["models"] and c.get("default") != ARGON, b
    assert not any(ARGON in gone for gone in gw._NOT_OFFERED.values())
    assert not any(ARGON in r for r in gw._CHANNEL_REFUSES.values())
    for t in (gw._OPENROUTER_RESLUG, gw._VERCEL_RESLUG, gw._TOKENROUTER_NO_CHANNEL, gw._VERCEL_NO_CHANNEL,
              gw._OPENROUTER_NO_CHANNEL):
        assert ARGON not in t
    if HARNESS_TS.exists():                       # the console's placeholder lists
        assert ARGON not in HARNESS_TS.read_text()


def test_its_successor_is_carbon_and_carbon_is_offered_where_argon_was_and_on_fast_agent():
    assert gw._RETIRED_MODELS == {ARGON: CARBON}
    assert gw._successor(ARGON) == CARBON and gw._successor(" Gemini-4-Argon ") == CARBON
    assert gw._successor(CARBON) == CARBON and gw._successor("gemini-3.8-flash") == "gemini-3.8-flash"
    assert gw._successor("") == "" and gw._successor(None) is None
    # every vendor that served argon serves carbon, by its own id
    assert gw._VENDOR_MODELS["google"][CARBON] == CARBON
    assert gw._VENDOR_MODELS["openrouter"][CARBON] == "google/gemini-4-carbon"
    assert gw._VENDOR_MODELS["vercel"][CARBON] == "google/gemini-4-carbon"
    # the 25 bases that offered argon, and fast-agent, where argon was off for its own answer (2026-10-27),
    # and zcode and jiuwenswarm (0.44.0) and fx (2026-12-09), which take kimi's list, and vimax, whose own column
    # passed it (2026-12-08)
    bases = {b for b, c in gw._MODEL_CATALOG.items() if CARBON in c["models"]}
    assert len(bases) == 33 and {"gemini", "fast-agent", "hermes", "opencode", "fx", "vimax", "dassi", "deeptutor", "tradingagents"} <= bases
    # the newest Gemini 4 ids lead the family on every base that offers the pro model
    for b, c in gw._MODEL_CATALOG.items():
        if "gemini-3.1-pro-preview" in c["models"]:
            gem = [m for m in c["models"] if m.startswith("gemini")]
            # gemini-helium (2026-12-19), the successor to gemini-4-hydrogen, leads it since, except on ViMax, which offers
            # only what its own column measured (only-reliable) and has not run helium yet
            lead = ["gemini-4-neon", "gemini-4-hydrogen", CARBON, "gemini-3.8-flash"]
            assert gem[:5] == ["gemini-helium", *lead] if b != "vimax" else gem[:4] == lead, (b, gem)


def test_a_request_for_argon_is_served_as_carbon():
    assert asyncio.run(gw._resolve_model_policy(ARGON, None, "gemini", ORG)) == CARBON
    assert asyncio.run(gw._resolve_model_policy("GEMINI-4-ARGON", {}, "hermes", ORG)) == CARBON
    # on fast-agent too, where argon itself was never offered again after 2026-10-27
    assert asyncio.run(gw._resolve_model_policy(ARGON, {"base": "fast-agent"}, "fast-agent", ORG)) == CARBON
    # other models are untouched
    assert asyncio.run(gw._resolve_model_policy("gemini-3.8-flash", None, "gemini", ORG)) == "gemini-3.8-flash"


def test_a_setup_saved_with_argon_runs_on_carbon(monkeypatch):
    hv = {"id": "chrn_argon", "base": "gemini", "default_model": ARGON}
    assert gw._harness_model_default(hv, "gemini") == CARBON
    assert asyncio.run(gw._resolve_model_policy("", hv, "gemini", ORG)) == CARBON

    async def _no_map():
        return {}

    async def _no_docs():
        return []
    monkeypatch.setattr(gw, "_effective_model_map", _no_map)
    monkeypatch.setattr(gw, "_integrations_doc", _no_docs)
    view = asyncio.run(gw._harness_models_view(hv, "gemini"))
    assert view["default"] == CARBON and view["fallback"] == CARBON
    ids = [m["id"] for m in view["models"]]
    assert ARGON not in ids and ids.count(CARBON) == 1
    assert next(m for m in view["models"] if m["id"] == CARBON)["default"]


def test_a_setup_write_naming_argon_is_not_refused(monkeypatch):
    # a client still sending argon is saved, and runs on carbon; a model no base offers is still refused
    asyncio.run(gw._require_offered_model(ORG, "gemini", ARGON))
    asyncio.run(gw._require_offered_model(ORG, "hermes", ARGON, previous="gpt-6.1-sol"))

    async def _no_map():
        return {}

    async def _no_docs():
        return []
    monkeypatch.setattr(gw, "_effective_model_map", _no_map)
    monkeypatch.setattr(gw, "_integrations_doc", _no_docs)
    with pytest.raises(Exception) as e:
        asyncio.run(gw._require_offered_model(ORG, "gemini", "gemini-2.5-flash"))
    assert getattr(e.value, "status_code", None) == 422


def test_a_turn_on_a_setup_saved_with_argon_runs_and_bills_as_carbon(monkeypatch):
    """The whole request path: POST /v1/responses on a setup whose saved model is gemini-4-argon hands
    the executor gemini-4-carbon, and the response object (what the turn record and the bill read)
    says gemini-4-carbon."""
    hv = {"id": "chrn_argon", "org": ORG, "base": "gemini", "default_model": ARGON}

    async def principal(request):
        return {"org": ORG, "member": "me@local"}

    async def _hv(hid):
        return dict(hv) if hid == hv["id"] else None

    async def _chain(org, backend, model):
        return [{"backend": backend}]

    captured: dict = {}

    async def _exec(tr, **kw):
        captured.update(kw)
        captured["translator_model"] = tr.model
        return "completed", [], {}

    monkeypatch.setattr(gw, "_principal", principal)
    monkeypatch.setattr(gw, "_response_in_reach", lambda p, rec: asyncio.sleep(0, True))
    monkeypatch.setattr(gw, "_harness_in_reach", lambda p: asyncio.sleep(0, True))
    monkeypatch.setattr(gw, "_harness_vertex", _hv)
    monkeypatch.setattr(gw, "_require_installed", lambda backend: None)
    monkeypatch.setattr(gw, "_resolve_chain", _chain)
    monkeypatch.setattr(gw, "_resp_execute", _exec)
    api = TestClient(gw.app)

    for asked in ({}, {"model": ARGON}):          # the setup's saved model, and a task naming argon
        captured.clear()
        r = api.post("/v1/responses", json={"input": "hi", "metadata": {"harness_id": hv["id"]}, **asked})
        assert r.status_code == 200, r.text
        assert captured.get("model_req") == CARBON, captured.get("model_req")
        assert captured.get("backend") == "gemini"
        assert captured.get("translator_model") == CARBON
        assert r.json().get("model") == CARBON
        rec = asyncio.run(gw._resp_get(r.json()["id"]))
        assert (rec or {}).get("model") == CARBON
