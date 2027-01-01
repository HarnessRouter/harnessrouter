"""The deeptutor base in the gateway's tables, held to what the runner runs."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "runner"))

import app as A  # noqa: E402
import deeptutor_backend as db  # noqa: E402


def test_every_vendor_wired_to_it_is_a_provider_the_runner_takes():
    rows = {vendor: provider for (vendor, backend), provider in A._INTEGRATION_WIRING.items() if backend == "deeptutor"}
    assert set(rows) == {
        "anthropic", "openai", "azure-foundry", "openrouter", "custom",
        "google", "tokenrouter", "vercel", "llmtr", "harnessrouter",
    }
    assert rows["anthropic"] == "anthropic" and rows["azure-foundry"] == "azure" and rows["google"] == "openai-api"
    assert set(rows.values()) == db.PROVIDERS


def test_the_catalog_entry_matches_runner_tools_and_withholds_cron():
    entry = A._BASE_CATALOG["deeptutor"]
    assert entry["backend"] == "deeptutor" and entry["label"] == "DeepTutor" and entry["status"] == "ready"
    ids = [t[0] for t in entry["tools"]]
    assert ids == list(db.ALL_DEEPTUTOR_TOOLS)
    assert len(ids) == len(set(ids))
    assert "cron" not in ids
    assert "practice_review" in ids
    assert entry["tool_enforcement"] == "hard"
    assert entry["input_requests"] is True
    assert "deeptutor" in A._INPUT_REQUEST_BASES
    assert A._backend_takes_environments("deeptutor") is True
    assert A._base_takes_skills("deeptutor") is True


def test_it_speaks_chat_completions_only_and_channel_refuses_sol_with_tools():
    assert "deeptutor" in A.CHAT_ONLY_BACKENDS
    assert "deeptutor" in A._CUSTOM_FORMAT_BACKENDS["openai"]
    assert "deeptutor" not in A._CUSTOM_FORMAT_BACKENDS["responses"]
    for p in ("tokenrouter", "openai", "openai-api", "azure-foundry", "azure"):
        assert A._channel_refuses(p, "deeptutor", "gpt-6.2-sol"), p
        assert A._channel_refuses(p, "deeptutor", "gpt-6.1-sol"), p
    assert A._channel_refuses("harnessrouter", "deeptutor", "gpt-6.1-sol")
    assert not A._channel_refuses("openrouter", "deeptutor", "gpt-6.1-sol")


def test_models_dropped_from_openrouter_column():
    models = set(A._MODEL_CATALOG["deeptutor"]["models"])
    for dropped in ("grok-4.7", "grok-4.6", "llama-3.3-70b"):
        assert dropped not in models, dropped
    assert "nemotron-3.5-lightning" in models
