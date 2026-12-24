"""ReMe (agentscope-ai/ReMe, Apache-2.0) as a memory provider: memory as files.

ReMe keeps memory as ordinary Markdown with frontmatter and wikilinks, indexed for search. Every shape
here was read off a server running on 2026-11-04.

  one memory = one folder, digest/<memory id>/. ReMe indexes only `daily` and `digest`, about six seconds
      after a write, and its search has no folder scope: every hit is checked against the folder here, so
      a search of one memory can't return another's. `enforced_filter`, and the file server is shared.
  a record = one file, <record id>.md, in a subfolder when its attributes name one (`attributes.folder`),
      which is what the console's tree shows. Frontmatter carries the protocol's fields, and a record's
      references are also written as wikilinks, so ReMe's own graph and search expansion see them.
  remember = POST /save, verbatim. Search finds it once indexed; until then the last writes are matched
      here, so an agent can read back what it just wrote.
  observe  = the turn as an episode file, then POST /auto_memory: ReMe's agent writes a note about it into
      the shared `daily` folder, which is moved at once into this memory's folder. `derivation: agent`.
  recall   = POST /search. Words (BM25) by default; with embeddings configured on the server it's hybrid.
      The server's health says which and the capability document follows it, and a `query` is reported
      `degraded` whenever a search's own counts show it ran on words.
  revise   = the file rewritten. ReMe keeps no versions, so the earlier ones are kept beside it under
      .history/, which nothing indexes: `emulated`, and said in the capability document.
  forget   = frontmatter `hr_status: forgotten`, checked on every read. erase = the file, its history and
      its source conversation, so nothing is unreachable.
  schema   = none. The folders, the frontmatter and the links are the structure, and nothing in ReMe reads
      a type.
  consolidate = none. ReMe's own auto_dream merges the shared daily folder across the whole workspace, which
      would mix memories that are kept apart here, so it isn't offered.
"""
from __future__ import annotations

import builtins
import datetime as _dt
import errno
import json
import re
import time
import uuid

import httpx

import memory_plane as mp
from memory_choice import START_COMMAND

TIMEOUT_S = 120
ROOT = "digest"
HISTORY = ".history"
# ReMe's list has no offset and no cap of its own (0.4.2.2, steps/file_io/list.py): it stops at the limit it is asked with. A
# memory's files are asked for this many at first and twice as many again while the answer comes back full, up to
# LISTED_MOST. A list that reaches that, or gives no more for a larger limit (a server with a cap of its own, or a memory of
# exactly that many files), may stop short, and what reads it says so.
FILES_MOST = 2000
LISTED_MOST = 64000
TOO_MANY = ("This memory holds more files than are listed at once, and that record isn't among them, so nothing was erased. "
            "Deleting the whole memory does work.")
NOT_FOUND = "This memory holds more files than are listed at once, and that record isn't among them, so it couldn't be looked up."
LINKS = "<!-- hr:links -->"
RECENT_S = 20
SEARCH_WIDTH = 100
# Tests set an httpx transport here so every call is exercised without a server.
transport: httpx.BaseTransport | None = None
# Every other call opens its connections through the gateway's checked network (app.py sets this), so an address
# that passed the check when it was saved and later resolves somewhere internal (a DNS rebind) is refused at connect.
checked_transport = None


def _transport():
    return transport if transport is not None else (checked_transport() if checked_transport else None)
_SAFE = re.compile(r"[^A-Za-z0-9 _.-]+")
# address -> (when it was asked, whether it searches by meaning, what is wrong with that search or '')
_MEANING: dict[str, tuple[float, bool, str]] = {}
# Where the bundled stack's ReMe answers (deploy/memories/up.sh, addr_of). One at any other address is the person's own
# server, which that script neither starts nor gives a model.
STACK_URL = "http://reme:2333"


def _words_only(base: str) -> str:
    return "ReMe is matching words only, not meaning. " + (
        f"Run {START_COMMAND} again." if base == STACK_URL else "Check the embedding model on your ReMe server.")




class ReMeUnavailable(mp.MemoryError):
    def __init__(self, why: str):
        super().__init__(502, "memory_unavailable", f"ReMe did not answer: {mp.error_words(why)}")


# ReMe answers 200 with `success` false for work it did not do. What the person is told then, by what was asked:
NOT_KEPT = "This couldn't be saved, nothing was kept. Try again in a moment."
NOT_READ = "This memory couldn't be read just now. Try again in a moment."
NOT_CHANGED = "The change couldn't be saved, nothing was changed. Try again in a moment."
NOT_FORGOTTEN = "The record couldn't be forgotten, nothing was changed. Try again in a moment."
HISTORY_UNREAD = "The record's history couldn't be read. Try again in a moment."
# ReMe 0.4.2.2's own fixed words for it (its file steps). Its answers also carry paths, and a path or an error can hold a
# record's words: the log gets only what is matched here, never a piece of the answer.
_REASONS = ("no permission to write this file", "no permission to update this file", "no permission to read this file",
            "file changed outside ReMe", "target is not a file", "file does not exist", "file is too large", "not markdown",
            "no fields to update", "destination exists", "is not a directory", "query cannot be empty", "search call limit",
            "retarget raised", "not found", "save failed", "load failed", "invalid path")


def _why_not(d: dict) -> str:
    """Why ReMe did not do it, for the log: the fixed words, error types and errno names found in its answer."""
    said = f"{d.get('answer') or ''} {(d.get('metadata') or {}).get('error') or ''}"
    out = [w for w in _REASONS if w in said][:2]
    for name in dict.fromkeys(re.findall(r"\b[A-Z][A-Za-z]{2,40}\b", said)):
        t = getattr(builtins, name, None)
        if isinstance(t, type) and issubclass(t, BaseException):
            out.append(name)
    out += [errno.errorcode[int(n)] for n in dict.fromkeys(re.findall(r"\[Errno (\d{1,4})\]", said)) if int(n) in errno.errorcode]
    return ", ".join(out)[:200] or "no known reason"


def _not_done(route: str, d: dict) -> None:
    print(f"[memories] reme did not do a {route}: {_why_not(d)}", flush=True)


class _Broken(Exception):
    """One record among many that ReMe can't read: left out and counted, never the end of the others."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


async def _each(read):
    """One read among many: its answer, or the _Broken it ended in. ReMe not answering at all still raises."""
    try:
        return await read
    except _Broken as e:
        return e
    except (ValueError, TypeError, KeyError, AttributeError) as e:       # a file that doesn't read as a record
        return _Broken(type(e).__name__)


def _left_out(what: str, broken: list, of: int) -> None:
    mp.left_out("reme", what, [b.why for b in broken], of)


def _done(route: str, d: dict, told: str | None) -> dict:
    """ReMe's answer when it did the work; otherwise its reason is logged and the person is told so. `told` None: the read
    is one among many, and its caller counts it (_each)."""
    if not d.get("success"):
        if told is None:
            raise _Broken(_why_not(d))
        _not_done(route, d)
        raise mp.MemoryError(503, "memory_unavailable", told)
    return d


async def check(api_key: str, base_url: str = "") -> str:
    """'' when a ReMe server answers at this address, else why not, in a sentence."""
    if not base_url:
        return "ReMe needs the address of your server."
    try:
        async with httpx.AsyncClient(timeout=20, transport=_transport()) as c:
            r = await c.post(base_url.rstrip("/") + "/version", json={}, headers={"Authorization": f"Bearer {api_key}"} if api_key else {})
    except httpx.HTTPError as e:
        return f"ReMe could not be reached at that address: {type(e).__name__}."
    return "" if r.status_code == 200 else f"ReMe refused the connection (HTTP {r.status_code})."


def _now() -> str:
    d = _dt.datetime.now(_dt.timezone.utc)
    return d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"


def _folder(attrs: dict) -> str:
    """A record's folder from its attributes: plain names only, so it stays inside the memory."""
    parts = [_SAFE.sub("", p).strip(" .") for p in str((attrs or {}).get("folder") or "").split("/")]
    return "/".join(p for p in parts if p)


class ReMe(mp.Provider):
    id = "reme"
    # A finished task is kept as a note of its own (episodes/<id>.md), one a person reads and edits: it is what ReMe kept,
    # so a turn counts it (app.py's _derived_records). Other engines' episodes are the input, and what they drew counts.
    episode_is_kept = True

    def __init__(self, base_url: str = "", api_key: str = "", by_meaning: bool = False):
        self.base, self.key, self.by_meaning = base_url.rstrip("/"), api_key, by_meaning
        self.notice = ""             # what a person is told of this server (GET /v1/memories/providers)
        self._recent: dict[str, list[tuple[float, str]]] = {}

# What ReMe itself makes and how it links it: the part of a memory's schema nobody sets. The console draws it locked
# beside what a person can set; record types and reference rels as this adapter answers them.
    BUILTIN = {
        "types": [
            {"name": "episode", "description": "A conversation ReMe was given, kept as a file."},
            {"name": "note", "description": "What ReMe's own agent wrote down about a conversation."},
        ],
        "relations": [
            {"name": "derived_from", "from": "note", "to": "episode", "description": "The conversation the note is about."},
        ],
    }

    def capabilities(self) -> dict:
        return {"id": self.id, "isolation": "enforced_filter", "derivation": "agent", "layout": "files",
                "observe": {"keeps_episodes": True, "answers": "records"},
                "recall": {"signals": ["query", "text", "filters"] if self.by_meaning else ["text", "filters"], "abstain": False,
                           "filters": {"native": [], "applied_after_ranking": "every filter"}},
                "history": {"content": "versions", "structure": "none", "emulated": True}, "as_of": "one record",
                "revise": "native", "forget": "emulated", "erase": {"unreachable": "none"},
                "prime": True, "consolidate": False, "holds": True, "queries": {"named": False, "free": None},
                "types": False, "graph": {"entities": "stated"}, "schema": {"mode": "none", "builtin": self.BUILTIN},
                "content": {"media": ["text/*"], "describes": []}}

    async def bind(self, org, workspace):
        fields = await mp.CREDENTIALS(org, workspace, self.id) if mp.CREDENTIALS else None
        base = str((fields or {}).get("base_url") or "").strip().rstrip("/")
        if not base:
            raise mp.MemoryError(503, "memory_unavailable", "ReMe is not connected for this workspace: connect it with your server's address.")
        bound = ReMe(base, str((fields or {}).get("api_key") or ""))
        bound.by_meaning, bound.notice = await bound._searches_by_meaning()
        return bound

    async def _searches_by_meaning(self) -> tuple[bool, str]:
        """(whether it searches by meaning, what is wrong when it is set up to and can't). ReMe's embeddings are off
        unless its config turns them on, so this server's answer decides what is declared. One whose embedding model
        stopped answering still searches, by words, and says so only in its own health: it takes a write to find the
        model again, and then fills in what it missed. Read at most once a minute: `bind` runs on every call."""
        hit = _MEANING.get(self.base)
        if hit and time.time() - hit[0] < 60:
            return hit[1], hit[2]
        try:
            d = await self._call("health_check", timeout=10)
        except mp.MemoryError:
            return (hit[1], hit[2]) if hit else (False, "")
        stores = (((d.get("metadata") or {}).get("health") or {}).get("components") or {}).get("embedding_store") or {}
        # a server from before `is_healthy` says nothing of it, and is taken as working
        down = any(isinstance(x, dict) and x.get("is_healthy") is False for x in stores.values())
        if down != bool(hit and hit[2]):
            print(f"[memories] reme search_by_meaning={'down' if down else 'back'}", flush=True)
        _MEANING[self.base] = (time.time(), bool(stores) and not down, _words_only(self.base) if down else "")
        return _MEANING[self.base][1:]

    # ── the wire: every route is a POST that answers {answer, success, metadata} ──────────────
    async def _call(self, route: str, body: dict | None = None, timeout: float = TIMEOUT_S) -> dict:
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        try:
            async with httpx.AsyncClient(timeout=timeout, transport=_transport()) as c:
                r = await c.post(self.base + "/" + route, json=body or {}, headers=headers)
        except httpx.HTTPError as e:
            raise ReMeUnavailable(type(e).__name__)
        if r.status_code in (401, 403):
            raise mp.MemoryError(503, "memory_unavailable", "ReMe refused this workspace's key: reconnect it.")
        if r.status_code != 200:
            raise ReMeUnavailable(f"HTTP {r.status_code}")
        return r.json() or {}

    @staticmethod
    def _dir(mid: str) -> str:
        return f"{ROOT}/{mid}"

    async def _listed(self, mid: str) -> tuple[list[str], bool]:
        """The memory's files, and whether the list may have stopped short of them (FILES_MOST above): none for a folder that
        isn't there. A list ReMe says failed is an error, never a memory with no files."""
        most, full = min(FILES_MOST, LISTED_MOST), 0
        while True:
            d = await self._call("list", {"path": self._dir(mid), "recursive": True, "extensions": ["md"], "limit": most})
            if not d.get("success") and re.fullmatch(r"Error: directory .* does not exist", str(d.get("answer") or ""), re.DOTALL):
                return [], False
            items = (_done("list", d, NOT_READ).get("metadata") or {}).get("items") or []
            if full and len(items) <= full:
                print(f"[memories] reme gave {len(items)} files again for a larger limit ({most}): exactly that many, or a cap "
                      "of the server's own; read as a list that may be cut", flush=True)
                return items, True
            if len(items) < most:
                return items, False
            if most >= LISTED_MOST:
                return items, True
            most, full = min(most * 2, LISTED_MOST), len(items)

    async def _path_of(self, mid: str, rid: str) -> str | None:
        if not re.fullmatch(r"hrec_[0-9a-f]{32}", rid or ""):
            return None
        listed, cut = await self._listed(mid)
        for p in listed:
            if p.rsplit("/", 1)[-1] == f"{rid}.md" and f"/{HISTORY}/" not in p:
                return p
        if cut:        # it may be past the list: never said not to be there
            raise mp.MemoryError(422, "memory_unsupported", NOT_FOUND)
        return None

    # ── one shape in, one shape out ───────────────────────────────────────────────────────────
    @staticmethod
    def _front(rid: str, record: dict, writer: dict, version: int, status: str = "active") -> dict:
        title = str(record.get("title") or "")
        said = mp.text_of(record.get("content") or [])
        t = record.get("time") or {}
        f = {"name": (title or said[:80] or rid), "description": said[:200].replace("\n", " ") or title or rid, "hr_id": rid,
             "hr_type": record.get("type") or "note", "hr_version": version, "hr_status": status, "hr_written_at": _now(),
             "hr_writer": {k: v for k, v in (writer or {}).items() if v}}
        if title:
            f["hr_title"] = title
        if record.get("attributes"):
            f["hr_attributes"] = record["attributes"]
        if record.get("references"):
            f["hr_refs"] = record["references"]
        for k in ("valid_from", "valid_to"):
            if t.get(k):
                f["hr_" + k] = t[k]
        return f

    @staticmethod
    def _text(front: dict, body: str, refs_at: dict[str, str] | None = None) -> str:
        head = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in front.items())
        links = [p for p in (refs_at or {}).values()]
        tail = "\n\n" + LINKS + "\n" + "\n".join(f"- [[{p}]]" for p in links) + "\n" if links else "\n"
        return f"---\n{head}\n---\n\n{body}{tail}"

    @staticmethod
    def _body(raw: str) -> str:
        text = raw or ""
        if text.startswith("---"):
            end = text.find("\n---", 3)
            if end >= 0:
                text = text[end + 4:]
        return text.split(LINKS, 1)[0].strip()

    async def _read(self, path: str, told: str | None = NOT_READ) -> dict | None:
        """One record, None when it isn't there (or was erased while it was read). A read that failed is an error in the words
        of `told`, never taken for a record that isn't there or for the record's own words."""
        st = await self._call("stat", {"path": path})
        meta = st.get("metadata") or {}
        if meta.get("exists") is False:
            return None
        _done("stat", st, told)
        raw = await self._call("load", {"path": path})
        if not raw.get("success") and str(raw.get("answer") or "") == "Error: file does not exist":
            return None
        _done("load", raw, told)
        return self._out(path, meta.get("frontmatter") or {}, self._body(str(raw.get("answer") or "")), meta.get("mtime"))

    @staticmethod
    def _out(path: str, f: dict, body: str, mtime=None) -> dict:
        rid = path.rsplit("/", 1)[-1][:-3]
        attrs = f.get("hr_attributes") if isinstance(f.get("hr_attributes"), dict) else {}
        if "hr_id" not in f:                # a note ReMe's agent wrote, before it was claimed
            attrs = {**attrs, **({"memory_tags": f["memory_tags"]} if f.get("memory_tags") else {})}
        status = str(f.get("hr_status") or "active")
        version = mp.version_of(f.get("hr_version"))
        written = f.get("hr_written_at") or (str(mtime) + "Z" if mtime else None)
        writer = f.get("hr_writer") if isinstance(f.get("hr_writer"), dict) else {"kind": "provider", "id": "reme"}
        return {"id": rid, "type": str(f.get("hr_type") or "note"), "title": str(f.get("hr_title") or (f.get("name") if "hr_id" not in f else "") or ""),
                "content": [{"type": "text", "text": body}] if body else [], "attributes": attrs,
                "references": f.get("hr_refs") if isinstance(f.get("hr_refs"), list) else [], "version": version, "status": status,
                "supersedes": version - 1 if version > 1 else None,
                "time": {"valid_from": f.get("hr_valid_from"), "valid_to": f.get("hr_valid_to"), "written_at": written,
                         "invalidated_at": written if status != "active" else None},
                "written_by": writer}

    async def _refs_at(self, mid: str, refs: list) -> dict[str, str]:
        """Where each record of this memory that `refs` name is, for ReMe's own links. One past a cut listing gets no link:
        the reference is kept with the record either way."""
        ids = [str(x["record_id"]) for x in refs or [] if str(x.get("memory_id") or mid) == mid and x.get("record_id")]
        if not ids:
            return {}
        at = {p.rsplit("/", 1)[-1][:-3]: p for p in (await self._listed(mid))[0] if f"/{HISTORY}/" not in p}
        return {rid: at[rid] for rid in ids if rid in at}

    def _touched(self, mid: str, path: str) -> None:
        now = time.time()
        self._recent[mid] = [x for x in self._recent.get(mid, []) if now - x[0] < RECENT_S and x[1] != path] + [(now, path)]

    async def _save(self, mid: str, path: str, front: dict, body: str, refs: list | None, told: str = NOT_KEPT) -> None:
        text = self._text(front, body, await self._refs_at(mid, refs or []))
        _done("save", await self._call("save", {"path": path, "content": text}), told)
        self._touched(mid, path)

    # ── lifecycle ─────────────────────────────────────────────────────────────────────────────
    async def create(self, mid, memory):
        _done("save", await self._call("save", {"path": f"{self._dir(mid)}/{HISTORY}/created.txt",
                                                "content": str(memory.get("name") or mid)}), NOT_KEPT)

    async def drop(self, mid):
        await self._gone(self._dir(mid))
        self._recent.pop(mid, None)

    async def count(self, mid):
        listed, cut = await self._listed(mid)
        n = sum(1 for p in listed if f"/{HISTORY}/" not in p)
        # a list that may have stopped short: the memory holds this many or more
        return mp.AtLeast(n) if cut else n

    # ── writes ────────────────────────────────────────────────────────────────────────────────
    async def remember(self, mid, record, writer):
        rid = "hrec_" + uuid.uuid4().hex
        folder = _folder(record.get("attributes") or {})
        path = "/".join(x for x in (self._dir(mid), folder, f"{rid}.md") if x)
        body = mp.text_of(record.get("content") or [])
        front = self._front(rid, record, writer, 1)
        await self._save(mid, path, front, body, record.get("references"))
        return self._out(path, front, body)

    async def observe(self, mid, episodes, writer):
        records = []
        for e in episodes:
            rid = "hrec_" + uuid.uuid4().hex
            parts = [p for p in e.get("content") or [] if p.get("text")]
            body = "\n\n".join(f"{p.get('name') or p.get('role')}: {p['text']}" if p.get("name") or p.get("role") else str(p["text"])
                                 for p in parts)
            on_behalf = {"kind": "provider", "id": self.id, "on_behalf_of": f"{writer.get('kind')}:{writer.get('id')}"}
            record = {"type": "episode", "attributes": e.get("attributes") or {}, "content": [{"type": "text", "text": body}]}
            vf = ((e.get("time") or {}).get("valid_from"))
            if isinstance(vf, str) and vf:
                record["time"] = {"valid_from": vf}
            front = self._front(rid, record, on_behalf, 1)
            path = f"{self._dir(mid)}/episodes/{rid}.md"
            await self._save(mid, path, front, body, None)
            records.append(self._out(path, front, body))
            note = await self._note_from(mid, rid, parts, on_behalf, vf if isinstance(vf, str) and vf else None)
            if note:
                records.append(note)
        return {"records": records, "job": None}

    async def _note_from(self, mid: str, rid: str, parts: list[dict], writer: dict,
                         valid_from: str | None = None) -> dict | None:
        """ReMe's agent writes a note about the turn into the shared `daily` folder. It is moved into this
        memory's folder before anything else can read it there. A failure here costs the note, not the episode."""
        msgs = [{"name": str(p.get("name") or p.get("role") or "user"), "role": p.get("role") if p.get("role") in ("user", "assistant", "system") else "user", "content": p["text"]} for p in parts]
        try:
            # memory_hint: ReMe's own guidance for the note its agent writes ("Extra hint" in its auto_memory prompt)
            d = await self._call("auto_memory", {"messages": msgs, "session_id": f"{mid}_{rid}", "memory_hint": mp.EXTRACTION_GUIDE})
        except mp.MemoryError:
            return None
        made = str((d.get("metadata") or {}).get("path") or "")
        if not d.get("success") or not made:
            return None
        note_id = "hrec_" + uuid.uuid4().hex
        dst = f"{self._dir(mid)}/notes/{note_id}.md"
        moved = await self._call("move", {"src_path": made, "dst_path": dst, "retarget": False})
        if not moved.get("success") or (moved.get("metadata") or {}).get("src_removed") is False:
            _not_done("move", moved)
            await self._note_left(made)                     # never left in the folder every memory shares
            if not moved.get("success"):
                return None
        metadata = {
            "hr_id": note_id, "hr_type": "note", "hr_version": 1, "hr_status": "active", "hr_written_at": _now(), "hr_writer": writer,
            "hr_refs": [{"rel": "derived_from", "memory_id": mid, "record_id": rid}]}
        if valid_from:
            metadata["hr_valid_from"] = valid_from
        named = await self._call("frontmatter_update", {"path": dst, "metadata": metadata})
        if not named.get("success"):
            _not_done("frontmatter_update", named)
            await self._note_left(dst)                      # a note that doesn't say whose it is isn't kept
            return None
        self._touched(mid, dst)
        return await self._read(dst)

    async def _note_left(self, path: str) -> None:
        """A note that could not be placed is deleted. One that stays is logged; it costs the note, not the episode."""
        d = await self._call("delete", {"path": path})
        if not d.get("success") and (d.get("metadata") or {}).get("error") != "not found":
            _not_done("delete", d)

    @staticmethod
    def _same(a: dict, b: dict) -> bool:
        """The same version of a record: its number and what it says. The number alone doesn't tell, since a damaged one
        reads as 1. The time is left out: a file without one of its own is dated by when it was last written."""
        return mp.version_of(a.get("version")) == mp.version_of(b.get("version")) and all(
            a.get(k) == b.get(k) for k in ("type", "title", "content", "attributes", "references"))

    async def _keep_version(self, mid: str, rid: str, cur: dict) -> None:
        """The record as it stands, added to its history before it changes. A change that failed after this left the
        version here already: asking again finds it and writes nothing, so each version is kept once."""
        kept = await self._kept(mid, rid, NOT_CHANGED)
        if any(self._same(v, cur) for v in kept):
            return
        _done("save", await self._call("save", {"path": f"{self._dir(mid)}/{HISTORY}/{rid}.json",
                                                "content": json.dumps([*kept, cur])}), NOT_CHANGED)

    async def _kept(self, mid: str, rid: str, told: str = HISTORY_UNREAD) -> list[dict]:
        """The versions kept for a record: none when it has no history file. One that can't be read is an error, never
        "none": the next change would write over every version in it."""
        d = await self._call("load", {"path": f"{self._dir(mid)}/{HISTORY}/{rid}.json"})
        if not d.get("success") and str(d.get("answer") or "") == "Error: file does not exist":
            return []
        try:
            kept = json.loads(str(_done("load", d, told).get("answer") or "[]"))
        except ValueError:
            kept = None
        if not isinstance(kept, list) or not all(isinstance(v, dict) for v in kept):
            print("[memories] reme's history file for a record does not read as one", flush=True)
            raise mp.MemoryError(503, "memory_unavailable", told)
        return kept

    async def revise(self, mid, rid, patch, writer):
        path = await self._path_of(mid, rid)
        cur = await self._read(path, NOT_CHANGED) if path else None
        if not cur or cur["status"] != "active":
            raise mp.MemoryError(404, "memory_record_not_found", "No such record in this memory.", "record_id")
        await self._keep_version(mid, rid, cur)
        merged = {"type": cur["type"], "title": patch.get("title", cur["title"]), "content": patch.get("content", cur["content"]),
                  "attributes": {**cur["attributes"], **(patch.get("attributes") or {})}, "references": patch.get("references", cur["references"]),
                  "time": {**{k: cur["time"][k] for k in ("valid_from", "valid_to")}, **(patch.get("time") or {})}}
        version = cur["version"] + 1
        front = self._front(rid, merged, writer, version)
        body = mp.text_of(merged["content"])
        folder = _folder(merged["attributes"])
        new_path = "/".join(x for x in (self._dir(mid), folder, f"{rid}.md") if x)
        if new_path != path:
            # overwrite: an earlier try's copy may be there already, the same record under the same id
            moved = _done("move", await self._call("move", {"src_path": path, "dst_path": new_path, "overwrite": True}), NOT_CHANGED)
            if (moved.get("metadata") or {}).get("src_removed") is False:
                await self._gone(path)                      # or the record would be there twice, once in its old words
        await self._save(mid, new_path, front, body, merged["references"], NOT_CHANGED)
        return {**self._out(new_path, front, body), "supersedes": cur["version"]}

    async def forget(self, mid, rid, writer):
        path = await self._path_of(mid, rid)
        cur = await self._read(path, NOT_FORGOTTEN) if path else None
        if not cur or cur["status"] != "active":
            raise mp.MemoryError(404, "memory_record_not_found", "No such record in this memory.", "record_id")
        _done("frontmatter_update", await self._call("frontmatter_update", {"path": path, "metadata": {
            "hr_status": "forgotten", "hr_forgotten_by": f"{writer.get('kind')}:{writer.get('id')}", "hr_written_at": _now()}}), NOT_FORGOTTEN)
        return await self._read(path)

    async def erase(self, mid, rids):
        """Each record's history and conversation go first and the record last: a step that fails leaves the record, so asking
        again finds it and ends it. What an erase that stopped half way left is taken too, though its record is gone."""
        ids = [rid for rid in rids if re.fullmatch(r"hrec_[0-9a-f]{32}", rid or "")]
        listed, cut = await self._listed(mid) if ids else ([], False)
        at = {p.rsplit("/", 1)[-1][:-3]: p for p in listed if f"/{HISTORY}/" not in p}
        if cut and any(rid not in at for rid in ids):
            # the list may have stopped short of it: never said erased, nor its history taken, while the record may stand
            raise mp.MemoryError(422, "memory_unsupported", TOO_MANY)
        erased = []
        for rid in ids:
            took = [await self._gone(p) for p in (f"{self._dir(mid)}/{HISTORY}/{rid}.json", f"session/dialog/{mid}_{rid}.jsonl",
                                                  *([at[rid]] if rid in at else []))]
            if any(took):
                erased.append(rid)
        return {"erased": erased, "unreachable": []}

    async def _gone(self, path: str) -> bool:
        """The file deleted: True when it was there, False when there was none. ReMe answers 200 with `success` false for a
        missing file ("not found" in its metadata) and for a delete that failed: the second is an error, never read as gone."""
        d = await self._call("delete", {"path": path})
        if d.get("success"):
            return True
        if (d.get("metadata") or {}).get("error") == "not found":
            return False
        _not_done("delete", d)
        raise ReMeUnavailable("a file was not deleted")

    # ── reads ─────────────────────────────────────────────────────────────────────────────────
    async def get(self, mid, rid, as_of=None):
        path = await self._path_of(mid, rid)
        if not path:
            return None
        if as_of:
            past = [v for v in await self.history(mid, rid) if str(v["time"]["written_at"] or "") <= as_of]
            return {**past[-1], "status": "active"} if past else None
        return await self._read(path)

    async def history(self, mid, rid):
        head = await self.get(mid, rid)
        if not head:
            raise mp.MemoryError(404, "memory_record_not_found", "No such record in this memory.", "record_id")
        # a change that failed after its history was written left the version that still stands there: it is the head
        kept = [v for v in await self._kept(mid, rid) if not self._same(v, head)]
        out = []
        for i, v in enumerate(kept):
            until = kept[i + 1]["time"]["written_at"] if i + 1 < len(kept) else head["time"]["written_at"]
            out.append({**v, "version": mp.version_of(v.get("version")), "status": "superseded", "time": {**v["time"], "invalidated_at": until}})
        return [*out, head]

    async def _rows(self, mid: str, include_all: bool, degraded: list[str], unread: list[str], what: str = "a list") -> list[dict]:
        """Every record, newest first. A listing that may have stopped short is said in `degraded`. A record that can't be
        read is left out, said in `degraded` and its file's name added to `unread`; when none can be read, an error."""
        rows, broken = [], []
        listed, cut = await self._listed(mid)
        if cut:
            degraded.append(f"reme:capped_at_{len(listed)}_files")
        files = [p for p in listed if f"/{HISTORY}/" not in p]
        for p in files:
            x = await _each(self._read(p, None))
            if isinstance(x, _Broken):
                broken.append(x)
                unread.append(p.rsplit("/", 1)[-1][:-3])
            elif x and (include_all or x["status"] == "active"):
                rows.append(x)
        if broken:
            _left_out(what, broken, len(files))
            if len(broken) == len(files):
                raise mp.MemoryError(503, "memory_unavailable", NOT_READ)
            degraded.append(f"read:unread:{len(broken)}")
        rows.sort(key=lambda x: str(x["time"]["written_at"] or ""), reverse=True)
        return rows

    async def prime(self, mid, budget):
        said: list[str] = []
        unread: list[str] = []
        read = await self._rows(mid, True, said, unread, "a task's standing instructions")
        out = mp.within_budget([x for x in read if x["status"] == "active" and x["attributes"].get("standing") is True], budget)
        cut = any(d.startswith("reme:capped_at_") for d in said)          # more may be kept past the listing
        return {**out, "truncated": out["truncated"] or cut,
                **({"partial": {"read": len(read), "of": len(read) + len(unread), "unread": len(unread)}} if unread else {})}

    async def list(self, mid, req):
        if req.get("as_of"):
            raise mp.MemoryError(422, "memory_unsupported", "This memory's provider does not list a memory as of a past time.")
        at = mp.cursor_at(req)
        types = [t for t in (req.get("types") or []) if t]
        degraded: list[str] = []
        unread: list[str] = []
        rows = [x for x in await self._rows(mid, req.get("include") == "all", degraded, unread) if not types or x["type"] in types]
        size = int(req.get("limit") or 50)
        return {"records": rows[at:at + size], "next": str(at + size) if at + size < len(rows) else None,
                **({"unread": mp.unread_of(unread)} if unread else {}), **({"degraded": degraded} if degraded else {})}

    async def recall(self, mid, req):
        degraded: list[str] = []
        if req.get("as_of"):
            degraded.append("as_of:not_supported")
        query, text = str(req.get("query") or "").strip(), str(req.get("text") or "").strip()
        limit = int(req.get("limit") or 8)
        types = [t for t in (req.get("types") or []) if t]
        later = [req["filters"]] if req.get("filters") else []
        if later:
            degraded.append("filters:applied_after_ranking")

        def keep(x: dict) -> bool:
            return x["status"] == "active" and (not types or x["type"] in types) and all(mp.matches(x, f) for f in later)
        if not query and not text:
            rows = [x for x in await self._rows(mid, False, degraded, []) if keep(x)]
            return {"results": [{"record": x, "memory_id": mid, "score": 1.0, "why": ["filters"]} for x in rows[:limit]], "degraded": degraded, "abstain": False}
        asked = f"{query} {text}".strip()
        d = _done("search", await self._call("search", {"query": asked, "limit": max(limit * 5, SEARCH_WIDTH)}), NOT_READ)
        meta = d.get("metadata") or {}
        # its `hybrid` count is false when only vectors matched, so that isn't what says words. A server with
        # embeddings that found words and no vectors had them fail for this search.
        n = meta.get("counts") or {}
        if query and not n.get("vector") and (n.get("keyword") or not self.by_meaning):
            degraded.append("query:searched_as_words")
        prefix = self._dir(mid) + "/"
        results, seen, broken, tried = [], set(), [], 0
        for hit in meta.get("results") or []:
            p = str(hit.get("path") or "")
            if not p.startswith(prefix) or f"/{HISTORY}/" in p or p in seen:
                continue                     # another memory's file: the server's search has no folder scope
            seen.add(p)
            x = await _each(self._read(p, None))
            tried += 1
            if isinstance(x, _Broken):
                broken.append(x)
            elif x and keep(x):
                scores = hit.get("scores") or {}
                results.append({"record": x, "memory_id": mid, "score": scores.get("score"),
                                "why": [w for w, on in (("text", scores.get("keyword")), ("query", scores.get("vector")), ("filters", later)) if on] or ["text"]})
        # what was just written and isn't indexed yet: matched here by its words
        words = [w for w in re.findall(r"\w+", asked.lower()) if len(w) > 2]
        now = time.time()
        for at, p in self._recent.get(mid, []):
            if now - at >= RECENT_S or p in seen:
                continue
            x = await _each(self._read(p, None))
            tried += 1
            if isinstance(x, _Broken):
                broken.append(x)
            elif x and keep(x) and words:
                said = mp.record_words(x).lower()
                hits = sum(1 for w in words if w in said)
                if hits:
                    seen.add(p)
                    results.append({"record": x, "memory_id": mid, "score": hits / len(words), "why": ["text"]})
        if broken:
            _left_out("a search", broken, tried)
            if len(broken) == tried:
                raise mp.MemoryError(503, "memory_unavailable", NOT_READ)
            degraded.append(f"read:unread:{len(broken)}")
        results.sort(key=lambda r: -(r.get("score") or 0))
        return {"results": results[:limit], "degraded": degraded, "abstain": False}
