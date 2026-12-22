"""gpt-6.1-sol (OpenAI's pricing page, and the OpenRouter, TokenRouter, Vercel and llmtr /v1/models
lists, all read 2026-10-02): every provider we route to names it, and it leads the gpt-6 family
wherever gpt-6-sol is offered. It refuses reasoning_effort "none", so a connection that passes
chat/completions through (TokenRouter, OpenAI direct) refuses function tools on the chat-only bases,
while OpenRouter and Vercel translate to the Responses API and serve them (measured 2026-10-02); as
with the gpt-5.6 line, a row measured working on a path stays listed. Not Responses-only: aider
(chat completions, no function tools) runs it everywhere; goose on its own measured pairs."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

M = "gpt-6.1-sol"
REFUSED_EVERYWHERE = []


def test_every_provider_we_route_to_names_its_own_id():
    assert gw._vendor_models("openai")[M] == M
    assert gw._vendor_models("azure-foundry")[M] == M          # Azure's catalog, model version 2026-09-29
    for provider in ("openrouter", "tokenrouter", "vercel", "llmtr"):
        assert gw._vendor_models(provider)[M] == f"openai/{M}", provider
    assert M not in gw._TOKENROUTER_NO_CHANNEL


def test_it_leads_the_gpt_6_family_wherever_that_family_is_offered():
    for base, cat in gw._MODEL_CATALOG.items():
        models = cat["models"]
        if base in gw._STILL_QUALIFYING:
            # offers only what it has run so far (roder: gpt-6.1-sol alone), not the family yet
            continue
        if base in REFUSED_EVERYWHERE or M in gw._NOT_OFFERED.get(base, frozenset()):
            # a measured exception (opensquilla, 2026-10-12: its deck never reaches the person)
            assert M not in models, base
        elif "gpt-6-sol" in models:
            # gpt-6.1-terra (2026-11-29) follows it wherever gpt-6-astra is offered
            terra = 1 if "gpt-6.1-terra" in models else 0
            assert models.index(M) == models.index("gpt-6-sol") - (2 + terra if "gpt-6-astra" in models else 1), base
            if "gpt-6-astra" in models:
                assert models.index(M) + 1 + terra == models.index("gpt-6-astra"), base
        else:
            assert M not in models, base
    o = gw._MODEL_ORDER
    assert o.index(M) + 1 == o.index("gpt-6.1-terra") and o.index(M) + 2 == o.index("gpt-6-astra")


def test_it_is_not_responses_only():
    assert M not in gw.RESPONSES_ONLY_MODELS            # aider runs it: chat completions, no function tools


def test_it_sees_images():
    assert M in gw._VISION_CAPABLE


def test_the_qualifying_exception_names_real_bases_that_offer_it_alone():
    """gw._STILL_QUALIFYING is the one exception to the family rules here and in
    test_default_models.py. Every base in it is in the catalog, and none offers the family it is
    excused from: once one does, it is measured and leaves the set.

    vimax is between the two: its first provider column ran (2026-12-08, Vercel) and it offers the 68 ids that
    passed it, gpt-6-sol among them, while the steps a measured base has behind it (a second provider, the family
    tour) have not run. It offers no id its column did not pass (test_vimax_catalog.py)."""
    assert gw._STILL_QUALIFYING <= set(gw._MODEL_CATALOG)
    for base in gw._STILL_QUALIFYING - {"vimax"}:
        assert "gpt-6-sol" not in gw._MODEL_CATALOG[base]["models"], base
