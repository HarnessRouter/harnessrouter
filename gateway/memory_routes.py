"""The Harness Memories sub-protocol over HTTP: every route is the caller's principals, one access
check in memory_plane, and one call to the memory's provider. Nothing here knows a provider."""
from __future__ import annotations

import asyncio
import datetime
import hashlib
import json
import os
import re
import time
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

import body_ceiling
import memory_choice
import memory_live
import memory_plane as mp

router = APIRouter()
_principal = None          # app.py's resolver, bound by install()
_workspace_of = None       # app.py's rule for which workspace a call is about, bound by install()
_uhp_error = None


_file_bytes = None          # app.py's reader of an uploaded file's bytes, bound by install()
_on_grant = None            # app.py's hook after a grant is written, bound by install()
_used_by = None             # app.py's answer to which agents use each memory, bound by install()
_engines_running = None     # app.py's answer to which engines are connected for a workspace and answering, bound by install()


def install(app, principal, uhp_error, graph, file_meta=None, file_bytes=None, on_grant=None, workspace_of=None,
            used_by=None, engines_running=None, covers=None) -> None:
    """Bind the gateway's principal resolver, error envelope, graph backing and file store, and
    mount the routes. `on_grant(org, principal)` runs after a grant is written: the gateway uses
    it to give an agent that was just let into its first memory the tools to use it. `workspace_of` is the
    plug routes' own rule for which workspace a call is about, so the two can't disagree. `used_by(org, caller)`
    answers {memory id: [{harness_id, name}]}: the agents the caller may see that hold a grant on each.
    `engines_running(org, workspace)` answers the engines connected there that answer now (memory_choice reads it).
    `covers` is where memories' covers are kept (memory_plane.COVERS)."""
    global _principal, _uhp_error, _file_bytes, _on_grant, _workspace_of, _used_by, _engines_running
    _principal, _uhp_error, mp.GRAPH, mp.FILES, _file_bytes, _on_grant = principal, uhp_error, graph, file_meta, file_bytes, on_grant
    _workspace_of, _used_by, _engines_running = workspace_of, used_by, engines_running
    mp.COVERS = covers
    if os.environ.get("HR_MEMORY_FIXTURE") == "1" and "fixture" not in mp.PROVIDERS:
        import memory_fixture
        mp.PROVIDERS["fixture"] = memory_fixture.FixtureProvider()
    app.include_router(router)


def principals_of(p: dict) -> list[str]:
    """Who a caller is to the access model: the person (or, for a key minted for no one, the key itself as
    key:<key id>, mp.creator_of), and the group that is the workspace it acts in."""
    out = []
    creator = mp.creator_of(p)
    if creator:
        out.append(mp.creator_principal(creator))
    if p.get("workspace"):
        out.append(f"group:{p['workspace']}")
    return out


async def _who(request: Request) -> tuple[str, str, str, list[str]]:
    p = await _principal(request)
    org = p.get("org", "")
    if not org:
        raise _uhp_error(401, "invalid_credential", "Missing or invalid API key.")
    request.state.hr_caller = p
    # The workspace a memory belongs to is decided exactly as a plug's is, so a memory finds the provider
    # its own workspace connected, and a key held to a workspace can't name another to spend its vendor account.
    # The caller acts in that workspace alone: it reaches that workspace's memories and no other's (mp.acting_in).
    ws = _workspace_of(request, p)
    # the second value is who this caller acts as (mp.creator_of): a member, or a key minted for no one as key:<id>
    return org, mp.creator_of(p), ws, mp.placed(principals_of(p), ws)


def _writer(request: Request) -> dict:
    """Who this call writes as: the principal that authenticated it (memory_plane.writer_of_caller), set by _who."""
    return mp.writer_of_caller(getattr(request.state, "hr_caller", {}) or {})


# The most one memory request's body may be: each is read whole into this process, so its stated length is checked first
# and the body is read no further than one chunk past this (body_ceiling). A longer one is refused 413 memory_too_large,
# naming the most and the size sent, never cut. An observe call's text keeps its own total inside it (OBSERVE_TEXT_MAX);
# a cover keeps its own (_cover_bytes).
BODY_MAX = 512 * 1024


async def _body(request: Request) -> bytes:
    try:
        return await body_ceiling.read_within(request, BODY_MAX)
    except body_ceiling.TooLarge as e:
        raise _uhp_error(413, "memory_too_large", e.said("memory request"), None,
                         {"max_bytes": e.most, "sent_bytes": e.sent}) from None


async def _json(request: Request) -> dict:
    raw = await _body(request)
    try:
        body = json.loads(raw or b"null")
    except (ValueError, RecursionError):        # a body nested past the parser's depth is not a body either
        body = None
    if not isinstance(body, dict):
        raise _uhp_error(422, "memory_invalid", "The request body is a JSON object.")
    # JSON can spell a lone surrogate (\ud800), which no UTF-8 store can hold. Taken as text, it was saved, the
    # create answered 500, and every later list of the org's memories answered 500 too: one request broke the list.
    try:
        json.dumps(body, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise _uhp_error(422, "memory_invalid", "The request body holds text that is not valid Unicode.") from None
    except RecursionError:
        raise _uhp_error(422, "memory_invalid", "The request body is nested too deeply.") from None
    return body


def _err(e: mp.MemoryError):
    return _uhp_error(e.status, e.code, e.message, e.param)


def guarded(fn):
    """A MemoryError raised anywhere below a route leaves as the protocol's error envelope."""
    import functools

    @functools.wraps(fn)
    async def wrapper(*a, **kw):
        try:
            return await fn(*a, **kw)
        except mp.MemoryError as e:
            raise _err(e)
    return wrapper


async def _once(request: Request, org: str, member: str, mid: str, what: str, write):
    """A write that makes something, made once per Idempotency-Key: a retry with the key of a write
    that was answered gets that answer again and makes nothing. The key is the caller's (an agent's
    CLI retries a tool call; a client retries after a timeout), scoped to the caller, the memory and
    the operation. Kept with the graph, so any replica answers the retry. `write()` returns
    (status, body)."""
    key = (request.headers.get("Idempotency-Key") or "").strip()
    if not key:
        return await write()
    vid = "hmw_" + hashlib.sha256(f"{org}|{member}|{mid}|{what}|{key}".encode()).hexdigest()[:40]
    seen = await mp.GRAPH.get(vid, label="MemoryWrite")
    if seen and seen.get("answer"):
        return int(seen.get("status") or 200), json.loads(seen["answer"])
    status, body = await write()
    await mp.GRAPH.upsert("MemoryWrite", vid, {"org": org, "memory_id": mid, "status": str(status),
                                             "answer": json.dumps(body, separators=(",", ":")), "at": str(int(time.time()))})
    return status, body


def _answer_of(status: int, body: dict):
    return body if status == 200 else JSONResponse(body, status_code=status)


async def _records_out(org, mid, records, pr) -> list[dict]:
    seen: dict = {}
    return [await mp.present(org, mid, r, pr, seen) for r in records]


async def _answer(org, m, pr, res: dict, places: dict | None = None) -> dict:
    """A recall-shaped answer: the results presented to this reader, each with the memory it is
    in (the place to walk from), and where the reader can go from the memory that was asked."""
    seen: dict = {}
    places = places or {str(m["id"]): m}
    results = []
    for x in res.get("results") or []:
        mid = str(x.get("memory_id") or m["id"])
        results.append({"record": await mp.present(org, mid, x["record"], pr, seen),
                        "memory": {"id": mid, "name": (places.get(mid) or {}).get("name") or ""},
                        "score": x.get("score"), "why": x.get("why") or []})
    return {"object": "memory.recall", "results": results, **await mp.neighbours(org, m, pr),
            "degraded": res.get("degraded") or [], "abstain": bool(res.get("abstain")),
            **({"next_offset": res["next_offset"]} if "next_offset" in res else {})}


# ── what a route answers, shared with the MCP control plane ─────────────────────────────────────
# Each of these is the whole of a route's answer, and the memory control plane's seam (memory_control_local) stands on
# exactly the same functions: what an agent reaches through a tool is what the same key reaches on the route.
async def providers_out(org: str, ws: str) -> dict:
    out = []
    for pid, p in sorted(mp.PROVIDERS.items()):
        try:
            bound, connected = await p.bind(org, ws or "default"), True
        except mp.MemoryError:
            bound, connected = p, False
        notice = await bound.server_notice() if connected else ""       # connected, and part of it isn't working
        out.append({**bound.capabilities(), "connected": connected, **({"notice": notice} if notice else {})})
    return {"object": "list", "data": out}


async def schema_out(org: str, pr: list[str], mid: str) -> dict:
    m, _ = await mp.need(org, mid, pr, "read")
    prov = await mp.provider_of(m)
    return {"object": "memory.schema", "memory_id": mid, "applies": prov.capabilities().get("schema") or {"mode": "none"}, **mp.schema_of(m)}


async def types_out() -> dict:
    core = [{"type": t, "core": True} for t in mp.CORE_TYPES]
    ext = [dict(t, provider=pid) for pid, p in sorted(mp.PROVIDERS.items()) for t in await p.types()]
    return {"object": "list", "data": core + ext}


async def memories_out(org: str, caller: dict, pr: list[str], parent: str = "", ancestor: str = "", granted: bool = False,
                       counts: bool = True, q: str = "", sort: str = "") -> dict:
    if sort not in ("", "name", "recent"):
        raise mp.MemoryError(422, "memory_invalid", "`sort` is name or recent.", "sort")
    if granted:
        data = await mp.given(org, pr)
    elif ancestor:
        m, _ = await mp.need(org, ancestor, pr, "read")
        data = []
        for k in await mp._subtree(org, m["id"]):
            kp = await mp.effective(org, k, pr)
            if kp:
                data.append(await mp.out(org, k, pr, kp))
    else:
        data = await (mp.children(org, parent, pr, counts) if parent else mp.roots(org, pr, counts))
    words = " ".join(q.split()).casefold()
    if words:
        data = [x for x in data if words in f"{x.get('name') or ''}\n{x.get('description') or ''}".casefold()]
    if sort == "recent":
        data = sorted(data, key=lambda x: (-(x.get("last_used_at") or 0), str(x.get("name") or "").casefold(), x["id"]))
    users = await _used_by(org, caller) if _used_by else {}
    return {"object": "list", "data": [{**x, "used_by": users.get(str(x["id"]), [])} for x in data]}


async def memory_out(org: str, caller: dict, pr: list[str], mid: str) -> dict:
    m, privs = await mp.need(org, mid, pr, "read")
    users = await _used_by(org, caller) if _used_by else {}
    return {**await mp.out(org, m, pr, privs), "used_by": users.get(mid, [])}


async def grants_out(org: str, pr: list[str], mid: str) -> dict:
    return {"object": "list", "data": await mp.grants(org, mid, pr)}


# ── discovery (declared before /{mid} so the words are not read as ids) ──────────────────────────
@router.get("/v1/memories/providers")
@guarded
async def providers(request: Request) -> dict:
    """What each provider can do, as this workspace reaches it: a connection can change the answer
    (mem0's own service and a mem0 server differ), and `connected` says whether it can be used yet."""
    org, _, ws, _ = await _who(request)
    return await providers_out(org, ws)


@router.get("/v1/memories/{mid}/schema")
@guarded
async def get_schema(mid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    return await schema_out(org, pr, mid)


@router.put("/v1/memories/{mid}/schema")
@guarded
async def put_schema(mid: str, request: Request) -> dict:
    """A memory's types and the relations between them. Only where something reads it: a provider that
    declares none refuses, because a schema nothing reads would look like it was doing something."""
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "write")
    prov = await mp.provider_of(m)
    applies = prov.capabilities().get("schema") or {"mode": "none"}
    if applies.get("mode", "none") == "none":
        raise mp.MemoryError(422, "memory_unsupported", "This memory's provider keeps no schema: nothing it does would read one.", "schema")
    clean = mp.schema_clean(await _json(request))
    if not applies.get("properties") and any(t.get("properties") for t in clean["types"]):
        raise mp.MemoryError(422, "memory_unsupported", "This memory's provider reads names, not properties.", "types")
    if not applies.get("relations") and clean["relations"]:
        raise mp.MemoryError(422, "memory_unsupported", "This memory's provider reads names, not relations between them.", "relations")
    await mp.GRAPH.upsert("Memory", mid, {"schema": json.dumps(clean), "updated_at": mp._now_ms()}, raise_on_fail=True)
    await prov.apply_schema(mid, clean)
    memory_live.publish(mid, "schema.changed")
    return {"object": "memory.schema", "memory_id": mid, "applies": applies, **clean}


@router.get("/v1/memories/types")
@guarded
async def types(request: Request) -> dict:
    await _who(request)
    return await types_out()


@router.get("/v1/memories/choose")
@guarded
async def choose(request: Request, name: str = "", description: str = "") -> dict:
    """The engine a new memory with this name and description gets, and why (memory_choice.for_memory): the one
    reading of what a memory is for, here and for an agent, so New memory shows it as the name is typed. It reads
    nothing but the words given and which engines are connected for the caller's own workspace and answering now;
    it makes nothing and takes no id. `engine` null: none is running here, and `reason` says how to start one."""
    org, _, ws, _ = await _who(request)
    running = list(await _engines_running(org, ws or "default")) if _engines_running else []
    c = memory_choice.for_memory(running=running, name=name, description=description)
    return {"engine": c.engine, "scope": c.scope, "reason": c.reason}


# ── a memory's cover ─────────────────────────────────────────────────────────────────────────
# The picture a memory's card shows: its schema as the Schema tab draws it, made once by the console and kept here as
# the bytes it sent, so a list of memories loads pictures and never works one out. `cover_sig` is the console's short
# name for the drawing it shows, so it makes another only when the drawing changes.
_COVER_SIG = re.compile(r"[A-Za-z0-9_\-]{1,64}")
_COVER_WORD = {"image/png": "PNG", "image/webp": "WebP"}
_COVER_FILE = {"image/png": "cover.png", "image/webp": "cover.webp"}
_COVER_CACHE = "private, max-age=31536000, immutable"
_TOO_BIG = "A cover is at most 512 KB. Send a smaller picture."


async def _cover_bytes(request: Request) -> bytes:
    """The body, read no further than one chunk past the most a cover may be, and nothing read at all when its length
    says it is more (body_ceiling). Nothing is decoded until this has answered."""
    try:
        return await body_ceiling.read_within(request, mp.COVER_MAX)
    except body_ceiling.TooLarge:
        raise _uhp_error(422, "memory_invalid", _TOO_BIG, "cover") from None


@router.put("/v1/memories/{mid}/cover")
@guarded
async def put_cover(mid: str, request: Request) -> dict:
    """The memory's cover: the body is the picture's bytes, a PNG or a WebP (its type in Content-Type, and its first
    bytes saying the same) of at most 512 KB, and `X-Cover-Sig` the console's name for the drawing it shows."""
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "write")
    kind = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if kind not in mp.COVER_TYPES:
        raise _uhp_error(422, "memory_invalid", "A cover is a PNG or WebP picture: send it with that Content-Type.", "content-type")
    sig = (request.headers.get("x-cover-sig") or "").strip()
    if sig and not _COVER_SIG.fullmatch(sig):
        raise _uhp_error(422, "memory_invalid", "X-Cover-Sig is up to 64 letters, digits, - or _.", "x-cover-sig")
    data = await _cover_bytes(request)
    if not data:
        raise _uhp_error(422, "memory_invalid", "Send the picture's bytes as the body.", "cover")
    if mp.cover_type(data) != kind:
        raise _uhp_error(422, "memory_invalid", f"That isn't a {_COVER_WORD[kind]} picture: its bytes say otherwise.", "cover")
    clean = await asyncio.to_thread(mp.cover_clean, data, kind)
    # the key is the organization and the memory as the store holds it, never anything the request says
    mid, key = str(m["id"]), mp.cover_key(org, str(m["id"]))
    if not mp.COVERS or not await mp.COVERS.put(key, clean):
        raise _uhp_error(503, "memory_unavailable", "The picture couldn't be kept just now. Try again.", "cover")
    at = int(time.time() * 1000)
    try:
        await mp.GRAPH.upsert("Memory", mid, {"cover_at": str(at), "cover_sig": sig, "cover_type": kind}, raise_on_fail=True)
    except Exception:
        await mp.COVERS.delete(key)       # a picture no memory names would never be removed
        raise
    return {"object": "memory.cover", "memory_id": mid, "cover_at": at, "cover_sig": sig or None, "bytes": len(clean)}


@router.get("/v1/memories/{mid}/cover")
@guarded
async def get_cover(mid: str, request: Request):
    """The memory's cover as it was sent. The console names its `cover_at` in the address (`?v=`), so a picture once
    read is never asked for again until a new one is made."""
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")          # the same check as recall: a person's own stays theirs
    kind = str(m.get("cover_type") or "")
    if not m.get("cover_at") or not mp.COVERS or kind not in mp.COVER_TYPES:
        raise _uhp_error(404, "memory_not_found", "This memory has no cover yet.", "cover")
    try:
        data = await mp.COVERS.get(mp.cover_key(org, str(m["id"])))
    except Exception:  # noqa: BLE001 - a store that failed to answer is not a cover that isn't there
        raise _uhp_error(503, "memory_unavailable", "The picture couldn't be read just now. Try again.", "cover")
    if not data or mp.cover_type(data) != kind:
        raise _uhp_error(404, "memory_not_found", "This memory has no cover yet.", "cover")
    # served as the type kept when it was made, under a fixed name, and never as anything that could run
    return Response(content=data, media_type=kind, headers={
        "cache-control": _COVER_CACHE, "x-content-type-options": "nosniff",
        "content-disposition": f'inline; filename="{_COVER_FILE[kind]}"', "content-security-policy": "default-src 'none'"})


# ── the tree ──────────────────────────────────────────────────────────────────────────────────
@router.post("/v1/memories")
@guarded
async def create_memory(request: Request) -> dict:
    org, member, ws, pr = await _who(request)
    b = await _json(request)
    if b.get("restricted") is not None and not isinstance(b["restricted"], bool):
        raise _uhp_error(422, "memory_invalid", "`restricted` is a boolean.", "restricted")
    if "parent_id" in b and b["parent_id"] is not None and not isinstance(b["parent_id"], str):
        raise _uhp_error(422, "memory_invalid", "`parent_id` is a string or null.", "parent_id")
    m = await mp.create(org, member, ws, pr, name=b.get("name"), description=b.get("description"),
                        parent_id=b.get("parent_id"), restricted=bool(b.get("restricted")),
                        provider=b.get("provider"))
    return await mp.out(org, m, pr)


@router.get("/v1/memories")
@guarded
async def list_memories(request: Request, parent: str = "", ancestor: str = "", granted: bool = False, counts: bool = True,
                        q: str = "", sort: str = "") -> dict:
    """`counts=false`: each memory's record count is left unknown (null), and no provider is asked. A list that shows
    no counts (the console's Memories page) loads in one read instead of a call to a provider for every memory.
    `q` keeps the memories whose name or description has it; `sort=recent` puts the one used last first, and
    the never used after, by name. Each memory says its `engine`, `last_used_at` and `used_by`: the agents
    that hold a grant on it, as far as the caller may see them."""
    org, _, _, pr = await _who(request)
    return await memories_out(org, getattr(request.state, "hr_caller", {}) or {}, pr, parent=parent, ancestor=ancestor,
                              granted=granted, counts=counts, q=q, sort=sort)


@router.get("/v1/memories/{mid}")
@guarded
async def get_memory(mid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    return await memory_out(org, getattr(request.state, "hr_caller", {}) or {}, pr, mid)


@router.put("/v1/memories/{mid}")
@guarded
async def put_memory(mid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    b = await _json(request)
    if "restricted" in b and not isinstance(b["restricted"], bool):
        raise _uhp_error(422, "memory_invalid", "`restricted` is a boolean.", "restricted")
    if "parent_id" in b and b["parent_id"] is not None and not isinstance(b["parent_id"], str):
        raise _uhp_error(422, "memory_invalid", "`parent_id` is a string or null.", "parent_id")
    m = await mp.update(org, mid, pr, b)
    return await mp.out(org, m, pr)


@router.delete("/v1/memories/{mid}")
@guarded
async def delete_memory(mid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    return {"id": mid, "object": "memory", "deleted": True, "memories": await mp.delete(org, mid, pr)}


# ── grants ────────────────────────────────────────────────────────────────────────────────────
@router.get("/v1/memories/{mid}/grants")
@guarded
async def list_grants(mid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    return await grants_out(org, pr, mid)


@router.post("/v1/memories/{mid}/grants")
@guarded
async def add_grant(mid: str, request: Request) -> dict:
    org, member, _, pr = await _who(request)
    b = await _json(request)
    if b.get("privileges") is not None and not isinstance(b["privileges"], list):
        raise _uhp_error(422, "memory_invalid", "`privileges` is a list.", "privileges")
    g = await mp.grant(org, mid, pr, b.get("principal"), b.get("privileges") or [], member)
    if _on_grant:
        await _on_grant(org, g["principal"])
    return g


@router.delete("/v1/memories/{mid}/grants/{gid}")
@guarded
async def drop_grant(mid: str, gid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    await mp.revoke(org, mid, pr, gid)
    return {"id": gid, "object": "memory.grant", "deleted": True}


# ── writes ────────────────────────────────────────────────────────────────────────────────────
# One observe call carries at most OBSERVE_TEXT_MAX bytes of text across its episodes, so one write's cost at the engines
# that read it is bounded. A longer call is refused, naming its size and the most, never cut: its episodes go in smaller
# batches. Each text part reaches the engine whole.
OBSERVE_TEXT_MAX = 256 * 1024


@router.post("/v1/memories/{mid}/observe")
@guarded
async def observe(mid: str, request: Request) -> dict:
    org, member, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "write")
    eps = (await _json(request)).get("episodes")
    if not isinstance(eps, list) or not eps or not all(isinstance(e, dict) for e in eps):
        raise _uhp_error(422, "memory_invalid", "`episodes` is a non-empty list, each with content.", "episodes")
    if any(e.get("attributes") is not None and not isinstance(e["attributes"], dict) for e in eps):
        raise _uhp_error(422, "memory_invalid", "Each episode's `attributes` is an object.", "episodes")
    for e in eps:
        t = e.get("time")
        if t is not None and not isinstance(t, dict):
            raise _uhp_error(422, "memory_invalid", "Each episode's `time` is an object.", "episodes")
        v = (t or {}).get("valid_from")
        if v is not None:
            try:
                if not isinstance(v, str):
                    raise ValueError
                datetime.datetime.fromisoformat(v.replace("Z", "+00:00"))
            except ValueError:
                raise _uhp_error(422, "memory_invalid", "Each episode's `time.valid_from` is an ISO 8601 date or time.", "episodes") from None
    parts = [mp.parts_of(e.get("content")) for e in eps]
    # the call's text, counted before any file is looked up or any engine is asked
    sent = sum(len(str(p.get("text") or "").encode()) for ps in parts for p in ps)
    if sent > OBSERVE_TEXT_MAX:
        raise _uhp_error(413, "memory_too_large",
                         f"This observe call holds {sent:,} bytes of text; one call holds at most {OBSERVE_TEXT_MAX:,} "
                         f"({OBSERVE_TEXT_MAX // 1024} KB). Send the episodes in smaller batches.", "episodes")
    prov = await mp.provider_of(m)
    settled = []
    for e, ps in zip(eps, parts):
        v = (e.get("time") or {}).get("valid_from")
        episode = {"content": await mp.settle_files(org, ps, prov),
                   "attributes": dict(e.get("attributes") or {}),
                   **({"time": {"valid_from": v}} if v is not None else {})}
        settled.append(episode)
    eps = settled

    async def write():
        try:
            made = await mp.observe(prov, mid, eps, _writer(request))
        except mp.MemoryError as e:
            await mp.mark(org, mid, e.message)
            raise
        await mp.mark(org, mid)
        body = {"object": "list", "data": await _records_out(org, mid, made.get("records") or [], pr)}
        if made.get("job"):
            # the provider derives after it answers: what it wrote is read from the job once it settles
            return 202, {**body, "job": {"object": "memory.job", **made["job"]}}
        return 200, body
    return _answer_of(*await _once(request, org, member, mid, "observe", write))


@router.get("/v1/memories/{mid}/events")
@guarded
async def events(mid: str, request: Request, after: int | None = None) -> StreamingResponse:
    """What changes in this memory, as it happens: who changed which record, not what it now says. A reader
    reads the record under its own privileges. `Last-Event-ID` or `after` picks up where a reader left off.
    A privilege taken away ends the stream within a minute."""
    org, _, _, pr = await _who(request)
    await mp.need(org, mid, pr, "read")
    head = request.headers.get("last-event-id") or ""
    since = int(head) if head.isdigit() else after

    async def tell():
        checked = time.monotonic()
        yield ": connected\n\n"
        async for ev in memory_live.stream(mid, since):
            if await request.is_disconnected():
                return
            if time.monotonic() - checked > 60:
                checked = time.monotonic()
                try:
                    await mp.need(org, mid, pr, "read")
                except mp.MemoryError:
                    return
            if ev is None:
                yield ": still here\n\n"
                continue
            yield f"id: {ev['id']}\nevent: {ev['type']}\ndata: {json.dumps(ev, separators=(',', ':'))}\n\n"
    return StreamingResponse(tell(), media_type="text/event-stream",
                             headers={"cache-control": "no-cache, no-transform", "x-accel-buffering": "no"})


@router.get("/v1/memories/{mid}/jobs/{job_id}")
@guarded
async def job(mid: str, job_id: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")
    j = await (await mp.provider_of(m)).job(mid, job_id)
    if not j:
        raise _uhp_error(404, "memory_not_found", "No such job on this memory.", "job_id")
    return {"object": "memory.job", "id": j["id"], "status": j["status"], "error": j.get("error") or "",
            "data": await _records_out(org, mid, j.get("records") or [], pr)}


@router.post("/v1/memories/{mid}/records")
@guarded
async def remember(mid: str, request: Request) -> dict:
    org, member, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "write")
    prov, rec_in = await mp.provider_of(m), mp._record_in(await _json(request))
    mp.check_against_schema(m, rec_in)
    await mp.settle_files(org, rec_in["content"], prov)

    async def write():
        try:
            made = await mp.remember(prov, mid, rec_in, _writer(request))
        except mp.MemoryError as e:
            await mp.mark(org, mid, e.message)
            raise
        await mp.mark(org, mid)
        return 200, {**await mp.present(org, mid, made, pr), **{k: made[k] for k in ("closed", "conflicts", "owed") if k in made}}
    return _answer_of(*await _once(request, org, member, mid, "remember", write))


@router.patch("/v1/memories/{mid}/records/{rid}")
@guarded
async def revise(mid: str, rid: str, request: Request) -> dict:
    org, member, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "write")
    b = await _json(request)
    patch = {k: b[k] for k in ("title", "content", "attributes", "references", "time") if k in b}
    if "references" in patch:
        if not isinstance(patch["references"], list):
            raise _uhp_error(422, "memory_invalid", "A record's `references` is a list.", "references")
        if any(not isinstance(ref, dict) for ref in patch["references"]):
            raise _uhp_error(422, "memory_invalid", "A reference names a record_id (and a memory_id when it is elsewhere).", "references")
    try:
        mp.record_shape(patch)
    except mp.MemoryError as e:
        raise _err(e) from None
    if not patch:
        raise _uhp_error(422, "memory_invalid", "A revision changes the title, content, attributes, references or time.")
    if "title" in patch:
        patch["title"] = mp.title_of(patch["title"])
    prov = await mp.provider_of(m)
    if "content" in patch:
        # content may be empty on a record with a title (§4): a fact is often one sentence
        titled = bool(patch.get("title") if "title" in patch else ((await prov.get(mid, rid)) or {}).get("title"))
        patch["content"] = await mp.settle_files(org, mp.parts_of(patch["content"], empty_ok=titled), prov)
    if "references" in patch:
        # A reviser sets the references it can see. One that leads into a memory it may not read was
        # shown to it as unavailable, without where it leads: it can neither restate nor remove it,
        # so it stays as it was.
        cur = await prov.get(mid, rid)
        kept = []
        for ref in (cur or {}).get("references") or []:
            tm = str(ref.get("memory_id") or mid)
            t = await mp._load(org, tm)
            if not t or "read" not in await mp.effective(org, t, pr):
                kept.append(ref)
        stated = mp._record_in({"type": (cur or {}).get("type") or "fact", "title": "x",
                                "references": [r for r in patch["references"] if isinstance(r, dict) and r.get("available") is not False]})["references"]
        patch["references"] = stated + kept
    # `If-Match` is the version the writer read: named, a write that crossed another is refused rather than losing it
    match = (request.headers.get("if-match") or "").strip().strip('"')
    if any(isinstance(r, dict) and r.get("rel") == "contradicts" for r in patch.get("references") or []):
        await mp.owed_room(mid)      # it may owe a change to the other record once revised: refused before, never after
    try:
        made = await mp.revise(prov, mid, rid, patch, _writer(request), expected=int(match) if match.isdigit() else None)
    except memory_live.VersionMoved as e:
        raise mp.MemoryError(412, "memory_version_moved", f"Someone else changed this record: it is at version {e.version} now.", "version")
    w = _writer(request)
    owed = await mp.keep_on_both_ends(prov, mid, made, {"kind": "provider", "id": prov.id, "on_behalf_of": f"{w['kind']}:{w['id']}"})
    return {**await mp.present(org, mid, made, pr), **({"owed": owed} if owed else {})}


@router.delete("/v1/memories/{mid}/records/{rid}")
@guarded
async def forget(mid: str, rid: str, request: Request) -> dict:
    org, member, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "write")
    return await mp.present(org, mid, await mp.forget(await mp.provider_of(m), mid, rid, _writer(request)), pr)


@router.post("/v1/memories/{mid}/erase")
@guarded
async def erase(mid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "delete")
    ids = (await _json(request)).get("record_ids")
    if not isinstance(ids, list) or not ids:
        raise _uhp_error(422, "memory_invalid", "`record_ids` names what to erase.", "record_ids")
    prov = await mp.provider_of(m)
    await mp.pay_owed(prov, mid)
    res = await prov.erase(mid, [str(i) for i in ids])
    return {"object": "memory.erasure", "erased": res.get("erased") or [], "unreachable": res.get("unreachable") or []}


# ── reads ─────────────────────────────────────────────────────────────────────────────────────
@router.post("/v1/memories/{mid}/recall")
@guarded
async def recall(mid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")
    b = await _json(request)
    if b.get("filters") is not None and not isinstance(b["filters"], dict):
        raise _uhp_error(422, "memory_invalid", "`filters` is an object.", "filters")
    if not (b.get("query") or b.get("text") or b.get("filters")):
        raise _uhp_error(422, "memory_invalid", "Give a query, text or filters.")
    types = b.get("types")
    if types is not None and (not isinstance(types, list) or not all(isinstance(t, str) for t in types)):
        raise _uhp_error(422, "memory_invalid", "`types` is a list of record types.", "types")
    limit = b.get("limit")
    if limit is not None and (not isinstance(limit, int) or isinstance(limit, bool)):
        raise _uhp_error(422, "memory_invalid", "`limit` is a whole number: the most results to return.", "limit")
    offset = b.get("offset")
    if offset is not None and (not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
        raise _uhp_error(422, "memory_invalid", "`offset` is a whole number, 0 or more: a previous answer's next_offset.",
                         "offset")
    req = {k: b.get(k) for k in ("query", "text", "filters", "types", "as_of", "include")}
    # a page: the caller's limit up to mp.RECALL_PAGE_MAX, a larger one answered with that many and said in `degraded`
    # (limit:capped_at_100); from `offset`, with `next_offset` in the answer when more follow
    req["limit"] = max(1, int(b.get("limit") or 8))
    req["offset"] = int(offset or 0)
    depth = b.get("depth")
    if depth is not None and (not isinstance(depth, int) or isinstance(depth, bool) or depth < 0):
        raise _uhp_error(422, "memory_invalid", "`depth` is a whole number of levels below this memory; 0 is this memory alone.", "depth")
    # A question is asked of the whole subtree the caller may read: that is how a caller finds where
    # to start. What it reads back names the memory each answer is in.
    reach, cut = await mp.reach_below(org, m, pr, depth)
    res = await mp.recall(org, reach, req)
    if cut:
        res["degraded"].append(f"subtree:capped_at_{mp.RECALL_MAX_MEMORIES}_memories")
    return await _answer(org, m, pr, res, {str(x["id"]): x for x in reach})


@router.get("/v1/memories/{mid}/prime")
@guarded
async def prime(mid: str, request: Request, budget: int = 4000, depth: int = 0) -> dict:
    """The memory's standing records, its instructions and preferences, newest first within a budget
    of tokens: the memory alone unless `depth` widens it, as it widens a recall."""
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")
    if budget < 1 or depth < 0:
        raise _uhp_error(422, "memory_invalid", "`budget` is a number of tokens, at least 1; `depth` is 0 or more levels below.",
                         "budget" if budget < 1 else "depth")
    reach, _ = await mp.reach_below(org, m, pr, depth)
    got = await mp.prime(org, reach, budget)
    seen: dict = {}
    recs = [await mp.present(org, str(r["memory_id"]), r, pr, seen) for r in got["records"]]
    return {"object": "memory.prime", "records": recs, "tokens": got["tokens"], "truncated": got["truncated"],
            **({"partial": got["partial"]} if got.get("partial") else {})}


@router.post("/v1/memories/{mid}/graph")
@guarded
async def graph(mid: str, request: Request) -> dict:
    """The records of a memory as one graph: nodes are records (entities among them, where the
    provider keeps any), edges are their references."""
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")
    b = await _json(request)
    hops = b.get("hops", 1)
    if not isinstance(hops, int) or isinstance(hops, bool) or not 0 <= hops <= 3:
        raise _uhp_error(422, "memory_invalid", "`hops` is 0 to 3: how many references away from the start.", "hops")
    limit = b.get("limit")
    if limit is not None and (not isinstance(limit, int) or isinstance(limit, bool)):
        raise _uhp_error(422, "memory_invalid", "`limit` is a whole number: the most nodes to return.", "limit")
    types = b.get("types")
    if types is not None and (not isinstance(types, list) or not all(isinstance(t, str) for t in types)):
        raise _uhp_error(422, "memory_invalid", "`types` is a list of record types.", "types")
    return {"object": "memory.graph", **await mp.graph(org, m, pr, around=str(b.get("around") or ""), hops=hops,
                                                       types=types or None, limit=b.get("limit") or 200)}


def _unread_said(unread: dict) -> str:
    n, named = unread["count"], len(unread["record_ids"])
    said = "One record couldn't be read." if n == 1 else f"{n} records couldn't be read."
    return said + ("" if not named else " It can be erased by its id." if n == 1 else " They can be erased by their ids."
                   if named == n else f" {named} of them can be erased by id.")


@router.get("/v1/memories/{mid}/records")
@guarded
async def list_records(mid: str, request: Request, type: str = "", as_of: str = "", include: str = "active",
                       limit: int = 50, cursor: str = "") -> dict:
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")
    res = await (await mp.provider_of(m)).list(mid, {"types": [type] if type else None, "as_of": as_of or None,
                                             "include": include, "limit": max(1, min(limit, 200)), "cursor": cursor})
    return {"object": "list", "data": await _records_out(org, mid, [r for r in res.get("records") or [] if not mp.is_probe(r)], pr),
            "next": res.get("next"), **await mp.neighbours(org, m, pr),
            **({"degraded": res["degraded"]} if res.get("degraded") else {}),
            **({"unread": {**res["unread"], "message": _unread_said(res["unread"])}} if res.get("unread") else {})}


@router.get("/v1/memories/{mid}/records/{rid}")
@guarded
async def get_record(mid: str, rid: str, request: Request, as_of: str = "") -> dict:
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")
    rec = await (await mp.provider_of(m)).get(mid, rid, as_of or None)
    if not rec:
        raise _uhp_error(404, "memory_record_not_found", "No such record in this memory.", "record_id")
    return await mp.present(org, mid, rec, pr)


@router.get("/v1/memories/{mid}/records/{rid}/content/{index}")
@guarded
async def record_file(mid: str, rid: str, index: int, request: Request, as_of: str = ""):
    """The bytes of one file part of a record. The record carries the reference; this is where
    the bytes are read, by whoever may read the record."""
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")
    rec = await (await mp.provider_of(m)).get(mid, rid, as_of or None)
    parts = (await mp.present(org, mid, rec, pr))["content"] if rec else []
    if not rec or index < 0 or index >= len(parts) or parts[index].get("type") != "file":
        raise _uhp_error(404, "memory_record_not_found", "No such file part in this record.", "index")
    f = parts[index]["file"]
    data = await _file_bytes(org, str(f["id"])) if _file_bytes else None
    if data is None:
        raise _uhp_error(404, "memory_record_not_found", "The file this part names is no longer kept.", "index")
    return Response(content=data, media_type=f.get("media_type") or "application/octet-stream",
                    headers={"content-disposition": f'attachment; filename="{str(f.get("name") or "file").replace(chr(34), "")}"',
                             "x-content-type-options": "nosniff"})


@router.get("/v1/memories/{mid}/records/{rid}/history")
@guarded
async def history(mid: str, rid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")
    return {"object": "list", "data": await _records_out(org, mid, await (await mp.provider_of(m)).history(mid, rid), pr)}


# ── queries ───────────────────────────────────────────────────────────────────────────────────
@router.get("/v1/memories/{mid}/queries")
@guarded
async def list_queries(mid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")
    return {"object": "list", "data": await (await mp.provider_of(m)).queries(mid)}


@router.put("/v1/memories/{mid}/queries/{name}")
@guarded
async def define_query(mid: str, name: str, request: Request) -> dict:
    org, member, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "write")
    b = await _json(request)
    if not name.replace("_", "").isalnum() or not b.get("body") or b.get("requires", "read") not in ("read", "write"):
        raise _uhp_error(422, "memory_invalid", "A named query has a name of letters, digits and underscores, a body, and requires read or write.")
    q = {"name": name, "description": str(b.get("description") or ""), "params": b.get("params") or {"type": "object"},
         "requires": b.get("requires", "read"), "language": str(b.get("language") or ""), "body": str(b["body"]),
         "defined_by": _writer(request)}
    return await (await mp.provider_of(m)).define_query(mid, q)


@router.post("/v1/memories/{mid}/queries/{name}")
@guarded
async def run_query(mid: str, name: str, request: Request) -> dict:
    org, member, _, pr = await _who(request)
    m, privs = await mp.need(org, mid, pr, "read")
    prov = await mp.provider_of(m)
    q = next((x for x in await prov.queries(mid) if x["name"] == name), None)
    if not q:
        raise _uhp_error(404, "memory_not_found", "No such query on this memory.", "name")
    if q.get("requires", "read") not in privs:
        raise _uhp_error(403, "memory_forbidden", f"This query needs `{q['requires']}` on the memory.")
    return await _answer(org, m, pr, await mp.run_query(prov, mid, q, (await _json(request)).get("params") or {}, _writer(request)))


@router.post("/v1/memories/{mid}/query")
@guarded
async def free_query(mid: str, request: Request) -> dict:
    org, member, _, pr = await _who(request)
    m, privs = await mp.need(org, mid, pr, "read")
    b = await _json(request)
    if b.get("write") is not None and not isinstance(b["write"], bool):
        raise _uhp_error(422, "memory_invalid", "`write` is a boolean.", "write")
    prov = await mp.provider_of(m)
    free = (prov.capabilities().get("queries") or {}).get("free") or {}
    if not free:
        raise _uhp_error(422, "memory_unsupported", "This memory's provider does not run a query written by the caller.")
    write = bool(b.get("write"))
    if write and "write" not in privs:
        raise _uhp_error(403, "memory_forbidden", "A query that writes needs `write` on the memory.")
    if not b.get("statement"):
        raise _uhp_error(422, "memory_invalid", "Give the statement to run.", "statement")
    res = await mp.free_query(prov, mid, str(b.get("language") or ""), str(b["statement"]), b.get("params") or {}, write, _writer(request))
    if "results" not in res:           # the provider's own rows, as they are
        return {"object": "memory.query", "rows": res.get("rows") or [], "degraded": res.get("degraded") or []}
    return await _answer(org, m, pr, res)


# ── type operations ───────────────────────────────────────────────────────────────────────────
@router.post("/v1/memories/{mid}/records/{rid}/operations/{name}")
@guarded
async def operate(mid: str, rid: str, name: str, request: Request) -> dict:
    org, member, _, pr = await _who(request)
    m, privs = await mp.need(org, mid, pr, "read")
    prov = await mp.provider_of(m)
    needs = await prov.operation_requires(mid, rid, name)
    if needs not in privs:
        raise _uhp_error(403, "memory_forbidden", f"This operation needs `{needs}` on the memory.")
    return {"object": "memory.operation", "name": name,
            "result": await mp.operate(prov, mid, rid, name, await _json(request), _writer(request), needs)}


# ── snapshots: a name for an instant ──────────────────────────────────────────────────────────
@router.post("/v1/memories/{mid}/snapshots")
@guarded
async def snapshot(mid: str, request: Request) -> dict:
    org, member, _, pr = await _who(request)
    await mp.need(org, mid, pr, "write")
    b = await _json(request)
    name = str(b.get("name") or "").strip()
    if not name:
        raise _uhp_error(422, "memory_invalid", "Give the snapshot a name.", "name")
    sid = "hsnp_" + uuid.uuid4().hex
    at = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + f".{int((time.time() % 1) * 1000):03d}Z"
    props = {"org": org, "memory_id": mid, "name": name, "message": str(b.get("message") or ""), "at": at, "by": member}
    await mp.GRAPH.upsert("MemorySnapshot", sid, props, raise_on_fail=True)
    return {"id": sid, "object": "memory.snapshot", **{k: props[k] for k in ("memory_id", "name", "message", "at")}}


@router.get("/v1/memories/{mid}/snapshots")
@guarded
async def snapshots(mid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    await mp.need(org, mid, pr, "read")
    rows = await mp.GRAPH.find("MemorySnapshot", {"org": org, "memory_id": mid})
    return {"object": "list", "data": sorted(
        [{"id": r["id"], "object": "memory.snapshot", "memory_id": mid, "name": r.get("name"),
          "message": r.get("message") or "", "at": r.get("at")} for r in rows], key=lambda x: x["at"], reverse=True)}


# ── consolidation runs ────────────────────────────────────────────────────────────────────────
@router.post("/v1/memories/{mid}/consolidations")
@guarded
async def consolidate(mid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "write")
    # no body asks for a run with the memory's own budget; a body is an object whose budget is an object or null
    raw = await _body(request)
    b = await _json(request) if raw.strip() else {}
    if b.get("budget") is not None and not isinstance(b["budget"], dict):
        raise _uhp_error(422, "memory_invalid", "`budget` is an object.", "budget")
    return await (await mp.provider_of(m)).consolidate(mid, b.get("budget"), "request")


@router.get("/v1/memories/{mid}/consolidations")
@guarded
async def consolidations(mid: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")
    return {"object": "list", "data": await (await mp.provider_of(m)).consolidations(mid)}


@router.get("/v1/memories/{mid}/consolidations/{run}")
@guarded
async def consolidation(mid: str, run: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")
    r = await (await mp.provider_of(m)).consolidation(mid, run)
    if not r:
        raise _uhp_error(404, "memory_not_found", "No such consolidation run.", "run")
    return r


@router.get("/v1/memories/{mid}/consolidations/{run}/changes")
@guarded
async def consolidation_changes(mid: str, run: str, request: Request) -> dict:
    org, _, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "read")
    seen: dict = {}
    return {"object": "list", "data": [{"change": c["change"], "record": await mp.present(org, mid, c["record"], pr, seen)}
                                       for c in await (await mp.provider_of(m)).consolidation_changes(mid, run)]}


@router.post("/v1/memories/{mid}/consolidations/{run}/revert")
@guarded
async def revert(mid: str, run: str, request: Request) -> dict:
    org, member, _, pr = await _who(request)
    m, _ = await mp.need(org, mid, pr, "delete")
    return await (await mp.provider_of(m)).revert_consolidation(mid, run, _writer(request))
