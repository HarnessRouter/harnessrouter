"""Harness Tag ← WhatsApp: a delivery from Meta, after the hook has checked it.

The hook (whatsapp_console) checks the signature and the account, keeps only the changes for the account's own
number, and hands the rest here. What starts nothing is counted and logged through drop().

Each message, oldest first by Meta's timestamp:
  admission (pairing, at most one prompt a day) → once per message (Meta resends for days, with duplicates) →
  results held for the window go first → too old: kept, not started, one note an hour → a Stop tap or the word
  `stop` → its conversation: a swipe-reply continues the task it names; else the running task takes it as a
  follow-up (✍), and after it ended a new conversation starts → the turn (turns.py; the ack comes with its begin)

Quick and idempotent: every message is stored create-only by its wamid and claimed once. A `failed` status Meta
reports for one of our messages is read only for its code, so the console can say replies aren't reaching people.
"""
from __future__ import annotations

import logging
import re
import time
from collections import Counter

from harness_tag import core, hooks, turns, whatsapp_outbound
from harness_tag import whatsapp_graph_api as wg

log = logging.getLogger("harness.tag")

STALE_AFTER_S = 3600                 # a message older than this is kept but not started
STALE_NOTE_EVERY_S = 3600            # the "I was offline" note, at most once an hour per person
WINDOW_S = 24 * 3600                 # Meta's reply window: past it nothing can be sent but a template
PAIRING_PROMPT_EVERY_S = 86400       # one pairing prompt a day per stranger
ENDED = (core.TASK_DONE, core.TASK_STOPPED, core.TASK_FAILED)

PAIR_TEXT = ("To use this number, ask the person who manages it to approve code {code}. "
             "The code works for one hour.")
STALE_NOTE = "I was offline when this arrived. Send it again if you still need it."
NOTHING_TO_STOP = "Nothing is running here."
STOP_WORD = "stop"
_TASK_ID = re.compile(r"ttask\.[0-9a-f-]{36}")    # core.task_id: only an id of ours is read from the store

#: Deliveries that started nothing, by why (no ids), as slack_inbound.DROPS.
DROPS: Counter = Counter()
DROP_LOG_EVERY_S = 60
_drop_logged: dict[tuple[str, str], float] = {}


def drop(account_id: str, kind: str) -> None:
    """A delivery, or a part of one, that started nothing. Counted, and logged at most once a minute per
    account and kind: the account id hashed and the kind, never the payload or anything from it, so a number that
    drops everything is told apart from a quiet one. Every WhatsApp drop goes through here."""
    DROPS[kind] += 1
    now = time.monotonic()
    key = (account_id, kind)
    if now - _drop_logged.get(key, float("-inf")) < DROP_LOG_EVERY_S:
        return
    if len(_drop_logged) >= 4096:                 # bounded: forget what is past its minute
        for k in [k for k, t in _drop_logged.items() if now - t >= DROP_LOG_EVERY_S]:
            del _drop_logged[k]
    _drop_logged[key] = now
    log.warning("tag: whatsapp dropped (%s) for h:%s, %d of this kind since start", kind, hooks.handle(account_id),
                DROPS[kind])


async def handle(account: dict, token: str, payload: dict) -> None:
    """One delivery's changes for the account's own number."""
    if account["status"] != "active":
        return
    _log_errors(payload)
    failed = wg.failed_statuses(payload)
    for code in sorted(set(failed)):
        # Meta took a message, then couldn't deliver it (e.g. 131047, past the window): no error on the send
        log.warning("tag: whatsapp message not delivered (Meta's status failed): %s", code)
    if failed:
        await whatsapp_outbound.reply_refused(account["id"], failed[-1])
    for m in wg.read_messages(payload):
        await _message(account, token, m)


def _log_errors(payload: dict) -> None:
    """Meta's `errors` entries in a delivery: logged by code, nothing else from them."""
    for entry in payload.get("entry") or []:
        for change in (entry.get("changes") or []) if isinstance(entry, dict) else []:
            value = change.get("value") if isinstance(change, dict) and isinstance(change.get("value"), dict) else {}
            for e in value.get("errors") or []:
                if isinstance(e, dict):
                    log.warning("tag: whatsapp delivery carried an error: %s", str(e.get("code") or "?")[:12])


def label_of(m: wg.Inbound) -> str:
    return m.name or (f"+{m.phone}" if m.phone else "WhatsApp user")


async def _say(account: dict, token: str, chat: str, text: str, quote: str = "", phone: str = "") -> None:
    """A reply in `chat`, at the number on the message it answers when there is one (whatsapp_outbound.address_of)."""
    try:
        to = await whatsapp_outbound.address_of(account["id"], chat, phone)
        await wg.send_text(token, account["external_account_id"], to, text, quote=quote or None)
    except wg.GraphError as e:
        log.warning("tag: whatsapp reply failed: %s %s", e.kind, e.code or "")
        if e.kind != wg.OUTSIDE_WINDOW:
            await whatsapp_outbound.reply_refused(account["id"], e.code)


async def _react(account: dict, token: str, chat: str, message_id: str, emoji: str, phone: str = "") -> None:
    try:
        to = await whatsapp_outbound.address_of(account["id"], chat, phone)
        await wg.react(token, account["external_account_id"], to, message_id, emoji)
    except wg.GraphError as e:
        log.info("tag: whatsapp reaction not set: %s", e.kind)


async def _message(account: dict, token: str, m: wg.Inbound) -> None:
    aid, chat, now = account["id"], m.sender, time.time()
    label = label_of(m)
    verdict = await core.admission(account, is_group=False, chat_id=chat, sender_id=chat, label=label, phone=m.phone)
    if verdict == core.PAIR:
        await _pair(account, token, m, label, now)
        return
    if verdict != core.ALLOW:
        drop(aid, "not admitted")
        return                                            # not stored: they were never let in
    if await core.get_message(aid, chat, m.message_id):
        drop(aid, "redelivered")
        return                                            # Meta resends: this message was read already

    at = m.at or now
    stale = now - at > STALE_AFTER_S
    stop_word = m.text.strip().rstrip(".!").lower() == STOP_WORD
    starts = not (stale or m.button or stop_word)
    key, ended = await thread_key_of(account, m)
    if starts and ended:
        key = await core.new_dm_thread(aid, chat)         # the last task ended: this message starts the next
    await core.store_message(aid, chat_id=chat, message_id=m.message_id, thread_key=key,
                             sender={"platform_id": chat, "label": label}, text=m.text, reply_to=m.quote, at=at,
                             skipped=stale)
    if not await core.claim_trigger(aid, chat, m.message_id):
        drop(aid, "redelivered")
        return

    if now - at < WINDOW_S:                               # the person wrote (or tapped): the window is open
        try:
            await whatsapp_outbound.deliver_held(account, chat)
        except Exception as e:  # noqa: BLE001 — what was held stays held for the next message; this one goes on
            log.warning("tag: whatsapp held results not sent: %s", core.err(e))

    if stale:
        drop(aid, "too old")
        await _note_stale(account, token, chat, m, at, now)
        return
    if m.button:
        await _tap(account, token, m)
        return
    if stop_word:
        stopped = False
        for task in await core.open_tasks(aid, chat):
            stopped = await turns.cancel(account, task) or stopped
        if not stopped:
            await _say(account, token, chat, NOTHING_TO_STOP, m.message_id, m.phone)
        return
    await _start(account, token, m, key)


async def _pair(account: dict, token: str, m: wg.Inbound, label: str, now: float) -> None:
    """A stranger: a pairing code, sent at most once a day. A message within the day gets nothing; with the
    account's waiting codes all taken, nothing either, and the prompt goes on their next message once one frees."""
    aid, chat = account["id"], m.sender
    peer = await core.get_peer(aid, "user", chat)
    if peer and peer["prompted_at"] and now - float(peer["prompted_at"]) < PAIRING_PROMPT_EVERY_S:
        drop(aid, "pairing, prompted today")
        return
    code = await core.request_pairing(aid, chat, label, phone=m.phone)
    if not code:
        drop(aid, "pairing, no code free")
        return
    drop(aid, "pairing")
    await _say(account, token, chat, PAIR_TEXT.format(code=code), phone=m.phone)
    await core.mark_prompted(aid, chat)


async def thread_key_of(account: dict, m: wg.Inbound) -> tuple[str, bool]:
    """The conversation a message belongs to, and whether its task has ended. A swipe-reply to a stored message
    continues that message's task, ended or not. Otherwise the chat's current conversation."""
    aid, chat = account["id"], m.sender
    if m.quote:
        parent = await core.get_message(aid, chat, m.quote)
        if parent and parent["thread_key"]:
            return parent["thread_key"], False
    key = (await core.get_chat(aid, chat))["dm_thread"]
    task = await core.get_task(core.task_id(aid, chat, key))
    return key, bool(task and task["status"] in ENDED)


async def _note_stale(account: dict, token: str, chat: str, m: wg.Inbound, at: float, now: float) -> None:
    """One note per outage: at most once an hour, and only while the message's own window is open."""
    if now - at >= WINDOW_S:
        return
    noted = (await core.get_chat(account["id"], chat))["stale_noted_at"]
    if noted and now - float(noted) < STALE_NOTE_EVERY_S:
        return
    await core.set_chat(account["id"], chat, stale_noted_at=now)
    await _say(account, token, chat, STALE_NOTE, m.message_id, m.phone)


async def _tap(account: dict, token: str, m: wg.Inbound) -> None:
    """A Stop button (`stop:<task id>`): that task's turn is cancelled if it still runs. A task that isn't running
    answers the tap as the word `stop` does with nothing running: WhatsApp can't take back the message the button is
    on, so the button stays after the answer, and a tap that changed nothing would look broken. Only a task
    of this account and this chat: a tap is the person's own, and the id in it is ours (whatsapp_outbound.stop_data);
    any other id gets no answer."""
    data, chat = m.button, m.sender
    if not data.startswith("stop:") or not _TASK_ID.fullmatch(data[5:]):
        drop(account["id"], "unknown button")
        return
    task = await core.get_task(data[5:])
    if not task or task["account_id"] != account["id"] or task["chat_id"] != chat:
        return
    if task["status"] != core.TASK_RUNNING:
        # by its status, not by cancel's answer: a running turn whose cancel failed, or with no response yet, still runs
        await _say(account, token, chat, NOTHING_TO_STOP, m.message_id, m.phone)
        return
    await turns.cancel(account, task)


async def _start(account: dict, token: str, m: wg.Inbound, key: str) -> None:
    """As Telegram's: a running task takes the message as a follow-up (✍), else a turn starts within the limits.
    No reaction on receipt: the port's begin sets the ack with the read receipt."""
    aid, chat = account["id"], m.sender
    binding = await core.binding_for(aid, chat)
    if not binding:
        drop(aid, "no binding")
        return
    task = await core.ensure_task(aid, chat, key, harness_id=binding["harness_id"], requester=chat)
    if task["status"] == core.TASK_RUNNING and not await core.take_over_stale(task["id"]):
        await core.mark_followup(task["id"])
        await _wait(account, token, m)
        return
    running = [t for t in await core.running_tasks(aid) if t["id"] != task["id"]]
    here = sum(1 for t in running if t["chat_id"] == chat)
    if here >= core.CHAT_MAX_RUNNING or len(running) >= core.ACCOUNT_MAX_RUNNING:
        drop(aid, "busy")
        await _say(account, token, chat, core.AT_CAPACITY, m.message_id, m.phone)
        return
    if not await core.start_turn(task["id"]):
        await core.mark_followup(task["id"])              # another delivery started it a moment ago
        await _wait(account, token, m)
        return
    if not await core.within_limits(aid, chat, task["id"]):
        await core.back_off_turn(task["id"])
        drop(aid, "busy")
        await _say(account, token, chat, core.AT_CAPACITY, m.message_id, m.phone)
        return
    await core.note_turn(task["id"], speaker=chat, trigger_message_id=m.message_id)
    turns.start(account, await core.get_task(task["id"]) or task)


async def _wait(account: dict, token: str, m: wg.Inbound) -> None:
    """A message that waits for the turn before it: ✍, settled by the port when a turn reads it or Stop ends that
    work. With the ack set to none, no reaction at all (whatsapp_outbound)."""
    await core.mark_queued(account["id"], m.sender, m.message_id)
    if account["settings"]["ack_reaction"]:
        await _react(account, token, m.sender, m.message_id, core.FOLLOWUP_REACTION, m.phone)
