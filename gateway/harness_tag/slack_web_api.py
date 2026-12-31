"""slack_web_api — the Slack Web API and Events API, pure: parse, verify, send. No records, no secrets kept.

Harness Tag is its only caller: slack_inbound.py turns parse_event's Event into core calls, slack_outbound.py sends
through the functions below. One
customer app is one account: its bot token and signing secret are passed in on every call and never kept here.

Inbound (pure, unit-testable):
  * verify_signature(secret, timestamp, signature, body) — Slack's v0 HMAC over the raw body, 5-minute window.
  * challenge(payload) — the url_verification answer, or None.
  * parse_event(payload, bot_user_id) -> Event | None — one Events API callback, flattened: who, where, the
    text, whether the bot was mentioned, the thread, the bot joining or leaving a channel, the app removed.
    What to ignore is the caller's rule; every field it needs is here.
  * readable(text, names) / mentioned_users(text) — Slack's <@U…> <#C…|x> <url|label> markup, as plain text.
  * parse_action(body) -> Action | None — a button press from the interactivity URL.

Outbound (one call each, errors as delivery.SendError kinds):
  auth_test, post_message, update_message, add_reaction, remove_reaction, users_info, lookup_by_email,
  conversations_info.

Formatting: replies go as `markdown_text` (standard Markdown, rendered by Slack); a message with a button goes
as blocks (a `markdown` block and an actions block), since markdown_text can't be sent with blocks. chunk splits
under 12,000 characters. manifest() is the app the owner creates.

The token goes in the Authorization header. Nothing here puts a URL, a transport exception's words or a request
into an error: an error names the method and Slack's own error code only.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import unicodedata
from dataclasses import dataclass
from urllib.parse import parse_qs

import httpx

from harness_tag import delivery
from harness_tag.delivery import (BAD_REQUEST, FORBIDDEN, NOT_MODIFIED, RATE_LIMITED, RETRIABLE,  # noqa: F401
                                   UNAUTHORIZED, SendError)

CHANNEL = "slack"
API_BASE = "https://slack.com/api"

# What the core may rely on. No typing indicator for a bot outside the assistant view; an
# invited app reads every message of the channel (no privacy mode).
CAPABILITIES = frozenset({"edit", "react", "buttons", "read_all"})

MAX_TEXT = 12_000               # markdown_text, and a markdown block's text
MAX_ACTION_ID = 255
MAX_ACTION_VALUE = 2000
MAX_APP_NAME = 35
MAX_BOT_NAME = 80
# What Slack takes in a manifest's names, tried one character class at a time in a test workspace. Only what was
# accepted is kept; anything else becomes a space.
#   app name: letters of any script (客服助手, Café), digits, spaces and - . _ ( ) '. Refused: & , ! / : [ ] and
#             emoji ("invalid_characters", "invalid_emoji_not_allowed"). At most 35 characters (36 refused).
#   bot name: must convert to a username, so ASCII only (é is folded to e; 客服助手 is refused): letters, digits,
#             spaces and - . _ ( ) ' / :. Refused: & , ! and emoji. At most 80 characters (Slack's docs).
_APP_NAME_KEEP = set(" -._()'")
_BOT_NAME_KEEP = re.compile(r"[^A-Za-z0-9 \-._()'/:]+")
APP_NAME_FALLBACK = "Harness"
SIGNATURE_WINDOW_S = 300
# Slackbot DMs the bot when it is removed from a channel; the event names it USLACK, the API USLACKBOT
SLACKBOT_IDS = frozenset({"USLACK", "USLACKBOT"})

SCOPES = ("app_mentions:read", "chat:write", "reactions:write", "channels:history", "groups:history",
          "im:history", "mpim:history", "channels:read", "groups:read", "im:read", "mpim:read", "users:read",
          "users:read.email")
EVENTS = ("app_mention", "message.channels", "message.groups", "message.im", "message.mpim",
          "member_joined_channel", "channel_left", "group_left", "app_uninstalled", "tokens_revoked")

_TOKEN = re.compile(r"^xoxb-[A-Za-z0-9-]{10,}$")


def token_ok(token: str) -> bool:
    """Shaped like a bot token. Shape only: auth_test is what proves a token works."""
    return bool(_TOKEN.match((token or "").strip()))


def verify_signature(secret: str, timestamp: str | None, signature: str | None, body: bytes,
                     now: float | None = None) -> bool:
    """True iff `signature` (X-Slack-Signature) is this app's over the raw body and `timestamp`
    (X-Slack-Request-Timestamp) is within five minutes. Constant-time. A missing secret or header is a
    refusal, never an open door."""
    if not secret or not timestamp or not signature:
        return False
    try:
        ts = int(timestamp)
    except ValueError:
        return False
    if abs((time.time() if now is None else now) - ts) > SIGNATURE_WINDOW_S:
        return False
    want = "v0=" + hmac.new(secret.encode(), b"v0:" + timestamp.encode() + b":" + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want.encode(), signature.encode())


def challenge(payload: dict) -> str | None:
    """The answer to url_verification, sent when the owner clicks Retry on the Request URL."""
    if isinstance(payload, dict) and payload.get("type") == "url_verification":
        return str(payload.get("challenge") or "")
    return None


# ── Inbound ──────────────────────────────────────────────────────────────────
MESSAGE, JOINED, LEFT, UNINSTALLED, OTHER = "message", "joined", "left", "uninstalled", "other"


@dataclass
class Event:
    kind: str                           # MESSAGE / JOINED / LEFT / UNINSTALLED / OTHER
    event_id: str
    team_id: str = ""                   # the workspace the app is installed in
    app_id: str = ""
    channel: str = ""
    channel_type: str = ""              # im / mpim / channel / group on a message; C on member_joined_channel
    ts: str = ""
    thread_ts: str = ""                 # the thread's root ts, for a message in a thread (or the root itself)
    user: str = ""
    user_team: str = ""                 # the sender's workspace: another one's in a Slack Connect channel
    subtype: str = ""
    bot_id: str = ""
    actor_id: str = ""                  # LEFT: who removed the app
    text: str = ""                      # Slack's markup as sent (readable() for plain text), or a placeholder
    mentioned: bool = False             # app_mention, or <@bot> in the text
    is_app_mention: bool = False

    @property
    def is_dm(self) -> bool:
        return self.channel_type == "im"

    @property
    def from_slackbot(self) -> bool:
        return self.user in SLACKBOT_IDS

    @property
    def from_bot(self) -> bool:
        return bool(self.bot_id) or self.subtype == "bot_message"

    @property
    def from_other_team(self) -> bool:
        return bool(self.user_team and self.team_id and self.user_team != self.team_id)

    @property
    def in_thread(self) -> bool:
        return bool(self.thread_ts and self.thread_ts != self.ts)


def _placeholder(files: list) -> str:
    if not files:
        return ""
    images = all(str((f or {}).get("mimetype") or "").startswith("image/") for f in files)
    return "[image]" if images else "[file]"


def parse_event(payload: dict, bot_user_id: str) -> Event | None:
    """One Events API callback, flattened; None when it isn't one (or is malformed)."""
    if not isinstance(payload, dict) or payload.get("type") != "event_callback":
        return None
    ev = payload.get("event")
    if not isinstance(ev, dict) or not ev.get("type"):
        return None
    base = {"event_id": str(payload.get("event_id") or ""), "team_id": str(payload.get("team_id") or ""),
            "app_id": str(payload.get("api_app_id") or ""), "channel": str(ev.get("channel") or "")}
    t = ev["type"]

    if t == "member_joined_channel":
        if str(ev.get("user") or "") != bot_user_id:
            return Event(kind=OTHER, **base)
        return Event(kind=JOINED, channel_type=str(ev.get("channel_type") or ""), user=bot_user_id,
                     actor_id=str(ev.get("inviter") or ""), **base)
    if t in ("channel_left", "group_left"):
        return Event(kind=LEFT, channel_type="channel" if t == "channel_left" else "group",
                     actor_id=str(ev.get("actor_id") or ""), **base)
    if t == "app_uninstalled" or (t == "tokens_revoked" and (ev.get("tokens") or {}).get("bot")):
        return Event(kind=UNINSTALLED, **base)
    if t not in ("message", "app_mention"):
        return Event(kind=OTHER, **base)

    subtype = str(ev.get("subtype") or "")
    msg = ev.get("message") if subtype == "message_changed" and isinstance(ev.get("message"), dict) else ev
    text = str(msg.get("text") or "") or _placeholder(msg.get("files") or [])
    is_mention = t == "app_mention"
    return Event(
        kind=MESSAGE, channel_type=str(ev.get("channel_type") or ""), ts=str(msg.get("ts") or ev.get("ts") or ""),
        thread_ts=str(msg.get("thread_ts") or ""), user=str(msg.get("user") or ""),
        user_team=str(msg.get("user_team") or msg.get("team") or ""), subtype=subtype,
        bot_id=str(msg.get("bot_id") or ""), text=text, is_app_mention=is_mention,
        mentioned=is_mention or (bool(bot_user_id) and bool(re.search(rf"<@{re.escape(bot_user_id)}[|>]", text))), **base)


_MARKUP = re.compile(r"<([^<>]+)>")
_SPECIAL = {"here": "@here", "channel": "@channel", "everyone": "@everyone"}


def mentioned_users(text: str) -> list[str]:
    """The user ids mentioned in Slack markup, in order, once each: whose names readable() needs."""
    out: list[str] = []
    for m in _MARKUP.finditer(text or ""):
        inner = m.group(1)
        if inner[:2] in ("@U", "@W"):
            uid = inner[1:].split("|", 1)[0]
            if uid not in out:
                out.append(uid)
    return out


def readable(text: str, names: dict[str, str] | None = None) -> str:
    """Slack's message markup as plain text: <@U1> → @name (from `names`, else the id), <#C1|ops> → #ops,
    <!here> → @here, <https://x|docs> → docs (https://x), and its three escapes undone."""
    names = names or {}

    def one(m: re.Match) -> str:
        inner = m.group(1)
        target, _, label = inner.partition("|")
        if target[:2] in ("@U", "@W"):
            uid = target[1:]
            return "@" + (names.get(uid) or label or uid)
        if target.startswith("#C") or target.startswith("#G"):
            return "#" + (label or target[1:])
        if target.startswith("!"):
            word = target[1:].split("^", 1)[0]
            return _SPECIAL.get(word) or label or ""
        url = target[7:] if target.startswith("mailto:") else target
        return f"{label} ({url})" if label and label != url else url

    out = _MARKUP.sub(one, text or "")
    return out.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


@dataclass
class Action:
    action_id: str
    value: str
    user: str
    team_id: str
    channel: str
    message_ts: str


def parse_action(body: bytes | str) -> Action | None:
    """A button press, from the interactivity URL's form body (payload=<json>); None for anything else."""
    raw = body.decode(errors="replace") if isinstance(body, bytes) else (body or "")
    try:
        payload = json.loads((parse_qs(raw).get("payload") or [""])[0])
    except ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("type") != "block_actions":
        return None
    actions = payload.get("actions") or []
    if not actions or not isinstance(actions[0], dict):
        return None
    container = payload.get("container") or {}
    return Action(action_id=str(actions[0].get("action_id") or ""), value=str(actions[0].get("value") or ""),
                  user=str((payload.get("user") or {}).get("id") or ""),
                  team_id=str((payload.get("team") or {}).get("id") or ""),
                  channel=str(container.get("channel_id") or (payload.get("channel") or {}).get("id") or ""),
                  message_ts=str(container.get("message_ts") or (payload.get("message") or {}).get("ts") or ""))


# ── Outbound ─────────────────────────────────────────────────────────────────
# Slack answers most refusals with HTTP 200, {"ok": false, "error": "<code>"}; the code decides the kind.
_UNAUTHORIZED = {"invalid_auth", "not_authed", "token_revoked", "token_expired", "account_inactive",
                 "missing_scope", "no_permission", "not_allowed_token_type"}
_FORBIDDEN = {"not_in_channel", "channel_not_found", "is_archived", "restricted_action"}
_NOT_MODIFIED = {"already_reacted", "no_reaction"}
_RETRIABLE = {"internal_error", "fatal_error", "service_unavailable", "request_timeout"}

_http: httpx.AsyncClient | None = None


def _client() -> httpx.AsyncClient:
    """One pooled client for every app: progress edits make many small calls to one host."""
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


def _classify(status: int, error: str) -> str:
    if status == 429 or error == "ratelimited":
        return RATE_LIMITED
    if error in _UNAUTHORIZED:
        return UNAUTHORIZED
    if error in _FORBIDDEN:
        return FORBIDDEN
    if error in _NOT_MODIFIED:
        return NOT_MODIFIED
    if status >= 500 or error in _RETRIABLE or not error:
        return RETRIABLE
    return BAD_REQUEST


async def call(token: str, method: str, params: dict | None = None, *, as_json: bool = True) -> dict:
    """One Web API method; its whole answer, or SendError. Write methods take a JSON body, read methods a form.
    Never retries: the caller knows whether a second send would post the message twice."""
    if not token_ok(token):
        raise SendError(UNAUTHORIZED, method, "not a bot token")
    body = {k: v for k, v in (params or {}).items() if v is not None}
    headers = {"Authorization": f"Bearer {token}"}
    try:
        if as_json:
            r = await _client().post(f"/{method}", json=body, headers=headers)
        else:
            r = await _client().post(f"/{method}", data={k: str(v) for k, v in body.items()}, headers=headers)
    except httpx.TimeoutException as e:
        raise SendError(RETRIABLE, method, "timed out") from e
    except Exception as e:  # noqa: BLE001 — its words can carry the request
        raise SendError(RETRIABLE, method, type(e).__name__) from e
    try:
        data = r.json()
    except ValueError:
        data = None
    if r.status_code < 400 and isinstance(data, dict) and data.get("ok"):
        return data
    error = str(data.get("error") or "")[:100] if isinstance(data, dict) else ""
    try:
        retry = int(r.headers.get("Retry-After") or 0)
    except ValueError:
        retry = 0
    raise SendError(_classify(r.status_code, error), method, error or f"HTTP {r.status_code}", retry_after=retry)


async def auth_test(token: str) -> dict:
    """{team_id, team, user_id (the bot user), bot_id, url, …}: proves the token."""
    return await call(token, "auth.test", as_json=False)


def buttons(items: list[tuple[str, str, str]]) -> dict:
    """An actions block from (label, action_id, value) per button."""
    for _label, action_id, value in items:
        if len(action_id) > MAX_ACTION_ID or len(value) > MAX_ACTION_VALUE:
            raise ValueError("a button's action_id or value is too long")
    return {"type": "actions", "elements": [
        {"type": "button", "text": {"type": "plain_text", "text": label}, "action_id": action_id, "value": value}
        for label, action_id, value in items]}


def _body(markdown: str, blocks: list[dict] | None, text: str, plain: bool = False) -> dict:
    if blocks:
        return {"blocks": blocks, "text": text or markdown}     # text: the notification's preview
    if plain:
        return {"text": markdown, "mrkdwn": False}              # as written, nothing read as markup
    return {"markdown_text": markdown}


async def post_message(token: str, channel: str, markdown: str, *, thread_ts: str = "",
                       blocks: list[dict] | None = None, text: str = "", plain: bool = False) -> str:
    """Post one message (at most MAX_TEXT; chunk first), in a thread when thread_ts is given. Answers its ts.
    plain: the words as they are, for Markdown Slack won't take."""
    res = await call(token, "chat.postMessage", {
        "channel": channel, "thread_ts": thread_ts or None, "unfurl_links": False, "unfurl_media": False,
        **_body(markdown, blocks, text, plain)})
    return str(res.get("ts") or "")


async def update_message(token: str, channel: str, ts: str, markdown: str, *, blocks: list[dict] | None = None,
                         text: str = "") -> None:
    """Edit in place. Sent as markdown_text, the message is rebuilt from it, so a button it had goes (an ended
    turn's progress keeps no Stop)."""
    await call(token, "chat.update", {"channel": channel, "ts": ts, **_body(markdown, blocks, text)})


async def delete_message(token: str, channel: str, ts: str) -> None:
    """Delete one of the bot's own messages (chat:write covers them)."""
    await call(token, "chat.delete", {"channel": channel, "ts": ts})


async def add_reaction(token: str, channel: str, ts: str, name: str) -> None:
    """React with an emoji by name ("eyes"); one already there is not an error."""
    try:
        await call(token, "reactions.add", {"channel": channel, "timestamp": ts, "name": name})
    except SendError as e:
        if e.kind != NOT_MODIFIED:
            raise


async def remove_reaction(token: str, channel: str, ts: str, name: str) -> None:
    try:
        await call(token, "reactions.remove", {"channel": channel, "timestamp": ts, "name": name})
    except SendError as e:
        if e.kind != NOT_MODIFIED:
            raise


async def users_info(token: str, user: str) -> dict:
    return (await call(token, "users.info", {"user": user}, as_json=False)).get("user") or {}


async def lookup_by_email(token: str, email: str) -> dict:
    """The member with this email; SendError(BAD_REQUEST, …, "users_not_found") when there is none."""
    return (await call(token, "users.lookupByEmail", {"email": email}, as_json=False)).get("user") or {}


async def conversations_info(token: str, channel: str) -> dict:
    """{name, is_private, is_im, is_mpim, is_ext_shared, …}: whether a channel is private is only here."""
    return (await call(token, "conversations.info", {"channel": channel}, as_json=False)).get("channel") or {}


def user_label(user: dict) -> str:
    """A member's name as people see it: display name, else real name, else handle, else id."""
    p = user.get("profile") or {}
    return str(p.get("display_name") or p.get("real_name") or user.get("real_name") or user.get("name")
               or user.get("id") or "")


# A reaction is named on Slack (reactions.add takes `eyes`, not 👀). The settings keep the emoji itself, the same
# for every channel; these are the ones a Telegram bot may react with too, so any value the console offers maps.
_REACTION_NAMES = {
    "👀": "eyes", "✍": "writing_hand", "👍": "+1", "👎": "-1", "👌": "ok_hand", "🙏": "pray", "🔥": "fire",
    "🤔": "thinking_face", "✅": "white_check_mark", "⚡": "zap", "💯": "100", "🎉": "tada", "❤": "heart",
    "😁": "grin", "🤝": "handshake", "🫡": "saluting_face", "👨‍💻": "male-technologist", "🆗": "ok",
}


def reaction_name(emoji: str) -> str:
    """Slack's name for an emoji, '' when it has none here (no reaction is better than a wrong one)."""
    return _REACTION_NAMES.get((emoji or "").replace("️", "").strip(), "")

# ── Formatting ───────────────────────────────────────────────────────────────
def chunk(text: str, limit: int = MAX_TEXT) -> list[str]:
    """Split a reply into messages of at most `limit` characters (delivery.chunk)."""
    return delivery.chunk(text, limit)


def _fit(text: str, limit: int) -> str:
    return " ".join(text.split())[:limit].strip() or APP_NAME_FALLBACK


def app_name(name: str) -> str:
    """The harness's name as Slack takes it for the app: other characters become spaces, runs of spaces one, cut to
    35. Nothing left (all symbols) gives "Harness"; the person can rename the app in Slack."""
    return _fit("".join(c if c.isalnum() or c in _APP_NAME_KEEP else " " for c in name or ""), MAX_APP_NAME)


def bot_name(name: str) -> str:
    """The harness's name as Slack takes it for the bot, which must convert to a username: accents folded (é → e),
    then ASCII letters, digits, spaces and - . _ ( ) ' / : only. Nothing left (another script only, 客服助手) gives "Harness"."""
    folded = "".join(c for c in unicodedata.normalize("NFKD", name or "") if not unicodedata.combining(c))
    return _fit(_BOT_NAME_KEEP.sub(" ", folded), MAX_BOT_NAME)


def manifest(name: str, events_url: str, interactivity_url: str) -> dict:
    """The app the owner creates from a manifest: our scopes and events, both URLs, the
    Messages tab on so people can DM it, no Socket Mode, no token rotation. `name` is the harness's."""
    if not (name or "").strip():
        raise ValueError("the app needs a name")
    return {
        "display_information": {"name": app_name(name)},
        "features": {
            "app_home": {"home_tab_enabled": False, "messages_tab_enabled": True,
                         "messages_tab_read_only_enabled": False},
            "bot_user": {"display_name": bot_name(name), "always_online": True},
        },
        "oauth_config": {"scopes": {"bot": list(SCOPES)}},
        "settings": {
            "event_subscriptions": {"request_url": events_url, "bot_events": list(EVENTS)},
            "interactivity": {"is_enabled": True, "request_url": interactivity_url},
            "org_deploy_enabled": False, "socket_mode_enabled": False, "token_rotation_enabled": False,
        },
    }
