"""A request body read whole into this process's memory, held to a ceiling as it arrives.

A door that reads its body whole holds all of it at once, so the most it takes is said and kept before it is read: a
length the request states past the most is refused with nothing read, and a body with no stated length (sent in chunks),
or one longer than it said, is counted as it streams and refused one chunk past the most. Never cut: a body within the
most is read whole, and one past it is refused, naming the most and the size sent, by the door that asked.
"""
from __future__ import annotations


class TooLarge(Exception):
    """A body past its door's most. `sent` is its size: the length it stated, or, for one counted as it streamed, the bytes
    taken before it was refused (`stated` False: it is at least that long)."""

    def __init__(self, sent: int, most: int, stated: bool):
        super().__init__(f"{sent} > {most}")
        self.sent, self.most, self.stated = sent, most, stated

    def said(self, what: str) -> str:
        size = f"{self.sent:,} bytes" if self.stated else f"at least {self.sent:,} bytes"
        return f"This {what} is {size}; one is at most {self.most:,} bytes ({_size(self.most)}). Send less in one call."


def _size(n: int) -> str:
    return f"{n // (1024 * 1024)} MB" if n % (1024 * 1024) == 0 else f"{n // 1024} KB"


async def read_within(request, most: int) -> bytes:
    """The body of `request`, whole, when it is at most `most` bytes; else TooLarge, with nothing past one chunk held.
    The body read is kept on the request (its `_body`), so a later read of it answers the same bytes."""
    said = str(request.headers.get("content-length") or "").strip()
    if said.isdigit() and int(said) > most:
        raise TooLarge(int(said), most, stated=True)
    out = bytearray()
    async for chunk in request.stream():
        if len(out) + len(chunk) > most:
            raise TooLarge(len(out) + len(chunk), most, stated=False)
        out += chunk
    body = bytes(out)
    request._body = body
    return body
