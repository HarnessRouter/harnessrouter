"""Harness Tag's console API for Telegram: connect a bot, its public hook, and Telegram's part of the shared routes
(registered in console.CHANNELS).

  POST   /v1/tag/harnesses/{hid}/telegram            connect a Telegram bot (its token)
  POST   /v1/tag/hooks/telegram/{aid}                Telegram's updates; the secret header is the only proof (public)

The bot token goes to the encrypted secret store and never comes back out of this API.
"""
from __future__ import annotations

import json
import logging
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from harness_tag import console, core, hooks, secret_store, telegram_inbound, telegram_outbound
from harness_tag import telegram_bot_api as tg

router = APIRouter(tags=["harness-tag"], dependencies=[Depends(console.signed_in)])   # under routes.py's /v1/tag
hooks_router = APIRouter(tags=["harness-tag"])    # the public hook: no credential, the platform's signature only
log = logging.getLogger("harness.tag")

COMMANDS = [("new", "Start a fresh conversation"), ("stop", "Stop the current work"),
            ("reset", "End the open work in this chat")]
SECRETS = ("bot-token", "webhook-secret")


def hook_url(aid: str) -> str:
    """Where Telegram delivers this bot's updates."""
    return console.hook_url("telegram", aid)


def _refused(e: tg.SendError) -> HTTPException:
    """What Telegram said, in the person's terms; its own words go to the log only."""
    log.warning("tag: telegram %s refused: %s", e.method, e.kind)
    if e.kind == tg.UNAUTHORIZED:
        return HTTPException(status_code=400, detail="Telegram didn't accept this token. Copy it again from @BotFather.")
    if e.kind == tg.RATE_LIMITED:
        return HTTPException(status_code=429, detail="Telegram asked us to slow down. Try again in a minute.")
    return HTTPException(status_code=502, detail="Telegram didn't answer just now. Try again in a moment.")


class ConnectTelegram(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    settings: dict = Field(default_factory=dict)


@router.post("/harnesses/{hid}/telegram")
async def connect_telegram(hid: str, body: ConnectTelegram, request: Request) -> dict:
    member, org, p = await console.caller(request)
    h = await console.harness(p, hid)
    had = await console.taken(hid, org, tg.CHANNEL)
    if had:
        raise HTTPException(status_code=409, detail=f"{had['account_label'] or 'A bot'} is already this harness's Telegram bot. Disconnect it first to connect another.")
    token = body.token.strip()
    if not tg.token_bot_id(token):
        raise HTTPException(status_code=400, detail="That doesn't look like a bot token. Copy it from @BotFather: it looks like 123456789:AA…")
    console.public_base()  # refused before Telegram is asked or an account is made, not after
    console.secrets_ready()
    try:
        me = await tg.get_me(token)
    except tg.SendError as e:
        raise _refused(e) from e
    bot_id, username = str(me.get("id") or ""), str(me.get("username") or "")
    if not bot_id or not me.get("is_bot", True):
        raise HTTPException(status_code=400, detail="Telegram didn't accept this token. Copy it again from @BotFather.")
    if await core.find_account(tg.CHANNEL, bot_id):
        raise HTTPException(status_code=409, detail=f"@{username} is already connected. Disconnect it there first, or create another bot with @BotFather.")

    try:
        acct = await core.create_account(
            org_id=org, owner_member=member, channel=tg.CHANNEL, external_account_id=bot_id, harness_id=hid,
            account_label=f"@{username}", workspace=str(h.get("workspace") or ""),
            settings=body.settings)
    except core.TagError as e:
        raise console.refused(e) from e

    secret = tg.new_webhook_secret()
    try:
        await console.put_secret(acct, "bot-token", token)
        await console.put_secret(acct, "webhook-secret", secret)
    except HTTPException:
        await core.set_account_status(acct["id"], "error")
        raise
    try:
        await tg.set_webhook(token, hook_url(acct["id"]), secret)
        await tg.set_my_commands(token, COMMANDS)
    except tg.SendError as e:
        await core.set_account_status(acct["id"], "error")
        raise _refused(e) from e
    await core.set_account_status(acct["id"], "active")
    log.info("tag: connected %s for harness %s", hooks.handle(acct["id"]), hid)
    b = await core.binding_for(acct["id"], "*")
    return console.summary({**acct, "status": "active"}, b)


# ── Telegram's part of the shared routes ─────────────────────────────────────
async def _live(acct: dict) -> dict:
    """What Telegram says about the bot now; each part None when it could not be read."""
    token = await console.secret(acct, "bot-token")
    out: dict = {"reads_all_group_messages": None, "delivery": None, "waiting_updates": None}
    if not token:
        return out
    try:
        me = await tg.get_me(token)
        out["reads_all_group_messages"] = bool(me.get("can_read_all_group_messages"))
    except tg.SendError as e:
        out["token_ok"] = e.kind != tg.UNAUTHORIZED
        return out
    out["token_ok"] = True
    try:
        info = await tg.get_webhook_info(token)
        out["waiting_updates"] = int(info.get("pending_update_count") or 0)
        out["delivery"] = "failing" if info.get("last_error_date") and out["waiting_updates"] else "ok"
    except tg.SendError:
        pass
    return out


async def _detail(acct: dict, request: Request) -> dict:
    return {}


async def _resume(acct: dict, request: Request) -> None:
    """The webhook is registered again, so a bot whose webhook had failed is mended too."""
    token = await console.secret(acct, "bot-token")
    secret = await console.secret(acct, "webhook-secret")
    if not token or not secret:
        raise HTTPException(status_code=409, detail="This connection lost its bot token. Disconnect it and connect the bot again.")
    try:
        await tg.set_webhook(token, hook_url(acct["id"]), secret, drop_pending=False)
    except tg.SendError as e:
        raise _refused(e) from e


async def _disconnect(acct: dict) -> None:
    token = await console.secret(acct, "bot-token")
    if token:
        try:
            await tg.delete_webhook(token)
        except tg.SendError as e:
            # Telegram unreachable or busy: the token is kept, since it is the only way to remove the webhook later.
            # Refused for good (a revoked token): there is no webhook left to remove.
            if e.kind in (tg.RETRIABLE, tg.RATE_LIMITED):
                log.warning("tag: deleteWebhook on disconnect of %s: %s", hooks.handle(acct["id"]), e.kind)
                raise HTTPException(status_code=503, detail="The bot could not be disconnected just now. Try again in a moment.") from None
            log.warning("tag: deleteWebhook on disconnect: %s", e.kind)
    await console.delete_secrets(acct, SECRETS)


def _forget(aid: str) -> None:
    telegram_outbound.forget_token(aid)
    _secrets.pop(aid, None)


async def _tell(acct: dict, external_id: str, text: str) -> None:
    token = await console.secret(acct, "bot-token")
    if token:
        try:
            await tg.send_message(token, external_id, text, html_mode=False)
        except tg.SendError as e:
            log.warning("tag: approval not told: %s", e.kind)


async def _person(acct: dict, who: str) -> tuple[str, str]:
    """A Telegram user ID, or an @username kept until that person's first direct message (core.person_key)."""
    return core.person_key(who), ""


console.CHANNELS[tg.CHANNEL] = console.ChannelConsole(
    live=_live, detail=_detail, resume=_resume, disconnect=_disconnect, forget=_forget, tell=_tell, person=_person)


# ── Telegram's webhook (public) ──────────────────────────────────────────────
SECRET_TTL_S = 60
_secrets: dict[str, tuple[float, str]] = {}


async def _hook_secret(acct: dict) -> str:
    hit = _secrets.get(acct["id"])
    if hit and time.monotonic() - hit[0] < SECRET_TTL_S:
        return hit[1]
    secret = await secret_store.get(acct["org_id"], core.secret_name(acct["id"], "webhook-secret"))
    _secrets[acct["id"]] = (time.monotonic(), secret)
    return secret


@hooks_router.post("/hooks/telegram/{aid}", include_in_schema=False)
async def telegram_hook(aid: str, request: Request):
    """Acknowledge fast: handling stores and claims, and a turn runs detached. The secret header is checked against
    the account's own before the body is parsed (hooks.py: an unknown account, no secret and a wrong one all answer
    403 alike); a 200 for anything we choose not to read, so Telegram does not redeliver it; 503 when the secret can't
    be read (Telegram retries that one)."""
    if not hooks.allow(aid):
        return hooks.too_many()
    raw = await hooks.body(request, tg.CHANNEL)
    if raw is None:
        return hooks.too_large()
    acct = await core.get_account(aid) if core.is_account_id(aid) else None
    if not acct or acct["channel"] != tg.CHANNEL:
        return hooks.refused()
    try:
        secret = await _hook_secret(acct)
    except secret_store.SecretError as e:
        log.error("tag: hook secret unreadable: %s", core.err(e))
        return hooks.unavailable()
    if not tg.verify_secret(secret, request.headers.get("x-telegram-bot-api-secret-token")):
        return hooks.refused()
    if acct["status"] != "active":
        return hooks.ok()                   # paused or in error: read nothing, and Telegram resends nothing
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        return hooks.ok()
    u = tg.parse_update(payload, acct["external_account_id"], acct["account_label"])
    if u is None or u.kind == tg.OTHER:
        return hooks.ok()
    try:
        token = await telegram_outbound.token_of(acct)
    except secret_store.SecretError as e:
        log.error("tag: bot token unreadable: %s", core.err(e))
        return hooks.unavailable()
    try:
        await telegram_inbound.handle(acct, token, u)
    except Exception as e:  # noqa: BLE001 — Telegram redelivers on an error; what was done is create-only or claimed
        log.error("tag: update %s for %s not handled: %s", u.update_id, hooks.handle(aid), core.err(e))
        return JSONResponse({"ok": False}, status_code=500)
    return hooks.ok()
