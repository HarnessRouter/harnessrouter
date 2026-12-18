"""Published model prices, read from the price lists of the connections that have one.

OpenRouter and Vercel AI Gateway each publish a public list of models with a `pricing` object:
dollars per token, written as strings, under different field names. This module turns an entry of
either list into the same four rates in dollars per million tokens. A rate that is not published
is None, never 0: 0 is a real price, the one a free model has.

Only the lists of vendors this install uses are read, in the background (keep_fresh), and the last
good copy of each is kept with the time it was read. `price` answers from that copy alone, so a slow or failing list never holds up a
request: the price is the last one read, or None when the list was never read.
"""
from __future__ import annotations

import asyncio
import os
import time
import urllib.parse
from decimal import Decimal, InvalidOperation

# The only addresses prices are read from, never a connection's own base URL.
# `fields` maps our name for a rate to the name that list uses for it.
PRICE_LISTS = {
    "openrouter": {
        "url": "https://openrouter.ai/api/v1/models",
        "fields": {"input": "prompt", "output": "completion",
                   "cache_read": "input_cache_read", "cache_write": "input_cache_write"},
    },
    "vercel": {
        "url": "https://ai-gateway.vercel.sh/v1/models",
        "fields": {"input": "input", "output": "output",
                   "cache_read": "input_cache_read", "cache_write": "input_cache_write"},
    },
}

_MILLION = Decimal(1_000_000)

# How often the lists are read, in seconds; 0 never reads them, and every price is then unknown.
REFRESH_S = float(os.environ.get("HR_PRICE_LISTS_S", "3600"))
_CHECK_S = 300.0            # how often to ask which vendors are used, and to retry a failed read
_TIMEOUT_S = 20.0           # one whole read: connecting, waiting and the body

# provider -> {"models": {model id: rates}, "read_at": Unix seconds}: its last good read.
_READ: dict[str, dict] = {}
_failing: set[str] = set()  # the lists whose last read failed, so a failure is logged once


def per_million(per_token: object) -> float | None:
    """A published price per token as dollars per million tokens, or None when it is not a price.

    The multiplication is done in Decimal, so the result is the published number exactly.
    OpenRouter writes -1 for a router whose price depends on the model it picks: not a price.
    """
    if not isinstance(per_token, str):
        return None
    try:
        price = Decimal(per_token)
    except InvalidOperation:
        return None
    if not price.is_finite() or price < 0:
        return None
    return float(price * _MILLION)


def rates(provider: str, pricing: object) -> dict[str, float | None] | None:
    """The four rates of one list entry's `pricing`, or None when it has no token price.

    Some models that charge per song or per second are listed with token prices of 0. They are not
    free, so zeros are a price only when input and output are both published and no request is charged.
    Nor is a rate that Vercel marks `varies_by_provider` a price: it is not what every request pays.
    """
    if not isinstance(pricing, dict) or pricing.get("varies_by_provider"):
        return None
    fields = PRICE_LISTS[provider]["fields"]
    out = {name: per_million(pricing.get(theirs)) for name, theirs in fields.items()}
    if not out["input"] and not out["output"]:
        free = out["input"] == 0 and out["output"] == 0 and not per_million(pricing.get("request"))
        if not free:
            return None
    return out


def parse_list(provider: str, body: object) -> dict[str, dict[str, float | None]]:
    """A whole price list as {model id: rates}, leaving out the models without a token price."""
    models = body.get("data") if isinstance(body, dict) else None
    out = {}
    for model in models if isinstance(models, list) else []:
        if not isinstance(model, dict) or not isinstance(model.get("id"), str):
            continue
        found = rates(provider, model.get("pricing"))
        if found is not None:
            out[model["id"]] = found
    return out


async def _read(provider: str, client) -> bool:
    """Read one list and keep it. A failed read keeps the copy there was, with its date."""
    why = ""
    try:
        async with asyncio.timeout(_TIMEOUT_S):
            r = await client.get(PRICE_LISTS[provider]["url"], follow_redirects=False)
        if r.status_code != 200:
            why = f"HTTP {r.status_code}"
        else:
            models = parse_list(provider, r.json())
            if models:
                _READ[provider] = {"models": models, "read_at": int(time.time())}
            else:
                why = "the answer carried no prices"
    except Exception as e:  # noqa: BLE001 - prices are extra: a failed read must not end the refresh
        why = type(e).__name__
    if why and provider not in _failing:
        _failing.add(provider)
        kept = "keeping the last list read" if provider in _READ else "its prices are unknown until it is read"
        print(f"[prices] could not read the {provider} price list ({why}); {kept}", flush=True)
    elif not why and provider in _failing:
        _failing.discard(provider)
        print(f"[prices] the {provider} price list is read again", flush=True)
    return not why


async def refresh(client, providers) -> bool:
    """Read the lists of these vendors once, side by side. True when all of them were read."""
    return all(await asyncio.gather(*(_read(p, client) for p in PRICE_LISTS if p in providers)))


async def keep_fresh(client, in_use) -> None:
    """Read each list now and then every REFRESH_S, for as long as the gateway runs.

    `in_use` answers the vendors this install has a connection to. It is asked every _CHECK_S, so the list
    of a vendor added later is read within that time, and an install that uses neither contacts neither.
    Each list has its own time to be read again: a new vendor or a failed read does not read the other."""
    check = min(_CHECK_S, REFRESH_S)
    due: dict[str, float] = {}      # provider -> when its list is read again; one never read is due now
    while True:
        try:
            providers = await in_use()
        except Exception as e:  # noqa: BLE001 - a store that is down now may answer at the next check
            print(f"[prices] could not tell which vendors are used ({type(e).__name__}); no list is read", flush=True)
            providers = set()
        now = time.monotonic()
        wanted = {p for p in PRICE_LISTS if p in providers and due.get(p, now) <= now}
        if wanted:
            await refresh(client, wanted)
            now = time.monotonic()
            due.update({p: now + (check if p in _failing else REFRESH_S) for p in wanted})
        await asyncio.sleep(min([check, *(due[p] - now for p in PRICE_LISTS if p in providers)]))


def covers(provider: str, base_url: object) -> bool:
    """Whether a price list applies to a connection: its vendor has one, and its base URL is the
    vendor's own endpoint. An empty one is: the provider's known endpoint is used. Any other host is
    somewhere else, with prices of its own."""
    if provider not in PRICE_LISTS:
        return False
    raw = str(base_url or "").strip()
    if not raw:
        return True
    try:
        url = urllib.parse.urlsplit(raw)
        port = url.port
    except ValueError:
        return False
    ours = urllib.parse.urlsplit(PRICE_LISTS[provider]["url"])
    return url.scheme == ours.scheme and url.hostname == ours.hostname and port in (None, 443)


def price(provider: str, base_url: object, model_id: object, connection: str) -> dict | None:
    """The protocol's `price` for a model on a connection, or None when it is unknown.

    `provider` and `model_id` are the vendor's name and its own id for the model. Reads the kept
    copy only, never the network."""
    if not covers(provider, base_url):
        return None
    read = _READ.get(provider)
    found = read["models"].get(model_id) if read else None
    if found is None:
        return None
    return {"currency": "USD", **found, "connection": connection,
            "source": PRICE_LISTS[provider]["url"], "read_at": read["read_at"]}
