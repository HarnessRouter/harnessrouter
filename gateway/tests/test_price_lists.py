"""Prices read from the OpenRouter and Vercel AI Gateway lists (price_lists.py)."""
import asyncio
import pathlib
import sys

import httpx
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import price_lists  # noqa: E402


@pytest.mark.parametrize("per_token, expected", [
    ("0.000008", 8.0),
    ("0.0000004", 0.4),
    ("0.00000025", 0.25),
    ("0", 0.0),
])
def test_a_price_per_token_becomes_the_exact_price_per_million(per_token, expected):
    assert price_lists.per_million(per_token) == expected


@pytest.mark.parametrize("not_a_price", [None, "", "free", "-1", "NaN", "Infinity", True, {}])
def test_what_is_not_a_price_is_unknown_and_never_zero(not_a_price):
    assert price_lists.per_million(not_a_price) is None


def test_both_lists_give_the_same_four_rates():
    openrouter = {"prompt": "0.000008", "completion": "0.00004",
                  "input_cache_read": "0.0000004", "input_cache_write": "0.00001"}
    vercel = {"input": "0.000008", "output": "0.00004",
              "input_cache_read": "0.0000004", "input_cache_write": "0.00001"}
    expected = {"input": 8.0, "output": 40.0, "cache_read": 0.4, "cache_write": 10.0}
    assert price_lists.rates("openrouter", openrouter) == expected
    assert price_lists.rates("vercel", vercel) == expected


def test_a_rate_the_list_leaves_out_is_unknown():
    found = price_lists.rates("openrouter", {"prompt": "0", "completion": "0"})
    assert found == {"input": 0.0, "output": 0.0, "cache_read": None, "cache_write": None}


@pytest.mark.parametrize("provider, pricing", [
    ("openrouter", {"prompt": "0", "completion": "0", "request": "0.08"}),              # per song
    ("vercel", {"input": "0", "transcription_duration_cost_per_second": "0.00005834"}),  # per second
])
def test_a_model_that_charges_for_something_else_is_not_called_free(provider, pricing):
    assert price_lists.rates(provider, pricing) is None


def test_a_rate_that_varies_by_provider_is_unknown():
    pricing = {"input": "0.000001", "output": "0.000002"}
    assert price_lists.rates("vercel", {**pricing, "varies_by_provider": False})["input"] == 1.0
    assert price_lists.rates("vercel", {**pricing, "varies_by_provider": True}) is None


def test_a_list_keeps_only_the_models_with_a_token_price():
    body = {"data": [
        {"id": "vendor/paid", "pricing": {"prompt": "0.000001", "completion": "0.000002"}},
        {"id": "openrouter/auto", "pricing": {"prompt": "-1", "completion": "-1"}},
        {"id": "vendor/no-pricing"},
        "not a model",
    ]}
    assert list(price_lists.parse_list("openrouter", body)) == ["vendor/paid"]


@pytest.mark.parametrize("body", [None, [], {}, {"data": None}, {"error": "down"}])
def test_an_answer_that_is_not_a_list_has_no_prices(body):
    assert price_lists.parse_list("vercel", body) == {}


# -- reading the lists --------------------------------------------------------------------------

BOTH = {"openrouter", "vercel"}
OPENROUTER, VERCEL = (price_lists.PRICE_LISTS[p]["url"] for p in ("openrouter", "vercel"))
GOOD = {
    OPENROUTER: {"data": [{"id": "openai/gpt-x", "pricing": {"prompt": "0.000008", "completion": "0.00004"}}]},
    VERCEL: {"data": [{"id": "openai/gpt-x", "pricing": {"input": "0.000009", "output": "0.00005"}}]},
}


@pytest.fixture(autouse=True)
def nothing_read(monkeypatch):
    monkeypatch.setattr(price_lists, "_READ", {})
    monkeypatch.setattr(price_lists, "_failing", set())


def _client(answer):
    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


def _good(request):
    return httpx.Response(200, json=GOOD[str(request.url)])


async def test_a_price_says_its_connection_source_and_when_it_was_read(monkeypatch):
    monkeypatch.setattr(price_lists.time, "time", lambda: 1797552000.9)
    assert await price_lists.refresh(_client(_good), BOTH)
    assert price_lists.price("openrouter", "https://openrouter.ai/api/v1", "openai/gpt-x", "mine") == {
        "currency": "USD", "input": 8.0, "output": 40.0, "cache_read": None, "cache_write": None,
        "connection": "mine", "source": OPENROUTER, "read_at": 1797552000}
    assert price_lists.price("vercel", "", "openai/gpt-x", "v")["input"] == 9.0


async def test_before_the_first_read_every_price_is_unknown():
    assert price_lists.price("openrouter", "", "openai/gpt-x", "mine") is None


async def _hangs(_request):
    await asyncio.sleep(60)


def _refuses(_request):
    raise httpx.ConnectError("refused")


@pytest.mark.parametrize("bad", [
    _hangs, _refuses,
    lambda _r: httpx.Response(503),
    lambda _r: httpx.Response(302, headers={"location": "https://elsewhere.example/models"}),
    lambda _r: httpx.Response(200, text="<html>not json"),
    lambda _r: httpx.Response(200, json={"data": []}),
], ids=["hangs", "refuses", "503", "redirects", "not-json", "empty"])
async def test_a_failed_read_keeps_the_last_good_list_and_its_date(monkeypatch, bad):
    monkeypatch.setattr(price_lists, "_TIMEOUT_S", 0.05)
    await price_lists.refresh(_client(_good), BOTH)
    before = price_lists.price("openrouter", "", "openai/gpt-x", "mine")
    monkeypatch.setattr(price_lists.time, "time", lambda: before["read_at"] + 9999.0)
    assert not await price_lists.refresh(_client(bad), BOTH)
    assert price_lists.price("openrouter", "", "openai/gpt-x", "mine") == before


async def test_one_failing_list_does_not_stop_the_other():
    def one_down(request):
        return httpx.Response(500) if str(request.url) == OPENROUTER else _good(request)
    assert not await price_lists.refresh(_client(one_down), BOTH)
    assert price_lists.price("openrouter", "", "openai/gpt-x", "a") is None
    assert price_lists.price("vercel", "", "openai/gpt-x", "b")["output"] == 50.0


async def test_a_failure_is_logged_once_and_so_is_the_recovery(capsys):
    for answer in (lambda _r: httpx.Response(500),) * 2 + (_good,) * 2:
        await price_lists.refresh(_client(answer), BOTH)
    lines = [line for line in capsys.readouterr().out.splitlines() if "openrouter" in line]
    assert len(lines) == 2 and "HTTP 500" in lines[0] and "read again" in lines[1]


@pytest.mark.parametrize("base_url", [
    "https://proxy.example/api/v1", "http://openrouter.ai/api/v1", "https://openrouter.ai.evil.example/v1",
    "https://openrouter.ai@evil.example/v1", "https://openrouter.ai:8443/v1", "https://openrouter.ai:x/v1"])
async def test_a_connection_that_points_elsewhere_has_no_price(base_url):
    await price_lists.refresh(_client(_good), BOTH)
    assert price_lists.price("openrouter", base_url, "openai/gpt-x", "mine") is None


async def test_a_vendor_without_a_list_and_a_model_not_on_it_have_no_price():
    await price_lists.refresh(_client(_good), BOTH)
    assert price_lists.price("anthropic", "", "openai/gpt-x", "mine") is None
    assert price_lists.price("openrouter", "", "openai/not-listed", "mine") is None
    assert price_lists.price("openrouter", "", None, "mine") is None


async def _rounds(monkeypatch, *answers):
    """Run keep_fresh for one round per answer of `in_use`: the hosts each round read, and how long it then slept."""
    asked, rounds, left = [], [], list(answers)

    def seen(request):
        asked.append(request.url.host)
        return _good(request)

    async def in_use():
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def slept(seconds):
        rounds.append((sorted(asked), seconds))
        asked.clear()
        if not left:
            raise asyncio.CancelledError
    monkeypatch.setattr(price_lists.asyncio, "sleep", slept)
    with pytest.raises(asyncio.CancelledError):
        await price_lists.keep_fresh(_client(seen), in_use)
    return rounds


async def test_only_the_lists_of_vendors_in_use_are_read_and_a_new_one_at_the_next_refresh(monkeypatch):
    soon, later = 300.0, 3600.0
    monkeypatch.setattr(price_lists, "_RETRY_S", soon)
    monkeypatch.setattr(price_lists, "REFRESH_S", later)
    assert await _rounds(monkeypatch, set(), {"openrouter"}, BOTH, {"vercel"}) == [
        ([], soon),
        (["openrouter.ai"], later),
        (["ai-gateway.vercel.sh", "openrouter.ai"], later),
        (["ai-gateway.vercel.sh"], later),
    ]


async def test_a_store_that_cannot_say_which_vendors_are_used_is_asked_again(monkeypatch):
    rounds = await _rounds(monkeypatch, RuntimeError("down"), {"vercel"})
    assert [hosts for hosts, _ in rounds] == [[], ["ai-gateway.vercel.sh"]]
