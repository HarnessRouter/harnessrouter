"""telegram_bot_api — the Telegram Bot API, pure: parse, verify, send. No records, no secrets kept.

Harness Tag is its only caller: telegram_inbound.py turns parse_update's Update into core calls,
telegram_outbound.py sends through the functions below. A bot is one account: its token is passed in on every call and never kept here.

Inbound (pure, unit-testable):
  * verify_secret(expected, header) — the per-account webhook secret Telegram echoes back in
    X-Telegram-Bot-Api-Secret-Token (set with setWebhook's secret_token).
  * parse_update(payload, bot_id, bot_username) -> Update | None — one webhook update, flattened:
    who, where, the text, whether the bot was mentioned or replied to, the reply and topic ids
    thread_key is computed from (inbound looks the chain up), membership changes, button presses.

Outbound (one call each, errors classified in SendError.kind):
  get_me, set_webhook, delete_webhook, get_webhook_info, set_my_commands, send_message,
  edit_message_text, set_reaction, send_chat_action, answer_callback.

Formatting: to_html (the reply's Markdown subset → Telegram HTML) and chunk (split under 4096).

The token is in the request path (https://api.telegram.org/bot<token>/method). Nothing here puts a URL,
a transport exception's words or a request into an error: an error names the method and the platform's
own description only.
"""
from __future__ import annotations

import html
import logging
import hmac
import re
import secrets
from dataclasses import dataclass, field

import httpx

from harness_tag.delivery import (BAD_REQUEST, FORBIDDEN, NOT_MODIFIED, RATE_LIMITED, RETRIABLE,  # noqa: F401
                                   UNAUTHORIZED, SendError)
from harness_tag import delivery

# The Bot API carries the bot's token in every URL (sendMessage, getUpdates, getFile, file/bot<TOKEN>/…), and httpx logs each
# request's URL at INFO, which would put the token in the log the day anyone turns INFO on; httpx and httpcore stay at
# WARNING here.
for _quiet in ("httpx", "httpcore"):
    logging.getLogger(_quiet).setLevel(logging.WARNING)

CHANNEL = "telegram"
API_BASE = "https://api.telegram.org"

# What the core may rely on. read_all holds only when the bot's privacy mode is off
# (get_me's can_read_all_group_messages); the console warns from that live value.
CAPABILITIES = frozenset({"edit", "react", "buttons", "typing", "read_all"})

MAX_TEXT = 4096                 # a message's text, after entities are parsed
MAX_CALLBACK_DATA = 64          # bytes
# edited messages never trigger, so they are not asked for; parse_update still reads one
ALLOWED_UPDATES = ("message", "my_chat_member", "callback_query")

_TOKEN = re.compile(r"^(\d{5,16}):[A-Za-z0-9_-]{30,64}$")
_SECRET = re.compile(r"^[A-Za-z0-9_-]{1,256}$")


def token_bot_id(token: str) -> str | None:
    """The bot's numeric id, read from a token's shape (the part before ':'); None when the token is not
    shaped like one. Shape only: get_me is what proves a token works."""
    m = _TOKEN.match((token or "").strip())
    return m.group(1) if m else None


def new_webhook_secret() -> str:
    """A secret_token for setWebhook: 1–256 of A-Z a-z 0-9 _ -."""
    return secrets.token_urlsafe(48)


def verify_secret(expected: str, header: str | None) -> bool:
    """True iff the header carries this account's secret. Constant-time. A missing secret or header
    is a refusal, never an open door."""
    if not expected or not header or not _SECRET.match(expected):
        return False
    return hmac.compare_digest(expected.encode(), header.encode())


# ── Inbound ──────────────────────────────────────────────────────────────────
MESSAGE, EDITED, MEMBER, CALLBACK, OTHER = "message", "edited", "member", "callback", "other"
# Telegram upgraded a group to a supergroup, which gives it a new id: the service message in the new chat names the
# old id (migrate_from), the one in the old chat names the new (migrate_to). Service messages reach a bot whatever its
# privacy mode.
MIGRATE = "migrate"

_PLACEHOLDER = {"photo": "[photo]", "video": "[video]", "voice": "[voice message]", "audio": "[audio]",
                "document": "[file]", "sticker": "[sticker]", "animation": "[GIF]", "video_note": "[video message]",
                "location": "[location]", "contact": "[contact card]", "poll": "[poll]"}


@dataclass
class Sender:
    platform_id: str
    label: str              # "First Last", else @username, else the id
    username: str = ""
    is_bot: bool = False


@dataclass
class Update:
    kind: str                           # MESSAGE / EDITED / MEMBER / CALLBACK / MIGRATE / OTHER
    update_id: int
    chat_id: str = ""
    chat_type: str = ""                 # private / group / supergroup / channel
    chat_title: str = ""
    is_forum: bool = False
    message_id: str = ""
    topic_id: str = ""                  # a forum topic's message_thread_id, when the message is in one
    reply_to_message_id: str = ""
    reply_to_bot: bool = False          # the replied-to message is this bot's own
    sender: Sender | None = None
    text: str = ""                      # text, or a caption, or a placeholder for media
    mentioned: bool = False             # @this_bot in the text, or a /command@this_bot
    command: str = ""                   # "/reset", for a command addressed to this bot (or unaddressed in a DM)
    command_args: str = ""
    date: int = 0
    member_status: str = ""             # MEMBER: the bot's new status (member / administrator / left / kicked …)
    member_old_status: str = ""
    callback_id: str = ""               # CALLBACK: answer it with answer_callback
    callback_data: str = ""
    migrate_from: str = ""              # MIGRATE: the old id, on the message in the new chat
    migrate_to: str = ""                # MIGRATE: the new id, on the message in the old chat
    mentions: list[str] = field(default_factory=list)
    files: list[dict] = field(default_factory=list)   # the message's attachments: files_of (end of this module)

    @property
    def is_group(self) -> bool:
        return self.chat_type in ("group", "supergroup")

    @property
    def is_dm(self) -> bool:
        return self.chat_type == "private"


def _sender(u: dict | None) -> Sender | None:
    if not isinstance(u, dict) or u.get("id") is None:
        return None
    name = " ".join(x for x in (str(u.get("first_name") or ""), str(u.get("last_name") or "")) if x).strip()
    username = str(u.get("username") or "")
    return Sender(platform_id=str(u["id"]), label=name or (f"@{username}" if username else str(u["id"])),
                  username=username, is_bot=bool(u.get("is_bot")))


def _utf16_slice(text: str, offset: int, length: int) -> str:
    """Telegram entity offsets count UTF-16 code units (an emoji before a mention moves it by two)."""
    b = text.encode("utf-16-le")
    return b[offset * 2:(offset + length) * 2].decode("utf-16-le", errors="ignore")


def _body(msg: dict) -> tuple[str, list]:
    if msg.get("text") is not None:
        return str(msg["text"]), msg.get("entities") or []
    if msg.get("caption") is not None:
        return str(msg["caption"]), msg.get("caption_entities") or []
    for k, label in _PLACEHOLDER.items():
        if k in msg:
            return label, []
    return "", []


def parse_update(payload: dict, bot_id: str, bot_username: str) -> Update | None:
    """One webhook update, flattened; None when it carries nothing we read (or is malformed)."""
    if not isinstance(payload, dict) or not isinstance(payload.get("update_id"), int):
        return None
    uid, me = payload["update_id"], (bot_username or "").lstrip("@").lower()

    if "callback_query" in payload:
        cq = payload["callback_query"] or {}
        msg = cq.get("message") or {}
        chat = msg.get("chat") or {}
        return Update(kind=CALLBACK, update_id=uid, chat_id=str(chat.get("id") or ""),
                      chat_type=str(chat.get("type") or ""), chat_title=str(chat.get("title") or ""),
                      message_id=str(msg.get("message_id") or ""), sender=_sender(cq.get("from")),
                      callback_id=str(cq.get("id") or ""), callback_data=str(cq.get("data") or ""))

    if "my_chat_member" in payload:
        cm = payload["my_chat_member"] or {}
        chat = cm.get("chat") or {}
        return Update(kind=MEMBER, update_id=uid, chat_id=str(chat.get("id") or ""),
                      chat_type=str(chat.get("type") or ""), chat_title=str(chat.get("title") or ""),
                      is_forum=bool(chat.get("is_forum")), sender=_sender(cm.get("from")),
                      date=int(cm.get("date") or 0),
                      member_status=str((cm.get("new_chat_member") or {}).get("status") or ""),
                      member_old_status=str((cm.get("old_chat_member") or {}).get("status") or ""))

    kind, msg = (MESSAGE, payload.get("message")) if "message" in payload else (EDITED, payload.get("edited_message"))
    if not isinstance(msg, dict) or "chat" not in msg or msg.get("message_id") is None:
        return Update(kind=OTHER, update_id=uid)
    chat = msg.get("chat") or {}
    if msg.get("migrate_from_chat_id") is not None or msg.get("migrate_to_chat_id") is not None:
        return Update(kind=MIGRATE, update_id=uid, chat_id=str(chat.get("id") or ""),
                      chat_type=str(chat.get("type") or ""), chat_title=str(chat.get("title") or ""),
                      message_id=str(msg["message_id"]), date=int(msg.get("date") or 0),
                      migrate_from=str(msg.get("migrate_from_chat_id") or ""),
                      migrate_to=str(msg.get("migrate_to_chat_id") or ""))
    text, entities = _body(msg)

    mentions, command, args = [], "", ""
    for e in entities:
        if not isinstance(e, dict):
            continue
        piece = _utf16_slice(text, int(e.get("offset") or 0), int(e.get("length") or 0))
        if e.get("type") == "mention":
            mentions.append(piece.lstrip("@").lower())
        elif e.get("type") == "bot_command" and not command and int(e.get("offset") or 0) == 0:
            name, _, addressee = piece.partition("@")
            if not addressee or addressee.lower() == me:
                command = name.lower()
                args = text[len(piece):].strip()
            if addressee and addressee.lower() == me:
                mentions.append(me)
    reply = msg.get("reply_to_message") or {}
    reply_from = (reply.get("from") or {}).get("id")
    # in a forum every message of a topic replies to the topic's creation message; that is not a reply
    is_topic_root = bool(reply.get("forum_topic_created"))
    return Update(
        kind=kind, update_id=uid, chat_id=str(chat.get("id") or ""), chat_type=str(chat.get("type") or ""),
        chat_title=str(chat.get("title") or ""), is_forum=bool(chat.get("is_forum")),
        message_id=str(msg["message_id"]),
        topic_id=str(msg.get("message_thread_id") or "") if msg.get("is_topic_message") else "",
        reply_to_message_id="" if is_topic_root else str(reply.get("message_id") or ""),
        reply_to_bot=(not is_topic_root) and reply_from is not None and str(reply_from) == str(bot_id),
        sender=_sender(msg.get("from")), text=text, mentioned=bool(me) and me in mentions,
        command=command if (command and (chat.get("type") == "private" or me in mentions)) else "",
        command_args=args, date=int(msg.get("date") or 0), mentions=mentions, files=files_of(msg))


# ── Outbound ─────────────────────────────────────────────────────────────────
# The kinds and SendError are every channel's (delivery.py), named here too so callers keep tg.SendError.
# Telegram's statuses: 429 rate limited, 403 removed or blocked, 401 bad token, 400 not modified / other.
PARSE = "parse"                 # 400 the HTML did not parse: send it again as plain text (Telegram's own)


_http: httpx.AsyncClient | None = None


def _client() -> httpx.AsyncClient:
    """One pooled client for every bot: progress edits make many small calls to one host."""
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


def _classify(status: int, description: str) -> str:
    d = description.lower()
    if status == 429:
        return RATE_LIMITED
    if status == 403:
        return FORBIDDEN
    if status in (401, 404) and ("unauthorized" in d or "not found" in d):
        return UNAUTHORIZED      # a revoked token answers 401; a malformed one 404 Not Found
    if status == 400 and "message is not modified" in d:
        return NOT_MODIFIED
    if status == 400 and "can't parse entities" in d:
        return PARSE
    if status == 400:
        return BAD_REQUEST
    return RETRIABLE


async def call(token: str, method: str, params: dict | None = None):
    """One Bot API method; its `result`, or SendError. Never retries: the caller knows whether a
    second send would post the message twice."""
    if not token_bot_id(token):
        raise SendError(UNAUTHORIZED, method, "not a bot token")
    body = {k: v for k, v in (params or {}).items() if v is not None}
    try:
        r = await _client().post(f"/bot{token}/{method}", json=body)
    except httpx.TimeoutException as e:
        raise SendError(RETRIABLE, method, "timed out") from e
    except Exception as e:  # noqa: BLE001 — its words can carry the URL, which carries the token
        raise SendError(RETRIABLE, method, type(e).__name__) from e
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code < 400 and isinstance(data, dict) and data.get("ok"):
        return data.get("result")
    desc = str((data or {}).get("description") or f"HTTP {r.status_code}")[:200] if isinstance(data, dict) else ""
    retry = int(((data or {}).get("parameters") or {}).get("retry_after") or 0) if isinstance(data, dict) else 0
    raise SendError(_classify(r.status_code, desc), method, desc, retry_after=retry)


async def get_me(token: str) -> dict:
    """{id, username, first_name, can_join_groups, can_read_all_group_messages, …}: proves the token."""
    return await call(token, "getMe") or {}


async def set_webhook(token: str, url: str, secret: str, *, drop_pending: bool = True) -> None:
    if not _SECRET.match(secret or ""):
        raise SendError(BAD_REQUEST, "setWebhook", "bad secret")
    await call(token, "setWebhook", {"url": url, "secret_token": secret, "allowed_updates": list(ALLOWED_UPDATES),
                                     "drop_pending_updates": drop_pending})


async def delete_webhook(token: str) -> None:
    await call(token, "deleteWebhook", {"drop_pending_updates": True})


async def leave_chat(token: str, chat_id: str) -> None:
    await call(token, "leaveChat", {"chat_id": chat_id})


async def get_webhook_info(token: str) -> dict:
    """{url, pending_update_count, last_error_date, last_error_message, …}: for the console's live state."""
    return await call(token, "getWebhookInfo") or {}


async def set_my_commands(token: str, commands: list[tuple[str, str]]) -> None:
    await call(token, "setMyCommands", {"commands": [{"command": c.lstrip("/"), "description": d[:256]}
                                                     for c, d in commands]})


def buttons(rows: list[list[tuple[str, str]]]) -> dict:
    """An inline keyboard from rows of (label, callback_data)."""
    for row in rows:
        for _label, data in row:
            if len(data.encode()) > MAX_CALLBACK_DATA:
                raise ValueError("callback_data is over 64 bytes")
    return {"inline_keyboard": [[{"text": label, "callback_data": data} for label, data in row] for row in rows]}


async def send_message(token: str, chat_id: str, text: str, *, reply_to: str = "", topic_id: str = "",
                       html_mode: bool = True, keyboard: dict | None = None) -> str:
    """Send one message (at most MAX_TEXT; chunk first). Answers its message_id. A reply to a message
    that was deleted meanwhile is sent anyway, without the reply."""
    res = await call(token, "sendMessage", {
        "chat_id": chat_id, "text": text, "parse_mode": "HTML" if html_mode else None,
        "message_thread_id": int(topic_id) if topic_id else None,
        "reply_parameters": {"message_id": int(reply_to), "allow_sending_without_reply": True} if reply_to else None,
        "link_preview_options": {"is_disabled": True}, "reply_markup": keyboard})
    return str((res or {}).get("message_id") or "")


async def edit_message_text(token: str, chat_id: str, message_id: str, text: str, *, html_mode: bool = True,
                            keyboard: dict | None = None) -> None:
    """Edit in place. An edit that changes nothing is not an error."""
    try:
        await call(token, "editMessageText", {
            "chat_id": chat_id, "message_id": int(message_id), "text": text,
            "parse_mode": "HTML" if html_mode else None, "link_preview_options": {"is_disabled": True},
            "reply_markup": keyboard or {"inline_keyboard": []}})
    except SendError as e:
        if e.kind != NOT_MODIFIED:
            raise


async def delete_message(token: str, chat_id: str, message_id: str) -> None:
    """Delete one of the bot's own messages (Telegram allows it for 48 hours)."""
    await call(token, "deleteMessage", {"chat_id": chat_id, "message_id": int(message_id)})


async def set_reaction(token: str, chat_id: str, message_id: str, emoji: str | None) -> None:
    """Put one reaction on a message, replacing the bot's earlier one; None clears it."""
    await call(token, "setMessageReaction", {
        "chat_id": chat_id, "message_id": int(message_id),
        "reaction": [{"type": "emoji", "emoji": emoji}] if emoji else []})


async def send_chat_action(token: str, chat_id: str, action: str = "typing", *, topic_id: str = "") -> None:
    """Shows for about 5 s; send again while the work goes on."""
    await call(token, "sendChatAction", {"chat_id": chat_id, "action": action,
                                         "message_thread_id": int(topic_id) if topic_id else None})


async def answer_callback(token: str, callback_id: str, text: str = "") -> None:
    await call(token, "answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:200] or None})


# ── Formatting ───────────────────────────────────────────────────────────────
def text_length(text: str) -> int:
    """Length as Telegram counts it (UTF-16 code units), so an emoji-heavy reply is never cut short of
    the limit by our own count."""
    return len(text.encode("utf-16-le")) // 2


def chunk(text: str, limit: int = MAX_TEXT) -> list[str]:
    """Split a reply into messages of at most `limit` UTF-16 units (delivery.chunk). Applied to the reply
    before to_html, with room left for the markup."""
    return delivery.chunk(text, limit, text_length)


# Two ``` on one line are inline code (group 1), as delivery.chunk reads them; one alone opens a block (group 2).
_FENCE = re.compile(r"```([^`\n]+)```|```[^`\n]*\n(.*?)```", re.S)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
# a URL may hold balanced parentheses (Wikipedia's Mercury_(planet)), one level deep, as CommonMark reads them
_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://(?:[^\s()]|\([^\s()]*\))+)\)")
# The closing pair is the last one of its run: `***x***` is italic inside bold, and tags that cross are refused.
# `__` inside a word is part of a name (mcp__github__create_issue), as CommonMark reads it.
_BOLD = re.compile(r"\*\*(.+?)\*\*(?!\*)|(?<!\w)__(.+?)__(?!\w)", re.S)
_ITALIC = re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])|(?<![\w_])_(?!\s)([^_\n]+?)(?<!\s)_(?![\w_])")
_STRIKE = re.compile(r"~~(.+?)~~", re.S)
_HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.M)


def to_html(markdown: str) -> str:
    """A reply's Markdown, as Telegram HTML: fenced and inline code, bold, italic, strikethrough, links,
    headings as bold. Everything else is escaped text, so no reply can inject markup. Code is cut out
    first and put back last, so nothing inside it is read as formatting."""
    held: list[str] = []

    def hold(s: str) -> str:
        held.append(s)
        return f"\x00{len(held) - 1}\x00"

    def fence(m: re.Match) -> str:
        if m.group(1) is not None:
            return hold(f"<code>{html.escape(m.group(1).strip(), quote=False)}</code>")
        return hold(f"<pre>{html.escape(m.group(2).rstrip(), quote=False)}</pre>")

    text = _FENCE.sub(fence, markdown or "")
    text = _INLINE_CODE.sub(lambda m: hold(f"<code>{html.escape(m.group(1), quote=False)}</code>"), text)

    def link(m: re.Match) -> str:
        # a link can't hold code (Bot API), so code held in its text goes back in as its words alone
        label = re.sub(r"\x00(\d+)\x00", lambda c: re.sub(r"<[^>]*>", "", held[int(c.group(1))]),
                       html.escape(m.group(1), quote=False))
        return hold(f'<a href="{html.escape(m.group(2), quote=True)}">{label}</a>')

    text = _LINK.sub(link, text)
    text = delivery.keep_addresses(text, lambda a: hold(html.escape(a, quote=False)))
    text = html.escape(text, quote=False)
    text = _HEADING.sub(lambda m: f"<b>{m.group(1).strip()}</b>", text)
    text = _BOLD.sub(lambda m: f"<b>{m.group(1) or m.group(2)}</b>", text)
    text = _STRIKE.sub(lambda m: f"<s>{m.group(1)}</s>", text)
    text = _ITALIC.sub(lambda m: f"<i>{m.group(1) or m.group(2)}</i>", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: held[int(m.group(1))], text)


# ── Attachments ──────────────────────────────────────────────────────────────
# A message's files, read where the message is parsed and fetched only when a turn reads it (turns.py
# through the port's fetch_file): getFile names the file's path, then the bytes come from
# https://api.telegram.org/file/bot<token>/<path>. Both carry the token, so no URL, file path or transport
# exception's words go into an error or a log: FileFetchError names a kind only, raised with no cause attached.
FILE_MAX_BYTES = 20 * 1024 * 1024        # the Bot API serves bots files up to 20 MB
FILE_TOO_LARGE, FILE_UNAVAILABLE = "too_large", "unavailable"
# what a turn opens; a voice note, a video, a round video and a GIF are named in the prompt as not supported yet
FILE_KINDS = ("document", "photo", "audio")
UNSUPPORTED_KINDS = ("voice", "video", "video_note", "animation")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_FILE_PATH = re.compile(r"^[A-Za-z0-9_\-./]{1,256}$")
_DEFAULT_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif",
                "application/pdf": ".pdf", "audio/mpeg": ".mp3", "audio/ogg": ".ogg", "audio/mp4": ".m4a",
                "video/mp4": ".mp4", "text/plain": ".txt"}


def _file_path_ok(path: str) -> bool:
    """A file path getFile named, as a relative path under the Bot API's own file address: plain characters, no empty
    or '..' part, so the download can only ever be https://api.telegram.org/file/bot<token>/<path>."""
    parts = (path or "").split("/")
    return bool(_FILE_PATH.match(path or "")) and all(p not in ("", ".", "..") for p in parts)


class FileFetchError(RuntimeError):
    """A file that can't be fetched: `kind` FILE_TOO_LARGE or FILE_UNAVAILABLE. Its words never hold the token,
    a URL or a file path."""
    def __init__(self, kind: str):
        super().__init__(f"file {kind}")
        self.kind = kind


def safe_name(name: str, fallback: str) -> str:
    """A file name a harness can be handed: its last path part only, no control characters, at most 120
    characters, never empty, never "." or ".."."""
    n = _CONTROL.sub("", str(name or "")).replace("\\", "/").split("/")[-1].strip()
    if n in ("", ".", ".."):
        n = fallback
    if len(n) > 120:
        stem, dot, ext = n.rpartition(".")
        n = (stem[:110] + "." + ext[:8]) if dot and len(ext) <= 8 else n[:120]
    return n


def files_of(msg: dict) -> list[dict]:
    """The message's attachments as {kind, ref, uid, name, mime, size}: `ref` is Telegram's file_id (useful only
    with the bot's token), `size` what Telegram declares (checked again when fetched). A photo is its largest
    size. Stickers, locations, contacts and polls carry no file."""
    out = []
    for kind in FILE_KINDS + UNSUPPORTED_KINDS:
        f = msg.get(kind)
        if kind == "photo":
            sizes = [p for p in (f or []) if isinstance(p, dict) and p.get("file_id")]
            f = max(sizes, key=lambda p: (int(p.get("file_size") or 0), int(p.get("width") or 0)), default=None)
        if not isinstance(f, dict) or not f.get("file_id"):
            continue
        uid = str(f.get("file_unique_id") or "")
        mime = "image/jpeg" if kind == "photo" else str(f.get("mime_type") or "")
        fallback = f"{kind}-{uid[:8] or 'file'}{_DEFAULT_EXT.get(mime, '')}"
        out.append({"kind": kind, "ref": str(f["file_id"]), "uid": uid, "name": safe_name(f.get("file_name"), fallback),
                    "mime": mime, "size": int(f.get("file_size") or 0)})
    return out


async def get_file(token: str, file_id: str) -> dict:
    """getFile: {file_path, file_size}. FileFetchError (FILE_UNAVAILABLE) on any failure, its cause dropped."""
    try:
        r = await call(token, "getFile", {"file_id": file_id})
    except SendError as e:
        raise FileFetchError(FILE_UNAVAILABLE) from None
    path = str((r or {}).get("file_path") or "")
    if not _file_path_ok(path):
        raise FileFetchError(FILE_UNAVAILABLE)
    return {"file_path": path, "file_size": int((r or {}).get("file_size") or 0)}


async def download_file(token: str, file_path: str, limit: int = FILE_MAX_BYTES) -> bytes:
    """The file's bytes, streamed and cut at `limit` whatever its declared size: FileFetchError FILE_TOO_LARGE
    past it, FILE_UNAVAILABLE on any other failure. The URL holds the token: nothing of it is raised or logged."""
    if not token_bot_id(token) or not _file_path_ok(file_path):
        raise FileFetchError(FILE_UNAVAILABLE)
    got, size = [], 0
    try:
        async with _client().stream("GET", f"/file/bot{token}/{file_path}") as r:
            if r.status_code != 200:
                raise FileFetchError(FILE_UNAVAILABLE)
            declared = int(r.headers.get("content-length") or 0)
            if declared > limit:
                raise FileFetchError(FILE_TOO_LARGE)
            async for piece in r.aiter_bytes():
                size += len(piece)
                if size > limit:
                    raise FileFetchError(FILE_TOO_LARGE)
                got.append(piece)
    except FileFetchError:
        raise
    except Exception:  # noqa: BLE001 — a transport error's words and repr carry the URL, which carries the token
        raise FileFetchError(FILE_UNAVAILABLE) from None
    return b"".join(got)

