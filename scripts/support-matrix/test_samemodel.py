from samemodel import alias_of, same_model


def test_the_providers_alias_of_the_same_model_is_the_same_model():
    for asked, served in [("claude-fable-5", "anthropic/claude-fable-5"), ("gpt-5.6-sol", "openai/gpt-5.6-sol"),
                          ("mistral-medium-3.5", "mistralai/mistral-medium-3-5"), ("qwen3.8-max", "qwen/qwen3.8-max-0902"),
                          ("claude-haiku-4-5", "claude-haiku-4-5-20251001"), ("gemini-3.5-flash", "gemini-3.5-flash-001")]:
        assert same_model(asked, served), (asked, served)


def test_another_family_number_or_tier_is_a_finding():
    for asked, served in [("gemini-3.8-flash", "google/gemini-3-flash-preview"), ("gemini-3.5-flash", "gemini-3.5-flash-lite"),
                          ("claude-sonnet-5", "claude-opus-5"), ("gemini-3.8-flash", "")]:
        assert not same_model(asked, served), (asked, served)


def test_a_turn_on_several_models_is_an_alias_only_when_all_are_the_same_model():
    assert alias_of("gemini-3.8-flash", "google/gemini-3.8-flash, gemini-3.8-flash-001")
    assert not alias_of("gemini-3.8-flash", "gemini-3.8-flash, gemini-3-flash-preview")
    assert not alias_of("gemini-3.8-flash", "")


def test_the_providers_own_name_for_the_model_is_its_alias():
    """The vendor table is the mapping: a served id that is the table's own name for the model asked
    for is the provider's alias, however it is spelled (tencent/hy3 for hunyuan-3)."""
    assert same_model("hunyuan-3", "tencent/hy3")
    assert same_model("nemotron-3-ultra", "nvidia/nemotron-3-ultra-550b-a55b")
    assert same_model("hunyuan-4", "tencent/hy4")
    assert not same_model("hunyuan-3", "tencent/hy4")
    assert not same_model("nemotron-3-ultra", "nvidia/nemotron-3.5-lightning")


def test_the_models_own_served_name_is_its_alias_when_measured():
    """DeepSeek answers "deepseek-flash" for v4.1-flash and "deepseek-v4-flash" for v4-flash, so the
    bare name is v4.1-flash's alone (measured through TokenRouter, 2026-09-13)."""
    assert same_model("deepseek-v4.1-flash", "deepseek-flash")
    assert same_model("deepseek-v4.1-flash", "deepseek/deepseek-v4.1-flash")
    assert not same_model("deepseek-v4-flash", "deepseek-flash")
    assert not same_model("deepseek-v4.1-flash", "deepseek-v4-flash")


def test_the_repo_id_of_the_models_open_weights_is_its_alias_exactly():
    """Vercel serves meta/muse-glimmer-1.5 through DeepInfra, which answers with the weights' repo id."""
    assert same_model("muse-glimmer-1.5", "meta-models/Muse-Glimmer-1.5-30B")
    assert not same_model("muse-glimmer-1.5", "meta-models/Muse-Glimmer-30B")       # the older model
    assert not same_model("muse-glimmer-1.5", "meta-models/Muse-Glimmer-1.5-70B")   # another size
    assert not same_model("muse-glimmer-1.5", "other-org/Muse-Glimmer-1.5-30B")     # only the exact id
