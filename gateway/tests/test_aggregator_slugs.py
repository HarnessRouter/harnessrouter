"""OpenRouter's dated rename stays on OpenRouter's list only. TokenRouter, which kept the plain slug, no longer
offers qwen3.8-max at all: it serves qwen3.8-max-vl under that name (2026-12-07, _TOKENROUTER_NO_CHANNEL)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402


def test_tokenrouter_serves_the_plain_slug_and_openrouter_the_dated_one():
    assert "qwen3.8-max" not in gw._VENDOR_MODELS["tokenrouter"]                 # it serves another model
    assert gw._VENDOR_MODELS["openrouter"]["qwen3.8-max"] == "qwen/qwen3.8-max-0902"


def test_the_mapper_hands_each_aggregator_its_own_name():
    assert gw._map_model({"provider": "openrouter", "backend": "hermes"}, "qwen3.8-max") == "qwen/qwen3.8-max-0902"
