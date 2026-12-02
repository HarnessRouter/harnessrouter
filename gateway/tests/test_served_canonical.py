"""A regional inference-profile name is the asked model.

An aggregator may answer a call it served through a regional inference profile with the profile's name
(served='global.openai.gpt-6-luna' for gpt-6-luna). It is the asked model, so _same_model must read it as the same one,
and any other model under the prefix must still read as different."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as gw  # noqa: E402


def test_a_regional_profile_name_is_the_asked_model():
    assert gw._served_canonical("global.openai.gpt-6-luna") == "openai/gpt-6-luna"
    assert gw._served_canonical("us.anthropic.claude-haiku-5-5") == "anthropic/claude-haiku-5-5"
    assert gw._served_canonical("openai/gpt-6-luna") == "openai/gpt-6-luna"           # any other name as it was
    assert gw._same_model("openai/gpt-6-luna", "global.openai.gpt-6-luna")
    assert gw._same_model("gpt-6-luna", "GLOBAL.OpenAI.gpt-6-luna")
    assert gw._same_model("anthropic/claude-haiku-5-5", "us.anthropic.claude-haiku-5-5")
    assert gw._same_model("openai/gpt-5.4", "eu.openai.gpt-5.4")                      # a dotted model name survives
    assert gw._same_model("openai/gpt-6-luna", "apac.openai.gpt-6-luna-2026-09-22")   # with a dated suffix too


def test_another_model_under_the_prefix_still_reads_as_different():
    assert not gw._same_model("openai/gpt-6-luna", "global.openai.gpt-6-sol")
    assert not gw._same_model("openai/gpt-6-luna", "global.openai.gpt-6-luna-mini")
    assert not gw._same_model("openai/gpt-6-luna", "global.openai.gpt-5.4")
    # only the four geographies are a profile: anything else is a name of its own, and different
    assert gw._served_canonical("globalx.openai.gpt-6-luna") == "globalx.openai.gpt-6-luna"
    assert not gw._same_model("openai/gpt-6-luna", "globalx.openai.gpt-6-luna")
