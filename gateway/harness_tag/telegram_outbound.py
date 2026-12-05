"""Harness Tag → Telegram: what a turn shows in the chat.

The Port turns.py drives: a progress message with a Stop button in reply to the trigger, kept alive while the
turn works, then the result in reply to the trigger (split at 4096, Markdown as Telegram HTML), and the progress
message deleted (a "Done in 20s." line under every answer is noise). Every message the bot sends is stored as a
TagMessage of the task's thread, so a reply to any of them continues that task.

Sends are best effort and never raise into the turn: 429 waits `retry_after` once, a reply Telegram won't take as
HTML goes again as plain text, 403 in a group means the bot was removed (the group closes), the rest is logged.
"""
from __future__ import annotations

import asyncio
import logging
import time

from harness_tag import core, secret_store, turns
from harness_tag import telegram_bot_api as tg
from harness_tag.turns import STOP_LABEL, WORKING, elapsed, progress_text  # noqa: F401 — the words every channel shows

log = logging.getLogger("harness.tag")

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


def topic_of(thread_key: str) -> str:
    return thread_key.split(":", 1)[1] if thread_key.startswith("topic:") else ""


def stop_data(task_id: str) -> str:
    return f"stop:{task_id}"


async def _send(fn, *args, **kwargs):
    """One Bot API call, sent once more after a 429's `retry_after` (when it is short)."""
    try:
        return await fn(*args, **kwargs)
    except tg.SendError as e:
        if e.kind != tg.RATE_LIMITED or e.retry_after > MAX_RETRY_AFTER_S:
            raise
        await asyncio.sleep(max(1, e.retry_after))
        return await fn(*args, **kwargs)


class TelegramPort:
    def __init__(self, account: dict, token: str):
        self.account, self.token = account, token

    async def _try(self, task: dict, fn, *args, **kwargs):
        try:
            return await _send(fn, self.token, *args, **kwargs)
        except tg.SendError as e:
            log.warning("tag: telegram %s failed: %s", e.method, e.kind)
            if e.kind == tg.FORBIDDEN and task["chat_id"].startswith("-"):
                await core.group_left(self.account["id"], task["chat_id"])
            return None

    async def _remember(self, task: dict, message_id: str, text: str) -> None:
        if message_id:
            await core.store_message(self.account["id"], chat_id=task["chat_id"], message_id=message_id,
                                     thread_key=task["thread_key"], text=text, reply_to=task["trigger_message_id"],
                                     sender={"platform_id": self.account["external_account_id"],
                                             "label": self.account["account_label"]})

    async def begin(self, task: dict) -> str:
        topic = topic_of(task["thread_key"])
        await self._try(task, tg.send_chat_action, task["chat_id"], topic_id=topic)
        mid = await self._try(task, tg.send_message, task["chat_id"], WORKING, reply_to=task["trigger_message_id"],
                              topic_id=topic, html_mode=False,
                              keyboard=tg.buttons([[(STOP_LABEL, stop_data(task["id"]))]]))
        await self._remember(task, mid or "", "")
        return mid or ""

    async def progress(self, task: dict, elapsed_s: int, steps: list[tuple[str, bool]]) -> None:
        await self._try(task, tg.send_chat_action, task["chat_id"], topic_id=topic_of(task["thread_key"]))
        if task["progress_message_id"]:
            await self._try(task, tg.edit_message_text, task["chat_id"], task["progress_message_id"],
                            progress_text(elapsed_s, steps), html_mode=False,
                            keyboard=tg.buttons([[(STOP_LABEL, stop_data(task["id"]))]]))

    async def _close(self, task: dict, line: str) -> None:
        if task["progress_message_id"]:
            await self._try(task, tg.edit_message_text, task["chat_id"], task["progress_message_id"], line,
                            html_mode=False)

    async def _clear(self, task: dict, elapsed_s: int) -> None:
        """The answer is in: the progress message goes. One that can't be deleted (past Telegram's 48 hours) closes to
        "Done in …", so it never reads as still working."""
        if not task["progress_message_id"]:
            return
        try:
            await _send(tg.delete_message, self.token, task["chat_id"], task["progress_message_id"])
        except tg.SendError as e:
            log.warning("tag: telegram %s failed: %s", e.method, e.kind)
            await self._close(task, turns.DONE.format(elapsed(elapsed_s)))

    async def result(self, task: dict, text: str, elapsed_s: int) -> None:
        reply_to = task["trigger_message_id"]
        for part in tg.chunk(text.strip()):
            mid = await self._try(task, tg.send_message, task["chat_id"], tg.to_html(part), reply_to=reply_to,
                                  topic_id=topic_of(task["thread_key"]))
            if mid is None:      # HTML Telegram can't parse, or that grew past the limit: the plain part always goes
                mid = await self._try(task, tg.send_message, task["chat_id"], part, reply_to=reply_to,
                                      topic_id=topic_of(task["thread_key"]), html_mode=False)
            if mid is None:      # not sent either way: the progress message says so rather than going
                await self._close(task, turns.FAILED)
                return
            await self._remember(task, mid or "", part)
            reply_to = ""
        await self._clear(task, elapsed_s)

    async def settle(self, task: dict, message_ids: list[str], started: bool) -> None:
        """A bot's reaction replaces its last one: the ack when its turn starts, else none."""
        for mid in message_ids:
            await self._try(task, tg.set_reaction, task["chat_id"], mid,
                            self.account["settings"]["ack_reaction"] if started else None)

    async def stopped(self, task: dict, elapsed_s: int) -> None:
        await self._close(task, turns.STOPPED.format(elapsed(elapsed_s)))

    async def fetch_file(self, f: dict) -> bytes:
        """A message's file for the turn that reads it (turns.attachments): Telegram's declared size and getFile's
        are both checked first, and the download is cut at the Bot API's 20 MB whatever either said. Anything else
        is turns.FileSkipped, with no URL, path or transport words attached."""
        if int(f.get("size") or 0) > tg.FILE_MAX_BYTES:
            raise turns.FileSkipped(turns.TOO_LARGE)
        try:
            meta = await tg.get_file(self.token, str(f.get("ref") or ""))
            if meta["file_size"] > tg.FILE_MAX_BYTES:
                raise turns.FileSkipped(turns.TOO_LARGE)
            return await tg.download_file(self.token, meta["file_path"], tg.FILE_MAX_BYTES)
        except tg.FileFetchError as e:
            raise turns.FileSkipped(turns.TOO_LARGE if e.kind == tg.FILE_TOO_LARGE else turns.UNAVAILABLE) from None

    async def failed(self, task: dict, sentence: str) -> None:
        if task["progress_message_id"]:
            await self._close(task, sentence)
        else:
            mid = await self._try(task, tg.send_message, task["chat_id"], sentence,
                                  reply_to=task["trigger_message_id"], topic_id=topic_of(task["thread_key"]),
                                  html_mode=False)
            await self._remember(task, mid or "", sentence)


async def _port(account: dict) -> TelegramPort:
    token = await token_of(account)
    if not token:
        raise RuntimeError("no bot token")
    return TelegramPort(account, token)


turns.PORTS[tg.CHANNEL] = _port
