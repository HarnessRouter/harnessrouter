"""The model lists say which kind of key a turn runs through (`runs_on`), and it is the one the turn takes."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

KEYS = [{"name": "b-tr", "provider": "tokenrouter"}, {"name": "a-vercel", "provider": "vercel"}, {"name": "own", "provider": "anthropic"},
        {"name": "goog", "provider": "google"}, {"name": "or", "provider": "openrouter"},
        {"name": "az", "provider": "azure-foundry", "base_url": "https://acct.openai.azure.com"},
        {"name": "proxy", "provider": "custom", "api_format": "openai", "base_url": "https://proxy.example/v1", "model_id": "my-llm"}]


@pytest.fixture
def keys(monkeypatch):
    docs = {"integrations": [{"name": k["name"], "provider": k["provider"],
                              "config": {"api_key": "k", **{f: v for f, v in k.items() if f not in ("name", "provider")}}} for k in KEYS],
            "map": {"claude-opus-5.5": "own", "gpt-5.5": "goog"}}         # the second route is dead: that key cannot serve it

    async def integrations(): return docs["integrations"]
    async def routes(): return docs["map"]
    async def none(*_a, **_k): return []
    monkeypatch.setattr(gw, "_integrations_doc", integrations)
    monkeypatch.setattr(gw, "_model_map_doc", routes)
    monkeypatch.setattr(gw, "_resolve_chain", none)
    monkeypatch.setattr(gw.realtime_plane, "vertex_on", lambda: False)
    return docs


def _list(backend) -> dict:
    async def view():
        return await gw._harness_models_view({}, backend, await gw._servable_models("org", backend))
    return {m["id"]: m for m in asyncio.run(view())["models"]}


def _turn(backend, model) -> str | None:
    conn = asyncio.run(gw._mapped_integration_conn(backend, model))
    return conn and conn["_vendor"]


def test_every_model_on_every_backend_names_the_key_its_turn_takes(keys):
    named, off = set(), 0
    for backend in gw._MODEL_CATALOG:
        for mid, m in _list(backend).items():
            if m["available"]:
                assert m.get("runs_on", {}).get("provider") == _turn(backend, mid), (backend, mid)
                named.add(m.get("runs_on", {}).get("provider"))
            else:
                assert "runs_on" not in m, (backend, mid)
                off += 1
    assert {"tokenrouter", "anthropic", "google", "azure-foundry", "custom"} <= named and off


def test_a_harness_that_cannot_use_the_key_a_model_is_routed_to_names_the_one_it_runs_on(keys):
    assert _list("claude")["claude-opus-5.5"]["runs_on"] == {"provider": "anthropic"}
    keys["map"]["gemini-3.8-flash"] = "a-vercel"
    assert _list("gemini")["gemini-3.8-flash"]["runs_on"] == {"provider": "tokenrouter"}      # the first by name that can


def test_a_key_that_starts_to_refuse_a_model_moves_the_name_and_the_turn_together(keys, monkeypatch):
    assert _list("claude")["claude-opus-5.5"]["runs_on"]["provider"] == _turn("claude", "claude-opus-5.5") == "anthropic"
    monkeypatch.setitem(gw._CHANNEL_REFUSES, ("anthropic", "claude"), frozenset({"claude-opus-5.5"}))
    now = _list("claude")["claude-opus-5.5"]["runs_on"]["provider"]
    assert now == _turn("claude", "claude-opus-5.5") == "vercel"


def test_no_key_and_only_the_kind_of_a_key_are_ever_named(keys):
    assert all(set(m["runs_on"]) == {"provider"} for m in _list("claude").values() if "runs_on" in m)
    keys["integrations"], keys["map"] = [], {}
    assert not any("runs_on" in m for m in _list("claude").values())


def test_a_model_not_offered_here_names_no_key(keys):
    rows = asyncio.run(gw._harness_models_view({}, "claude", {"claude-opus-5.5"}))["models"]
    assert {m["id"]: "runs_on" in m for m in rows if m["available"]} == {"claude-opus-5.5": True}
    assert not any("runs_on" in m for m in rows if not m["available"])
