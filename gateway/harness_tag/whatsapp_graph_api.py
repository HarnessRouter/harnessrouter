"""whatsapp_graph_api — the WhatsApp Cloud API calls Harness Tag makes, pure: no records, no secrets kept.

Harness Tag is its only caller. One Meta app and number is one account: its system-user token is passed in on
every call and never kept here.

Inbound (pure): verify_signature(app_secret, raw_body, header), Meta's X-Hub-Signature-256 over the raw body; and
read_messages / failed_statuses, a delivery's people's messages and our refused sends.

Calls (one each, errors as delivery kinds plus OUTSIDE_WINDOW, raised as GraphError with Meta's code):
  get_number, subscribe_app, set_number_callback, clear_number_callback  — connect and disconnect
  send_text, send_buttons, react, typing                                   — a turn

The request shapes are the ones measured on a test number:
  - a reaction replaces the sender's last one on that message, and "emoji": "" removes it;
  - the typing indicator goes with the read receipt of one message; a resend while it shows is ignored;
  - the per-number callback is POST /<PHONE_NUMBER_ID> {webhook_configuration{override_callback_uri,
    verify_token}}; Meta checks the URL with a GET handshake first and answers {"success": true};
    override_callback_uri "" clears it;
  - a reply button is interactive{type: button}; a tap comes back as button_reply{id, title}.

Outside the 24-hour window a text is usually accepted (200) and fails later as a `failed` status with 131047,
which the hook reads; OUTSIDE_WINDOW here covers Meta refusing it at once.

The token goes in the Authorization header. Nothing here puts a URL, a transport exception's words or a request
into an error: an error names the call, Meta's code and Meta's own message only. Every id that goes into a
URL path must be digits, so a pasted value can't reach another Graph object.
"""
from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass

import httpx

from harness_tag.delivery import (BAD_REQUEST, FORBIDDEN, NOT_MODIFIED, RATE_LIMITED, RETRIABLE,  # noqa: F401
                                   UNAUTHORIZED, SendError)
CHANNEL = "whatsapp"
# v26.0: released 2026-07-29, no end date announced. Every call here is the same from v21 on.
GRAPH_VERSION = "v26.0"
API_BASE = f"https://graph.facebook.com/{GRAPH_VERSION}"
# a send outside the person's 24-hour window: it needs a template (not sent here); the result waits for their next
# message instead (core.hold_result)
OUTSIDE_WINDOW = "outside_window"


def is_bsuid(handle: str) -> bool:
    """A WhatsApp user id (BSUID: "US.1349…", or a parent "US.ENT.…") rather than a phone number (digits only)."""
    return "." in (handle or "")


def _names_another(contact: dict, phone: str, uid: str) -> bool:
    """A contact whose number or user id differs from the message's own is another sender's: taking its other id would
    alias one person to another."""
    return bool((phone and contact.get("wa_id") and str(contact["wa_id"]) != phone)
                or (uid and contact.get("user_id") and str(contact["user_id"]) != uid))


def verify_signature(app_secret: str, raw_body: bytes, header: str | None) -> bool:
    """True iff `header` is a valid X-Hub-Signature-256 for `raw_body` under `app_secret`: Meta sends
    "sha256=<hex>". Constant-time. A missing secret or header is a refusal, never an open door."""
    if not app_secret or not header:
        return False
    prefix, _, sig = header.partition("=")
    if prefix != "sha256" or not sig:
        return False
    expected = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), sig.strip().encode())     # as bytes: str raises on non-ASCII

# What the core may rely on: no edits; one reaction per message; reply buttons 1:1 and inside
# the window; the typing indicator for about 25 s. Every chat is a DM, so read_all doesn't apply.
CAPABILITIES = frozenset({"react", "buttons", "typing"})

MAX_TEXT = 4096                 # a text message's body
MAX_BUTTON_BODY = 1024          # an interactive message's body
MAX_BUTTONS = 3
MAX_BUTTON_TITLE = 20
MAX_BUTTON_ID = 256
MAX_DETAIL = 200

_ID = re.compile(r"^[0-9]{1,30}$")
_TOKEN = re.compile(r"^[\x21-\x7e]{20,}$")

# Meta's error codes (BASE/support/error-codes, and the Graph API's own). Anything not listed: a 5xx or an error
# Meta marks is_transient is RETRIABLE, else BAD_REQUEST, so the caller doesn't retry what won't change.
_UNAUTHORIZED = {190, 102, 10}                       # token invalid or expired; permission missing (10, 200–299)
_RATE_LIMITED = {4, 17, 32, 613, 80007, 130429, 131056, 131048}
_FORBIDDEN = {131026, 131031, 368, 130497}           # can't reach this person; the account locked or restricted
_RETRIABLE = {1, 2, 131000, 131016, 133004}
_OUTSIDE_WINDOW = {131047}


class GraphError(SendError):
    """A refused call, with Meta's `code` and `subcode` for the console's words."""

    def __init__(self, kind: str, method: str, detail: str = "", code: int | None = None,
                 subcode: int | None = None):
        super().__init__(kind, method, detail)
        self.code, self.subcode = code, subcode


@dataclass
class Number:
    id: str
    display_phone_number: str       # as Meta shows it, e.g. "+1 555-010-0000"
    verified_name: str


def token_ok(token: str) -> bool:
    """Something a header can carry as a token. Shape only: get_number is what proves a token works."""
    return bool(_TOKEN.match(token or ""))


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def classify(status: int, code: int | None, transient: bool = False) -> str:
    if code in _OUTSIDE_WINDOW:
        return OUTSIDE_WINDOW
    if code in _UNAUTHORIZED or (code is not None and 200 <= code <= 299):
        return UNAUTHORIZED
    if status == 429 or code in _RATE_LIMITED:
        return RATE_LIMITED
    if code in _FORBIDDEN:
        return FORBIDDEN
    if status >= 500 or code in _RETRIABLE or transient:
        return RETRIABLE
    return BAD_REQUEST


_http: httpx.AsyncClient | None = None


def _client() -> httpx.AsyncClient:
    """One pooled client for every account: a turn makes several small calls to one host."""
    global _http
    if _http is None:
        _http = httpx.AsyncClient(base_url=API_BASE, timeout=httpx.Timeout(connect=5.0, read=20.0, write=10.0, pool=10.0),
                                  limits=httpx.Limits(max_connections=64, max_keepalive_connections=16))
    return _http


async def close_client() -> None:
    global _http
    if _http is not None:
        await _http.aclose()
        _http = None


def _object(object_id: str, method: str) -> str:
    if not _ID.match(object_id or ""):
        raise GraphError(BAD_REQUEST, method, "not an id")
    return object_id


async def call(token: str, method: str, verb: str, path: str, *, params: dict | None = None,
               body: dict | None = None) -> dict:
    """One Graph API call; its answer, or GraphError. `method` names the call in errors and logs. Never retries:
    the caller knows whether a second send would send the message twice."""
    if not token_ok(token):
        raise GraphError(UNAUTHORIZED, method, "not a token")
    try:
        r = await _client().request(verb, path, params=params, json=body,
                                    headers={"Authorization": f"Bearer {token}"})
    except httpx.TimeoutException as e:
        raise GraphError(RETRIABLE, method, "timed out") from e
    except Exception as e:  # noqa: BLE001 — its words can carry the request
        raise GraphError(RETRIABLE, method, type(e).__name__) from e
    try:
        data = r.json()
    except ValueError:
        data = None
    if r.status_code < 400:
        return data if isinstance(data, dict) else {}
    err = data.get("error") if isinstance(data, dict) else None
    err = err if isinstance(err, dict) else {}
    code, subcode = _int(err.get("code")), _int(err.get("error_subcode"))
    words = str(err.get("message") or "")[:MAX_DETAIL]
    detail = f"{code}{'/' + str(subcode) if subcode else ''}: {words}" if code is not None else f"HTTP {r.status_code}"
    raise GraphError(classify(r.status_code, code, bool(err.get("is_transient"))), method, detail, code, subcode)


def _succeeded(data: dict, method: str) -> None:
    """A settings call answers {"success": true}; anything else didn't take."""
    if data.get("success") is not True:
        raise GraphError(RETRIABLE, method, "no success in the answer")


# ── Connect and disconnect ───────────────────────────────────────────────────
async def get_number(token: str, phone_number_id: str) -> Number:
    """The number behind a phone number ID: proves the token, the ID and that the token's system user has been
    given the WhatsApp account (100/33 if not)."""
    pnid = _object(phone_number_id, "get_number")
    data = await call(token, "get_number", "GET", f"/{pnid}",
                      params={"fields": "display_phone_number,verified_name"})
    return Number(id=str(data.get("id") or pnid), display_phone_number=str(data.get("display_phone_number") or ""),
                  verified_name=str(data.get("verified_name") or ""))


async def subscribe_app(token: str, waba_id: str) -> None:
    """Subscribe the token's app to the WhatsApp account, or real messages never arrive."""
    waba = _object(waba_id, "subscribe_app")
    _succeeded(await call(token, "subscribe_app", "POST", f"/{waba}/subscribed_apps"), "subscribe_app")


async def set_number_callback(token: str, phone_number_id: str, url: str, verify_token: str) -> None:
    """Send this number's messages to `url`. Meta checks it with a GET handshake carrying `verify_token` before
    saving (2200 if the check fails, the old setting kept)."""
    pnid = _object(phone_number_id, "set_number_callback")
    if not url.startswith("https://") or not verify_token:
        raise GraphError(BAD_REQUEST, "set_number_callback", "an https callback and a verify token are needed")
    _succeeded(await call(token, "set_number_callback", "POST", f"/{pnid}", body={
        "webhook_configuration": {"override_callback_uri": url, "verify_token": verify_token}}), "set_number_callback")


async def clear_number_callback(token: str, phone_number_id: str) -> None:
    """Send this number's messages back to the account's or the app's callback."""
    pnid = _object(phone_number_id, "clear_number_callback")
    _succeeded(await call(token, "clear_number_callback", "POST", f"/{pnid}", body={
        "webhook_configuration": {"override_callback_uri": ""}}), "clear_number_callback")


# ── A turn ───────────────────────────────────────────────────────────────────
def _to(handle: str) -> dict:
    """A BSUID goes as `recipient` (since 2026-07), a phone number as `to`."""
    if not handle:
        raise GraphError(BAD_REQUEST, "send", "no recipient")
    return {"recipient" if is_bsuid(handle) else "to": handle}


async def _send(token: str, phone_number_id: str, method: str, to: str, message: dict,
                quote: str | None = None) -> str:
    pnid = _object(phone_number_id, method)
    body = {"messaging_product": "whatsapp", "recipient_type": "individual", **_to(to), **message}
    if quote:
        body["context"] = {"message_id": quote}
    data = await call(token, method, "POST", f"/{pnid}/messages", body=body)
    messages = data.get("messages")
    first = messages[0] if isinstance(messages, list) and messages and isinstance(messages[0], dict) else {}
    return str(first.get("id") or "")     # "" on an odd 2xx answer: the send did happen


async def send_text(token: str, phone_number_id: str, to: str, text: str, *, quote: str | None = None) -> str:
    """One text message, quoting `quote` (a wamid) if given; its wamid. Splitting is the caller's (MAX_TEXT)."""
    if not text or len(text) > MAX_TEXT:
        raise ValueError("a text message holds 1 to 4,096 characters")
    return await _send(token, phone_number_id, "send_text", to, {"type": "text", "text": {"body": text}}, quote)


async def send_buttons(token: str, phone_number_id: str, to: str, text: str, buttons: list[tuple[str, str]], *,
                       quote: str | None = None) -> str:
    """A message with reply buttons, (title, id) each; its wamid. A tap comes back with the button's id."""
    if not text or len(text) > MAX_BUTTON_BODY:
        raise ValueError("a message with buttons holds 1 to 1,024 characters")
    if not 1 <= len(buttons) <= MAX_BUTTONS or any(
            not title or len(title) > MAX_BUTTON_TITLE or not bid or len(bid) > MAX_BUTTON_ID for title, bid in buttons):
        raise ValueError("1 to 3 buttons, a title of 1 to 20 characters and an id of 1 to 256 each")
    return await _send(token, phone_number_id, "send_buttons", to, {"type": "interactive", "interactive": {
        "type": "button", "body": {"text": text},
        "action": {"buttons": [{"type": "reply", "reply": {"id": bid, "title": title}} for title, bid in buttons]}}},
        quote)


async def react(token: str, phone_number_id: str, to: str, message_id: str, emoji: str) -> None:
    """Set our reaction on a message, replacing the last one; "" removes it. Not held to the window (measured)."""
    if not message_id:
        raise GraphError(BAD_REQUEST, "react", "no message")
    await _send(token, phone_number_id, "react", to, {"type": "reaction", "reaction": {
        "message_id": message_id, "emoji": emoji}})


async def typing(token: str, phone_number_id: str, message_id: str) -> None:
    """Mark a message read and show "typing…" for up to 25 s. A resend while it shows is ignored (measured)."""
    pnid = _object(phone_number_id, "typing")
    if not message_id:
        raise GraphError(BAD_REQUEST, "typing", "no message")
    _succeeded(await call(token, "typing", "POST", f"/{pnid}/messages", body={
        "messaging_product": "whatsapp", "status": "read", "message_id": message_id,
        "typing_indicator": {"type": "text"}}), "typing")


# ── Reading a delivery ───────────────────────────────────────────────────────
# Each message's timestamp, `context.id` (a swipe-reply) and a button's id are read too. Shapes as measured on a test
# number: `from_user_id` / `contacts[].user_id` (the BSUID), `from` / `contacts[].wa_id` (the number, when shared),
# `context.id`, `interactive.button_reply.id`.
_IGNORED_TYPES = ("system", "unsupported", "reaction", "ephemeral", "request_welcome")


@dataclass
class Inbound:
    message_id: str          # the wamid
    sender: str              # the BSUID, else the phone number's digits: the chat, and where replies go
    phone: str               # the number's digits, "" when the person doesn't share it
    name: str                # the profile name, ""
    at: float                # Meta's timestamp (seconds); 0 when it sent none
    text: str                # the text, a caption, or a placeholder ("[image]")
    quote: str = ""          # context.id: the message this one swipe-replies to
    button: str = ""         # a button's id (`stop:<task id>`), "" when it isn't a tap


def _media_text(msg: dict, kind: str) -> str:
    node = msg.get(kind) if isinstance(msg.get(kind), dict) else {}
    caption = str(node.get("caption") or "").strip()
    if caption:
        return caption
    if kind == "audio":
        return "[voice message]" if node.get("voice") else "[audio]"
    if kind == "document":
        name = str(node.get("filename") or "").strip()
        return f"[document: {name[:200]}]" if name else "[document]"
    return {"contacts": "[contact]"}.get(kind, f"[{kind}]")


def failed_statuses(payload: dict) -> list[str]:
    """Meta's code for each message of ours it took and then couldn't deliver (value.statuses[], status `failed`),
    in the delivery's order; "?" when it gave none. Only the code: never the recipient or Meta's words."""
    out: list[str] = []
    for entry in (payload or {}).get("entry") or []:
        for change in (entry.get("changes") or []) if isinstance(entry, dict) else []:
            value = change.get("value") if isinstance(change, dict) and isinstance(change.get("value"), dict) else {}
            for st in value.get("statuses") or []:
                if not isinstance(st, dict) or st.get("status") != "failed":
                    continue
                errors = [e for e in st.get("errors") or [] if isinstance(e, dict)]
                code = str(errors[0].get("code") or "") if errors else ""
                out.append(code[:12] if code.isdigit() else "?")
    return out


def read_messages(payload: dict) -> list[Inbound]:
    """The people's messages in a delivery, oldest first by Meta's timestamp. Statuses, our own echoes, system and
    unsupported messages, reactions and anything without a sender or an id are left out."""
    out: list[Inbound] = []
    for entry in (payload or {}).get("entry") or []:
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes") or []:
            if not isinstance(change, dict) or change.get("field", "messages") != "messages":
                continue
            value = change.get("value") if isinstance(change.get("value"), dict) else {}
            contacts = [c for c in value.get("contacts") or [] if isinstance(c, dict)]
            for msg in value.get("messages") or []:
                if not isinstance(msg, dict):
                    continue
                item = _read_one(msg, contacts)
                if item:
                    out.append(item)
    return sorted(out, key=lambda m: m.at)


def _read_one(msg: dict, contacts: list[dict]) -> Inbound | None:
    kind = str(msg.get("type") or "text")
    if kind in _IGNORED_TYPES:
        return None
    bsuid, phone = str(msg.get("from_user_id") or ""), str(msg.get("from") or "")
    contact = next((c for c in contacts if (bsuid and c.get("user_id") == bsuid) or (phone and c.get("wa_id") == phone)),
                   contacts[0] if len(contacts) == 1 else {})
    if _names_another(contact, phone, bsuid):
        contact = {}          # someone else's: neither its number, its BSUID nor its name
    bsuid = bsuid or str(contact.get("user_id") or "")
    phone = phone or str(contact.get("wa_id") or "")
    phone = phone if phone.isdigit() else ""
    wamid = str(msg.get("id") or "")
    if not wamid or not (bsuid or phone):
        return None
    try:
        at = float(msg.get("timestamp") or 0)
    except (TypeError, ValueError):
        at = 0.0
    button = ""
    if kind == "interactive":
        node = (msg.get("interactive") or {}) if isinstance(msg.get("interactive"), dict) else {}
        reply = node.get("button_reply") or node.get("list_reply") or {}
        reply = reply if isinstance(reply, dict) else {}
        button, text = str(reply.get("id") or ""), str(reply.get("title") or "")
    elif kind == "button":                             # a template's quick reply: its text is what was chosen
        text = str((msg.get("button") or {}).get("text") or "") if isinstance(msg.get("button"), dict) else ""
    elif kind == "text":
        text = str((msg.get("text") or {}).get("body") or "") if isinstance(msg.get("text"), dict) else ""
    else:
        text = _media_text(msg, kind)
    context = msg.get("context") if isinstance(msg.get("context"), dict) else {}
    profile = contact.get("profile") if isinstance(contact.get("profile"), dict) else {}
    return Inbound(message_id=wamid, sender=bsuid or phone, phone=phone, name=str(profile.get("name") or "")[:200],
                   at=at, text=text, quote=str(context.get("id") or ""), button=button[:256])
