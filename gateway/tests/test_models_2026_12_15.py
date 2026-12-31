"""The 2026-12-15 catalog update: deepseek-v4.1-flash-1214, the DeepSeek V4.1 Flash snapshot DeepSeek released on
2026-12-14, read that day from DeepSeek's own change log, news and pricing pages and from the aggregators' own lists
(OpenRouter's /api/v1/models, Vercel's /v1/models, TokenRouter's public /api/pricing, LLMTR's /v1/models). It is
offered wherever deepseek-v4.1-flash is, just before it, and on vibe too: v4.1-flash is off vibe for its own answer
there, and by the 2026-11-29 rule another checkpoint does not inherit that exclusion.
OpenRouter, TokenRouter and Vercel list it by the same slug; LLMTR's list does not carry it. deepseek-v4.1-flash stays
as it is: OpenRouter's plain id is the 2026-09-10 snapshot, another model. No default changed. The QuiverAI, Kling,
nace-ai and subquadratic models, z-ai/glm-5.3:free and deepseek-v4.1-flash-1017 were read and are not added."""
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

NEW = "deepseek-v4.1-flash-1214"
SIB = "deepseek-v4.1-flash"
# Every id is copied from the day's lists; a provider absent here does not list the model and must not carry it.
# LLMTR's list names deepseek/deepseek-v4.1-flash-1017 and deepseek/deepseek-flash under deepseek/, and no 1214.
SLUGS = {"openrouter": "deepseek/deepseek-v4.1-flash-1214", "tokenrouter": "deepseek/deepseek-v4.1-flash-1214",
         "vercel": "deepseek/deepseek-v4.1-flash-1214"}
SHARED = "deepseek/deepseek-v4.1-flash-1214"
PROVIDERS = ("anthropic", "bedrock", "openai", "azure-foundry", "openrouter", "tokenrouter", "vercel", "llmtr",
             "google", "typesafe", "qoder")
SIB_BASES = 28   # every cross-vendor base but vibe, where v4.1-flash is off for its own answer
BASES = 29       # those and vibe
NOT_ON = {"codex", "claude", "gemini", "qoder", "realtime", "systemone", "vimax", "tradingagents"}
# ViMax offers only what its own columns measured (only-reliable, 2026-10-12): it has v4.1-flash, and this one waits for
# a ViMax run (docs/support-matrix-notes.md, "0.46.0: ViMax qualification")
UNMEASURED = {"vimax"}
WIRE_BASES = ("hermes", "pi", "opencode", "kimi")

# The release-day list price as DeepSeek's own pricing page gave it, per 1M tokens. There is no price table in this
# tree (billing reads the engine's); the list prices live in the catalog's comment, as every line's do.
PRICE = ("DeepSeek's own API serves it as deepseek-flash, and \"The API calling method and pricing remain unchanged\": "
         "peak $0.30 in (cache miss) / $1.20 out, cached $0.006; off-peak half of that, peak being 01:00-04:00 and "
         "06:00-10:00 UTC, Monday to Friday (https://api-docs.deepseek.com/quick_start/pricing, read 2026-12-15). "
         "The list price is the peak price, the same as deepseek-v4.1-flash's.")
RELEASE = ("deepseek-v4.1-flash-1214 (DeepSeek, DeepSeek-V4.1-Flash-1214, released 2026-12-14, \"More Autonomy, Less "
           "Effort\": stronger agentic capabilities, parallel tool calls, computer use; 1M-token context; open weights; "
           "https://api-docs.deepseek.com/updates and https://api-docs.deepseek.com/news/news261214/).")
SNAPSHOT = ("deepseek-v4.1-flash stays as it is: OpenRouter's plain deepseek/deepseek-v4.1-flash is the 2026-09-10 "
            "snapshot (canonical deepseek/deepseek-v4.1-flash-20260910), another model than 1214.")
TOKENROUTER = ("2026-12-15: its public /api/pricing lists deepseek/deepseek-v4.1-flash-1214, the shared slug, so it is "
               "not held here; a price listing does not prove a channel, the real turns decide.")
NOT_ADDED = ("Also read and not added: quiverai/arrow-2.5 and quiverai/arrow-2.5-telos (Vercel only), QuiverAI's "
             "SVG-generation models, a family not carried here; klingai/kling-4.0 and klingai/kling-4.0-flash (video) "
             "and klingai/kling-image-4.0 (image), media models, not chat; nace-ai/drex-max-v2 and "
             "subquadratic/subq-snap-1.3, evaluation models; OpenRouter's z-ai/glm-5.3:free, a free variant of a listed "
             "model; and deepseek-v4.1-flash-1017, an earlier dated snapshot the catalog never carried, which 1214 "
             "supersedes.")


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


def test_no_aggregator_holds_it_and_tokenrouters_note_says_why():
    for held in (gw._TOKENROUTER_NO_CHANNEL, gw._VERCEL_NO_CHANNEL, gw._OPENROUTER_NO_CHANNEL,
                 gw._OPENROUTER_RESLUG, gw._VERCEL_RESLUG):
        assert NEW not in held
    assert TOKENROUTER in _src()


def test_the_plain_v4_1_flash_row_stays_as_it_was():
    for p in ("openrouter", "tokenrouter", "vercel"):
        assert gw._vendor_models(p)[SIB] == "deepseek/deepseek-v4.1-flash", p
    assert SIB not in gw._vendor_models("llmtr")
    assert SNAPSHOT in _src()


def test_it_is_offered_where_v4_1_flash_is_just_before_it_and_on_vibe():
    assert _bases(NEW) == (_bases(SIB) - UNMEASURED) | {"vibe"} and len(_bases(SIB) - UNMEASURED) == SIB_BASES
    assert len(_bases(NEW)) == BASES and UNMEASURED <= _bases(SIB)
    assert set(gw._MODEL_CATALOG) - _bases(NEW) == NOT_ON
    for b in _bases(SIB) - UNMEASURED:
        ms = gw._MODEL_CATALOG[b]["models"]
        assert ms.count(NEW) == 1 and ms.index(NEW) + 1 == ms.index(SIB), b
    vibe = gw._MODEL_CATALOG["vibe"]["models"]
    assert vibe.count(NEW) == 1 and vibe.index(NEW) + 1 == vibe.index("deepseek-v4-pro")


def test_v4_1_flashs_own_exclusion_on_vibe_is_not_inherited():
    assert SIB in gw._NOT_OFFERED["vibe"]
    assert not any(NEW in gone for gone in gw._NOT_OFFERED.values())
    for pair, refused in gw._CHANNEL_REFUSES.items():
        assert (NEW in refused) == (SIB in refused), pair


def test_it_leads_the_deepseek_family_in_the_order():
    o = list(gw._MODEL_ORDER)
    assert o.count(NEW) == 1
    i = o.index(NEW)
    assert o[i - 1:i + 4] == ["llama-3.3-70b", NEW, SIB, "deepseek-v4-pro", "deepseek-v4-flash"]


def test_the_console_lists_it_where_it_lists_the_sibling_and_on_vibe():
    ts = HARNESS_TS.read_text()
    assert ts.count(f"'{NEW}', '{SIB}'") == SIB_BASES and ts.count(f"'{SIB}'") == SIB_BASES + len(UNMEASURED)
    assert ts.count(f"'{NEW}'") == BASES
    vibe = ts[ts.index("id: 'vibe'"):]
    vibe = vibe[:vibe.index("systemPrompt")]
    assert f"'{NEW}', 'deepseek-v4-pro'" in vibe and f"'{SIB}'" not in vibe


def test_the_list_price_read_that_day_is_written_beside_the_catalog():
    src = _src()
    for note in (RELEASE, PRICE):
        assert note in src, note[:40]


def test_no_default_changed_and_vision_text_only_and_reasoning_wait_for_a_measurement():
    assert not any(c["default"] == NEW for c in gw._MODEL_CATALOG.values())
    assert gw._CHAT_BASE_DEFAULT == "claude-sonnet-5.5"
    assert NEW not in gw._VISION_CAPABLE and NEW not in gw._TEXT_ONLY_INPUT
    assert NEW not in gw.RESPONSES_ONLY_MODELS
    assert NEW not in REASONING_PY.read_text()


def test_the_models_read_and_not_added_are_not_chat_models_here_and_the_note_says_why():
    for gone in ("arrow-2.5", "kling", "drex-max", "subq-snap", "glm-5.3:free", "deepseek-v4.1-flash-1017"):
        assert not any(gone in c for t in gw._VENDOR_MODELS.values() for c in t), gone
        assert not any(gone in str(v) for t in gw._VENDOR_MODELS.values() for v in t.values()), gone
        assert not any(gone in m for m in gw._MODEL_ORDER), gone
    assert NOT_ADDED in _src()
