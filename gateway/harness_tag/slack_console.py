"""Harness Tag's console API for Slack: the owner's own app, made from our manifest, and Slack's part of the shared
routes (registered in console.CHANNELS).

  POST   /v1/tag/harnesses/{hid}/slack               start: an account in `connecting` and the manifest to paste
  POST   /v1/tag/accounts/{aid}/slack-credentials    the app's bot token and signing secret

And two public routes; the signature (the app's signing secret) is the only proof:

  POST   /v1/tag/hooks/slack/{aid}/events            the Events API, and the url_verification challenge
  POST   /v1/tag/hooks/slack/{aid}/interactivity     button presses (Stop)

Slack doesn't check the Request URL when an app is made from a manifest: the owner pastes the bot token and signing
secret here first, then clicks Retry next to the Request URL in the app's Event Subscriptions, which sends the
url_verification challenge signed with the app's signing secret. The account stays `connecting` until the first
request signed with its secret reaches a hook: that challenge, or any event. The secrets go to the encrypted secret
store and never come back out.
"""
from __future__ import annotations

import json
import logging
import re
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from harness_tag import console, core, hooks, secret_store, slack_inbound, slack_outbound
from harness_tag import slack_web_api as sl

router = APIRouter(tags=["harness-tag"], dependencies=[Depends(console.signed_in)])   # under routes.py's /v1/tag
hooks_router = APIRouter(tags=["harness-tag"])    # the public hook: no credential, the platform's signature only
log = logging.getLogger("harness.tag")

SECRETS = ("bot-token", "signing-secret")
_SIGNING_SECRET = re.compile(r"[0-9a-f]{20,64}")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{1,100}")   # what Slack's url_verification challenge is made of


def events_url(aid: str) -> str:
    return console.hook_url("slack", aid) + "/events"


def interactivity_url(aid: str) -> str:
    return console.hook_url("slack", aid) + "/interactivity"


def identity(team_id: str, bot_user_id: str) -> str:
    """An account's external_account_id: the workspace and the bot user."""
    return f"{team_id}:{bot_user_id}"


def bot_user_of(acct: dict) -> str:
    """The bot's user id, for mentions and its own messages; '' before the credentials."""
    return acct["external_account_id"].partition(":")[2]


def _refused(e: sl.SendError) -> HTTPException:
    """What Slack said, in the person's terms; its own words go to the log only."""
    log.warning("tag: slack %s refused: %s", e.method, e.kind)
    if e.kind == sl.UNAUTHORIZED:
        return HTTPException(status_code=400, detail="Slack didn't accept this bot token. Copy it again from your app's OAuth & Permissions page.")
    if e.kind == sl.RATE_LIMITED:
        return HTTPException(status_code=429, detail="Slack asked us to slow down. Try again in a minute.")
    return HTTPException(status_code=502, detail="Slack didn't answer just now. Try again in a moment.")


def _manifest(h: dict, aid: str) -> dict:
    name = str(h.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Give your harness a name first: the Slack app takes it.")
    return sl.manifest(name, events_url(aid), interactivity_url(aid))


class StartSlack(BaseModel):
    settings: dict = Field(default_factory=dict)


@router.post("/harnesses/{hid}/slack")
async def start_slack(hid: str, request: Request, body: StartSlack | None = None) -> dict:
    """An account in `connecting` with the manifest to create the app from. The harness's own Slack account still
    waiting for its credentials is answered again to the one who may run it rather than a second one made, so Add to
    Slack twice leaves one; any other is the harness's one Slack app (console.taken)."""
    member, org, p = await console.caller(request)
    h = await console.harness(p, hid)
    had = await console.taken(hid, org, sl.CHANNEL)
    if had:
        if had["status"] == "connecting" and not had["external_account_id"] and console.manages(had, member):
            b = await core.binding_for(had["id"], "*")
            return {**console.summary(had, b), "manifest": _manifest(h, had["id"])}
        raise HTTPException(status_code=409, detail=f"This harness already has a Slack app ({had['account_label'] or 'connecting'}). Disconnect it first to connect another.")
    manifest_name = str(h.get("name") or "").strip()
    if not manifest_name:
        raise HTTPException(status_code=400, detail="Give your harness a name first: the Slack app takes it.")
    console.public_base()  # refused before an account is made, not after
    console.secrets_ready()
    try:
        acct = await core.create_account(org_id=org, owner_member=member, channel=sl.CHANNEL, external_account_id="",
                                         harness_id=hid, account_label=manifest_name,
                                         workspace=str(h.get("workspace") or ""),
                                         settings=(body.settings if body else {}))
    except core.TagError as e:
        raise console.refused(e) from e
    log.info("tag: slack connecting %s for harness %s", hooks.handle(acct["id"]), hid)
    b = await core.binding_for(acct["id"], "*")
    return {**console.summary(acct, b), "manifest": _manifest(h, acct["id"])}


class SlackCredentials(BaseModel):
    bot_token: str = Field(min_length=10, max_length=300)
    signing_secret: str = Field(min_length=10, max_length=200)


@router.post("/accounts/{aid}/slack-credentials")
async def save_credentials(aid: str, body: SlackCredentials, request: Request) -> dict:
    """The app's bot token (checked with auth.test) and signing secret. Pasting new ones later rotates them, for the
    same app only: another app is another connection."""
    acct, binding, _ = await console.account(aid, request)
    if acct["channel"] != sl.CHANNEL:
        raise HTTPException(status_code=404, detail="That connection doesn't exist.")
    console.secrets_ready()
    token, secret = body.bot_token.strip(), body.signing_secret.strip().lower()
    if not sl.token_ok(token):
        raise HTTPException(status_code=400, detail="That doesn't look like a bot token. Copy the Bot User OAuth Token: it starts with xoxb-.")
    if not _SIGNING_SECRET.fullmatch(secret):
        raise HTTPException(status_code=400, detail="That doesn't look like a signing secret. Copy it from your app's Basic Information page.")
    try:
        me = await sl.auth_test(token)
    except sl.SendError as e:
        raise _refused(e) from e
    team_id, bot_user = str(me.get("team_id") or ""), str(me.get("user_id") or "")
    if not team_id or not bot_user or not me.get("bot_id"):
        raise HTTPException(status_code=400, detail="Slack didn't accept this bot token. Copy it again from your app's OAuth & Permissions page.")
    ident = identity(team_id, bot_user)
    if acct["external_account_id"] and acct["external_account_id"] != ident:
        raise HTTPException(status_code=409, detail="This token is for a different app. Connect that app separately.")
    other = await core.find_account(sl.CHANNEL, ident)
    if other and other["id"] != aid:
        raise HTTPException(status_code=409, detail="This app is already connected. Disconnect it there first.")
    label = str(me.get("user") or "")
    try:
        label = sl.user_label(await sl.users_info(token, bot_user)) or label
    except sl.SendError as e:
        log.info("tag: slack bot name unread: %s", e.kind)
    await console.put_secret(acct, "bot-token", token)
    await console.put_secret(acct, "signing-secret", secret)
    await core.set_account_identity(aid, ident, label or acct["account_label"])
    _forget(aid)                            # the new token and secret are read at once, not after the caches' minute
    log.info("tag: slack credentials saved for %s", hooks.handle(aid))
    return console.summary({**acct, "external_account_id": ident, "account_label": label or acct["account_label"]},
                           binding)


# ── Slack's part of the shared routes ────────────────────────────────────────
async def _live(acct: dict) -> dict:
    """What Slack says about the app now; each part None when it could not be read. An invited app reads every
    message of its channels: there is no privacy mode to report."""
    out: dict = {"reads_all_group_messages": True, "delivery": None, "waiting_updates": None, "workspace_name": None}
    token = await console.secret(acct, "bot-token")
    if not token:
        out["token_ok"] = None
        return out
    try:
        me = await sl.auth_test(token)
    except sl.SendError as e:
        out["token_ok"] = e.kind != sl.UNAUTHORIZED
        return out
    out["token_ok"] = True
    out["workspace_name"] = str(me.get("team") or "") or None
    return out


async def _detail(acct: dict, request: Request) -> dict:
    """While connecting, the manifest again (the console shows it until the app is live) and whether the credentials
    are in."""
    if acct["status"] != "connecting":
        return {}
    member, org, p = await console.caller(request)
    h = await console.harness(p, (await core.binding_for(acct["id"], "*"))["harness_id"])
    return {"manifest": _manifest(h, acct["id"]), "credentials_saved": bool(acct["external_account_id"])}


REMOVED = ("Slack no longer accepts this app's token: it was removed from your workspace, or its token was revoked. "
           "If it was removed, install it again in Slack, then paste its bot token and signing secret here.")


async def _resume(acct: dict, request: Request) -> None:
    """Slack is asked whether the token still works, as Telegram's Resume registers its webhook again: an app removed
    from the workspace is never resumed as working. Refused for good, the connection is in error, where the fields to
    paste a new token are."""
    token = await console.secret(acct, "bot-token")
    if not acct["external_account_id"] or not token or not await console.secret(acct, "signing-secret"):
        raise HTTPException(status_code=409, detail="Finish connecting it first: paste the app's bot token and signing secret.")
    try:
        await sl.auth_test(token)
    except sl.SendError as e:
        if e.kind != sl.UNAUTHORIZED:
            raise _refused(e) from e
        log.warning("tag: slack resume refused: %s", e.kind)
        await core.set_account_status(acct["id"], "error")
        slack_outbound.forget_token(acct["id"])
        raise HTTPException(status_code=409, detail=REMOVED) from e


async def _disconnect(acct: dict) -> None:
    """Our side only: a bot token can't uninstall its own app, so the console tells the owner to remove the app in
    Slack."""
    await console.delete_secrets(acct, SECRETS)


def _forget(aid: str) -> None:
    _hook_secrets.pop(aid, None)
    slack_outbound.forget_token(aid)


async def _tell(acct: dict, external_id: str, text: str) -> None:
    """A message to one person: posted to their user id, Slack puts it in the app's DM with them."""
    token = await console.secret(acct, "bot-token")
    if token:
        try:
            await sl.post_message(token, external_id, text)
        except sl.SendError as e:
            log.warning("tag: approval not told: %s", e.kind)


async def _person(acct: dict, who: str) -> tuple[str, str]:
    """A member ID as given, or an email resolved to the member's ID and name at once."""
    w = (who or "").strip()
    if not _EMAIL.fullmatch(w):
        return core.person_key(w, sl.CHANNEL), ""
    token = await console.secret(acct, "bot-token")
    if not token:
        raise core.TagError("Finish connecting the app before adding people by email.")
    try:
        user = await sl.lookup_by_email(token, w)
    except sl.SendError as e:
        if e.kind == sl.BAD_REQUEST:
            raise core.TagError("No one in this Slack workspace has that email.") from None
        raise _refused(e) from e
    if not user.get("id"):
        raise core.TagError("No one in this Slack workspace has that email.")
    return core.person_key(str(user["id"]), sl.CHANNEL), sl.user_label(user)


console.CHANNELS[sl.CHANNEL] = console.ChannelConsole(
    live=_live, detail=_detail, resume=_resume, disconnect=_disconnect, forget=_forget, tell=_tell, person=_person)


# ── Slack's hooks (public) ───────────────────────────────────────────────────
# Handled within the request, as Telegram's: what is done there is small (find the account, check the signature,
# store, claim a trigger) and a turn runs detached. Slack wants an answer within 3 seconds and otherwise resends the
# same event, which the create-only store and the claim per message `ts` make harmless.
SECRET_TTL_S = 60
_hook_secrets: dict[str, tuple[float, str]] = {}


async def _signing_secret(acct: dict) -> str:
    """The app's signing secret, '' before the credentials; cached a minute, as Telegram's webhook secret."""
    hit = _hook_secrets.get(acct["id"])
    if hit and time.monotonic() - hit[0] < SECRET_TTL_S:
        return hit[1]
    secret = await secret_store.get(acct["org_id"], core.secret_name(acct["id"], "signing-secret"))
    _hook_secrets[acct["id"]] = (time.monotonic(), secret)
    return secret


async def _hook_account(aid: str) -> dict | None:
    acct = await core.get_account(aid) if core.is_account_id(aid) else None
    return acct if acct and acct["channel"] == sl.CHANNEL else None


def _signed(secret: str, request: Request, body: bytes) -> bool:
    return sl.verify_signature(secret, request.headers.get("x-slack-request-timestamp"),
                               request.headers.get("x-slack-signature"), body)


async def _went_live(acct: dict) -> dict:
    """The first signed request after the credentials makes a connecting account live."""
    if acct["status"] != "connecting":
        return acct
    await core.set_account_status(acct["id"], "active")
    log.info("tag: slack %s is live", hooks.handle(acct["id"]))
    return {**acct, "status": "active"}


def _loads(body: bytes):
    """The body as JSON, or None when it isn't JSON or nests past the parser's depth."""
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        return None


def _answer(payload) -> str | None:
    """The url_verification challenge to answer, only a plain token: never what a caller chooses."""
    answer = sl.challenge(payload) if isinstance(payload, dict) else None
    return answer if answer is not None and _CHALLENGE.fullmatch(answer) else None


async def _checked(aid: str, request: Request) -> tuple[dict | None, bytes | None, JSONResponse | None]:
    """(account, raw body, None) once the request is signed with the account's signing secret, else (…, the answer):
    429 over the rate, 413 over the size, 503 when the secret can't be read, and the one refusal (hooks.refused) for
    an unknown account, one with no secret yet, and a missing, stale or wrong signature alike."""
    if not hooks.allow(aid):
        return None, None, hooks.too_many()
    body = await hooks.body(request, sl.CHANNEL)
    if body is None:
        return None, None, hooks.too_large()
    acct = await _hook_account(aid)
    if not acct:
        return None, None, hooks.refused()
    try:
        secret = await _signing_secret(acct)
    except secret_store.SecretError as e:
        log.error("tag: slack signing secret unreadable: %s", core.err(e))
        return None, None, hooks.unavailable()
    if not secret or not _signed(secret, request, body):
        slack_inbound.drop(acct["id"], "unsigned or bad signature")   # a wrong secret pasted on Save is seen, not just refused
        return None, None, hooks.refused()
    return acct, body, None


@hooks_router.post("/hooks/slack/{aid}/events", include_in_schema=False)
async def slack_events(aid: str, request: Request):
    """The Events API. The signature over the raw body is checked before the body is read as JSON (_checked); then the
    url_verification challenge is answered, the account goes live if it was connecting, and an event is handled. A 200
    for anything we choose not to read, so Slack does not resend it."""
    acct, body, refusal = await _checked(aid, request)
    if refusal is not None:
        return refusal
    payload = _loads(body)
    answer = _answer(payload)
    acct = await _went_live(acct)
    if answer is not None:
        return PlainTextResponse(answer)
    if not isinstance(payload, dict):
        return hooks.ok()
    ev = sl.parse_event(payload, bot_user_of(acct))
    if ev is None or ev.kind == sl.OTHER:
        return hooks.ok()
    if ev.team_id and ev.team_id != acct["external_account_id"].partition(":")[0]:
        # signed with this app's secret, yet for another workspace: kept out all the same
        slack_inbound.drop(acct["id"], "another workspace")
        return hooks.ok()
    return await _handled(acct, aid, ev.event_id, lambda token: slack_inbound.handle(acct, token, ev))


@hooks_router.post("/hooks/slack/{aid}/interactivity", include_in_schema=False)
async def slack_interactivity(aid: str, request: Request):
    """Button presses (Stop). As the events hook, without a challenge: Slack sends none here. The press's
    `response_url` is never used: the Stop answers through the Web API, on the fixed Slack address."""
    acct, body, refusal = await _checked(aid, request)
    if refusal is not None:
        return refusal
    acct = await _went_live(acct)
    act = sl.parse_action(body)
    if act is None:
        return hooks.ok()
    if act.team_id and act.team_id != acct["external_account_id"].partition(":")[0]:
        slack_inbound.drop(acct["id"], "another workspace")
        return hooks.ok()
    return await _handled(acct, aid, act.action_id, lambda token: slack_inbound.action(acct, token, act))


async def _handled(acct: dict, aid: str, what: str, run):
    if acct["status"] != "active":                  # paused or in error: read nothing, and Slack resends nothing
        slack_inbound.drop(acct["id"], "paused or in error")
        return hooks.ok()
    try:
        token = await slack_outbound.token_of(acct)
    except secret_store.SecretError as e:
        log.error("tag: slack bot token unreadable: %s", core.err(e))
        return hooks.unavailable()
    try:
        await run(token)
    except Exception as e:  # noqa: BLE001 — Slack resends on an error; what was done is create-only or claimed
        log.error("tag: slack %s for %s not handled: %s", what, hooks.handle(aid), core.err(e))
        return JSONResponse({"ok": False}, status_code=500)
    return hooks.ok()
