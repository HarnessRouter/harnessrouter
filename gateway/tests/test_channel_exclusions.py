"""A model a channel cannot run as itself is off that channel's table, so the effective map routes it to
one that can: Google answers gemini-3.7-flash with gemini-3.8-flash (measured 2026-10-08). It stays
served elsewhere. Vercel garbled nemotron-3.5-lightning's tool arguments the same day and was off for it
until 2026-11-29, when it came back on Vercel's table as the candidate for the re-measure."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402


def test_vercel_offers_nemotron_lightning_again_as_a_candidate_and_openrouter_still_does():
    assert "nemotron-3.5-lightning" not in gw._VERCEL_NO_CHANNEL   # back 2026-11-29, to be re-measured
    assert gw._integration_models({"provider": "vercel"})["nemotron-3.5-lightning"] == "nvidia/nemotron-3.5-lightning"
    assert gw._integration_models({"provider": "openrouter"})["nemotron-3.5-lightning"] == "nvidia/nemotron-3.5-lightning"
    # the rest of the Nemotron family stays on Vercel
    assert "nemotron-3-super" in gw._integration_models({"provider": "vercel"})


def test_google_does_not_offer_the_ids_it_answers_with_another_model_and_the_aggregators_do():
    for model in ("gemini-3.7-flash", "gemini-3.5-flash"):
        assert model not in gw._integration_models({"provider": "google"})
        for p in ("vercel", "openrouter", "tokenrouter"):
            assert model in gw._integration_models({"provider": p}), (p, model)


def test_the_map_routes_each_to_a_channel_that_serves_it(monkeypatch):
    docs = [{"name": "Vercel", "provider": "vercel", "config": {"api_key": "k"}},
            {"name": "Google", "provider": "google", "config": {"api_key": "k"}},
            {"name": "OpenRouter", "provider": "openrouter", "config": {"api_key": "k"}}]

    async def integrations():
        return docs

    async def stored():
        return {}

    monkeypatch.setattr(gw, "_integrations_doc", integrations)
    monkeypatch.setattr(gw, "_model_map_doc", stored)
    import asyncio
    mm = asyncio.run(gw._effective_model_map())
    # the first integration that serves it claims it: Vercel here, now that its table lists it again
    assert mm["nemotron-3.5-lightning"] == "Vercel"
    assert mm["gemini-3.7-flash"] == "Vercel"
    assert mm["nemotron-3-super"] == "Vercel"
