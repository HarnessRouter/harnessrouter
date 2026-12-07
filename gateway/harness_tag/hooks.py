"""What every public hook does before it reads anything: the only routes of this gateway reachable with no credential
(POST /v1/tag/hooks/telegram/{aid}, /hooks/slack/{aid}/events, /hooks/slack/{aid}/interactivity, GET and POST
/hooks/whatsapp/{aid}). The platform's signature over the raw request body is their only proof, checked by each
channel's hook (constant-time) before the body is parsed.

In order, for every hook:

  1. a token bucket per account id in the path (RATE_PER_S, RATE_BURST): over it, 429, which every platform retries
     later. Kept in this process; one gateway serves one instance.
  2. the body, read up to BODY_MAX[channel] bytes: past it, 413, before the rest is read.
  3. the account, its secret and the signature: an unknown account, an account with no secret yet, a missing or
     wrong signature (or a Slack timestamp more than five minutes off) all get the same answer, REFUSED, so nothing
     about which accounts exist can be learned from outside.

Only then is the body parsed. A paused connection's correctly signed deliveries are answered 200 and dropped, as
anything else a hook chooses not to read: the platform then doesn't resend it, nor count it as a failed delivery.
Only the platform, which holds the secret, can see that answer.
"""
from __future__ import annotations

import hashlib
import time
from collections import OrderedDict

from fastapi import Request
from fastapi.responses import JSONResponse

RATE_PER_S = 10.0              # deliveries per second, per account, kept up
RATE_BURST = 100               # and at once
BUCKETS_KEPT = 10_000          # accounts tracked at once (the least recently seen go first)
BODY_MAX = {"telegram": 1024 * 1024, "slack": 1024 * 1024, "whatsapp": 3 * 1024 * 1024}

_buckets: "OrderedDict[str, tuple[float, float]]" = OrderedDict()


def handle(aid: str) -> str:
    """An account as a log line names it: a short digest, so a log never lists the ids hooks answer on."""
    return hashlib.sha256(str(aid).encode()).hexdigest()[:8]


def allow(key: str, now: float | None = None) -> bool:
    """Take one token from the key's bucket; False when it is empty."""
    now = time.monotonic() if now is None else now
    tokens, at = _buckets.pop(key, (float(RATE_BURST), now))
    tokens = min(float(RATE_BURST), tokens + (now - at) * RATE_PER_S)
    ok = tokens >= 1.0
    _buckets[key] = (tokens - 1.0 if ok else tokens, now)
    while len(_buckets) > BUCKETS_KEPT:
        _buckets.popitem(last=False)
    return ok


async def body(request: Request, channel: str) -> bytes | None:
    """The raw body, byte for byte, or None when it is larger than the channel's cap (read no further)."""
    limit = BODY_MAX[channel]
    declared = request.headers.get("content-length") or ""
    if declared.isdigit() and int(declared) > limit:
        return None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            return None
    return bytes(buf)


def refused() -> JSONResponse:
    """The one answer for an unknown account, a missing secret and a bad signature alike."""
    return JSONResponse({"ok": False}, status_code=403)


def too_many() -> JSONResponse:
    return JSONResponse({"ok": False}, status_code=429, headers={"Retry-After": "1"})


def too_large() -> JSONResponse:
    return JSONResponse({"ok": False}, status_code=413)


def unavailable() -> JSONResponse:
    """A secret that can't be read just now: the platform delivers again later."""
    return JSONResponse({"ok": False}, status_code=503)


def ok() -> dict:
    return {"ok": True}
