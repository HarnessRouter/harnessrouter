"""The 2026-12-19 catalog update: gemini-helium, which Google made generally available on 2026-12-18 as the successor to
gemini-4-hydrogen, and muse-glimmer-1.5, the newest of Meta's open-weight Glimmer line. Read from Google's and Meta's own
model, pricing and changelog pages and from the aggregators' own lists (OpenRouter's /api/v1/models, Vercel's
/v1/models, TokenRouter's public /api/pricing, LLMTR's /v1/models). gemini-helium is offered wherever gemini-4-hydrogen
is; muse-glimmer-1.5 wherever muse-glimmer-30b is listed, its sibling's measured answers not inherited. No default
changed. The models read that day and not added are in the catalog's note."""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
APP_PY = ROOT / "gateway" / "app.py"
SERVER_PY = ROOT / "runner" / "server.py"
HARNESS_TS = ROOT / "ui" / "src" / "lib" / "harness.ts"
REASONING_PY = ROOT / "runner" / "reasoning.py"

HELIUM, HYDROGEN = "gemini-helium", "gemini-4-hydrogen"
GLIMMER, GLIMMER_30B = "muse-glimmer-1.5", "muse-glimmer-30b"
NEW = (HELIUM, GLIMMER)
# Every id is copied from the day's lists; a provider absent here does not list the model and must not carry it.
SLUGS = {HELIUM: {"google": "gemini-helium", "openrouter": "google/gemini-helium", "vercel": "google/gemini-helium"},
         GLIMMER: {"openrouter": "meta/muse-glimmer-1.5", "vercel": "meta/muse-glimmer-1.5"}}
PROVIDERS = ("anthropic", "bedrock", "openai", "azure-foundry", "openrouter", "tokenrouter", "vercel", "llmtr",
             "google", "typesafe", "qoder")
WIRE_BASES = ("hermes", "pi", "opencode", "kimi")

# The prices as read that day, per 1M tokens. There is no price table in this tree (billing reads the engine's); they
# live in the catalog's comment, as every line's do.
PRICES = ("gemini-helium (Google, generally available 2026-12-18, the successor to gemini-4-hydrogen): $1.50 in / $7.50 "
          "out, cached $0.075, one tier, implicit caching only, the same as gemini-4-hydrogen",
          "Meta's own API serves no Glimmer model, so there is no first-party price. openrouter and vercel "
          "(meta/muse-glimmer-1.5) both list $0.30 in / $1.20 out, cached $0.04, with tools.")
TOKENROUTER = "2026-12-19: its public /api/pricing lists neither gemini-helium nor muse-glimmer-1.5; OpenRouter and Vercel list both."
NOT_ADDED = ("intellect-4", "nex-ic", "raven-1", "muse-realtime-voice-1.0", "seedance-2.6", "kling-4.5-preview")


def _src() -> str:
    return re.sub(r"\s*\n\s*#\s*", " ", APP_PY.read_text())


def _bases(model: str) -> set[str]:
    return {b for b, c in gw._MODEL_CATALOG.items() if model in c["models"]}


def test_each_provider_that_lists_them_names_them_by_its_own_id_and_no_other_carries_them():
    for m in NEW:
        for p in PROVIDERS:
            table = gw._vendor_models(p)
            if p in SLUGS[m]:
                assert table.get(m) == SLUGS[m][p], (p, m, table.get(m))
            else:
                assert m not in table, (p, m)


def test_the_slug_reaches_the_wire():
    for m in NEW:
        for p in ("openrouter", "vercel"):
            for b in WIRE_BASES:
                assert gw._map_model({"provider": p, "backend": b}, m) == SLUGS[m][p], (p, b, m)


def test_only_tokenrouter_holds_them_and_its_note_says_why():
    for m in NEW:
        assert m in gw._TOKENROUTER_NO_CHANNEL
        assert m not in gw._VERCEL_NO_CHANNEL and m not in gw._OPENROUTER_NO_CHANNEL
    assert TOKENROUTER in _src()


def test_gemini_helium_is_offered_where_gemini_4_hydrogen_is():
    # ViMax offers only what its own column measured (only-reliable, 2026-10-12): it has hydrogen, and helium waits for a
    # ViMax run (docs/support-matrix-notes.md, "0.46.0: ViMax qualification")
    assert _bases(HELIUM) == _bases(HYDROGEN) - {"vimax"} and len(_bases(HELIUM)) == 29
    for b in _bases(HELIUM):
        assert gw._MODEL_CATALOG[b]["models"].count(HELIUM) == 1, b


def test_muse_glimmer_1_5_is_offered_where_muse_glimmer_30b_is_listed_its_measured_answers_not_inherited():
    # muse-glimmer-30b is off dcode and jcode for its own measured answers there; another model does not inherit them
    assert _bases(GLIMMER) - _bases(GLIMMER_30B) == {"dcode", "jcode"}
    assert _bases(GLIMMER_30B) <= _bases(GLIMMER) and len(_bases(GLIMMER)) == 28
    for b in ("dcode", "jcode"):
        assert GLIMMER_30B in gw._NOT_OFFERED[b] and GLIMMER not in gw._NOT_OFFERED[b]
    for b in _bases(GLIMMER):
        ms = gw._MODEL_CATALOG[b]["models"]
        assert ms.count(GLIMMER) == 1, b
        if GLIMMER_30B in ms:
            assert ms.index(GLIMMER) + 1 == ms.index(GLIMMER_30B), b


def test_no_base_refuses_them_and_only_the_harnessrouter_responses_route_refuses_gemini_helium_as_it_does_the_family():
    for gone in gw._NOT_OFFERED.values():
        assert not set(NEW) & set(gone)
    refusing = {k for k, v in gw._CHANNEL_REFUSES.items() if set(NEW) & set(v)}
    assert refusing == {("harnessrouter", "dcode"), ("harnessrouter", "roder")}
    for k in refusing:
        assert HELIUM in gw._CHANNEL_REFUSES[k] and HYDROGEN in gw._CHANNEL_REFUSES[k]
        assert GLIMMER not in gw._CHANNEL_REFUSES[k]


def test_each_leads_its_line_in_the_order():
    o = list(gw._MODEL_ORDER)
    assert all(o.count(m) == 1 for m in NEW)
    i = o.index(HELIUM)
    assert o[i:i + 4] == [HELIUM, "gemini-4-neon", HYDROGEN, "gemini-4-carbon"] and o[i - 1].startswith("claude-")
    j = o.index(GLIMMER)
    assert o[j:j + 2] == [GLIMMER, GLIMMER_30B]


def test_the_runner_pins_gemini_helium_with_the_rest_of_the_gemini_ids():
    assert '"gemini-helium", "gemini-4-neon", "gemini-4-hydrogen"' in SERVER_PY.read_text()


def test_the_console_lists_them_on_every_base_that_offers_them():
    # each placeholder list equals its base's catalog list (test_console_placeholders); here, once per base
    ts = HARNESS_TS.read_text()
    for m in NEW:
        assert ts.count(f"'{m}'") == len(_bases(m)), m


def test_the_prices_read_that_day_are_written_beside_the_catalog():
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
        assert not any(gone in m for m in gw._MODEL_ORDER), gone
        assert gone in src, gone
