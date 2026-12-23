"""The vimax base in the gateway's tables, held to what the runner runs.

  every vendor wired to it lands on a provider the runner's builder takes
  the tools the console can switch off are ViMax's own names, the shell is not among them, and the
      three pipeline tools are
  it is opt-in and still qualifying, Auto never picks it, and it takes an environment for run_command
  it offers the models its one measured column passed, each once, its default among them, and none of
      the ones that column left out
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
    # the rows kimi, jiuwenswarm and fx have: ViMax's client always talks to the runner's relay (0.46.0 matrix)
    assert set(rows) == {"anthropic", "openai", "azure-foundry", "openrouter", "custom", "google", "tokenrouter",
                         "vercel", "llmtr", "harnessrouter"}
    assert rows["anthropic"] == "anthropic" and rows["azure-foundry"] == "azure" and rows["google"] == "openai-api"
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
    # run_command is the driver's (the Realtime base's shell); an environment is taken for it, as on that base
    assert "run_command" in ids and "environments" not in entry and A._backend_takes_environments("vimax") is True
    assert A._base_takes_skills("vimax") is True


def test_it_is_still_qualifying_and_offers_the_models_its_measured_column_passed():
    assert "vimax" in A._STILL_QUALIFYING
    entry = A._MODEL_CATALOG["vimax"]
    models = entry["models"]
    assert set(entry) == {"default", "models"} and entry["default"] == "gpt-5.5" == vb.DEFAULT_MODEL      # ViMax's own default
    # 68 passed; hunyuan-4-preview left the whole catalog on 2026-12-09 (Tencent shut it down), and the 0.46.0
    # columns and family tour took five off (only-reliable); the tour's misses while the driver was at fault were
    # re-measured on the fixed driver, and only nemotron-3.5-lightning missed again;
    # claude-opus-5.6 and claude-sonnet-5.6 joined with their own column (2026-12-23)
    gone = {"claude-fable-5-1", "claude-haiku-4.5", "nemotron-3-super", "gpt-5.4-mini", "nemotron-3.5-lightning"}
    assert {"mistral-medium-3.5", "kimi-k3", "deepseek-v4-flash", "mimo-v2.6-flash", "seed-2.1-turbo"} <= set(models)
    assert len(models) == 64 == len(set(models)) and entry["default"] in models
    assert not gone & set(models) and gone <= A._NOT_OFFERED["vimax"]
    assert "hunyuan-4-preview" not in models
    # the candidates were cline's list, and the order is cline's
    cline = A._MODEL_CATALOG["cline"]["models"]
    assert models == [m for m in cline if m in set(models)]
    # what the column left out: declined twice, failed its one run, refused for the region (not measured)
    left_out = {"grok-4.6", "mimo-v2.6-pro", "muse-wonder-1.0", "muse-spark-1.3", "muse-spark-1.2", "muse-spark-1.1",
                "muse-ember-1.0", "muse-glimmer-30b"}
    assert not left_out & set(models)
    # every one of them is in the checked-in column, with all five scenarios passed
    import json
    column = json.loads((pathlib.Path(__file__).resolve().parents[2] / "docs" / "support-matrix-results.json").read_text(encoding="utf-8"))
    for m in models:
        row = column.get(f"vercel|vimax|{m}") or column[f"claude-5.6-vercel|vimax|{m}"]
        assert all(row[s]["ok"] is True for s in ("first", "followup", "switch", "artifact", "recycle")), m


def test_auto_never_picks_it_and_it_speaks_chat_completions_only():
    assert "vimax" in A._SETUP_NOT_AUTO
    assert "vimax" in A.CHAT_ONLY_BACKENDS


def test_the_channels_that_refuse_the_sol_line_with_function_tools_grey_it_for_vimax():
    """ViMax sends function tools on every chat-completions request, so the pass-through channels refuse the Sol line
    for it, and the HarnessRouter API refuses gpt-6.1-sol alone (0.46.0-rc.1's HarnessRouter API column, 2026-12-15:
    "'reasoning_effort' does not support 'none'" on the switch to gpt-6.1-sol)."""
    for p in ("tokenrouter", "openai", "openai-api", "azure-foundry", "azure"):
        assert A._channel_refuses(p, "vimax", "gpt-6.2-sol"), p
        assert A._channel_refuses(p, "vimax", "gpt-6.1-sol"), p
    assert not A._channel_refuses("harnessrouter", "vimax", "gpt-6.2-sol")
    assert A._channel_refuses("harnessrouter", "vimax", "gpt-6.1-sol")
    # the aggregators translate to the Responses API upstream and serve it
    assert not A._channel_refuses("openrouter", "vimax", "gpt-6.1-sol")
    assert not A._channel_refuses("vercel", "vimax", "gpt-6.1-sol")
