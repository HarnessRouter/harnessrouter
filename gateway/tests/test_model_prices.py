"""`price` on the model entries of /v1/bases, /v1/models and /v1/harnesses/{id}/models (#913, #937).

The price is the one published for the connection a task by the same caller would run on first, read
from the kept copy of that vendor's list (price_lists.py). What these pin: which connection that is,
that a caller never sees another organization's, and that no route waits for a price list.
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as gw  # noqa: E402
import price_lists  # noqa: E402

_SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "protocol" / "schema" / "uhp-2026-10-19.schema.json")
                     .read_text(encoding="utf-8"))
ORG, OTHER = "prices.one", "prices.two"
MODEL = "gpt-5.5"           # on the codex base; OpenRouter and Vercel both serve it
READ_AT = 1797552000


def _rates(n: float) -> dict:
    return {"input": n, "output": n * 5, "cache_read": None, "cache_write": None}


def _price(provider: str, n: float, connection: str) -> dict:
    return {"currency": "USD", **_rates(n), "connection": connection,
            "source": price_lists.PRICE_LISTS[provider]["url"], "read_at": READ_AT}


class _Secrets:
    def __init__(self, data: dict):
        self.data = data

    async def get(self, tenant: str, name: str) -> str | None:
        v = self.data.get((tenant, name))
        return None if v is None else json.dumps(v)


@pytest.fixture
def setup(monkeypatch):
    """setup(integrations=, routes=, conns={(org or None, name): conn}, chains={org or None: [names]})"""
    async def caller(request):
        return request.headers.get("x-org", ORG), "owner"

    async def principal(request):
        return {"org": request.headers.get("x-org", ORG)}

    async def harness(_p, hid, **_kw):
        return {"id": hid, "base": "codex", "backend": "codex"}
    monkeypatch.setattr(gw, "_pub_org_member", caller)
    monkeypatch.setattr(gw, "_pub_principal", principal)
    monkeypatch.setattr(gw, "_harness_in_reach", harness)
    monkeypatch.setattr(gw, "_backend_installed", lambda _b: True)
    monkeypatch.setattr(gw, "_ORG_PRICED_CONNS", {})
    monkeypatch.setattr(price_lists, "_READ", {
        "openrouter": {"models": {gw._vendor_models("openrouter")[MODEL]: _rates(1.0)}, "read_at": READ_AT},
        "vercel": {"models": {gw._vendor_models("vercel")[MODEL]: _rates(2.0)}, "read_at": READ_AT},
    })

    def build(integrations=(), routes=None, conns=None, chains=None):
        def tenant(org):
            return gw._org_tenant(org) if org else gw.GLOBAL_TENANT
        data = {(gw.GLOBAL_TENANT, gw._INTEGRATIONS_KEY): list(integrations),
                (gw.GLOBAL_TENANT, gw._MODEL_MAP_KEY): routes or {}}
        data.update({(tenant(o), f"harness-conn-{n}"): c for (o, n), c in (conns or {}).items()})
        data.update({(tenant(o), "harness-policy-codex"): {"chain": names} for o, names in (chains or {}).items()})
        monkeypatch.setattr(gw.BACKING, "secrets", _Secrets(data))
    return build


def _served(org: str = ORG, model: str = MODEL) -> dict | None:
    """The model's price for `org`, the same on all three routes."""
    client, headers = TestClient(gw.app), {"x-org": org}        # no startup: nothing here needs it
    base = next(b for b in client.get("/v1/bases", headers=headers).json()["bases"] if b["backend"] == "codex")
    lists = [base["models"],
             client.get("/v1/models", headers=headers).json()["backends"]["codex"]["models"],
             client.get("/v1/harnesses/chrn_x/models", headers=headers).json()["models"]]
    prices = [next(m for m in models if m["id"] == model)["price"] for models in lists]
    assert prices[0] == prices[1] == prices[2]
    if prices[0] is not None:
        jsonschema.Draft202012Validator({**_SCHEMA, "$ref": "#/$defs/Price"}).validate(prices[0])
    return prices[0]


def _integ(name: str, provider: str, **config) -> dict:
    return {"name": name, "provider": provider, "config": {"api_key": "sk-test", **config}}


def test_an_integration_gives_its_vendors_price(setup):
    setup(integrations=[_integ("my-openrouter", "openrouter", base_url="https://openrouter.ai/api/v1")])
    assert _served() == _price("openrouter", 1.0, "my-openrouter")


def test_the_price_is_the_one_of_the_connection_the_model_is_routed_to(setup):
    both = [_integ("a-openrouter", "openrouter"), _integ("b-vercel", "vercel")]
    setup(integrations=both)
    assert _served() == _price("openrouter", 1.0, "a-openrouter")
    setup(integrations=both, routes={MODEL: "b-vercel"})
    assert _served() == _price("vercel", 2.0, "b-vercel")


@pytest.mark.parametrize("integrations, routes", [
    ([_integ("or", "openrouter"), _integ("vc", "vercel")], {}),
    ([_integ("or", "openrouter"), _integ("vc", "vercel")], {MODEL: "vc"}),
    ([_integ("or", "openrouter")], {MODEL: ""}),
])
def test_the_connection_is_the_one_a_task_takes(setup, integrations, routes):
    setup(integrations=integrations, routes=routes)
    taken = asyncio.run(gw._mapped_integration_conn("codex", MODEL))
    price = _served()
    assert (price and f"integration:{price['connection']}") == (taken and taken["name"])


def test_an_integration_comes_before_the_policy_chain(setup):
    setup(integrations=[_integ("vc", "vercel")], conns={(ORG, "or"): {"provider": "openrouter"}}, chains={ORG: ["or"]})
    assert _served() == _price("vercel", 2.0, "vc")


def test_the_chain_is_tried_in_order_past_a_connection_that_cannot_serve_the_model(setup):
    setup(conns={(ORG, "claude-only"): {"provider": "anthropic"}, (ORG, "vc"): {"provider": "vercel"},
                 (ORG, "or"): {"provider": "openrouter"}},
          chains={ORG: ["missing", "claude-only", "vc", "or"]})
    assert _served() == _price("vercel", 2.0, "vc")


def test_the_first_connection_decides_even_when_only_the_fallback_has_a_price(setup):
    setup(conns={(ORG, "direct"): {"provider": "openai"}, (ORG, "or"): {"provider": "openrouter"}},
          chains={ORG: ["direct", "or"]})
    assert _served() is None


def test_a_caller_never_sees_another_organizations_connection(setup):
    setup(conns={(ORG, "secret-name"): {"provider": "openrouter"}}, chains={ORG: ["secret-name"]})
    assert _served(ORG) == _price("openrouter", 1.0, "secret-name")
    assert _served(OTHER) is None
    client = TestClient(gw.app)
    for path in ("/v1/bases", "/v1/models", "/v1/harnesses/chrn_x/models"):
        assert "secret-name" not in client.get(path, headers={"x-org": OTHER}).text


def test_an_organizations_own_connection_comes_before_the_shared_one_of_the_same_name(setup):
    setup(conns={(None, "main"): {"provider": "openrouter"}, (ORG, "main"): {"provider": "vercel"}},
          chains={None: ["main"]})
    assert _served(ORG) == _price("vercel", 2.0, "main")
    assert _served(OTHER) == _price("openrouter", 1.0, "main")


def test_a_connection_that_points_elsewhere_has_no_price(setup):
    setup(integrations=[_integ("proxy", "openrouter", base_url="https://proxy.example/v1")])
    assert _served() is None


def test_without_a_connection_or_before_a_list_is_read_the_price_is_null(setup, monkeypatch):
    setup()
    assert _served() is None
    setup(integrations=[_integ("or", "openrouter")])
    monkeypatch.setattr(price_lists, "_READ", {})
    assert _served() is None


def test_an_operators_own_id_for_a_model_is_the_one_priced(setup):
    price_lists._READ["openrouter"]["models"]["openai/special"] = _rates(7.0)
    setup(integrations=[{**_integ("or", "openrouter"), "rows_v": 2,
                         "models": [{"canonical": MODEL, "provider_id": "openai/special"}]}])
    assert _served() == _price("openrouter", 7.0, "or")


def test_the_routes_never_read_a_price_list(setup, monkeypatch):
    async def fetched(*_a, **_kw):
        raise AssertionError("a request read a price list")
    monkeypatch.setattr(price_lists, "_read", fetched)
    setup(integrations=[_integ("or", "openrouter")])
    assert _served() == _price("openrouter", 1.0, "or")


def test_a_list_that_hangs_does_not_hold_up_the_start_or_a_request(setup, monkeypatch):
    started = threading.Event()

    async def hangs(_client, _providers):
        started.set()
        await asyncio.sleep(3600)
    monkeypatch.setattr(price_lists, "REFRESH_S", 3600.0)
    monkeypatch.setattr(price_lists, "refresh", hangs)
    setup(integrations=[_integ("or", "openrouter")])
    with TestClient(gw.app) as client:
        assert started.wait(10)             # the read is under way, and never ends
        assert client.get("/v1/bases").status_code == 200


# -- which lists are read -----------------------------------------------------------------------

def _used() -> set[str]:
    return asyncio.run(gw._price_list_vendors())


def test_an_install_without_either_vendor_reads_neither_list(setup):
    setup()
    assert _used() == set()
    setup(integrations=[_integ("direct", "openai")], conns={(None, "claude"): {"provider": "anthropic"}},
          chains={None: ["claude"]})
    assert _used() == set()


def test_the_vendors_of_integrations_and_of_shared_connections_are_used(setup):
    setup(integrations=[_integ("or", "openrouter")], conns={(None, "vc"): {"provider": "Vercel"}}, chains={None: ["vc"]})
    assert _used() == {"openrouter", "vercel"}


def test_a_connection_that_points_elsewhere_is_no_use_of_the_vendor(setup):
    setup(integrations=[_integ("proxy", "openrouter", base_url="https://proxy.example/v1")])
    assert _used() == set()


def test_an_organizations_own_connection_counts_once_its_models_were_listed_and_until_it_is_removed(setup):
    setup(conns={(ORG, "mine"): {"provider": "openrouter"}}, chains={ORG: ["mine"]})
    _served(OTHER)
    assert _used() == set()
    _served(ORG)
    assert _used() == {"openrouter"}
    setup()
    assert _used() == set() and gw._ORG_PRICED_CONNS == {}
