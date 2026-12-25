"""The 2026-12-25 catalog update: kimi-k3.2-flash (Moonshot) and hunyuan-4.1-flash (Tencent), offered where kimi-k3.1-pro and
hunyuan-4 are. Their ids are read from the aggregators' own lists, their prices from the vendors' pages."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "runner")]
import app as gw  # noqa: E402
import reasoning  # noqa: E402

KIMI, HY = "kimi-k3.2-flash", "hunyuan-4.1-flash"
SIB = {KIMI: "kimi-k3.1-pro", HY: "hunyuan-4"}
SLUG = {KIMI: "moonshotai/kimi-k3.2-flash", HY: "tencent/hy4.1-flash"}


def _bases(model: str) -> set[str]:
    return {b for b, c in gw._MODEL_CATALOG.items() if model in c["models"]}


@pytest.mark.parametrize("m", SIB)
def test_openrouter_and_vercel_name_it_by_their_id_and_no_other_carries_it(m):
    assert {p: gw._vendor_models(p)[m] for p in gw._VENDOR_MODELS if m in gw._vendor_models(p)} == {
        "openrouter": SLUG[m], "vercel": SLUG[m]}
    for p in ("openrouter", "vercel"):
        for b in ("hermes", "pi", "opencode", "kimi"):
            assert gw._map_model({"provider": p, "backend": b}, m) == SLUG[m]
    assert m in gw._TOKENROUTER_NO_CHANNEL


@pytest.mark.parametrize("m", SIB)
def test_it_is_offered_where_its_sibling_is_and_just_before_it(m):
    assert _bases(m) == _bases(SIB[m]) - {"vimax"} and len(_bases(m)) == 28
    for b in _bases(m):
        ms = gw._MODEL_CATALOG[b]["models"]
        assert ms.count(m) == 1 and ms.index(m) + 1 == ms.index(SIB[m]), b
    o = list(gw._MODEL_ORDER)
    assert o.count(m) == 1 and o.index(m) + 1 == o.index(SIB[m])


def test_no_default_changed_and_no_base_refuses_them():
    assert not any(c["default"] in SIB for c in gw._MODEL_CATALOG.values())
    assert not any(set(SIB) & set(v) for v in [*gw._NOT_OFFERED.values(), *gw._CHANNEL_REFUSES.values()])


def test_the_console_lists_them_on_every_base_that_offers_them():
    ts = (ROOT / "ui/src/lib/harness.ts").read_text()
    for m in SIB:
        assert ts.count(f"'{m}'") == len(_bases(m)), m


def test_both_take_pictures():
    assert set(SIB) <= set(gw._TAKES_PICTURES) and not set(SIB) & set(gw._TEXT_ONLY_INPUT)


@pytest.mark.parametrize("base_url", ["https://ai-gateway.vercel.sh/v1", "https://openrouter.ai/api/v1"])
def test_thinking_is_never_asked_off_for_kimi_k3_2_flash(base_url):
    """Moonshot's quickstart: it "always has thinking mode enabled"; off becomes the least it takes."""
    body = json.dumps({"model": SLUG[KIMI], "messages": []}).encode()
    out, level = reasoning.apply(body, "chat", base_url, "none")
    assert level == "low" and "none" not in out.decode()
    assert reasoning.levels_for(SLUG[KIMI]) == ("low", "medium", "high", "xhigh")
    assert reasoning.levels_for("moonshotai/kimi-k3") == ("none", "low", "medium", "high")
    assert reasoning.levels_for(SLUG[HY]) == ()                      # not measured: sent no level


def test_the_prices_read_that_day_are_written_beside_the_catalog():
    src = re.sub(r"\s*\n\s*#\s*", " ", (ROOT / "gateway/app.py").read_text())
    assert "kimi-k3.2-flash (Moonshot, on the aggregators since 2026-12-25): $0.30 in / $1.20 out, cached $0.006, cache write $0.30" in src
    assert "hunyuan-4.1-flash (Tencent, Hy4.1 flash, on the aggregators since 2026-12-23, open weights): $0.07 in / $0.281 out, cached $0.003" in src
