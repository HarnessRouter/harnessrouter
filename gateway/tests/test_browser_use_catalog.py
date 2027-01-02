"""Browser Use runs through the managed browser and an explicit chat model."""
import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runner"))

import app as gw  # noqa: E402
from browser_use_browser import _ACTIONS  # noqa: E402

BASE = "browser-use"


def test_dispatch_and_installation(monkeypatch):
    assert gw._backend_of_builtin(BASE) == BASE
    assert gw._backend_of_harness({"base": BASE}) == BASE
    assert gw._HID_PREFIX_RE.fullmatch("/browser-use/v1/tasks")
    monkeypatch.setenv("HR_BACKENDS_INSTALLED", "codex")
    with pytest.raises(gw.HTTPException) as exc:
        gw._require_installed(BASE)
    assert exc.value.status_code == 400
    assert "Browser Use" in str(exc.value.detail)
    monkeypatch.setenv("HR_BACKENDS_INSTALLED", "codex,browser-use")
    gw._require_installed(BASE)


def test_public_base_capabilities(monkeypatch):
    monkeypatch.setenv("HR_BACKENDS_INSTALLED", BASE)
    monkeypatch.setattr(gw, "_pub_org_member", AsyncMock(return_value=("org", "member")))
    monkeypatch.setattr(gw, "_servable_models", AsyncMock(return_value=set()))
    monkeypatch.setattr(gw, "_harness_models_view", AsyncMock(return_value={"models": []}))
    result = asyncio.run(gw.list_bases(None))
    row, = [b for b in result["bases"] if b["id"] == BASE]
    assert row["status"] == "ready" and row["backend"] == BASE
    assert row["takesInputRequests"] and row["takesSkills"] and not row["takesEnvironments"]
    assert isinstance(row["builtinSkills"], list) and not row["defaultModel"]
    assert len(row["tools"]) == 11 and len(_ACTIONS) == 8
    assert {t["name"] for t in row["tools"]} == _ACTIONS | {"write_csv", "write_text", "run_skill"}
    assert all(t["enforcement"] == "hard" for t in row["tools"])


def test_only_custom_chat_is_wired():
    assert {p: v for (p, b), v in gw._INTEGRATION_WIRING.items() if b == BASE} == {"custom": "openai-api"}
    assert {fmt for fmt, names in gw._CUSTOM_FORMAT_BACKENDS.items() if BASE in names} == {"openai"}
    assert BASE in gw.CHAT_ONLY_BACKENDS
    assert BASE in gw._STILL_QUALIFYING
    assert not gw._MODEL_CATALOG[BASE]["models"]
    assert not gw._chain_refusal({"provider": "custom", "api_format": "openai"}, BASE)
    assert gw._chain_refusal({"provider": "custom", "api_format": "anthropic"}, BASE)


@pytest.mark.parametrize("fmt", ["openai", "anthropic", ""])
def test_picker_policy_and_wire_agree(monkeypatch, fmt):
    endpoint = {"name": "local", "provider": "custom", "config": {"api_format": fmt},
                "models": [{"canonical": "local-chat", "provider_id": "deployment-1"}]}
    monkeypatch.setattr(gw, "_integrations_doc", AsyncMock(return_value=[endpoint]))
    monkeypatch.setattr(gw, "_effective_model_map", AsyncMock(return_value={"local-chat": "local"}))
    view = asyncio.run(gw._harness_models_view({}, BASE))
    conn = asyncio.run(gw._mapped_integration_conn(BASE, "local-chat"))
    with pytest.raises(gw.HTTPException) as exc:
        asyncio.run(gw._resolve_model_policy("", {}, BASE))
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "model_unavailable"
    if fmt != "openai":
        assert not view["models"] and conn is None
        with pytest.raises(gw.HTTPException) as exc:
            asyncio.run(gw._resolve_model_policy("local-chat", {}, BASE))
        assert exc.value.status_code == 422
        return
    assert [m["id"] for m in view["models"] if m["available"]] == ["local-chat"]
    assert asyncio.run(gw._resolve_model_policy("local-chat", {}, BASE)) == "local-chat"
    assert asyncio.run(gw._resolve_model_policy("", {"default_model": "local-chat"}, BASE)) == "local-chat"
    assert conn["provider"] == "openai-api" and conn["model"] == "deployment-1"
    assert conn["_model_resolved"] is True
