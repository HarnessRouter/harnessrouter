"""Memories: the tree, the access and the provider seam behind the Harness Memories sub-protocol.

A memory is a node in a tree. It holds records and may have child memories; a grant gives a
principal privileges on a node and the node's descendants inherit it, up to a restricted node, which
stops what flows from above. That much is this module's, and it is the same whichever provider keeps
the records. What a record IS, how it is derived, ranked or consolidated, belongs to the provider
(a memory service the workspace connected) behind the small interface below.

This process keeps no memory of its own: `PROVIDERS` holds the adapters, and a deployment has
memories once one of them is connected. Tests register a fixture provider.

Three rules shape everything here:
  - A question (recall) is asked of a memory and everything below it the caller may read, and each
    answer names the memory it is in: that is how a caller finds where to start. Everything else
    (list, get, the queries) acts on ONE memory, and nothing ever looks above: the caller walks.
  - Access is decided here, on every call, from grants. A provider never sees a principal and cannot
    be asked to widen a read.
  - What is not readable does not exist: a memory, a parent, a reference target the caller may not
    read are answered exactly as one that was never there.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import datetime
import hashlib
import io
import json
import os
import re
import time
import uuid
import weakref

from memory_live import Announced
from memory_tools import REFUSE_STANDING, STANDING_IS_A_PERSONS, set_by_a_person

PRIVILEGES = ("read", "write", "create", "delete")
CORE_TYPES = ("episode", "fact", "note", "procedure", "link", "entity")
# The graph is not a second structure: a record is a node and a reference is an edge. An entity
# (a person, a company, a thing records are about) is a record like any other, and a relationship
# with something to say (who, since when, on whose word) is a `fact` that references its `subject`
# and its `object`. These are the reference names with a defined meaning; any other is carried.
REFERENCE_RELS = ("derived_from", "part_of", "about", "subject", "object")
GRAPH_SCAN = 2000         # records read to answer one graph; past it the answer says it was cut
# A graph answer holds as many nodes as the caller asks for; when more are connected than asked for, `truncated` says so.
_MID = re.compile(r"hmem_[0-9a-f]{32}")
# A memory's name and description are kept whole. _END_USER_MAX bounds an end user's id, not words anyone wrote.
_END_USER_MAX = 480

# The store the records of the TREE live in (memories and grants): the gateway's graph backing,
# bound by app.py at import. Providers keep the records of the memories themselves.
GRAPH = None
PROVIDERS: dict[str, "Provider"] = {}
# How a provider that needs the workspace's own credential gets it: app.py binds a resolver over
# the plug registry, `await CREDENTIALS(org, workspace, provider_id) -> {field: value} | None`.
CREDENTIALS = None
# How a file part's reference is checked and completed: app.py binds a resolver over the server's
# file store, `await FILES(org, file_id) -> {"name", "media_type", "bytes"} | None` (None for a
# file that does not exist or is not this caller's).
FILES = None
# Where a memory's cover is kept (the picture its card shows, made by the console from its schema): app.py binds the
# instance's own file store, the one its other files are kept in, `await COVERS.get(key) / put(key, data) / delete(key)`.
COVERS = None
# Which workspace a member acts in, when it acts in only one: app.py binds `await PLACE_OF(org, principal) -> str | None`,
# an agent's harness's workspace, None for a person (who acts in whichever workspace they open) or anyone unknown.
PLACE_OF = None
COVER_MAX = 512 * 1024
COVER_TYPES = ("image/png", "image/webp")
# The most pixels a cover may have, checked from its header before any pixel is read: a few hundred KB of PNG can say
# it is gigapixels (a decompression bomb). Pillow is told the same, so it refuses one wherever it would read it.
COVER_SIDE = 4096
COVER_PIXELS = COVER_SIDE * COVER_SIDE
_COVER_FORMAT = {"image/png": "PNG", "image/webp": "WEBP"}
_COVER_WORD = {"image/png": "PNG", "image/webp": "WebP"}


def cover_key(org: str, mid: str) -> str:
    """Where one memory's cover is kept: by its organization (hashed, so any id makes a plain key) and its id."""
    return f"memory-covers/{hashlib.sha256(org.encode()).hexdigest()[:32]}/{mid}"


def cover_type(data: bytes) -> str:
    """What a picture is, from its first bytes: image/png, image/webp, or '' for anything else."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def cover_clean(data: bytes, kind: str) -> bytes:
    """The picture made again from its pixels alone, as `kind` (image/png or image/webp): only the PNG and WebP decoders
    ever read it, its size is checked from its header before its pixels are, and what is written back is a fresh image
    with no text, EXIF, colour profile, frames after the first or bytes after its end. Raises MemoryError (422, in
    words) for anything that isn't such a picture."""
    import warnings
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = COVER_PIXELS
    word = _COVER_WORD[kind]
    unread = MemoryError(422, "memory_invalid", f"That picture couldn't be read as a {word}.", "cover")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            im = Image.open(io.BytesIO(data), formats=["PNG", "WEBP"])
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            im = None
        except Exception:  # noqa: BLE001 - whatever a decoder says of bytes that aren't a picture, it's a refusal
            raise unread from None
        try:
            if im is None or im.width * im.height > COVER_PIXELS or max(im.size) > COVER_SIDE:
                raise MemoryError(422, "memory_invalid", "A cover is at most 4096 x 4096 pixels. Send a smaller picture.", "cover")
            if im.format != _COVER_FORMAT[kind]:
                raise unread
            im.seek(0)
            im.load()
            alpha = im.mode in ("RGBA", "LA", "PA", "La", "RGBa") or "transparency" in im.info
            mode = "RGBA" if alpha else "RGB"
            # a new image from the pixels alone: nothing the file carried beside them comes along
            clean = Image.frombytes(mode, im.size, im.convert(mode).tobytes())
        except MemoryError:
            raise
        except Exception:  # noqa: BLE001
            raise unread from None
        finally:
            if im is not None:
                im.close()
    out = io.BytesIO()
    if kind == "image/png":
        clean.save(out, format="PNG", optimize=True)
    else:
        clean.save(out, format="WEBP", lossless=True, method=4)
    return out.getvalue()


# How what is kept is cleaned of credentials before any provider sees it: app.py binds the gateway's own
# redaction (its keys and the shapes of everyone's), `REDACT(text) -> text`. Every writer goes through
# `remember` and `observe` below, a person's request and an agent's tool and a finished task alike.
REDACT = None
# How an engine's error words are cleaned before a person, an agent or the memory's record reads them: whole, without
# the engine's key (`secrets`) or any other credential. app.py sets it (_error_words); without it, REDACT and the keys.
ERROR_WORDS = None


def error_words(text, *secrets) -> str:
    """An engine's or a memory's error, whole, without its key (each of `secrets`) or any other credential."""
    if ERROR_WORDS:
        return ERROR_WORDS(str(text or ""), *secrets)
    out = str(text or "")
    for s in secrets:
        if s and len(str(s)) >= 8:
            out = out.replace(str(s), "[redacted]")
    return clean_text(out)
_ROLES = ("user", "assistant", "system", "tool")
# A record whose title starts with this is the gateway's own probe of an engine (app.py's connect check): it is
# written into a memory of its own and deleted at once, and neither a recall nor a listing ever answers with one.
PROBE_PREFIX = "hr-probe:"


class MemoryError(Exception):
    """A refusal the protocol names; app.py turns it into the error envelope."""

    def __init__(self, status: int, code: str, message: str, param: str | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.param = status, code, message, param


def cursor_at(req: dict, first: int = 0) -> int:
    """A cursor is the `next` an earlier page returned."""
    cursor = req.get("cursor")
    if cursor is None or cursor == "":
        return first
    cursor = str(cursor)
    if not cursor.isascii() or not cursor.isdecimal() or len(cursor) > 10:
        raise MemoryError(422, "memory_invalid", "A cursor is the `next` an earlier page returned.", "cursor")
    at = int(cursor)
    if at < first or at > 2**31 - 1:
        raise MemoryError(422, "memory_invalid", "A cursor is the `next` an earlier page returned.", "cursor")
    return at


# ── a memory's workspace: where it is reached from ─────────────────────────────────────────────
# A memory belongs to the workspace it was made in and is reached only from there (Richard, 2026-11-10): listed, read,
# written, recalled and shared only by someone acting in that workspace, and used only by that workspace's agents.
# Every access check's principals carry the one workspace the caller acts in, `in:<workspace>` (acting_in), which no
# grant can name (_PRINCIPAL). Principals that carry no workspace, or two, reach nothing: a path that forgot to say
# where it acts fails closed instead of reaching every workspace. What was made before workspaces carries none and is
# the Default Workspace's, as everywhere else.
DEFAULT_PLACE = "default"
_IN = "in:"


def place(workspace) -> str:
    """A workspace as memories compare it: none, and the organization's Default Workspace by its other name, are one."""
    ws = str(workspace or "").strip()
    return DEFAULT_PLACE if not ws or ws.endswith("__hr_default") else ws


def place_of(memory: dict) -> str:
    return place((memory or {}).get("workspace"))


def acting_in(workspace) -> str:
    return _IN + place(workspace)


def where(principals) -> str | None:
    """The one workspace these principals act in, or None when they name none or more than one."""
    found = {str(x)[len(_IN):] for x in principals or [] if str(x).startswith(_IN)}
    return next(iter(found)) if len(found) == 1 else None


def placed(principals, workspace) -> list[str]:
    """These principals, acting in this workspace and no other."""
    return [x for x in principals or [] if not str(x).startswith(_IN)] + [acting_in(workspace)]


def _not_found() -> MemoryError:
    return MemoryError(404, "memory_not_found", "No memory with that id.", "memory_id")


def _now_ms() -> str:
    return str(int(time.time() * 1000))


class AtLeast(int):
    """A record count read from a listing that came back at its engine's most: the memory holds this many or more.
    It is a number wherever it is used as one; the memory object keeps the number and says it is a lower bound
    (`records.at_least`), so no reader takes it for the exact count."""


# ── the provider seam ─────────────────────────────────────────────────────────────────────────
class Provider:
    """What a memory provider answers for the memories bound to it. `mid` is the memory's id: the
    provider keeps each memory apart from every other, by a container of its own or by a condition
    it applies itself, and says which in `capabilities()["isolation"]`.

    An adapter implements what its service can do and leaves the rest: an operation left as it is
    here answers `memory_unsupported`, and the capability document must say the same."""

    id = ""

    def capabilities(self) -> dict:
        return {"id": self.id}

    async def bind(self, org: str, workspace: str) -> "Provider":
        """The provider as one workspace reaches it. A provider that needs the workspace's own
        account returns an instance holding that credential, or refuses when none is connected."""
        return self

    async def server_notice(self) -> str:
        """What a person is told of a connected engine that isn't all well: shown where its memory is opened and where an
        engine is chosen (GET /v1/memories/providers). Asked of what `bind` returned."""
        return str(getattr(self, "notice", "") or "")

    async def job(self, mid: str, job_id: str) -> dict | None:
        return None

    async def apply_schema(self, mid: str, schema: dict) -> None:
        """A schema was stored for this memory: a provider that reads one where it isn't handed one on
        each write is told here. Declared by `schema` in the capability document."""
        return None

    def _no(self, what: str):
        raise MemoryError(422, "memory_unsupported", f"This memory's provider does not {what}.")

    async def create(self, mid: str, memory: dict) -> None:
        return None

    async def drop(self, mid: str) -> None:
        return None

    async def count(self, mid: str) -> int:
        """How many records the memory holds: None where it can't be read, an AtLeast where the engine's listing
        stopped at its most and the memory may hold more."""
        return 0

    async def observe(self, mid: str, episodes: list[dict], writer: dict) -> dict:
        """-> {"records": [...], "job": None | {"id", "status"}}: what was written now, and the
        work still running when the provider derives after it answers."""
        self._no("take episodes")

    async def remember(self, mid: str, record: dict, writer: dict) -> dict:
        self._no("take a stated record")

    async def recall(self, mid: str, req: dict) -> dict:
        self._no("answer recall")

    async def recall_many(self, mids: list[str], req: dict) -> dict:
        """One question asked of several memories this provider keeps: results in one ranking, each
        carrying `memory_id`. The default asks every memory at once (a person's task searches the
        person's memory and the agent's, and one after the other was the sum of two searches); a
        provider that can search several in one request overrides it."""
        results, degraded, abstains = [], [], []
        answers = await asyncio.gather(*(self.recall(mid, req) for mid in mids))
        for mid, res in zip(mids, answers):
            results += [{**x, "memory_id": mid} for x in res.get("results") or []]
            degraded += [d for d in res.get("degraded") or [] if d not in degraded]
            abstains.append(bool(res.get("abstain")))
        results.sort(key=lambda x: -(x.get("score") or 0))
        return {"results": results[: int(req.get("limit") or 8)], "degraded": degraded,
                "abstain": bool(abstains) and all(abstains)}

    async def get(self, mid: str, rid: str, as_of: str | None = None) -> dict | None:
        self._no("read one record")

    async def list(self, mid: str, req: dict) -> dict:
        self._no("list records")

    async def revise(self, mid: str, rid: str, patch: dict, writer: dict) -> dict:
        self._no("revise a record")

    async def forget(self, mid: str, rid: str, writer: dict) -> dict:
        self._no("forget a record")

    async def ready_to_change(self, mid: str) -> None:
        """Before a write that changes records already kept (a fact that closes an older value, a contradiction kept on
        both ends): a provider that reads in the background waits here, or refuses with nothing written. Most read
        nothing in the background, so nothing waits."""
        return None

    async def close_episode(self, mid: str, rid: str, writer: dict) -> None:
        """A conversation closed because something it taught was forgotten, and nothing else with it. Where
        a provider's `forget` of an episode takes what it taught along too, it says otherwise here."""
        await self.forget(mid, rid, writer)

    async def erase(self, mid: str, rids: list[str]) -> dict:
        self._no("erase")

    async def history(self, mid: str, rid: str) -> list[dict]:
        self._no("keep history")

    async def prime(self, mid: str, budget: int) -> dict:
        """The memory's standing records (attributes.standing true, active), newest first, cut to
        `budget` tokens with the first always kept: {"records", "tokens", "truncated"}. A provider
        that keeps none answers an empty list, which is what declaring `prime: false` means."""
        return {"records": [], "tokens": 0, "truncated": False}

    async def queries(self, mid: str) -> list[dict]:
        return []

    async def define_query(self, mid: str, q: dict) -> dict:
        self._no("keep named queries")

    async def run_query(self, mid: str, name: str, params: dict) -> dict:
        self._no("keep named queries")

    async def free_query(self, mid: str, language: str, statement: str, params: dict, write: bool) -> dict:
        self._no("run a query written by the caller")

    async def types(self) -> list[dict]:
        return []

    async def operate(self, mid: str, rid: str, name: str, body: dict, writer: dict) -> dict:
        self._no("offer operations on a record")

    async def operation_requires(self, mid: str, rid: str, name: str) -> str:
        self._no("offer operations on a record")

    async def consolidate(self, mid: str, budget: dict | None, trigger: str) -> dict:
        self._no("consolidate through the protocol")

    async def consolidations(self, mid: str) -> list[dict]:
        return []

    async def consolidation(self, mid: str, run: str) -> dict | None:
        return None

    async def consolidation_changes(self, mid: str, run: str) -> list[dict]:
        self._no("report what a consolidation changed")

    async def revert_consolidation(self, mid: str, run: str, writer: dict) -> dict:
        self._no("revert a consolidation")


PROPERTY_TYPES = ("text", "choice", "date", "number", "yesno")


# The prefix of the fields this server keeps on a provider's own records (hr_stated, hr_text, ...): a schema never names
# one, so nothing a provider extracts into a schema's types can carry one.
OWN_FIELDS = "hr_"


def schema_clean(raw: dict | None) -> dict:
    """A memory's schema as stored: {types: [{name, description, properties: [{name, type, description, options}]}],
    relations: [{name, description, from, to}]}. Refused in words, whole."""
    raw = raw if isinstance(raw, dict) else {}
    types, seen = [], set()
    for t in raw.get("types") or []:
        name = str((t or {}).get("name") or "").strip()
        if not name.isidentifier():
            raise MemoryError(422, "memory_invalid", f"A type's name must be one word of letters and digits: {name!r}.", "types")
        if name.lower().startswith(OWN_FIELDS):
            raise MemoryError(422, "memory_invalid", f"Names starting with {OWN_FIELDS} are reserved for HarnessRouter's own fields: {name!r}.", "types")
        if name in seen:
            raise MemoryError(422, "memory_invalid", f"Two types are called {name}.", "types")
        seen.add(name)
        props = []
        for p in t.get("properties") or []:
            pn = str((p or {}).get("name") or "").strip()
            pt = str((p or {}).get("type") or "text")
            if not pn.isidentifier() or pt not in PROPERTY_TYPES:
                raise MemoryError(422, "memory_invalid", f"{name}: a property needs a one-word name and a type of {', '.join(PROPERTY_TYPES)}.", "types")
            if pn.lower().startswith(OWN_FIELDS):
                raise MemoryError(422, "memory_invalid", f"{name}: names starting with {OWN_FIELDS} are reserved for HarnessRouter's own fields: {pn!r}.", "types")
            props.append({"name": pn, "type": pt, "description": str(p.get("description") or ""), **({"options": [str(x) for x in p["options"]]} if p.get("options") else {})})
        types.append({"name": name, "description": str(t.get("description") or ""), "properties": props, **({k: t[k] for k in ("color", "icon", "x", "y", "caption") if k in t})})
    rels = []
    for r in raw.get("relations") or []:
        rn = str((r or {}).get("name") or "").strip()
        if not rn.replace("_", "").isalnum():
            raise MemoryError(422, "memory_invalid", f"A relation's name must be one word: {rn!r}.", "relations")
        if str(r.get("from")) not in seen or str(r.get("to")) not in seen:
            raise MemoryError(422, "memory_invalid", f"{rn} must join two types of this schema.", "relations")
        rels.append({"name": rn, "description": str(r.get("description") or ""), "from": str(r["from"]), "to": str(r["to"]), **({"color": str(r["color"])} if r.get("color") else {})})
    return {"types": types, "relations": rels}


def schema_of(memory: dict) -> dict:
    try:
        return json.loads(memory.get("schema") or "{}") or {"types": [], "relations": []}
    except (TypeError, ValueError):
        return {"types": [], "relations": []}


def check_against_schema(memory: dict, record: dict) -> None:
    """A stated record that names a schema type is held to it, whichever provider keeps it. A type the
    schema doesn't name passes, and so does a field it doesn't list: a schema says what is known, not all there is."""
    want = str((record.get("attributes") or {}).get("entity_type") or "")
    t = next((x for x in schema_of(memory).get("types") or [] if x["name"] == want), None)
    if not t:
        return
    attrs = record.get("attributes") or {}
    for p in t.get("properties") or []:
        v = attrs.get(p["name"])
        if v is None:
            continue
        bad = (p["type"] == "number" and (isinstance(v, bool) or not isinstance(v, (int, float)))) or (p["type"] == "yesno" and not isinstance(v, bool)) or \
              (p["type"] == "choice" and p.get("options") and str(v) not in p["options"])
        if bad:
            raise MemoryError(422, "memory_invalid", f"{want}.{p['name']} must be a {p['type']}" + (f": one of {', '.join(p['options'])}." if p["type"] == "choice" and p.get("options") else "."), f"attributes.{p['name']}")


async def provider_of(memory: dict) -> Provider:
    """The provider behind a memory, bound to the memory's own workspace."""
    p = PROVIDERS.get(str(memory.get("provider") or ""))
    if p is None:
        raise MemoryError(503, "memory_unavailable", "This memory's provider is not connected.")
    # Every writer comes through here, so this is where a write gets told to whoever has the memory open. A person's
    # memory is watched from the agent's memory above it (what a person looking at the agent has open): that hears
    # that something below changed, and nothing of what (memory_live.tell).
    above = (str(memory["end_user_of"]),) if memory.get("end_user_of") else ()
    return Announced(await p.bind(str(memory.get("org") or ""), str(memory.get("workspace") or "") or "default"), above)


def field_of(record: dict, field: str):
    cur = record
    for part in str(field).split("."):
        cur = cur.get(part) if isinstance(cur, dict) else None
    return cur


_VENDOR_PATH = re.compile(r"[A-Za-z0-9_\-./]*")


def vendor_path(path: str) -> str:
    """A path on a vendor's server, checked as the one place every id on its way there passes. Record ids
    come from callers and agents and go into these paths. A vendor's router happens to refuse `..` today,
    but a proxy in front of it may resolve it or decode `%2e`, and that would be a way into another
    memory. So anything but plain id characters is no record at all, and nothing is sent."""
    if not _VENDOR_PATH.fullmatch(path or "") or ".." in path:
        raise MemoryError(404, "memory_record_not_found", "No such record in this memory.", "record_id")
    return path


def matches(record: dict, flt) -> bool:
    """One record against a protocol filter: {"field", "op", "value"}, {"and": [...]}, {"or": [...]}.
    A provider that cannot express a filter itself applies it here and says so in `degraded`."""
    if not flt:
        return True
    if "and" in flt:
        return all(matches(record, f) for f in flt["and"])
    if "or" in flt:
        return any(matches(record, f) for f in flt["or"])
    v, op, want = field_of(record, flt.get("field")), flt.get("op", "eq"), flt.get("value")
    if op == "eq":
        return v == want
    if op == "in":
        return v in (want or [])
    if op in ("gte", "lte", "gt", "lt"):
        return v is not None and {"gte": v >= want, "lte": v <= want, "gt": v > want, "lt": v < want}[op]
    if op == "contains":
        return str(want).lower() in str(v or "").lower()
    raise MemoryError(422, "memory_invalid", f"Unknown filter operator `{op}`.", "filters")


# ── the tree ──────────────────────────────────────────────────────────────────────────────────
def _anc(memory: dict) -> list[str]:
    """Ancestor ids, root first: stamped at create and on a move, so placement costs no query."""
    return [x for x in str(memory.get("anc") or "").split(",") if x]


# One listing's own read of the organization's memories: a list (roots, children, given) reads them all once, and the
# walks it makes for each one (its chain, its parent, its ancestors) take each memory from that same read instead of asking
# the store again, one ancestor at a time. Only for the length of that one listing; the same checks apply to a row taken
# from it as to one read alone.
_LOADED: contextvars.ContextVar[dict | None] = contextvars.ContextVar("memory_loaded", default=None)
# ...and the organization's grants indexed by the memory they are on, from one read for that same listing: each check
# takes the grants on its own chain from the index instead of scanning every grant of the organization
_GRANT_IX: contextvars.ContextVar[dict | None] = contextvars.ContextVar("memory_grant_index", default=None)


@contextlib.contextmanager
def _listing(rows: list[dict], grants: list[dict]):
    """One listing's reads, for as long as it runs: each memory taken from `rows` (the organization's memories, read
    once), and each check given the grants on its own chain from `grants` (the organization's, read once). The checks
    are the same ones, on the same rows: only where a row comes from changes."""
    token = _LOADED.set({str(m["id"]): dict(m) for m in rows if m.get("id")})
    ix: dict[str, list] = {}
    for g in grants:
        ix.setdefault(str(g.get("memory_id") or ""), []).append(g)
    index = _GRANT_IX.set(ix)
    try:
        yield
    finally:
        _GRANT_IX.reset(index)
        _LOADED.reset(token)


async def _load(org: str, mid: str) -> dict | None:
    if not mid or not _MID.fullmatch(mid):
        return None
    seen = _LOADED.get()
    # a copy each time, as a read from the store is: nothing a walk writes into one row reaches another check
    v = dict(seen[mid]) if seen is not None and mid in seen else None
    if v is None:
        v = await GRAPH.get(mid, label="Memory")
    if not v or str(v.get("org") or "") != org or str(v.get("deleted") or "0") == "1":
        return None
    return v


async def _chain(org: str, memory: dict) -> list[dict]:
    """The memory and the ancestors whose grants reach it, nearest first: the walk leaves a node only
    when that node is not restricted, so a restricted node is included and then ends the chain."""
    out, cur = [memory], memory
    for aid in reversed(_anc(memory)):
        if str(cur.get("restricted") or "0") == "1":
            break
        cur = await _load(org, aid)
        if cur is None:
            break
        out.append(cur)
    return out


# ── the organization's grants, read once for a moment ─────────────────────────────────────────
# Every access check reads the organization's grants, and a turn's start makes dozens of them: the memories its agent
# holds, each one's ancestors, what a recall reaches, the memory each finding's references name. So one read answers
# for GRANTS_TTL_S on this replica, and every grant written here (grant, ungrant, revoke, a person's own) drops it at
# once. A grant taken away on another replica is still read here for at most GRANTS_TTL_S. 0 reads them every time.
GRANTS_TTL_S = float(os.environ.get("HR_MEMORY_GRANTS_TTL_S", "3"))
_GRANTS: dict[tuple[int, str], tuple[float, list[dict]]] = {}
_GRANTS_GEN = 0


async def _org_grants(org: str) -> list[dict]:
    key = (id(GRAPH), org)
    hit = _GRANTS.get(key)
    began = time.monotonic()
    if hit and began - hit[0] < GRANTS_TTL_S:
        return hit[1]
    gen = _GRANTS_GEN
    rows = await GRAPH.find("MemoryGrant", {"org": org})
    # a grant written while this read was out may be missing from it: kept only when nothing was written meanwhile,
    # and never an empty answer, which is also what a store that failed to answer says
    if rows and GRANTS_TTL_S > 0 and gen == _GRANTS_GEN:
        _GRANTS[key] = (began, rows)
    return rows


def grants_changed(org: str = "") -> None:
    """A grant was written: the next access check reads them again (all organizations' when none is named)."""
    global _GRANTS_GEN
    _GRANTS_GEN += 1
    for k in [k for k in _GRANTS if not org or k[1] == org]:
        _GRANTS.pop(k, None)


# A key minted for no one (no member) owns what it creates as itself: created_by "key:<key id>", and its principal is
# that same string (memory_routes.principals_of). A member's created_by is their bare id, matched as member:<id>. The
# prefix is reserved: a member id that starts with it is no one (creator_of, principals_of), so a person can never be
# named to hold what a key made. Before, such a key's memories were stamped created_by "" and reached by no caller, the
# key that made them included (UHP conformance ME-01..13 on 0.41.16).
KEY_PREFIX = "key:"


def creator_of(caller: dict) -> str:
    """Who a caller creates as: its member, or a key minted for no one as key:<key id>; '' when it is neither (a
    member under the reserved prefix included), and create() refuses that."""
    member = str(caller.get("member") or "")
    if member:
        return "" if member.startswith(KEY_PREFIX) else member
    if caller.get("via") == "api_key" and caller.get("key_id"):
        return KEY_PREFIX + str(caller["key_id"])
    return ""


def creator_principal(created_by) -> str:
    """The principal a node's creator holds all four privileges as: key:<id> for a key, member:<id> for a member,
    and no one for an empty creator (a node made before keys were creators is reached through grants only)."""
    c = str(created_by or "")
    if not c:
        return ""
    return c if c.startswith(KEY_PREFIX) else f"member:{c}"


async def effective(org: str, memory: dict, principals: list[str]) -> list[str]:
    """The privileges these principals hold on the memory: every grant on it and on the ancestors
    the cutoff-aware chain reaches. The creator of a node holds all four on it, an implicit grant
    that flows down like any other. Nothing, from any workspace but the memory's own (acting_in)."""
    if where(principals) != place_of(memory):
        return []
    chain = await _chain(org, memory)
    ids = {str(m["id"]) for m in chain}
    privs: set[str] = set()
    for m in chain:
        creator = creator_principal(m.get("created_by"))
        if creator and creator in principals:
            return list(PRIVILEGES)
    ix = _GRANT_IX.get()
    # in a listing, only the grants on this memory's chain (the listing's one index of them); elsewhere, every grant
    for g in ([g for mid in ids for g in ix.get(mid, ())] if ix is not None else await _org_grants(org)):
        if str(g.get("memory_id") or "") in ids and str(g.get("principal") or "") in principals \
                and str(g.get("deleted") or "0") != "1":
            privs.update(p for p in json.loads(g.get("privileges") or "[]") if p in PRIVILEGES)
    return [p for p in PRIVILEGES if p in privs]


async def need(org: str, mid: str, principals: list[str], privilege: str) -> tuple[dict, list[str]]:
    """The memory, if these principals hold `privilege` on it. Holding nothing on it is `not found`;
    seeing it and lacking this privilege is `forbidden`."""
    m = await _load(org, mid)
    if m is None:
        raise _not_found()
    privs = await effective(org, m, principals)
    if not privs:
        raise _not_found()
    if privilege not in privs:
        raise MemoryError(403, "memory_forbidden", f"This needs `{privilege}` on the memory.")
    return m, privs


# A count is shown beside a memory, so it never holds the memories up: an engine gets COUNT_WAIT_S to answer one, and
# after a wait in vain that connection is asked for none for COUNT_REST_S. Without the second, a list of 140 memories on an
# engine that accepts calls and answers none waited the engine's whole timeout again and again, a dozen at a time.
COUNT_WAIT_S, COUNT_REST_S = 5.0, 30.0
_count_rests: dict[tuple[str, str, str], float] = {}


async def _count(org: str, memory: dict):
    """How many records a memory holds, or None: its engine can't be reached or didn't say in time. Unknown, not zero."""
    where = (org, str(memory.get("provider") or ""), str(memory.get("workspace") or "") or "default")
    if _count_rests.get(where, 0.0) > time.monotonic():
        return None
    try:
        async with asyncio.timeout(COUNT_WAIT_S):
            n = await (await provider_of(memory)).count(str(memory["id"]))
    except TimeoutError:
        _count_rests[where] = time.monotonic() + COUNT_REST_S
        return None
    except MemoryError:
        return None
    _count_rests.pop(where, None)
    return n


async def out(org: str, memory: dict, principals: list[str], privs: list[str] | None = None, *,
              count: bool = True, kids: int | None = None) -> dict:
    """The memory object as this caller sees it: ancestors only as far up as it may see. `count: False` leaves its
    record count unknown (null) and asks the provider nothing; `kids`, when the caller already has it, is how many
    memories are in it."""
    privs = privs if privs is not None else await effective(org, memory, principals)
    anc, seen = [], []
    for aid in _anc(memory):
        a = await _load(org, aid)
        seen.append(aid if a and await effective(org, a, principals) else None)
    # contiguous from the parent upward: an ancestor past one the caller cannot see is not shown
    for aid in reversed(seen):
        if aid is None:
            break
        anc.insert(0, aid)
    parent = str(memory.get("parent_id") or "")
    if kids is None:
        kids = len([k for k in await GRAPH.find("Memory", {"org": org, "parent_id": memory["id"]})
                    if str(k.get("deleted") or "0") != "1"])
    n = await _count(org, memory) if count else None
    return {"id": memory["id"], "object": "memory", "name": memory.get("name") or "",
            "description": memory.get("description") or "",
            "parent_id": parent if parent and parent in anc else None, "ancestors": anc,
            "restricted": str(memory.get("restricted") or "0") == "1",
            "provider": memory.get("provider") or "", "engine": memory.get("provider") or "", "privileges": privs,
            # a count the engine's listing stopped short of keeps its number and says it is a lower bound
            "records": {"count": int(n), "at_least": True} if isinstance(n, AtLeast) else {"count": n},
            "children": {"count": kids},
            "createdAt": int(memory.get("created_at") or 0), "updatedAt": int(memory.get("updated_at") or 0),
            "last_used_at": _ms_or_none(memory.get("last_used_at")), "last_ok_at": _ms_or_none(memory.get("last_ok_at")),
            "last_error": str(memory.get("last_error") or "") or None, "last_error_at": _ms_or_none(memory.get("last_error_at")),
            # its card's picture: when it was made (the console names it in the address it reads it from) and which
            # drawing it shows, so the console makes another only when the drawing changes
            "cover_at": _ms_or_none(memory.get("cover_at")), "cover_sig": str(memory.get("cover_sig") or "") or None,
            # who a person's memory is for: the operator's to see (they may delete it), never the agent's
            **({"end_user": str(memory["end_user"])} if memory.get("end_user") and "delete" in privs else {}),
            # the caller's own (Richard 11-10): a person's memory for the person asking, which their console opens first
            **({"yours": True} if memory.get("end_user") and f"member:{memory['end_user']}" in principals else {})}


def _ms_or_none(v) -> int | None:
    try:
        n = int(str(v or "0"))
    except ValueError:
        return None
    return n or None


def _brief(o: dict) -> dict:
    return {k: o[k] for k in ("id", "name", "description", "records", "children", "privileges")}


async def neighbours(org: str, memory: dict, principals: list[str]) -> dict:
    """Where the caller can go from here: the parent and the direct children it may read."""
    res: dict = {"children": []}
    pid = str(memory.get("parent_id") or "")
    if pid:
        p = await _load(org, pid)
        if p:
            pp = await effective(org, p, principals)
            if "read" in pp:
                res["parent"] = _brief(await out(org, p, principals, pp))
    for k in sorted(await GRAPH.find("Memory", {"org": org, "parent_id": memory["id"]}),
                    key=lambda x: (str(x.get("name") or "").casefold(), str(x["id"]))):
        if str(k.get("deleted") or "0") == "1":
            continue
        kp = await effective(org, k, principals)
        if "read" in kp:
            res["children"].append(_brief(await out(org, k, principals, kp)))
    return res


def _clean(name, description) -> tuple[str, str]:
    name = str(name or "").strip()
    if not name:
        raise MemoryError(422, "memory_invalid", "Give the memory a name.", "name")
    return name, str(description or "").strip()


async def create(org: str, member: str, workspace: str, principals: list[str], *, name, description="",
                 parent_id=None, restricted=False, provider="", extra: dict | None = None) -> dict:
    """`extra`: the server's own properties for the memory (app.py's `provisioned_for`), never a caller's."""
    name, description = _clean(name, description)
    if not member:
        # a memory no caller could ever reach: refused, never made (creator_of says who can create)
        raise MemoryError(403, "memory_forbidden", "This credential can't own a memory. Use a console session or an API key.")
    prov = str(provider or "").strip()
    parent = None
    if parent_id:
        parent, _ = await need(org, str(parent_id), principals, "create")
        prov = prov or str(parent.get("provider") or "")
    return await _make(org, member, workspace, name, description, parent, restricted, prov, extra=extra)


async def _make(org: str, member: str, workspace: str, name: str, description: str, parent: dict | None,
                restricted: bool, prov: str, mid: str = "", extra: dict | None = None) -> dict:
    """The memory written: the provider told first, then the tree. Access is the caller's to have checked."""
    if prov not in PROVIDERS:
        raise MemoryError(422, "memory_invalid",
                          "Name a connected memory provider." if prov else
                          "No memory provider is connected: connect one, then create the memory.", "provider")
    bound = await PROVIDERS[prov].bind(org, workspace or "default")     # refuses when the workspace has not connected it
    anc = (_anc(parent) + [str(parent["id"])]) if parent else []
    mid, now = mid or "hmem_" + uuid.uuid4().hex, _now_ms()
    props = {"org": org, "workspace": workspace, "name": name, "description": description,
             "parent_id": str((parent or {}).get("id") or ""), "anc": ",".join(anc), "restricted": "1" if restricted else "0",
             "provider": prov, "created_by": member, "created_at": now, "updated_at": now, "deleted": "0", **(extra or {})}
    await bound.create(mid, {"id": mid, **props})
    await GRAPH.upsert("Memory", mid, props, raise_on_fail=True)
    return {"id": mid, **props}


# ── one person's memory under an agent's ─────────────────────────────────────────────────────────
# An agent that serves many people keeps what it learns about each in a memory of that person's own, below
# the agent's memory: restricted, so nothing granted above or beside reaches it, made the first time that
# person's task needs it. Its id and name come from a hash of who the person is, so a second task for the
# same person finds the same memory, from any replica, and two first tasks at once make one. The person's
# own string is a property the operator sees (they created the agent's memory, so they hold all four on
# this one too); the agent sees "this person's memory".
#
# Who reaches it is one principal, `x.enduser:<agent memory id>.<hash>`, granted read and write on it and
# on nothing else. A task for that person acts as the agent AND that principal: it reads the agent's memory
# and its own person's, never another person's (each is restricted, and granted to another principal), and
# it writes only where that principal may, which is its own person's memory. The agent alone, outside any
# person's task, reaches no person's memory at all.
END_USER_KIND = "x.enduser"
_PERSON_DESC = "This person's memory: what they told the agent and what it learned about them."


def end_user_hash(user: str) -> str:
    return hashlib.sha256(str(user).encode()).hexdigest()[:24]


def end_user_principal(parent_id: str, user: str) -> str:
    return f"{END_USER_KIND}:{parent_id}.{end_user_hash(user)}"


def end_user_mid(parent_id: str, user: str) -> str:
    return "hmem_" + hashlib.sha256(f"{parent_id}\n{end_user_hash(user)}".encode()).hexdigest()[:32]


# A person's memory, once found or made, is the same memory on every task of theirs: found again from here for
# PEOPLE_TTL_S on this replica, and forgotten here the moment it or the agent's memory above it is deleted (unmake).
PEOPLE_TTL_S = float(os.environ.get("HR_MEMORY_PEOPLE_TTL_S", "60"))
_PEOPLE: dict[tuple[int, str, str, str], tuple[float, dict, str]] = {}


async def end_user_node(org: str, parent: dict, user: str) -> tuple[dict, str]:
    """(this person's memory under `parent`, the principal that reaches it), made on first use. A trusted
    path: the caller has resolved the agent, its memory and the person; nothing here takes a caller's word."""
    user = str(user or "").strip()
    if not user:
        raise MemoryError(422, "memory_invalid", "A person's memory needs to know who the person is.", "user")
    pid = str(parent["id"])
    key = (id(GRAPH), org, pid, end_user_hash(user))
    hit = _PEOPLE.get(key)
    if hit and time.monotonic() - hit[0] < PEOPLE_TTL_S:
        return hit[1], hit[2]
    principal, mid = end_user_principal(pid, user), end_user_mid(pid, user)
    node = await _load(org, mid)
    # named after the person (Richard 11-10): one named by a hash read as an empty stranger to the person it was for
    named = user[:_END_USER_MAX]
    if node is not None and str(node.get("name") or "") == end_user_hash(user):
        await GRAPH.upsert("Memory", mid, {"name": named}, raise_on_fail=True)
        node = {**node, "name": named}
    if node is None:
        node = await _make(org, str(parent.get("created_by") or ""), str(parent.get("workspace") or ""),
                           named, _PERSON_DESC, parent, True, str(parent.get("provider") or ""), mid=mid,
                           extra={"end_user": user[:_END_USER_MAX], "end_user_hash": end_user_hash(user), "end_user_of": pid})
    if not any(str(g.get("principal") or "") == principal and str(g.get("deleted") or "0") != "1"
               and set(json.loads(g.get("privileges") or "[]")) >= {"read", "write"}
               for g in await GRAPH.find("MemoryGrant", {"org": org, "memory_id": mid})):
        await _put_grant(org, mid, principal, ["read", "write"], "server")
    if PEOPLE_TTL_S > 0:
        _PEOPLE[key] = (time.monotonic(), node, principal)
    return node, principal


def _people_forget(ids: set[str]) -> None:
    """These memories are gone: no person's task finds its memory among them, or under them, from here."""
    for k in [k for k, v in _PEOPLE.items() if k[2] in ids or str(v[1].get("id") or "") in ids]:
        _PEOPLE.pop(k, None)


# ── what a memory says about its own health, and when it was last used ──────────────────────────
# `last_error` is one plain sentence, whole and without a credential (error_words), for the last thing that failed when
# this memory was written to or its
# engine reached (an observe, a remember, a connect), with `last_error_at`; `last_ok_at` is the last time one
# worked. A reader compares the two. `last_used_at` is the last time an agent read or wrote it. Written at
# most once a minute per memory and kind on this replica: a busy memory is not a write per call.
# `write_error_at` is when a write through the engine last failed (`write`: not a connection someone was refused
# while the working one stayed): app.py reads it, against `last_ok_at`, to tell an engine that answers but can't keep
# anything (_memory_engines_failing).
_MARKED: dict[tuple[str, str], float] = {}
MARK_EVERY_S = 60.0


async def mark(org: str, mid: str, error: str = "", *, used: bool = False, write: bool = True) -> None:
    now = time.time()
    if error:
        at = _now_ms()
        props = {"last_error": " ".join(error_words(error).split()) or "It failed.",
                 "last_error_at": at, **({"write_error_at": at} if write else {})}
        # the next success anywhere is written at once, not up to a minute later: whether an engine is failing is read
        # off the newest failure and the newest success of its memories
        for k in [k for k in _MARKED if k[1] == "ok"]:
            _MARKED.pop(k, None)
    else:
        key = (mid, "used" if used else "ok")
        if now - _MARKED.get(key, 0.0) < MARK_EVERY_S:
            return
        _MARKED[key] = now
        props = {"last_used_at" if used else "last_ok_at": _now_ms()}
    try:
        if await _load(org, mid):
            await GRAPH.upsert("Memory", mid, props)
    except Exception:  # noqa: BLE001 - a health note never fails what it describes
        pass


async def used(org: str, memory: dict) -> None:
    """An agent read or wrote this memory: it and the memory a person's memory is under, both."""
    await mark(org, str(memory["id"]), used=True)
    if memory.get("end_user_of"):
        await mark(org, str(memory["end_user_of"]), used=True)


def is_probe(record: dict) -> bool:
    return str((record or {}).get("title") or "").startswith(PROBE_PREFIX)


def clean_text(text: str) -> str:
    return REDACT(text) if REDACT and text else text


def _clean_parts(parts):
    if isinstance(parts, str):
        return clean_text(parts)
    out = []
    for p in parts or []:
        if isinstance(p, dict) and isinstance(p.get("text"), str):
            p = {**p, "text": clean_text(p["text"])}
        if isinstance(p, dict) and isinstance(p.get("name"), str):
            p = {**p, "name": clean_text(p["name"])}       # who said it: a person's own string, cleaned like their words
        out.append(p)
    return out


def clean_record(record: dict) -> dict:
    """A record with every credential in its words taken out: the title, each text part, each attribute
    that is text. What a person pasted into a conversation is not what a memory keeps."""
    if not REDACT:
        return record
    attrs = {k: (clean_text(v) if isinstance(v, str) else v) for k, v in (record.get("attributes") or {}).items()}
    return {**record, "title": clean_text(str(record.get("title") or "")), "content": _clean_parts(record.get("content")),
            "attributes": attrs}


async def observe(prov: "Provider", mid: str, episodes: list[dict], writer: dict) -> dict:
    """Episodes kept, cleaned first. Every observer comes through here: a person's request and a finished task."""
    _no_agent_standing(writer, *[{k: v for k, v in (e.get("attributes") or {}).items() if k == "standing"} for e in episodes])
    return await prov.observe(mid, [{**e, "content": _clean_parts(e.get("content"))} for e in episodes], writer)


_UNREAD_BELOW = "The memories below this one couldn't be read just now, so nothing was deleted. Try again in a moment."


async def _subtree(org: str, mid: str, *, strict: bool = False) -> list[dict]:
    """The memory's descendants, parents before children: one level per pass. `strict`: a level that could not be
    read raises, where the plain read answers it as "nothing below" (GRAPH.find swallows a failed read into []).
    Whatever decides a delete reads strictly: "nothing below" means no person's memory to keep, and no grant below."""
    found, frontier = [], [mid]
    while frontier:
        nxt = []
        for pid in frontier:
            if strict:
                try:
                    kids = await GRAPH.find_strict("Memory", {"org": org, "parent_id": pid})
                except Exception as e:  # noqa: BLE001 - the store could not answer
                    raise MemoryError(503, "memory_unavailable", _UNREAD_BELOW) from e
            else:
                kids = await GRAPH.find("Memory", {"org": org, "parent_id": pid})
            for k in kids:
                if str(k.get("deleted") or "0") != "1":
                    found.append(k)
                    nxt.append(str(k["id"]))
        frontier = nxt
    return found


async def update(org: str, mid: str, principals: list[str], patch: dict) -> dict:
    m, privs = await need(org, mid, principals, "write")
    props: dict = {}
    if "name" in patch or "description" in patch:
        props["name"], props["description"] = _clean(patch.get("name", m.get("name")),
                                                     patch.get("description", m.get("description")))
    if "restricted" in patch and bool(patch["restricted"]) != (str(m.get("restricted") or "0") == "1"):
        if "delete" not in privs:      # who inherits is access; changing it is changing access
            raise MemoryError(403, "memory_forbidden", "Changing `restricted` needs `delete` on the memory.")
        props["restricted"] = "1" if patch["restricted"] else "0"
    if "parent_id" in patch and str(patch["parent_id"] or "") != str(m.get("parent_id") or ""):
        if "delete" not in privs:
            raise MemoryError(403, "memory_forbidden", "Moving a memory needs `delete` on it.")
        new_parent, anc = str(patch["parent_id"] or ""), []
        if new_parent:
            p, _ = await need(org, new_parent, principals, "create")
            anc = _anc(p) + [str(p["id"])]
            if mid in anc or new_parent == mid:
                raise MemoryError(422, "memory_invalid", "A memory cannot be moved under itself.", "parent_id")
        props["parent_id"], props["anc"] = new_parent, ",".join(anc)
        for k in await _subtree(org, mid):      # every descendant's placement follows
            tail = _anc(k)[_anc(k).index(mid):]
            await GRAPH.upsert("Memory", str(k["id"]), {"anc": ",".join(anc + tail)}, raise_on_fail=True)
    if props:
        props["updated_at"] = _now_ms()
        await GRAPH.upsert("Memory", mid, props, raise_on_fail=True)
    return {**m, **props}


async def delete(org: str, mid: str, principals: list[str]) -> list[str]:
    m, _ = await need(org, mid, principals, "delete")
    return await unmake(org, m)


async def unmake(org: str, m: dict) -> list[str]:
    """The memory and everything below it gone, at its engine and here: `delete` once access is checked, and the
    server's own undoing of a memory it made a moment ago (app.py's provisioning, when a later step failed). What is
    below is read strictly and before anything is dropped: a read that fails drops nothing, where it once dropped the
    memory and left the people's memories below it with nothing above them."""
    mid = str(m["id"])
    gone = []
    below = await _subtree(org, mid, strict=True)
    try:
        for x in [m] + below:
            try:
                await (await provider_of(x)).drop(str(x["id"]))
            except MemoryError:
                pass                       # a provider that is gone cannot hold what is being deleted
            await GRAPH.upsert("Memory", str(x["id"]), {"deleted": "1", "updated_at": _now_ms()}, raise_on_fail=True)
            gone.append(str(x["id"]))
            await drop_cover(org, x)
    finally:
        _people_forget({mid, *gone})
    return gone


async def drop_cover(org: str, memory: dict) -> None:
    """A deleted memory's cover, gone with it. A store that fails to answer leaves a picture nothing can read any more
    (its memory is gone), never a memory half deleted."""
    if not COVERS or not memory.get("cover_at"):
        return
    try:
        await COVERS.delete(cover_key(org, str(memory["id"])))
    except Exception as e:  # noqa: BLE001 - the memory is deleted whatever this did
        print(f"[memories] {memory.get('id')}: its cover could not be removed: {type(e).__name__}", flush=True)


# How many memories one recall may search. A subtree can hold a node per customer; past this the
# answer says it was cut, and the caller narrows by starting lower in the tree.
RECALL_MAX_MEMORIES = 200


async def reach_below(org: str, memory: dict, principals: list[str], depth: int | None = None) -> tuple[list[dict], bool]:
    """The memory and every descendant these principals may read, nearest first, and whether the
    list was cut. A descendant is judged on its own: one under a restricted node the caller cannot
    read is still reached when the caller holds a grant on it, and the node between is never named."""
    found, frontier, level, cut = [memory], [str(memory["id"])], 0, False
    while frontier and (depth is None or level < depth):
        nxt = []
        for pid in frontier:
            for k in await GRAPH.find("Memory", {"org": org, "parent_id": pid}):
                if str(k.get("deleted") or "0") == "1":
                    continue
                nxt.append(str(k["id"]))
                if "read" in await effective(org, k, principals):
                    if len(found) >= RECALL_MAX_MEMORIES:
                        cut = True
                    else:
                        found.append(k)
        frontier, level = nxt, level + 1
    return found, cut


def tokens_of(text: str) -> int:
    """An estimate of the tokens a text costs: an ASCII character a quarter of a token, any other
    two thirds (Chinese runs near 1.5 characters a token), rounded up."""
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    return -(-(ascii_n * 3 + (len(text) - ascii_n) * 8) // 12)


def record_words(r: dict) -> str:
    """What a record says, as one text: its title and the words of its parts."""
    parts = [str(r.get("title") or "")] + [str(p.get("text") or "") for p in r.get("content") or [] if isinstance(p, dict)]
    return "\n".join(x for x in parts if x)


def drawn_by_the_engine(r: dict) -> bool:
    """Whether an engine drew a record from another one: written by the provider and derived from another record. What
    an engine draws never stands, whatever its attributes say: an observed turn's attributes reach every fact drawn
    from it (Mem0 copies an add's metadata onto each), so `standing` sent with a conversation put what an engine made
    of it into every later agent's instructions. Any record someone wrote may stand (protocol 2026-10-19 §4.4), a
    conversation kept as it happened among them; a record the server revised on a member's behalf (a contradiction
    noted, its time closed) still does."""
    w = r.get("written_by") if isinstance(r.get("written_by"), dict) else {}
    return w.get("kind") == "provider" and any(isinstance(x, dict) and x.get("rel") == "derived_from" for x in r.get("references") or [])


def within_budget(rows: list[dict], budget: int) -> dict:
    """A provider's answer to `prime`: its standing records, newest first, cut to `budget` tokens
    with the first always kept. What an engine drew is never counted (drawn_by_the_engine), before the cut."""
    rows = sorted([x for x in rows if not drawn_by_the_engine(x)], key=lambda x: str((x.get("time") or {}).get("written_at") or ""), reverse=True)
    kept, used, cut = [], 0, False
    for x in rows:
        cost = tokens_of(record_words(x))
        if kept and used + cost > budget:
            cut = True
            continue
        kept.append(x)
        used += cost
    return {"records": kept, "tokens": used, "truncated": cut}


def _provider_key(memory: dict) -> tuple[str, str, str]:
    return (str(memory.get("provider") or ""), str(memory.get("org") or ""), str(memory.get("workspace") or "") or "default")


async def _cancel_tasks(tasks: list[asyncio.Task]) -> None:
    if not tasks:
        return
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


# How many memories prime reads at once. A set can hold up to RECALL_MAX_MEMORIES; read one by one before, they now
# overlap, and an engine (a vendor's API, a small self-hosted server) should not get 200 reads from one turn at once.
PRIME_CONCURRENCY = 8


async def _gather_ordered(coros) -> list:
    """Run coroutines concurrently, returning results in input order; on the first error in
    input order (or cancellation), cancel and drain unfinished siblings before raising."""
    tasks = [asyncio.create_task(c) for c in coros]
    try:
        return [await t for t in tasks]
    finally:
        await _cancel_tasks(tasks)


def version_of(x) -> int:
    """A stored record's version; 1 when what is stored isn't a number, so one damaged field never ends a whole answer."""
    try:
        return max(1, int(x or 1))
    except (TypeError, ValueError, OverflowError):
        return 1


def left_out(engine: str, what: str, whys: list[str], of: int) -> None:
    """One log line for an answer that leaves records out: how many and why, never which words. `whys` are an engine's
    fixed reasons, an error type or an HTTP status, never a piece of what it answered."""
    print(f"[memories] {engine} could not read {len(whys)} of {of} records for {what}: {'; '.join(dict.fromkeys(whys))[:200]}", flush=True)


def unread_of(ids: list[str]) -> dict:
    """What a list says of the records its engine couldn't read: how many, and the ids an erase takes. A name of any other
    shape is counted, never given out: a file someone else put there can carry words in its name."""
    return {"count": len(ids), "record_ids": [x for x in ids if re.fullmatch(r"hrec_[0-9a-f]{32}", x)]}


async def prime(org: str, memories: list[dict], budget: int) -> dict:
    """The standing records of a set of memories, newest first, cut to one budget: each provider
    is asked for its own, then the whole is ordered by when each was written and cut again, the
    first always kept. Each record names the memory it is in. `partial` ({read, of, unread}) when a provider couldn't read
    some of its records: what stands may be among them."""
    bind_tasks: dict[tuple[str, str, str], asyncio.Task] = {}
    tasks: list[asyncio.Task] = []
    slots = asyncio.Semaphore(PRIME_CONCURRENCY)

    async def _prime_one(m: dict, bind_task: asyncio.Task) -> dict:
        prov = await asyncio.shield(bind_task)
        async with slots:
            return await prov.prime(str(m["id"]), budget)

    try:
        # Read-only bind reuse: Announced._above is only consulted on writes.
        for m in memories:
            k = _provider_key(m)
            if k not in bind_tasks:
                bind_tasks[k] = asyncio.create_task(provider_of(m))
        tasks = [asyncio.create_task(_prime_one(m, bind_tasks[_provider_key(m)])) for m in memories]
        answers = [await t for t in tasks]
    finally:
        await _cancel_tasks([*tasks, *bind_tasks.values()])
    rows, truncated, partial = [], False, {}
    for m, got in zip(memories, answers):
        if isinstance(got.get("partial"), dict):
            partial = {k: partial.get(k, 0) + int(got["partial"].get(k) or 0) for k in ("read", "of", "unread")}
        truncated = truncated or bool(got.get("truncated"))
        # every provider's answer, whichever way it was read (a relayed server's among them): nothing an engine drew
        rows += [(r, str(m["id"])) for r in got.get("records") or [] if not drawn_by_the_engine(r)]
    rows.sort(key=lambda x: str(((x[0].get("time") or {}).get("written_at")) or ""), reverse=True)
    kept, used = [], 0
    for r, mid in rows:
        cost = tokens_of(record_words(r))
        if kept and used + cost > budget:
            truncated = True
            continue
        kept.append({**r, "memory_id": r.get("memory_id") or mid})
        used += cost
    return {"records": kept, "tokens": used, "truncated": truncated, **({"partial": partial} if partial else {})}


# Records one recall answers at most: a page. A larger limit is answered with this many and said in `degraded`
# (limit:capped_at_100), and when more follow the answer carries `next_offset`, the `offset` that reads the next page.
# Nothing is out of reach: every record a question finds is on some page, once.
RECALL_PAGE_MAX = 100


def _score(x: dict) -> float:
    return float(x.get("score") or 0)


def _ranked(x: dict) -> tuple:
    """One total order for a recall's results: score, highest first, then the memory and the record, so records an
    engine scores alike come in the same order on every call and a page boundary never falls between two orders."""
    return (-_score(x), str(x.get("memory_id") or ""), str((x.get("record") or {}).get("id") or ""))


async def recall(org: str, memories: list[dict], req: dict) -> dict:
    """One question over a set of memories the caller may read: grouped by the provider that keeps
    each, asked once per provider, merged into one ranking. Each result names the memory it is in.

    Answered a page at a time: `limit` records (at most RECALL_PAGE_MAX) from `offset` in the ranking (_ranked), and
    `next_offset` when more follow. Each engine is asked for every record up to one past the page. An engine that
    answered all it was asked for may hold more that score as low as the lowest it answered, so when the page's last
    record scores no higher than that, the page could fall inside a run of records scored alike: the engines are asked
    again for twice as many, until the page's last record scores above every such run or the engines hold no more.
    So the pages, read in turn, hold every record once, for engines that score the same records the same way."""
    first: dict[tuple[str, str, str], dict] = {}
    mids_by_key: dict[tuple[str, str, str], list[str]] = {}
    for m in memories:
        k = _provider_key(m)
        first.setdefault(k, m)
        mids_by_key.setdefault(k, []).append(str(m["id"]))
    # Read-only bind reuse: Announced._above is only consulted on writes.
    bound = dict(zip(first, await _gather_ordered(provider_of(m) for m in first.values())))
    groups = [(bound[k], mids) for k, mids in mids_by_key.items()]
    asked_limit = max(1, int(req.get("limit") or 8))
    page = min(asked_limit, RECALL_PAGE_MAX)
    offset = max(0, int(req.get("offset") or 0))
    end = offset + page
    ask = {k: v for k, v in req.items() if k != "offset"}
    want = end + 1
    asked = [s for s in ("query", "text", "filters") if req.get(s)]
    while True:
        ask["limit"] = want
        answers = await _gather_ordered(prov.recall_many(mids, ask) for prov, mids in groups)
        results, degraded, abstains, lows = [], [], [], []
        for (prov, _), res in zip(groups, answers):
            signals = (prov.capabilities().get("recall") or {}).get("signals") or []
            got = res.get("results") or []
            results += got
            if len(got) >= want:          # this engine may hold more, scored no higher than the lowest it answered
                lows.append(min(_score(x) for x in got))
            for d in (res.get("degraded") or []) + [f"{s}:not_supported" for s in asked if s not in signals]:
                if d not in degraded:
                    degraded.append(d)
            abstains.append(bool(res.get("abstain")))
        results = [r for r in results if not is_probe(r.get("record") or {})]
        results.sort(key=_ranked)
        if not lows or (len(results) > end and all(_score(results[end - 1]) > low for low in lows)):
            break
        want *= 2
    if asked_limit > RECALL_PAGE_MAX:
        degraded.append(f"limit:capped_at_{RECALL_PAGE_MAX}")
    more = len(results) > end
    results = results[offset:end]
    return {"results": results + await _other_sides(memories, results, bound), "degraded": degraded,
            "abstain": bool(abstains) and all(abstains), **({"next_offset": end} if more else {})}


async def _other_sides(memories: list[dict], results: list[dict], bound: dict) -> list[dict]:
    """A hit on one side of a disagreement brings the other, whichever provider keeps them, marked as
    brought along and not counted against the limit: a reader should not act on half of one (§6.3)."""
    by_id = {str(m["id"]): m for m in memories}
    have = {str((r.get("record") or {}).get("id")) for r in results}
    wanted: dict[tuple[str, str], None] = {}
    for r in results:
        here = str(r.get("memory_id") or "")
        for ref in (r.get("record") or {}).get("references") or []:
            other = str(ref.get("record_id") or "")
            where = str(ref.get("memory_id") or here)
            if ref.get("rel") == "contradicts" and other not in have and where in by_id:
                wanted.setdefault((where, other))
    tasks: list[asyncio.Task] = []
    out: list[dict] = []
    try:
        tasks = [asyncio.create_task(bound[_provider_key(by_id[w])].get(w, o)) for w, o in wanted]
        for (where, other), task in zip(wanted, tasks):
            if other in have:
                task.cancel()
                continue
            rec = await task
            if rec and rec.get("status") == "active":
                have.add(other)
                out.append({"record": rec, "memory_id": where, "score": None, "why": ["contradicts"]})
    finally:
        await _cancel_tasks(tasks)
    return out


def _instant(ts) -> float | None:
    """A time as a number, to compare: providers answer several forms of one instant."""
    if not ts:
        return None
    try:
        instant = datetime.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=datetime.timezone.utc)
        return instant.timestamp()
    except ValueError:
        return None


def _same_word(a, b) -> bool:
    """Two predicates are the same when they differ only by case, spacing or a plural (§4.4)."""
    def norm(x) -> str:
        w = re.sub(r"[\s_-]+", "_", str(x or "").strip().lower())
        return w[:-1] if w.endswith("s") and len(w) > 3 else w
    return bool(norm(a)) and norm(a) == norm(b)


async def _facts_about(prov: Provider, mid: str, subject: str, predicate) -> list[dict]:
    """The memory's active facts that hold one value for `subject` and `predicate`, read a page at a time, every page:
    an older value past a fixed number of pages would stay open. A cursor a provider answers twice ends the read, so a
    provider that pages wrongly can't hold it forever. It is asked for before a write that closes what it replaces, so a
    record the provider couldn't read, or a list it may have cut short, is an error, with nothing written."""
    out, cursor, seen = [], "", set()
    while True:
        page = await prov.list(mid, {"types": ["fact"], "limit": 200, "cursor": cursor, "include": "active"})
        if page.get("unread") or any(":capped_at_" in str(d) for d in page.get("degraded") or []):
            raise MemoryError(503, "memory_unavailable", "A record of this memory couldn't be read, so what this one replaces isn't "
                              "known. Nothing was kept.")
        for r in page.get("records") or []:
            a = r.get("attributes") or {}
            if a.get("holds") == "one" and _same_word(a.get("predicate"), predicate) and \
                    any(x.get("rel") == "subject" and str(x.get("record_id")) == subject for x in r.get("references") or []):
                out.append(r)
        cursor = str(page.get("next") or "")
        if not cursor or cursor in seen:
            break
        seen.add(cursor)
    return out


# ── a standing instruction is a person's ─────────────────────────────────────────────────────
# It is placed in the instructions of every agent that shares the memory, so an agent never sets one, never changes
# whether a record stands, and never edits or closes one a person set (memory_tools.set_by_a_person). Held here, where
# every write passes, whatever carried it: a tool, an operation, a named or a free query, a REST call. The agent tools
# drop an agent's `standing` before it gets here and say so (memory_tools.NOTE_STANDING); this is what holds when
# anything else carries it. A person's own key writes as that person.
def is_agent(writer: dict | None) -> bool:
    """Whether a write is not a person's: a member that is an agent (writer_of(..., agent=True), what the agent tools
    write as, and writer_of_caller for an agent's own member id), a service (a key minted for no one), or a key an agent
    holds for someone (`delegated`)."""
    w = writer if isinstance(writer, dict) else {}
    return (w.get("kind") == "member" and w.get("type") == "agent") or w.get("kind") in (SERVICE, "service") or bool(w.get("delegated"))


def _names_standing(*things, words: bool = True) -> bool:
    """Whether what a write carries names `standing`: as a key anywhere in it, and, with `words`, as a word in its text.
    What a query will write isn't known before it runs, so one whose statement, declared parameters or given values
    name the attribute is taken as setting it."""
    def walk(x) -> bool:
        if isinstance(x, dict):
            return any(str(k).casefold() == "standing" or walk(v) for k, v in x.items())
        if isinstance(x, (list, tuple)):
            return any(walk(v) for v in x)
        return words and isinstance(x, str) and bool(re.search(r"\bstanding\b", x, re.I))
    return any(walk(t) for t in things)


def _no_agent_standing(writer: dict, *carried, words: bool = True) -> None:
    if is_agent(writer) and _names_standing(*carried, words=words):
        raise MemoryError(403, "memory_forbidden", STANDING_IS_A_PERSONS)


async def _not_a_persons_standing(prov: Provider, mid: str, rid: str, writer: dict) -> None:
    """An agent's write to a record a person set as standing is refused: even a small change makes the version the
    agent's, which takes it out of everyone's instructions."""
    if is_agent(writer):
        cur = await prov.get(mid, rid)
        if cur and set_by_a_person(cur):
            raise MemoryError(403, "memory_forbidden", REFUSE_STANDING)


async def revise(prov: Provider, mid: str, rid: str, patch: dict, writer: dict, expected: int | None = None) -> dict:
    """A record changed. Every writer comes through here, a person's request and an agent's tool."""
    _no_agent_standing(writer, {k: v for k, v in (patch.get("attributes") or {}).items() if k == "standing"})
    await _not_a_persons_standing(prov, mid, rid, writer)
    await pay_owed(prov, mid)
    if expected is None:
        return await prov.revise(mid, rid, patch, writer)
    return await prov.revise(mid, rid, patch, writer, expected=expected)


async def operate(prov: Provider, mid: str, rid: str, name: str, body: dict, writer: dict, needs: str) -> dict:
    """A type's operation on a record, run as the writer: one that writes is a write to that record."""
    if needs == "write":
        _no_agent_standing(writer, body, words=False)      # an input's own words ("a standing meeting") are not a key
        await _not_a_persons_standing(prov, mid, rid, writer)
    return await prov.operate(mid, rid, name, body, writer)


async def run_query(prov: Provider, mid: str, q: dict, params: dict, writer: dict) -> dict:
    """A query the memory's owner defined, run for the writer. One that writes and names `standing` is never an
    agent's to run (_names_standing)."""
    if q.get("requires", "read") == "write":
        _no_agent_standing(writer, q.get("body"), q.get("statement"), q.get("params"), params)
    return await prov.run_query(mid, str(q["name"]), params)


async def free_query(prov: Provider, mid: str, language: str, statement: str, params: dict, write: bool, writer: dict) -> dict:
    if write:
        _no_agent_standing(writer, statement, params)
    return await prov.free_query(mid, language, statement, params, write)


async def remember(prov: Provider, mid: str, record: dict, writer: dict) -> dict:
    """A stated record kept, with what the chapter asks of the server around it. Every writer comes
    through here, a person's request and an agent's tool, on every provider.

    A `contradicts` it names is kept on the other record too (§4.2). A fact that holds one value, on a
    provider that declares `holds`, takes its place among the others on its subject and predicate (§4.4),
    and the answer says what that did. That logic is here because it reads only what every provider keeps:
    the attributes, the references and the world time of a stated fact."""
    _no_agent_standing(writer, {k: v for k, v in (record.get("attributes") or {}).items() if k == "standing"})
    record = clean_record(record)
    a = record.get("attributes") or {}
    if a.get("stated_at") and not (record.get("time") or {}).get("valid_from"):
        record = {**record, "time": {**(record.get("time") or {}), "valid_from": a["stated_at"]}}
    placing = a.get("holds") == "one" and bool(prov.capabilities().get("holds"))
    closes: list[dict] = []
    conflicts: list[str] = []
    subject = next((str(x["record_id"]) for x in record.get("references") or [] if x.get("rel") == "subject"), "")
    if placing and subject and a.get("predicate"):
        at = _instant(record["time"].get("valid_from")) if record.get("time") else None
        at = at if at is not None else time.time()
        later: list[tuple[float, str]] = []
        for o in await _facts_about(prov, mid, subject, a["predicate"]):
            t = o.get("time") or {}
            start, end = _instant(t.get("valid_from")), _instant(t.get("valid_to"))
            same = str((o.get("attributes") or {}).get("value") or "").strip().lower() == str(a.get("value") or "").strip().lower()
            if start is None or start < at:
                if (end is None or end > at) and not same:
                    closes.append(o)
            elif start == at:
                if not same:
                    conflicts.append(str(o["id"]))
            else:
                later.append((start, str(t.get("valid_from"))))
        if later:
            record = {**record, "time": {**(record.get("time") or {}), "valid_to": min(later)[1]}}
        if conflicts:
            record = {**record, "references": [*(record.get("references") or []), *[{"rel": "contradicts", "memory_id": "", "record_id": c} for c in conflicts]]}
    if closes or conflicts or any(x.get("rel") == "contradicts" for x in record.get("references") or []):
        # it changes records already kept once it is written, and that change can wait on the provider: wait now, so a
        # memory that can't take the change yet refuses before anything is written, never after
        await prov.ready_to_change(mid)
        await pay_owed(prov, mid)
        await owed_room(mid)
    made = await prov.remember(mid, record, writer)
    by_server = {"kind": "provider", "id": prov.id, "on_behalf_of": f"{writer.get('kind')}:{writer.get('id')}"}
    owed: list[str] = []
    for o in closes:
        valid_to = (record.get("time") or {}).get("valid_from") or _now_iso()
        try:
            await prov.revise(mid, str(o["id"]), {"time": {"valid_to": valid_to}}, by_server)
        except MemoryError as e:
            if e.status < 500:
                raise
            await _owe(mid, {"op": "close", "mid": mid, "rid": str(o["id"]), "valid_to": valid_to, "by": by_server})
            owed.append(str(o["id"]))
    owed += await keep_on_both_ends(prov, mid, made, by_server)
    if placing:
        made = {**made, "closed": [str(o["id"]) for o in closes if str(o["id"]) not in owed], "conflicts": conflicts}
    if owed:
        made = {**made, "owed": owed}
    return made


# ── what a write that stands still owes ──────────────────────────────────────────────────────────────────────────────
# A write that changes records already kept (closing an older value, a contradiction kept on both ends) makes its own
# record first, then the change. When the provider can't take the change just then (5xx, such as still reading at its
# bound), the record stands and the answer is 200 with the change named `owed`, never an error after a write, which a
# client would retry into a duplicate. The change is kept on the memory, out of any client's view, and made at the
# memory's next change.
OWED = "owed"
# A memory whose provider keeps refusing could owe without end: past this many, a write that would owe more is refused
# (503, nothing written) rather than an owed change dropped.
OWED_CAP = 50
OWED_FULL = "This memory has changes it couldn't make yet, so nothing was written. Ask again in a moment."
# The list is read, changed and written back on the memory's node, so changes to one memory's list take turns (this
# process serves every request of an instance). A change being made is never waited on under it.
_OWED_LOCKS: "weakref.WeakValueDictionary[str, asyncio.Lock]" = weakref.WeakValueDictionary()


def _owed_lock(mid: str) -> asyncio.Lock:
    lock = _OWED_LOCKS.get(mid)
    if lock is None:
        lock = _OWED_LOCKS[mid] = asyncio.Lock()
    return lock


async def owed_room(mid: str) -> None:
    """503, before anything is written, when this memory owes as many changes as it may."""
    if len(await _owed_of(mid)) >= OWED_CAP:
        raise MemoryError(503, "memory_unavailable", OWED_FULL)


async def _owed_of(mid: str) -> list[dict]:
    v = await GRAPH.get(mid, label="Memory") if GRAPH is not None else None
    try:
        ops = json.loads((v or {}).get(OWED) or "[]")
    except (TypeError, ValueError):
        ops = []
    return [o for o in ops if isinstance(o, dict) and o.get("rid")] if isinstance(ops, list) else []


async def _set_owed(mid: str, ops: list[dict]) -> None:
    await GRAPH.upsert("Memory", mid, {OWED: json.dumps(ops, separators=(",", ":"))}, raise_on_fail=True)


async def _owe(mid: str, op: dict) -> None:
    async with _owed_lock(mid):
        ops = await _owed_of(mid)
        if op not in ops:
            await _set_owed(mid, [*ops, op])
            print(f"[memory] owed: 1 added, {len(ops) + 1} on the memory", flush=True)


async def pay_owed(prov: Provider, mid: str) -> None:
    """What this memory still owes, made now. A change the provider still can't take stays owed; one whose record is
    gone or closed is owed no longer."""
    ops = await _owed_of(mid)
    if not ops:
        return
    left, paid, dropped = [], 0, 0
    for op in ops:
        # only a record of this memory, read now: an owed change never reaches another memory's records
        if str(op.get("mid") or "") != mid:
            dropped += 1
            continue
        try:
            cur = await prov.get(mid, str(op["rid"]))
            if not cur or (cur.get("status") or "active") != "active":
                dropped += 1         # gone, closed, or not this memory's
                continue
            if op.get("op") == "close":
                if (cur.get("time") or {}).get("valid_to"):
                    dropped += 1     # closed meanwhile: its end is someone's, not ours to move
                    continue
                await prov.revise(mid, str(op["rid"]), {"time": {"valid_to": op.get("valid_to") or _now_iso()}}, op.get("by") or {})
            elif op.get("op") == "contradicts":
                with_ = str(op.get("with") or "")
                if with_ and not any(x.get("rel") == "contradicts" and str(x.get("record_id")) == with_ for x in cur.get("references") or []):
                    await prov.revise(mid, str(op["rid"]), {"references": [*(cur.get("references") or []), {"rel": "contradicts", "memory_id": "", "record_id": with_}]},
                                      op.get("by") or {})
            else:
                dropped += 1
                continue
            paid += 1
        except MemoryError as e:
            if e.status >= 500:
                left.append(op)
            else:
                dropped += 1
    if left != ops:
        async with _owed_lock(mid):
            # what was owed meanwhile, while these were being made, stays owed
            meanwhile = [o for o in await _owed_of(mid) if o not in ops]
            await _set_owed(mid, [*left, *meanwhile])
        print(f"[memory] owed: {paid} paid, {dropped} dropped, {len(left) + len(meanwhile)} still owed", flush=True)


async def forget(prov: Provider, mid: str, rid: str, writer: dict) -> dict:
    """A record closed, for a person's request and an agent's tool alike. The words of what a conversation
    taught are still in that conversation, and an agent asked to forget something can't be relied on to know
    that: real turns left exactly this behind. So the conversation closes with it. What else it taught stays."""
    await _not_a_persons_standing(prov, mid, rid, writer)
    await pay_owed(prov, mid)
    before = await prov.get(mid, rid)
    out = await prov.forget(mid, rid, writer)
    by_server = {"kind": "provider", "id": prov.id, "on_behalf_of": f"{writer.get('kind')}:{writer.get('id')}"}
    for ref in (before or {}).get("references") or []:
        src = str(ref.get("record_id") or "")
        if ref.get("rel") != "derived_from" or str(ref.get("memory_id") or mid) != mid or not src:
            continue
        try:
            source = await prov.get(mid, src)
            if source and source.get("type") == "episode" and source.get("status") == "active":
                await prov.close_episode(mid, src, by_server)
        except MemoryError:
            continue      # the record asked about is closed; a source that can't close is no reason to say otherwise
    return out


async def keep_on_both_ends(prov: Provider, mid: str, record: dict, writer: dict) -> list[str]:
    """`contradicts` says the same from either end, so it is kept on both records (§4.2). Called once `record` is
    written: a change the provider can't take just then is owed (pay_owed), and the ids it owes are answered."""
    rid = str(record.get("id") or "")
    owed: list[str] = []
    for ref in record.get("references") or []:
        other = str(ref.get("record_id") or "")
        if ref.get("rel") != "contradicts" or str(ref.get("memory_id") or mid) != mid or not other or other == rid:
            continue
        try:
            o = await prov.get(mid, other)
            if not o or any(x.get("rel") == "contradicts" and str(x.get("record_id")) == rid for x in o.get("references") or []):
                continue
            await prov.revise(mid, other, {"references": [*(o.get("references") or []), {"rel": "contradicts", "memory_id": "", "record_id": rid}]}, writer)
        except MemoryError as e:
            if e.status < 500:
                raise
            await _owe(mid, {"op": "contradicts", "mid": mid, "rid": other, "with": rid, "by": writer})
            owed.append(other)
    return owed


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


async def graph(org: str, memory: dict, principals: list[str], *, around: str = "", hops: int = 1,
                types: list[str] | None = None, limit: int = 200) -> dict:
    """The records of a memory as a graph: nodes are records, edges are their references. With
    `around`, the neighbourhood of one record, `hops` references away in either direction; without
    it, the records of this memory and of what is below it, and what they point at. Records are looked for in the memory and
    below it, as a search does; a reference may lead into any memory, and its target is a node only
    when the caller may read it. Nothing here is a provider's own structure: the same answer comes
    from any provider that keeps records and references."""
    reach, cut = await reach_below(org, memory, principals)
    names = {str(m["id"]): str(m.get("name") or "") for m in reach}
    recs: dict[tuple[str, str], dict] = {}
    degraded: list[str] = [f"subtree:capped_at_{RECALL_MAX_MEMORIES}_memories"] if cut else []
    for m in reach:
        prov, cursor, mid = await provider_of(m), "", str(m["id"])
        while len(recs) < GRAPH_SCAN:
            page = await prov.list(mid, {"types": None, "as_of": None, "include": "active", "limit": 200, "cursor": cursor})
            for r in page.get("records") or []:
                if not is_probe(r):
                    recs[(mid, str(r["id"]))] = r
            degraded += [d for d in page.get("degraded") or [] if d not in degraded]      # a listing its provider cut is said here too
            cursor = page.get("next") or ""
            if not cursor:
                break
        if len(recs) >= GRAPH_SCAN:
            degraded.append(f"records:capped_at_{GRAPH_SCAN}")
            break
    own = str(memory["id"])
    edges = [((mid, rid), (str(x.get("memory_id") or mid), str(x.get("record_id") or "")), str(x.get("rel") or "related"))
             for (mid, rid), r in recs.items() for x in r.get("references") or [] if x.get("record_id")]
    if around:
        start = [k for k in recs if k[1] == around and k[0] == own] or [k for k in recs if k[1] == around]
        if not start:
            raise MemoryError(404, "memory_record_not_found", "No such record in this memory.", "around")
        frontier = {start[0]}
    else:
        frontier = set(recs)          # the memory and what is below it, as a search covers
    keep, readable = set(frontier), dict.fromkeys(names, True)

    async def may_read(mid: str) -> bool:
        if mid not in readable:
            t = await _load(org, mid)
            readable[mid] = bool(t) and "read" in await effective(org, t, principals)
            if readable[mid]:
                names[mid] = str(t.get("name") or "")
        return readable[mid]

    for _ in range(max(0, min(int(hops), 3))):
        nxt = set()
        for a, b, _rel in edges:
            for here, there in ((a, b), (b, a)):
                if here in frontier and there not in keep:
                    nxt.add(there)
        got = set()
        for k in nxt:
            if k not in recs and await may_read(k[0]):       # a target outside what was scanned
                t = await _load(org, k[0])
                r = await (await provider_of(t)).get(k[0], k[1])
                if r:
                    recs[k] = r
                    edges += [(k, (str(x.get("memory_id") or k[0]), str(x.get("record_id") or "")), str(x.get("rel") or "related"))
                              for x in r.get("references") or [] if x.get("record_id")]
            if k in recs:
                got.add(k)
        keep |= got
        frontier = got
    if types:
        keep = {k for k in keep if recs[k].get("type") in types}
    ordered = sorted(keep, key=lambda k: (k != (own, around), k[0] != own, str((recs[k].get("time") or {}).get("written_at") or ""), k[1]))
    limit = max(1, int(limit or 200))
    truncated = len(ordered) > limit
    shown = set(ordered[:limit])
    seen: dict = {}
    nodes = [{"record": await present(org, k[0], recs[k], principals, seen), "memory": {"id": k[0], "name": names.get(k[0], "")}}
             for k in ordered[:limit]]
    out_edges = []
    for a, b, rel in edges:
        if a not in shown:
            continue
        if b in shown:
            out_edges.append({"from": {"memory_id": a[0], "record_id": a[1]}, "to": {"memory_id": b[0], "record_id": b[1]}, "rel": rel, "available": True})
        elif not await may_read(b[0]):                       # the caller may not read where it leads: said, and nothing more
            out_edges.append({"from": {"memory_id": a[0], "record_id": a[1]}, "to": {"record_id": b[1]}, "available": False})
    return {"nodes": nodes, "edges": out_edges, "truncated": truncated, "degraded": degraded}


# How many memories a list asks providers about at once: a list of sixty took 13 s one at a time (2026-11-06).
LIST_AT_ONCE = 12


async def _outs(org: str, pairs: list[tuple[dict, list[str]]], principals: list[str], everything: list[dict], count: bool) -> list[dict]:
    """Each memory as `out` gives it, the providers asked at once (up to LIST_AT_ONCE), and how many memories each
    holds read from `everything` the caller already has instead of once a memory."""
    kids: dict[str, int] = {}
    for k in everything:
        if str(k.get("deleted") or "0") != "1" and k.get("parent_id"):
            kids[str(k["parent_id"])] = kids.get(str(k["parent_id"]), 0) + 1
    gate = asyncio.Semaphore(LIST_AT_ONCE)
    # What each memory's provider makes itself, as the memory's own workspace reaches it: a connection can change it
    # (Mem0's own service makes facts; a Mem0 server, facts and the names in them). A card draws it, so the list says
    # it, asked once for each provider and workspace: no provider is called, only its connection read.
    where = lambda m: (str(m.get("provider") or ""), str(m.get("workspace") or "") or "default")   # noqa: E731
    keys = sorted({where(m) for m, _ in pairs})

    async def made(prov: str, ws: str) -> dict | None:
        p = PROVIDERS.get(prov)
        if p is None:
            return None
        try:
            p = await p.bind(org, ws)
        except MemoryError:
            pass                       # not connected there: what the provider makes as it comes, as /providers says
        return (p.capabilities().get("schema") or {}).get("builtin") or None
    builtin = dict(zip(keys, await asyncio.gather(*(made(*k) for k in keys))))

    async def one(m: dict, privs: list[str]) -> dict:
        async with gate:
            o = await out(org, m, principals, privs, count=count, kids=kids.get(str(m["id"]), 0))
        return {**o, "builtin": builtin.get(where(m))}
    res = await asyncio.gather(*(one(m, privs) for m, privs in pairs))
    return sorted(res, key=lambda x: (x["name"].casefold(), x["id"]))


# How many memories a list (roots, children) checks at once. Each check is answered from the list's one read of the
# memories and one of the grants (_listing), so nothing goes out to the store; the gate only bounds what runs together.
# One after another, each check reading every ancestor and parent again, an organization of 131 memories took 38-40 s
# to list on the hosted service (12-03).
CHECK_AT_ONCE = 16


async def _each(items: list, check) -> list:
    """`await check(x)` for each item, at most CHECK_AT_ONCE at once, the answers in the items' order. A check that
    failed is raised once all are done (the first in that order), so none is left running behind the answer."""
    gate = asyncio.Semaphore(CHECK_AT_ONCE)

    async def one(x):
        async with gate:
            return await check(x)
    got = await asyncio.gather(*(one(x) for x in items), return_exceptions=True)
    for g in got:
        if isinstance(g, BaseException):
            raise g
    return got


async def _org_now(org: str) -> tuple[list[dict], list[dict]]:
    """The organization's memories and its grants, read side by side: what one listing checks everything against."""
    rows, grants = await asyncio.gather(GRAPH.find("Memory", {"org": org}), _org_grants(org))
    return rows, grants


async def roots(org: str, principals: list[str], count: bool = True) -> list[dict]:
    """Where a caller enters the tree: every memory it holds a privilege on whose parent it cannot
    see. A caller granted one branch enters at that branch, not at a root it has no part in. Every memory is checked
    against one read of the memories and one of the grants (_listing)."""
    everything, grants = await _org_now(org)
    with _listing(everything, grants):
        async def entry(m: dict) -> tuple[dict, list[str]] | None:
            privs = await effective(org, m, principals)
            if not privs:
                return None
            pid = str(m.get("parent_id") or "")
            if pid:
                p = await _load(org, pid)
                if p and await effective(org, p, principals):
                    return None
            return m, privs
        live = [m for m in everything if str(m.get("deleted") or "0") != "1"]
        pairs = [x for x in await _each(live, entry) if x]
        return await _outs(org, pairs, principals, everything, count)


async def children(org: str, mid: str, principals: list[str], count: bool = True) -> list[dict]:
    """The memories directly below one the caller may read, each as `out` gives it, checked as roots checks them."""
    everything, grants = await _org_now(org)
    with _listing(everything, grants):
        m, _ = await need(org, mid, principals, "read")

        async def entry(k: dict) -> tuple[dict, list[str]] | None:
            kp = await effective(org, k, principals)
            return (k, kp) if kp else None
        below = [k for k in everything if str(k.get("parent_id") or "") == str(m["id"]) and str(k.get("deleted") or "0") != "1"]
        pairs = [x for x in await _each(below, entry) if x]
        return await _outs(org, pairs, principals, everything, count)


# ── grants ────────────────────────────────────────────────────────────────────────────────────
# One vocabulary for who acts on a memory, in a grant (`<kind>:<id>`) and on a record's writer
# (`{kind, id}`). A member is anyone who acts: a person or an agent, equal before the access model;
# which of the two is a property of the member (`type`), never a kind. A group is a set of members.
# The provider is the engine itself, which writes and holds no grant. Anything else is `x.`.
ACTOR_KINDS = ("member", "group", "provider")
_PRINCIPAL = re.compile(r"(member|group|x\.[a-z0-9_.-]{1,64}):[A-Za-z0-9_.@:+\-]{1,160}")


async def grants(org: str, mid: str, principals: list[str]) -> list[dict]:
    """Who holds what on this memory, and on which node each grant sits (its own or an ancestor's)."""
    m, _ = await need(org, mid, principals, "delete")
    ids = [str(x["id"]) for x in await _chain(org, m)]
    res = []
    for g in await GRAPH.find("MemoryGrant", {"org": org}):
        if str(g.get("memory_id") or "") in ids and str(g.get("deleted") or "0") != "1":
            res.append({"id": g["id"], "object": "memory.grant", "memory_id": g["memory_id"],
                        "principal": g["principal"], "privileges": json.loads(g.get("privileges") or "[]"),
                        "inherited": g["memory_id"] != mid})
    return res


async def grant(org: str, mid: str, principals: list[str], principal: str, privileges: list,
                by: str) -> dict:
    m, _ = await need(org, mid, principals, "delete")
    principal = str(principal or "").strip()
    privs = [p for p in PRIVILEGES if p in (privileges or [])]
    if not _PRINCIPAL.fullmatch(principal):
        raise MemoryError(422, "memory_invalid", "A principal is `<kind>:<id>`: a member (a person or an agent) or a group.", "principal")
    if not privs:
        raise MemoryError(422, "memory_invalid", "Name at least one of read, write, create, delete.", "privileges")
    group = principal.startswith("group:")
    there = place(principal.split(":", 1)[1]) if group else (await PLACE_OF(org, principal) if PLACE_OF else None)
    if there is not None and place(there) != place_of(m):
        raise MemoryError(422, "memory_other_workspace", ("That's another workspace." if group else "That agent is in another "
                          "workspace.") + " A memory is used only in the workspace it belongs to.", "principal")
    return await _put_grant(org, mid, principal, privs, by)


async def _put_grant(org: str, mid: str, principal: str, privs: list[str], by: str) -> dict:
    try:
        for g in await GRAPH.find("MemoryGrant", {"org": org, "memory_id": mid, "principal": principal}):
            if str(g.get("deleted") or "0") != "1":        # one grant per principal per node: it is replaced
                await GRAPH.upsert("MemoryGrant", str(g["id"]), {"privileges": json.dumps(privs)}, raise_on_fail=True)
                return {"id": g["id"], "object": "memory.grant", "memory_id": mid, "principal": principal,
                        "privileges": privs, "inherited": False}
        gid = "hgrt_" + uuid.uuid4().hex
        await GRAPH.upsert("MemoryGrant", gid, {"org": org, "memory_id": mid, "principal": principal,
                                                "privileges": json.dumps(privs), "granted_by": by,
                                                "created_at": _now_ms(), "deleted": "0"}, raise_on_fail=True)
        return {"id": gid, "object": "memory.grant", "memory_id": mid, "principal": principal,
                "privileges": privs, "inherited": False}
    finally:
        grants_changed(org)


async def given(org: str, principals: list[str]) -> list[dict]:
    """Where a caller was let in, and where it may do something other than on the memory above:
    every memory it may read whose parent it cannot see, and every memory below those on which its
    privileges differ from its privileges on the parent. Highest in the tree first. It is asked in
    terms of what the caller may do, never of how access is stored, so a server that lets someone
    in by a role and one that keeps a grant per memory give the same answer."""
    res = []
    rows, grants = await _org_now(org)
    with _listing(rows, grants):
        for m in rows:
            if str(m.get("deleted") or "0") == "1":
                continue
            privs = await effective(org, m, principals)
            if not privs:
                continue
            p = await _load(org, str(m.get("parent_id") or "")) if m.get("parent_id") else None
            above = await effective(org, p, principals) if p else []
            if sorted(above) != sorted(privs):
                res.append((len(await _chain(org, m)), str(m.get("name") or "").casefold(), str(m["id"]), await out(org, m, principals, privs)))
    return [o for *_, o in sorted(res, key=lambda x: x[:3])]


async def granted(org: str, principal: str, workspace) -> list[tuple[dict, list[str]]]:
    """Every memory this principal holds a grant ON (not merely below one), with what it may do
    there, highest in the tree first. It is where a member was let in: the same answer for a person
    and for an agent, and the only source of what an agent's harness shows as its memories. Only the memories of
    the workspace it acts in: a grant on another workspace's memory gives nothing (acting_in)."""
    res = []
    for g in await _org_grants(org):
        if str(g.get("principal") or "") != str(principal) or str(g.get("deleted") or "0") == "1":
            continue
        m = await _load(org, str(g.get("memory_id") or ""))
        if m:
            res.append((len(await _chain(org, m)), str(m.get("name") or "").casefold(), m,
                        await effective(org, m, [principal, acting_in(workspace)])))
    return [(m, privs) for _, _, m, privs in sorted(res, key=lambda x: (x[0], x[1], str(x[2]["id"]))) if privs]


async def grant_counts(org: str) -> dict[tuple[str, str], int]:
    """How many memories each principal holds a grant on, in each workspace: {(principal, place): n}, what `granted`
    says of one, for a list of many (an agent's count is the one in its own workspace). One read of the organization's
    grants and one of its memories, however long the list is. A grant left on a memory since deleted, or one taken
    away, doesn't count, and neither does whether a server entry happens to exist."""
    grants = await GRAPH.find("MemoryGrant", {"org": org})
    if not grants:
        return {}
    live = {str(m.get("id") or ""): place_of(m) for m in await GRAPH.find("Memory", {"org": org})
            if str(m.get("deleted") or "0") != "1"}
    held: dict[tuple[str, str], set[str]] = {}
    for g in grants:
        mid = str(g.get("memory_id") or "")
        if str(g.get("deleted") or "0") == "1" or mid not in live:
            continue
        if any(p in PRIVILEGES for p in json.loads(g.get("privileges") or "[]")):
            held.setdefault((str(g.get("principal") or ""), live[mid]), set()).add(mid)
    return {who: len(mids) for who, mids in held.items()}


async def ungrant(org: str, mid: str, principal: str) -> None:
    """The grant this principal holds ON this memory taken away, by the server: an agent moved off the memory it
    was given (app.py's memory provisioning). It only ever narrows; widening goes through `grant`."""
    try:
        for g in await GRAPH.find("MemoryGrant", {"org": org, "memory_id": mid, "principal": principal}):
            if str(g.get("deleted") or "0") != "1":
                await GRAPH.upsert("MemoryGrant", str(g["id"]), {"deleted": "1"}, raise_on_fail=True)
    finally:
        grants_changed(org)


async def held_on(org: str, mid: str, principal: str) -> list[str]:
    """What this principal's own grant on this memory gives (not what it inherits)."""
    out: set[str] = set()
    for g in await GRAPH.find("MemoryGrant", {"org": org, "memory_id": mid, "principal": principal}):
        if str(g.get("deleted") or "0") != "1":
            out.update(p for p in json.loads(g.get("privileges") or "[]") if p in PRIVILEGES)
    return [p for p in PRIVILEGES if p in out]


async def revoke(org: str, mid: str, principals: list[str], gid: str) -> None:
    await need(org, mid, principals, "delete")
    g = await GRAPH.get(gid, label="MemoryGrant")
    if not g or str(g.get("org") or "") != org or str(g.get("memory_id") or "") != mid:
        raise MemoryError(404, "memory_not_found", "No such grant on this memory.", "grant_id")
    try:
        await GRAPH.upsert("MemoryGrant", gid, {"deleted": "1"}, raise_on_fail=True)
    finally:
        grants_changed(org)


# ── records ───────────────────────────────────────────────────────────────────────────────────
async def present(org: str, mid: str, record: dict, principals: list[str], _seen: dict | None = None) -> dict:
    """A record as this reader gets it: marked untrusted, and each reference resolved with the
    READER's privileges. A target in a memory the reader may not read is named and nothing more."""
    r = {**record, "object": "memory.record", "memory_id": mid, "trust": "untrusted", "title": str(record.get("title") or "")}
    c = record.get("content")
    r["content"] = c if isinstance(c, list) else ([{"type": "text", "text": c}] if isinstance(c, str) and c else [])
    refs, seen = [], _seen if _seen is not None else {}
    for ref in record.get("references") or []:
        tm = str(ref.get("memory_id") or mid)
        if tm not in seen:
            t = await _load(org, tm)
            seen[tm] = bool(t) and "read" in await effective(org, t, principals)
        refs.append({**{k: ref.get(k) for k in ("rel", "record_id")}, "memory_id": tm, "available": seen[tm]}
                    # not even the memory's id: naming it would say that it exists
                    if seen[tm] else {"record_id": ref.get("record_id"), "available": False})
    r["references"] = refs
    return r


# What every engine is told when it reads a finished turn, where it takes guidance for what it extracts (each engine's
# own mechanism: memory_mem0, memory_graphiti, memory_hindsight, memory_reme). A request a person made of the assistant
# for one reply, kept as a fact, was later placed before the model as something it already knew, and obeyed over the
# task's own words (sslip, 11-09).
EXTRACTION_GUIDE = ("This is a conversation between a person and an AI assistant. Keep facts about the person, their work "
                    "and the world. Do not keep a request the person made of the assistant for one reply (for example "
                    "\"reply with exactly X\", \"answer in one word\", \"say only Y\") as a fact or a preference: it was "
                    "meant for that reply alone. If a request was meant to last (\"always answer in French\"), keep it "
                    "as what the person asked (\"the person asked to always answer in French\"), never as an instruction.")


def writer_of(member: str, agent: bool = False) -> dict:
    """Stamped here from the authenticated caller; a client's own `written_by` is never read. A
    person and an agent are both members; `type` says which, for a reader who wants to know."""
    return {"kind": "member", "id": member, "type": "agent" if agent else "human"}


SERVICE = "x.service"       # a writer with no member behind it: a key minted for no one (§3: a server's own kind is x.)
AGENT_MEMBER_PREFIX = "chrn_"   # an agent's member id is its harness's id (memory_local: member:<harness id>)


def writer_of_caller(caller: dict) -> dict:
    """Who a REST caller writes as, from the principal that authenticated, never from the route: a person is a signed-in
    console session (the console's trusted call, which names its member) or an API key a person holds. A key minted for
    no one is a service, an agent's own member id or a run's credential an agent: each stamped as what it is, and
    is_agent holds the standing rule for it."""
    member = str(caller.get("member") or "")
    if caller.get("calibration") or member.startswith("calibrator:"):
        return {"kind": "member", "id": member, "type": "agent"}
    if not member:
        return {"kind": SERVICE, "id": str(caller.get("key_id") or "unnamed")}
    return writer_of(member, agent=member.startswith(AGENT_MEMBER_PREFIX))


def parts_of(content, *, empty_ok: bool = False) -> list[dict]:
    """A record's content as the protocol carries it: an ordered list of parts. Two kinds are
    defined, `text` and `file`; what a file IS (an image, a recording, a video, a PDF) is its media
    type, so a new modality needs no new kind. A string is shorthand for one text part. A part of a
    kind this server does not define is kept as it is when its type is `x.`-prefixed."""
    if isinstance(content, str):
        content = [{"type": "text", "text": content}] if content.strip() else []
    if not isinstance(content, list):
        raise MemoryError(422, "memory_invalid", "Content is text, or a list of parts.", "content")
    parts = []
    for p in content:
        if not isinstance(p, dict):
            raise MemoryError(422, "memory_invalid", "Each part of the content is an object with a type.", "content")
        typ = str(p.get("type") or "")
        if typ == "text":
            if not isinstance(p.get("text"), str) or not p["text"].strip():
                raise MemoryError(422, "memory_invalid", "A text part carries text.", "content")
            out = {"type": "text", "text": p["text"]}
        elif typ == "file":
            f = p.get("file")
            if not isinstance(f, dict) or not str(f.get("id") or "").strip():
                raise MemoryError(422, "memory_invalid", "A file part names a file by its id.", "content")
            out = {"type": "file", "file": {k: f[k] for k in ("id", "name", "media_type", "bytes", "version") if f.get(k) is not None}}
            if isinstance(p.get("text"), str) and p["text"].strip():
                out["text"] = p["text"]
                out["text_source"] = p.get("text_source") if p.get("text_source") in ("stated", "derived") else "stated"
        elif typ.startswith("x."):
            out = dict(p)
        else:
            raise MemoryError(422, "memory_invalid", "A part is `text` or `file`; any other kind is `x.`-prefixed.", "content")
        if p.get("role") is not None:
            if p["role"] not in _ROLES:
                raise MemoryError(422, "memory_invalid", "A part's role is user, assistant, system or tool.", "content")
            out["role"] = p["role"]
        parts.append(out)
    if not parts and not empty_ok:
        raise MemoryError(422, "memory_invalid", "A record carries content: text, or a list of parts.", "content")
    return parts


def title_of(v) -> str:
    """A record's title: one line naming it (a document's heading, an entity's name, a fact's
    statement), whole whatever its length. Optional; a record without one is named by how its content begins."""
    if v is None:
        return ""
    if not isinstance(v, str) or "\n" in v.strip():
        raise MemoryError(422, "memory_invalid", "A title is one line.", "title")
    return v.strip()


def said(record: dict) -> str:
    """Every word a record says, its title first: what a search by words or by meaning matches."""
    return "\n\n".join(x for x in (str(record.get("title") or ""), text_of(record.get("content"))) if x)


def text_of(parts) -> str:
    """Every word a record says: its text parts and the text that stands for its files."""
    if isinstance(parts, str):
        return parts
    return "\n".join(str(p.get("text")) for p in parts or [] if isinstance(p, dict) and p.get("text"))


async def settle_files(org: str, parts: list[dict], provider: "Provider") -> list[dict]:
    """Each file part checked against the server's file store and completed from it (the name,
    media type and size are the store's, never the caller's), then against what the memory's
    provider keeps: a media type it does not keep is refused, never dropped."""
    import fnmatch
    kept = ((provider.capabilities().get("content") or {}).get("media")) or ["text/*"]
    for p in parts:
        if p.get("type") != "file":
            continue
        meta = await FILES(org, str(p["file"]["id"])) if FILES else None
        if not meta:
            raise MemoryError(422, "memory_invalid", "A file part names a file this caller uploaded.", "content")
        p["file"] = {"id": str(p["file"]["id"]), "name": meta.get("name") or "", "media_type": meta.get("media_type") or "application/octet-stream",
                     "bytes": int(meta.get("bytes") or 0)}
        if not any(fnmatch.fnmatch(p["file"]["media_type"], pat) for pat in kept):
            raise MemoryError(422, "memory_unsupported",
                              f"This memory's provider does not keep {p['file']['media_type']} content.", "content")
    return parts


def record_shape(body: dict) -> None:
    """Refuse a record field of the wrong shape, for a new record and a revision alike."""
    # each field's shape is checked before it is read: a list taken as attributes, or a string as references,
    # was read wrong or answered 500
    if body.get("attributes") is not None and not isinstance(body["attributes"], dict):
        raise MemoryError(422, "memory_invalid", "A record's `attributes` is an object.", "attributes")
    if body.get("references") is not None and not isinstance(body["references"], list):
        raise MemoryError(422, "memory_invalid", "A record's `references` is a list.", "references")
    if body.get("time") is not None and not isinstance(body["time"], dict):
        raise MemoryError(422, "memory_invalid", "A record's `time` is an object with valid_from and valid_to.", "time")
    for k in ("valid_from", "valid_to"):
        v = (body.get("time") or {}).get(k)
        if v is not None and not isinstance(v, (str, int, float)) or isinstance(v, bool):
            raise MemoryError(422, "memory_invalid", f"A record's `time.{k}` is a date or a time.", f"time.{k}")


def _record_in(body: dict) -> dict:
    typ = str(body.get("type") or "fact")
    if not re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*", typ):
        raise MemoryError(422, "memory_invalid", "A record type is lower-case words joined by dots.", "type")
    title = title_of(body.get("title"))
    content = parts_of(body.get("content") if body.get("content") is not None else [],
                       empty_ok=(bool(title) or typ == "link" or typ not in CORE_TYPES))
    record_shape(body)
    refs = []
    for ref in body.get("references") or []:
        if not isinstance(ref, dict) or not ref.get("record_id"):
            raise MemoryError(422, "memory_invalid", "A reference names a record_id (and a memory_id when it is elsewhere).", "references")
        refs.append({"rel": str(ref.get("rel") or "related"), "memory_id": str(ref.get("memory_id") or ""),
                     "record_id": str(ref["record_id"])})
    # a record says something of one subject and relates it to one object: two of either is two records
    for rel in ("subject", "object"):
        if sum(1 for r in refs if r["rel"] == rel) > 1:
            raise MemoryError(422, "memory_invalid", f"A record names at most one `{rel}`: write one record for each.", "references")
    t = body.get("time") or {}
    return {"type": typ, "title": title, "content": content, "attributes": dict(body.get("attributes") or {}),
            "references": refs, "time": {k: t.get(k) for k in ("valid_from", "valid_to") if t.get(k)}}
