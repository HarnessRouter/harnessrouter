"""The vimax base in the gateway's tables, held to what the runner runs.

  every vendor wired to it lands on a provider the runner's builder takes
  the tools the console can switch off are ViMax's own names, the shell is not among them, and the
      three pipeline tools are
  it is opt-in and still qualifying, Auto never picks it, and it mounts no environment layer
  it is a chat-completions base: a custom connection in another format is not offered it
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "runner"))

import app as A  # noqa: E402
import vimax_backend as vb  # noqa: E402


def test_every_vendor_wired_to_it_is_a_provider_the_runner_takes():
    rows = {vendor: provider for (vendor, backend), provider in A._INTEGRATION_WIRING.items() if backend == "vimax"}
    assert set(rows) == {"openai", "openrouter", "custom", "tokenrouter", "vercel", "llmtr", "harnessrouter"}
    assert set(rows.values()) <= vb.PROVIDERS
    assert set(rows.values()) == vb.PROVIDERS            # and no provider the builder takes is unreachable


def test_the_catalog_entry():
    entry = A._BASE_CATALOG["vimax"]
    assert entry["backend"] == "vimax" and entry["label"] == "ViMax" and entry["status"] == "ready"
    ids = [t[0] for t in entry["tools"]]
    assert {"vimax_narrative_planning", "vimax_render_video"} <= set(ids)
    assert "vimax_novel_planning" not in ids       # the driver withholds it: its models have no route here
    assert "run_shell" not in ids                         # withheld on every turn, so there is no switch for it
    assert len(ids) == len(set(ids))
    assert entry["tool_enforcement"] == "hard"
    assert entry["environments"] is False and A._backend_takes_environments("vimax") is False


def test_it_is_still_qualifying_and_offers_the_one_model_its_default_names():
    assert "vimax" in A._STILL_QUALIFYING
    assert A._MODEL_CATALOG["vimax"] == {"default": "gpt-6.1-sol", "models": ["gpt-6.1-sol"]}
    assert vb.DEFAULT_MODEL == A._MODEL_CATALOG["vimax"]["default"]


def test_auto_never_picks_it_and_it_speaks_chat_completions_only():
    assert "vimax" in A._SETUP_NOT_AUTO
    assert "vimax" in A.CHAT_ONLY_BACKENDS
