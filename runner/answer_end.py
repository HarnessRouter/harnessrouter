"""How each model answer of a turn ended, read off the stream as the relay passes it on.

A provider's stream names its end: a finish mark, or at least the API's own closing event. An agent that gets neither,
or one that says the answer was cut at the output limit, often ends normally all the same, and the turn read as completed
with half an answer. Some self-hosted servers never name an end and only close the stream, so a stream that closed cleanly
is a broken answer only on an upstream known to name them (`Upstream`); one whose connection broke always is.

The relay keeps the last answers of a turn (`Answer`), and at the end of the turn `last_shown` finds the one the person is
looking at: by its words, since agents also ask the model for titles and summaries on the same route.
"""
import collections
import hashlib
import json
import re
import time
import urllib.parse

KEPT = 8                # answers remembered for a turn
TAIL = 400              # characters of an answer's end that are compared
SURE = 40               # an earlier answer shorter than this is never taken for the one shown
_PATHS = ("/chat/completions", "/messages", "/responses", ":streamGenerateContent", ":generateContent")
# The makers' own APIs, whose documentation has every stream name its end. Any other upstream is known by what it did.
_NAME_THEIR_ENDS = ("api.openai.com", "api.anthropic.com", "generativelanguage.googleapis.com", ".openai.azure.com",
                    ".cognitiveservices.azure.com")
_LENGTH = {"length", "max_tokens", "max_output_tokens"}


def _words(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


class Upstream:
    """One connection and model: its address, its key and the model asked for, kept only as a hash of the three. Behind
    the gateway's broker the address and the key are the broker's, new each turn: there the name the gateway gave counts."""

    # those seen since the runner started, and whether one of their answers named its end
    named: "collections.OrderedDict[str, bool]" = collections.OrderedDict()
    names: "collections.OrderedDict[str, str]" = collections.OrderedDict()      # by a hash of the turn's credential
    KEPT = 2000

    @classmethod
    def behind(cls, key, name) -> None:
        """The gateway's name for the connection this turn's credential stands for: the maker's own host or nothing,
        and a hash."""
        if key and name:
            cls.names[cls._hash(key)] = str(name)
            while len(cls.names) > cls.KEPT:
                cls.names.popitem(last=False)

    @staticmethod
    def _hash(*what) -> str:
        return hashlib.sha256(json.dumps([str(w) for w in what]).encode()).hexdigest()

    def __init__(self, base: str, key, model) -> None:
        name = self.names.get(self._hash(key), "")
        self.host = (name.split(" ")[0] if name else urllib.parse.urlsplit(str(base)).hostname or "").lower()
        self.id = self._hash(name, "", model) if name else self._hash(base, key, model)

    def names_its_ends(self) -> bool:
        return self.named.get(self.id, False) or any(self.host == h or (h[0] == "." and self.host.endswith(h))
                                                     for h in _NAME_THEIR_ENDS)

    def saw(self, end: bool) -> bool:
        """Note an answer that named its end, or one that did not; True the first time for the second."""
        new = self.id not in self.named
        self.named[self.id] = end or self.named.get(self.id, False)
        while len(self.named) > self.KEPT:
            self.named.popitem(last=False)
        return new and not end


class Answer:
    """One answer: the end of what it said, how it ended ("stop", "length", "unsaid" on an upstream that isn't known to
    say, "" when it broke off), and whether it called a tool."""

    def __init__(self) -> None:
        self.text, self.end, self.tool, self.at = "", "", False, 0.0

    def _say(self, s) -> None:
        if isinstance(s, str):
            self.text = (self.text + s)[-4 * TAIL:]

    def _ended(self, why) -> None:
        if isinstance(why, str) and why:
            self.end = "length" if why.lower().replace("-", "_") in _LENGTH else "stop"

    def line(self, raw: bytes) -> None:
        """One line of the stream."""
        if not raw.startswith(b"data:"):
            return
        raw = raw[5:].strip()
        if raw == b"[DONE]":
            self.end = self.end or "stop"       # closed as it should be, without saying why
            return
        try:
            self.whole(json.loads(raw))
        except ValueError:
            pass

    def whole(self, j) -> None:
        """One event, or the body of an answer that was not streamed."""
        try:
            self._read(j)
        except (AttributeError, TypeError, KeyError, IndexError):      # not a shape known here
            pass

    def _read(self, j) -> None:
        for ch in j.get("choices") or []:                               # chat completions
            if ch.get("index"):
                continue
            part = ch.get("delta") or ch.get("message") or {}
            for c in part["content"] if isinstance(part.get("content"), list) else [{"text": part.get("content")}]:
                self._say(c.get("text"))
            self.tool = self.tool or bool(part.get("tool_calls") or part.get("function_call"))
            self._ended(ch.get("finish_reason"))
        for cand in (j.get("candidates") or [])[:1]:                    # Google
            for p in (cand.get("content") or {}).get("parts") or []:
                if not p.get("thought"):
                    self._say(p.get("text"))
                self.tool = self.tool or "functionCall" in p
            self._ended(cand.get("finishReason"))
        kind = str(j.get("type") or "")
        if kind == "content_block_start":                               # Messages
            self._block(j.get("content_block") or {})
        elif kind == "content_block_delta" and (j.get("delta") or {}).get("type") == "text_delta":
            self._say(j["delta"].get("text"))
        elif kind == "message_delta":
            self._ended((j.get("delta") or {}).get("stop_reason"))
        elif kind == "message_stop":
            self.end = self.end or "stop"
        elif kind == "message":
            for b in j.get("content") or []:
                self._block(b)
            self._ended(j.get("stop_reason"))
        elif kind == "response.output_text.delta":                      # Responses
            self._say(j.get("delta"))
        elif kind == "response.output_item.added":
            self._item(j.get("item") or {})
        elif kind in ("response.completed", "response.incomplete", "response.failed"):
            self._response(j.get("response") or {})
        elif j.get("object") == "response":
            for it in j.get("output") or []:
                self._item(it)
                for c in it.get("content") or []:
                    self._say(c.get("text"))
            self._response(j)

    def _block(self, b: dict) -> None:
        self.tool = self.tool or b.get("type") == "tool_use"
        self._say(b.get("text"))

    def _item(self, it: dict) -> None:
        self.tool = self.tool or str(it.get("type") or "").endswith("_call")

    def _response(self, r: dict) -> None:
        if r.get("status") == "failed":
            return                      # broke off on the provider's side: an error, not an end
        self._ended((r.get("incomplete_details") or {}).get("reason") or r.get("status") or "completed")


def begin(tail: str) -> "Answer | None":
    """An answer to read, or None for a call that isn't a model answer known here."""
    return Answer() if tail.split("?", 1)[0].endswith(_PATHS) else None


def keep(flags: dict, answer: "Answer | None", upstream: "Upstream | None" = None, cleanly: bool = True) -> None:
    """Remember an answer that is over. `cleanly`: its stream was closed, not cut off."""
    if answer is not None:
        if answer.end and upstream:
            upstream.saw(True)
        elif cleanly and upstream and not upstream.names_its_ends():
            answer.end = "unsaid"
            if upstream.saw(False):
                print("[relay] upstream names no end: an answer closed without one is taken as it is", flush=True)
        answer.at = time.monotonic()
        flags.setdefault("answers", collections.deque(maxlen=KEPT)).append(answer)


def last_shown(routes, final: str) -> str:
    """How the answer that `final` ends with ended: "length", "broken" (nothing said it was over), or "" for every other
    case: a normal end, an answer that called a tool, or none that can be told for certain. `routes` are the relay's
    notes on the routes of the turn.

    A good turn must never be called cut. The turn's last answer is known by its words at the end of `final`. An agent may
    have reshaped them, or asked for a title since, so an earlier answer is looked at too, but it has to be all of `final`,
    or a long stretch of it: "Done." is said many times. One such answer that ended well settles it."""
    shown, cut, newest = _words(final), "", True
    kept = [a for flags in list(routes) if isinstance(flags, dict) for a in list(flags.get("answers") or ())]
    for a in sorted(kept, key=lambda a: a.at, reverse=True):
        every = _words(a.text)
        said = every[-TAIL:]
        same = bool(said) and shown.endswith(said) and (newest or every == shown or len(said) == TAIL)
        if same and (a.tool or a.end in ("stop", "unsaid")):
            return ""
        if same and (newest or len(said) >= SURE):
            cut = cut or a.end or "broken"
        newest = False
    return cut
