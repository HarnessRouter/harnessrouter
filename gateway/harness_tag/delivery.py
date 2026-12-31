"""delivery — what every chat channel's adapter shares: the kinds of a failed send, and splitting a long reply.

Each adapter (telegram_bot_api, slack_web_api, …) maps its platform's errors onto these kinds and raises
SendError, so Harness Tag's turns and ports handle a refusal the same way whatever the channel. What differs
per platform stays in its adapter: the HTTP client, how an error is recognised, parsing, formatting. This
module knows no channel; adapters depend on it, never the other way.
"""
from __future__ import annotations

import re
from collections.abc import Callable

RATE_LIMITED = "rate_limited"   # wait retry_after, then the same call may go
FORBIDDEN = "forbidden"         # the bot is out of the chat, or the person blocked it
UNAUTHORIZED = "unauthorized"   # the token was revoked or is wrong
NOT_MODIFIED = "not_modified"   # an edit or reaction that changes nothing: not a failure
BAD_REQUEST = "bad_request"     # any other refusal of this call (message gone, chat not found …)
RETRIABLE = "retriable"         # transport, 5xx, an answer we cannot read


class SendError(RuntimeError):
    """One platform call refused. `detail` is the platform's own words only: never a URL, a token or the
    request, so it can be logged."""

    def __init__(self, kind: str, method: str, detail: str = "", retry_after: int = 0):
        super().__init__(f"{method}: {kind}{(': ' + detail) if detail else ''}")
        self.kind, self.method, self.detail, self.retry_after = kind, method, detail, retry_after


def _cut(text: str, limit: int, measure: Callable[[str], int]) -> int:
    """The largest prefix length (in characters) whose measured length fits."""
    n = used = 0
    for ch in text:
        w = measure(ch)
        if used + w > limit:
            break
        used += w
        n += 1
    return n


# An address written as plain text, up to a *, a ~~ or a character no address has.
_ADDRESS = re.compile(r"https?://(?:[A-Za-z0-9_\-./?#\[\]@!$&'()+,;=%:]|~(?!~))+")


def keep_addresses(text: str, keep: Callable[[str], str]) -> str:
    """`text` with keep(address) in place of each address written as plain text, so a channel's formatting does not
    read the _ in …/src/__init__.py: GitHub's Markdown links such an address whole. The sentence's punctuation
    after it stays outside, and so does a _ that closes formatting opened before it (_see https://e.com/a_)."""
    def one(m: re.Match) -> str:
        found = m.group(0)
        address = found.rstrip("?!.,:;'()[]_")
        rest = found[len(address):]
        marks = rest[:len(rest) - len(rest.lstrip("_"))]
        if marks and re.split(r"[/#=]", address)[-1].startswith(marks):      # …/__tests__ is a name to its end
            address += marks
        return keep(address) + found[len(address):]
    return _ADDRESS.sub(one, text)


def _split_at(text: str, limit: int, measure: Callable[[str], int]) -> int:
    """Where to end a part: a blank line in its second half, else a line break, else a space, else hard."""
    n = _cut(text, limit, measure)
    head = text[:n]
    at = max(head.rfind("\n\n"), -1)
    if at < n // 2:
        at = head.rfind("\n")
    if at < n // 2:
        at = head.rfind(" ")
    return n if at <= 0 else at


# ``` read in order: two on one line are inline code; one with no other ``` on its line opens a block, which the
# next ``` closes (group 1 is its opening line). A ``` that nothing closes is split like any other text.
_TICKS = re.compile(r"```[^\n]*?```|(```[^`\n]*)\n.*?```", re.S)
_CLOSE = "\n```"


def _skip_space(text: str, pos: int) -> int:
    return len(text) - len(text[pos:].lstrip())


def chunk(text: str, limit: int, measure: Callable[[str], int] = len) -> list[str]:
    """Split a reply into messages of at most `limit`, as the platform counts (`measure`): at a blank line
    if one fits, else a line break, else a space, else hard. A code block cut in two is closed at the end of
    one message and opened again, indentation kept, at the start of the next."""
    text = (text or "").strip()
    # found once, in the whole reply: a ``` that a cut moves to the start of a message does not open a block
    blocks = [(m.start(), m.end(), m.group(1).strip()) for m in _TICKS.finditer(text) if m.group(1)]
    out: list[str] = []
    pos, reopen = 0, ""            # how far into the reply, and the opening line to repeat inside a block

    def block_at(at: int) -> tuple[str, int]:
        """The opening line of the block a cut at `at` falls inside, and where it starts; ('', 0) when none."""
        cut = pos + at - len(reopen)
        for start, end, fence in blocks:
            if start < cut <= end - 3:
                return fence, max(start - pos + len(reopen), 0)
        return "", 0

    while pos < len(text):
        rest = reopen + text[pos:]
        if measure(rest) <= limit:
            out.append(rest)
            break
        room = limit - measure(_CLOSE)                   # what a part that must close a block can hold
        at = _split_at(rest, limit, measure)
        fence, start = block_at(at)
        if fence:
            at = _split_at(rest, room, measure)
            fence, start = block_at(at)
        if fence and not rest[start:at].strip().removeprefix(fence).strip():
            # none of its code would go with it: cut before the block, or through its long first line
            at = start or _cut(rest, room, measure)
            fence, start = block_at(at)
        if at <= len(reopen):                            # no room for any code after the repeated opening line
            reopen = ""
            continue
        if at <= len(fence) + 1:                         # a part that would be its opening line alone
            fence = ""
        head = rest[:at].rstrip()
        pos += at - len(reopen)
        reopen = ""
        if fence:
            head += _CLOSE
            while text.startswith("\n", pos):            # a line of code keeps its indentation
                pos += 1
            if text.startswith("```", _skip_space(text, pos)):     # cut just before its own close
                pos = _skip_space(text, _skip_space(text, pos) + 3)
            else:
                reopen = fence + "\n"
        else:
            pos = _skip_space(text, pos)
        out.append(head)
    return [c for c in out if c]
