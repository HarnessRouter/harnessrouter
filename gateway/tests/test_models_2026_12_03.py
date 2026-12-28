"""The 2026-12-03 catalog update: glm-5.4, which Z.ai opened on its API on 2026-12-02, and minimax-m4, which MiniMax
launched on 2026-12-03, read that day from each vendor's own model and pricing pages and from the aggregators' own
lists (OpenRouter's and Vercel's /v1/models, TokenRouter's public /api/pricing, LLMTR's /v1/models). glm-5.4 is
offered wherever glm-5.3 is, just before it; minimax-m4 wherever minimax-m3 is, first in the MiniMax family as its
newest (on the minimax base that puts it before minimax-m3.1-flash, which only that base offers). Each provider whose
list carries one names it by its own id; LLMTR's list does not carry minimax-m4. No default changed. ling-3.2-air
was considered and is not added."""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
APP_PY = ROOT / "gateway" / "app.py"
HARNESS_TS = ROOT / "ui" / "src" / "lib" / "harness.ts"
REASONING_PY = ROOT / "runner" / "reasoning.py"

# canonical -> (the sibling it is offered beside, {provider: that provider's id}). Every id is copied from the day's
# lists; a provider absent here does not list the model and must not carry it.
NEW: dict[str, tuple[str, dict[str, str]]] = {
    "glm-5.4": ("glm-5.3", {"openrouter": "z-ai/glm-5.4", "tokenrouter": "z-ai/glm-5.4", "vercel": "zai/glm-5.4",
                            "llmtr": "zai/glm-5.4"}),
    "minimax-m4": ("minimax-m3", {"openrouter": "minimax/minimax-m4", "tokenrouter": "minimax/minimax-m4",
                                  "vercel": "minimax/minimax-m4"}),
}
SHARED = {"glm-5.4": "z-ai/glm-5.4", "minimax-m4": "minimax/minimax-m4"}
PROVIDERS = ("anthropic", "bedrock", "openai", "azure-foundry", "openrouter", "tokenrouter", "vercel", "llmtr",
             "google", "typesafe", "qoder")
BASES = {"glm-5.4": 30, "minimax-m4": 3}   # glm-5.4: 25 on 2026-12-03, + zcode and jiuwenswarm (0.44.0), + fx (2026-12-09), + vimax (its column, 2026-12-08), + dassi (2026-12-28)
# A base each new id is measured on first, one per sibling's reach (the wire test drives these).
WIRE_BASES = {"glm-5.4": ("hermes", "opencode", "pi"), "minimax-m4": ("hermes", "goose", "minimax")}

# The release-day list prices as each vendor's own page gave them, per 1M tokens: (what the vendor says of the
# model, the price, the page). There is no price table in this tree (billing reads the engine's); the list prices
# live in the catalog's comment, as every line's do. Changing one here has to be a decision made there too.
READ = "read 2026-12-03"
PRICES = {
    "glm-5.4": ("Z.ai, on Z.ai's API since 2026-12-02, model code glm-5.4, 1M context, 128K output",
                "$1.40 in / $4.40 out, cached $0.26, the same as glm-5.3", "https://docs.z.ai/guides/overview/pricing"),
    "minimax-m4": ("MiniMax, MiniMax-M4, launched 2026-12-03, 1M context, open weights",
                   "$0.80 in / $3.10 out, cached $0.05, one tier", "https://platform.minimax.io/docs/pricing/overview"),
}
# Z.ai's pricing page had no GLM-5.4 row when it was first read that day; the price was read from Z.ai's own
# endpoint on OpenRouter (the same figures as GLM-5.3's row), and the page's own row, there by 18:53 UTC, agrees.
GLM_5_4_ROW = ("That page had no GLM-5.4 row when first read that day, and the price was read from Z.ai's own "
               "endpoint on OpenRouter, which lists the same figures; the row was on the page by 18:53 UTC, the same "
               "as GLM-5.3's.")
NOT_ADDED = ("ling-3.2-air (inclusionAI, open weights, 2026-11-25) is not added: OpenRouter serves it through a "
             "single host and there is no vendor list price.")


def _src() -> str:
    return re.sub(r"\s*\n\s*#\s*", " ", APP_PY.read_text())


def _bases(model: str) -> set[str]:
    return {b for b, c in gw._MODEL_CATALOG.items() if model in c["models"]}


def test_each_provider_that_lists_one_names_it_by_its_own_id_and_no_other_carries_it():
    for m, (_, slugs) in NEW.items():
        for p in PROVIDERS:
            table = gw._vendor_models(p)
            if p in slugs:
                assert table.get(m) == slugs[p], (m, p, table.get(m))
            else:
                assert m not in table, (m, p)
        assert gw._SHARED_SLUGS[m] == SHARED[m], m


def test_the_slug_reaches_the_wire():
    for m, (_, slugs) in NEW.items():
        for p, slug in slugs.items():
            for b in WIRE_BASES[m]:
                assert gw._map_model({"provider": p, "backend": b}, m) == slug, (m, p, b)


def test_no_aggregator_holds_either_in_its_no_channel_set_and_llmtr_names_only_what_its_list_carries():
    """TokenRouter's public /api/pricing lists z-ai/glm-5.4 and minimax/minimax-m4 (a listing, not a proven channel;
    the real turns decide); OpenRouter and Vercel list both. LLMTR's /v1/models lists zai/glm-5.4 and no minimax-m4,
    and its table is the intersection with what it lists, so minimax-m4 is simply not on it."""
    for m in NEW:
        for gone in (gw._TOKENROUTER_NO_CHANNEL, gw._VERCEL_NO_CHANNEL, gw._OPENROUTER_NO_CHANNEL):
            assert m not in gone, m
    assert "minimax-m4" not in gw._VENDOR_MODELS["llmtr"] and "minimax-m3" in gw._VENDOR_MODELS["llmtr"]
    assert gw._OPENROUTER_NO_CHANNEL == {"step-5-preview", "muse-ember-1.1", "hunyuan-3", "ling-3.0-flash"}   # 1.1 since 2026-12-09, hy3 2026-12-11, ling-3.0-flash 2026-12-22


def test_glm_5_4_is_offered_exactly_where_glm_5_3_is_just_before_it():
    new, sib = "glm-5.4", "glm-5.3"
    assert _bases(new) == _bases(sib) and len(_bases(new)) == BASES[new]
    for b in _bases(new):
        ms = gw._MODEL_CATALOG[b]["models"]
        assert ms.count(new) == 1 and ms.index(new) + 1 == ms.index(sib), b


def test_minimax_m4_is_offered_exactly_where_minimax_m3_is_first_in_its_family():
    new, sib = "minimax-m4", "minimax-m3"
    assert _bases(new) == _bases(sib) == {"hermes", "goose", "minimax"} and len(_bases(new)) == BASES[new]
    for b in _bases(new):
        ms = gw._MODEL_CATALOG[b]["models"]
        family = [m for m in ms if m.startswith("minimax-")]
        i = ms.index(new)
        assert ms.count(new) == 1 and ms[i:i + len(family)] == family and family[0] == new and family[-1] == sib, b
    # just before minimax-m3 wherever minimax-m3.1-flash (offered on the minimax base alone) is not between them
    mm = gw._MODEL_CATALOG["minimax"]["models"]
    assert mm[mm.index(new):mm.index(new) + 3] == ["minimax-m4", "minimax-m3.1-flash", "minimax-m3"]
    for b in ("hermes", "goose"):
        ms = gw._MODEL_CATALOG[b]["models"]
        assert ms.index(new) + 1 == ms.index(sib), b


def test_each_sits_in_its_family_newest_first_and_nowhere_is_it_withheld():
    o = list(gw._MODEL_ORDER)

    def run(*ids):
        i = o.index(ids[0])
        assert o[i:i + len(ids)] == list(ids), ids
    for m in NEW:
        assert o.count(m) == 1, m
        assert not any(m in gone for gone in gw._NOT_OFFERED.values()), m
    run("glm-5.4", "glm-5.3", "glm-5.3-flashx", "glm-5.3-flash")
    run("minimax-m4", "minimax-m3.1-flash", "minimax-m3")
    # a route's refusal of the sibling would be inherited; neither sibling has one
    for pair, refused in gw._CHANNEL_REFUSES.items():
        for m, (sib, _) in NEW.items():
            assert (m in refused) == (sib in refused), (pair, m)
    # the vendor-locked bases are left alone
    for base in ("codex", "claude", "gemini", "systemone", "qoder", "realtime"):
        assert not (set(NEW) & set(gw._MODEL_CATALOG[base]["models"])), base


def test_the_console_lists_each_where_it_lists_the_sibling():
    ts = HARNESS_TS.read_text()
    assert ts.count("'glm-5.4', 'glm-5.3'") == ts.count("'glm-5.3'") == ts.count("'glm-5.4'") == BASES["glm-5.4"]
    listed_m3 = ts.count("'minimax-m3'") - ts.count("defaultModel: 'minimax-m3'")
    assert ts.count("'minimax-m4'") == listed_m3 == BASES["minimax-m4"]
    assert ts.count("'minimax-m4', 'minimax-m3'") == 2
    assert ts.count("'minimax-m4', 'minimax-m3.1-flash', 'minimax-m3'") == 1


def test_the_list_prices_read_that_day_are_written_beside_the_catalog():
    src = _src()
    for m, (facts, price, page) in PRICES.items():
        assert f"{m} ({facts}): {price} ({page}, {READ})" in src, m
    assert set(PRICES) == set(NEW)
    assert GLM_5_4_ROW in src
    assert "MiniMax now lists MiniMax-M3 among its legacy models with no shutdown date, so minimax-m3 stays." in src


def test_no_default_changed_and_the_siblings_stay():
    assert not any(c["default"] in NEW for c in gw._MODEL_CATALOG.values())
    assert gw._MODEL_CATALOG["minimax"]["default"] == "minimax-m3"
    for _, (sib, _) in NEW.items():
        assert sib in gw._MODEL_ORDER and _bases(sib), sib


def test_vision_text_only_and_reasoning_wait_for_a_measurement():
    for m in NEW:
        assert m not in gw._VISION_CAPABLE and m not in gw._TEXT_ONLY_INPUT, m
        assert m not in gw.RESPONSES_ONLY_MODELS, m
        assert m not in REASONING_PY.read_text(), m
    assert "glm-5.3" in gw._TEXT_ONLY_INPUT   # glm-5.3's measured answer, not inherited: Z.ai lists image in for 5.4


def test_ling_3_2_air_is_not_added_and_the_note_says_why():
    gone = "ling-3.2-air"
    assert not any(gone in t for t in gw._VENDOR_MODELS.values())
    assert not any(gone in str(v) for t in gw._VENDOR_MODELS.values() for v in t.values())
    assert gone not in gw._MODEL_ORDER
    assert NOT_ADDED in _src()
