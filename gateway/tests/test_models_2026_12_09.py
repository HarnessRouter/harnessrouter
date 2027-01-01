"""The 2026-12-09 catalog update, read that day from Meta's and Ant's own pricing pages, Tencent's notice and the
aggregators' own lists (OpenRouter's /api/v1/models and Vercel's /v1/models at 18:47Z, TokenRouter's public
/api/pricing). muse-ember-1.1, which Meta released on 2026-12-08, is offered wherever muse-ember-1.0 is, just before
it; Vercel lists it, OpenRouter only as a :free variant, TokenRouter not at all. ling-3.2-flash is back on hermes and
goose: OpenRouter, its only route, lists it again (it had delisted it on 2026-12-02). hunyuan-4-preview is gone:
Tencent discontinued hy4-preview on 2026-12-07, replacement hunyuan-4. No default changed."""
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

PROVIDERS = ("anthropic", "bedrock", "openai", "azure-foundry", "openrouter", "tokenrouter", "vercel", "llmtr",
             "google", "typesafe", "qoder")

NEW, SIB = "muse-ember-1.1", "muse-ember-1.0"
# Every id is copied from the day's lists; a provider absent here does not list the model and must not carry it.
# OpenRouter lists only meta/muse-ember-1.1:free (no paid id); TokenRouter's list names meta/muse-ember (1.0) only.
SLUGS = {"vercel": "meta/muse-ember-1.1"}
SHARED = "meta/muse-ember-1.1"
BASES = 30   # muse-ember-1.0's: the bases that offer Muse Spark and Wonder, zcode, jiuwenswarm, fx, dassi, deeptutor and tradingagents among them

BACK, BACK_SIB = "ling-3.2-flash", "ling-3.0-flash"
BACK_SLUGS = {"openrouter": "inclusionai/ling-3.2-flash"}   # its only route, as before 2026-12-02
BACK_BASES = {"hermes", "goose"}                             # where it was before #811 took it out

GONE = "hunyuan-4-preview"

# The release-day list prices as each vendor's own page gave them, per 1M tokens. There is no price table in this tree
# (billing reads the engine's); the list prices live in the catalog's comment, as every line's do.
PRICES = (
    "muse-ember-1.1 (Meta, released 2026-12-08: 1,048,576-token context; tool calling, structured output, image and "
    "document input; six reasoning levels): free on Meta's Model API from 2026-12-08 until 11:59pm Pacific 2026-12-15 "
    "(rate limited to 150 RPM / 3M TPM while free), then $0.07 in / $0.35 out, cached $0.002, one rate at any context "
    "length, Standard mode only (https://dev.meta.ai/docs/pricing-rate-limits, read 2026-12-09)",
    "ling-3.2-flash, back: OpenRouter lists inclusionai/ling-3.2-flash again (read 2026-12-07 and 2026-12-09: one "
    "endpoint, DeepInfra; $0.30 in / $0.90 out, cached $0.06; tools), the price Ant's own page still gives for its "
    "OpenRouter listing (CNY 2 / 6, cached 0.40 on Ant's own API; https://developer.ant-ling.com/en/docs/models/price/, "
    "read 2026-12-09)",
)
RETIRED = ("hunyuan-4-preview: Tencent discontinued hy4-preview 2026-12-07, replacement hunyuan-4 (hy4) "
           "(https://www.tencentcloud.com/document/product/1300/81489).")
REMOVED = "Removed 2026-12-09, in the change that added muse-ember-1.1. hunyuan-4 and hunyuan-4-flash stay."


def _src() -> str:
    return re.sub(r"\s*\n\s*#\s*", " ", APP_PY.read_text())


def _bases(model: str) -> set[str]:
    return {b for b, c in gw._MODEL_CATALOG.items() if model in c["models"]}


# ── muse-ember-1.1 ─────────────────────────────────────────────────────────────────────────────


def test_muse_ember_1_1_is_named_by_vercels_id_and_no_other_provider_carries_it():
    for p in PROVIDERS:
        table = gw._vendor_models(p)
        if p in SLUGS:
            assert table.get(NEW) == SLUGS[p], (p, table.get(NEW))
        else:
            assert NEW not in table, p
    assert gw._SHARED_SLUGS[NEW] == SHARED
    for b in ("hermes", "pi", "opencode"):
        assert gw._map_model({"provider": "vercel", "backend": b}, NEW) == SLUGS["vercel"], b


def test_openrouter_and_tokenrouter_hold_muse_ember_1_1_and_vercel_does_not():
    assert NEW in gw._OPENROUTER_NO_CHANNEL and NEW in gw._TOKENROUTER_NO_CHANNEL
    assert NEW not in gw._VERCEL_NO_CHANNEL
    assert gw._OPENROUTER_NO_CHANNEL == {"step-5-preview", NEW, "hunyuan-3", "ling-3.0-flash"}   # hunyuan-3 since 2026-12-11, ling-3.0-flash since 2026-12-22
    assert SIB in gw._TOKENROUTER_NO_CHANNEL   # 1.0 is held there the same way
    assert not any(":free" in v for v in gw._vendor_models("openrouter").values())


def test_muse_ember_1_1_sits_just_before_1_0_wherever_1_0_is_offered():
    assert _bases(NEW) | {"dassi", "tradingagents"} == _bases(SIB) and len(_bases(SIB)) == BASES      # 1.1 wasn't measured on those two (no route on OpenRouter)
    for b in _bases(NEW):
        ms = gw._MODEL_CATALOG[b]["models"]
        assert ms.count(NEW) == 1 and ms.index(NEW) + 1 == ms.index(SIB), b
    o = list(gw._MODEL_ORDER)
    i = o.index("muse-spark-1.1")
    assert o[i:i + 5] == ["muse-spark-1.1", NEW, SIB, "muse-glimmer-1.5", "muse-glimmer-30b"]   # glimmer 1.5: 2026-12-19
    for b, gone in gw._NOT_OFFERED.items():
        assert (NEW in gone) == (SIB in gone or b in ("dassi", "tradingagents"))
    for pair, refused in gw._CHANNEL_REFUSES.items():
        assert (NEW in refused) == (SIB in refused), pair
    assert {"zcode", "jiuwenswarm"} <= _bases(NEW)


def test_the_console_lists_muse_ember_1_1_where_it_lists_1_0():
    ts = HARNESS_TS.read_text()
    assert ts.count(f"'{NEW}', '{SIB}'") == ts.count(f"'{NEW}'") == ts.count(f"'{SIB}'") - 2 == BASES - 2


# ── ling-3.2-flash, back ───────────────────────────────────────────────────────────────────────


def test_ling_3_2_flash_is_back_on_openrouter_alone():
    for p in PROVIDERS:
        table = gw._vendor_models(p)
        if p in BACK_SLUGS:
            assert table.get(BACK) == BACK_SLUGS[p], (p, table.get(BACK))
        else:
            assert BACK not in table, p
    assert BACK in gw._VERCEL_NO_CHANNEL and BACK in gw._TOKENROUTER_NO_CHANNEL
    assert BACK not in gw._OPENROUTER_NO_CHANNEL
    for b in BACK_BASES:
        assert gw._map_model({"provider": "openrouter", "backend": b}, BACK) == BACK_SLUGS["openrouter"], b


def test_ling_3_2_flash_is_offered_on_hermes_and_goose_just_before_ling_3_0_flash():
    assert _bases(BACK) == _bases(BACK_SIB) == BACK_BASES
    for b in BACK_BASES:
        ms = gw._MODEL_CATALOG[b]["models"]
        assert ms.count(BACK) == 1 and ms.index(BACK) + 1 == ms.index(BACK_SIB), b
    o = list(gw._MODEL_ORDER)
    assert o.count(BACK) == 1 and o.index(BACK) + 1 == o.index(BACK_SIB)
    ts = HARNESS_TS.read_text()
    assert ts.count(f"'{BACK}', '{BACK_SIB}'") == ts.count(f"'{BACK}'") == len(BACK_BASES)
    assert "removed from the catalog until a provider lists it again" not in _src()


# ── hunyuan-4-preview, gone ────────────────────────────────────────────────────────────────────


def test_hunyuan_4_preview_is_gone_everywhere():
    for p, table in gw._VENDOR_MODELS.items():
        assert GONE not in table and "tencent/hy4-preview" not in table.values(), p
    assert GONE not in gw._SHARED_SLUGS and GONE not in gw._MODEL_ORDER
    assert not _bases(GONE)
    assert not any(GONE in g for g in gw._NOT_OFFERED.values())
    assert not any(GONE in r for r in gw._CHANNEL_REFUSES.values())
    for t in (gw._OPENROUTER_RESLUG, gw._VERCEL_RESLUG, gw._TOKENROUTER_NO_CHANNEL, gw._VERCEL_NO_CHANNEL,
              gw._OPENROUTER_NO_CHANNEL, gw._VISION_CAPABLE, gw._TEXT_ONLY_INPUT, gw._RETIRED_MODELS):
        assert GONE not in t
    assert f"'{GONE}'" not in HARNESS_TS.read_text()
    assert GONE not in REASONING_PY.read_text()


def test_its_replacement_stays_where_it_was():
    for m, slug in (("hunyuan-4", "tencent/hy4"), ("hunyuan-4-flash", "tencent/hy4-flash")):
        assert len(_bases(m)) == 32, m   # 27 on 2026-12-09, + fx, vimax, dassi, deeptutor, tradingagents
        assert gw._vendor_models("openrouter")[m] == gw._vendor_models("vercel")[m] == slug, m
        assert m in gw._TOKENROUTER_NO_CHANNEL, m
    o = list(gw._MODEL_ORDER)
    i = o.index("hunyuan-4")
    assert o[i:i + 3] == ["hunyuan-4", "hunyuan-4-flash", "hunyuan-3"]


def test_the_retirement_note_says_it_was_removed_and_it_is_no_longer_called_retiring():
    src = _src()
    assert RETIRED in src and REMOVED in src
    retiring = src[src.index("Retiring, still served and left in place"):src.index("Retired and redirected")]
    assert GONE not in retiring


# ── the day's notes and what did not change ────────────────────────────────────────────────────


def test_the_list_prices_read_that_day_are_written_beside_the_catalog():
    src = _src()
    for p in PRICES:
        assert p in src, p[:40]


def test_no_default_changed_and_vision_text_only_and_reasoning_wait_for_a_measurement():
    assert not any(c["default"] in (NEW, BACK) for c in gw._MODEL_CATALOG.values())
    assert gw._CHAT_BASE_DEFAULT == "claude-sonnet-5.5"
    for m in (NEW, BACK):
        assert m not in gw._VISION_CAPABLE and m not in gw._TEXT_ONLY_INPUT, m
        assert m not in gw.RESPONSES_ONLY_MODELS, m
    assert NEW not in REASONING_PY.read_text()


def test_the_image_model_read_that_day_is_not_a_chat_model_here():
    for t in gw._VENDOR_MODELS.values():
        assert not any("nano-banana" in c or "nano-banana" in str(v) for c, v in t.items())
    assert not any("nano-banana" in m for m in gw._MODEL_ORDER)
