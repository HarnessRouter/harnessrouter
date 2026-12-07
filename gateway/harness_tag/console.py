"""Harness Tag's console API, the part every channel shares: who may, the views, the secrets, the public address, and
the registry of channels.

routes.py holds the routes every channel has (list, detail, settings, pause, resume, disconnect, pairing, peers);
each channel's own module (telegram_console.py, slack_console.py, whatsapp_console.py) holds its connect routes and
its hooks, and registers a ChannelConsole here for the parts of the shared routes that touch its platform, as
turns.PORTS does for a turn. Channel modules import this one, never each other or the routes.

Who may: a person who reaches the harness (its organization, and its workspace for a caller held to one) sees its
connections and may connect a chat app the harness has none of yet; one connection per chat app per harness. Changing
a connection (settings, people, groups, pairing, pause, resume, disconnect, a Slack app's or a WhatsApp number's
credentials) is for the person who connected it. A connection rests on its maker's own accounts outside (their bot in
@BotFather, their Slack app, their Meta app), so the others see it, who it lets in and how it is set, and leave the
running of it to its maker. This is ownership, not a security boundary: whoever may change the harness changes what
the bot does.

Only a person signed in through the console manages chat connections: an API key, or a credential a harness holds,
is refused (a connection outlives either).
"""
from __future__ import annotations

import logging
import urllib.parse
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import HTTPException, Request

from harness_tag import core, secret_store

log = logging.getLogger("harness.tag")


@dataclass
class ChannelConsole:
    """What a channel does for the shared routes. Each takes the account (core.get_account's view)."""
    live: Callable[[dict], Awaitable[dict]]                 # the detail's `live`: what the platform says now
    detail: Callable[[dict, Request], Awaitable[dict]]      # anything else the detail carries for this channel
    resume: Callable[[dict, Request], Awaitable[None]]      # before the account is active again; may refuse (409)
    disconnect: Callable[[dict], Awaitable[None]]           # the platform's side and the secrets; may refuse (503)
    forget: Callable[[str], None]                           # caches, once the account is deleted
    tell: Callable[[dict, str, str], Awaitable[None]]       # a message to one person (best effort)
    person: Callable[[dict, str], Awaitable[tuple[str, str]]]   # what was typed → (person key, title)


CHANNELS: dict[str, ChannelConsole] = {}

# bound by routes.install: the gateway's own principal resolver, its rule for which harnesses a caller reaches,
# and its public address (HARNESS_PUBLIC_BASE_URL)
_principal: Callable[[Request], Awaitable[dict]] | None = None
_harness_in_reach: Callable[[dict, str], Awaitable[dict]] | None = None
_public_base: Callable[[], str] = lambda: ""            # noqa: E731
# A public address must be https: platforms deliver to https only, and a hook carries a signed request whose
# secret lives here. http://localhost is let through only for tests, which set this; nothing in a deployment can.
ALLOW_LOCAL_HTTP = False


def channel_of(acct: dict) -> ChannelConsole:
    ch = CHANNELS.get(acct["channel"])
    if ch is None:
        raise HTTPException(status_code=404, detail="That connection doesn't exist.")
    return ch


# ── who may ──────────────────────────────────────────────────────────────────
SIGN_IN = "Sign in as yourself to connect a chat app."
MANAGE_ONLY = "Only the person who connected it can change this connection."


async def signed_in(request: Request) -> None:
    """Every console route's dependency: the caller is resolved (and refused) before the request's body is even read,
    so a request with no credential gets its 401 and nothing else. Only the hooks are mounted without it."""
    request.state.tag_caller = await _resolve(request)


async def caller(request: Request) -> tuple[str, str, dict]:
    """(member, org, principal) of a person signed in through the console, in their organization. No credential is a
    401, as on every route of this gateway; an API key or a harness's own credential is a 403."""
    got = getattr(request.state, "tag_caller", None)
    return got if got is not None else await _resolve(request)


async def _resolve(request: Request) -> tuple[str, str, dict]:
    if _principal is None:
        raise HTTPException(status_code=503, detail="Chat connections aren't available here.")
    p = await _principal(request)
    if p.get("via") == "api_key" or p.get("calibration"):
        raise HTTPException(status_code=403, detail=SIGN_IN)
    org = str(p.get("org") or "")
    if not org:
        raise HTTPException(status_code=400, detail="Choose an organization first.")
    member = str(p.get("member") or "")
    if not member:
        raise HTTPException(status_code=403, detail=SIGN_IN)
    return member, org, p


async def harness(p: dict, hid: str) -> dict:
    """The harness, as the gateway reads it for this caller: its organization's, not deleted, in reach. Anything else is
    the same 404 an unknown id gets."""
    try:
        h = await _harness_in_reach(p, hid) if _harness_in_reach else None
    except HTTPException as e:
        if e.status_code == 404:
            raise HTTPException(status_code=404, detail="That harness doesn't exist.") from None
        raise
    if not h:
        raise HTTPException(status_code=404, detail="That harness doesn't exist.")
    return {**h, "id": hid}


def manages(acct: dict, member: str) -> bool:
    """Whether the caller may change it: theirs."""
    return bool(member) and acct["owner_member"] == member


async def taken(hid: str, org: str, channel: str) -> dict | None:
    """The harness's connection to this chat app, if it has one: a harness has one per chat app."""
    for acct in await core.accounts_for_harness(hid):
        if acct["org_id"] == org and acct["channel"] == channel:
            b = await core.binding_for(acct["id"], "*")
            if b and b["harness_id"] == hid:
                return acct
    return None


async def _bound(aid: str, org: str) -> tuple[dict, dict]:
    acct = await core.get_account(aid) if core.is_account_id(aid) else None
    if not acct or acct["org_id"] != org:
        raise HTTPException(status_code=404, detail="That connection doesn't exist.")
    binding = await core.binding_for(aid, "*")
    if not binding:
        raise HTTPException(status_code=404, detail="That connection doesn't exist.")
    return acct, binding


async def viewed(aid: str, request: Request) -> tuple[dict, dict, bool]:
    """(account, its '*' binding, whether the caller manages it) once the caller may see it."""
    member, org, p = await caller(request)
    acct, binding = await _bound(aid, org)
    await harness(p, binding["harness_id"])
    return acct, binding, manages(acct, member)


async def account(aid: str, request: Request) -> tuple[dict, dict, str]:
    """(account, its '*' binding, the caller) once the caller may manage it."""
    member, org, p = await caller(request)
    acct, binding = await _bound(aid, org)
    await harness(p, binding["harness_id"])
    if not manages(acct, member):
        raise HTTPException(status_code=403, detail=MANAGE_ONLY)
    return acct, binding, member


def refused(e: core.TagError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


# ── secrets ──────────────────────────────────────────────────────────────────
def secrets_down(e: Exception) -> HTTPException:
    log.error("tag: secret store unavailable: %s", core.err(e))
    return HTTPException(status_code=503, detail="Your connection settings could not be read just now. Try again in a moment.")


async def secret(acct: dict, name: str) -> str:
    """One of the account's secrets ('bot-token', 'webhook-secret', 'signing-secret', …), '' when there is none."""
    try:
        return await secret_store.get(acct["org_id"], core.secret_name(acct["id"], name))
    except secret_store.SecretError as e:
        raise secrets_down(e) from e


def secrets_ready() -> None:
    """A credential is only kept where it is encrypted at rest: on a server that can't encrypt, a connect is refused
    (501, saying what to set) before Telegram, Slack or Meta is asked and before anything is made."""
    if not secret_store.encrypts():
        raise HTTPException(status_code=501, detail=secret_store.NOT_ENCRYPTED)


async def put_secret(acct: dict, name: str, value: str) -> None:
    """Keep one of the account's secrets, encrypted at rest; a server that cannot encrypt refuses (501)."""
    try:
        await secret_store.put(acct["org_id"], core.secret_name(acct["id"], name), value)
    except secret_store.SecretError as e:
        raise secrets_down(e) from e


async def delete_secrets(acct: dict, names: tuple[str, ...]) -> None:
    """Deleted before the account. A delete that fails keeps the account, so the person's next Disconnect deletes them;
    nothing stored outlives its account."""
    try:
        for name in names:
            await secret_store.delete(acct["org_id"], core.secret_name(acct["id"], name))
    except secret_store.SecretError as e:
        log.warning("tag: secrets not deleted on disconnect of %s: %s", acct["id"], core.err(e))
        raise HTTPException(status_code=503, detail="The bot could not be disconnected just now. Try again in a moment.") from None


# ── the public address ───────────────────────────────────────────────────────
NO_ADDRESS = ("Connecting a chat app needs this server's public address. Set HARNESS_PUBLIC_BASE_URL to the https "
              "address the chat app can reach this server on (behind the console: https://<your host>/api/harness), "
              "then restart.")
NOT_HTTPS = ("HARNESS_PUBLIC_BASE_URL must be an https address for chat apps: Telegram, Slack and WhatsApp deliver to "
             "https only. Set it to the https address this server is reached on, then restart.")


def _local_http(u: urllib.parse.SplitResult) -> bool:
    return ALLOW_LOCAL_HTTP and u.scheme == "http" and (u.hostname or "") in ("localhost", "127.0.0.1")


def public_base() -> str:
    """Where a platform reaches our hooks: HARNESS_PUBLIC_BASE_URL, never the request's Host, which the caller
    chooses: a manifest or a webhook must only ever name this server's own address. Unset or not https, connecting
    a chat app is refused (409), saying what to set."""
    base = str(_public_base() or "").strip().rstrip("/")
    if not base:
        raise HTTPException(status_code=409, detail=NO_ADDRESS)
    u = urllib.parse.urlsplit(base)
    if not ((u.scheme == "https" or _local_http(u)) and u.hostname and not u.username and not u.password
            and not u.query and not u.fragment):
        raise HTTPException(status_code=409, detail=NOT_HTTPS)
    return base


def hook_url(channel_path: str, aid: str) -> str:
    """A hook's public URL: `{HARNESS_PUBLIC_BASE_URL}/v1/tag/hooks/<channel_path>/<account id>`."""
    return f"{public_base()}/v1/tag/hooks/{channel_path}/{aid}"


# ── views ────────────────────────────────────────────────────────────────────
def summary(acct: dict, binding: dict, can_manage: bool = True) -> dict:
    """A connection as the console lists it. can_manage: whether the caller may change it (True for what a write
    answers, its writer being one who may)."""
    return {"id": acct["id"], "channel": acct["channel"], "bot_username": acct["account_label"],
            "status": acct["status"], "owner_member": acct["owner_member"],
            "harness_id": binding["harness_id"], "settings": acct["settings"], "created_at": acct["created_at"],
            "can_manage": can_manage}


async def described(acct: dict, binding: dict, can_manage: bool) -> dict:
    """The summary with who connected it, so one who only sees it knows whom to ask. A member here is known by their
    address, which is what is shown."""
    return {**summary(acct, binding, can_manage), "owner_name": acct["owner_member"]}
