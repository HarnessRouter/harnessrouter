"""Durable transactional control state for the harness gateway (HR-INF-010/011/012/013).

Hot control state (idempotency reservations, per-session execution leases with
fencing tokens, and monotonic response/cancellation state) lives here in a
dedicated Cosmos NoSQL container (self-hosted: one SQLite file, control_sqlite.py), NOT on
the graph, and NOT in per-process dicts that don't survive a replica or coordinate across replicas.

Why Cosmos NoSQL: point reads, atomic create (409 on duplicate id → race-safe
reservation), ETag optimistic concurrency (if_match CAS), per-item TTL, and a
partition key so one org can't be a global hot spot. Auth is AAD via the
gateway's managed identity (no key on the hot path).

Design contract:
- Every item has `pk` (partition key) = f"org::{org}" so all of an org's control
  state co-locates and no cross-org scan is ever needed.
- Idempotency: id=f"idem::{org}::{sha}". reserve() does create_item; a 409 means
  another request already reserved it — the caller reads the winner and replays.
- Lease: id=f"lease::{org}::{sid}". Each turn that takes the session gets a `fence` no
  hold before it had, higher than the last; the turn carries it, and what it does late is
  refused once the lease has another (a newer turn took the session).
- Response control: id=f"resp::{org}::{rid}". `terminal` is a one-way latch — once
  a terminal status (cancelled/completed/failed/incomplete) is set, no later write
  may move it back to a live status. This makes cancellation monotonic.

FAIL-CLOSED where correctness demands it (idempotency reserve, taking a session's lease),
best-effort where it only optimizes — each call site decides. When no store is configured
enabled() is False, and no turn runs in a session: nothing could say whether one already does.
"""
from __future__ import annotations

import asyncio
import os
import time

_ENDPOINT = os.environ.get("COSMOS_ENDPOINT", "").strip()
_DB = os.environ.get("HR_CONTROL_DB", "agentstudio")
_CONTAINER = os.environ.get("HR_CONTROL_CONTAINER", "hr_control")
# Optional master key (fallback); AAD via managed identity is preferred.
_KEY = os.environ.get("COSMOS_KEY", "").strip()

_client = None          # CosmosClient (aio)
_cont = None            # ContainerProxy


def _local_mode() -> bool:
    """Self-hosted: no hosted document store configured, so use the SQLite container.
    Mirrors how backing.py chooses its storage, so one env var story covers both."""
    if _ENDPOINT:
        return False
    return (os.environ.get("HR_BACKING", "").strip().lower() or "local") == "local"


def _exceptions():
    """The error namespace matching the ACTIVE container.

    Both namespaces expose the same class names, so every `except cex.CosmosX` below is
    correct under either backing and none of the control-store logic needs a conditional."""
    if _local_mode():
        import control_sqlite
        return control_sqlite
    from azure.cosmos import exceptions as cex
    return cex


def sqlite_path() -> str:
    """The self-hosted control store's file, beside the rest of the local data. Harness Tag keeps its own
    tables in the same file (harness_tag/store.py)."""
    return os.path.join(os.environ.get("HR_DATA_DIR", ".hr-data"), "control.db")


def enabled() -> bool:
    """True when a control plane is available. Self-hosted always has one (SQLite), so
    idempotency and leases work there instead of failing closed with a 503."""
    return bool(_ENDPOINT) or _local_mode()


def _pk(org: str) -> str:
    return f"org::{org}"


async def _retryable(coro_factory, attempts: int = 3):
    """Run a Cosmos coroutine with a tiny backoff on TRANSIENT errors (429/503/408/
    network) so a momentary hiccup doesn't turn a keyed request into a hard 503.
    Non-transient errors (409/404/412) propagate immediately — the caller handles
    them as control-flow. coro_factory must return a FRESH awaitable each call."""
    import asyncio as _a
    cex = _exceptions()
    last = None
    for i in range(attempts):
        try:
            return await coro_factory()
        except cex.CosmosHttpResponseError as e:
            if getattr(e, "status_code", None) not in (408, 429, 449, 503):
                raise
            last = e
        except Exception as e:  # azure.core ServiceRequestError/ServiceResponseError (network)
            name = type(e).__name__
            if "ServiceRequest" not in name and "ServiceResponse" not in name:
                raise
            last = e
        await _a.sleep(0.2 * (i + 1))
    raise last  # exhausted transient retries — caller fails closed


async def _container():
    """Lazily build the async Cosmos container proxy. Raises on misconfig so
    fail-closed call sites surface a retryable error instead of running open."""
    global _client, _cont
    if _cont is not None:
        return _cont
    if _local_mode():
        # Self-hosted: one SQLite file beside the rest of the local data.
        import control_sqlite
        _cont = control_sqlite.SqliteContainer(sqlite_path())
        return _cont
    if not _ENDPOINT:
        raise RuntimeError("control store not configured (COSMOS_ENDPOINT unset)")
    from azure.cosmos.aio import CosmosClient
    if _KEY:
        _client = CosmosClient(_ENDPOINT, credential=_KEY)
    else:
        # Managed identity — same UAMI the gateway uses for the session pool.
        from azure.identity.aio import DefaultAzureCredential
        cred = DefaultAzureCredential(
            managed_identity_client_id=os.environ.get("AZURE_CLIENT_ID") or None)
        _client = CosmosClient(_ENDPOINT, credential=cred)
    db = _client.get_database_client(_DB)
    _cont = db.get_container_client(_CONTAINER)
    return _cont


# ── idempotency ───────────────────────────────────────────────────────────────
async def idem_reserve(org: str, sha: str, resp_id: str, req_hash: str,
                       ttl_s: int) -> dict | None:
    """Atomically reserve (org, sha) for resp_id. Returns None if WE won the race
    (caller proceeds to execute). Returns the EXISTING record if someone else
    already reserved it (caller replays that resp_id). Raises on store failure so
    the caller can fail closed with a retryable 503."""
    cont = await _container()
    item = {"id": f"idem::{org}::{sha}", "pk": _pk(org), "kind": "idem",
            "resp_id": resp_id, "req_hash": req_hash, "state": "reserved",
            "ts": time.time(), "ttl": int(ttl_s)}
    cex = _exceptions()
    for _ in range(5):
        try:
            await _retryable(lambda: cont.create_item(item))
            return None                      # we won
        except cex.CosmosResourceExistsError:
            try:
                held = await _retryable(lambda: cont.read_item(item["id"], partition_key=_pk(org)))
            except cex.CosmosResourceNotFoundError:
                # There at create time and gone now: given back, or expired. Nobody holds it, this
                # caller included, so it is created again: going on without it would let the next
                # request with the key run too. Any OTHER error (network/transient) must PROPAGATE
                # so the caller fails closed.
                continue
            # our own, when the create landed and only its answer was lost
            return None if str(held.get("resp_id") or "") == resp_id else held
    raise RuntimeError("the key was taken and given back at every try")


async def idem_get(org: str, sha: str) -> dict | None:
    cont = await _container()
    cex = _exceptions()
    try:
        return await _retryable(lambda: cont.read_item(f"idem::{org}::{sha}", partition_key=_pk(org)))
    except cex.CosmosResourceNotFoundError:
        return None


async def idem_release(org: str, sha: str, resp_id: str) -> None:
    """Best-effort release of a reservation whose request failed BEFORE it
    persisted any response record — otherwise a retry would replay a resp_id that
    never produced a result (a 'poisoned' key). Only deletes the item if it still
    points at OUR resp_id (never clobber a reservation that a retry already reused)."""
    cex = _exceptions()
    try:
        cont = await _container()
        cur = await cont.read_item(f"idem::{org}::{sha}", partition_key=_pk(org))
        if str(cur.get("resp_id") or "") == resp_id:
            # only what was read: a key given back and reserved again in between is the other request's
            await cont.delete_item(f"idem::{org}::{sha}", partition_key=_pk(org),
                                   etag=cur["_etag"], match_condition=_IF_MATCH)
    except (cex.CosmosResourceNotFoundError, cex.CosmosAccessConditionFailedError):
        return
    except Exception:  # noqa: BLE001
        return


# ── per-session execution lease (fencing) ──────────────────────────────────────
# One document a session. While a turn has it: `owner` (the response), `fence` (which hold of the session this is),
# `ts` (its last heartbeat), `expires` (0 once it was given back) and `work` (what it last sent to the runner, so that
# whoever finds the hold lapsed can ask the runner about it: _runner_is_free in app.py).
def _lease_id(org: str, sid: str) -> str:
    return f"lease::{org}::{sid}"


async def lease_read(org: str, sid: str) -> dict | None:
    """The session's lease as it stands, None when it has none. Raises when the store can't say."""
    cont = await _container()
    try:
        return await _retryable(lambda: cont.read_item(_lease_id(org, sid), partition_key=_pk(org)))
    except _exceptions().CosmosResourceNotFoundError:
        return None


async def lease_admit(org: str, sid: str, owner: str, ttl_s: int, *, fresh_s: float = 75.0, free=None,
                      work: dict | None = None, asked: dict | None = None, keep_s: int = 3600) -> dict:
    """Take the session for `owner`, or say who has it: {fence, rejected, holder, asked}. A refusal names that
    holder's runner work and whether it still has a fresh hold, so a Stop can be followed through at admission.

    `asked` names the request the session is taken for ({key, hash} of its idempotency key), in the same write: whoever
    is refused is told it, and so knows its own request sent twice from another one. `keep_s` is how long the document
    outlives its last write: as long as the work it names may go on, since that is asked about after the lease lapsed.

    A lease whose holder still renews it is that holder's: rejected, and the document is left as it is. One that lapsed,
    was given back or is not there says nothing about the runner, so `free` is asked with the document that was read:
    False is a turn that still runs (rejected, untouched), and whatever it raises goes to the caller, untouched too. The
    lease is then taken only over that very document: a holder that renewed meanwhile, or another that took it, makes
    the answer worthless, and everything is asked again.

    The fence is never used twice, not even after the document expired: it is the time in milliseconds, or one more than
    the last one. Raises when the store can't say; fence 0 when others kept changing the document."""
    cont, cex, doc_id = await _container(), _exceptions(), _lease_id(org, sid)
    for _ in range(5):
        cur = await lease_read(org, sid)
        held = cur or {}
        now = time.time()
        said = {"fence": 0, "rejected": True, "holder": str(held.get("owner") or ""),
                "asked": held.get("asked") or {}}
        if float(held.get("expires") or 0) > now and now - float(held.get("ts") or 0) < fresh_s:
            return {**said, "fresh": True, "work": held.get("work") or {}}
        if free is not None and not await free(cur):
            return {**said, "fresh": False, "work": held.get("work") or {}}
        now = time.time()
        fence = max(int(now * 1000), int(held.get("fence") or 0) + 1)
        doc = {"id": doc_id, "pk": _pk(org), "kind": "lease", "fence": fence, "owner": owner, "ts": now, "expires": now + ttl_s,
               "ttl": max(int(ttl_s) * 4, int(keep_s)), "work": work or {}, "asked": asked or {}}
        try:
            if cur is None:
                await cont.create_item(doc)
            else:
                await cont.replace_item(doc_id, doc, etag=cur["_etag"], match_condition=_IF_MATCH)
        except (cex.CosmosAccessConditionFailedError, cex.CosmosResourceExistsError, cex.CosmosResourceNotFoundError):
            continue                         # renewed, taken or gone since it was read
        except asyncio.CancelledError:
            await asyncio.shield(lease_release(org, sid, owner, fence))      # it may have landed
            raise
        except Exception:
            # landed with its answer lost, or not at all: the document says which
            after = await lease_read(org, sid) or {}
            if int(after.get("fence") or 0) != fence or after.get("owner") != owner:
                raise
        # A lapsed holder, unlike one that gave its lease back, can still have a save in flight.
        return {"fence": fence, "rejected": False, "holder": said["holder"], "asked": {},
                "took_over": bool(held.get("expires"))}
    return {"fence": 0, "rejected": False, "holder": "", "asked": {}}


async def lease_renew(org: str, sid: str, owner: str, fence: int, ttl_s: int, work: dict | None = None) -> dict:
    """Heartbeat, and `work` recorded with it: {held, owner}. `held` is True once this hold is renewed, False when the
    session is certainly not this hold's any more (`owner` then has it, "" for nobody), and None when the store can't
    say, which is neither. A lease that was given back stays given back."""
    unsure = {"held": None, "owner": ""}
    cex = _exceptions()
    try:
        cont = await _container()
        for _ in range(3):
            cur = await lease_read(org, sid) or {}
            if int(cur.get("fence") or 0) != fence or str(cur.get("owner") or "") != owner or not cur.get("expires"):
                return {"held": False, "owner": str(cur.get("owner") or "")}
            now = time.time()
            cur.update(expires=now + ttl_s, ts=now, work=work or {})
            try:
                await cont.replace_item(cur["id"], cur, etag=cur["_etag"], match_condition=_IF_MATCH)
                return {"held": True, "owner": owner}
            except (cex.CosmosAccessConditionFailedError, cex.CosmosResourceNotFoundError):
                continue
    except Exception:  # noqa: BLE001
        return unsure
    return unsure


async def lease_release(org: str, sid: str, owner: str, fence: int, work: dict | None = None) -> None:
    """Turn end: give the session back (expire it now) if we still hold `fence`, so a follow-up turn is admitted
    without waiting out the TTL. `work` stays on it when the runner never said that work was over: the next request
    asks. Best-effort; never blocks turn completion."""
    if fence <= 0:
        return
    cex = _exceptions()
    try:
        cont = await _container()
        for _ in range(5):
            cur = await lease_read(org, sid) or {}
            if int(cur.get("fence") or 0) != fence or str(cur.get("owner") or "") != owner:
                return
            cur.update(expires=0, ts=time.time(), work=work or {})
            try:
                await cont.replace_item(cur["id"], cur, etag=cur["_etag"], match_condition=_IF_MATCH)
                return
            except cex.CosmosAccessConditionFailedError:
                continue                     # our own last renewal landed in between, or a newer holder: read again
    except Exception:  # noqa: BLE001
        return


async def lease_still_held(org: str, sid: str, fence: int) -> bool:
    """False only when the session is certainly another hold's by now. Unread is held: what asks (a turn's end, its
    checkpoint, its meter) then lands on the session's record only while that still carries the turn's mark. What
    can't be taken back afterwards asks lease_renew, which tells the two apart."""
    if fence <= 0:
        return True
    try:
        return int((await lease_read(org, sid) or {}).get("fence") or 0) == fence
    except Exception:  # noqa: BLE001
        return True


# ── response control (monotonic cancellation) ──────────────────────────────────
_TERMINAL = {"cancelled", "completed", "failed", "incomplete"}


async def resp_put_running(org: str, rid: str, sid: str, runner_turn_id: str,
                           ttl_s: int) -> None:
    """Upsert a response-control record as live. NEVER downgrades a terminal record
    back to running (monotonic latch) — a cancel that already landed wins."""
    cont = await _container()
    cex = _exceptions()
    doc_id = f"resp::{org}::{rid}"
    try:
        cur = await cont.read_item(doc_id, partition_key=_pk(org))
        if str(cur.get("status")) in _TERMINAL:
            return                       # already terminal — do not revive
        cur.update(status="running", sid=sid, runner_turn_id=runner_turn_id, ts=time.time())
        try:
            await cont.replace_item(doc_id, cur, etag=cur["_etag"], match_condition=_IF_MATCH)
        except cex.CosmosAccessConditionFailedError:
            pass                         # a terminal write raced in — leave it terminal
    except cex.CosmosResourceNotFoundError:
        try:
            await cont.create_item({"id": doc_id, "pk": _pk(org), "kind": "resp",
                                    "status": "running", "sid": sid,
                                    "runner_turn_id": runner_turn_id,
                                    "ts": time.time(), "ttl": int(ttl_s)})
        except cex.CosmosResourceExistsError:
            pass


async def resp_set_cursor(org: str, rid: str, cursor: int) -> None:
    """Persist the turn's harvest cursor — how many of THIS turn's events (sandbox per-turn index)
    have been durably flushed to the trace. This is the resume point if the owning replica dies and
    another adopts the turn: it polls the sandbox with since=cursor, so no already-flushed event is
    re-written or re-emitted. Monotonic (never moves backward); best-effort; never revives a terminal
    record. Cheap single-field patch on the existing resp:: control doc."""
    cont = await _container()
    cex = _exceptions()
    doc_id = f"resp::{org}::{rid}"
    try:
        curr = await cont.read_item(doc_id, partition_key=_pk(org))
    except cex.CosmosResourceNotFoundError:
        return                               # turn not registered yet — nothing to update
    if str(curr.get("status")) in _TERMINAL:
        return                               # already settled — cursor is moot
    if int(cursor) <= int(curr.get("harvest_cursor", 0) or 0):
        return                               # monotonic: never move the resume point backward
    curr["harvest_cursor"] = int(cursor)
    curr["ts"] = time.time()
    try:
        await cont.replace_item(doc_id, curr, etag=curr["_etag"], match_condition=_IF_MATCH)
    except cex.CosmosAccessConditionFailedError:
        pass                                 # a concurrent write won — fine, cursor is advisory


async def resp_get_cursor(org: str, rid: str) -> int:
    """The durable harvest cursor for a turn (0 if none / unreadable). See resp_set_cursor."""
    cont = await _container()
    cex = _exceptions()
    try:
        curr = await cont.read_item(f"resp::{org}::{rid}", partition_key=_pk(org))
        return int(curr.get("harvest_cursor", 0) or 0)
    except cex.CosmosResourceNotFoundError:
        return 0
    except Exception:  # noqa: BLE001
        return 0


async def resp_set_pending_input(org: str, rid: str, request_id: str, ttl_s: int) -> None:
    """The turn ended on a question (UHP Tasks §3.2, #476): record it as pending on the
    response's control record, so that an answer is claimed once across replicas
    (resp_claim_input). The record's life is extended to the answer's: a question stands for
    days, longer than a turn. Best-effort; the response record itself says the question is
    pending, and this is what makes two answers race safely."""
    cont = await _container()
    cex = _exceptions()
    doc_id = f"resp::{org}::{rid}"
    pend = {"id": request_id, "state": "pending"}
    for _ in range(5):
        try:
            cur = await cont.read_item(doc_id, partition_key=_pk(org))
            cur.update(pending_input=pend, ts=time.time(), ttl=int(ttl_s))
            try:
                await cont.replace_item(doc_id, cur, etag=cur["_etag"], match_condition=_IF_MATCH)
                return
            except cex.CosmosAccessConditionFailedError:
                continue
        except cex.CosmosResourceNotFoundError:
            try:
                await cont.create_item({"id": doc_id, "pk": _pk(org), "kind": "resp", "status": "incomplete",
                                        "sid": "", "runner_turn_id": "", "ts": time.time(),
                                        "ttl": int(ttl_s), "pending_input": pend})
                return
            except cex.CosmosResourceExistsError:
                continue


async def resp_claim_input(org: str, rid: str, request_id: str, state: str, ttl_s: int) -> bool:
    """Move a response's pending input request to `state` (answered, voided, expired), once:
    a compare-and-swap on the control record, so two replicas holding the same answer produce one
    turn and one 409, not two turns. True when this call made the move; False when the request was
    already moved (by an earlier answer, a later turn, or an expiry) — the caller refuses with
    `input_not_pending`. A record never written (a store swept it, or the question predates the
    store) is created in the claimed state, since the response record is what said the question
    was pending and the first claim to write here is the one that wins."""
    cont = await _container()
    cex = _exceptions()
    doc_id = f"resp::{org}::{rid}"
    for _ in range(5):
        try:
            cur = await cont.read_item(doc_id, partition_key=_pk(org))
        except cex.CosmosResourceNotFoundError:
            try:
                await cont.create_item({"id": doc_id, "pk": _pk(org), "kind": "resp", "status": "incomplete",
                                        "sid": "", "runner_turn_id": "", "ts": time.time(), "ttl": int(ttl_s),
                                        "pending_input": {"id": request_id, "state": state}})
                return True
            except cex.CosmosResourceExistsError:
                continue
        pend = cur.get("pending_input") or {}
        if state != "pending" and pend.get("id") == request_id and pend.get("state") != "pending":
            return False                     # already answered, voided or expired
        # (a move back to `pending` is the gateway undoing a claim whose turn never ran)
        cur.update(pending_input={"id": request_id, "state": state}, ts=time.time())
        try:
            await cont.replace_item(doc_id, cur, etag=cur["_etag"], match_condition=_IF_MATCH)
            return True
        except cex.CosmosAccessConditionFailedError:
            continue                         # another claim raced in: read it and decide again
    return False


async def resp_claim_resume(org: str, rid: str, ttl_s: int, *, release: bool = False) -> bool:
    """Claim the resume of an interrupted response (UHP Tasks §3.3, #673), once across replicas: a
    compare-and-swap on its control record, so two resumes of the same response start one turn and
    one `409 resume_not_pending`. True when this call made the claim, False when it was already made.
    With `release`, undo it (the gateway's claim whose turn never ran), True when there was one to
    undo. A record never written is created in the claimed state: the response record said the
    turn was interrupted, and the first claim to write here wins."""
    cont = await _container()
    cex = _exceptions()
    doc_id = f"resp::{org}::{rid}"
    for _ in range(5):
        try:
            cur = await cont.read_item(doc_id, partition_key=_pk(org))
        except cex.CosmosResourceNotFoundError:
            if release:
                return False
            try:
                await cont.create_item({"id": doc_id, "pk": _pk(org), "kind": "resp", "status": "failed",
                                        "sid": "", "runner_turn_id": "", "ts": time.time(), "ttl": int(ttl_s),
                                        "resume": "claimed"})
                return True
            except cex.CosmosResourceExistsError:
                continue
        held = cur.get("resume") == "claimed"
        if release != held:
            return False                     # claiming a claimed one, or releasing an unclaimed one
        if release:
            cur.pop("resume", None)
        else:
            cur.update(resume="claimed", ts=time.time(), ttl=max(int(cur.get("ttl") or 0), int(ttl_s)))
        try:
            await cont.replace_item(doc_id, cur, etag=cur["_etag"], match_condition=_IF_MATCH)
            return True
        except cex.CosmosAccessConditionFailedError:
            continue                         # another claim raced in: read it and decide again
    return False


async def resp_mark_terminal(org: str, rid: str, status: str, ttl_s: int) -> dict:
    """One-way transition to a terminal status. Returns the record (with sid +
    runner_turn_id) so the caller can propagate cancellation to the runner.
    Idempotent: re-marking an already-terminal record just returns it."""
    cont = await _container()
    cex = _exceptions()
    doc_id = f"resp::{org}::{rid}"
    for _ in range(5):
        try:
            cur = await cont.read_item(doc_id, partition_key=_pk(org))
            if str(cur.get("status")) in _TERMINAL:
                return cur
            cur.update(status=status, ts=time.time())
            try:
                await cont.replace_item(doc_id, cur, etag=cur["_etag"], match_condition=_IF_MATCH)
                return cur
            except cex.CosmosAccessConditionFailedError:
                continue
        except cex.CosmosResourceNotFoundError:
            rec = {"id": doc_id, "pk": _pk(org), "kind": "resp", "status": status,
                   "sid": "", "runner_turn_id": "", "ts": time.time(), "ttl": int(ttl_s)}
            try:
                await cont.create_item(rec)
                return rec
            except cex.CosmosResourceExistsError:
                continue
    return {}


async def resp_is_cancelled(org: str, rid: str) -> bool:
    try:
        cont = await _container()
        cex = _exceptions()
        try:
            cur = await cont.read_item(f"resp::{org}::{rid}", partition_key=_pk(org))
        except cex.CosmosResourceNotFoundError:
            return False
        return str(cur.get("status")) == "cancelled"
    except Exception:
        return False


# ── a provider's refusal of a task's connection, seen where its model calls pass ────────────────────────────────────
# The process that saw it may not be the one whose turn loop must stop on it. Keyed by the task alone (every caller knows
# the session id), one item per task, the last refusal written over the one before. An hour is longer than any turn waits
# to read it; the turn takes only a refusal made after it started.
REFUSAL_TTL_S = 3600


def _refusal_id(sid: str) -> str:
    return f"refusal::{sid}"


async def refusal_put(sid: str, rec: dict) -> None:
    """Record the task's latest refusal (the model-call door's _note_relay_refusal). Raises on a store error: the caller
    counts it."""
    cont = await _container()
    doc_id = _refusal_id(sid)
    await _retryable(lambda: cont.upsert_item({**rec, "id": doc_id, "pk": doc_id, "ts": time.time(), "ttl": REFUSAL_TTL_S}))


async def refusal_get(sid: str) -> dict | None:
    """The task's latest refusal, or None when none was recorded. Raises on a store error."""
    cont = await _container()
    cex = _exceptions()
    try:
        doc = await cont.read_item(_refusal_id(sid), partition_key=_refusal_id(sid))
    except cex.CosmosResourceNotFoundError:
        return None
    return {k: doc.get(k) for k in ("at", "kind", "status", "provider", "conn", "model", "said")}


async def try_lock(name: str, ttl_s: int) -> bool:
    """One-shot distributed mutex via atomic create_item: returns True iff WE created the lock doc
    (nobody else holds it), False if it already exists (another holder — skip this cycle). Per-item
    TTL auto-expires the lock, so a holder that dies never wedges it. RAISES on a store error so the
    caller can distinguish 'someone else has it' (skip) from 'store unavailable' (the caller's choice
    to fall back). Used for single-flight periodic work (the winner runs it, losers skip)."""
    cex = _exceptions()
    try:
        cont = await _container()
        await cont.create_item({"id": f"lock::{name}", "pk": "org::_system", "kind": "lock",
                                "ts": time.time(), "ttl": int(ttl_s)})
        return True
    except cex.CosmosResourceExistsError:
        return False


async def unlock(name: str) -> None:
    """Let a try_lock go before its TTL: the holder is done (or failed), the next claimant may run."""
    cex = _exceptions()
    cont = await _container()
    try:
        await cont.delete_item(f"lock::{name}", partition_key="org::_system")
    except cex.CosmosResourceNotFoundError:
        pass


# ── API-key hot-read cache (HR-INF-010) ────────────────────────────────────────────────
# The public Bearer auth read (_key_principal) hit the graph on EVERY public
# request. These make the control store the hot-path read: a SELF-KEYED doc (pk == id == the token
# hash — the org is unknown pre-auth, so an org partition can't serve it) that is a write-through
# cache of the graph key record. The graph stays the source of truth (list/durable); dual-writes on
# mint/revoke keep this in sync (instant revocation, no TTL lag), and a lazy backfill on first
# resolve migrates pre-existing keys so the graph is never read on the hot path afterward.
def _apikey_id(sha: str) -> str:
    return f"apikey::{sha}"


# Per-item TTL on key docs: NOT the revocation mechanism (dual-write on revoke is, giving instant
# revocation) — it's a STALENESS BOUND. If a revoke's dual-write ever fails, the stale-valid cache
# doc expires within this window and the next resolve falls back to the authoritative graph
# (revoked). An active key is re-backfilled at most once per TTL (one graph read/hour), negligible.
_APIKEY_TTL_S = int(os.environ.get("HR_APIKEY_TTL_S", "3600"))


async def key_doc_get(sha: str) -> dict | None:
    """Point-read a key doc by hash. Returns None on miss OR on ANY error (incl. a missing SDK /
    misconfig) — the caller falls back to the graph (the source of truth), so nothing here can
    ever fail-close public auth."""
    try:
        cex = _exceptions()
        cont = await _container()
        try:
            return await _retryable(lambda: cont.read_item(_apikey_id(sha), partition_key=_apikey_id(sha)))
        except cex.CosmosResourceNotFoundError:
            return None
    except Exception:  # noqa: BLE001 — store down / SDK missing → graph fallback
        return None


async def key_doc_put(sha: str, org: str, member: str, workspace: str,
                      workspace_default: bool, revoked: bool = False,
                      create_only: bool = False) -> None:
    """Write the key doc, TTL-bounded. mint uses upsert (authoritative fresh key). The lazy
    BACKFILL uses create_only=True: a create_item that 409s (a doc already exists — possibly a
    revoke tombstone written in the race window) leaves it untouched. A plain upsert here would
    resurrect a just-revoked key for up to a TTL (HR-INF-010 review #1)."""
    cont = await _container()
    item = {"id": _apikey_id(sha), "pk": _apikey_id(sha), "kind": "apikey",
            "org": org, "member": member, "workspace": workspace,
            "workspace_default": bool(workspace_default), "revoked": bool(revoked),
            "ts": time.time(), "ttl": _APIKEY_TTL_S}
    if create_only:
        cex = _exceptions()
        try:
            await _retryable(lambda: cont.create_item(item))
        except cex.CosmosResourceExistsError:
            return                              # a doc (maybe a tombstone) already exists — never clobber
    else:
        await _retryable(lambda: cont.upsert_item(item))


async def key_doc_revoke(sha: str) -> None:
    """Mark a key revoked (dual-write on revoke). Upserts a revoked marker even for a key never
    backfilled, so the hot read returns None immediately without consulting the graph. The revoked
    marker gets a LONGER TTL than a live doc so it can't expire back to a graph re-read before the
    graph revocation is certain to be visible."""
    cont = await _container()
    cex = _exceptions()
    ttl = max(_APIKEY_TTL_S * 24, 86400)   # keep the tombstone well past a live doc's lifetime
    try:
        cur = await _retryable(lambda: cont.read_item(_apikey_id(sha), partition_key=_apikey_id(sha)))
        cur["revoked"] = True
        cur["ttl"] = ttl
        await _retryable(lambda: cont.upsert_item(cur))
    except cex.CosmosResourceNotFoundError:
        await _retryable(lambda: cont.upsert_item({
            "id": _apikey_id(sha), "pk": _apikey_id(sha), "kind": "apikey", "revoked": True,
            "ts": time.time(), "ttl": ttl}))


async def healthcheck() -> bool:
    """Readiness probe: can we actually reach the control store? Cheap point read
    of a sentinel id (404 is a healthy answer — the store responded)."""
    cont = await _container()
    cex = _exceptions()
    try:
        await cont.read_item("health::probe", partition_key="org::_health")
    except cex.CosmosResourceNotFoundError:
        return True
    return True


# azure-cosmos uses azure.core.MatchConditions for optimistic concurrency.
try:  # imported lazily-safe so module import never fails when the SDK is absent
    from azure.core import MatchConditions as _MC
    _IF_MATCH = _MC.IfNotModified
except Exception:  # pragma: no cover
    _IF_MATCH = None
