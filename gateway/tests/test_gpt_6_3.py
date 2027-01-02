"""gpt-6.3-astra (released 2026-12-11; OpenAI's pricing and models pages and its announcement, OpenRouter's
/api/v1/models and Vercel's /v1/models, read 2026-12-12): the line's new most capable model and its only 6.3 model
(there is no 6.3 sol). A candidate placed exactly where gpt-6.2-astra is, just before it, Responses-only as it is,
to be measured. OpenAI, OpenRouter and Vercel carry it; Azure, TokenRouter and LLMTR do not, and 6.3 was not
measured on any of the three. Newest first in the OpenAI family; no default changed."""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

NEW, PRED = "gpt-6.3-astra", "gpt-6.2-astra"
ROOT = Path(__file__).resolve().parents[2]
APP_PY = ROOT / "gateway" / "app.py"
HARNESS_TS = ROOT / "ui" / "src" / "lib" / "harness.ts"
REASONING_PY = ROOT / "runner" / "reasoning.py"

# Every provider with a table of its own here; harnessrouter's is the hosted list, read at run time.
PROVIDERS = ("anthropic", "bedrock", "openai", "azure-foundry", "openrouter", "tokenrouter", "vercel", "llmtr",
             "google", "typesafe", "qoder")
# Every id is copied from the day's reads (OpenRouter's canonical id is openai/gpt-6.3-astra-20261211, its dated
# alias of the same model; OpenAI publishes no dated snapshot). A provider absent here must not carry the model.
SLUGS = {"openai": "gpt-6.3-astra", "openrouter": "openai/gpt-6.3-astra", "vercel": "openai/gpt-6.3-astra"}
# The tables gpt-6.2-astra is in and gpt-6.3-astra is not: Azure answered gpt-6.2-astra DeploymentNotFound and
# TokenRouter 404 model_not_found in that line's measurement (2026-11-17), and LLMTR's list was not read for 6.3.
HELD = ("azure-foundry", "tokenrouter", "llmtr")
# gpt-6.2-astra's bases: the ones that drive the Responses API.
BASES = {"codex", "hermes", "pi", "dsh", "opencode", "omp", "kilo", "mimo"}

# The release-day list prices, per 1M tokens, Standard (OpenAI's pricing page, read 2026-12-12), the same as
# gpt-6.2-astra's. There is no price table in this tree (billing reads the engine's); the list prices live in the
# catalog's comment, as every line's do. Changing them here has to be a decision made there too.
PRICES = ("gpt-6.3-astra $8 in / $40 out, cached $0.40, cache write $10 (30 minutes) or $20 (12 hours), and above "
          "272k prompt tokens $16 / $60, cached $0.80, as gpt-6.2-astra")

# The defaults as they stood before gpt-6.3-astra arrived: adding a candidate changes none of them.
DEFAULTS = {
    "codex": "gpt-6.1-sol", "claude": "claude-sonnet-5.5", "hermes": "gpt-6.1-sol", "dsh": "deepseek-v4-pro",
    "opencode": "gpt-6.1-sol", "aider": "gpt-6.1-sol", "kimi": "kimi-k3", "minimax": "minimax-m3",
    "grok": "grok-4.6", "openhands": "claude-sonnet-5.5", "cheetahclaws": "claude-sonnet-5.5", "agentzero": "gpt-6.1-sol",
    "qwen": "qwen3.7-max", "cline": "claude-sonnet-5.5", "pi": "gpt-6.1-sol", "gemini": "gemini-3.8-flash",
    "omp": "gpt-6.1-sol", "goose": "gpt-6.1-sol", "kilo": "gpt-6.1-sol", "mimo": "gpt-6.1-sol",
    "jcode": "claude-sonnet-5.5", "opensquilla": "claude-sonnet-5.5", "nanobot": "claude-sonnet-5.5",
    "zeroclaw": "claude-sonnet-5.5", "vibe": "claude-sonnet-5.5", "docker-agent": "claude-sonnet-5.5",
    "fast-agent": "claude-sonnet-5.5", "dcode": "gpt-6.1-sol", "systemone": "jev-latest",
    "qoder": "ultimate", "jiuwenswarm": "claude-sonnet-5.5", "realtime": "gpt-realtime-2.1", "zcode": "claude-sonnet-5.5",
    # fx (0.45.0) arrived after gpt-6.3-astra, on the chat bases' shared default.
    "fx": "claude-sonnet-5.5",
    "browser-use": "",
    "tradingagents": "claude-sonnet-5.5",
    "vimax": "gpt-5.5",
    "dassi": "claude-sonnet-5.5",      # opt-in (2026-12-28), on the chat bases' shared default
    "deeptutor": "claude-sonnet-5.5",  # opt-in, on the chat bases' shared default
}


def _src() -> str:
    return re.sub(r"\s*\n\s*#\s*", " ", APP_PY.read_text())


def _bases(model: str) -> set[str]:
    return {b for b, c in gw._MODEL_CATALOG.items() if model in c["models"]}


def test_openai_openrouter_and_vercel_name_it_and_no_other_provider_carries_it():
    for p in PROVIDERS:
        table = gw._vendor_models(p)
        if p in SLUGS:
            assert table.get(NEW) == SLUGS[p], (p, table.get(NEW))
        else:
            assert NEW not in table, p
    assert gw._SHARED_SLUGS[NEW] == "openai/gpt-6.3-astra"
    for p, slug in SLUGS.items():
        for b in ("codex", "pi"):
            assert gw._map_model({"provider": p, "backend": b}, NEW) == slug, (p, b)


def test_azure_tokenrouter_and_llmtr_hold_it_and_say_6_3_was_not_measured_there():
    for p in HELD:
        assert NEW not in gw._vendor_models(p), p
        assert gw._vendor_models(p).get(PRED), p   # the predecessor stays where it was
    assert NEW in gw._TOKENROUTER_NO_CHANNEL
    assert NEW not in gw._VERCEL_NO_CHANNEL and NEW not in gw._OPENROUTER_NO_CHANNEL
    src = _src()
    assert ("gpt-6.3-astra (2026-12-11) is not here: gpt-6.2-astra answered DeploymentNotFound on our Azure resource "
            "in its measurement (2026-11-17), no Azure catalog entry for 6.3 was read, and 6.3 was not measured on "
            "Azure.") in src
    assert ("gpt-6.3-astra. TokenRouter answered 404 model_not_found for gpt-6.2-astra in that line's measurement "
            "(2026-11-17), and 6.3 was not measured on TokenRouter") in src
    assert ("gpt-6.3-astra (2026-12-11) is not here: LLMTR's /v1/models was not read for it, so it is not known to "
            "be on that list, and 6.3 was not measured on LLMTR") in src


def test_there_is_one_6_3_model_and_no_fast_or_dated_variant():
    for p, table in gw._VENDOR_MODELS.items():
        assert "gpt-6.3-sol" not in table, p
        assert not any(re.match(r"(openai/)?gpt-6\.3-.*(fast|-\d{8})", str(v)) for v in table.values()), p
    assert [m for m in gw._MODEL_ORDER if m.startswith("gpt-6.3")] == [NEW]
    assert not any("gpt-6.3-sol" in c["models"] for c in gw._MODEL_CATALOG.values())
    assert "gpt-6.3-sol" not in HARNESS_TS.read_text()


def test_the_prices_read_on_release_day_are_written_beside_the_catalog():
    src = _src()
    assert PRICES in src
    assert "doubled above 272k" not in src.split("gpt-6.3-astra $8", 1)[1][:400]   # 1.5x on output, not 2x


def test_it_leads_the_openai_family_newest_first():
    o = list(gw._MODEL_ORDER)
    assert o.count(NEW) == 1
    assert o[:6] == [NEW, PRED, "gpt-6.2-sol", "gpt-6.1-sol", "gpt-6.1-terra", "gpt-6-astra"]


def test_it_is_offered_exactly_where_gpt_6_2_astra_is_just_before_it():
    for base, cat in gw._MODEL_CATALOG.items():
        models = cat["models"]
        if base in gw._STILL_QUALIFYING:
            assert NEW not in models, base   # offers only what it has run so far
            continue
        assert (NEW in models) == (PRED in models), base
        if NEW in models:
            assert models.count(NEW) == 1 and models.index(NEW) + 1 == models.index(PRED), base
    assert _bases(NEW) == _bases(PRED) == BASES
    assert not (_bases(NEW) & set(gw.CHAT_ONLY_BACKENDS))
    assert NEW not in gw._MODEL_CATALOG["dcode"]["models"]   # as no Responses-only id is there
    # the same exclusions and channel refusals as the predecessor (none today)
    for base, gone in gw._NOT_OFFERED.items():
        assert (NEW in gone) == (PRED in gone), base
    for pair, refused in gw._CHANNEL_REFUSES.items():
        assert (NEW in refused) == (PRED in refused), pair


def test_it_is_responses_only_as_gpt_6_2_astra_is():
    assert NEW in gw.RESPONSES_ONLY_MODELS and PRED in gw.RESPONSES_ONLY_MODELS


def test_vision_and_text_only_follow_the_predecessor():
    assert NEW not in gw._VISION_CAPABLE and PRED not in gw._VISION_CAPABLE
    assert NEW not in gw._TEXT_ONLY_INPUT and PRED not in gw._TEXT_ONLY_INPUT


def test_the_console_lists_it_where_it_lists_gpt_6_2_astra():
    ts = HARNESS_TS.read_text()
    assert ts.count(f"'{NEW}', '{PRED}'") == ts.count(f"'{NEW}'") == ts.count(f"'{PRED}'") == len(BASES)


def test_no_reasoning_levels_are_offered_until_it_is_measured():
    """runner/reasoning.py names measured ids only, as for the 6.2 line."""
    assert "gpt-6.3" not in REASONING_PY.read_text() and r"gpt-6\.3" not in REASONING_PY.read_text()


def test_no_default_changed():
    defaults = {b: c["default"] for b, c in gw._MODEL_CATALOG.items()}
    assert defaults == DEFAULTS
    assert NEW not in defaults.values()
    assert "gpt-5.4" not in defaults.values()   # never a default (2026-12-05)
