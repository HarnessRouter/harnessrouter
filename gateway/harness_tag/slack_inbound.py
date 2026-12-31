"""Slack → Harness Tag: one verified event, from the hook to a started turn.

  ignore (bots, Slackbot, edits, other workspaces) → admission (pairing / channel approval) → store the message with
  its thread → a word command? → trigger? (a DM, a mention, a reply in a thread the bot is in) → once per message →
  its task: running → a follow-up; else start a turn (turns.py)

A channel is one conversation: a mention at its top level is a turn of the channel's own task
(core.MAIN_THREAD), answered in the mention's thread. A thread is its own task, a branch of the channel's conversation
from where its root sits (turns._branch_plan); a reply there that is also sent to the channel is the channel's too.

Called by the public hooks in slack_console.py once the signature is checked and the account is active.
Quick and idempotent: Slack resends an event it got no answer to within 3 seconds, so what is stored is create-only,
a trigger is claimed once per message `ts`, and a channel is greeted only when it starts waiting. No event_id is
kept: those three already make a resend do nothing.
"""
from __future__ import annotations

import logging
import re
import time
from collections import Counter

from harness_tag import hooks
from harness_tag import slack_web_api as sl
from harness_tag import core, slack_outbound, turns  # noqa: F401 — slack_outbound registers the port
from harness_tag.slack_outbound import STOP_ACTION

log = logging.getLogger("harness.tag")

FOLLOWUP_REACTION = core.FOLLOWUP_REACTION
PAIR_TEXT = ("Hi! To talk with me, ask my owner to approve this code in their Publish settings: {code}\n"
             "It works for one hour. Your Slack member ID is {id}.")
PAIR_WAIT = "Your request is waiting for my owner's approval."
CHANNEL_WAIT = "Thanks for adding me. I'll start helping here once my owner approves this channel."
NEW_TEXT = "Starting a fresh conversation."
RESET_TEXT = "Done. The next message starts fresh."
NOTHING_TO_STOP = "Nothing is running here."
STOPPING = "Stopping…"

# Slack has no bot commands without registering slash commands (a "/" the app didn't register never reaches it),
# so a message that is only one of these words, sent in a DM or with a mention, is the command.
COMMANDS = ("new", "stop", "reset")

#: Events that started nothing, by why (no ids), as telegram_inbound.DROPS.
DROPS: Counter = Counter()
DROP_LOG_EVERY_S = 60
_drop_logged: dict[tuple[str, str], float] = {}


def drop(account_id: str, kind: str) -> None:
    """An event or a button press that started nothing. Counted, and logged at most once a minute per account and
    kind: the account id hashed and the kind, never the event or anything from it, so an app that drops everything is
    told apart from a quiet one. Every Slack drop goes through here."""
    DROPS[kind] += 1
    now = time.monotonic()
    key = (account_id, kind)
    if now - _drop_logged.get(key, float("-inf")) < DROP_LOG_EVERY_S:
        return
    if len(_drop_logged) >= 4096:                 # bounded: forget what is past its minute
        for k in [k for k, t in _drop_logged.items() if now - t >= DROP_LOG_EVERY_S]:
            del _drop_logged[k]
    _drop_logged[key] = now
    log.warning("tag: slack dropped (%s) for h:%s, %d of this kind since start", kind, hooks.handle(account_id), DROPS[kind])

# A member's name, per account: Slack events carry only the user id. An hour, as names change rarely.
NAME_TTL_S = 3600
_names: dict[tuple[str, str], tuple[float, str]] = {}


async def handle(account: dict, token: str, ev: sl.Event) -> None:
    if account["status"] != "active":
        return
    if ev.kind == sl.UNINSTALLED:
        await _uninstalled(account)
    elif ev.kind == sl.JOINED:
        await _joined(account, token, ev.channel)
    elif ev.kind == sl.LEFT:
        await _left(account, ev.channel)
    elif ev.kind == sl.MESSAGE:
        why = _ignored(account, ev)
        if why:
            drop(account["id"], why)
        else:
            await _message(account, token, ev)


async def action(account: dict, token: str, act: sl.Action) -> None:
    """A button press: Stop, by whoever may make the bot work in that chat. The progress message it sits on then
    says it stopped (the port), so nothing else is said here."""
    if account["status"] != "active" or act.action_id != STOP_ACTION:
        return
    task = await core.get_task(act.value)
    if not task or task["account_id"] != account["id"] or task["chat_id"] != act.channel:
        drop(account["id"], "stop for another chat")
        return
    is_dm = act.channel.startswith("D")
    verdict = await core.admission(account, is_group=not is_dm, chat_id=act.channel, sender_id=act.user,
                                   label=await _name(account, token, act.user))
    if verdict != core.ALLOW:
        drop(account["id"], "stop by someone not admitted")
        return
    await turns.cancel(account, task)


def _ignored(account: dict, ev: sl.Event) -> str:
    """Why a message starts nothing and isn't kept, or ''."""
    if ev.from_bot or ev.user == _bot_user(account):
        return "a bot"
    if ev.from_slackbot:
        return "slackbot"
    if ev.subtype not in ("", "thread_broadcast", "file_share"):
        return "an edit or a notice"
    if not ev.user or not ev.ts:
        return "no sender"
    if ev.from_other_team:
        return "another workspace"                       # Slack Connect: another organization's people
    return ""


def _bot_user(account: dict) -> str:
    return account["external_account_id"].partition(":")[2]


async def _name(account: dict, token: str, user: str) -> str:
    """The member's display name, else real name; their id when Slack can't say."""
    if not user:
        return ""
    key = (account["id"], user)
    hit = _names.get(key)
    if hit and time.monotonic() - hit[0] < NAME_TTL_S:
        return hit[1]
    try:
        label = sl.user_label(await sl.users_info(token, user)) or user
    except sl.SendError as e:
        log.info("tag: slack name unread: %s", e.kind)
        return user
    _names[key] = (time.monotonic(), label)
    return label


async def _say(token: str, ev: sl.Event, text: str) -> None:
    """A reply where the message was: in its thread, or under it in a channel; plainly in a DM's main view."""
    thread = ev.thread_ts if ev.in_thread else ("" if ev.is_dm else ev.ts)
    try:
        await sl.post_message(token, ev.channel, text, thread_ts=thread)
    except sl.SendError as e:
        log.warning("tag: slack %s failed: %s", e.method, e.kind)


async def _wait(token: str, account: dict, ev: sl.Event) -> None:
    """A trigger that waits for the turn before it: ✍, settled when a turn reads it or Stop ends that work."""
    await core.mark_queued(account["id"], ev.channel, ev.ts)
    await _react(token, ev, FOLLOWUP_REACTION)


async def _react(token: str, ev: sl.Event, emoji: str) -> None:
    name = sl.reaction_name(emoji)
    if not name:
        if emoji:
            log.info("tag: no Slack name for the reaction set")
        return
    try:
        await sl.add_reaction(token, ev.channel, ev.ts, name)
    except sl.SendError as e:
        log.info("tag: reaction not set: %s", e.kind)


# ── the app's place in the workspace ─────────────────────────────────────────
async def _uninstalled(account: dict) -> None:
    """The app was removed from the workspace, or its bot token revoked: the connection can do nothing until the
    owner connects it again, and the console says so. What was running stops spending."""
    await core.set_account_status(account["id"], "error")
    for task in await core.running_tasks(account["id"]):
        await turns.cancel(account, task)
    log.warning("tag: slack app removed for %s", account["id"])


async def _waiting(account: dict, token: str, channel: str) -> dict:
    """A channel (or a group DM) the bot is in: recorded to wait for the owner, unless already decided, and told so
    once, when it starts waiting (a resent event finds it waiting already)."""
    before = await core.get_peer(account["id"], "group", channel)
    title = ""
    try:
        info = await sl.conversations_info(token, channel)
        title = str(info.get("name") or "")
    except sl.SendError as e:
        log.info("tag: slack channel name unread: %s", e.kind)
    peer = await core.group_joined(account["id"], channel, title)
    starts_waiting = not before or (before["state"] == "blocked" and before["blocked_reason"] == "left")
    if starts_waiting and peer.get("state") == "pending" and account["settings"]["group_policy"] == "allowlist":
        try:
            await sl.post_message(token, channel, CHANNEL_WAIT)
        except sl.SendError as e:
            log.warning("tag: slack %s failed: %s", e.method, e.kind)
    return peer


async def _joined(account: dict, token: str, channel: str) -> None:
    await _waiting(account, token, channel)


async def _left(account: dict, channel: str) -> None:
    await core.group_left(account["id"], channel)
    for task in await core.open_tasks(account["id"], channel):
        await turns.cancel(account, task)


# ── messages ─────────────────────────────────────────────────────────────────
async def thread_key_of(account: dict, ev: sl.Event) -> str:
    """A thread: its root. A DM's main view: its current conversation. A channel's top level: the message
    itself, which starts the thread its answer goes into."""
    if ev.in_thread:
        return f"thread:{ev.thread_ts}"
    if ev.is_dm:
        return (await core.get_chat(account["id"], ev.channel))["dm_thread"]
    return f"thread:{ev.ts}"


def _command(account: dict, ev: sl.Event) -> str:
    """The word command a message is, or ''."""
    mention = rf"<@{re.escape(_bot_user(account))}(?:\|[^>]*)?>"            # <@U1>, or <@U1|name>
    words = sl.readable(re.sub(mention, " ", ev.text)).strip().lower().split()
    return words[0] if len(words) == 1 and words[0] in COMMANDS else ""


async def _message(account: dict, token: str, ev: sl.Event) -> None:
    is_group = not ev.is_dm
    label = await _name(account, token, ev.user)
    verdict = await core.admission(account, is_group=is_group, chat_id=ev.channel, sender_id=ev.user, label=label)
    if verdict == core.PAIR:
        drop(account["id"], "pairing")
        code = await core.request_pairing(account["id"], ev.user, label)
        await _say(token, ev, PAIR_TEXT.format(code=code, id=ev.user) if code else PAIR_WAIT)
        return
    if verdict != core.ALLOW:
        if is_group and account["settings"]["group_policy"] == "allowlist" \
                and not await core.get_peer(account["id"], "group", ev.channel):
            await _waiting(account, token, ev.channel)  # a group DM, or a join we never heard of: the owner decides
        drop(account["id"], "not_admitted")
        return                                            # not stored: the bot was never let in here

    names = {u: await _name(account, token, u) for u in sl.mentioned_users(ev.text)}
    thread_key = await thread_key_of(account, ev)
    # a thread reply also sent to the channel is kept with no reply_to: it is the channel's conversation's too
    # (turns.in_main), and still its thread's
    also_channel = ev.subtype == "thread_broadcast"
    await core.store_message(account["id"], chat_id=ev.channel, message_id=ev.ts, thread_key=thread_key,
                             sender={"platform_id": ev.user, "label": label}, text=sl.readable(ev.text, names),
                             reply_to=ev.thread_ts if ev.in_thread and not also_channel else "", at=_at(ev.ts))

    command = _command(account, ev) if (ev.is_dm or ev.mentioned) else ""
    # the task a turn here runs in: a DM's conversation, a thread's own, or the channel's (its top level)
    key = thread_key if ev.is_dm or ev.in_thread else core.MAIN_THREAD
    root = ev.thread_ts if ev.in_thread and not ev.is_dm else ""
    task = await core.get_task(core.task_id(account["id"], ev.channel, key))
    answered = await core.main_answers(account["id"], ev.channel, root) if root else ""
    if not (ev.is_dm or ev.mentioned or (ev.in_thread and (task or answered))):
        return
    binding = await core.binding_for(account["id"], ev.channel)
    if not binding:
        drop(account["id"], "no_binding")
        return
    if not await core.claim_trigger(account["id"], ev.channel, ev.ts):
        drop(account["id"], "redelivered")
        return                                            # a resend, or the mention's second event
    if command:
        await _run_command(account, token, ev, command, thread_key)
        return

    task = await core.ensure_task(account["id"], ev.channel, key, harness_id=binding["harness_id"],
                                  requester=ev.user, root=root)
    if task["status"] == core.TASK_RUNNING and not await core.take_over_stale(task["id"]):
        await core.mark_followup(task["id"])
        if key == core.MAIN_THREAD:
            await core.note_turn(task["id"], next_trigger=ev.ts)      # the follow-up answers this mention
        await _wait(token, account, ev)
        return
    if answered == "running" and not task["session_id"]:
        # the channel's conversation is still answering this thread's root: the thread waits for that answer, then
        # branches from it (turns._wake_thread)
        await core.mark_followup(task["id"])
        await _wait(token, account, ev)
        return
    running = [t for t in await core.running_tasks(account["id"]) if t["id"] != task["id"]]
    here = sum(1 for t in running if t["chat_id"] == ev.channel)
    if here >= core.CHAT_MAX_RUNNING or len(running) >= core.ACCOUNT_MAX_RUNNING:
        drop(account["id"], "busy")
        await _say(token, ev, core.AT_CAPACITY)
        return
    if not await core.start_turn(task["id"]):
        await core.mark_followup(task["id"])              # another event started it a moment ago
        await _wait(token, account, ev)
        return
    if not await core.within_limits(account["id"], ev.channel, task["id"]):
        await core.back_off_turn(task["id"])
        drop(account["id"], "busy")
        await _say(token, ev, core.AT_CAPACITY)
        return
    await core.note_turn(task["id"], speaker=ev.user, trigger_message_id=ev.ts)
    await _react(token, ev, account["settings"]["ack_reaction"])
    turns.start(account, await core.get_task(task["id"]) or task)


def _at(ts: str) -> float | None:
    try:
        return float(ts)
    except ValueError:
        return None


async def _run_command(account: dict, token: str, ev: sl.Event, command: str, thread_key: str) -> None:
    """As Telegram's /stop, /new and /reset: `stop` in a thread stops that thread's work, elsewhere all of this
    chat's; `new` and `reset` end the chat's open work, and in a DM the next message starts fresh."""
    if command == "stop":
        stopped = False
        root = ev.thread_ts if ev.in_thread else ""
        for task in await core.open_tasks(account["id"], ev.channel):
            # in a thread: its own work, and the channel's turn that is answering its root
            here = task["thread_key"] == thread_key or (
                root and task["thread_key"] == core.MAIN_THREAD and task["trigger_message_id"] == root)
            if here or ev.is_dm or not ev.in_thread:
                stopped = await turns.cancel(account, task) or stopped
        await _say(token, ev, STOPPING if stopped else NOTHING_TO_STOP)
        return
    for task in await core.open_tasks(account["id"], ev.channel):
        await turns.cancel(account, task)
    await core.forget_sessions(account["id"], ev.channel)
    if ev.is_dm:
        await core.new_dm_thread(account["id"], ev.channel)
    await _say(token, ev, NEW_TEXT if command == "new" else RESET_TEXT)
