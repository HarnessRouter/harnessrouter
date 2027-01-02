"""The 2026-11-29 catalog update, read that day from each vendor's own model and pricing pages and from the
aggregators' own lists (OpenRouter's and Vercel's /v1/models, TokenRouter's public /api/pricing). Twenty
models join, each a candidate placed beside its closest sibling, to be measured; grok-build-0.1 leaves
(xAI ended it on 2026-11-19); OpenRouter's names for grok-4.20, muse-wonder-1.0 and qwen3.8-max are the
ones it lists; the retiring models stay, with their announced dates beside the catalog. GLM-5.4 is not
added: Z.ai has no API for it yet (it was added on 2026-12-03, once Z.ai opened one: test_models_2026_12_03.py).
No default changed."""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
APP_PY = ROOT / "gateway" / "app.py"
RUNNER_PY = ROOT / "runner" / "server.py"
HARNESS_TS = ROOT / "ui" / "src" / "lib" / "harness.ts"

# canonical -> (the sibling it is placed beside, {provider: that provider's id}). Every id is copied from
# the day's research; a provider that does not list the model is absent here and must not carry it.
# The three Gemini 4 ids were placed beside gemini-4-argon, retired 2026-12-01 (Google redirects it to
# gemini-4-carbon, test_gemini_4_argon.py); gemini-3.8-flash, next in the family, reaches the same 26 bases.
NEW: dict[str, tuple[str, dict[str, str]]] = {
    "gemini-4-neon": ("gemini-3.8-flash", {"google": "gemini-4-neon", "openrouter": "google/gemini-4-neon",
                                         "vercel": "google/gemini-4-neon", "tokenrouter": "google/gemini-4-neon"}),
    "gemini-4-hydrogen": ("gemini-3.8-flash", {"google": "gemini-4-hydrogen", "openrouter": "google/gemini-4-hydrogen",
                                             "vercel": "google/gemini-4-hydrogen"}),
    "gemini-4-carbon": ("gemini-3.8-flash", {"google": "gemini-4-carbon", "openrouter": "google/gemini-4-carbon",
                                           "vercel": "google/gemini-4-carbon"}),
    "gpt-6.1-terra": ("gpt-6-astra", {"openai": "gpt-6.1-terra", "openrouter": "openai/gpt-6.1-terra",
                                      "vercel": "openai/gpt-6.1-terra"}),
    "grok-4.7": ("grok-4.6", {"openrouter": "x-ai/grok-4.7", "vercel": "spacexai/grok-4.7",
                              "tokenrouter": "x-ai/grok-4.7"}),
    "mistral-large-4": ("mistral-medium-3.5", {"openrouter": "mistralai/mistral-large-4-0",
                                               "vercel": "mistral/mistral-large-4"}),
    "muse-ember-1.0": ("muse-spark-1.3", {"openrouter": "meta/muse-ember", "vercel": "meta/muse-ember"}),
    # not on TokenRouter: it answered 400 to every turn carrying tool history (test instance, 2026-11-29)
    "kimi-k3.1-pro": ("kimi-k3", {"openrouter": "moonshotai/kimi-k3.1-pro", "vercel": "moonshotai/kimi-k3.1-pro"}),
    "qwen3.8-2.4t-a95b": ("qwen3.8-27b", {"openrouter": "qwen/qwen3.8-2.4t-a95b",
                                          "vercel": "alibaba/qwen3.8-2.4t-a95b"}),
    "qwen3.8-omni-flash": ("qwen3.8-flash", {"openrouter": "qwen/qwen3.8-omni-flash",
                                             "vercel": "alibaba/qwen3.8-omni-flash"}),
    "glm-5.3-flashx": ("glm-5.3-flash", {"openrouter": "z-ai/glm-5.3-flashx", "vercel": "zai/glm-5.3-flashx",
                                         "tokenrouter": "z-ai/glm-5.3-flashx"}),
    # off TokenRouter since 2026-12-07: its route to Tencent refused every turn on billing (_TOKENROUTER_NO_CHANNEL).
    # Placed beside hunyuan-4-preview that day; the preview left the catalog on 2026-12-09 (Tencent ended it on
    # 2026-12-07, test_models_2026_12_09.py), and the reach the two kept is the cross-vendor one, step-3.7-flash's.
    "hunyuan-4": ("step-3.7-flash", {"openrouter": "tencent/hy4", "vercel": "tencent/hy4"}),
    "hunyuan-4-flash": ("step-3.7-flash", {"openrouter": "tencent/hy4-flash", "vercel": "tencent/hy4-flash"}),
    "mimo-v2.6-pro": ("step-3.7-flash", {"openrouter": "xiaomi/mimo-v2.6-pro", "vercel": "xiaomi/mimo-v2.6-pro",
                                         "tokenrouter": "xiaomi/mimo-v2.6-pro"}),
    "mimo-v2.6-flash": ("step-3.7-flash", {"openrouter": "xiaomi/mimo-v2.6-flash", "vercel": "xiaomi/mimo-v2.6-flash",
                                           "tokenrouter": "xiaomi/mimo-v2.6-flash"}),
    "seed-2.1-turbo": ("step-3.7-flash", {"openrouter": "bytedance-seed/seed-2-1-turbo",
                                          "vercel": "bytedance/seed-2.1-turbo"}),
    "seed-2.0-lite": ("step-3.7-flash", {"openrouter": "bytedance-seed/seed-2.0-lite",
                                         "tokenrouter": "seed-2-0-lite-260428"}),
    "seed-2.0-mini": ("step-3.7-flash", {"openrouter": "bytedance-seed/seed-2.0-mini",
                                         "tokenrouter": "seed-2-0-mini-260428"}),
    # OpenRouter listed stepfun/step-5-preview until 2026-12-03 (it lists stepfun/step-5 since); Vercel still does
    "step-5-preview": ("step-3.7-flash", {"vercel": "stepfun/step-5-preview"}),
    # delisted by OpenRouter on 2026-12-02 and removed; listed again and back since 2026-12-09 (test_models_2026_12_09.py)
    "ling-3.2-flash": ("ling-3.0-flash", {"openrouter": "inclusionai/ling-3.2-flash"}),
}
# Every provider with a table of its own here; harnessrouter's is the hosted list, read at run time.
PROVIDERS = ("anthropic", "bedrock", "openai", "azure-foundry", "openrouter", "tokenrouter", "vercel", "llmtr",
             "google", "typesafe", "qoder")
# A base that offers the sibling offers the new id, and so does a base where the sibling is off for its own
# measured answer (_NOT_OFFERED): that is the sibling's, not the family's, as qwen4-max went to fast-agent.
# zcode and jiuwenswarm (0.44.0) take kimi's list (a chat route, so not the Responses-only gpt-6.1-terra), and
# fx (2026-12-09) takes it too, so each count but gpt-6.1-terra's and ling-3.2-flash's is THREE higher than on
# 2026-11-29; zcode's and jiuwenswarm's 0.44.0 columns measure them, and docs/support-matrix-notes.md
# says what fx's own column measured and what it did not. vimax offers what its own column passed
# (2026-12-08): the three gemini-4 ids, and of the others every one but the ids in NOT_ON_VIMAX, so those
# counts are one higher again (muse-ember-1.0 is not among vimax's).
NOT_ON_VIMAX = {"mimo-v2.6-pro",                      # one run, its follow-up off the question: left out
                "seed-2.0-lite", "seed-2.0-mini"}    # not among the candidates of its column
BASES = {"gemini-4-neon": 33, "gemini-4-hydrogen": 33, "gemini-4-carbon": 33, "gpt-6.1-terra": 8,
         "muse-ember-1.0": 30, "ling-3.2-flash": 2}   # every other new id: 32, or 31 where vimax does not offer it

# The release-day list prices as each vendor's own page gave them, per 1M tokens: (what the vendor says
# of the model, the price, the page). There is no price table in this tree (billing reads the engine's);
# the list prices live in the catalog's comment, as every line's do. Changing one here has to be a
# decision made there too.
READ = "read 2026-11-29"
GOOGLE = "https://ai.google.dev/gemini-api/docs/pricing"
ALIBABA = "https://www.alibabacloud.com/help/en/model-studio/model-pricing"
TENCENT = "https://www.tencentcloud.com/document/product/1300/78937"
XIAOMI = "https://mimo.mi.com/docs/en-US/price/pay-as-you-go"
BYTEPLUS = "https://docs.byteplus.com/docs/en/modelark/model-pricing.md"
PRICES = {
    "gemini-4-neon": ("Google, released 2026-11-18",
                      "$3 in / $15 out, cached $0.15, one tier, implicit caching only", GOOGLE),
    "gemini-4-hydrogen": ("Google, released 2026-11-12", "$1.50 in / $7.50 out, cached $0.075, one tier", GOOGLE),
    "gemini-4-carbon": ("Google, released 2026-11-10",
                        "$2 in / $10 out, cached $0.10 through 2026-11-30, then $4 / $20, cached $0.20 from 2026-12-01",
                        GOOGLE),
    "gpt-6.1-terra": ("OpenAI, released 2026-10-26",
                      "$1 in / $5 out, cached $0.05, cache write $1.25, and above 272k prompt tokens $2 / $7.50, "
                      "cached $0.10, cache write $2.50", "https://developers.openai.com/api/docs/pricing"),
    "grok-4.7": ("xAI, released 2026-09", "$2 in / $6 out, cached $0.50, and from 200k prompt tokens $4 / $12, cached $1",
                 "https://docs.x.ai/developers/models"),
    "mistral-large-4": ("Mistral, mistral-large-4-0, released 2026-10-05", "$0.70 in / $2.10 out, cached $0.07, one tier",
                        "https://docs.mistral.ai/inference/pricing"),
    "muse-ember-1.0": ("Meta, on the aggregators since 2026-11-09",
                       "$0.10 in / $0.50 out, cached $0.004, and above 200k input tokens $0.30 / $1.50, cached $0.012",
                       "https://dev.meta.ai/docs/pricing-rate-limits"),
    "kimi-k3.1-pro": ("Moonshot, on the aggregators since 2026-10-23",
                      "$2 in / $10 out, cached $0.20, cache write $2 for 5 min", "https://platform.kimi.ai/docs/pricing/chat"),
    "qwen3.8-2.4t-a95b": ("Alibaba, released 2026-08-12",
                          "$2 in / $6 out, no cache price published, one tier up to 1M", ALIBABA),
    "qwen3.8-omni-flash": ("Alibaba, released 2026-09-17", "$0.15 in / $0.47 out, cached $0.016", ALIBABA),
    "glm-5.3-flashx": ("Z.ai, on the aggregators since 2026-09-18", "$0.37 in / $1.25 out, cached $0.075",
                       "https://docs.z.ai/guides/overview/pricing"),
    "hunyuan-4": ("Tencent, hy4, on the aggregators since 2026-11-03",
                  "$0.834 in / $2.501 out, cached $0.042, billed at half that until 2026-12-31 23:59:59 Beijing time",
                  TENCENT),
    "hunyuan-4-flash": ("Tencent, hy4-flash, on the aggregators since 2026-11-16",
                        "$0.07 in / $0.281 out, cached $0.003, billed at half that until 2026-11-30 04:00 UTC", TENCENT),
    "mimo-v2.6-pro": ("Xiaomi, released 2026-09-22", "$0.435 in / $0.87 out, cached $0.0036", XIAOMI),
    "mimo-v2.6-flash": ("Xiaomi, released 2026-09-22", "$0.14 in / $0.28 out, cached $0.0028", XIAOMI),
    "seed-2.1-turbo": ("ByteDance, dola-seed-2-1-turbo, version 260628",
                       "$0.50 in / $2.50 out, cached $0.10, up to 256k", BYTEPLUS),
    "seed-2.0-lite": ("ByteDance, seed-2-0-lite-260428",
                      "$0.25 in / $2 out, cached $0.05 up to 128k, and above it $0.50 / $4, cached $0.10", BYTEPLUS),
    "seed-2.0-mini": ("ByteDance, seed-2-0-mini-260428",
                      "$0.10 in / $0.40 out, cached $0.02 up to 128k, and above it $0.20 / $0.80, cached $0.04", BYTEPLUS),
    "step-5-preview": ("StepFun, on OpenRouter since 2026-10-08 and Vercel since 2026-09-20",
                       "$1 in / $2.70 out, cached $0.10", "https://platform.stepfun.ai/docs/en/guides/pricing/details"),
    "ling-3.2-flash": ("Ant Group, Ling-3.2-flash, released 2026-11-05",
                       "¥2 in / ¥6 out, cached ¥0.40 on Ant's own API, which bills in CNY only, and Ant's own USD price "
                       "for its OpenRouter listing $0.30 / $0.90, cached $0.06",
                       "https://developer.ant-ling.com/en/docs/models/price/"),
}
# Retiring, still served: the vendor's announced date and replacement, beside the catalog. hunyuan-4-preview was here
# until Tencent ended it on 2026-12-07; it left the catalog on 2026-12-09 (test_models_2026_12_09.py).
RETIRING = {
    "gemini-3.5-flash": "deprecated on the Gemini API 2026-10-08, where Google answers it with gemini-3.6-flash",
    "gemini-3.7-flash": "AI retires it 2027-01-28, replacement gemini-4-hydrogen",
    "kimi-k2.7-code": "closed to new Moonshot users since 2026-10-31, retirement planned for the end of December 2026",
    "mistral-medium-3.5": "deprecated 2026-10-31, retired 2027-04-30, replacement mistral-large-4",
    "gpt-5.3-codex": "deprecated (notice 2026-10-01), shut down 2027-04-01, replacement gpt-6-sol",
    # V4.1-Flash-1017 until DeepSeek's 2026-12-14 update; its pricing page names 1214 since (read 2026-12-15)
    "deepseek-v4-flash": "retired 2026-09-10; DeepSeek's own API runs the name on V4.1-Flash-1214 (its pricing page, "
                         "read 2026-12-15)",
}
# The defaults as they stood before: adding candidates and taking out grok-build-0.1 changes none of them.
DEFAULTS = {
    "codex": "gpt-6.1-sol", "claude": "claude-sonnet-5.5", "hermes": "gpt-6.1-sol", "dsh": "deepseek-v4-pro",
    "opencode": "gpt-6.1-sol", "aider": "gpt-6.1-sol", "kimi": "kimi-k3", "minimax": "minimax-m3",
    "grok": "grok-4.6", "openhands": "claude-sonnet-5.5", "cheetahclaws": "claude-sonnet-5.5", "agentzero": "gpt-6.1-sol",
    "qwen": "qwen3.7-max", "cline": "claude-sonnet-5.5", "pi": "gpt-6.1-sol", "gemini": "gemini-3.8-flash",
    "omp": "gpt-6.1-sol", "goose": "gpt-6.1-sol", "kilo": "gpt-6.1-sol", "mimo": "gpt-6.1-sol",
    "jcode": "claude-sonnet-5.5", "opensquilla": "claude-sonnet-5.5", "nanobot": "claude-sonnet-5.5", "zeroclaw": "claude-sonnet-5.5",
    "vibe": "claude-sonnet-5.5", "docker-agent": "claude-sonnet-5.5", "fast-agent": "claude-sonnet-5.5", "dcode": "gpt-6.1-sol",
    "systemone": "jev-latest", "qoder": "ultimate",
    "realtime": "gpt-realtime-2.1",  # the Realtime base (voice calls), its own speech model
    "browser-use": "",
    "tradingagents": "claude-sonnet-5.5",
    "vimax": "gpt-5.5",  # ViMax, still qualifying: ViMax's own default, one of the 68 its column passed
    "dassi": "claude-sonnet-5.5",      # opt-in (2026-12-28), on the chat bases' shared default
    "deeptutor": "claude-sonnet-5.5",  # opt-in, on the chat bases' shared default
    "zcode": "claude-sonnet-5.5",   # Z Code, opt-in: measured, never gpt-5.4 (Richard 2026-12-05)
    "jiuwenswarm": "claude-sonnet-5.5",    # 0.44.0: measured, never gpt-5.4
    # fx, opt-in (2026-12-09): claude-sonnet-5.5 as well — _CHAT_BASE_DEFAULT, the default every
    # chat-completions base here starts on; no column has compared models on it yet.
    "fx": "claude-sonnet-5.5",
}


def _src() -> str:
    return re.sub(r"\s*\n\s*#\s*", " ", APP_PY.read_text())


def _bases(model: str) -> set[str]:
    return {b for b, c in gw._MODEL_CATALOG.items() if model in c["models"]}


def test_each_provider_that_lists_a_new_model_names_it_by_its_own_id_and_no_other_carries_it():
    for m, (_, slugs) in NEW.items():
        for p in PROVIDERS:
            table = gw._vendor_models(p)
            if p in slugs:
                assert table.get(m) == slugs[p], (m, p, table.get(m))
            else:
                assert m not in table, (m, p)


def test_the_slug_reaches_the_wire():
    backend = {"gpt-6.1-terra": "codex", "ling-3.2-flash": "hermes"}
    for m, (_, slugs) in NEW.items():
        for p, slug in slugs.items():
            b = backend.get(m, "gemini" if p == "google" else "pi")
            assert gw._map_model({"provider": p, "backend": b}, m) == slug, (m, p)


def test_an_aggregator_that_does_not_list_one_holds_it_in_its_no_channel_set():
    for m, (_, slugs) in NEW.items():
        assert (m in gw._TOKENROUTER_NO_CHANNEL) == ("tokenrouter" not in slugs), m
        assert (m in gw._VERCEL_NO_CHANNEL) == ("vercel" not in slugs), m
        assert (m in gw._OPENROUTER_NO_CHANNEL) == ("openrouter" not in slugs), m
    assert gw._OPENROUTER_NO_CHANNEL == {"step-5-preview", "muse-ember-1.1", "hunyuan-3", "ling-3.0-flash"}   # 1.1 since 2026-12-09, hy3 2026-12-11, ling-3.0-flash 2026-12-22


def test_each_is_offered_where_its_sibling_reaches_and_nowhere_else():
    for m, (sibling, _) in NEW.items():
        reach = _bases(sibling) | {b for b, gone in gw._NOT_OFFERED.items() if sibling in gone}
        if m in NOT_ON_VIMAX:
            reach -= {"vimax"}       # vimax offers what its own column passed, not a sibling's reach
        off = {b for b, gone in gw._NOT_OFFERED.items() if m in gone}
        expected_off = {"dassi", "tradingagents"} if m == "step-5-preview" else {"deeptutor", "tradingagents"} if m == "grok-4.7" else set()
        assert off == expected_off, m
        assert _bases(m) == reach - off, (m, sorted(_bases(m) ^ reach))
        # the default reach: 26 bases on 2026-11-29, then zcode and jiuwenswarm (0.44.0) and
        # fx (2026-12-09), each taking kimi's list, vimax where its own column passed the id, and dassi (2026-12-28)
        assert len(_bases(m)) == BASES.get(m, 31 if m in NOT_ON_VIMAX else 32) - len(off), (m, len(_bases(m)))
    # the vendor-locked and still-qualifying bases are left alone
    for base in ("claude", "systemone", "qoder"):
        assert not (set(NEW) & set(gw._MODEL_CATALOG[base]["models"])), base
    assert set(NEW) & set(gw._MODEL_CATALOG["codex"]["models"]) == {"gpt-6.1-terra"}
    assert set(NEW) & set(gw._MODEL_CATALOG["gemini"]["models"]) == {"gemini-4-neon", "gemini-4-hydrogen",
                                                                      "gemini-4-carbon"}
    assert {"mimo-v2.6-pro", "mimo-v2.6-flash"} <= set(gw._MODEL_CATALOG["mimo"]["models"])


def test_each_sits_in_its_family_newest_first():
    o = list(gw._MODEL_ORDER)
    for m in NEW:
        assert o.count(m) == 1, m

    def run(*ids):
        i = o.index(ids[0])
        assert o[i:i + len(ids)] == list(ids), ids
    run("gpt-6.1-sol", "gpt-6.1-terra", "gpt-6-astra")
    run("gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon", "gemini-3.8-flash")   # argon retired 2026-12-01
    run("grok-4.7", "grok-4.6")
    run("muse-spark-1.1", "muse-ember-1.1", "muse-ember-1.0", "muse-glimmer-1.5",
        "muse-glimmer-30b")   # ember 1.1 since 2026-12-09, glimmer 1.5 since 2026-12-19
    run("kimi-k3.1-pro", "kimi-k3")
    run("qwen4-max", "qwen3.8-max", "qwen4-35b-a3b", "qwen3.8-2.4t-a95b", "qwen3.8-flash", "qwen3.8-omni-flash", "qwen3.8-27b")
    run("glm-5.3", "glm-5.3-flashx", "glm-5.3-flash")
    run("mistral-large-4", "mistral-medium-3.5")
    run("step-5-preview", "step-3.7-flash")
    run("hunyuan-4", "hunyuan-4-flash", "hunyuan-3")   # hunyuan-4-preview out since 2026-12-09
    run("ling-3.2-flash", "ling-3.0-flash", "mimo-v2.6-pro", "mimo-v2.6-flash",
        "seed-2.1-turbo", "seed-2.0-lite", "seed-2.0-mini")
    assert o[-1] == "seed-2.0-mini"


def test_gpt_6_1_terra_is_responses_only_and_never_on_a_chat_only_base():
    assert "gpt-6.1-terra" in gw.RESPONSES_ONLY_MODELS
    assert _bases("gpt-6.1-terra") == _bases("gpt-6-astra") == {"codex", "hermes", "pi", "dsh", "opencode", "omp",
                                                                "kilo", "mimo"}
    assert not (_bases("gpt-6.1-terra") & set(gw.CHAT_ONLY_BACKENDS))
    assert "gpt-6.1-terra" not in gw._MODEL_CATALOG["dcode"]["models"]   # as no Responses-only id is there
    for m in NEW:
        if m != "gpt-6.1-terra":
            assert m not in gw.RESPONSES_ONLY_MODELS, m


def test_the_gemini_cli_pins_the_new_gemini_ids_and_hosted_dcode_refuses_them_as_the_family():
    pinned = re.search(r"GEMINI_MODELS = \((.*?)\)", RUNNER_PY.read_text(), re.S).group(1)
    for m in ("gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon"):
        assert f'"{m}"' in pinned, m
        assert gw._channel_refuses("harnessrouter", "dcode", m)
    new = {"gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon"}
    assert new <= set(gw._MODEL_CATALOG["gemini"]["models"]) and new <= set(gw._vendor_models("google"))


def test_vision_and_text_only_wait_for_a_measurement():
    for m in NEW:
        assert m not in gw._VISION_CAPABLE and m not in gw._TEXT_ONLY_INPUT, m


def test_the_list_prices_read_that_day_are_written_beside_the_catalog():
    src = _src()
    for m, (facts, price, page) in PRICES.items():
        assert f"{m} ({facts}): {price} ({page}, {READ})" in src, m
    assert set(PRICES) == set(NEW)
    assert "NOT YET MEASURED. Each is a candidate placed beside its closest sibling" in src


def test_the_retiring_models_stay_with_their_dates_beside_the_catalog():
    src = _src()
    for m, said in RETIRING.items():
        assert f"{m}: " in src and said in src, m
        assert m in gw._MODEL_ORDER and _bases(m), m


def test_glm_5_4_was_not_added_that_day_and_the_note_says_why():
    """Not on 2026-11-29: Z.ai served it in its GLM Coding Plan only. Z.ai opened it on its API on 2026-12-02 and
    it joined on 2026-12-03 (test_models_2026_12_03.py); the day's note stays, with that date after it."""
    src = _src()
    assert "GLM-5.4 (Z.ai, 2026-11-23) is not added: Z.ai serves it in its GLM Coding Plan only" in src
    assert "(https://docs.z.ai/guides/llm/glm-5.4, read 2026-11-29)" in src
    assert "It was added on 2026-12-03, once Z.ai opened it on its API" in src
    assert "glm-5.4" not in NEW


def test_grok_build_0_1_is_gone_everywhere():
    gone = "grok-build-0.1"
    for p, table in gw._VENDOR_MODELS.items():
        assert gone not in table and not any("grok-build" in str(v) for v in table.values()), p
    assert gone not in gw._MODEL_ORDER
    assert not any(gone in c["models"] for c in gw._MODEL_CATALOG.values())
    assert not any(gone in g for g in gw._NOT_OFFERED.values())
    assert not any(gone in r for r in gw._CHANNEL_REFUSES.values())
    for t in (gw._OPENROUTER_RESLUG, gw._VERCEL_RESLUG, gw._TOKENROUTER_NO_CHANNEL, gw._VERCEL_NO_CHANNEL,
              gw._OPENROUTER_NO_CHANNEL):
        assert gone not in t
    if HARNESS_TS.exists():
        assert gone not in HARNESS_TS.read_text()
    assert gw._MODEL_CATALOG["grok"]["default"] == "grok-4.6"   # its default was never grok-build-0.1


def test_openrouter_is_asked_for_the_names_it_lists():
    """grok-4.20, muse-wonder-1.0 and qwen3.8-max: the shared table holds TokenRouter's (or Vercel's) name, and
    OpenRouter's own list names each differently (x-ai/grok-4.20-beta, meta/muse-wonder-1.0 and the plain
    qwen/qwen3.8-max are not on it, read 2026-11-29)."""
    want = {"grok-4.20": "x-ai/grok-4.20", "muse-wonder-1.0": "meta/muse-wonder", "qwen3.8-max": "qwen/qwen3.8-max-0902"}
    for m, slug in want.items():
        assert gw._vendor_models("openrouter")[m] == slug, m
        assert gw._map_model({"provider": "openrouter", "backend": "hermes"}, m) == slug, m
    assert gw._vendor_models("tokenrouter")["grok-4.20"] == "x-ai/grok-4.20-beta"
    assert "qwen3.8-max" not in gw._vendor_models("tokenrouter")    # serves qwen3.8-max-vl (2026-12-07)
    assert gw._vendor_models("vercel")["muse-wonder-1.0"] == "meta/muse-wonder-1.0"
    assert gw._vendor_models("vercel")["grok-4.20"] == "spacexai/grok-4.20-reasoning"


def test_vercel_carries_nemotron_3_5_lightning_again_as_the_candidate_for_its_re_measure():
    assert gw._vendor_models("vercel")["nemotron-3.5-lightning"] == "nvidia/nemotron-3.5-lightning"
    assert "nemotron-3.5-lightning" not in gw._VERCEL_NO_CHANNEL
    assert "AS THE CANDIDATE FOR THAT RE-MEASURE, not as a measured pass" in _src()


def test_no_default_changed():
    assert {b: c["default"] for b, c in gw._MODEL_CATALOG.items()} == DEFAULTS
    assert not any(c["default"] in NEW for c in gw._MODEL_CATALOG.values())


def test_kimi_k3_1_pro_is_not_offered_through_tokenrouter():
    """TokenRouter answered 400 to every kimi-k3.1-pro turn that carried tool history, on two bases; Vercel did not."""
    assert "kimi-k3.1-pro" in gw._TOKENROUTER_NO_CHANNEL
    assert "kimi-k3.1-pro" not in gw._VENDOR_MODELS["tokenrouter"]
