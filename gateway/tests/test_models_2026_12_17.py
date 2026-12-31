"""The 2026-12-17 catalog update: mistral-5-flash and mistral-5-nano, which Mistral released that day in public preview,
read from Mistral's own announcement, model and pricing pages and from the aggregators' own lists (OpenRouter's
/api/v1/models, Vercel's /v1/models, TokenRouter's public /api/pricing, LLMTR's /v1/models). They are offered wherever
mistral-large-4 is, just before it, but on ViMax, which waits for a run of its own. OpenRouter lists them under mistralai/, Vercel under mistral/; TokenRouter's and
LLMTR's lists carry neither. No default changed. The models read that day and not added are in the catalog's note."""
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

NEW = ("mistral-5-flash", "mistral-5-nano")
SIB = "mistral-large-4"
# Every id is copied from the day's lists; a provider absent here does not list the model and must not carry it.
SLUGS = {"openrouter": "mistralai/{}", "vercel": "mistral/{}"}
PROVIDERS = ("anthropic", "bedrock", "openai", "azure-foundry", "openrouter", "tokenrouter", "vercel", "llmtr",
             "google", "typesafe", "qoder")
BASES = 30
NOT_ON = {"codex", "claude", "gemini", "qoder", "realtime", "systemone", "tradingagents"}
# ViMax offers only what its own columns measured (only-reliable, 2026-10-12): it has mistral-large-4, and these two wait
# for a ViMax run (docs/support-matrix-notes.md, "0.46.0: ViMax qualification")
UNMEASURED = {"vimax"}
WIRE_BASES = ("hermes", "pi", "opencode", "kimi")

# The list prices as Mistral's own pricing page gave them, per 1M tokens. There is no price table in this tree
# (billing reads the engine's); the list prices live in the catalog's comment, as every line's do.
PRICES = ("mistral-5-flash (Mistral, released 2026-12-17 in public preview, open weights: a mixture of experts, 422B "
          "parameters, 24B active): $0.21 in / $0.60 out, cached $0.025.",
          "mistral-5-nano (the same day and preview, open weights: 95B parameters, 7B active): $0.105 in / $0.30 out, "
          "cached $0.0125.",
          "Vercel charges Mistral's list price; OpenRouter lists half of it that day, and no page of Mistral's names a "
          "promotion, so the list price is Mistral's own.")
TOKENROUTER = ("2026-12-17: its public /api/pricing lists neither Mistral 5 model; OpenRouter and Vercel list both.")
NOT_ADDED = ("juice-1", "toolcall-fast", "gemini-live-1", "gemini-live-duplex-1", "lyria-4", "muse-image-2.0",
             "muse-video-2.0", "jev-1.16.0", "gemini-decision-2")


def _src() -> str:
    return re.sub(r"\s*\n\s*#\s*", " ", APP_PY.read_text())


def _bases(model: str) -> set[str]:
    return {b for b, c in gw._MODEL_CATALOG.items() if model in c["models"]}


def test_each_provider_that_lists_them_names_them_by_its_own_id_and_no_other_carries_them():
    for m in NEW:
        for p in PROVIDERS:
            table = gw._vendor_models(p)
            if p in SLUGS:
                assert table.get(m) == SLUGS[p].format(m), (p, m, table.get(m))
            else:
                assert m not in table, (p, m)


def test_the_slug_reaches_the_wire():
    for m in NEW:
        for p, slug in SLUGS.items():
            for b in WIRE_BASES:
                assert gw._map_model({"provider": p, "backend": b}, m) == slug.format(m), (p, b, m)


def test_only_tokenrouter_holds_them_and_its_note_says_why():
    for m in NEW:
        assert m in gw._TOKENROUTER_NO_CHANNEL
        assert m not in gw._VERCEL_NO_CHANNEL and m not in gw._OPENROUTER_NO_CHANNEL
    assert TOKENROUTER in _src()


def test_they_are_offered_where_mistral_large_4_is_just_before_it():
    assert set(gw._MODEL_CATALOG) - _bases(SIB) == NOT_ON
    for m in NEW:
        assert _bases(m) == _bases(SIB) - UNMEASURED and len(_bases(m)) == BASES, m
    for b in _bases(SIB) - UNMEASURED:
        ms = gw._MODEL_CATALOG[b]["models"]
        i = ms.index(SIB)
        assert tuple(ms[i - 2:i]) == NEW and all(ms.count(m) == 1 for m in NEW), b


def test_no_base_and_no_channel_already_refuses_them():
    for gone in gw._NOT_OFFERED.values():
        assert not set(NEW) & set(gone)
    for refused in gw._CHANNEL_REFUSES.values():
        assert not set(NEW) & set(refused)


def test_they_lead_the_mistral_family_in_the_order():
    o = list(gw._MODEL_ORDER)
    i = o.index(NEW[0])
    assert all(o.count(m) == 1 for m in NEW)
    assert o[i:i + 4] == [*NEW, SIB, "mistral-medium-3.5"]


def test_the_console_lists_them_where_it_lists_the_sibling():
    ts = HARNESS_TS.read_text()
    assert ts.count(f"'{NEW[0]}', '{NEW[1]}', '{SIB}'") == ts.count(f"'{SIB}'") - len(UNMEASURED) == BASES
    assert all(ts.count(f"'{m}'") == BASES for m in NEW)


def test_the_list_prices_read_that_day_are_written_beside_the_catalog():
    src = _src()
    for note in PRICES:
        assert note in src, note[:40]


def test_no_default_changed_and_vision_text_only_and_reasoning_wait_for_a_measurement():
    for m in NEW:
        assert not any(c["default"] == m for c in gw._MODEL_CATALOG.values())
        assert m not in gw._VISION_CAPABLE and m not in gw._TEXT_ONLY_INPUT
        assert m not in gw.RESPONSES_ONLY_MODELS
        assert m not in REASONING_PY.read_text()
    assert gw._CHAT_BASE_DEFAULT == "claude-sonnet-5.5"


def test_the_models_read_and_not_added_are_not_chat_models_here_and_the_note_names_them():
    src = _src()
    for gone in NOT_ADDED:
        assert not any(gone in str(v) for t in gw._VENDOR_MODELS.values() for v in t.values()), gone
        assert gone not in gw._MODEL_ORDER, gone
        assert gone in src, gone
