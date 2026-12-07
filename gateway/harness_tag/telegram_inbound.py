"""Telegram → Harness Tag: one webhook update, from verified to a started turn.

  ignore (bots, channels, edits) → admission (pairing / group approval) → store the message with its thread →
  commands → trigger? (a DM, a mention, a reply to the bot) → once per message → the thread's task: running → a follow-up; else start a turn (turns.py)

Called by the public hook in telegram_console.py after the secret is checked. Quick and idempotent: Telegram
redelivers until it gets a 200, so a message is stored create-only and a trigger is claimed once.
"""
from __future__ import annotations

import asyncio
import logging
from collections import Counter

from harness_tag import store
from harness_tag import telegram_bot_api as tg
from harness_tag import core, telegram_outbound, turns  # noqa: F401 — telegram_outbound registers the port

log = logging.getLogger("harness.tag")

FOLLOWUP_REACTION = core.FOLLOWUP_REACTION
PAIR_TEXT = ("Hi! To talk with me, ask my owner to approve this code in their Publish settings: {code}\n"
             "It works for one hour. Your Telegram ID is {id}.")
PAIR_WAIT = "Your request is waiting for my owner's approval."
MIGRATED = "Telegram upgraded this group. I'm still set up here, so mention me as before."
MIGRATED_CUT = "Telegram upgraded this group, which cut off what I was working on. Please send it again."
GROUP_WAIT = "Thanks for adding me. I'll start helping here once my owner approves this group."
NEW_TEXT = "Starting a fresh conversation."
RESET_TEXT = "Done. The next message starts fresh."
NOTHING_TO_STOP = "Nothing is running here."
STOPPING = "Stopping…"
START_TEXT = "Hi! Send me a message and I'll get to work."

# How many turns may run at once, in one chat and for one bot, is core.CHAT_MAX_RUNNING and core.ACCOUNT_MAX_RUNNING:
# each turn is real spend, and follow-up turns (turns.py) count against them too.

# A supergroup the bot joins may be a group Telegram just upgraded: Telegram says the bot is in the new chat before
# the message that names the old one, so the waiting-for-approval line waits this long first.
JOIN_GREET_DELAY_S = 5.0
_PENDING: set = set()

#: Updates that started nothing, by why (no ids).
DROPS: Counter = Counter()


async def handle(account: dict, token: str, u: tg.Update) -> None:
    if account["status"] != "active":
        return
    if u.kind == tg.MEMBER:
        await _membership(account, token, u)
    elif u.kind == tg.CALLBACK:
        await _callback(account, token, u)
    elif u.kind == tg.MIGRATE:
        await _migrated(account, token, u)
    elif u.kind == tg.MESSAGE and u.sender and not u.sender.is_bot and (u.is_dm or u.is_group):
        await _message(account, token, u)


async def _say(token: str, u: tg.Update, text: str, *, reply: bool = True) -> None:
    try:
        await tg.send_message(token, u.chat_id, text, reply_to=u.message_id if reply else "",
                              topic_id=u.topic_id, html_mode=False)
    except tg.SendError as e:
        log.warning("tag: telegram %s failed: %s", e.method, e.kind)


async def _wait(token: str, account: dict, u: tg.Update) -> None:
    """A trigger that waits for the turn before it: ✍, settled when a turn reads it or Stop ends that work."""
    await core.mark_queued(account["id"], u.chat_id, u.message_id)
    await _react(token, u, FOLLOWUP_REACTION)


async def _react(token: str, u: tg.Update, emoji: str) -> None:
    try:
        await tg.set_reaction(token, u.chat_id, u.message_id, emoji)
    except tg.SendError as e:
        log.info("tag: reaction not set: %s", e.kind)


# ── membership ───────────────────────────────────────────────────────────────
async def _membership(account: dict, token: str, u: tg.Update) -> None:
    if not u.is_group:
        return
    if u.member_status in ("member", "administrator"):
        peer = await core.group_joined(account["id"], u.chat_id, u.chat_title)
        joined_now = u.member_old_status in ("left", "kicked", "")
        if joined_now and peer.get("state") == "pending" and account["settings"]["group_policy"] == "allowlist":
            if u.chat_type == "supergroup":
                _later(_greet_later(account, token, u, peer.get("created_at", "")))
            else:
                await _say(token, u, GROUP_WAIT, reply=False)
    elif u.member_status in ("left", "kicked"):
        await core.group_left(account["id"], u.chat_id)
        for task in await core.open_tasks(account["id"], u.chat_id):
            await turns.cancel(account, task)


def _later(coro) -> None:
    t = asyncio.get_running_loop().create_task(coro)
    _PENDING.add(t)
    t.add_done_callback(_PENDING.discard)


async def _greet_later(account: dict, token: str, u: tg.Update, created_at: str) -> None:
    """Say the group waits for approval, unless an upgrade meanwhile moved an older group onto this id: its record is
    then no longer the one this join made, and the group was told already."""
    await asyncio.sleep(JOIN_GREET_DELAY_S)
    try:
        peer = await core.get_peer(account["id"], "group", u.chat_id) or {}
        if peer.get("state") == "pending" and peer.get("created_at") == created_at:
            await _say(token, u, GROUP_WAIT, reply=False)
    except Exception as e:  # noqa: BLE001 — a greeting is a courtesy; nothing waits on it
        log.warning("tag: join greeting not sent: %s", core.err(e))


async def _migrated(account: dict, token: str, u: tg.Update) -> None:
    """A group upgraded to a supergroup. Only the service message in the new chat acts (it names the old
    id); the old chat's says the same. A group in use keeps working under its new id and is told so once: a
    redelivery finds the old records gone (group_migrated answers ""), and nothing runs twice."""
    if not u.migrate_from:
        return
    state = await core.group_migrated(account["id"], u.migrate_from, u.chat_id, u.chat_title,
                                      account["settings"]["history_limit"])
    cut = 0
    for task in await core.open_tasks(account["id"], u.migrate_from):
        if task["status"] == core.TASK_RUNNING:      # its answer can't reach the old id any more
            await turns.cancel(account, task)
            await core.finish_turn(task["id"], core.TASK_FAILED)
            cut += 1
    if state == "allowed":
        await _say(token, u, MIGRATED_CUT if cut else MIGRATED, reply=False)


# ── Stop ─────────────────────────────────────────────────────────────────────
async def _callback(account: dict, token: str, u: tg.Update) -> None:
    said = ""
    if u.callback_data.startswith("stop:"):
        task = await core.get_task(u.callback_data[5:])
        if task and task["account_id"] == account["id"] and task["chat_id"] == u.chat_id \
                and await _may_press(account, u):
            said = STOPPING if await turns.cancel(account, task) else NOTHING_TO_STOP
    try:
        await tg.answer_callback(token, u.callback_id, said)
    except tg.SendError as e:
        log.info("tag: callback not answered: %s", e.kind)


async def _may_press(account: dict, u: tg.Update) -> bool:
    """Who may stop work: whoever may make it work in this chat."""
    if not u.sender:
        return False
    return await core.admission(account, is_group=u.is_group, chat_id=u.chat_id, sender_id=u.sender.platform_id,
                                username=u.sender.username, label=u.sender.label) == core.ALLOW


# ── messages ─────────────────────────────────────────────────────────────────
async def thread_key_of(account: dict, u: tg.Update) -> str:
    """A DM: its current conversation. A forum topic: the topic. Otherwise the reply chain's root, found through
    the stored message replied to (Telegram gives one level), or the message itself when it starts a chain."""
    if u.is_dm:
        return (await core.get_chat(account["id"], u.chat_id))["dm_thread"]
    if u.topic_id:
        return f"topic:{u.topic_id}"
    if u.reply_to_message_id:
        parent = await store.value_map(core.message_id_of(account["id"], u.chat_id, u.reply_to_message_id)) or {}
        return str(parent.get("thread_key") or f"msg:{u.reply_to_message_id}")
    return f"msg:{u.message_id}"


async def _message(account: dict, token: str, u: tg.Update) -> None:
    sender_id = u.sender.platform_id
    verdict = await core.admission(account, is_group=u.is_group, chat_id=u.chat_id, sender_id=sender_id,
                                   username=u.sender.username, label=u.sender.label)
    if verdict == core.PAIR:
        DROPS["pairing"] += 1
        code = await core.request_pairing(account["id"], sender_id, u.sender.label, u.sender.username)
        await _say(token, u, PAIR_TEXT.format(code=code, id=sender_id) if code else PAIR_WAIT)
        return
    if verdict != core.ALLOW:
        DROPS["not_admitted"] += 1
        return                                            # not stored: the bot was never let in here

    sender = {"platform_id": sender_id, "label": u.sender.label}
    thread_key = await thread_key_of(account, u)
    await core.store_message(account["id"], chat_id=u.chat_id, message_id=u.message_id, thread_key=thread_key,
                             sender=sender, text=u.text, reply_to=u.reply_to_message_id, at=u.date or None,
                             files=u.files)

    if not (u.is_dm or u.mentioned or u.reply_to_bot or u.command):
        return
    binding = await core.binding_for(account["id"], u.chat_id)
    if not binding:
        DROPS["no_binding"] += 1
        return
    if not await core.claim_trigger(account["id"], u.chat_id, u.message_id):
        DROPS["redelivered"] += 1
        return                                            # a redelivery: this message already started its work
    if u.command and await _command(account, token, u, thread_key):
        return

    task = await core.ensure_task(account["id"], u.chat_id, thread_key, harness_id=binding["harness_id"],
                                  requester=sender_id)
    if task["status"] == core.TASK_RUNNING and not await core.take_over_stale(task["id"]):
        await core.mark_followup(task["id"])
        await _wait(token, account, u)
        return
    running = [t for t in await core.running_tasks(account["id"]) if t["id"] != task["id"]]
    here = sum(1 for t in running if t["chat_id"] == u.chat_id)
    if here >= core.CHAT_MAX_RUNNING or len(running) >= core.ACCOUNT_MAX_RUNNING:
        DROPS["busy"] += 1
        await _say(token, u, core.AT_CAPACITY)
        return
    if not await core.start_turn(task["id"]):
        await core.mark_followup(task["id"])              # another update started it a moment ago
        await _wait(token, account, u)
        return
    if not await core.within_limits(account["id"], u.chat_id, task["id"]):
        await core.back_off_turn(task["id"])
        DROPS["busy"] += 1
        await _say(token, u, core.AT_CAPACITY)
        return
    await core.note_turn(task["id"], speaker=sender_id, trigger_message_id=u.message_id)
    await _react(token, u, account["settings"]["ack_reaction"])
    turns.start(account, await core.get_task(task["id"]) or task)


async def _command(account: dict, token: str, u: tg.Update, thread_key: str) -> bool:
    """Handle a command; False lets the message go on as an ordinary request."""
    if u.command == "/start" and u.is_dm:
        await _say(token, u, START_TEXT, reply=False)
        return True
    if u.command == "/stop":
        stopped = False
        for task in await core.open_tasks(account["id"], u.chat_id):
            if task["thread_key"] == thread_key or u.is_dm or not (u.reply_to_message_id or u.topic_id):
                stopped = await turns.cancel(account, task) or stopped
        await _say(token, u, STOPPING if stopped else NOTHING_TO_STOP)
        return True
    if u.command in ("/new", "/reset"):
        for task in await core.open_tasks(account["id"], u.chat_id):
            await turns.cancel(account, task)
        await core.forget_sessions(account["id"], u.chat_id)
        if u.is_dm:
            await core.new_dm_thread(account["id"], u.chat_id)
        await _say(token, u, NEW_TEXT if u.command == "/new" else RESET_TEXT)
        return True
    return False
