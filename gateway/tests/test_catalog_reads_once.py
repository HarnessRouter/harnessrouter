"""Catalog listings (/v1/bases, /v1/models, _setup_bases) coalesce duplicate vault reads."""
from __future__ import annotations

import asyncio
import collections
import json
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402


class _CountingSecrets:
    def __init__(self, initial: dict[tuple[str, str], str] | None = None, *, delay_s: float = 0.0,
                 fail_on: str | None = None):
        self._data: dict[tuple[str, str], str] = dict(initial or {})
        self.calls: list[tuple[str, str]] = []
        self.delay_s = delay_s
        self.fail_on = fail_on

    async def get(self, tenant: str, name: str) -> str | None:
        self.calls.append((tenant, name))
        if self.delay_s > 0:
            await asyncio.sleep(self.delay_s)
        if self.fail_on == name:
            raise RuntimeError(f"boom on {name}")
        return self._data.get((tenant, name))

    async def put(self, tenant: str, name: str, value: str, **_kw) -> None:
        self._data[(tenant, name)] = value

    async def delete(self, tenant: str, name: str) -> None:
        self._data.pop((tenant, name), None)


def _seed(org: str, *, include_org_chain: bool = True) -> dict[tuple[str, str], str]:
    integrations = [
        {"name": "or-main", "provider": "openrouter", "api_key": "sk-or-test", "rows_v": 2,
         "models": [{"canonical": "vendor-extra-1", "provider_id": "openrouter/vendor-extra-1"}]},
        {"name": "cust-1", "provider": "custom",
         "config": {"api_format": "responses", "base_url": "https://llm.example/v1", "api_key": "sk-c-test"},
         "models": [{"canonical": "my-custom-model", "provider_id": "custom-wire-id"}]},
    ]
    data: dict[tuple[str, str], str] = {
        (gw.GLOBAL_TENANT, gw._INTEGRATIONS_KEY): json.dumps(integrations),
        (gw.GLOBAL_TENANT, gw._MODEL_MAP_KEY): json.dumps({"my-custom-model": "cust-1", "grok-4.20": ""}),
        (gw.GLOBAL_TENANT, "harness-conn-primary"): json.dumps({"provider": "openrouter", "api_key": "sk-1"}),
        (gw.GLOBAL_TENANT, "harness-conn-backup"): json.dumps({"provider": "openai", "api_key": "sk-2"}),
        (gw.GLOBAL_TENANT, "harness-policy-codex"): json.dumps({"chain": ["primary"]}),
    }
    if include_org_chain:
        org_tenant = gw._org_tenant(org) or gw.GLOBAL_TENANT
        data[(org_tenant, "harness-conn-orgonly")] = json.dumps({"provider": "anthropic", "api_key": "sk-3"})
        for b in ("claude", "codex", "hermes", "opencode", "pi", "dsh", "kilo", "qwen"):
            data[(org_tenant, f"harness-policy-{b}")] = json.dumps({"chain": ["primary", "backup"]})
        data[(org_tenant, "harness-policy-gemini")] = json.dumps({"chain": ["orgonly"]})
    return data


def _mount(monkeypatch, org: str, secrets: _CountingSecrets) -> None:
    async def org_member(_request):
        return org, "owner"
    monkeypatch.setattr(gw, "_pub_org_member", org_member)
    monkeypatch.setattr(gw.BACKING, "secrets", secrets)
    monkeypatch.setattr(gw, "_backend_installed", lambda _b: True)


def _assert_read_once(calls: list[tuple[str, str]], org: str, *, include_orgonly: bool = True) -> None:
    by_name = collections.Counter(name for _t, name in calls)
    assert by_name[gw._INTEGRATIONS_KEY] == 1
    assert by_name[gw._MODEL_MAP_KEY] == 1
    assert calls.count((gw.GLOBAL_TENANT, "harness-conn-primary")) == 1
    assert calls.count((gw.GLOBAL_TENANT, "harness-conn-backup")) == 1
    if include_orgonly:
        assert calls.count((gw._org_tenant(org), "harness-conn-orgonly")) == 1


def test_catalog_routes_read_shared_secrets_once(monkeypatch):
    org = "catonce.routes"
    secrets = _CountingSecrets(_seed(org))
    _mount(monkeypatch, org, secrets)

    with TestClient(gw.app) as client:
        for path in ("/v1/bases", "/v1/models"):
            secrets.calls.clear()
            r = client.get(path)
            assert r.status_code == 200, r.text
            _assert_read_once(secrets.calls, org)

    secrets.calls.clear()
    assert asyncio.run(gw._setup_bases(org))
    _assert_read_once(secrets.calls, org)


@pytest.mark.parametrize("scenario", ("rich_org_chain", "global_only_chain", "empty"))
def test_catalog_routes_match_uncached_per_base_views(monkeypatch, scenario):
    org = f"catparity.{scenario}"
    data = {} if scenario == "empty" else _seed(org, include_org_chain=(scenario == "rich_org_chain"))
    _mount(monkeypatch, org, _CountingSecrets(data))

    async def uncached():
        bases = {
            bid: [{"id": m["id"], **gw._model_storage(m["id"]), "available": m["available"], "default": m["default"],
                   "reasoning": list(gw.reasoning.levels_for(m["id"])),
                   **{k: m[k] for k in ("voices", "brains") if k in m}}
                  for m in (await gw._harness_models_view({}, b["backend"], await gw._servable_models(org, b["backend"])))["models"]]
            for bid, b in gw._BASE_CATALOG.items()
        }
        models = {
            b: {"default": c["default"],
                "models": (await gw._harness_models_view({}, b, await gw._servable_models(org, b)))["models"]}
            for b, c in gw._MODEL_CATALOG.items()
        }
        setup = {}
        for bid, b in gw._BASE_CATALOG.items():
            if b.get("status") != "ready" or not gw._backend_installed(b["backend"]):
                continue
            bk = b["backend"]
            runs = [str(m["id"]) for m in models[bk]["models"] if m.get("available")]
            if not runs:
                continue
            d = str((gw._MODEL_CATALOG.get(bk) or {}).get("default") or "")
            takes = bool(b.get("skills", True))
            setup[bid] = {"name": b["label"], "default": d if d in runs else runs[0], "models": runs, "skills": takes,
                          "environments": bool(b.get("environments", True)), "auto": takes and bid not in gw._SETUP_NOT_AUTO,
                          **({"image_skill": False} if bk in gw._NO_IMAGE_CREDENTIAL else {})}
        return bases, models, setup

    exp_bases, exp_models, exp_setup = asyncio.run(uncached())
    with TestClient(gw.app) as client:
        got_bases = client.get("/v1/bases").json()["bases"]
        got_models = client.get("/v1/models").json()["backends"]
    assert {b["id"]: b["models"] for b in got_bases} == exp_bases
    assert got_models == exp_models
    assert asyncio.run(gw._setup_bases(org)) == exp_setup


def test_vault_read_scope_lifecycle_invalidation_and_error_reset(monkeypatch):
    secrets = _CountingSecrets({("t", "k"): "v1"})
    monkeypatch.setattr(gw.BACKING, "secrets", secrets)

    async def exercise():
        assert gw._VAULT_CACHE.get() is None
        with gw._vault_read_scope():
            assert await gw._vault_get("t", "k") == "v1"
            with gw._vault_read_scope():
                assert await gw._vault_get("t", "k") == "v1"
            assert len(secrets.calls) == 1
            await gw._vault_put("t", "k", "v2")
            assert await gw._vault_get("t", "k") == "v2"
            await gw._vault_delete("t", "k")
            assert await gw._vault_get("t", "k") is None
        assert len(secrets.calls) == 3 and gw._VAULT_CACHE.get() is None

        assert await gw._vault_get("t", "k") is None
        assert len(secrets.calls) == 4  # Separate call outside scope does not reuse cache.

        secrets.fail_on = "bad"
        with pytest.raises(RuntimeError, match="boom on bad"):
            with gw._vault_read_scope():
                await asyncio.gather(gw._vault_get("t", "bad"), gw._vault_get("t", "k"))
        assert gw._VAULT_CACHE.get() is None

    asyncio.run(exercise())


def test_list_bases_parallel_coalescing_under_delayed_store(monkeypatch):
    org = "catdelay.org"
    secrets = _CountingSecrets(_seed(org), delay_s=0.01)
    _mount(monkeypatch, org, secrets)

    with TestClient(gw.app) as client:
        t0 = time.monotonic()
        r = client.get("/v1/bases")
        elapsed = time.monotonic() - t0
    assert r.status_code == 200
    assert elapsed < 0.25, f"expected parallel catalog load under 0.25s, took {elapsed:.3f}s"
    _assert_read_once(secrets.calls, org)
