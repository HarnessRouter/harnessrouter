"""The 2026-12-05 catalog update: qwen4-35b-a3b, the open-weight Qwen 4 Alibaba released on 2026-12-04, read that day
from Alibaba's own model page and from the aggregators' own lists (OpenRouter's and Vercel's /v1/models, TokenRouter's
public /api/pricing, LLMTR's /v1/models). It is offered wherever qwen3.8-2.4t-a95b is, just before it, so it leads the
open-weight Qwens. Each provider whose list carries it names it by its own id; TokenRouter's list carries no Qwen 4
model. No default changed. Claude Mythos 5.x, gpt-5.6-cyber and the stealth model were considered and are not added."""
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

NEW = "qwen4-35b-a3b"
SIB = "qwen3.8-2.4t-a95b"
# Every id is copied from the day's lists; a provider absent here does not list the model and must not carry it.
SLUGS = {"openrouter": "qwen/qwen4-35b-a3b", "vercel": "alibaba/qwen4-35b-a3b", "llmtr": "qwen/qwen4-35b-a3b"}
SHARED = "qwen/qwen4-35b-a3b"
PROVIDERS = ("anthropic", "bedrock", "openai", "azure-foundry", "openrouter", "tokenrouter", "vercel", "llmtr",
             "google", "typesafe", "qoder")
BASES = 30   # 25 on 2026-12-05, + zcode and jiuwenswarm (0.44.0) and fx (2026-12-09), which take kimi's list, + vimax (its column, 2026-12-08), + dassi (2026-12-28)
WIRE_BASES = ("qwen", "pi", "hermes")

# The release list price as Alibaba's own page gave it, per 1M tokens. There is no price table in this tree (billing
# reads the engine's); the list prices live in the catalog's comment, as every line's do.
PRICE = ("qwen4-35b-a3b (Alibaba, released 2026-12-04, open weights: a sparse MoE with 35B parameters, about 3B "
         "active, 1M-token context; text, image and video in; function calling): $0.06 in / $0.36 out, cached $0.003, "
         "explicit cache write $0.075 (5 min), the Singapore (international) rows of "
         "https://www.alibabacloud.com/help/en/model-studio/qwen4-35b-a3b (last updated 2026-12-04, read 2026-12-05)")
NOT_ADDED = ("Claude Mythos 5, 5.1 and 5.2 (OpenRouter's list, 2026-12-05), which it describes as the same models as "
             "Claude Fable 5, 5.1 and 5.2 (offered here) for organizations Anthropic has verified; gpt-5.6-cyber, "
             "OpenAI's cyber model for vetted security teams only; and the stealth model on both lists, which names no "
             "vendor and no price.")


def _src() -> str:
    return re.sub(r"\s*\n\s*#\s*", " ", APP_PY.read_text())


def _bases(model: str) -> set[str]:
    return {b for b, c in gw._MODEL_CATALOG.items() if model in c["models"]}


def test_each_provider_that_lists_it_names_it_by_its_own_id_and_no_other_carries_it():
    for p in PROVIDERS:
        table = gw._vendor_models(p)
        if p in SLUGS:
            assert table.get(NEW) == SLUGS[p], (p, table.get(NEW))
        else:
            assert NEW not in table, p
    assert gw._SHARED_SLUGS[NEW] == SHARED


def test_the_slug_reaches_the_wire():
    for p, slug in SLUGS.items():
        for b in WIRE_BASES:
            assert gw._map_model({"provider": p, "backend": b}, NEW) == slug, (p, b)


def test_tokenrouter_holds_it_and_no_other_aggregator_does():
    assert NEW in gw._TOKENROUTER_NO_CHANNEL
    assert NEW not in gw._VERCEL_NO_CHANNEL and NEW not in gw._OPENROUTER_NO_CHANNEL
    assert NEW not in gw._VENDOR_MODELS["tokenrouter"]


def test_it_is_offered_exactly_where_the_open_weight_qwens_are_just_before_them():
    assert _bases(NEW) == _bases(SIB) and len(_bases(NEW)) == BASES
    for b in _bases(NEW):
        ms = gw._MODEL_CATALOG[b]["models"]
        assert ms.count(NEW) == 1 and ms.index(NEW) + 1 == ms.index(SIB), b


def test_it_leads_the_open_weight_qwens_in_the_order_and_nowhere_is_it_withheld():
    o = list(gw._MODEL_ORDER)
    assert o.count(NEW) == 1
    i = o.index("qwen4-max")
    assert o[i:i + 4] == ["qwen4-max", "qwen3.8-max", NEW, SIB]
    assert not any(NEW in gone for gone in gw._NOT_OFFERED.values())
    for pair, refused in gw._CHANNEL_REFUSES.items():
        assert (NEW in refused) == (SIB in refused), pair
    for base in ("codex", "claude", "gemini", "systemone", "qoder", "realtime"):
        assert NEW not in gw._MODEL_CATALOG[base]["models"], base


def test_the_console_lists_it_where_it_lists_the_sibling():
    ts = HARNESS_TS.read_text()
    assert ts.count(f"'{NEW}', '{SIB}'") == ts.count(f"'{NEW}'") == ts.count(f"'{SIB}'") == BASES


def test_the_list_price_read_that_day_is_written_beside_the_catalog():
    assert PRICE in _src()


def test_no_default_changed_and_vision_text_only_and_reasoning_wait_for_a_measurement():
    assert not any(c["default"] == NEW for c in gw._MODEL_CATALOG.values())
    assert NEW not in gw._VISION_CAPABLE and NEW not in gw._TEXT_ONLY_INPUT
    assert NEW not in gw.RESPONSES_ONLY_MODELS
    assert NEW not in REASONING_PY.read_text()


def test_the_gated_and_anonymous_models_are_not_added_and_the_note_says_why():
    for gone in ("claude-mythos", "gpt-5.6-cyber", "tinsel"):
        assert not any(gone in t for t in gw._VENDOR_MODELS.values()), gone
        assert not any(gone in str(v) for t in gw._VENDOR_MODELS.values() for v in t.values()), gone
        assert not any(gone in m for m in gw._MODEL_ORDER), gone
    assert NOT_ADDED in _src()
