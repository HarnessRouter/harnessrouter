"""delivery — what every chat channel's adapter shares: the kinds of a failed send, and splitting a long reply.

Each adapter (telegram_bot_api, slack_web_api, …) maps its platform's errors onto these kinds and raises
SendError, so Harness Tag's turns and ports handle a refusal the same way whatever the channel. What differs
per platform stays in its adapter: the HTTP client, how an error is recognised, parsing, formatting. This
module knows no channel; adapters depend on it, never the other way.
"""
from __future__ import annotations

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


def chunk(text: str, limit: int, measure: Callable[[str], int] = len) -> list[str]:
    """Split a reply into messages of at most `limit`, as the platform counts (`measure`): at a blank line
    if one fits, else a line break, else a space, else hard."""
    text = (text or "").strip()
    out: list[str] = []
    while text:
        if measure(text) <= limit:
            out.append(text)
            break
        n = _cut(text, limit, measure)
        head = text[:n]
        at = max(head.rfind("\n\n"), -1)
        if at < n // 2:
            at = head.rfind("\n")
        if at < n // 2:
            at = head.rfind(" ")
        if at <= 0:
            at = n
        out.append(text[:at].rstrip())
        text = text[at:].lstrip()
    return [c for c in out if c]
