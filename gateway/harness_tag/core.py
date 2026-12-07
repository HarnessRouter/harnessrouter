"""Harness Tag core: the records, admission, bindings and tasks, for every channel.

Nothing here knows a platform. A channel module turns its platform's updates into calls on this module.

Records (harness_tag/store.py, every value kept as text):

  TagAccount  tacc_<32 hex>    one bot account: status, policies
  TagBinding  tbind.<uuid5>    which harness answers for an account, '*' or one chat
  TagPeer     tpeer.<uuid5>    admission: a DM sender (a pairing code, or added ahead by ID, @username or phone
                               number) or a group (approval), never both at once
  TagChat     tchat.<uuid5>    one chat's own settings
  TagMessage  tmsg.<uuid5>     every message the bot saw in an admitted chat, kept MESSAGE_KEEP_DAYS, swept by its day
  TagTask     ttask.<uuid5>    one task = one harness session, keyed by the chat and its thread_key: a channel's own
                               conversation (MAIN_THREAD), each thread under it (a branch of it), a DM's conversation

Two values are compare-and-set guards: TagMessage.handled (a trigger runs once, however often the platform delivers
it; `q` while it waits for the turn before it, with the follow-up reaction on it) and TagTask.status (one turn of a
task at a time).

The bot token and the webhook secrets are not here: they live in the encrypted secret store, per account
(secret_name below, harness_tag/secret_store.py).

Every turn runs as the harness, with the access its developer gave it: the people in a chat are the harness's end
users, not members of the organization, so none is linked to a member.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
import uuid

from harness_tag import store
from harness_tag.store import ACCOUNT, BINDING, CHAT, MESSAGE, PEER, TASK  # noqa: F401 — the kinds, by name

log = logging.getLogger("harness.tag")

_NS = uuid.uuid5(uuid.NAMESPACE_URL, "harnessrouter/harness-tag")

CHANNELS = ("telegram", "slack", "whatsapp")
CONNECT_MODES = ("own_bot", "shared_app")
ACCOUNT_STATUSES = ("connecting", "active", "paused", "error")

# what the console may set on an account, the allowed values, and the default
SETTINGS = {
    "dm_policy": (("pairing", "allowlist", "open", "disabled"), "pairing"),
    "group_policy": (("allowlist", "open", "disabled"), "allowlist"),
    "member_edits": (("allow", "block"), "allow"),
}
HISTORY_LIMIT_DEFAULT, HISTORY_LIMIT_MAX = 50, 200
ACK_REACTION_DEFAULT = "👀"

# admission answers
ALLOW, DENY, PAIR = "allow", "deny", "pair"

PEER_KINDS = ("user", "group")
PEER_STATES = ("pending", "allowed", "blocked")

# DM pairing: 8 characters without look-alikes, one hour, at most three waiting
PAIRING_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PAIRING_LEN = 8
PAIRING_TTL_S = 3600
PAIRING_MAX_PENDING = 3

# a task's turn: idle / done / stopped / failed → running, and back when the turn ends
TASK_IDLE, TASK_RUNNING, TASK_DONE, TASK_STOPPED, TASK_FAILED = "idle", "running", "done", "stopped", "failed"
_TASK_STARTABLE = (TASK_IDLE, TASK_DONE, TASK_STOPPED, TASK_FAILED)

# a DM is one continuing conversation (one task, one session) until `/new` starts another
DM_THREAD = "dm"
# A channel is one continuing conversation too: its top-level messages, and the replies sent to the channel as well,
# are one task and one session for as long as the bot is there, and each turn gives it only what came since the last.
# It answers in the thread of the message that asked; a thread is its own task, a branch of this conversation from
# where its root sits in it (`points`), and what is said there stays there.
MAIN_THREAD = "main"


def thread_of_root(message_id: str) -> str:
    """The thread_key of the thread under a channel message: where the channel's conversation answers it."""
    return f"thread:{message_id}"


POINTS_KEPT = 50          # the channel conversation's latest turns a thread can branch from
# The framing is said on a conversation's first turn only, so its guard line is said again every this many turns: a
# long conversation gets compacted, and its summary can drop the line.
GUARD_EVERY = 25
# a running turn writes `beat` while it works; one silent this long was cut off (the server restarted mid-turn) and
# the next trigger takes the task over
STALE_TURN_S = 15 * 60

MESSAGE_KEEP_DAYS = 14
MESSAGE_KEEP_S = MESSAGE_KEEP_DAYS * 86400
MESSAGE_MAX_FILES = 10                  # a message's attachments kept (Telegram sends one per message; an album is several)
# The sweep: one day at a time, ids only, a page at most. A day with more waits for the next pass; a pass that
# missed days catches up within SWEEP_LOOKBACK_DAYS.
SWEEP_LOOKBACK_DAYS, SWEEP_PAGE, SWEEP_PACE_S = 7, 500, 0.0


class TagError(ValueError):
    """A request this module refuses. The text is written for the person who made it."""


def err(e: BaseException) -> str:
    """An error as the log may hold it: its type and the line that raised it, never its words. A store's or a
    platform's error can carry what it was asked, and that can name a person."""
    tb = e.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    where = f" at {os.path.basename(tb.tb_frame.f_code.co_filename)}:{tb.tb_lineno}" if tb is not None else ""
    return f"{type(e).__name__}{where}"


def _now() -> float:
    return time.time()


def ts(seconds: float) -> str:
    """A time as stored: whole seconds, ten digits, so stored times compare correctly as text."""
    return f"{int(seconds):010d}"


def _uid(prefix: str, *parts: str) -> str:
    return f"{prefix}.{uuid.uuid5(_NS, '|'.join(str(p) for p in parts))}"


def binding_id(account_id: str, peer: str) -> str:
    return _uid("tbind", account_id, peer)


def peer_id(account_id: str, kind: str, external_id: str) -> str:
    return _uid("tpeer", account_id, kind, external_id)


def chat_id_of(account_id: str, chat_id: str) -> str:
    return _uid("tchat", account_id, chat_id)


def message_id_of(account_id: str, chat_id: str, message_id: str) -> str:
    return _uid("tmsg", account_id, chat_id, message_id)


def task_id(account_id: str, chat_id: str, thread_key: str) -> str:
    return _uid("ttask", account_id, chat_id, thread_key)


def secret_name(account_id: str, name: str) -> str:
    """The name one of an account's secrets is kept under ('bot-token', 'webhook-secret', ...): [a-z0-9-] only."""
    return f"tag-{account_id.replace('_', '-')}-{name}"


# ── Accounts ─────────────────────────────────────────────────────────────────
_ACCOUNT_ID = re.compile(r"tacc_[0-9a-f]{32}")


def new_account_id() -> str:
    """`tacc_` and 32 hex: the only shape a hook's path admits (is_account_id)."""
    return f"tacc_{uuid.uuid4().hex}"


def is_account_id(aid: str) -> bool:
    return bool(_ACCOUNT_ID.fullmatch(str(aid or "")))


def _settings_of(raw) -> dict:
    try:
        stored = json.loads(raw) if isinstance(raw, str) and raw else (raw if isinstance(raw, dict) else {})
    except ValueError:
        stored = {}
    out = {k: (stored.get(k) if stored.get(k) in allowed else default) for k, (allowed, default) in SETTINGS.items()}
    try:
        out["history_limit"] = max(1, min(HISTORY_LIMIT_MAX, int(stored.get("history_limit", HISTORY_LIMIT_DEFAULT))))
    except (TypeError, ValueError):
        out["history_limit"] = HISTORY_LIMIT_DEFAULT
    out["ack_reaction"] = str(stored.get("ack_reaction", ACK_REACTION_DEFAULT))[:8]
    return out


def validate_settings(patch: dict) -> dict:
    """The settings a console request may set, checked. Unknown names and values are refused."""
    out: dict = {}
    for k, v in (patch or {}).items():
        if k in SETTINGS:
            if v not in SETTINGS[k][0]:
                raise TagError(f"{k} must be one of: {', '.join(SETTINGS[k][0])}.")
            out[k] = v
        elif k == "history_limit":
            try:
                n = int(v)
            except (TypeError, ValueError):
                raise TagError("history_limit must be a whole number.") from None
            if not 1 <= n <= HISTORY_LIMIT_MAX:
                raise TagError(f"history_limit must be between 1 and {HISTORY_LIMIT_MAX}.")
            out[k] = n
        elif k == "ack_reaction":
            if not isinstance(v, str) or len(v) > 8:
                raise TagError("ack_reaction must be one emoji, or empty for none.")
            out[k] = v
        else:
            raise TagError(f"{k} is not a setting of a chat connection.")
    return out


def _account_view(v: dict) -> dict:
    return {
        "id": str(v.get("id") or ""), "org_id": str(v.get("org_id") or ""),
        "workspace": str(v.get("workspace") or ""), "owner_member": str(v.get("owner_member") or ""),
        "channel": str(v.get("channel") or ""), "connect_mode": str(v.get("connect_mode") or "own_bot"),
        "external_account_id": str(v.get("external_account_id") or ""),
        "account_label": str(v.get("account_label") or ""), "status": str(v.get("status") or ""),
        "settings": _settings_of(v.get("settings")),
        "created_at": str(v.get("created_at") or ""), "updated_at": str(v.get("updated_at") or ""),
    }


async def create_account(*, org_id: str, owner_member: str, channel: str, external_account_id: str,
                         harness_id: str, account_label: str = "", workspace: str = "",
                         connect_mode: str = "own_bot", settings: dict | None = None) -> dict:
    """A new account in `connecting`, with its '*' binding to the harness. The caller checks the person may
    connect this harness, and that no other account holds this bot (find_account). `external_account_id` may be
    empty while the bot isn't known yet (a Slack app before its credentials); set_account_identity adds it."""
    if channel not in CHANNELS:
        raise TagError(f"{channel} is not a supported chat app.")
    if connect_mode not in CONNECT_MODES:
        raise TagError(f"connect_mode must be one of: {', '.join(CONNECT_MODES)}.")
    if not (org_id and owner_member and harness_id):
        raise TagError("An organization, an owner and a harness are all needed.")
    chosen = _for_channel(channel, validate_settings(settings or {}))
    aid, now = new_account_id(), ts(_now())
    props = {"org_id": org_id, "workspace": workspace, "owner_member": owner_member, "channel": channel,
             "connect_mode": connect_mode, "external_account_id": external_account_id,
             "account_label": account_label, "status": "connecting", "settings": json.dumps(chosen),
             "created_at": now, "updated_at": now}
    await store.create_vertex(ACCOUNT, aid, props)
    await set_binding(aid, harness_id)
    return _account_view({"id": aid, **props})


# What a channel keeps on its account beyond the shared view, by name (WhatsApp: the WhatsApp Business account, the
# name people see on the number, the stated use and its attestation, and the last reply Meta refused, until one goes:
# when and Meta's code). Written by that channel's own modules only.
ACCOUNT_EXTRA = ("waba_id", "display_name", "use_text", "attest_version", "attested_by", "attested_at",
                 "send_failed_at", "send_failed_code")
_ACCOUNT_PROPS = ("org_id", "workspace", "owner_member", "channel", "connect_mode", "external_account_id",
                  "account_label", "status", "settings", "created_at", "updated_at")       # create_account's


async def set_account_extra(account_id: str, **props) -> None:
    unknown = set(props) - set(ACCOUNT_EXTRA)
    if unknown:
        raise TagError(f"Not kept on a connection: {', '.join(sorted(unknown))}.")
    await store.set_props(ACCOUNT, account_id, {**{k: str(v) for k, v in props.items()}, "updated_at": ts(_now())})


async def account_extra(account_id: str) -> dict:
    v = await store.value_map(account_id) or {}
    return {k: str(v.get(k) or "") for k in ACCOUNT_EXTRA}


async def get_account(account_id: str) -> dict | None:
    """The account, or None: none by that id (never made, or disconnected and erased)."""
    v = await store.value_map(account_id) or {}
    if not v or v.get("label") != ACCOUNT:
        return None
    return _account_view({**v, "id": account_id})


async def find_account(channel: str, external_account_id: str) -> dict | None:
    """The account that holds this bot, if any: a bot backs one account at a time. An account with no bot yet
    holds none."""
    if not external_account_id:
        return None
    rows = await store.find(ACCOUNT, {"channel": channel, "external_account_id": external_account_id})
    return _account_view(rows[0]) if rows else None


async def set_account_identity(account_id: str, external_account_id: str, account_label: str) -> None:
    """The bot behind an account, once known (a Slack app's, when its credentials are saved)."""
    if not external_account_id:
        raise TagError("The bot is needed.")
    await store.set_props(ACCOUNT, account_id, {"external_account_id": external_account_id,
                                                "account_label": account_label, "updated_at": ts(_now())})


async def set_account_status(account_id: str, status: str) -> None:
    if status not in ACCOUNT_STATUSES:
        raise TagError(f"status must be one of: {', '.join(ACCOUNT_STATUSES)}.")
    await store.set_props(ACCOUNT, account_id, {"status": status, "updated_at": ts(_now())})


def _for_channel(channel: str, chosen: dict) -> dict:
    """What a channel doesn't offer. WhatsApp: no "anyone may message it": the number answers approved people only."""
    if channel == "whatsapp" and chosen.get("dm_policy") == "open":
        raise TagError("On WhatsApp only people you approve can message the number.")
    return chosen


async def update_settings(account_id: str, patch: dict) -> dict:
    """Merge checked settings into the account's and answer the result."""
    acct = await get_account(account_id)
    if not acct:
        raise TagError("This chat connection no longer exists.")
    merged = {**acct["settings"], **_for_channel(acct["channel"], validate_settings(patch))}
    await store.set_props(ACCOUNT, account_id, {"settings": json.dumps(merged), "updated_at": ts(_now())})
    return merged


# ── Bindings ─────────────────────────────────────────────────────────────────
def _binding_view(v: dict) -> dict:
    return {"id": str(v.get("id") or ""), "account_id": str(v.get("account_id") or ""),
            "peer": str(v.get("peer") or ""), "harness_id": str(v.get("harness_id") or "")}


async def set_binding(account_id: str, harness_id: str, peer: str = "*") -> dict:
    """Bind a harness for the account ('*') or one chat (a group's id, or a DM's: the sender's own)."""
    bid = binding_id(account_id, peer)
    props = {"account_id": account_id, "peer": peer, "harness_id": harness_id, "updated_at": ts(_now())}
    await store.upsert_vertex(BINDING, bid, props)
    return _binding_view({"id": bid, **props})


async def binding_for(account_id: str, chat_id: str) -> dict | None:
    """The binding that answers in this chat: the chat's own, else the account's '*'."""
    for peer in (chat_id, "*"):
        bid = binding_id(account_id, peer)
        v = await store.value_map(bid) or {}
        if v.get("harness_id"):
            return _binding_view({**v, "id": bid})
    return None


async def bindings_of(account_id: str) -> list[dict]:
    return [_binding_view(r) for r in await store.find(BINDING, {"account_id": account_id})]


async def delete_account(account_id: str) -> None:
    """Disconnect: everything Harness Tag kept for the account goes, at once: its bindings, the people and groups it
    let in, its chats' settings, its messages, its tasks and the account itself. A reconnect is a new account,
    approved afresh. The secrets and the platform's webhook are the caller's to clear first."""
    for label in (BINDING, PEER, CHAT, MESSAGE, TASK):
        while True:
            gone = await store.ids(label, {"account_id": account_id}, SWEEP_PAGE)
            for rid in gone:
                await store.drop(rid, label=label)
            if len(gone) < SWEEP_PAGE:
                break
    await store.drop(account_id, label=ACCOUNT)


async def harness_for(account_id: str, chat_id: str) -> str | None:
    """The harness that answers in this chat."""
    b = await binding_for(account_id, chat_id)
    return b["harness_id"] if b else None


async def accounts_for_harness(harness_id: str) -> list[dict]:
    """Every account bound to this harness (for the harness's chat connections)."""
    out, seen = [], set()
    for b in await store.find(BINDING, {"harness_id": harness_id}):
        aid = str(b.get("account_id") or "")
        if aid and aid not in seen:
            seen.add(aid)
            acct = await get_account(aid)
            if acct:
                out.append(acct)
    return out


# ── Admission ────────────────────────────────────────────────────────────────
def _peer_view(v: dict) -> dict:
    return {
        "id": str(v.get("id") or ""), "account_id": str(v.get("account_id") or ""),
        "kind": str(v.get("kind") or ""), "external_id": str(v.get("external_id") or ""),
        "title": str(v.get("title") or ""), "state": str(v.get("state") or ""),
        "blocked_reason": str(v.get("blocked_reason") or ""), "expires_at": str(v.get("expires_at") or ""),
        "decided_by": str(v.get("decided_by") or ""), "decided_at": str(v.get("decided_at") or ""),
        "username": str(v.get("username") or ""), "created_at": str(v.get("created_at") or ""),
        "phone": str(v.get("phone") or ""), "prompted_at": str(v.get("prompted_at") or ""),
    }


# Someone added ahead: a Telegram user ID, or an @username kept as its own record until that person's first direct
# message pins it to their ID. Telegram usernames are 5-32 letters, digits and underscores (a few collectible ones are
# 4), starting with a letter; IDs are positive numbers.
_USER_ID = re.compile(r"[1-9][0-9]{0,19}")
_USERNAME = re.compile(r"@?([A-Za-z][A-Za-z0-9_]{3,31})")
# a Slack member ID (Copy member ID in a profile): U… or, in an Enterprise organization, W…
_SLACK_MEMBER = re.compile(r"[UW][A-Z0-9]{6,20}")
_PHONE_PUNCTUATION = re.compile(r"[\s().-]")
_PHONE = re.compile(r"\+?([1-9][0-9]{7,14})")       # E.164: up to 15 digits, no leading 0
_BSUID = re.compile(r"[A-Z]{2}(?:\.ENT)?\.[A-Za-z0-9]{1,64}")   # WhatsApp's user id: "US.1349…", a parent "US.ENT.…"


def person_key(who: str, channel: str = "telegram") -> str:
    """How a person added ahead is kept. Telegram: their ID as given, or '@' and their username in lower case.
    Slack: their member ID (an email is resolved to one by the console first). WhatsApp: `tel:+` and their number's
    digits, matched against a sender's number; they're re-keyed to their WhatsApp user id (BSUID) once they write."""
    w = str(who or "").strip()
    if channel == "whatsapp":
        if _BSUID.fullmatch(w):
            return w                                          # someone who wrote: their BSUID, as admission keys them
        w = w[4:] if w.startswith("tel:+") else w             # already kept: the console's, then decide_peer's
        m = _PHONE.fullmatch(_PHONE_PUNCTUATION.sub("", w))
        if m and (w.startswith("+") or w[:1].isdigit()):
            return f"tel:+{m.group(1)}"
        raise TagError("Enter a phone number in international format, like +1 555 010 0001.")
    if channel == "slack":
        if _SLACK_MEMBER.fullmatch(w.upper()):
            return w.upper()
        raise TagError("Enter a Slack member ID (U…) or an email.")
    if _USER_ID.fullmatch(w):
        return w
    m = _USERNAME.fullmatch(w)
    if m:
        return "@" + m.group(1).lower()
    raise TagError("Enter a Telegram user ID (a number) or an @username.")


async def get_peer(account_id: str, kind: str, external_id: str) -> dict | None:
    pid = peer_id(account_id, kind, external_id)
    v = await store.value_map(pid) or {}
    return _peer_view({**v, "id": pid}) if v else None


async def list_peers(account_id: str, state: str | None = None) -> list[dict]:
    filters = {"account_id": account_id, **({"state": state} if state else {})}
    rows = await store.find(PEER, filters)
    return sorted((_peer_view(r) for r in rows), key=lambda p: p["created_at"])


async def admission(account: dict, *, is_group: bool, chat_id: str, sender_id: str, username: str = "",
                    label: str = "", phone: str = "") -> str:
    """ALLOW, DENY or PAIR for a message, from the account's policies and its admission records.

    A DM is admitted by its sender, a group by the group itself: a DM approval never opens a group, and a group's
    approval never opens a DM with any of its members. A DM sender someone added ahead by @username is admitted by
    it once, and from then on by their ID (_settle_username). A DM sender added ahead by ID gets their name (`label`)
    and username on their first message, so the console can show them.

    A person blocked by ID or by @username is refused everywhere, before any policy: in DMs and in approved groups,
    under `open` too. Blocking a person means the bot ignores them. An @username added ahead, allowed or blocked, is
    settled onto the sender's ID the first time they are seen, on any path, so it follows the person through a change
    of username and admits or refuses no one who takes the name later.

    WhatsApp: someone added ahead by phone number is kept as `tel:+<digits>` (person_key) and settled the same way
    onto the user id of the first sender whose number (`phone`, digits) it is."""
    s = account["settings"]
    key = ("@" + username.lstrip("@").lower()) if username else (f"tel:+{phone.lstrip('+')}" if phone else "")
    peer = await get_peer(account["id"], "user", sender_id) if sender_id else None
    ahead = await get_peer(account["id"], "user", key) if key else None
    if ahead and sender_id:
        peer, ahead = await _settle_username(account["id"], sender_id, peer, ahead, label), None
    if (peer and peer["state"] == "blocked") or (ahead and ahead["state"] == "blocked"):
        return DENY
    if peer and not is_group and account.get("channel") == "whatsapp":
        number = "+" + phone.lstrip("+") if phone else ""
        if peer["phone"] != number:             # replies go to it (whatsapp_outbound.address_of): never a stale one
            await store.set_props(PEER, peer["id"], {"phone": number})
    if is_group:
        policy = s["group_policy"]
        if policy == "disabled":
            return DENY
        if policy == "open":
            return ALLOW
        group = await get_peer(account["id"], "group", chat_id)
        return ALLOW if group and group["state"] == "allowed" else DENY
    policy = s["dm_policy"]
    if policy == "disabled":
        return DENY
    if peer and peer["state"] == "allowed":
        if not peer["title"] and label:
            await store.set_props(PEER, peer["id"], {"title": label, **_key_props(key)})
        return ALLOW
    if policy == "open":
        return ALLOW
    return PAIR if policy == "pairing" else DENY


def _key_props(key: str) -> dict:
    """What a person's added-ahead key says about them: an @username, or a phone number (tel:+…)."""
    if key.startswith("tel:+"):
        return {"phone": key[4:]}
    return {"username": key[1:]} if key.startswith("@") else {}


async def _settle_username(account_id: str, sender_id: str, peer: dict | None, ahead: dict, label: str = "") -> dict:
    """The first time the holder of an @username added ahead is seen: its decision moves to their ID, which never
    changes (a username can be given up and taken by someone else), and the @username record goes. A block wins: one
    on either record blocks the ID. Answers the ID's record.

    Not a compare-and-set: the ID's record is created only if absent and never written over a block, and the
    @username one is read again before it goes, so a block the owner places meanwhile stands."""
    pid, now, key = peer_id(account_id, "user", sender_id), ts(_now()), ahead["external_id"]
    src = peer if peer and peer["state"] == "blocked" else ahead
    decision = {"state": src["state"], "blocked_reason": src["blocked_reason"] if src["state"] == "blocked" else "",
                "pairing_code_hash": "", "decided_by": src["decided_by"], "decided_at": src["decided_at"] or now}
    if not peer:
        await store.create_vertex(PEER, pid, {"account_id": account_id, "kind": "user", "external_id": sender_id,
                                              "title": ahead["title"] or label or key, **_key_props(key),
                                              **decision, "created_at": ahead["created_at"] or now})
    else:
        fresh = await get_peer(account_id, "user", sender_id) or peer
        if fresh["state"] != "blocked" and fresh["state"] != decision["state"]:
            await store.set_props(PEER, pid, decision)
        if not fresh["title"] and (label or ahead["title"]):
            await store.set_props(PEER, pid, {"title": label or ahead["title"], **_key_props(key)})
    latest = await get_peer(account_id, "user", key)
    if latest and latest["state"] == "blocked" and decision["state"] != "blocked":
        await store.set_props(PEER, pid, {"state": "blocked", "blocked_reason": latest["blocked_reason"],
                                          "decided_by": latest["decided_by"], "decided_at": latest["decided_at"]})
    await store.drop(ahead["id"], label=PEER)
    return await get_peer(account_id, "user", sender_id) or {}


async def group_joined(account_id: str, chat_id: str, title: str) -> dict:
    """The bot was added to a group: it waits for the owner unless it is already decided. A group the owner blocked
    stays blocked; one the bot had left (or was removed from) waits again."""
    pid, now = peer_id(account_id, "group", chat_id), ts(_now())
    await store.create_vertex(PEER, pid, {"account_id": account_id, "kind": "group", "external_id": chat_id,
                                          "title": title, "state": "pending", "created_at": now})
    peer = await get_peer(account_id, "group", chat_id) or {}
    if peer.get("state") == "blocked" and peer.get("blocked_reason") == "left":
        await store.set_props(PEER, pid, {"state": "pending", "blocked_reason": "", "title": title, "created_at": now})
        peer = {**peer, "state": "pending", "blocked_reason": "", "title": title}
    elif title and peer.get("title") != title:
        await store.set_props(PEER, pid, {"title": title})
        peer = {**peer, "title": title}
    return peer


MOVED = "pre:"


async def group_migrated(account_id: str, old_id: str, new_id: str, title: str, keep: int) -> str:
    """Telegram upgraded a group and gave it a new id: what the owner decided for the old id, its own settings, its
    own harness and its last `keep` messages (what a new task's first turn reads) move to the new id, and the old
    records go. A decision already made on the new id stands. Answers the state the group now has ("" when the old id
    was never seen, or this ran already)."""
    old = await get_peer(account_id, "group", old_id)
    if not old:
        return ""
    new = await get_peer(account_id, "group", new_id)
    now = ts(_now())
    if not new or new["state"] == "pending":
        left = old["blocked_reason"] == "left"
        await store.upsert_vertex(PEER, peer_id(account_id, "group", new_id), {
            "account_id": account_id, "kind": "group", "external_id": new_id, "title": title or old["title"],
            "state": "pending" if left else old["state"], "blocked_reason": "" if left else old["blocked_reason"],
            "decided_by": "" if left else old["decided_by"], "decided_at": "" if left else old["decided_at"],
            "created_at": old["created_at"] or now})
    state = (await get_peer(account_id, "group", new_id) or {}).get("state", "")
    chat = await store.value_map(chat_id_of(account_id, old_id))
    if chat:
        await store.upsert_vertex(CHAT, chat_id_of(account_id, new_id),
                                  {**{k: v for k, v in chat.items() if k not in ("id", "label")},
                                   "chat_id": new_id, "updated_at": now})
        await store.drop(chat_id_of(account_id, old_id), label=CHAT)
    bound = await store.value_map(binding_id(account_id, old_id)) or {}
    if bound.get("harness_id"):
        await set_binding(account_id, str(bound["harness_id"]), peer=new_id)
        await store.drop(binding_id(account_id, old_id), label=BINDING)
    # A supergroup numbers its messages from 1 again, so a moved message keeps its old id and thread only under
    # "pre:": a new message with the same number is its own (otherwise it is taken for a redelivery).
    for m in await recent_messages(account_id, old_id, keep):
        at = float(m["ts"] or 0) or _now()
        mid = f"{MOVED}{m['message_id']}"
        await store.create_vertex(MESSAGE, message_id_of(account_id, new_id, mid), {
            "account_id": account_id, "chat_id": new_id, "message_id": mid, "thread_key": f"{MOVED}{m['thread_key']}",
            "sender_id": m["sender_id"], "sender_label": m["sender_label"], "text": m["text"],
            "reply_to": m["reply_to"], "handled": "1", "ts": m["ts"], "day": day_of(at),
            # its attachments, as store_message keeps them: a file's ref is the bot's own, so it is still fetched
            **({"files": json.dumps(m["files"][:MESSAGE_MAX_FILES])} if m["files"] else {})})
    await store.drop(old["id"], label=PEER)
    return state


async def group_left(account_id: str, chat_id: str) -> None:
    """The bot left or was removed: the group is closed until it is added again."""
    if await get_peer(account_id, "group", chat_id):
        await store.set_props(PEER, peer_id(account_id, "group", chat_id),
                              {"state": "blocked", "blocked_reason": "left", "decided_at": ts(_now())})


def _code_hash(account_id: str, code: str) -> str:
    return hashlib.sha256(f"{account_id}|{code.strip().upper()}".encode()).hexdigest()


def new_pairing_code() -> str:
    return "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(PAIRING_LEN))


async def request_pairing(account_id: str, sender_id: str, label: str, username: str = "",
                          phone: str = "") -> str | None:
    """A pairing code for an unknown DM sender, or None when no new code is given: the sender already has one
    waiting, or the account has PAIRING_MAX_PENDING waiting. Only the code's hash is kept, so the code itself exists
    in this answer and in the message to the sender, nowhere else."""
    now = _now()
    waiting = [p for p in await list_peers(account_id, "pending")
               if p["kind"] == "user" and p["expires_at"] and int(p["expires_at"]) > now]
    if any(p["external_id"] == sender_id for p in waiting) or len(waiting) >= PAIRING_MAX_PENDING:
        return None
    code = new_pairing_code()
    await store.upsert_vertex(PEER, peer_id(account_id, "user", sender_id), {
        "account_id": account_id, "kind": "user", "external_id": sender_id, "title": label,
        "username": username.lstrip("@").lower(), **({"phone": "+" + phone.lstrip("+")} if phone else {}),
        "state": "pending", "pairing_code_hash": _code_hash(account_id, code),
        "expires_at": ts(now + PAIRING_TTL_S), "created_at": ts(now)})
    return code


async def mark_prompted(account_id: str, sender_id: str) -> None:
    """WhatsApp sends a stranger the pairing prompt at most once a day: when it last went."""
    await store.set_props(PEER, peer_id(account_id, "user", sender_id), {"prompted_at": ts(_now())})


async def approve_pairing(account_id: str, code: str, decided_by: str) -> dict:
    """The owner enters a code: the sender who was given it is admitted to DMs."""
    want, now = _code_hash(account_id, code), _now()
    for p in await list_peers(account_id, "pending"):
        if p["kind"] != "user":
            continue
        v = await store.value_map(p["id"]) or {}
        if v.get("pairing_code_hash") == want:
            if not p["expires_at"] or int(p["expires_at"]) <= now:
                raise TagError("That code has expired. Ask the person to message the bot again for a new one.")
            await store.set_props(PEER, p["id"], {"state": "allowed", "pairing_code_hash": "",
                                                  "decided_by": decided_by, "decided_at": ts(now)})
            return {**p, "state": "allowed", "decided_by": decided_by}
    raise TagError("No one is waiting with that code.")


# A number added ahead is settled onto the user id of the first sender with that number, and a block on either record
# wins (_settle_username). So allowing the number of someone already blocked would show them as allowed and waiting,
# then change nothing and disappear on their next message: it is refused, with the way that works.
BLOCKED_NUMBER = "You blocked the person with this number. Choose Allow beside them in the list instead."


async def _blocked_number(account_id: str, phone: str) -> bool:
    """Whether someone blocked here last wrote from this number (`+` and digits, as admission keeps it on them)."""
    return any(p["kind"] == "user" and p["phone"] == phone for p in await list_peers(account_id, "blocked"))


async def decide_peer(account_id: str, kind: str, external_id: str, state: str, decided_by: str,
                      title: str = "", channel: str = "telegram") -> dict:
    """The owner allows or blocks a DM sender or a group, also one never seen: a person added ahead by their
    Telegram ID or @username, their Slack member ID, or their phone number (person_key)."""
    if kind not in PEER_KINDS:
        raise TagError("kind must be user or group.")
    if state not in ("allowed", "blocked"):
        raise TagError("state must be allowed or blocked.")
    if kind == "user":
        external_id = person_key(external_id, channel)
        if state == "allowed" and external_id.startswith("tel:+") and await _blocked_number(account_id, external_id[4:]):
            raise TagError(BLOCKED_NUMBER)
    pid, now = peer_id(account_id, kind, external_id), ts(_now())
    props = {"account_id": account_id, "kind": kind, "external_id": external_id, "state": state,
             "blocked_reason": "owner" if state == "blocked" else "", "pairing_code_hash": "",
             "decided_by": decided_by, "decided_at": now}
    if not await store.value_map(pid):
        props["created_at"] = now
    if title:
        props["title"] = title
    await store.upsert_vertex(PEER, pid, props)
    return await get_peer(account_id, kind, external_id) or {}


# ── Chats ────────────────────────────────────────────────────────────────────
async def get_chat(account_id: str, chat_id: str) -> dict:
    v = await store.value_map(chat_id_of(account_id, chat_id)) or {}
    return {"account_id": account_id, "chat_id": chat_id, "ambient": v.get("ambient") == "true",
            "muted_until": str(v.get("muted_until") or ""), "chat_notes": str(v.get("chat_notes") or ""),
            "dm_thread": str(v.get("dm_thread") or DM_THREAD), "stale_noted_at": str(v.get("stale_noted_at") or "")}


async def set_chat(account_id: str, chat_id: str, **fields) -> dict:
    props: dict = {"account_id": account_id, "chat_id": chat_id, "updated_at": ts(_now())}
    if "ambient" in fields:
        props["ambient"] = bool(fields["ambient"])
    if "muted_until" in fields:
        props["muted_until"] = ts(fields["muted_until"]) if fields["muted_until"] else ""
    if "chat_notes" in fields:
        props["chat_notes"] = str(fields["chat_notes"] or "")[:4000]
    if "dm_thread" in fields:
        props["dm_thread"] = str(fields["dm_thread"])
    if "stale_noted_at" in fields:
        props["stale_noted_at"] = ts(fields["stale_noted_at"])
    await store.upsert_vertex(CHAT, chat_id_of(account_id, chat_id), props)
    return await get_chat(account_id, chat_id)


async def new_dm_thread(account_id: str, chat_id: str) -> str:
    """`/new` in a DM: the next message starts a fresh conversation (a new task, a new session)."""
    key = f"{DM_THREAD}:{int(_now() * 1000)}"
    await set_chat(account_id, chat_id, dm_thread=key)
    return key


# ── Messages (kept as they came, never rewritten) ────────────────────────────
async def store_message(account_id: str, *, chat_id: str, message_id: str, thread_key: str, sender: dict,
                        text: str, reply_to: str = "", at: float | None = None, files: list | None = None,
                        skipped: bool = False) -> str:
    """Keep one message the bot saw. Create-only, so a redelivered update changes nothing. `files`: its attachments
    as the channel describes them ({kind, ref, name, mime, size}); fetched only when a turn reads it."""
    mid = message_id_of(account_id, chat_id, message_id)
    props = {
        "account_id": account_id, "chat_id": chat_id, "message_id": message_id, "thread_key": thread_key,
        "sender_id": str(sender.get("platform_id") or ""), "sender_label": str(sender.get("label") or ""),
        "text": text or "", "reply_to": reply_to or "",
        "handled": "0", "ts": ts(at if at is not None else _now()), "day": day_of(at if at is not None else _now())}
    if files:
        props["files"] = json.dumps(files[:MESSAGE_MAX_FILES])
    if skipped:
        props["skipped"] = "1"           # stored but never started: it arrived too late (WhatsApp)
    await store.create_vertex(MESSAGE, mid, props)
    return mid


def _files_of(v: dict) -> list[dict]:
    try:
        out = json.loads(v.get("files") or "[]")
    except (TypeError, ValueError):
        return []
    return [f for f in out if isinstance(f, dict)] if isinstance(out, list) else []


def day_of(seconds: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(seconds))


# A trigger that came while its conversation was busy waits for the turn before it, with ✍ on it (FOLLOWUP_REACTION).
# Its `handled` is QUEUED until the reaction is settled: ✍ becomes the ack when a turn reads it, and goes when Stop ends
# the work it waited for (it is answered only once someone writes again).
FOLLOWUP_REACTION = "✍"
QUEUED = "q"


async def mark_queued(account_id: str, chat_id: str, message_id: str) -> None:
    """A claimed trigger (claim_trigger) that waits: called where it gets ✍."""
    await store.claim(MESSAGE, message_id_of(account_id, chat_id, message_id), "handled", "1", QUEUED)


async def take_queued(account_id: str, chat_id: str, message_ids: list[str]) -> list[str]:
    """Of these waiting messages, the ones this caller settles: each is taken once, whoever else reads it."""
    return [m for m in message_ids
            if await store.claim(MESSAGE, message_id_of(account_id, chat_id, m), "handled", QUEUED, "1")]


async def claim_trigger(account_id: str, chat_id: str, message_id: str) -> bool:
    """True exactly once per message: the platform redelivers, and a trigger must start one turn."""
    return await store.claim(MESSAGE, message_id_of(account_id, chat_id, message_id), "handled", "0", "1")


async def get_message(account_id: str, chat_id: str, message_id: str) -> dict | None:
    """One stored message, or None (never seen, or swept)."""
    v = await store.value_map(message_id_of(account_id, chat_id, message_id)) or {}
    return _message_view(v) if v.get("message_id") else None


def _message_view(v: dict) -> dict:
    return {"message_id": str(v.get("message_id") or ""), "thread_key": str(v.get("thread_key") or ""),
            "sender_id": str(v.get("sender_id") or ""), "sender_label": str(v.get("sender_label") or ""),
            "text": str(v.get("text") or ""), "files": _files_of(v),
            "reply_to": str(v.get("reply_to") or ""), "ts": str(v.get("ts") or ""),
            "queued": v.get("handled") == QUEUED}


async def messages_between(account_id: str, chat_id: str, after: float, upto: float | None = None,
                           thread_key: str | None = None) -> list[dict]:
    """A chat's messages after `after` and up to `upto`, oldest first; one thread's only, if named."""
    filters = {"account_id": account_id, "chat_id": chat_id, **({"thread_key": thread_key} if thread_key else {})}
    rows = await store.find_range(MESSAGE, filters, "ts", ts(after), ts(upto if upto is not None else _now() + 60))
    return sorted((_message_view(r) for r in rows), key=lambda m: (m["ts"], m["message_id"]))


async def recent_messages(account_id: str, chat_id: str, limit: int, before: float | None = None,
                          where=None) -> list[dict]:
    """The last `limit` messages of a chat that are still kept, oldest first (a task's first turn); only those `where`
    accepts, if given, before the limit is taken."""
    base = before if before is not None else _now()
    rows = await messages_between(account_id, chat_id, base - MESSAGE_KEEP_S, before)
    if where is not None:
        rows = [m for m in rows if where(m)]
    return rows[-limit:] if limit > 0 else []


async def sweep_messages(now: float | None = None) -> int:
    """Drop every account's messages past MESSAGE_KEEP_DAYS, by id, a day at a time. Answers how many."""
    now = now if now is not None else _now()
    gone = 0
    for back in range(1, SWEEP_LOOKBACK_DAYS + 1):
        for mid in await store.ids(MESSAGE, {"day": day_of(now - (MESSAGE_KEEP_DAYS + back) * 86400)}, SWEEP_PAGE):
            await store.drop(mid, label=MESSAGE)
            gone += 1
            await asyncio.sleep(SWEEP_PACE_S)
    return gone


# ── Tasks ────────────────────────────────────────────────────────────────────
def _task_view(v: dict) -> dict:
    def _f(k):
        try:
            return float(v.get(k) or 0)
        except (TypeError, ValueError):
            return 0.0
    return {
        "id": str(v.get("id") or ""), "account_id": str(v.get("account_id") or ""),
        "chat_id": str(v.get("chat_id") or ""), "thread_key": str(v.get("thread_key") or ""),
        "harness_id": str(v.get("harness_id") or ""), "session_id": str(v.get("session_id") or ""),
        "response_id": str(v.get("response_id") or ""), "status": str(v.get("status") or ""),
        "progress_message_id": str(v.get("progress_message_id") or ""), "requester": str(v.get("requester") or ""),
        "followup": v.get("followup") == "1", "last_turn_at": str(v.get("last_turn_at") or ""),
        "speaker": str(v.get("speaker") or ""),
        "seen_upto": str(v.get("seen_upto") or ""), "seen_ids": str(v.get("seen_ids") or ""), "beat": str(v.get("beat") or ""),
        "trigger_message_id": str(v.get("trigger_message_id") or ""),
        "next_trigger": str(v.get("next_trigger") or ""),
        "root": str(v.get("root") or ""), "points": str(v.get("points") or ""),
        "cost_usd": _f("cost_usd"),
        "held": _held_of(v), "undelivered_at": str(v.get("undelivered_at") or ""),
        "created_at": str(v.get("created_at") or ""),
    }


async def get_task(tid: str) -> dict | None:
    v = await store.value_map(tid) or {}
    return _task_view({**v, "id": tid}) if v and v.get("label") == TASK else None


async def ensure_task(account_id: str, chat_id: str, thread_key: str, *, harness_id: str, requester: str,
                      root: str = "") -> dict:
    """The task of this thread, made `idle` the first time. An existing task is left as it is. `root`: a channel
    thread's root message, which makes its first turn a branch of the channel's conversation (MAIN_THREAD)."""
    tid = task_id(account_id, chat_id, thread_key)
    props = {"account_id": account_id, "chat_id": chat_id, "thread_key": thread_key, "harness_id": harness_id,
             "requester": requester, "status": TASK_IDLE, "followup": "0", "created_at": ts(_now())}
    if root:
        props["root"] = root
    await store.create_vertex(TASK, tid, props)
    return await get_task(tid) or {}


def points_of(task: dict | None) -> list[dict]:
    """The channel conversation's turns a thread can branch from, oldest first: each {rid, upto, last, trigger, n}, the
    response, the last message it had read (its ts and id), the message it answered, and which turn of the
    conversation it was (a branch's turns go on from its point's)."""
    try:
        out = json.loads((task or {}).get("points") or "[]")
    except (TypeError, ValueError):
        return []
    return [p for p in out if isinstance(p, dict) and p.get("rid")] if isinstance(out, list) else []


def turns_of(task: dict | None) -> int:
    """How many turns the task's conversation has had, as its last point says (points without `n` count one each);
    0 when it has none."""
    points = points_of(task)
    return int(points[-1].get("n") or len(points)) if points else 0


async def add_point(tid: str, *, rid: str, upto: str, last: str, trigger: str, n: int | None = None) -> None:
    """A finished turn of a group conversation, kept as a point a thread can branch from (the channel's) and as its
    count of turns (`n`, the next after the last when not given). One turn of a task runs at a time (its status), so
    this read and write never race another turn's."""
    task = await get_task(tid)
    n = turns_of(task) + 1 if n is None else n
    kept = (points_of(task) + [{"rid": rid, "upto": upto, "last": last, "trigger": trigger, "n": n}])[-POINTS_KEPT:]
    await store.set_props(TASK, tid, {"points": json.dumps(kept, separators=(",", ":"))})


async def main_answers(account_id: str, chat_id: str, root: str) -> str:
    """Whether the channel's conversation answered `root` in its thread: "running" while that turn works, "done" once
    it has, '' when it never did."""
    main = await get_task(task_id(account_id, chat_id, MAIN_THREAD))
    if not main or not root:
        return ""
    if main["status"] == TASK_RUNNING and main["trigger_message_id"] == root:
        return "running"
    return "done" if any(p.get("trigger") == root for p in points_of(main)) else ""


async def start_turn(tid: str) -> bool:
    """Move the task to `running`. False when a turn is already running: the caller then marks a follow-up
    (mark_followup) instead of starting a second turn on the same session."""
    for was in _TASK_STARTABLE:
        if await store.claim(TASK, tid, "status", was, TASK_RUNNING):
            await store.set_props(TASK, tid, {"followup": "0", "beat": ts(_now())})
            return True
    return False


CHAT_MAX_RUNNING = 2       # turns running at once in one chat
ACCOUNT_MAX_RUNNING = 5    # and for one bot
AT_CAPACITY = "I'm working on as many requests as I can right now. Send your message again in a few minutes."


async def within_limits(account_id: str, chat_id: str, tid: str) -> bool:
    """Whether a turn that has just started (start_turn) may go on: the others running leave room in its chat
    (CHAT_MAX_RUNNING) and its bot (ACCOUNT_MAX_RUNNING). A new message's turn and a follow-up turn both ask. Counting
    after the start, not before, is what holds the limits in a burst (Telegram delivers over many connections at
    once): each starter writes before it counts, so a later starter always sees an earlier one and none overshoots.
    Turns started at the same instant may each see the others and all step back; each is told to send again."""
    others = [t for t in await running_tasks(account_id) if t["id"] != tid]
    here = sum(1 for t in others if t["chat_id"] == chat_id)
    return here < CHAT_MAX_RUNNING and len(others) < ACCOUNT_MAX_RUNNING


async def back_off_turn(tid: str) -> bool:
    """Undo start_turn for a turn that found itself over a limit before it did anything: idle again. A message that
    came in between was marked a follow-up and got the follow-up reaction; the turn it was waiting for won't run, so
    the mark is cleared and the caller's busy reply, posted in the same thread, answers it too."""
    if not await store.claim(TASK, tid, "status", TASK_RUNNING, TASK_IDLE):
        return False
    await store.set_props(TASK, tid, {"followup": "0"})
    return True


async def take_over_stale(tid: str) -> bool:
    """A task left `running` by a turn that went silent (STALE_TURN_S without a beat) is ended `failed`, so the caller
    can start it again. One caller wins (the compare-and-set on status)."""
    task = await get_task(tid)
    if not task or task["status"] != TASK_RUNNING:
        return False
    if task["beat"] and _now() - int(task["beat"]) < STALE_TURN_S:
        return False
    return await store.claim(TASK, tid, "status", TASK_RUNNING, TASK_FAILED)


STALE_PAGE = 200


async def stale_tasks(now: float | None = None) -> list[dict]:
    """Tasks still `running` whose turn has written no beat for STALE_TURN_S: their turn is gone. Ids only, then each
    task; at most STALE_PAGE a pass."""
    now = now if now is not None else _now()
    out = []
    for tid in await store.ids(TASK, {"status": TASK_RUNNING}, STALE_PAGE):
        t = await get_task(tid)
        if t and t["status"] == TASK_RUNNING and (not t["beat"] or now - int(t["beat"]) >= STALE_TURN_S):
            out.append(t)
    return out


async def mark_followup(tid: str) -> None:
    await store.set_props(TASK, tid, {"followup": "1"})


async def note_turn(tid: str, **fields) -> None:
    """What a running turn learns as it goes: its response_id (for Stop), its progress message, its session, who asked
    (the speaker's platform id), the last message it has read (seen_upto: the next turn reads what came after;
    seen_ids: the messages of seen_upto's own second it was given, which the next turn's read of that second leaves
    out), the message that triggered it, the one a follow-up of a channel's conversation answers (next_trigger: the
    mention that came while it worked), and that it is still alive (beat)."""
    allowed = {k: v for k, v in fields.items()
               if k in ("response_id", "progress_message_id", "session_id", "speaker", "seen_upto", "seen_ids",
                        "trigger_message_id", "next_trigger", "beat")}
    if allowed:
        await store.set_props(TASK, tid, allowed)


async def finish_turn(tid: str, status: str, *, session_id: str = "", turn_cost_usd: float = 0.0) -> bool:
    """End the running turn as done / stopped / failed, add its cost, and answer whether a follow-up arrived
    meanwhile (then the caller starts the next turn with the messages since last_turn_at)."""
    if status not in (TASK_DONE, TASK_STOPPED, TASK_FAILED):
        raise TagError("A turn ends done, stopped or failed.")
    task = await get_task(tid)
    if not task:
        return False
    now = _now()
    props = {"cost_usd": f"{task['cost_usd'] + max(0.0, turn_cost_usd):.6f}", "last_turn_at": ts(now),
             "response_id": ""}
    if session_id:
        props["session_id"] = session_id
    await store.set_props(TASK, tid, props)
    await store.claim(TASK, tid, "status", TASK_RUNNING, status)
    return task["followup"]


async def forget_sessions(account_id: str, chat_id: str) -> None:
    """`/new`, `/reset`: every task of the chat starts its next turn in a fresh session, and no thread branches from
    the conversation that was."""
    for r in await store.find(TASK, {"account_id": account_id, "chat_id": chat_id}):
        await store.set_props(TASK, str(r.get("id")), {"session_id": "", "seen_upto": "", "points": ""})


async def running_tasks(account_id: str) -> list[dict]:
    """The account's turns running now, in every chat."""
    return [_task_view(r) for r in await store.find(TASK, {"account_id": account_id, "status": TASK_RUNNING})]


async def open_tasks(account_id: str, chat_id: str) -> list[dict]:
    rows = await store.find(TASK, {"account_id": account_id, "chat_id": chat_id})
    return [t for t in (_task_view(r) for r in rows) if t["status"] in (TASK_IDLE, TASK_RUNNING)]


# ── Held results (a channel with a reply window: WhatsApp) ───────────────────
# A result the platform refused because the person's reply window had closed waits on its task for their next
# message: `held` is {parts, reaction, on, trigger, at}, the text still to send, the closing reaction and the messages
# it goes on, the message the first part quotes, and when it was held; `held_day` is what the sweep pages by. The
# task's status is left to turns.py: a held result is not a turn, and the conversation goes on as soon as the person
# writes. Past HOLD_DAYS the sweep drops it and marks `undelivered_at`.
HOLD_DAYS = MESSAGE_KEEP_DAYS


def _held_of(v: dict) -> dict:
    try:
        out = json.loads(v.get("held") or "{}")
    except (TypeError, ValueError):
        return {}
    return out if isinstance(out, dict) and out.get("parts") else {}


async def hold_result(tid: str, *, parts: list[str], reaction: str, on: list[str], trigger: str) -> None:
    """Keep what couldn't be sent for the person's next message. A second hold on the same task (a later turn's) adds
    its parts after the first's; the latest closing reaction wins, on every message either was for."""
    task = await get_task(tid)
    if not task or not parts:
        return
    was = task["held"]
    now = _now()
    held = {"parts": (was.get("parts") or []) + list(parts), "reaction": reaction,
            "on": list(dict.fromkeys((was.get("on") or []) + list(on))), "trigger": was.get("trigger") or trigger,
            "at": was.get("at") or ts(now)}
    await store.set_props(TASK, tid, {"held": json.dumps(held, ensure_ascii=False, separators=(",", ":")),
                                      "held_day": day_of(int(held["at"])), "undelivered_at": ""})


async def held_tasks(account_id: str, chat_id: str) -> list[dict]:
    """The chat's tasks with a result waiting, oldest hold first."""
    rows = [_task_view(r) for r in await store.find(TASK, {"account_id": account_id, "chat_id": chat_id})]
    return sorted((t for t in rows if t["held"]), key=lambda t: str(t["held"].get("at") or ""))


async def take_held(tid: str) -> dict:
    """The task's held result, cleared before it is sent, so a second message arriving meanwhile finds nothing to
    send again. Not a compare-and-set: two of the person's messages read in the same instant could both take it."""
    task = await get_task(tid)
    held = (task or {}).get("held") or {}
    if held:
        await store.set_props(TASK, tid, {"held": "", "held_day": ""})
    return held


async def sweep_held(now: float | None = None) -> int:
    """Drop results held past HOLD_DAYS, a day at a time (sweep_messages' pattern); each task shows `undelivered_at`.
    Answers how many."""
    now = now if now is not None else _now()
    gone = 0
    for back in range(1, SWEEP_LOOKBACK_DAYS + 1):
        for tid in await store.ids(TASK, {"held_day": day_of(now - (HOLD_DAYS + back) * 86400)}, SWEEP_PAGE):
            await store.set_props(TASK, tid, {"held": "", "held_day": "", "undelivered_at": ts(now)})
            gone += 1
            await asyncio.sleep(SWEEP_PACE_S)
    return gone
