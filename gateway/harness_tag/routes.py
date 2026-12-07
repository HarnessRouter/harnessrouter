"""Harness Tag's console API: connect a harness to a chat app and run that connection.

Called by the console through its /api/harness proxy, as a person signed in there (console.caller). Everything here
acts in the caller's organization.

The routes every channel has are here; each channel's connect routes and public hooks are in its own module
(telegram_console.py, slack_console.py, whatsapp_console.py), included below, and the parts of these routes that touch
a platform go through the channel's ChannelConsole (console.py).

  GET    /v1/tag/harnesses/{hid}/accounts            the harness's connections
  GET    /v1/tag/accounts/{aid}                      one connection: live state, who waits, who is allowed
  PATCH  /v1/tag/accounts/{aid}                      its settings
  POST   /v1/tag/accounts/{aid}/pause | /resume
  DELETE /v1/tag/accounts/{aid}                      disconnect: the platform's side, its secrets and its records
  POST   /v1/tag/accounts/{aid}/pairing              approve a DM pairing code
  POST   /v1/tag/accounts/{aid}/peers                allow or block a person (also ahead: by Telegram ID or @username,
                                                     by Slack member ID or email, by WhatsApp phone number) or a group

A bot's secrets go to the encrypted secret store and never come back out of this API. The people in a chat are the
harness's end users, not members of the organization: every turn runs as the harness, and no one is linked to a
member.

install() mounts all of it on the gateway, binds what Harness Tag takes from it (the principal resolver, the harness
reach rule, the secret store, the public address, the internal key and the gateway itself for turns) and starts the
background sweeps.
"""
from __future__ import annotations

import asyncio
import logging

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from harness_tag import console, core, secret_store, slack_console, telegram_console, turns, whatsapp_console

router = APIRouter(prefix="/v1/tag", tags=["harness-tag"])
# the console routes: each resolves its caller first (console.signed_in), before its body is read
shared = APIRouter(dependencies=[Depends(console.signed_in)])
log = logging.getLogger("harness.tag")


# ── routes ───────────────────────────────────────────────────────────────────
@shared.get("/harnesses/{hid}/accounts")
async def list_accounts(hid: str, request: Request) -> dict:
    member, org, p = await console.caller(request)
    await console.harness(p, hid)
    out = []
    for acct in await core.accounts_for_harness(hid):
        if acct["org_id"] != org:
            continue
        b = await core.binding_for(acct["id"], "*")
        if b and b["harness_id"] == hid:
            out.append(await console.described(acct, b, console.manages(acct, member)))
    return {"accounts": out}


@shared.get("/accounts/{aid}")
async def get_account(aid: str, request: Request) -> dict:
    """One who only sees it gets all of it but the channel's own part (a Slack app's manifest while connecting): who it
    lets in, who waits and how it is set, never a secret."""
    acct, binding, can_manage = await console.viewed(aid, request)
    ch = console.channel_of(acct)
    peers = await core.list_peers(aid)
    live = await ch.live(acct)          # first: a read of the platform can find the token dead and put it in error
    return {**await console.described(acct, binding, can_manage),
            "live": live,
            **(await ch.detail(acct, request) if can_manage else {}),
            "pairing": [_peer_out(p) for p in peers if p["kind"] == "user" and p["state"] == "pending"],
            "people": [_peer_out(p) for p in peers if p["kind"] == "user" and p["state"] != "pending"],
            "groups": [_peer_out(p) for p in peers if p["kind"] == "group"],
            "message_keep_days": core.MESSAGE_KEEP_DAYS,       # how long a chat's messages are kept, for the console
            # whether a tool that waits for a person's approval waits here; this server runs every tool a harness
            # calls without asking, so there is nothing to say
            "approvals_wait": None}


def _peer_out(p: dict) -> dict:
    """A person's external_id is their platform ID, or '@username' (Telegram) or 'tel:+<digits>' (WhatsApp) while
    someone added ahead by it hasn't written yet (`waiting_first_message`)."""
    return {"kind": p["kind"], "external_id": p["external_id"], "title": p["title"], "state": p["state"],
            "username": p["username"], "expires_at": p["expires_at"], "decided_at": p["decided_at"],
            "left": p["blocked_reason"] == "left", "phone": p["phone"],
            "waiting_first_message": p["kind"] == "user" and p["external_id"].startswith(("@", "tel:"))}


@shared.patch("/accounts/{aid}")
async def patch_account(aid: str, patch: dict, request: Request) -> dict:
    acct, binding, _ = await console.account(aid, request)
    try:
        settings = await core.update_settings(aid, patch)
    except core.TagError as e:
        raise console.refused(e) from e
    return console.summary({**acct, "settings": settings}, binding)


async def _stop_work(acct: dict) -> None:
    """Paused, then its running turns cancelled: the hook ignores a bot that isn't active, so nothing new starts, and
    what was running stops spending (each ends as a Stop does)."""
    await core.set_account_status(acct["id"], "paused")
    for task in await core.running_tasks(acct["id"]):
        await turns.cancel(acct, task)


@shared.post("/accounts/{aid}/pause")
async def pause(aid: str, request: Request) -> dict:
    acct, binding, _ = await console.account(aid, request)
    await _stop_work(acct)
    return console.summary({**acct, "status": "paused"}, binding)


@shared.post("/accounts/{aid}/resume")
async def resume(aid: str, request: Request) -> dict:
    """Back to active, once the channel has done what it needs (Telegram registers its webhook again)."""
    acct, binding, _ = await console.account(aid, request)
    await console.channel_of(acct).resume(acct, request)
    await core.set_account_status(aid, "active")
    return console.summary({**acct, "status": "active"}, binding)


@shared.delete("/accounts/{aid}")
async def disconnect(aid: str, request: Request) -> dict:
    acct, _, _ = await console.account(aid, request)
    ch = console.channel_of(acct)
    # Paused first, so a disconnect that stops half way (503) leaves a bot that does nothing, not one that still
    # answers; the person's next Disconnect finishes it.
    await _stop_work(acct)
    await ch.disconnect(acct)
    await core.delete_account(aid)
    ch.forget(aid)
    return {"ok": True}


class Pairing(BaseModel):
    code: str = Field(min_length=4, max_length=16)


@shared.post("/accounts/{aid}/pairing")
async def approve_pairing(aid: str, body: Pairing, request: Request) -> dict:
    acct, _, member = await console.account(aid, request)
    try:
        peer = await core.approve_pairing(aid, body.code, member)
    except core.TagError as e:
        raise console.refused(e) from e
    await console.channel_of(acct).tell(acct, peer["external_id"], APPROVED)
    return _peer_out(peer)


APPROVED = "You're approved. Send me a message and I'll get to work."


class PeerDecision(BaseModel):
    kind: str
    external_id: str = Field(min_length=1, max_length=254)
    state: str
    title: str = ""


@shared.post("/accounts/{aid}/peers")
async def decide_peer(aid: str, body: PeerDecision, request: Request) -> dict:
    """Allow or block a person or a group. A person can be added ahead: on Telegram by ID or by an @username, kept until
    their first direct message pins it to their ID (core.person_key, core._settle_username); on Slack by member ID or by
    email, resolved to their ID at once; on WhatsApp by phone number, kept until they write."""
    acct, _, member = await console.account(aid, request)
    external_id, title = body.external_id, body.title
    try:
        if body.kind == "user":
            external_id, found = await console.channel_of(acct).person(acct, body.external_id)
            title = title or found
        return _peer_out(await core.decide_peer(aid, body.kind, external_id, body.state, member,
                                                title=title, channel=acct["channel"]))
    except core.TagError as e:
        raise console.refused(e) from e


router.include_router(shared)
for _channel in (telegram_console, slack_console, whatsapp_console):
    router.include_router(_channel.router)          # its connect routes, signed in
    router.include_router(_channel.hooks_router)    # its public hook: the only routes with no credential


# ── background: the sweeps and the reap ──────────────────────────────────────
SWEEP_EVERY_S = 3600          # messages past MESSAGE_KEEP_DAYS, and results held past HOLD_DAYS
REAP_EVERY_S = 300            # turns cut off mid-way (core.STALE_TURN_S without a beat)
_loops: set[asyncio.Task] = set()


async def _every(seconds: float, name: str, job) -> None:
    while True:
        await asyncio.sleep(seconds)
        try:
            n = await job()
            if n:
                log.info("tag: %s: %d", name, n)
        except Exception as e:  # noqa: BLE001 — the next pass tries again
            log.warning("tag: %s failed: %s", name, core.err(e))


async def _sweep() -> int:
    return await core.sweep_messages() + await core.sweep_held()


def start_background() -> None:
    for seconds, name, job in ((SWEEP_EVERY_S, "sweep", _sweep), (REAP_EVERY_S, "reap", turns.reap_stale)):
        t = asyncio.get_running_loop().create_task(_every(seconds, name, job))
        _loops.add(t)
        t.add_done_callback(_loops.discard)


def stop_background() -> None:
    for t in list(_loops):
        t.cancel()


def install(app, *, principal, harness_in_reach, secret_get, secret_put, secret_delete, secret_space,
            secrets_encrypted, public_base, internal_key) -> None:
    """Mount the routes on the gateway and bind what Harness Tag takes from it.

    principal(request) -> dict          the gateway's own caller resolution (console or key)
    harness_in_reach(p, hid) -> dict    the harness record for this caller, or the 404 an unknown id gets
    secret_get/put/delete               the encrypted secret store (a put refuses where nothing is encrypted)
    secret_space(org) -> str            the organization's own space in that store
    secrets_encrypted() -> bool         whether that store encrypts what it keeps (a connect is refused if not)
    public_base() -> str                HARNESS_PUBLIC_BASE_URL, read when it is used
    internal_key() -> str               HARNESS_INTERNAL_KEY, which a turn presents to the gateway in process
    """
    console._principal, console._harness_in_reach, console._public_base = principal, harness_in_reach, public_base
    secret_store.bind(get=secret_get, put=secret_put, delete=secret_delete, space=secret_space,
                      encrypts=secrets_encrypted)
    turns._transport = httpx.ASGITransport(app=app)
    turns._internal_key = internal_key
    app.include_router(router)
    app.add_event_handler("startup", start_background)
    app.add_event_handler("shutdown", stop_background)
