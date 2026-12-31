"""Harness Tag → Slack: what a turn shows in the chat.

The Port turns.py drives: a progress message with a Stop button in the task's thread, kept up to date while the turn
works, then the result in the same thread as Markdown (split at 12000), and the progress message deleted (a
"Done in 20s." line under every answer is noise). A DM's main
view has no thread: there they go to the DM itself. Every message the bot sends is stored as a TagMessage of the
task's thread, so later turns see what it said.

The progress message is a plain-text section and the Stop button (a step's words are never markup, and a section
holds at most 3000 characters); closing it sends Markdown alone, which drops the button (both tested on Slack). It
is edited at most every PROGRESS_EVERY_S per task: Slack allows about 50 edits a minute per app in a workspace, and an
account runs 5 turns at most, 30 a minute at this pace.

Sends are best effort and never raise into the turn: a rate limit waits `Retry-After` once, a result Slack won't take
as Markdown goes again as plain text, a channel the bot is no longer in closes, a revoked token puts the account in
error, the rest is logged.
"""
from __future__ import annotations

import asyncio
import logging
import time

from harness_tag import core, secret_store, turns
from harness_tag import slack_web_api as sl
from harness_tag.turns import STOP_LABEL, WORKING, elapsed, progress_text

log = logging.getLogger("harness.tag")

STOP_ACTION = "stop"                       # the Stop button's action_id; its value is the task id
PROGRESS_EVERY_S = 10.0
MAX_SECTION = 3000                         # a section's text, in characters
MAX_RETRY_AFTER_S = 30
TOKEN_TTL_S = 60

_tokens: dict[str, tuple[float, str]] = {}


async def token_of(account: dict) -> str:
    """The bot token, from the secret store, kept a minute (a busy chat sends every few seconds)."""
    hit = _tokens.get(account["id"])
    if hit and time.monotonic() - hit[0] < TOKEN_TTL_S:
        return hit[1]
    tok = await secret_store.get(account["org_id"], core.secret_name(account["id"], "bot-token"))
    _tokens[account["id"]] = (time.monotonic(), tok)
    return tok


def forget_token(account_id: str) -> None:
    _tokens.pop(account_id, None)


def thread_of(thread_key: str) -> str:
    """The thread a task's messages go in: its root's ts; '' for a DM's main view."""
    return thread_key.split(":", 1)[1] if thread_key.startswith("thread:") else ""


def progress_blocks(task_id: str, text: str) -> list[dict]:
    if len(text) > MAX_SECTION:
        text = text[:MAX_SECTION - 1] + "…"
    return [{"type": "section", "text": {"type": "plain_text", "text": text, "emoji": True}},
            sl.buttons([(STOP_LABEL, STOP_ACTION, task_id)])]


async def _send(fn, *args, **kwargs):
    """One Web API call, sent once more after a rate limit's `Retry-After` (when it is short)."""
    try:
        return await fn(*args, **kwargs)
    except sl.SendError as e:
        if e.kind != sl.RATE_LIMITED or e.retry_after > MAX_RETRY_AFTER_S:
            raise
        await asyncio.sleep(max(1, e.retry_after))
        return await fn(*args, **kwargs)


class SlackPort:
    def __init__(self, account: dict, token: str):
        self.account, self.token = account, token
        self._shown = 0.0                  # when the progress message was last edited

    async def _try(self, task: dict, fn, *args, **kwargs):
        try:
            return await _send(fn, self.token, *args, **kwargs)
        except sl.SendError as e:
            await self._failed_send(task, e)
            return None

    async def _failed_send(self, task: dict, e: sl.SendError) -> None:
        log.warning("tag: slack %s failed: %s", e.method, e.kind)
        if e.kind == sl.FORBIDDEN and not task["chat_id"].startswith("D"):
            await core.group_left(self.account["id"], task["chat_id"])     # removed, or the channel archived
        elif e.kind == sl.UNAUTHORIZED:
            await core.set_account_status(self.account["id"], "error")     # the token revoked: the console says so
            forget_token(self.account["id"])

    async def _remember(self, task: dict, ts: str, text: str) -> None:
        if ts:
            await core.store_message(self.account["id"], chat_id=task["chat_id"], message_id=ts,
                                     thread_key=task["thread_key"], text=text,
                                     reply_to=thread_of(task["thread_key"]), at=_at(ts),
                                     sender={"platform_id": self.account["external_account_id"].partition(":")[2],
                                             "label": self.account["account_label"]})

    async def begin(self, task: dict) -> str:
        ts = await self._try(task, sl.post_message, task["chat_id"], "", thread_ts=thread_of(task["thread_key"]),
                             blocks=progress_blocks(task["id"], WORKING), text=WORKING)
        self._shown = time.monotonic()
        await self._remember(task, ts or "", "")
        return ts or ""

    async def progress(self, task: dict, elapsed_s: int, steps: list[tuple[str, bool]]) -> None:
        if not task["progress_message_id"] or time.monotonic() - self._shown < PROGRESS_EVERY_S:
            return
        self._shown = time.monotonic()
        await self._try(task, sl.update_message, task["chat_id"], task["progress_message_id"], "",
                        blocks=progress_blocks(task["id"], progress_text(elapsed_s, steps)), text=WORKING)

    async def _close(self, task: dict, line: str) -> None:
        """The progress message becomes one line, its Stop button gone."""
        if task["progress_message_id"]:
            await self._try(task, sl.update_message, task["chat_id"], task["progress_message_id"], line)

    async def _clear(self, task: dict, elapsed_s: int) -> None:
        """The answer is in: the progress message goes. One that can't be deleted closes to "Done in …", so it never
        reads as still working."""
        if not task["progress_message_id"]:
            return
        try:
            await _send(sl.delete_message, self.token, task["chat_id"], task["progress_message_id"])
        except sl.SendError as e:
            log.warning("tag: slack %s failed: %s", e.method, e.kind)
            await self._close(task, turns.DONE.format(elapsed(elapsed_s)))

    async def result(self, task: dict, text: str, elapsed_s: int) -> None:
        thread = thread_of(task["thread_key"])
        for part in sl.chunk(text.strip()):
            try:
                ts = await _send(sl.post_message, self.token, task["chat_id"], part, thread_ts=thread)
            except sl.SendError as e:
                if e.kind != sl.BAD_REQUEST:
                    await self._failed_send(task, e)
                    await self._close(task, turns.FAILED)
                    return
                # Markdown Slack won't take: the plain part always goes
                ts = await self._try(task, sl.post_message, task["chat_id"], part, thread_ts=thread, plain=True)
                if ts is None:       # not sent either way: the progress message says so rather than going
                    await self._close(task, turns.FAILED)
                    return
            await self._remember(task, ts or "", part)
        await self._clear(task, elapsed_s)

    async def settle(self, task: dict, message_ids: list[str], started: bool) -> None:
        """✍ off each message that waited; the ack on it when its turn starts (Slack keeps both otherwise)."""
        waiting, ack = sl.reaction_name(core.FOLLOWUP_REACTION), sl.reaction_name(self.account["settings"]["ack_reaction"])
        for mid in message_ids:
            await self._try(task, sl.remove_reaction, task["chat_id"], mid, waiting)
            if started and ack:
                await self._try(task, sl.add_reaction, task["chat_id"], mid, ack)

    async def stopped(self, task: dict, elapsed_s: int) -> None:
        await self._close(task, turns.STOPPED.format(elapsed(elapsed_s)))

    async def failed(self, task: dict, sentence: str) -> None:
        if task["progress_message_id"]:
            await self._close(task, sentence)
        else:
            ts = await self._try(task, sl.post_message, task["chat_id"], sentence,
                                 thread_ts=thread_of(task["thread_key"]))
            await self._remember(task, ts or "", sentence)


def _at(ts: str) -> float | None:
    try:
        return float(ts)
    except ValueError:
        return None


async def _port(account: dict) -> SlackPort:
    token = await token_of(account)
    if not token:
        raise RuntimeError("no bot token")
    return SlackPort(account, token)


turns.PORTS[sl.CHANNEL] = _port
