"""The 2026-12-01 catalog update: step-5, StepFun's general release (2026-11-30) of step-5-preview, read that day
from StepFun's own pricing page and the aggregators' own lists (OpenRouter's and Vercel's /v1/models, TokenRouter's
public /api/pricing). It is offered wherever step-5-preview is, just before it, through the same providers by the
same slug pattern; step-5-preview stays (no shutdown date announced). No default changed."""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
APP_PY = ROOT / "gateway" / "app.py"
HARNESS_TS = ROOT / "ui" / "src" / "lib" / "harness.ts"

NEW, PREVIEW = "step-5", "step-5-preview"
SLUGS = {"openrouter": "stepfun/step-5", "vercel": "stepfun/step-5"}
PROVIDERS = ("anthropic", "bedrock", "openai", "azure-foundry", "openrouter", "tokenrouter", "vercel", "llmtr",
             "google", "typesafe", "qoder")
PRICE = ("step-5 (StepFun, released 2026-11-30, the general release of step-5-preview): $1 in / $2.70 out, "
         "cached $0.10, 1M context, cache writes at the input price "
         "(https://platform.stepfun.ai/docs/en/guides/pricing/details, read 2026-12-01)")


def _src() -> str:
    return re.sub(r"\s*\n\s*#\s*", " ", APP_PY.read_text())


def _bases(model: str) -> set[str]:
    return {b for b, c in gw._MODEL_CATALOG.items() if model in c["models"]}


def test_step_5_is_carried_by_the_providers_that_carry_the_preview_under_its_own_slug():
    for p in PROVIDERS:
        table = gw._vendor_models(p)
        if p in SLUGS:
            assert table.get(NEW) == SLUGS[p], (p, table.get(NEW))
            # OpenRouter stopped listing the preview on 2026-12-03 (the general release replaced it there)
            assert table.get(PREVIEW) == (None if p == "openrouter" else "stepfun/step-5-preview"), p
        else:
            assert NEW not in table, p
            assert PREVIEW not in table, p
    assert gw._SHARED_SLUGS[NEW] == "stepfun/step-5"


def test_the_slug_reaches_the_wire():
    for p, slug in SLUGS.items():
        for b in ("hermes", "opencode", "pi"):
            assert gw._map_model({"provider": p, "backend": b}, NEW) == slug, (p, b)


def test_tokenrouter_holds_it_in_its_no_channel_set_as_it_holds_the_preview():
    assert NEW in gw._TOKENROUTER_NO_CHANNEL and PREVIEW in gw._TOKENROUTER_NO_CHANNEL
    assert NEW not in gw._VERCEL_NO_CHANNEL and NEW not in gw._OPENROUTER_NO_CHANNEL


def test_step_5_is_offered_exactly_where_the_preview_is_just_before_it():
    # 25 on 2026-12-01, + zcode and jiuwenswarm (0.44.0), + fx (2026-12-09), + vimax, whose own column passed both
    # (2026-12-08), + dassi (2026-12-28)
    assert _bases(NEW) == _bases(PREVIEW) | {"dassi", "tradingagents"} and len(_bases(NEW)) == 32      # the preview wasn't measured on those two
    for b in _bases(PREVIEW):
        ms = gw._MODEL_CATALOG[b]["models"]
        assert ms.count(NEW) == 1 and ms.index(NEW) + 1 == ms.index(PREVIEW), b
    assert not any(NEW in gone for gone in gw._NOT_OFFERED.values())
    o = list(gw._MODEL_ORDER)
    i = o.index(NEW)
    assert o.count(NEW) == 1 and o[i:i + 3] == [NEW, PREVIEW, "step-3.7-flash"]


def test_the_console_lists_it_before_the_preview_wherever_it_lists_the_preview():
    ts = HARNESS_TS.read_text()
    assert ts.count("'step-5', 'step-5-preview'") == ts.count("'step-5-preview'") > 0


def test_the_list_price_read_that_day_is_written_beside_the_catalog():
    assert PRICE in _src()


def test_the_preview_stays_and_no_default_changed():
    assert PREVIEW in gw._MODEL_ORDER and _bases(PREVIEW)
    assert not any(c["default"] in (NEW, PREVIEW) for c in gw._MODEL_CATALOG.values())


def test_vision_and_text_only_wait_for_a_measurement():
    assert NEW not in gw._VISION_CAPABLE and NEW not in gw._TEXT_ONLY_INPUT
    assert (PREVIEW in gw.RESPONSES_ONLY_MODELS) == (NEW in gw.RESPONSES_ONLY_MODELS) is False
