"""Harness Tag's console API for WhatsApp: the owner's own Meta app and number, and WhatsApp's part of the shared
routes (registered in console.CHANNELS).

  POST   /v1/tag/harnesses/{hid}/whatsapp            start: an account in `connecting`, with the stated use and its
                                                     attestation; answers the `hook_url`
  POST   /v1/tag/accounts/{aid}/whatsapp-credentials the system-user token, phone number ID, WhatsApp Business
                                                     account ID and App Secret

Saving the credentials reads the number from Meta with the given token (so the phone number ID is proven to be that
token's before anything is kept), refuses a number another connection holds, stores the secrets, subscribes the app to
the WhatsApp Business account and points the number's own callback at our hook (Meta checks it with a handshake
first, so the secrets are stored before). Only the number moves: the app's other numbers keep their callback. If Meta
refuses the callback for a reason the owner can fix in Meta (a permission), the account stays `connecting` and the
answer carries the callback URL and verify token to paste in the app's WhatsApp › Configuration; the first signed
request makes it live, as Slack's Retry does. The secrets go to the encrypted secret store and never come back out;
the verify token is shown to the owner, since Meta needs it pasted in that case.

The App Secret can't be checked from here: Meta has no call that proves it with this token. A wrong one shows as the
hook refusing every delivery's signature, counted as drops.

And one public route:

  GET    /v1/tag/hooks/whatsapp/{aid}                Meta's handshake: the account's verify token, then the challenge
  POST   /v1/tag/hooks/whatsapp/{aid}                deliveries, signed with the App Secret (X-Hub-Signature-256)
"""
from __future__ import annotations

import hmac
import json
import logging
import re
import secrets as _secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from harness_tag import console, core, hooks, secret_store, whatsapp_inbound, whatsapp_outbound
from harness_tag import whatsapp_graph_api as wg

router = APIRouter(tags=["harness-tag"], dependencies=[Depends(console.signed_in)])   # under routes.py's /v1/tag
hooks_router = APIRouter(tags=["harness-tag"])    # the public hook: no credential, the platform's signature only
log = logging.getLogger("harness.tag")

SECRETS = ("wa-token", "wa-app-secret", "wa-verify-token")
ATTEST_VERSION = "wa-attest-1"                 # the attestation's wording, as the console shows it
USE_MIN, USE_MAX = 10, 200
NAME_MAX = 100                                 # the display name kept for the harness (Meta's are far shorter)
_APP_SECRET = re.compile(r"[0-9a-f]{16,64}")
_ID = re.compile(r"[0-9]{1,30}")

IN_USE = "This number is already connected to a harness. Disconnect it there first, or use another number."
TOKEN_WORDS = "The token isn't valid or has expired. Create a system-user token and paste it again."
NOT_FOUND = ("That phone number ID wasn't found, or this token's system user hasn't been given the WhatsApp "
             "account (step 1).")
PERMISSIONS = ("The token is missing the WhatsApp permissions listed in step 1: whatsapp_business_messaging and "
               "whatsapp_business_management.")
NOT_REGISTERED = "This number isn't registered for the Cloud API yet. Register it in Meta first."
CHECK_FAILED = ("Meta couldn't reach this server's address to check it. Make sure HARNESS_PUBLIC_BASE_URL is the https "
                "address Meta can reach, then try again.")
SLOW_DOWN = "Meta asked us to slow down. Try again in a minute."
UNREACHABLE = "Meta didn't answer just now. Try again in a moment."
REVOKED = ("Meta no longer accepts this connection's token: it was revoked or has expired. Create a new "
           "system-user token and paste it here with the other details.")


def hook_url(aid: str) -> str:
    return console.hook_url("whatsapp", aid)


def _permission(e: wg.GraphError) -> bool:
    return e.code == 10 or (e.code is not None and 200 <= e.code <= 299)


def refused(e: wg.GraphError) -> HTTPException:
    """What Meta said, in the owner's terms. Anything else is "Meta refused this" with Meta's own words, which name
    nothing of ours."""
    log.warning("tag: whatsapp %s refused: %s %s", e.method, e.kind, e.code or "")
    if e.code == 190 or (e.kind == wg.UNAUTHORIZED and not _permission(e)):
        return HTTPException(status_code=400, detail=TOKEN_WORDS)
    if _permission(e):
        return HTTPException(status_code=400, detail=PERMISSIONS)
    if e.code == 100 and e.subcode == 33:
        return HTTPException(status_code=400, detail=NOT_FOUND)
    if e.code == 133010:
        return HTTPException(status_code=400, detail=NOT_REGISTERED)
    if e.code == 2200:
        return HTTPException(status_code=502, detail=CHECK_FAILED)
    if e.kind == wg.RATE_LIMITED:
        return HTTPException(status_code=429, detail=SLOW_DOWN)
    if e.kind == wg.RETRIABLE:
        return HTTPException(status_code=502, detail=UNREACHABLE)
    words = e.detail.partition(": ")[2] if e.code is not None else ""
    return HTTPException(status_code=400, detail=f"Meta refused this: {words}" if words else "Meta refused this.")


def _manual(e: wg.GraphError) -> bool:
    """A refusal of the number's callback the owner can work around by pasting it in Meta: a missing permission, or a
    refusal of this call we don't know. Not a dead token, not Meta's check failing (2200: this server's address), and
    not a moment's trouble."""
    if e.code in (190, 2200) or e.kind in (wg.RATE_LIMITED, wg.RETRIABLE):
        return False
    return _permission(e) or e.kind in (wg.BAD_REQUEST, wg.FORBIDDEN)


def _use(text: str) -> str:
    use = " ".join((text or "").split())
    if not USE_MIN <= len(use) <= USE_MAX:
        raise HTTPException(status_code=400, detail=f"Say what this harness does for your team in {USE_MIN} to {USE_MAX} characters.")
    return use


class StartWhatsApp(BaseModel):
    use_text: str = Field(max_length=1000)
    attested: bool = False
    settings: dict = Field(default_factory=dict)


@router.post("/harnesses/{hid}/whatsapp")
async def start_whatsapp(hid: str, body: StartWhatsApp, request: Request) -> dict:
    """An account in `connecting` with the stated use and the attestation (who, when, which wording). The harness's own
    WhatsApp account still waiting for its credentials is answered again to the one who may run it, its use and
    attestation taken anew; any other is the harness's one WhatsApp number (console.taken)."""
    member, org, p = await console.caller(request)
    use = _use(body.use_text)
    if body.attested is not True:
        raise HTTPException(status_code=400, detail="Confirm how this number will be used before you continue.")
    h = await console.harness(p, hid)
    had = await console.taken(hid, org, wg.CHANNEL)
    if had:
        if had["status"] == "connecting" and not had["external_account_id"] and console.manages(had, member):
            await _attest(had["id"], use, member)
            return {**console.summary(had, await core.binding_for(had["id"], "*")), "hook_url": hook_url(had["id"])}
        raise HTTPException(status_code=409, detail=f"This harness already has a WhatsApp number ({had['account_label'] or 'connecting'}). Disconnect it first to connect another.")
    console.public_base()  # refused before an account is made, not after
    console.secrets_ready()
    try:
        acct = await core.create_account(org_id=org, owner_member=member, channel=wg.CHANNEL, external_account_id="",
                                         harness_id=hid, account_label="", workspace=str(h.get("workspace") or ""),
                                         settings=body.settings)
    except core.TagError as e:
        raise console.refused(e) from e
    await _attest(acct["id"], use, member)
    log.info("tag: whatsapp connecting %s for harness %s", hooks.handle(acct["id"]), hid)
    return {**console.summary(acct, await core.binding_for(acct["id"], "*")), "hook_url": hook_url(acct["id"])}


async def _attest(aid: str, use: str, member: str) -> None:
    await core.set_account_extra(aid, use_text=use, attest_version=ATTEST_VERSION, attested_by=member,
                                 attested_at=core.ts(time.time()))


class WhatsAppCredentials(BaseModel):
    token: str = Field(min_length=20, max_length=1000)
    phone_number_id: str = Field(min_length=1, max_length=30)
    waba_id: str = Field(min_length=1, max_length=30)
    app_secret: str = Field(min_length=16, max_length=64)


async def _verify_token(acct: dict) -> str:
    """The account's verify token: kept across a second save, so a callback pasted by hand in Meta keeps working."""
    return await console.secret(acct, "wa-verify-token") or _secrets.token_urlsafe(32)


@router.post("/accounts/{aid}/whatsapp-credentials")
async def save_credentials(aid: str, body: WhatsAppCredentials, request: Request) -> dict:
    """In order: read the number, refuse one in use, store the secrets, subscribe the app, set the number's callback.
    Pasting new ones later rotates them, for the same number only."""
    acct, binding, _ = await console.account(aid, request)
    if acct["channel"] != wg.CHANNEL:
        raise HTTPException(status_code=404, detail="That connection doesn't exist.")
    token, pnid, waba = body.token.strip(), body.phone_number_id.strip(), body.waba_id.strip()
    app_secret = body.app_secret.strip().lower()
    if not wg.token_ok(token):
        raise HTTPException(status_code=400, detail="That doesn't look like a token. Copy the system user's token again.")
    if not _ID.fullmatch(pnid):
        raise HTTPException(status_code=400, detail="The phone number ID is a number. Copy it from your app's WhatsApp › API Setup page.")
    if not _ID.fullmatch(waba):
        raise HTTPException(status_code=400, detail="The WhatsApp Business account ID is a number. Copy it from your app's WhatsApp › API Setup page.")
    if not _APP_SECRET.fullmatch(app_secret):
        raise HTTPException(status_code=400, detail="That doesn't look like an App Secret. Copy it from your app's App settings › Basic page.")
    console.public_base()
    console.secrets_ready()
    # 1. the number, which proves the token, the ID and that the token's system user was given the account
    try:
        number = await wg.get_number(token, pnid)
    except wg.GraphError as e:
        raise refused(e) from e
    # 2. one connection per number
    if acct["external_account_id"] and acct["external_account_id"] != pnid:
        raise HTTPException(status_code=409, detail="This connection is for another number. Connect that number separately.")
    other = await core.find_account(wg.CHANNEL, pnid)      # this account may already hold it
    if other and other["id"] != aid:
        raise HTTPException(status_code=409, detail=IN_USE)
    # 3. the secrets, before the callback: Meta's handshake reads the verify token
    verify = await _verify_token(acct)
    await console.put_secret(acct, "wa-token", token)
    await console.put_secret(acct, "wa-app-secret", app_secret)
    await console.put_secret(acct, "wa-verify-token", verify)
    # 4. the app subscribed to the WhatsApp Business account, or real messages never arrive. Before the number is
    # recorded, so a refusal here leaves the credentials to paste again, not a callback to paste (credentials_saved)
    try:
        await wg.subscribe_app(token, waba)
    except wg.GraphError as e:
        raise refused(e) from e
    label = number.display_phone_number or pnid
    await core.set_account_identity(aid, pnid, label)
    await core.set_account_extra(aid, waba_id=waba, display_name=shown_name(number.verified_name))
    _forget(aid)                            # the new token is read at once, not after the cache's minute
    view = {**acct, "external_account_id": pnid, "account_label": label}
    # 5. the number's own callback; 6. live
    url = hook_url(aid)
    try:
        await wg.set_number_callback(token, pnid, url, verify)
    except wg.GraphError as e:
        if not _manual(e):
            raise refused(e) from e
        log.warning("tag: whatsapp callback for %s refused (%s %s); left for the owner to paste",
                    hooks.handle(aid), e.kind, e.code or "")
        return {**console.summary(view, binding), "verified_name": number.verified_name,
                "callback": {"url": url, "verify_token": verify}}
    if acct["status"] == "connecting":
        await core.set_account_status(aid, "active")
        view["status"] = "active"
    log.info("tag: whatsapp credentials saved for %s", hooks.handle(aid))
    return {**console.summary(view, binding), "verified_name": number.verified_name}


# ── WhatsApp's part of the shared routes ─────────────────────────────────────
async def _live(acct: dict) -> dict:
    """What Meta says about the number now; each part None when it could not be read. Every chat is a DM: there are
    no group messages to read."""
    out: dict = {"reads_all_group_messages": None, "number": None, "verified_name": None}
    token = await console.secret(acct, "wa-token")
    if not token or not acct["external_account_id"]:
        out["token_ok"] = None
        return out
    try:
        number = await wg.get_number(token, acct["external_account_id"])
    except wg.GraphError as e:
        out["token_ok"] = False if e.kind == wg.UNAUTHORIZED and not _permission(e) else None
        if out["token_ok"] is False and acct["status"] == "active":
            # as a refused send does (whatsapp_outbound): a dead token would otherwise show only as this line while the
            # connection read Connected. Error is where a new token is pasted.
            log.warning("tag: whatsapp token refused on a read of the number: %s", e.code or "")
            await core.set_account_status(acct["id"], "error")
            whatsapp_outbound.forget_token(acct["id"])
            acct["status"] = "error"            # this answer says so too (routes reads live first)
        return out
    out.update(token_ok=True, number=number.display_phone_number or None, verified_name=number.verified_name or None)
    # the name people see changes in Meta (after its review), not here: the read that shows it keeps it too
    name = shown_name(number.verified_name)
    try:
        if name and name != (await core.account_extra(acct["id"]))["display_name"]:
            await core.set_account_extra(acct["id"], display_name=name)
    except Exception as e:  # noqa: BLE001 — the page shows what Meta said; the name is kept on a later read
        log.info("tag: whatsapp display name not kept: %s", core.err(e))
    return out


def shown_name(verified_name: str | None) -> str:
    """The name people see on the number (Meta's display name), as the harness is told it is called: what Telegram's
    @username and Slack's app name are on theirs (turns.render). One line, at most NAME_MAX characters."""
    return " ".join(str(verified_name or "").split())[:NAME_MAX]


async def _detail(acct: dict, request: Request) -> dict:
    """The stated use, read-only (changing it means confirming again), and while connecting whether the credentials
    are in, with the callback to paste by hand if Meta wouldn't take it from us."""
    extra = await core.account_extra(acct["id"])
    out: dict = {"use_text": extra["use_text"], "attested_at": extra["attested_at"]}
    if extra["send_failed_at"]:
        # the last message to a person Meta refused, until one goes (whatsapp_outbound.reply_refused)
        out["send_failed"] = {"at": extra["send_failed_at"], "code": extra["send_failed_code"]}
    if acct["status"] == "connecting":
        saved = bool(acct["external_account_id"])
        out["credentials_saved"] = saved
        if saved:
            out["callback"] = {"url": hook_url(acct["id"]), "verify_token": await console.secret(acct, "wa-verify-token")}
    return out


async def _resume(acct: dict, request: Request) -> None:
    """The number's callback is set again, so one changed in Meta meanwhile is mended, as Telegram's Resume registers
    its webhook again. A token Meta refuses puts the connection in error, where the fields to paste a new one are, and
    it isn't resumed. Another refusal leaves the connection as it was."""
    token = await console.secret(acct, "wa-token")
    verify = await console.secret(acct, "wa-verify-token")
    if not acct["external_account_id"] or not token or not verify or not await console.secret(acct, "wa-app-secret"):
        raise HTTPException(status_code=409, detail="Finish connecting it first: paste the token, the IDs and the App Secret.")
    try:
        await wg.set_number_callback(token, acct["external_account_id"], hook_url(acct["id"]), verify)
    except wg.GraphError as e:
        if e.code != 190 and not (e.kind == wg.UNAUTHORIZED and not _permission(e)):
            if _manual(e):      # Meta never took the callback from us, so the owner pasted it in Meta: that one stands
                log.warning("tag: whatsapp resume of %s keeps the callback pasted by hand (%s %s)",
                            hooks.handle(acct["id"]), e.kind, e.code or "")
                return
            raise refused(e) from e
        log.warning("tag: whatsapp resume refused: %s %s", e.kind, e.code or "")
        await core.set_account_status(acct["id"], "error")
        whatsapp_outbound.forget_token(acct["id"])
        raise HTTPException(status_code=409, detail=REVOKED) from e


async def _disconnect(acct: dict) -> None:
    """The number's callback cleared, so its messages go back to the WhatsApp Business account's or the app's
    callback; then the secrets. The app's subscription stays: it may serve the owner's other numbers. If Meta can't be
    reached, the disconnect is refused, so the number isn't left pointing at us. A token Meta refuses can't clear
    anything: then only our side goes, and the log says the callback was left."""
    token = await console.secret(acct, "wa-token")
    if token and acct["external_account_id"]:
        try:
            await wg.clear_number_callback(token, acct["external_account_id"])
        except wg.GraphError as e:
            if e.kind != wg.UNAUTHORIZED:
                log.warning("tag: whatsapp callback not cleared on disconnect of %s: %s %s",
                            hooks.handle(acct["id"]), e.kind, e.code or "")
                raise HTTPException(status_code=503, detail="The number could not be disconnected just now. Try again in a moment.") from e
            log.warning("tag: whatsapp callback left on disconnect of %s: the token was refused", hooks.handle(acct["id"]))
    await console.delete_secrets(acct, SECRETS)


def _forget(aid: str) -> None:
    _forget_hook(aid)
    whatsapp_outbound.forget_token(aid)


async def _tell(acct: dict, external_id: str, text: str) -> None:
    """A message to one person (their user id), at their number when we have it (whatsapp_outbound.address_of). Best
    effort: outside their 24-hour window Meta refuses it."""
    token = await console.secret(acct, "wa-token")
    if token and acct["external_account_id"]:
        try:
            to = await whatsapp_outbound.address_of(acct["id"], external_id)
            await wg.send_text(token, acct["external_account_id"], to, text)
        except wg.GraphError as e:
            log.warning("tag: approval not told: %s %s", e.kind, e.code or "")
            if e.kind != wg.OUTSIDE_WINDOW:            # past their window is expected, not a refusal to show
                await whatsapp_outbound.reply_refused(acct["id"], e.code)


async def _person(acct: dict, who: str) -> tuple[str, str]:
    """A phone number in international format, kept as `tel:+<digits>` until that person writes."""
    return core.person_key(who, wg.CHANNEL), ""


console.CHANNELS[wg.CHANNEL] = console.ChannelConsole(
    live=_live, detail=_detail, resume=_resume, disconnect=_disconnect, forget=_forget, tell=_tell, person=_person)


# ── WhatsApp's hook (public) ─────────────────────────────────────────────────
# Handled within the request, as Slack's and Telegram's: what is done there is small and a turn runs detached. Meta
# resends a delivery that isn't answered 200 (for up to 7 days, with duplicates), which the create-only store makes
# harmless. One URL per account, set as the number's own callback; pasted by hand as the app's callback when Meta
# wouldn't take it from us, in which case the app's other numbers' changes arrive too and are dropped.
SECRET_TTL_S = 60
_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{1,100}")   # Meta's hub.challenge is digits; never echo anything else
_hook_secrets: dict[tuple[str, str], tuple[float, str]] = {}


async def _hook_secret(acct: dict, name: str) -> str:
    """The App Secret or the verify token, '' before the credentials; cached a minute, as Slack's signing secret."""
    hit = _hook_secrets.get((acct["id"], name))
    if hit and time.monotonic() - hit[0] < SECRET_TTL_S:
        return hit[1]
    value = await secret_store.get(acct["org_id"], core.secret_name(acct["id"], name))
    _hook_secrets[(acct["id"], name)] = (time.monotonic(), value)
    return value


def _forget_hook(aid: str) -> None:
    for key in [k for k in _hook_secrets if k[0] == aid]:
        del _hook_secrets[key]


async def _hook_account(aid: str) -> dict | None:
    acct = await core.get_account(aid) if core.is_account_id(aid) else None
    return acct if acct and acct["channel"] == wg.CHANNEL else None


def _loads(body: bytes):
    """The body as JSON, or None when it isn't JSON or nests past the parser's depth (as Slack's hook)."""
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        return None


def own_changes(payload: dict, pnid: str) -> tuple[dict, int]:
    """The delivery with only the changes for this number (`metadata.phone_number_id`), and how many were others'."""
    entries, others = [], 0
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        kept = []
        for change in entry.get("changes") or []:
            value = change.get("value") if isinstance(change, dict) else None
            meta = value.get("metadata") if isinstance(value, dict) else None
            if isinstance(meta, dict) and pnid and str(meta.get("phone_number_id") or "") == pnid:
                kept.append(change)
            else:
                others += 1
        if kept:
            entries.append({**entry, "changes": kept})
    return {**payload, "entry": entries}, others


@hooks_router.get("/hooks/whatsapp/{aid}", include_in_schema=False)
async def whatsapp_handshake(aid: str, request: Request):
    """Meta's check before it saves a callback: hub.mode `subscribe`, the account's verify token (constant-time), and
    a challenge that is a plain token, which is echoed. Anything else, an unknown account included, the one refusal
    (403), echoing nothing. The account's state doesn't matter, only its verify token: Resume sets the callback again
    while the account is paused or in error."""
    if not hooks.allow(aid):
        return hooks.too_many()
    acct = await _hook_account(aid)
    if not acct:
        return hooks.refused()
    q = request.query_params
    mode, given, challenge = q.get("hub.mode") or "", q.get("hub.verify_token") or "", q.get("hub.challenge") or ""
    try:
        want = await _hook_secret(acct, "wa-verify-token")
    except secret_store.SecretError as e:
        log.error("tag: whatsapp verify token unreadable: %s", core.err(e))
        return hooks.unavailable()
    if mode != "subscribe" or not want or not hmac.compare_digest(given.encode(), want.encode()) \
            or not _CHALLENGE.fullmatch(challenge):
        whatsapp_inbound.drop(acct["id"], "bad handshake")
        return hooks.refused()
    return PlainTextResponse(challenge)


@hooks_router.post("/hooks/whatsapp/{aid}", include_in_schema=False)
async def whatsapp_hook(aid: str, request: Request):
    """A delivery. The signature over the raw body is checked before the body is parsed: an unknown account, one
    before its credentials and a bad signature all get the one refusal (403; counted as a drop when the account is
    known); 503 when a secret can't be read (Meta resends). A signed delivery we don't act on (a paused connection,
    another number's changes) is answered 200, so Meta stops resending it."""
    if not hooks.allow(aid):
        return hooks.too_many()
    body = await hooks.body(request, wg.CHANNEL)
    if body is None:
        return hooks.too_large()
    acct = await _hook_account(aid)
    if not acct:
        return hooks.refused()
    try:
        secret = await _hook_secret(acct, "wa-app-secret")
    except secret_store.SecretError as e:
        log.error("tag: whatsapp app secret unreadable: %s", core.err(e))
        return hooks.unavailable()
    if not secret or not wg.verify_signature(secret, body, request.headers.get("x-hub-signature-256")):
        whatsapp_inbound.drop(acct["id"], "unsigned or bad signature")    # a wrong App Secret pasted on Save is seen
        return hooks.refused()
    if acct["status"] == "connecting":
        # the callback pasted by hand: the first signed delivery makes it live
        await core.set_account_status(acct["id"], "active")
        log.warning("tag: whatsapp %s is live (first signed delivery)", hooks.handle(acct["id"]))
        acct = {**acct, "status": "active"}
    payload = _loads(body)
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        whatsapp_inbound.drop(acct["id"], "not a WhatsApp delivery")
        return hooks.ok()
    payload, others = own_changes(payload, acct["external_account_id"])
    if others:
        whatsapp_inbound.drop(acct["id"], "another number")
    if not payload["entry"]:
        return hooks.ok()
    if acct["status"] != "active":                  # paused or in error: read nothing, and Meta resends nothing
        whatsapp_inbound.drop(acct["id"], "paused or in error")
        return hooks.ok()
    try:
        token = await whatsapp_outbound.token_of(acct)
    except secret_store.SecretError as e:
        log.error("tag: whatsapp token unreadable: %s", core.err(e))
        return hooks.unavailable()
    try:
        await whatsapp_inbound.handle(acct, token, payload)
    except Exception as e:  # noqa: BLE001 — Meta resends on an error; what was done is create-only or claimed
        log.error("tag: whatsapp delivery for %s not handled: %s", hooks.handle(aid), core.err(e))
        return JSONResponse({"ok": False}, status_code=500)
    return hooks.ok()
