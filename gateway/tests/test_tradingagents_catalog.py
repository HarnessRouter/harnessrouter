"""TradingAgents is an optional, tool-calling Chat Completions base."""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "runner"))

import app as gw  # noqa: E402
import tradingagents_backend as backend  # noqa: E402


def test_tradingagents_routes_only_chat_completions():
    rows = {vendor: provider for (vendor, name), provider in gw._INTEGRATION_WIRING.items()
            if name == "tradingagents"}
    assert rows == {
        "openai": "openai",
        "openrouter": "openai-api",
        "vercel": "tokenrouter",
        "custom": "openai-api",
    }
    assert set(rows.values()) == backend.PROVIDERS
    assert {fmt for fmt, bases in gw._CUSTOM_FORMAT_BACKENDS.items() if "tradingagents" in bases} == {"openai"}
    assert "tradingagents" in gw.CHAT_ONLY_BACKENDS
    catalog = gw._MODEL_CATALOG["tradingagents"]
    assert catalog["default"] in catalog["models"]
    assert not gw.RESPONSES_ONLY_MODELS.intersection(catalog["models"])


def test_tradingagents_tools_and_instructions():
    entry = gw._BASE_CATALOG["tradingagents"]
    assert entry["backend"] == "tradingagents"
    assert entry["tool_enforcement"] == "hard"
    tools = [name for name, _ in entry["tools"]]
    assert len(tools) == len(set(tools))
    assert {"write_file", "load_skill", "read_skill_resource", "run_command",
            "calc", "quote", "statements", "evidence", "run_agent"} <= set(tools)
    assert entry["input_requests"] and "tradingagents" in gw._INPUT_REQUEST_BASES
    assert gw._base_takes_skills("tradingagents")
    assert gw._backend_takes_environments("tradingagents")
    assert "investment advice" in entry["system_prompt"]


def test_tradingagents_requires_installation(monkeypatch):
    monkeypatch.setenv("HR_BACKENDS_INSTALLED", "codex")
    with pytest.raises(gw.HTTPException) as exc:
        gw._require_installed("tradingagents")
    assert exc.value.status_code == 400
    assert "TradingAgents" in exc.value.detail
    monkeypatch.setenv("HR_BACKENDS_INSTALLED", "codex,tradingagents")
    gw._require_installed("tradingagents")


def test_tradingagents_offers_the_models_that_passed():
    offered = {m for m in gw._MODEL_CATALOG["tradingagents"]["models"]
               if m not in gw._NOT_OFFERED["tradingagents"]}
    assert len(offered) == 81
    assert gw._MODEL_CATALOG["tradingagents"]["default"] in offered
    assert not offered & {"grok-4.7", "grok-4.6", "llama-3.3-70b", "nemotron-3.5-lightning", "gpt-6.1-sol"}
    assert {"gpt-5.5", "gpt-5.4", "claude-opus-5.6", "gemini-3.8-flash"} <= offered
