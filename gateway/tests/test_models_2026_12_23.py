"""The 2026-12-23 catalog update: claude-opus-5.6 and claude-sonnet-5.6 (Anthropic, 2026-12-21), offered where their 5.5
siblings are. Their ids are read from Anthropic's models overview, AWS's model cards and the aggregators' own lists."""
from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "runner")]
import app as gw  # noqa: E402
import reasoning  # noqa: E402

OPUS, SONNET = "claude-opus-5.6", "claude-sonnet-5.6"
NEW = (OPUS, SONNET)
OLD = {m: m.replace("5.6", "5.5") for m in NEW}
AGGREGATORS = ("openrouter", "vercel", "tokenrouter", "llmtr")


def _bases(model: str) -> set[str]:
    return {b for b, c in gw._MODEL_CATALOG.items() if model in c["models"]}


@pytest.mark.parametrize("m", NEW)
def test_each_provider_names_it_by_its_own_id_and_no_other_carries_it(m):
    dashed = m.replace("5.6", "5-6")
    want = {"anthropic": dashed, "bedrock": f"us.anthropic.{dashed}", **{p: f"anthropic/{m}" for p in AGGREGATORS}}
    assert {p: gw._vendor_models(p)[m] for p in gw._VENDOR_MODELS if m in gw._vendor_models(p)} == want
    for p in want:
        assert gw._map_model({"provider": p, "backend": "hermes"}, m) == want[p]


@pytest.mark.parametrize("m", NEW)
def test_it_is_offered_where_its_sibling_is_and_just_before_it(m):
    more = {"goose"} if m == OPUS else set()      # goose offers no earlier Opus 5; this one passed there on three providers
    assert _bases(m) == _bases(OLD[m]) | more and len(_bases(m)) == 30
    for b in _bases(m) - more:
        ms = gw._MODEL_CATALOG[b]["models"]
        assert ms.count(m) == 1 and ms.index(m) + 1 == ms.index(OLD[m]), b
    o = list(gw._MODEL_ORDER)
    assert o.count(m) == 1 and o.index(m) + 1 == o.index(OLD[m])


@pytest.mark.parametrize("m", NEW)
def test_a_route_that_refuses_its_sibling_refuses_it(m):
    of = lambda x: {k for k, v in gw._CHANNEL_REFUSES.items() if x in v}  # noqa: E731
    assert of(OLD[m]) == {("tokenrouter", "dcode"), ("tokenrouter", "roder")}
    assert of(m) == of(OLD[m]) | {("anthropic", "jcode")} | ({("anthropic", "agentzero")} if m == SONNET else set())      # jcode's own list, below


def test_no_default_changed():
    assert gw._CHAT_BASE_DEFAULT == "claude-sonnet-5.5"
    assert not any(c["default"] in NEW for c in gw._MODEL_CATALOG.values())


def test_the_console_lists_them_on_every_base_that_offers_them():
    ts = (ROOT / "ui/src/lib/harness.ts").read_text()
    for m in NEW:
        assert ts.count(f"'{m}'") == len(_bases(m)), m


@pytest.mark.parametrize("route, base_url", [("anthropic", "https://api.anthropic.com"), ("vercel", "https://ai-gateway.vercel.sh"),
                                             ("openrouter", "https://openrouter.ai/api"), ("tokenrouter", "https://api.tokenrouter.com")])
@pytest.mark.parametrize("mid", ["claude-opus-5-6", "claude-sonnet-5-6", "anthropic/claude-opus-5.6", "anthropic/claude-sonnet-5.6"])
def test_thinking_is_never_asked_off_for_them(route, base_url, mid):
    """The API refuses thinking.type disabled, between_tools and enabled for both: off becomes the least they take."""
    body = json.dumps({"model": mid, "max_tokens": 900, "messages": []}).encode()
    out, level = reasoning.apply(body, "messages", base_url, "none", route=route)
    assert level == "low" and json.loads(out)["thinking"] == {"type": "adaptive"}
    assert json.loads(out)["output_config"] == {"effort": "low"}
    out, level = reasoning.apply(body, "chat", base_url, "none", route=route)
    assert json.loads(out)["reasoning_effort"] == level == "low"
    # and their siblings are as they were: still turned off where the route can
    assert "none" in reasoning.levels_for(mid.replace("5-6", "5-5").replace("5.6", "5.5"))


def test_the_prices_read_that_day_are_written_beside_the_catalog():
    src = re.sub(r"\s*\n\s*#\s*", " ", (ROOT / "gateway/app.py").read_text())
    assert "claude-opus-5.6 (Anthropic, 2026-12-21): $4 in / $20 out, cache read $0.20, cache write $5 (5 minutes) or $8" in src
    assert "claude-sonnet-5.6 (Anthropic, 2026-12-21): $2 in / $10 out, cache read $0.10, cache write $2.50 or $4" in src

STORED = ("claude-fable-5", "claude-fable-5-1", "claude-fable-5-2", "claude-opus-5.6")
STORAGE_NOTE = ("Anthropic or the cloud provider keeps requests to this model for 30 days, in limited cases longer. "
                "They aren't used for training without permission.")
ANTHROPIC_SAID = ("invalid_request_error: In order to access this model, your organization or workspace must have data "
                  "retention enabled.")
BEDROCK_SAID = "ValidationException: This model is not available under data retention mode 'default'."


def test_the_storage_note_comes_from_one_field_and_only_for_the_models_that_have_it():
    for m in {x for c in gw._MODEL_CATALOG.values() for x in c["models"]} | set(STORED):
        want = {"provider_storage_days": 30, "storage_note": STORAGE_NOTE} if m in STORED else {}
        assert gw._model_storage(m) == want, m
    assert gw._model_storage("anthropic/claude-opus-5.6") and not gw._model_storage("claude-sonnet-5.6")


def test_the_days_said_are_the_fields(monkeypatch):
    monkeypatch.setattr(gw, "_PROVIDER_STORAGE_DAYS", {"claude-opus-5-6": 7})
    assert "for 7 days" in gw._model_storage(OPUS)["storage_note"]


@pytest.mark.parametrize("said, status", [(ANTHROPIC_SAID, 400), (BEDROCK_SAID, 400), (BEDROCK_SAID, 403)])
def test_an_account_that_keeps_no_requests_is_a_final_refusal_of_the_model_not_of_the_key(said, status):
    assert gw._relay_refusal_kind(status, said) == "model"
    assert gw._provider_failure_kind(f"API Error: {status} {said}") == "model"
    assert gw._relay_refusal_kind(400, "invalid_request_error: messages: field required") == ""


@pytest.mark.parametrize("provider, said, way", [
    ("anthropic", ANTHROPIC_SAID, "Turn on data retention for that workspace in the Claude Console"),
    ("bedrock", BEDROCK_SAID, "Change the mode in Amazon Bedrock"),
    ("vercel", ANTHROPIC_SAID, "Change that setting with Vercel AI Gateway")])
def test_the_turn_says_the_setting_to_change_and_never_to_try_again(provider, said, way):
    out = _say(provider, said)
    assert way in out and out.endswith("or choose another model.")
    assert not re.search(r"try (?:the task )?again|report it|was refused|enable this one", out, re.I), out
    assert "refused this model" in _say(provider, "model_not_found: no such model")   # any other model refusal, as before


def _say(provider: str, said: str) -> str:
    return gw._refusal_message({"provider": provider}, said, "model")


def test_every_list_of_models_carries_the_note():
    rows = {m["id"]: m for m in asyncio.run(gw._harness_models_view({}, "claude"))["models"]}
    assert rows[OPUS]["storage_note"] == STORAGE_NOTE and "storage_note" not in rows[SONNET]
    src = (ROOT / "gateway/app.py").read_text()
    assert src.count('**_model_storage(m["id"])') == 1      # the bases list, which writes its own entries


@pytest.mark.parametrize("mid", NEW)
def test_jcode_is_not_offered_them_on_a_direct_anthropic_connection(mid):
    """Its own Anthropic provider does not list them; every other route and every other base keeps them."""
    assert gw._channel_refuses("anthropic", "jcode", mid) and not gw._channel_refuses("anthropic", "jcode", OLD[mid])
    assert not any(gw._channel_refuses(p, "jcode", mid) for p in ("openrouter", "vercel"))
    assert not gw._channel_refuses("anthropic", "claude", mid)


def test_agentzero_is_not_offered_sonnet_on_a_direct_anthropic_connection():
    """Anthropic declined every first turn of that pair, and none of its sibling's."""
    assert gw._channel_refuses("anthropic", "agentzero", SONNET)
    assert not any(gw._channel_refuses("anthropic", "agentzero", m) for m in (OPUS, OLD[SONNET]))
    assert not any(gw._channel_refuses(p, "agentzero", SONNET) for p in ("openrouter", "vercel"))
