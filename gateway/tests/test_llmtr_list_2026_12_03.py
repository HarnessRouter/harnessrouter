"""LLMTR's table names only ids LLMTR's own list carries. Its /v1/models (public, no key) was read on 2026-12-03 at
19:20 UTC and every row of the table checked against it: glm-5.3 and glm-5.3-flash had moved from z-ai/ to zai/
(the list no longer carries the z-ai/ ids), and deepseek/deepseek-v4-flash was gone (DeepSeek retired the model on
2026-09-10; the list's deepseek/deepseek-flash is DeepSeek V4.1 Flash by its own name, another model), so
deepseek-v4-flash came off LLMTR's table, the way an id a provider stops listing comes off its table here.
OpenRouter and Vercel still carry deepseek-v4-flash.

The list is written below as read, so this test never calls the network: every id it carried under the vendor
prefixes the table draws from. Re-read it (GET https://llmtr.com/v1/models) before changing the table again."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

READ_AT = "2026-12-03T19:20:52Z"
PREFIXES = ("anthropic", "deepseek", "google", "inclusionai", "minimax", "moonshot", "nvidia", "openai", "qwen",
            "stepfun", "tencent", "zai")
LLMTR_LIST_2026_12_03 = frozenset({
    # anthropic/ (15)
    "anthropic/claude-fable-5", "anthropic/claude-fable-5.1", "anthropic/claude-fable-5.2",
    "anthropic/claude-haiku-4.5", "anthropic/claude-haiku-5.5", "anthropic/claude-opus-4.5",
    "anthropic/claude-opus-4.6", "anthropic/claude-opus-4.7", "anthropic/claude-opus-4.8", "anthropic/claude-opus-5",
    "anthropic/claude-opus-5.5", "anthropic/claude-sonnet-4.5", "anthropic/claude-sonnet-4.6",
    "anthropic/claude-sonnet-5", "anthropic/claude-sonnet-5.5",
    # deepseek/ (4)
    "deepseek/deepseek-flash", "deepseek/deepseek-v4-pro", "deepseek/deepseek-v4-pro-0813",
    "deepseek/deepseek-v4.1-flash-1017",
    # google/ (32)
    "google/deep-research-preview-04-2026", "google/gemini-2.5-computer-use-preview-10-2025",
    "google/gemini-2.5-flash-image", "google/gemini-2.5-flash-native-audio-preview-12-2025",
    "google/gemini-2.5-flash-preview-tts", "google/gemini-2.5-pro-preview-tts", "google/gemini-3-flash-preview",
    "google/gemini-3-pro-image", "google/gemini-3.1-flash-image", "google/gemini-3.1-flash-lite",
    "google/gemini-3.1-flash-live-preview", "google/gemini-3.1-pro-preview",
    "google/gemini-3.1-pro-preview-customtools", "google/gemini-3.5-flash", "google/gemini-3.5-flash-lite",
    "google/gemini-3.6-flash", "google/gemini-3.7-flash", "google/gemini-3.8-flash", "google/gemini-4-argon",
    "google/gemini-4-carbon", "google/gemini-4-hydrogen", "google/gemini-4-neon", "google/gemini-decision-1",
    "google/gemini-embedding-001", "google/gemini-embedding-2-preview", "google/gemini-nano-banana-2.1",
    "google/gemini-omni-1.2-flash", "google/lyria-3-clip-preview", "google/lyria-3-pro-preview",
    "google/veo-3.1-fast-generate-001", "google/veo-3.1-generate-001", "google/veo-3.1-lite-generate-001",
    # inclusionai/ (3)
    "inclusionai/ling-3.0-flash", "inclusionai/ling-3.2-air", "inclusionai/lingsante-3.1-air-vl",
    # minimax/ (10)
    "minimax/minimax-h3", "minimax/minimax-h3-image", "minimax/minimax-h3-image-highspeed", "minimax/minimax-h3-max",
    "minimax/minimax-m2.5", "minimax/minimax-m2.5-highspeed", "minimax/minimax-m2.7",
    "minimax/minimax-m2.7-highspeed", "minimax/minimax-m3", "minimax/minimax-m3.1-flash",
    # moonshot/ (6)
    "moonshot/kimi-k2.6", "moonshot/kimi-k2.7-code", "moonshot/kimi-k3", "moonshot/kimi-k3.1-pro",
    "moonshot/kimi-k3.1-pro-free", "moonshot/kimi-k3.1-pro-highspeed",
    # nvidia/ (4)
    "nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nemotron-3-ultra-550b-a55b-262k", "nvidia/nemotron-3.5-super-vl",
    "nvidia/nemotron-3.5-super-vl-free",
    # openai/ (38)
    "openai/gpt-4.1", "openai/gpt-4.1-mini", "openai/gpt-4o", "openai/gpt-4o-mini", "openai/gpt-5",
    "openai/gpt-5-mini", "openai/gpt-5-nano", "openai/gpt-5.1", "openai/gpt-5.2", "openai/gpt-5.3-codex",
    "openai/gpt-5.4", "openai/gpt-5.4-mini", "openai/gpt-5.4-nano", "openai/gpt-5.5", "openai/gpt-5.5-pro",
    "openai/gpt-5.6-luna", "openai/gpt-5.6-luna-pro", "openai/gpt-5.6-sol", "openai/gpt-5.6-sol-pro",
    "openai/gpt-5.6-terra", "openai/gpt-5.6-terra-pro", "openai/gpt-6-astra", "openai/gpt-6-luna", "openai/gpt-6-sol",
    "openai/gpt-6.1-sol", "openai/gpt-6.1-terra", "openai/gpt-6.2-astra", "openai/gpt-6.2-sol", "openai/gpt-image-2",
    "openai/gpt-image-2.6-flare", "openai/gpt-image-2.6-sunburst", "openai/gpt-oss-120b-unmetered",
    "openai/gpt-oss-20b-unmetered", "openai/gpt-oss-safeguard-20b", "openai/o3", "openai/text-embedding-3-large",
    "openai/text-embedding-3-small", "openai/text-embedding-ada-002",
    # qwen/ (35)
    "qwen/qwen-flash", "qwen/qwen-flash-2025-07-28", "qwen/qwen-mt-flash", "qwen/qwen-mt-plus", "qwen/qwen-plus",
    "qwen/qwen-plus-2025-01-25", "qwen/qwen-plus-2025-04-28", "qwen/qwen-plus-2025-07-14",
    "qwen/qwen-plus-character-ja", "qwen/qwen-plus-latest", "qwen/qwen-vl-ocr", "qwen/qwen-vl-ocr-2025-11-20",
    "qwen/qwen3-coder-flash", "qwen/qwen3-coder-flash-2025-07-28", "qwen/qwen3-reranker-8b",
    "qwen/qwen3-vl-235b-a22b-instruct", "qwen/qwen3-vl-plus", "qwen/qwen3.5-122b-a10b", "qwen/qwen3.5-27b",
    "qwen/qwen3.5-35b-a3b", "qwen/qwen3.5-397b-a17b", "qwen/qwen3.5-flash", "qwen/qwen3.5-flash-2026-02-23",
    "qwen/qwen3.5-plus", "qwen/qwen3.5-plus-2026-02-15", "qwen/qwen3.6-35b-a3b", "qwen/qwen3.6-flash",
    "qwen/qwen3.6-plus", "qwen/qwen3.6-plus-2026-04-02", "qwen/qwen3.7-max", "qwen/qwen3.7-plus",
    "qwen/qwen3.8-27b-free", "qwen/qwen3.8-flash", "qwen/qwen3.8-max", "qwen/qwen4-max",
    # stepfun/ (5)
    "stepfun/step-3.5-flash", "stepfun/step-3.5-flash-2603", "stepfun/step-3.7-flash", "stepfun/step-5",
    "stepfun/step-5-preview",
    # tencent/ (5)
    "tencent/hy-mt2-lite", "tencent/hy-mt2-plus", "tencent/hy-mt2-pro", "tencent/hy3", "tencent/hy4-preview",
    # zai/ (22)
    "zai/glm-4-32b-0414-128k", "zai/glm-4.5", "zai/glm-4.5-air", "zai/glm-4.5-airx", "zai/glm-4.5-x", "zai/glm-4.5v",
    "zai/glm-4.6", "zai/glm-4.6v", "zai/glm-4.6v-flashx", "zai/glm-4.7", "zai/glm-4.7-flashx", "zai/glm-5",
    "zai/glm-5-turbo", "zai/glm-5.1", "zai/glm-5.2", "zai/glm-5.3", "zai/glm-5.3-flash", "zai/glm-5.3-flashx",
    "zai/glm-5.3-flashx-legal", "zai/glm-5.4", "zai/glm-5v-turbo", "zai/glm-ocr",
})
# canonical -> (the id the row named before 2026-12-03, the id it names now; None = off the table)
CHANGED = {
    "glm-5.3": ("z-ai/glm-5.3", "zai/glm-5.3"),
    "glm-5.3-flash": ("z-ai/glm-5.3-flash", "zai/glm-5.3-flash"),
    "deepseek-v4-flash": ("deepseek/deepseek-v4-flash", None),
}


def test_the_written_list_is_the_part_of_the_read_the_table_draws_from():
    assert len(LLMTR_LIST_2026_12_03) == 179
    assert {i.split("/", 1)[0] for i in LLMTR_LIST_2026_12_03} == set(PREFIXES)
    assert {v.split("/", 1)[0] for v in gw._VENDOR_MODELS["llmtr"].values()} <= set(PREFIXES)


# Rows added after that day, each from a later read of the same list (named by the day it was read).
LATER = {"qwen4-35b-a3b": ("qwen/qwen4-35b-a3b", "2026-12-05"),
         "claude-opus-5.6": ("anthropic/claude-opus-5.6", "2026-12-23"), "claude-sonnet-5.6": ("anthropic/claude-sonnet-5.6", "2026-12-23")}


def test_llmtr_names_only_ids_its_2026_12_03_list_carried():
    missing = {c: v for c, v in gw._VENDOR_MODELS["llmtr"].items()
               if v not in LLMTR_LIST_2026_12_03 and LATER.get(c, (None,))[0] != v}
    assert not missing, missing
    for c, (v, _) in LATER.items():
        assert v not in LLMTR_LIST_2026_12_03 and gw._VENDOR_MODELS["llmtr"].get(c) == v, c


def test_the_rows_that_moved_name_the_new_id_and_the_row_that_left_is_gone():
    table = gw._VENDOR_MODELS["llmtr"]
    for m, (before, now) in CHANGED.items():
        assert before not in LLMTR_LIST_2026_12_03, m
        assert before not in table.values(), m
        if now is None:
            assert m not in table, m
            assert not gw._conn_serves({"provider": "llmtr"}, m), m
        else:
            assert now in LLMTR_LIST_2026_12_03 and table.get(m) == now, (m, table.get(m))
            assert gw._map_model({"provider": "llmtr", "backend": "hermes"}, m) == now, m


def test_deepseek_v4_flash_is_still_offered_through_the_providers_that_carry_it():
    assert gw._vendor_models("openrouter")["deepseek-v4-flash"] == "deepseek/deepseek-v4-flash"
    assert gw._vendor_models("vercel")["deepseek-v4-flash"] == "deepseek/deepseek-v4-flash"
    assert any("deepseek-v4-flash" in c["models"] for c in gw._MODEL_CATALOG.values())
