"""What a response webhook sends and how it is signed: names, times and bytes, no I/O.

The headers follow the Standard Webhooks specification, so a receiver verifies with a library it already
has. The delivery itself (which rows are due, the claim, the call) is app.py's.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets

# Seconds to wait before each attempt, one entry per attempt: six, over about 2.5 hours.
RETRY_DELAYS_S = (0, 10, 60, 300, 1800, 7200)
# How long a rotated-out secret still signs. Longer than every retry together, so a call already waiting when the
# secret is rotated carries a signature under both, and a receiver that has not taken the new one yet still verifies.
PREVIOUS_VALID_S = 24 * 3600

_SECRET_PREFIX = "whsec_"


def delivery_id(response_id: str) -> str:
    """The delivery's id, made from the response's: a response has one delivery, so every writer that settles it
    names the same one, and a receiver drops a repeat by it."""
    return "whd_" + hashlib.sha256(response_id.encode()).hexdigest()[:32]


def new_secret() -> str:
    return _SECRET_PREFIX + base64.b64encode(secrets.token_bytes(32)).decode()


def rotated(have: dict | None, now: float) -> dict:
    """A workspace's secrets after a rotation, or when first made (`have` None). The secret it replaces still signs
    for PREVIOUS_VALID_S, and a second rotation inside that time drops the oldest, so never more than two sign."""
    old = have["current"] if have else None
    return {"current": new_secret(), "previous": old, "previous_until": int(now) + PREVIOUS_VALID_S if old else 0}


def previous_expires_at(have: dict, now: float) -> int | None:
    """When the rotated-out secret stops signing, or None when none signs any more."""
    return have["previous_until"] if have.get("previous") and have["previous_until"] > now else None


def valid_secrets(have: dict, now: float) -> list[str]:
    """The secrets that sign at `now`, the current one first."""
    return [have["current"]] + ([have["previous"]] if previous_expires_at(have, now) else [])


def sign(valid: list[str], delivery: str, ts: int, body: bytes) -> str:
    """The webhook-signature header: one `v1,` signature per secret, space-separated, as Standard Webhooks allows.
    The key is each secret's decoded bytes, not its text."""
    def one(secret: str) -> str:
        key = base64.b64decode(secret.removeprefix(_SECRET_PREFIX))
        mac = hmac.new(key, f"{delivery}.{ts}.".encode() + body, hashlib.sha256).digest()
        return "v1," + base64.b64encode(mac).decode()
    return " ".join(one(s) for s in valid)


def event_body(response_id: str, status: str, created_at: int, incomplete_details: object, public_base: str) -> str:
    """The event as it is sent, on every attempt. It says that a response ended and where to read it, never what the
    response holds: of `incomplete_details` only the reason, since the record's may also carry what the turn left."""
    reason = incomplete_details.get("reason") if isinstance(incomplete_details, dict) else None
    return json.dumps({
        "type": f"response.{status}", "id": delivery_id(response_id), "created_at": created_at,
        "data": {"response_id": response_id, "status": status,
                 "incomplete_details": {"reason": str(reason)} if reason else None,
                 **({"url": f"{public_base}/v1/responses/{response_id}"} if public_base else {})}},
        separators=(",", ":"))
