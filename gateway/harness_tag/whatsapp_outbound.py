"""Harness Tag → WhatsApp: what a turn shows in the chat.

WhatsApp can't edit or delete a business message, so there is no progress message. The Port turns.py drives:
- the ack (👀 by default) on the message being answered, read receipt and "typing…" when the turn starts;
- "typing…" again while it works, once its 25 s have run out (a resend while it shows is ignored, measured);
- past LONG_TURN_S, one "Still working on it…" message quoting the trigger, with a Stop button (`stop:<task id>`);
- the result as WhatsApp text (to_whatsapp), split at 4,096, the first part quoting the trigger;
- then the ack becomes ✅ (⚠️ when stopped or failed) on every message the turn read. With the ack set to none,
  no reaction is ever sent.

A message that waited with ✍ (core.QUEUED) is settled here: ✍ becomes the ack when a turn reads it, and goes when
Stop ends what it waited for. A reaction replaces the sender's last one on that message, so each is one call.

The 24-hour window: a send Meta refuses as outside it (131047) is held on the task with the rest of the text and
the closing reaction (core.hold_result), and deliver_held sends it on the person's next message or button tap.
Reactions aren't held to the window (measured), but the closing one waits with its text: a ✅ with no answer under
it would read as answered.

Sends are best effort and never raise into the turn: a rate limit waits once, a revoked token puts the account in
error, the rest is logged. Every message the bot sends is stored as a TagMessage of the task's thread, so a
swipe-reply to it continues that task.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

from harness_tag import core, delivery, secret_store, turns
from harness_tag import whatsapp_graph_api as wg
from harness_tag.turns import STOP_LABEL, elapsed

log = logging.getLogger("harness.tag")

LONG_TURN_S = 45          # past this, a Stop button is worth one message
TYPING_EVERY_S = 26       # the indicator shows about 25 s and a resend while it shows is ignored
LONG_TURN = "Still working on it…"
DONE_REACTION, STOPPED_REACTION, FAILED_REACTION = "✅", "⚠️", "⚠️"
RATE_WAIT_S = 2
TOKEN_TTL_S = 60

_tokens: dict[str, tuple[float, str]] = {}


async def token_of(account: dict) -> str:
    """The system-user token, from the secret store, kept a minute (a turn sends every few seconds)."""
    hit = _tokens.get(account["id"])
    if hit and time.monotonic() - hit[0] < TOKEN_TTL_S:
        return hit[1]
    tok = await secret_store.get(account["org_id"], core.secret_name(account["id"], "wa-token"))
    _tokens[account["id"]] = (time.monotonic(), tok)
    return tok


def forget_token(account_id: str) -> None:
    _tokens.pop(account_id, None)


async def reply_refused(account_id: str, code) -> None:
    """A message to a person that Meta refused, on the call or later as a `failed` status: kept on the account until
    one goes, so the console says replies aren't reaching people (otherwise every reply can be refused while the task
    shows Done and the connection Connected). Never raises: the turn or the hook goes on."""
    code = str(code or "")
    try:
        await core.set_account_extra(account_id, send_failed_at=core.ts(time.time()),
                                     send_failed_code=code[:12] if code.isdigit() else "?")
    except Exception as e:  # noqa: BLE001 — the WARNING the caller wrote still says it
        log.info("tag: whatsapp refused reply not kept: %s", core.err(e))


async def _reply_went(port: "WhatsAppPort") -> None:
    """A reply Meta took: one refused before is no longer what the console shows. Written only when one was kept."""
    if not port.reply_failing:
        return
    port.reply_failing = False
    try:
        await core.set_account_extra(port.account["id"], send_failed_at="", send_failed_code="")
    except Exception as e:  # noqa: BLE001 — cleared on a later reply
        log.info("tag: whatsapp refused reply not cleared: %s", core.err(e))


def stop_data(task_id: str) -> str:
    return f"stop:{task_id}"


# ── Markdown → WhatsApp ──────────────────────────────────────────────────────
_FENCE = re.compile(r"^\s*```(?!.*```)")                     # two ``` on one line are inline code, not a block
# closing #s count only after a space, as CommonMark reads them: the one in `# Learn C#` is part of the title
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*(?:(?<=\s)#+)?\s*$")
_TABLE_RULE = re.compile(r"^\s*\|[\s:|-]*-[\s:|-]*$")      # |---|:-:| — a table's rule line
_CELL_END = re.compile(r"(?<!\\)\|")
_BULLET = re.compile(r"^(\s*)[*+]\s+")
_CODE = re.compile(r"```[^`\n]+```|`[^`\n]+`")
# a URL may hold balanced parentheses (Wikipedia's Mercury_(planet)), one level deep, as on Telegram
_URL = r"((?:[^\s()]|\([^\s()]*\))+)"
_IMAGE = re.compile(r"!\[([^\]\n]*)\]\(" + _URL + r"(?:\s+\"[^\"]*\")?\)")
_LINK = re.compile(r"\[([^\]\n]+)\]\(" + _URL + r"(?:\s+\"[^\"]*\")?\)")
# The closing pair is the last one of its run, so `***x***` is bold with `*x*` in it.
# `__` inside a word is part of a name (mcp__github__create_issue), as CommonMark reads it.
_BOLD = re.compile(r"(\*|(?<!\w)_)\1(?=\S)(.+?)(?<=\S)\1\1(?!\1|(?<=_)\w)")
_ITALIC_STAR = re.compile(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])")
_STRIKE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")
_HOLD = "\x00{}\x00"
_LINE_MAX = 4096                                             # a longer line is sent unformatted


def _link(text: str, url: str) -> str:
    return url if text.strip() in (url, "") else f"{text}: {url}"


def _italic(text: str) -> str:
    return _ITALIC_STAR.sub(lambda m: f"_{m.group(1)}_", text)


def _inline(line: str) -> str:
    kept: list[str] = []

    def keep(s: str) -> str:
        kept.append(s)
        return _HOLD.format(len(kept) - 1)
    line = _CODE.sub(lambda m: keep(m.group(0)), line)                 # inline code is kept as it is
    line = _IMAGE.sub(lambda m: keep(_link(m.group(1), m.group(2))), line)
    line = _LINK.sub(lambda m: keep(_link(m.group(1), m.group(2))), line)
    line = delivery.keep_addresses(line, keep)
    line = _BOLD.sub(lambda m: keep(f"*{_italic(m.group(2))}*"), line)  # bold is *x* on WhatsApp
    line = _italic(line)                                               # so *x* (italic) becomes _x_
    line = _STRIKE.sub(lambda m: f"~{m.group(1)}~", line)
    for i in range(len(kept) - 1, -1, -1):                             # a kept part can hold an earlier one
        line = line.replace(_HOLD.format(i), kept[i])
    return line


def _unbold(title: str) -> str:
    """A heading's words without their bold marks (all of it becomes bold), code and addresses as they are."""
    kept: list[str] = []

    def keep(s: str) -> str:
        kept.append(s)
        return _HOLD.format(len(kept) - 1)
    title = _CODE.sub(lambda m: keep(m.group(0)), title)
    title = delivery.keep_addresses(title, keep)
    title = _BOLD.sub(lambda m: m.group(2), title)
    for i in range(len(kept) - 1, -1, -1):
        title = title.replace(_HOLD.format(i), kept[i])
    return title.strip()


def _row(line: str) -> str:
    # a pipe inside a cell is written \| (GFM), in code too: it separates nothing, and is shown without the backslash
    cells = [c.replace("\\|", "|").strip() for c in _CELL_END.split(line.strip())]
    return " · ".join(_inline(c) for c in cells if c)


def to_whatsapp(md: str) -> str:
    """The harness's Markdown in WhatsApp's own formatting: headings bold, **bold** as *bold*, *italic* as _italic_,
    ~~strike~~ as ~strike~, links as "text: url", a table one line per row; code, lists and quotes kept."""
    out: list[str] = []
    fenced = False
    for line in (md or "").replace("\r\n", "\n").split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
            out.append(line.strip())
            continue
        if fenced or len(line) > _LINE_MAX:
            out.append(line)
            continue
        heading = _HEADING.match(line)
        if heading:
            title = _unbold(heading.group(1))
            out.append(f"*{_inline(title).strip('*')}*" if title else "")
            continue
        if _TABLE_RULE.match(line):
            continue
        if line.lstrip().startswith("|"):
            out.append(_row(line))
            continue
        out.append(_inline(_BULLET.sub(r"\1- ", line)))
    return "\n".join(out).strip()


# ── Where a message goes ─────────────────────────────────────────────────────
async def address_of(account_id: str, chat: str, phone: str = "") -> str:
    """Where a message to `chat` is sent. A person known by their BSUID is written to at their phone number whenever
    Meta gave us one, and at the BSUID only when it didn't: Meta's test numbers take only the phone numbers on their
    recipient list and refuse a BSUID with 131030 (measured: the same person was reached by number), and a
    number reaches the same person as the BSUID. `phone` is the number on the message being answered; else the one
    kept on the person, which core.admission keeps to what Meta last sent (cleared when they stop sharing it)."""
    if not wg.is_bsuid(chat):
        return chat
    digits = phone.lstrip("+")
    if not digits:
        peer = await core.get_peer(account_id, "user", chat)
        digits = str((peer or {}).get("phone") or "").lstrip("+")
    return digits or chat


# ── The port ─────────────────────────────────────────────────────────────────
async def _send(fn, *args, **kwargs):
    """One call, sent once more after a short wait when Meta says too many (it gives no retry time)."""
    try:
        return await fn(*args, **kwargs)
    except wg.GraphError as e:
        if e.kind != wg.RATE_LIMITED:
            raise
        await asyncio.sleep(RATE_WAIT_S)
        return await fn(*args, **kwargs)


class WhatsAppPort:
    def __init__(self, account: dict, token: str, *, name: str = "", reply_failing: bool = False):
        self.account, self.token = account, token
        self.pnid = account["external_account_id"]
        # what the harness is told it's called: the name people see on the number, not the number (turns.render)
        self.bot_label = name
        self.reply_failing = reply_failing     # a refused reply is kept on the account (reply_refused)
        self._typed: dict[str, float] = {}     # task id -> when "typing…" was last sent
        self._long: set[str] = set()           # tasks whose long-turn message has gone
        self._read: dict[str, list[str]] = {}  # task id -> the messages this turn read (they get the closing reaction)
        self._to: dict[str, str] = {}          # chat id -> where its messages are sent (address_of)

    @property
    def ack(self) -> str:
        return self.account["settings"]["ack_reaction"]

    async def to(self, task: dict) -> str:
        chat = task["chat_id"]
        if chat not in self._to:
            self._to[chat] = await address_of(self.account["id"], chat)
        return self._to[chat]

    async def _failed_send(self, e: wg.GraphError) -> None:
        log.warning("tag: whatsapp %s failed: %s %s", e.method, e.kind, e.code or "")
        if e.kind == wg.UNAUTHORIZED:
            await core.set_account_status(self.account["id"], "error")     # the token revoked: the console says so
            forget_token(self.account["id"])

    async def _refused(self, e: wg.GraphError) -> None:
        """A message to the person refused (not a reaction or "typing…"): kept until a later one goes."""
        await reply_refused(self.account["id"], e.code)
        self.reply_failing = True

    async def _try(self, fn, *args, **kwargs):
        try:
            return await _send(fn, self.token, self.pnid, *args, **kwargs)
        except wg.GraphError as e:
            await self._failed_send(e)
            return None

    async def _remember(self, task: dict, wamid: str, text: str) -> None:
        if wamid:
            await core.store_message(self.account["id"], chat_id=task["chat_id"], message_id=wamid,
                                     thread_key=task["thread_key"], text=text, reply_to=task["trigger_message_id"],
                                     sender={"platform_id": self.pnid, "label": self.account["account_label"]})

    async def _react(self, task: dict, message_ids: list[str], emoji: str) -> None:
        to = await self.to(task) if message_ids else ""
        for mid in message_ids:
            await self._try(wg.react, to, mid, emoji)

    async def _typing(self, task: dict) -> None:
        self._typed[task["id"]] = time.monotonic()
        await self._try(wg.typing, task["trigger_message_id"])

    async def begin(self, task: dict) -> str:
        trigger = task["trigger_message_id"]
        read = self._read.setdefault(task["id"], [])
        if trigger not in read:
            read.append(trigger)
        self._long.discard(task["id"])
        if self.ack:
            await self._react(task, [trigger], self.ack)
        await self._typing(task)
        return ""                              # no progress message: WhatsApp can't edit or delete one

    async def progress(self, task: dict, elapsed_s: int, steps: list[tuple[str, bool]]) -> None:
        if time.monotonic() - self._typed.get(task["id"], 0.0) >= TYPING_EVERY_S:
            await self._typing(task)
        if elapsed_s < LONG_TURN_S or task["id"] in self._long:
            return
        self._long.add(task["id"])             # once per turn, whether or not Meta takes it
        try:
            wamid = await _send(wg.send_buttons, self.token, self.pnid, await self.to(task), LONG_TURN,
                                [(STOP_LABEL, stop_data(task["id"]))], quote=task["trigger_message_id"])
        except wg.GraphError as e:
            if e.kind != wg.OUTSIDE_WINDOW:    # outside the window it isn't sent at all
                await self._failed_send(e)
                await self._refused(e)
            return
        await _reply_went(self)
        await self._remember(task, wamid, LONG_TURN)
        if wamid:
            await core.note_turn(task["id"], progress_message_id=wamid)

    async def _deliver(self, task: dict, parts: list[str], reaction: str) -> None:
        """Send the parts, the first quoting the trigger, then the closing reaction on what the turn read. Outside
        the window, what's left and the reaction are held for the person's next message."""
        on = self._read.pop(task["id"], None) or [task["trigger_message_id"]]
        self._typed.pop(task["id"], None)
        self._long.discard(task["id"])
        await deliver(self, task, parts, reaction if self.ack else "", on, task["trigger_message_id"])

    async def result(self, task: dict, text: str, elapsed_s: int) -> None:
        await self._deliver(task, delivery.chunk(to_whatsapp(text), wg.MAX_TEXT), DONE_REACTION)

    async def stopped(self, task: dict, elapsed_s: int) -> None:
        await self._deliver(task, [turns.STOPPED.format(elapsed(elapsed_s))], STOPPED_REACTION)

    async def failed(self, task: dict, sentence: str) -> None:
        await self._deliver(task, [sentence], FAILED_REACTION)

    async def settle(self, task: dict, message_ids: list[str], started: bool) -> None:
        """✍ becomes the ack on a message a turn reads (it then gets the closing reaction too); Stop just takes ✍
        off. One reaction per message, so either is one call."""
        if started:
            read = self._read.setdefault(task["id"], [])
            read.extend(m for m in message_ids if m not in read)
        await self._react(task, message_ids, self.ack if started else "")

    async def fetch_file(self, f: dict) -> bytes:
        """WhatsApp keeps a caption or a placeholder for media and opens no file."""
        raise turns.FileSkipped(turns.UNAVAILABLE)


async def deliver(port: WhatsAppPort, task: dict, parts: list[str], reaction: str, on: list[str],
                  trigger: str) -> bool:
    """Send `parts` (the first quoting `trigger`), then `reaction` on `on`. True when all went. False when the window
    had closed (the rest is held on the task), or when nothing more can go: the token refused (the account is put in
    error) or the person can't be reached; then no closing reaction either."""
    quote, to = trigger, await port.to(task)
    for i, part in enumerate(parts):
        try:
            wamid = await _send(wg.send_text, port.token, port.pnid, to, part, quote=quote or None)
        except wg.GraphError as e:
            if e.kind == wg.OUTSIDE_WINDOW:
                await core.hold_result(task["id"], parts=parts[i:], reaction=reaction, on=on, trigger=quote)
                log.info("tag: whatsapp result held for the window (%s)", task["id"])
                return False
            await port._failed_send(e)
            await port._refused(e)
            if e.kind in (wg.UNAUTHORIZED, wg.FORBIDDEN):
                return False
            wamid = ""
        else:
            await _reply_went(port)
        await port._remember(task, wamid, part)
        quote = ""
    if reaction:
        await port._react(task, on, reaction)
    return True


async def deliver_held(account: dict, chat_id: str) -> int:
    """The person wrote or tapped, so the window is open: every result held in this chat is sent now, oldest first,
    each quoting its trigger, with its closing reaction. Answers how many went."""
    tasks = await core.held_tasks(account["id"], chat_id)
    if not tasks:
        return 0
    port = await _port(account)
    sent = 0
    for task in tasks:
        held = await core.take_held(task["id"])
        if held and await deliver(port, task, [str(p) for p in held.get("parts") or []], str(held.get("reaction") or ""),
                                  [str(m) for m in held.get("on") or []], str(held.get("trigger") or "")):
            sent += 1
    return sent


async def _port(account: dict) -> WhatsAppPort:
    token = await token_of(account)
    if not token:
        raise RuntimeError("no WhatsApp token")
    extra = await core.account_extra(account["id"])
    return WhatsAppPort(account, token, name=extra["display_name"], reply_failing=bool(extra["send_failed_at"]))


turns.PORTS[wg.CHANNEL] = _port
