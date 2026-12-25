"""The receiver of the daily usage summaries (docs/usage-data.md): takes one, checks every field, passes it on.

An install sends here and nowhere else. What this service never does is as much its job as what it does:
- it does not write a sender's address anywhere, in a log or with a summary. The address is used for a limit held in
  memory, under a hash with a key made at start, and is gone with the process;
- it does not keep a summary, answer with anything but a status, or repeat what came when it refuses one;
- it does not trim: a summary with one unlisted field, name or value is refused whole (usage_schema.check).

HR_USAGE_POSTHOG_KEY is the project's key, given as a secret. It is only here, never in an install.
"""
from __future__ import annotations

import asyncio
import collections
import datetime
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import time
import uuid

import httpx
from starlette.applications import Starlette
from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response
from starlette.routing import Route

import usage_schema as schema

POSTHOG_URL = "https://eu.i.posthog.com/i/v0/e/"
PER_ADDRESS_DAY = 20              # installs behind one address that are taken in a day
OLDEST_DAYS = 4
BODY_S = 10                       # a summary is a few KB: what takes longer to arrive is let go
OPEN_MAX = 100                    # summaries in work at once; an install that is turned away tries again
SEEN_MAX = 200_000
# the namespace of the event ids: one install and one day are always the same event, so a repeat is not counted twice
_EVENTS = uuid.UUID("5e2c0f0a-6f0b-4a53-9d43-4b0f2d5a1c77")

# httpx writes each request's address at info; nothing of a request is logged here, by anyone
for _name in ("httpx", "httpcore", "uvicorn.access"):
    logging.getLogger(_name).disabled = True


class Limits:
    """What was taken today, in memory only: a hash for each address and for each install and day."""

    def __init__(self, now=time.time):
        self._now, self._key, self._day = now, secrets.token_bytes(32), 0
        self._by_address: collections.OrderedDict = collections.OrderedDict()
        self._seen: collections.OrderedDict = collections.OrderedDict()

    def _hash(self, text: str) -> bytes:
        return hmac.new(self._key, text.encode(), hashlib.sha256).digest()[:16]

    def address(self, address: str) -> bool:
        day = int(self._now() // 86400)
        if day != self._day:
            self._day, self._key = day, secrets.token_bytes(32)
            self._by_address.clear()
            self._seen.clear()
        h = self._hash(address)
        n = self._by_address[h] = self._by_address.pop(h, 0) + 1
        while len(self._by_address) > SEEN_MAX:           # full: the one not heard from for longest is forgotten
            self._by_address.popitem(last=False)
        return n <= PER_ADDRESS_DAY

    def seen(self, install: str, day: str) -> bool:
        return self._hash(install + day) in self._seen

    def took(self, install: str, day: str) -> None:
        self._seen[self._hash(install + day)] = None
        while len(self._seen) > SEEN_MAX:
            self._seen.popitem(last=False)


def _address(request: Request) -> str:
    """The sender's, as the platform's own ingress wrote it: the last entry, since a sender can write the others.
    One IPv6 connection usually holds a whole /64, so that is what counts as one sender."""
    last = ",".join(request.headers.getlist("x-forwarded-for")).split(",")[-1].strip()
    text = last or (request.client.host if request.client else "")
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return text
    if ip.version == 4 or ip.ipv4_mapped:
        return str(ip.ipv4_mapped if ip.version == 6 else ip)
    return str(ipaddress.ip_network((int(ip), 64), strict=False))


async def _body(request: Request) -> bytes | None:
    """At most MAX_BYTES, or None. The size is held while it arrives, before anything reads it."""
    raw = b""
    async for part in request.stream():
        raw += part
        if len(raw) > schema.MAX_BYTES:
            return None
    return raw


def event(doc: dict, key: str) -> dict:
    """One summary as an event: no person, no place, and the install's ID as the only identity."""
    return {"api_key": key, "event": "daily_summary", "distinct_id": doc["install_id"],
            "uuid": str(uuid.uuid5(_EVENTS, doc["install_id"] + doc["day"])), "timestamp": doc["day"] + "T12:00:00Z",
            "properties": {**{k: v for k, v in doc.items() if k != "install_id"},
                           "$process_person_profile": False, "$geoip_disable": True, "$ip": None}}


def make_app(key: str, *, client: httpx.AsyncClient | None = None, now=time.time) -> Starlette:
    limits = Limits(now)
    http = client or httpx.AsyncClient(timeout=10, follow_redirects=False)

    open_now = 0

    async def summary(request: Request) -> Response:
        nonlocal open_now
        if open_now >= OPEN_MAX:
            return Response(status_code=503)
        open_now += 1
        try:
            return await take(request)
        finally:
            open_now -= 1

    async def take(request: Request) -> Response:
        if not limits.address(_address(request)):
            return Response(status_code=429)
        try:
            async with asyncio.timeout(BODY_S):
                raw = await _body(request)
            if raw is None:
                return Response(status_code=413)
            doc = json.loads(raw)
            schema.check(doc)
            age = datetime.datetime.fromtimestamp(now(), datetime.timezone.utc).date() - datetime.date.fromisoformat(doc["day"])
        except TimeoutError:
            return Response(status_code=408, headers={"connection": "close"})
        except ClientDisconnect:
            return Response(status_code=400)
        except (ValueError, RecursionError):         # not JSON, or not a summary (Refused is a ValueError)
            return Response(status_code=422)
        if not 0 <= age.days <= OLDEST_DAYS:
            return Response(status_code=422)
        if limits.seen(doc["install_id"], doc["day"]):
            return Response(status_code=204)
        try:
            r = await http.post(POSTHOG_URL, json=event(doc, key))
            passed = r.status_code == 200
        except httpx.HTTPError:
            passed = False
        if not passed:
            return Response(status_code=503)         # the install tries again later
        limits.took(doc["install_id"], doc["day"])
        return Response(status_code=204)

    async def health(_: Request) -> Response:
        return Response(status_code=200)

    return Starlette(routes=[Route("/v1/summary", summary, methods=["POST"]), Route("/healthz", health)])


def app() -> Starlette:
    key = os.environ.get("HR_USAGE_POSTHOG_KEY", "").strip()
    if not key:
        raise SystemExit("HR_USAGE_POSTHOG_KEY is not set")
    return make_app(key)
