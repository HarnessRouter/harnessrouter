"""One session runs one task at a time (UHP Lifecycle §5): a second request for a busy session is refused with 409
`session_busy` before anything is written, and leaves its idempotency key free. The session is given back however the turn
ends, and what a turn or its cancel does late never reaches a newer turn (#916).

The routes, idempotency, lease and records are the gateway's own, on the local stores. Only the edge is stood in for:
the runner, the provider's connection, and the workspace's restore and save. Every request carries its name in a context
variable, which the turn it starts inherits, so each write and event is known by the request that made it."""
import asyncio
import contextlib
import contextvars
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import uuid
from types import SimpleNamespace

import httpx
import pytest

from test_mcp_harness_tools import gw, world  # noqa: F401  (world is a fixture)

WHOLE_S, SETTLE_S = 20, 5
REQUEST = contextvars.ContextVar("request", default="")
WAYS = {"background": {"background": True}, "stream": {"stream": True}, "plain": {}}
QUESTION = {"kind": "choice", "prompt": "Which?", "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}]}
store = gw.control_store
CHECKPOINT_RELAY = gw._checkpoint_relay       # `play` stands in for it


async def lease_of(org, sid):
    return await (await store._container()).read_item(f"lease::{org}::{sid}")


class Runner:
    """A turn stays running until it is cancelled or `finish` is set, and ends then as `end` says."""

    def __init__(self):
        self.started, self.polls, self.finish = [], {}, asyncio.Event()     # started: (request, response id, session)
        self.end, self.refuses = {"status": "done"}, False
        self.cancelled = []                                                 # (request, response id)
        self.stalls = {}            # (what, request) -> an event: that request's call is answered once it is set
        self.gone = set()           # the response ids of turns this runner no longer has
        self.says = None            # the answer to every question about a turn, or what is raised instead of one

    async def _stall(self, what):
        if (ev := self.stalls.get((what, REQUEST.get()))) is not None:
            await ev.wait()

    def _over(self, rid):
        return self.finish.is_set() or any(r == rid for _, r in self.cancelled)

    async def __call__(self, path, sid, method="POST", body=None, before=None, **kw):
        if before is not None:
            await before()
        if path == "/turn":
            if self.refuses:
                raise gw._SandboxRefused("refused", 400, "not this one")
            rid = body["idempotency_key"].split(":")[0]
            self.started.append((REQUEST.get(), rid, sid))
            return {"turn_id": f"rt-{rid}", "status": "running"}
        rid = path.split("/")[2].removeprefix("rt-")
        if path.endswith("/cancel"):
            self.cancelled.append((REQUEST.get(), rid))
            await self._stall("cancel")
            return {}
        self.polls[rid] = self.polls.get(rid, 0) + 1
        await self._stall("poll")
        cancelled = any(r == rid for _, r in self.cancelled)
        done = cancelled or self.finish.is_set()
        return {"done": done, "events": [], "n_total": 0,
                **({"status": "running"} if not done else {"status": "cancelled"} if cancelled else self.end)}

    async def probe(self, path, sid, method="POST", body=None, **kw):
        """The runner asked whether it has a turn, by its id or by the key it was sent with (runner/server.py, /turn:
        the key is looked up first, then a base it does not have is refused)."""
        if isinstance(self.says, Exception):
            raise self.says
        if self.says is not None:
            return self.says
        if path == "/turn":
            assert body["backend"] not in gw._BASE_CATALOG, "a question about a turn must not be able to start one"
            rid = body["idempotency_key"].split(":")[0]
            if rid in self.gone or rid not in [r for _, r, _ in self.started]:
                return httpx.Response(400, json={"detail": f"unknown backend '{body['backend']}' (one of ['claude'])"})
            return httpx.Response(200, json={"turn_id": f"rt-{rid}", "deduplicated": True})
        rid = path.split("/")[2].removeprefix("rt-")
        return httpx.Response(404 if rid in self.gone else 200, json={"done": self._over(rid)})


class Tasks:
    """Every task made on the scenario's own loop, so that each is seen to its end and none fails unheard."""

    def __init__(self):
        self.made = []
        asyncio.get_running_loop().set_task_factory(self._make)

    def _make(self, loop, coro, **kw):
        self.made.append(asyncio.Task(coro, loop=loop, **kw))
        return self.made[-1]

    def _running(self):
        return [t for t in self.made if not t.done()]

    async def settle(self):
        try:
            async with asyncio.timeout(SETTLE_S):
                while running := self._running():
                    await asyncio.wait(running)
        except TimeoutError:
            stuck = self._running()
            for t in stuck:
                t.cancel()
            await asyncio.wait(stuck, timeout=SETTLE_S)
            raise AssertionError(f"still running after {SETTLE_S}s: {stuck}") from None
        failed = [t for t in self.made if not t.cancelled() and t.exception()]
        assert not failed, f"a task ended on an exception: {failed}"


class Gateway:
    """The gateway under test, and what each request did to it."""

    def __init__(self, api, world, runner, tasks, monkeypatch):
        self.api, self.world, self.runner, self.settle, self.patch = api, world, runner, tasks.settle, monkeypatch
        self.writes, self.events = [], []       # (request, operation, target), (request, session, response id, event)
        self.met_at_the_lease = False
        for backing, ops in ((gw.BACKING.graph, ("upsert", "update_if", "add_edge", "delete")),
                             (gw.BACKING.blob, ("put", "put_file", "delete"))):
            for op in ops:
                monkeypatch.setattr(backing, op, self._noted(op, getattr(backing, op)))
        publish = gw._bus_publish

        def published(org, harness_id, member, sid, rid, ev):
            self.events.append((REQUEST.get(), sid, rid, ev))
            return publish(org, harness_id, member, sid, rid, ev)
        monkeypatch.setattr(gw, "_bus_publish", published)

    def _noted(self, op, real):
        async def write(*a, **k):
            self.writes.append((REQUEST.get(), op, next((x for x in a[1:2] if isinstance(x, str)), "")))
            return await real(*a, **k)
        return write

    def body(self, name, sid=None, way="background", **more):
        meta = {"harness_id": self.world.a, **({"session_id": sid} if sid else {})}
        return {"input": name, "metadata": meta, **WAYS[way], **more}

    async def send(self, name, sid=None, key=None, way="background", who="a", **more):
        REQUEST.set(name)                                      # for this request's task and all that it starts
        return await self.api.post("/v1/responses", json=self.body(name, sid, way, **more), headers={
            "Authorization": f"Bearer {who}", **({"Idempotency-Key": key} if key else {})})

    def ask(self, *a, **k):
        return asyncio.create_task(self.send(*a, **k))

    async def refused(self, code, *a, status=409, **k):
        """The request is refused with `code`, and wrote nothing and told nobody."""
        r = await self.ask(*a, **k)
        assert (r.status_code, (r.json().get("error") or {}).get("code")) == (status, code), r.text
        assert [w for w in self.writes if w[0] == a[0]] == [] and [e for e in self.events if e[0] == a[0]] == []
        return r

    def stop(self, path):
        async def post():
            REQUEST.set("stop")
            return await self.api.post(path)
        return asyncio.create_task(post())

    async def running(self, name, sid, way="background", **more):
        """A turn, sent and now on the runner: its request, and its response id."""
        asked = self.ask(name, sid, way=way, **more)
        while not (rid := next((r for n, r, _ in self.runner.started if n == name), "")):
            assert not asked.done() or asked.result().status_code == 200, asked.result().text
            await asyncio.sleep(0.01)
        while self.runner.polls.get(rid, 0) < 1:
            await asyncio.sleep(0.01)
        return asked, rid

    async def free(self, sid):
        """Until the session is given back."""
        while (await lease_of(self.world.org, sid))["expires"] > time.time():
            await asyncio.sleep(0.01)

    async def card(self, sid):
        """What the lists show for the session."""
        base = gw._prefix_from_vertex(sid, await gw._vertex_get(sid))
        m = json.loads(await gw._blob_get(gw._manifest_key(base), kb=gw.TRACE_KB))
        return m["status"], m["last_response_id"]

    async def is_running(self, name, rid, sid):
        """The session, its card and its lease are this running turn's, and nobody has cancelled it."""
        v, d = await gw._vertex_get(sid), await lease_of(self.world.org, sid)
        assert (v["running_response_id"], v["status"], v["turn_status"]) == (rid, "running", "running")
        assert v["runner_turn_id"] == f"rt-{rid}" and await self.card(sid) == ("running", rid)
        assert d["owner"] == rid and d["expires"] > time.time()
        assert rid not in [r for _, r in self.runner.cancelled]
        assert (await self.response(rid))["status"] == "in_progress"

    async def ends_well(self, rid, sid):
        self.runner.finish.set()
        await self.settle()
        v = await gw._vertex_get(sid)
        assert (v["running_response_id"], v["status"], v["turn_status"]) == (rid, "done", "done")
        assert (await self.response(rid))["status"] == "completed" and await self.card(sid) == ("done", rid)
        await self.free(sid)

    async def takes_another(self, sid):
        """The session is free: the next message runs to its end."""
        self.runner.finish.set()
        self.runner.end, self.runner.refuses = {"status": "done"}, False
        rid = (await self.accepted("next", sid))["id"]
        await self.ends_well(rid, sid)

    async def accepted(self, name, sid=None, key=None):
        r = await self.ask(name, sid, key)
        assert r.status_code == 200, r.text
        return r.json()

    async def together(self, *requests):
        """Send the requests so that they meet twice: at sign-in, before any session is looked at, and again when each
        has read the lease and none has written it, where only an atomic write lets one alone through. An answer ends
        the second wait, so a gateway that answers without reading the lease is not held here."""
        names, signing, reading = {r[0] for r in requests}, set(), set()
        all_signing, all_read = asyncio.Event(), asyncio.Event()
        leases, sign_in = await store._container(), gw._key_principal
        read = leases.read_item

        async def meet(here, all_here):
            here.add(REQUEST.get())
            if names <= here:
                all_here.set()
            await all_here.wait()

        async def signed_in(token):
            await meet(signing, all_signing)
            return await sign_in(token)

        async def read_item(item, *a, **k):
            doc = await read(item, *a, **k)
            if item.startswith("lease::") and REQUEST.get() not in reading:
                await meet(reading, all_read)
            return doc
        with self.patch.context() as m:
            m.setattr(gw, "_key_principal", signed_in)
            m.setattr(leases, "read_item", read_item)
            asked = [self.ask(*r) for r in requests]
            for t in asked:
                t.add_done_callback(lambda _: all_read.set())
            answers = await asyncio.gather(*asked)
        self.met_at_the_lease = reading == names
        return answers

    async def response(self, rid):
        return (await self.api.get(f"/v1/responses/{rid}")).json()

    async def held(self, rid):
        """Until the runner has been asked about this turn a few times, or the turn has ended without that. A response
        nobody knows is waited for until some turn is running, so that the two can be told apart."""
        while self.runner.polls.get(rid, 0) < 3:
            status = (await self.response(rid)).get("status")
            unknown = status is None and max(self.runner.polls.values(), default=0) >= 3
            if unknown or status not in (None, "in_progress"):
                return
            await asyncio.sleep(0.01)

    async def idle_session(self):
        self.runner.finish.set()
        first = await self.accepted("first")
        rid, sid = first["id"], first["metadata"]["session_id"]
        await self.settle()
        assert (await self.response(rid))["status"] == "completed"
        await self.gave_the_lease_back(rid, sid)
        self.runner.finish.clear()
        for seen in (self.runner.started, self.runner.polls, self.writes, self.events, gw._cancel_req):
            seen.clear()
        return sid, rid

    async def only_ran(self, name, rid, sid, first, session):
        """`name` alone ran, as response `rid`: at the runner, in the start event, on the session and in its records."""
        assert self.runner.started == [(name, rid, sid)]
        assert [(n, s, r, ev["response_id"]) for n, s, r, ev in self.events if ev["type"] == "harness.turn.started"] \
            == [(name, sid, rid, rid)]
        assert [e for e in self.events if e[0] != name] == []
        assert [w for w in self.writes if w[0] != name] == []
        assert {t for _, op, t in self.writes if t.startswith("responses/")} == {f"responses/{rid}.json"}
        turns = (await self.api.get(f"/v1/sessions/{sid}/turns")).json()["turns"]
        assert [t["id"] for t in turns] == [first, rid]
        v = await gw._vertex_get(sid)
        assert (v["running_response_id"], v["status"], v["turn_status"]) == (rid, *session)

    async def holds_the_lease(self, rid, sid, after):
        """The lease is this turn's, under a hold of its own that came after `after`: which hold it is."""
        d, now = await lease_of(self.world.org, sid), time.time()
        assert d["owner"] == rid and d["fence"] > after
        assert d["expires"] > now, "the lease was given back while its turn runs"
        assert now - d["ts"] < gw.LEASE_FRESH_S
        return d["fence"]

    async def gave_the_lease_back(self, rid, sid, fence=None):
        d = await lease_of(self.world.org, sid)
        assert d["owner"] == rid and fence in (None, d["fence"])
        assert d["expires"] <= time.time(), "the turn ended and its lease is still held"
        assert not d["work"], "the runner's work is over and the lease still names it"

    async def unanswerable(self, *a, **k):
        """The request can't be told whether the session is free: a 503 that says when to ask again, nothing written."""
        r = await self.refused("server_error", *a, status=503, **k)
        assert int(r.headers["Retry-After"]) > 0
        return r

    async def lapsed(self, sid):
        """The session's holder has not renewed for longer than a server that lives would: the lease as it then is."""
        c = await store._container()
        d = await lease_of(self.world.org, sid)
        d["ts"] = time.time() - gw.LEASE_FRESH_S - 5
        await c.replace_item(d["id"], d, etag=d["_etag"], match_condition=store._IF_MATCH)
        return await lease_of(self.world.org, sid)

    def one_slot(self):
        """The machine runs one turn at a time, so the next one waits."""
        for name in ("_CONC_ENV_GLOBAL", "_CONC_ENV_TENANT"):
            self.patch.setattr(gw, name, "1")
        self.patch.setattr(gw, "_sems", {})
        self.patch.setattr(gw, "_tenant_sems", {})

    def launched(self):
        return [n for n, *_ in self.runner.started]


@pytest.fixture(autouse=True)
def own_store(monkeypatch, tmp_path):
    """A control store of the test's own, in a file: whatever this run's environment names, no hosted one is asked."""
    import control_sqlite
    monkeypatch.setattr(store, "_cont", control_sqlite.SqliteContainer(str(tmp_path / "control.db")))
    monkeypatch.setattr(store, "_ENDPOINT", "")
    monkeypatch.setattr(store, "_local_mode", lambda: True)


@pytest.fixture
def play(world, monkeypatch):  # noqa: F811
    """Run one scenario against the gateway."""
    def answers(value):
        async def f(*a, **k):
            return value
        return f
    world.put(world.a, base="claude", base_label="Claude")
    connection = {"name": "c1", "provider": "anthropic", "api_key": "fake", "base_url": "https://provider.example"}
    for name, value in {"_resolve_chain": ["c1"], "_get_connection": (connection, "tenant"), "_hydrate": None,
                        "_mapped_integration_conn": None,      # whatever model mapping another test left behind
                        "_collect_produced": [], "_checkpoint_relay": (False, 0, "", "", "")}.items():
        monkeypatch.setattr(gw, name, answers(value))
    monkeypatch.setattr(gw, "RESP_POLL_S", 0.01)
    for name in ("_CONC_ENV_GLOBAL", "_CONC_ENV_TENANT"):
        monkeypatch.setattr(gw, name, "4")                     # room for both turns, whatever the machine

    def run(scenario):
        async def bounded():
            tasks, runner = Tasks(), Runner()
            monkeypatch.setattr(gw, "_sandbox_json", runner)
            monkeypatch.setattr(gw, "_sandbox", runner.probe)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gw.app), base_url="http://gateway.test",
                                         headers={"Authorization": "Bearer a"}) as api:
                try:
                    async with asyncio.timeout(WHOLE_S):
                        await scenario(Gateway(api, world, runner, tasks, monkeypatch))
                finally:
                    runner.finish.set()
                    for ev in runner.stalls.values():
                        ev.set()
                    await tasks.settle()
        asyncio.run(bounded())
    return run


def test_two_requests_at_once_one_runs_and_the_other_leaves_no_trace(play):
    async def scenario(g):
        sid, first = await g.idle_session()
        before = (await lease_of(g.world.org, sid))["fence"]
        keys = {n: f"{n}-{sid}" for n in ("one", "two")}
        answers = dict(zip(keys, await g.together(*((n, sid, k) for n, k in keys.items()))))
        told = {n: r.json() for n, r in answers.items()}
        for n, r in answers.items():
            if r.status_code == 200:
                assert told[n].get("id") and (told[n].get("metadata") or {}).get("session_id"), told[n]
                await g.held(told[n]["id"])
        outcomes = sorted((r.status_code, (told[n].get("error") or {}).get("code")) for n, r in answers.items())
        assert outcomes == [(200, None), (409, "session_busy")], f"at the runner: {g.runner.started}"
        assert g.met_at_the_lease

        # Who won is what the two were told; everything else has to agree with that.
        won, lost = sorted(answers, key=lambda n: answers[n].status_code)
        rid = told[won]["id"]
        assert (told[won]["status"], told[won]["metadata"]["session_id"]) == ("in_progress", sid)
        await g.only_ran(won, rid, sid, first, ("running", "running"))
        assert (await g.response(rid))["status"] == "in_progress"
        fence = await g.holds_the_lease(rid, sid, before)
        assert await store.idem_get(g.world.org, gw._idem_sha(keys[lost])) is None

        async def keyed():
            """The winner's key still names its response."""
            held = await store.idem_get(g.world.org, gw._idem_sha(keys[won]))
            assert (held or {}).get("resp_id") == rid
        await keyed()
        meanwhile = g.ask(won, sid, keys[won])             # the same request again: it waits for the turn it names

        g.runner.finish.set()
        replays = [await meanwhile, await g.ask(won, sid, keys[won])]
        await g.settle()
        assert [(r.status_code, r.json().get("id")) for r in replays] == [(200, rid)] * 2
        await g.only_ran(won, rid, sid, first, ("done", "done"))
        assert (await g.response(rid))["status"] == "completed"
        await g.gave_the_lease_back(rid, sid, fence)
        await keyed()
        await g.refused("conflict", "other words", sid, keys[won])       # the key with another payload: as ever, no replay

        again = (await g.accepted(lost, sid, keys[lost]))["id"]
        await g.settle()
        assert g.runner.started == [(won, rid, sid), (lost, again, sid)]
        assert (await g.response(again))["status"] == "completed"
        await g.gave_the_lease_back(again, sid)
        assert (await lease_of(g.world.org, sid))["fence"] > fence
    play(scenario)


@pytest.mark.parametrize("stage", ["running", "done"])
@pytest.mark.parametrize("outage", ["once", "persistent"])
def test_a_failed_session_update_still_keeps_the_finished_turn(play, monkeypatch, stage, outage):
    """A missing progress write cannot cost the turn its files, checkpoint, trace or result."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        _saves(g, monkeypatch, lambda: b"finished work")
        write, attempts = gw.BACKING.graph.update_if, []

        async def fault(label, target, was, props):
            if target == sid and props.get("turn_status") == stage and "last_connection" in props:
                attempts.append(was.copy())
                if outage == "persistent" or len(attempts) == 1:
                    raise OSError("store unavailable")
            return await write(label, target, was, props)

        async def produced(*args):
            return [{"filename": "work.txt", "file_id": "file_result", "container_id": sid, "bytes": 13}]

        monkeypatch.setattr(gw.BACKING.graph, "update_if", fault)
        monkeypatch.setattr(gw, "_collect_produced", produced)
        g.runner.finish.set()
        rid = (await g.accepted("one", sid))["id"]
        await g.settle()
        assert attempts and (await g.response(rid))["status"] == "completed"
        assert len(attempts) == (2 if outage == "once" else 3)
        session = await gw._vertex_get(sid)
        assert all(was == {"turn_lease": session["turn_lease"]} for was in attempts)
        if outage == "once":
            assert session["turn_status"] == "done" and session["runner_turn_id"] == f"rt-{rid}"
        assert await g.card(sid) == ("done", rid)
        assert await gw._blob_get(await gw._ws_blob_now(sid)) == b"finished work"
        changed = json.loads(await gw._blob_get(f"sessions/{sid}/changed.json", kb=gw.RESP_BLOB_KB))
        assert changed["response_id"] == rid and changed["files"][0]["path"] == "work.txt"
        assert g.launched() == ["one"]
        await g.gave_the_lease_back(rid, sid)
    play(scenario)


def test_a_retry_that_finds_another_turns_mark_stops_there(play, monkeypatch):
    async def scenario(g):
        sid, _ = await g.idle_session()
        _, old = await g.running("one", sid)
        first, resume = asyncio.Event(), asyncio.Event()
        update, attempts = gw.BACKING.graph.update_if, []

        async def interrupted(label, target, was, props):
            if target == sid and REQUEST.get() == "one" and props.get("turn_status") == "cancelled":
                attempts.append(was.copy())
                if len(attempts) == 1:
                    first.set()
                    await resume.wait()
                    raise OSError("store unavailable")
            return await update(label, target, was, props)
        monkeypatch.setattr(gw.BACKING.graph, "update_if", interrupted)
        mark = (await gw._vertex_get(sid))["turn_lease"]
        g.runner.cancelled.append(("elsewhere", old))
        await first.wait()
        try:
            new = await _taken_over(g, sid, old, monkeypatch)
        finally:
            resume.set()
        while (await g.response(old))["status"] == "in_progress":
            await asyncio.sleep(0.01)
        assert attempts == [{"turn_lease": mark}] * 2
        await g.is_running("two", new, sid)
        await g.ends_well(new, sid)
    play(scenario)


def test_a_refusal_comes_before_the_session_is_filled_in(play):
    """Going on with a session that names no harness writes the harness to it. A refused request must not get there."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        winner = (await g.accepted("one", sid))["id"]
        await g.held(winner)
        await gw.BACKING.graph.upsert("HarnessSession", sid, {"harness_id": "", "harness_name": ""})
        late = await g.ask("two", sid)
        if late.status_code == 200:
            assert late.json().get("id"), late.text
            await g.held(late.json()["id"])
        session = await gw._vertex_get(sid)
        assert (late.status_code, session["harness_id"], session["running_response_id"]) == (409, "", winner)
        assert [w for w in g.writes if w[0] == "two"] == []
    play(scenario)


def test_one_after_the_other_both_run(play):
    async def scenario(g):
        sid, first = await g.idle_session()
        g.runner.finish.set()
        ran = []
        for name in ("one", "two"):
            rid = (await g.accepted(name, sid, f"{name}-{sid}"))["id"]
            await g.settle()
            assert (await g.response(rid))["status"] == "completed"
            ran.append((name, rid, sid))
        assert g.runner.started == ran
        turns = (await g.api.get(f"/v1/sessions/{sid}/turns")).json()["turns"]
        assert [t["id"] for t in turns] == [first, *(rid for _, rid, _ in ran)]
    play(scenario)


def test_two_sessions_run_at_the_same_time(play):
    async def scenario(g):
        (a, _), (b, _) = await g.idle_session(), await g.idle_session()
        fences = [(await lease_of(g.world.org, s))["fence"] for s in (a, b)]
        answers = await g.together(("one", a), ("two", b))
        assert [r.status_code for r in answers] == [200, 200]
        rids = [r.json().get("id") for r in answers]
        assert all(rids)
        for rid in rids:
            await g.held(rid)
        # neither has been let finish, so both are on the runner now
        assert sorted(g.runner.started) == [("one", rids[0], a), ("two", rids[1], b)]
        for rid, sid, fence in zip(rids, (a, b), fences):
            await g.holds_the_lease(rid, sid, fence)
    play(scenario)


@pytest.mark.parametrize("newer", ["resp_newer", "resp_older"], ids=["another-turn", "the-same-turn-adopted"])
@pytest.mark.parametrize("late", ["release", "renew"])
@pytest.mark.parametrize("overtaken", ["before-it-reads", "between-its-read-and-write"])
def test_a_late_release_or_renewal_leaves_a_newer_lease_as_it_is(monkeypatch, newer, late, overtaken):
    org, sid = f"org-{uuid.uuid4().hex}", f"hsess{uuid.uuid4().hex}"

    async def scenario():
        leases = await store._container()
        read, taken = leases.read_item, {}
        old = await store.lease_admit(org, sid, "resp_older", 90)

        async def take_over():
            # the older turn has not renewed for as long as a crashed one, so its lease may be taken
            with monkeypatch.context() as m:
                m.setattr(leases, "read_item", read)
                got = await store.lease_admit(org, sid, newer, 90, fresh_s=0)
                assert got["fence"] > old["fence"]
                taken.update(await lease_of(org, sid))

        async def read_then_overtaken(*a, **k):
            doc = await read(*a, **k)
            if not taken:
                await take_over()
            return doc
        with monkeypatch.context() as m:
            if overtaken == "before-it-reads":
                await take_over()
            else:
                m.setattr(leases, "read_item", read_then_overtaken)
            if late == "release":
                await store.lease_release(org, sid, "resp_older", old["fence"])
            else:
                got = await store.lease_renew(org, sid, "resp_older", old["fence"], 90)
                assert got == {"held": False, "owner": newer}
        assert await lease_of(org, sid) == taken
        assert taken["owner"] == newer and taken["fence"] > old["fence"] and taken["expires"] > time.time()

    async def bounded():
        async with asyncio.timeout(WHOLE_S):
            await scenario()
    asyncio.run(bounded())


def test_a_lease_given_back_is_not_renewed():
    org, sid = f"org-{uuid.uuid4().hex}", f"hsess{uuid.uuid4().hex}"

    async def scenario():
        fence = (await store.lease_admit(org, sid, "resp_a", 90))["fence"]
        assert (await store.lease_renew(org, sid, "resp_a", fence, 90))["held"] is True
        await store.lease_release(org, sid, "resp_a", fence)
        assert (await store.lease_renew(org, sid, "resp_a", fence, 90))["held"] is False
        assert (await store.lease_admit(org, sid, "resp_b", 90))["fence"] > fence
    asyncio.run(scenario())


# ── who is refused, and how ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("way", WAYS)
def test_a_running_turn_refuses_every_other_way_in(play, way):
    async def scenario(g):
        sid, first = await g.idle_session()
        asked, rid = await g.running("one", sid, way)
        for other in WAYS:
            r = await g.refused("session_busy", f"by session, {other}", sid, way=other)
            assert "retry_after_ms" not in r.text                    # not known, so not guessed (§5)
            await g.refused("session_busy", f"by response, {other}", way=other, previous_response_id=first)
        await g.is_running("one", rid, sid)
        g.runner.finish.set()
        assert (await asked).status_code == 200
        await g.ends_well(rid, sid)
        await g.takes_another(sid)
    play(scenario)


def test_a_caller_who_cannot_see_the_session_is_not_told_it_is_busy(play):
    async def scenario(g):
        sid, _ = await g.idle_session()
        await g.running("one", sid)
        for who in ("b", "foreign"):
            hid = g.world.b if who == "b" else g.world.foreign
            await g.refused("session_not_found", who, who=who, status=404, metadata={"harness_id": hid, "session_id": sid})
        r = await g.ask("nobody", sid, who="nobody")
        assert r.status_code == 401
    play(scenario)


def test_the_same_request_sent_at_once_runs_once(play):
    async def scenario(g):
        sid, _ = await g.idle_session()
        asked = [g.ask("one", sid, "same") for _ in range(3)]
        g.runner.finish.set()
        answers = await asyncio.gather(*asked)
        assert [r.status_code for r in answers] == [200] * 3 and len({r.json().get("id") for r in answers}) == 1
        assert len(g.runner.started) == 1
    play(scenario)


def test_the_same_request_sent_at_once_to_a_busy_session_is_refused_each_time(play):
    """None is answered with a response of another that was itself refused, and the key is free afterwards."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        await g.running("one", sid)
        answers = await asyncio.gather(*[g.ask("two", sid, "same") for _ in range(3)])
        assert [(r.status_code, (r.json().get("error") or {}).get("code")) for r in answers] == [(409, "session_busy")] * 3
        assert [n for n, *_ in g.runner.started] == ["one"]
        assert await store.idem_get(g.world.org, gw._idem_sha("same")) is None
    play(scenario)


@pytest.mark.parametrize("then", ["runs", "is refused", "never says", "the store goes away"])
def test_the_same_request_waits_for_a_first_one_that_is_slow_to_reserve_their_key(play, monkeypatch, then):
    """The session is taken before the key is reserved. However long that takes, the same request sent again is not told
    the session is busy with itself, and any other request is told so at once."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        reserve, entered, resume = store.idem_reserve, asyncio.Event(), asyncio.Event()

        async def slow(org, sha, *a):
            if not entered.is_set():
                entered.set()
                await resume.wait()
                if then == "is refused":
                    raise RuntimeError("away")
            return await reserve(org, sha, *a)
        monkeypatch.setattr(store, "idem_reserve", slow)
        g.runner.stalls["first", "one"] = resume                # let go however the test ends
        if then == "never says":
            monkeypatch.setattr(gw, "_IDEM_START_S", 0.3)
        first = g.ask("one", sid, "same")
        await entered.wait()
        holder = await lease_of(g.world.org, sid)
        again = g.ask("one", sid, "same")
        await g.refused("session_busy", "two", sid, "another")
        await g.refused("session_busy", "three", sid)
        r = await g.ask("other words", sid, "same")
        assert (r.status_code, r.json()["error"]["code"]) == (409, "conflict"), r.text
        if then == "never says":
            r = await again
            assert r.status_code == 503 and int(r.headers["Retry-After"]) > 0
        else:
            await asyncio.wait({again}, timeout=1.8)            # past every pause it once gave up after
            assert not again.done(), again.result().text
        if then == "the store goes away":
            with monkeypatch.context() as m:
                async def away(*_a):
                    raise RuntimeError("away")
                m.setattr(store, "lease_read", away)
                r = await again
            assert r.status_code == 503 and int(r.headers["Retry-After"]) > 0, "an earlier 409 was answered instead"
        now = await lease_of(g.world.org, sid)
        assert (now["owner"], now["fence"]) == (holder["owner"], holder["fence"]) and g.launched() == []
        resume.set()
        g.runner.finish.set()
        a = await first
        if then == "is refused":
            assert a.status_code == 503 and (await again).status_code == 200
        else:
            assert a.status_code == 200
        if then == "runs":
            b = await again
            assert b.status_code == 200 and b.json()["id"] == a.json()["id"]
        await g.settle()
        assert g.launched() == ["one"]
    play(scenario)


@pytest.mark.parametrize("value", ["observe", "off"])
def test_the_setting_that_once_let_two_turns_run_does_nothing(value):
    """HR_SESSION_LEASE is gone: a gateway started with it still refuses the second request."""
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"{__file__}::"
                          "test_two_requests_at_once_one_runs_and_the_other_leaves_no_trace"], text=True, timeout=120,
                         env={**os.environ, "HR_SESSION_LEASE": value}, capture_output=True)
    assert out.returncode == 0 and "1 passed" in out.stdout, out.stdout[-2000:]


@pytest.mark.parametrize("store_is", ["unread", "unwritten", "not there"])
def test_a_store_that_cannot_say_whether_the_session_is_free(play, monkeypatch, store_is):
    """Not busy, so not session_busy: 503, to be sent again, and nothing runs without a hold on the session."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        leases = await store._container()

        async def away(item, *a, **k):
            if "lease::" in str(item):
                raise RuntimeError("away")
            return await read(item, *a, **k)
        read, before = leases.read_item, await lease_of(g.world.org, sid)
        with monkeypatch.context() as m:
            if store_is == "not there":
                m.setattr(store, "enabled", lambda: False)
            else:
                m.setattr(leases, "read_item" if store_is == "unread" else "replace_item", away)
            await g.unanswerable("one", sid, None if store_is == "not there" else "key")
        assert await store.idem_get(g.world.org, gw._idem_sha("key")) is None
        assert await lease_of(g.world.org, sid) == before and g.runner.started == []
        await g.takes_another(sid)
    play(scenario)


@pytest.mark.parametrize("unread", ["session", "response before", "response before, no harness named", "call on it"])
def test_a_session_that_cannot_be_read_is_neither_missing_nor_free(play, monkeypatch, unread):
    async def scenario(g):
        sid, first = await g.idle_session()
        call, more, session = "hrrt_" + "0" * 32, {}, sid
        if unread == "call on it":
            await gw.BACKING.graph.upsert("Harness", g.world.a, {"base": gw.realtime_plane.KIND})
            await gw._vertex_upsert(sid, {"rt_call": call})
            more = {"model": gw.realtime_plane.MODEL}
        elif unread != "session":
            more, session = {"previous_response_id": first}, None
            if unread != "response before":
                more["metadata"] = {}                         # the harness is the session's, read first
        vertex, blob = gw._vertex_get, gw.BACKING.blob.get_or_raise

        async def no_vertex(target, *a, **k):
            if target == (call if unread == "call on it" else sid):
                raise OSError("away")
            return await vertex(target, *a, **k)

        async def no_record(kb, key, *a, **k):
            if first in key:
                raise OSError("away")
            return await blob(kb, key, *a, **k)

        async def nothing(kb, key, *a, **k):                 # a plain read answers a failure as nothing there
            with contextlib.suppress(OSError):
                return await no_record(kb, key)
        with monkeypatch.context() as m:
            m.setattr(gw, "_vertex_get", no_vertex)
            if unread.startswith("response"):
                m.setattr(gw, "_vertex_get", vertex)
                m.setattr(gw.BACKING.blob, "get_or_raise", no_record)
                m.setattr(gw.BACKING.blob, "get", nothing)

                async def no_provider(*_a, **_k):             # what a request read as another base's meets first
                    return []
                m.setattr(gw, "_resolve_chain", no_provider if "no harness" in unread else gw._resolve_chain)
                gw._RESP_CACHE.clear()
            r = await g.ask("one", session, "key", **more)
        assert (r.status_code, r.json()["error"]["code"]) == (503, "server_error"), r.text
        assert int(r.headers["Retry-After"]) > 0 and g.launched() == []
        assert await store.idem_get(g.world.org, gw._idem_sha("key")) is None
        await g.free(sid)
        gone = await g.ask("one", None, previous_response_id="resp_none")
        assert (gone.status_code, gone.json()["error"]["code"]) == (404, "session_not_found")
    play(scenario)


def test_a_hold_that_was_written_although_the_store_did_not_say_so_is_the_requests(play, monkeypatch):
    async def scenario(g):
        sid, _ = await g.idle_session()
        leases, lost = await store._container(), []
        write = leases.replace_item

        async def answer_lost(item, *a, **k):
            done = await write(item, *a, **k)
            if item.startswith("lease::") and not lost:
                lost.append(item)
                raise RuntimeError("the answer never came")
            return done
        monkeypatch.setattr(leases, "replace_item", answer_lost)
        _, rid = await g.running("one", sid)
        await g.ends_well(rid, sid)
        assert lost
    play(scenario)


def test_an_answer_refused_while_the_session_is_busy_can_still_be_given(play):
    async def scenario(g):
        g.runner.end = {"status": "incomplete", "reason": "input_required", "input_request": QUESTION}
        g.runner.finish.set()
        asks = await g.accepted("ask me")
        await g.settle()
        rid, sid = asks["id"], asks["metadata"]["session_id"]
        rec = await gw._resp_get(rid)
        assert (rec.get("_pending_input") or {}).get("state") == "pending", rec
        g.runner.finish.clear()
        g.runner.end = {"status": "done"}

        def answer(name, qid=rec["_pending_input"]["id"], **k):
            return dict(name=name, previous_response_id=rid, metadata={"harness_id": g.world.a},
                        input=[{"type": "input_response", "input_request_id": qid, "answer": "a"}], **k)

        async def pending():
            return ((await gw._resp_get(rid)).get("_pending_input") or {}).get("state")

        async def refused(code, a):
            await g.refused(code, a.pop("name"), **a)
        # held by something that answers nothing (a call being placed): the question is still open
        held = await store.lease_admit(g.world.org, sid, "call_x", 90)
        await refused("session_busy", answer("busy", key="k"))
        assert await pending() == "pending" and await store.idem_get(g.world.org, gw._idem_sha("k")) is None
        await store.lease_release(g.world.org, sid, "call_x", held["fence"])
        # refused for another reason once the session was its own: given back too
        r = await g.ask(**answer("wrong", qid="inreq_other", key="k"))
        assert (r.status_code, r.json()["error"]["code"]) == (409, "input_not_pending") and await pending() == "pending"
        await g.free(sid)
        _, ran = await g.running(**answer("answer", key="k"), sid=None)
        assert await pending() == "answered"
        # sent again while the turn it started runs: answered already, and waiting would not change that
        await refused("input_not_pending", answer("again"))
        await g.ends_well(ran, sid)
        assert len([n for n, *_ in g.runner.started if n == "answer"]) == 1
    play(scenario)


def test_a_branch_holds_its_new_session_and_not_the_one_it_comes_from(play, monkeypatch):
    async def scenario(g):
        sid, first = await g.idle_session()
        _, rid = await g.running("one", sid)
        targets, fail = [], [True]

        async def source(*_a, **_k):
            return {"workspace": "space.a"}

        async def prepare(_info, target, org, member, backend, harness_id, *_a, **_k):
            assert (await lease_of(org, target))["expires"] > time.time()
            targets.append(target)
            if fail.pop():
                raise gw.uhp_error(503, "server_error", "not now")
            await gw._resp_resolve_session(org, member, None, backend, harness_id=harness_id, new_sid=target,
                                           workspace="space.a")
            return []
        monkeypatch.setattr(gw, "_branch_source", source)
        monkeypatch.setattr(gw, "_branch_prepare", prepare)
        assert (await g.ask("fails", previous_response_id=first, branch=True)).status_code == 503
        await g.free(targets[0])
        fail.append(False)
        _, branched = await g.running("branch", None, previous_response_id=first, branch=True)
        await g.refused("session_busy", "two", targets[1])
        await g.is_running("one", rid, sid)
        await g.ends_well(branched, targets[1])
    play(scenario)


# ── every way out gives the session back ─────────────────────────────────────────────────────────

def _refuse(*_a, **_k):
    raise gw.uhp_error(503, "server_error", "not now")


async def _restore_raises(*_a, **_k):
    raise RuntimeError("no")


async def _restore_fails(_sid, rec, *_a, **_k):
    rec["hydrate_failed_with_checkpoint"] = True

OUT = {
    "completed": (lambda g, m: None, 200),
    "failed": (lambda g, m: g.runner.end.update(status="error", error="it broke"), 200),
    "never-started": (lambda g, m: setattr(g.runner, "refuses", True), 200),
    "restore-raised": (lambda g, m: m.setattr(gw, "_hydrate", _restore_raises), 200),
    "restore-failed": (lambda g, m: m.setattr(gw, "_hydrate", _restore_fails), 200),
    "refused-later": (lambda g, m: m.setattr(gw, "_RespTranslator", _refuse), 503),
}


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("out", OUT)
def test_every_way_a_turn_ends_gives_the_session_back(play, monkeypatch, out, way):
    async def scenario(g):
        sid, _ = await g.idle_session()
        g.runner.finish.set()
        breaks, status = OUT[out]
        with monkeypatch.context() as m:
            breaks(g, m)
            assert (await g.ask("one", sid, "key", way)).status_code == status
            if status == 503:
                assert await store.idem_get(g.world.org, gw._idem_sha("key")) is None
            await g.settle()
        assert (await lease_of(g.world.org, sid))["expires"] == 0
        await g.takes_another(sid)
    play(scenario)


def _asgi(g, name, sid, leaves, send, way="stream"):
    """A request as a server hands it over, whose client leaves when `leaves` is set."""
    body = json.dumps(g.body(name, sid, way)).encode()
    sent = []

    async def receive():
        if not sent:
            sent.append(1)
            return {"type": "http.request", "body": body, "more_body": False}
        await leaves.wait()
        return {"type": "http.disconnect"}

    async def call():
        REQUEST.set(name)
        with contextlib.suppress(OSError, ExceptionGroup):
            await gw.app({"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
                          "method": "POST", "scheme": "http", "path": "/v1/responses", "raw_path": b"/v1/responses",
                          "query_string": b"", "root_path": "", "client": ("t", 1), "server": ("t", 80),
                          "headers": [(b"authorization", b"Bearer a"), (b"content-type", b"application/json"),
                                      (b"content-length", str(len(body)).encode())]}, receive, send)
    return asyncio.create_task(call())


def test_a_client_gone_before_its_stream_begins_leaves_a_turn_that_ends(play):
    async def scenario(g):
        sid, _ = await g.idle_session()

        async def send(_message):
            raise OSError("gone")
        leaves = asyncio.Event()
        leaves.set()
        await _asgi(g, "one", sid, leaves, send)
        while not g.runner.started:
            await asyncio.sleep(0.01)
        rid = g.runner.started[0][1]
        await g.refused("session_busy", "two", sid)
        await g.ends_well(rid, sid)
        await g.takes_another(sid)
    play(scenario)


def test_a_turn_that_waits_longer_than_a_lease_lasts_keeps_its_session(play, monkeypatch):
    async def scenario(g):
        sid, _ = await g.idle_session()
        g.one_slot()
        monkeypatch.setattr(gw, "LEASE_RENEW_EVERY", 2)
        monkeypatch.setattr(gw, "LEASE_TTL_S", 0.4)
        monkeypatch.setattr(gw, "LEASE_FRESH_S", 0.3)
        await g.running("elsewhere", None)                    # the one slot is taken
        rid = (await g.accepted("one", sid))["id"]
        taken = await lease_of(g.world.org, sid)
        await asyncio.sleep(0.6)
        await g.refused("session_busy", "two", sid)
        now = await lease_of(g.world.org, sid)
        assert (now["owner"], now["fence"]) == (rid, taken["fence"]) and "one" not in g.launched()
        await g.ends_well(rid, sid)
        await g.takes_another(sid)
    play(scenario)


@pytest.mark.parametrize("how", ["cancelled", "session stopped", "reader left", "caller left"])
def test_a_turn_nobody_waits_for_gives_its_session_back_without_a_slot(play, how):
    """Cancelled, or its client gone, while it waits for a slot: it is never started, and it does not take a slot to
    say so. (A turn that runs goes on without its reader: test_stream_partial.)"""
    async def scenario(g):
        sid, _ = await g.idle_session()
        g.one_slot()
        _, elsewhere = await g.running("elsewhere", None)
        if how in ("cancelled", "session stopped"):
            rid = (await g.accepted("one", sid))["id"]
            r = await g.stop(f"/v1/responses/{rid}/cancel" if how == "cancelled" else f"/v1/sessions/{sid}/cancel")
            assert r.json()["status"] == "cancelled"
        else:
            leaves = asyncio.Event()

            async def send(_message):
                pass
            reading = _asgi(g, "one", sid, leaves, send, "stream" if how == "reader left" else "plain")
            while (rid := (await lease_of(g.world.org, sid))["owner"]) not in [e[2] for e in g.events]:
                await asyncio.sleep(0.01)
            leaves.set()
            await reading
        async with asyncio.timeout(3):
            await g.free(sid)
        while (await g.response(rid))["status"] != "cancelled":
            await asyncio.sleep(0.01)
        v = await gw._vertex_get(sid)
        assert (v["running_response_id"], v["status"]) == (rid, "cancelled") and await g.card(sid) == ("cancelled", rid)
        assert (await g.response(elsewhere))["status"] == "in_progress"
        two = (await g.accepted("two", sid))["id"]
        await g.ends_well(two, sid)
        assert sorted(g.launched()) == ["elsewhere", "two"]
    play(scenario)


@pytest.mark.parametrize("client", ["stays", "leaves"])
@pytest.mark.parametrize("way", WAYS)
def test_a_branch_whose_client_left_before_its_slot_is_never_prepared(play, monkeypatch, way, client):
    """Nobody has its answer yet, whichever way it was asked for: its new session, its key and its place in the queue
    are free again. One whose client stays is prepared and run."""
    async def scenario(g):
        _, first = await g.idle_session()
        g.one_slot()
        await g.running("elsewhere", None)
        prepared, waits, leaves, slot, held = [], asyncio.Event(), asyncio.Event(), gw._turn_slot, []

        async def source(*_a, **_k):
            return {"workspace": "space.a"}

        async def prepare(_info, target, org, member, backend, harness_id, *_a, **_k):
            prepared.append(target)
            await gw._resp_resolve_session(org, member, None, backend, harness_id=harness_id, new_sid=target,
                                           workspace="space.a")
            return []

        @contextlib.asynccontextmanager
        async def waiting(org, sid, **k):
            if REQUEST.get() == "branch" and not held:
                held.append(sid)
                waits.set()
            async with slot(org, sid, **k):
                yield
        monkeypatch.setattr(gw, "_branch_source", source)
        monkeypatch.setattr(gw, "_branch_prepare", prepare)
        monkeypatch.setattr(gw, "_turn_slot", waiting)
        told = []

        async def send(message):
            told.append(message)
        body = g.body
        g.body = lambda n, s, w="background", **k: {**body(n, s, w, **k), "previous_response_id": first, "branch": True,
                                                    "metadata": {"harness_id": g.world.a, "idempotency_key": "key"}}
        asked = _asgi(g, "branch", None, leaves, send, way)
        await waits.wait()
        g.body = body
        assert (await lease_of(g.world.org, held[0]))["expires"] > time.time()
        if client == "leaves":
            leaves.set()
            async with asyncio.timeout(3):
                await asked
            await g.free(held[0])
            assert await store.idem_get(g.world.org, gw._idem_sha("key")) is None
            assert await gw._vertex_get(held[0]) is None and [w for w in g.writes if w[0] == "branch"] == []
        g.runner.finish.set()
        await asked
        await g.accepted("two")
        await g.settle()
        assert prepared == ([] if client == "leaves" else held)
        expected = ["elsewhere", "two"] if client == "leaves" else ["branch", "elsewhere", "two"]
        assert sorted(g.launched()) == expected
        assert client == "leaves" or told[0]["status"] == 200
    play(scenario)


def test_a_stop_that_comes_with_the_slot_wins_and_leaves_the_slot_free(monkeypatch):
    async def scenario():
        monkeypatch.setattr(gw, "_tenant_sems", {})
        monkeypatch.setattr(gw, "_sems", {})
        monkeypatch.setattr(gw, "_CONC_ENV_TENANT", "1")
        monkeypatch.setattr(gw, "_CONC_ENV_GLOBAL", "1")
        lease, entered = gw._SessionLease(), []
        lease.org, lease.sid, lease.owner = "org", "hsess_x", "resp_x"

        async def waits():
            async with gw._turn_slot("org", "hsess_x", heartbeat=False, lease=lease):
                entered.append(1)
        async with gw._turn_slot("org", "hsess_other", heartbeat=False):
            t = asyncio.create_task(waits())
            await asyncio.sleep(0.05)
            lease.gone.set()                                  # and the slot is given up in the same step
        with pytest.raises(gw._TurnStopped):
            await t
        assert entered == []
        async with asyncio.timeout(1), gw._turn_slot("org", "hsess_next", heartbeat=False):
            pass
    asyncio.run(scenario())


@pytest.mark.parametrize("way", ["background", "stream"])
def test_a_server_that_shuts_down_gives_back_a_turn_that_never_got_its_slot(play, monkeypatch, way):
    async def scenario(g):
        sid, _ = await g.idle_session()
        gate = asyncio.Event()

        @contextlib.asynccontextmanager
        async def slot(*_a, **_k):
            gate.set()
            await asyncio.Event().wait()
            yield
        with monkeypatch.context() as m:
            m.setattr(gw, "_turn_slot", slot)
            asked = g.ask("one", sid, way=way)
            await gate.wait()
            m.setattr(gw, "_DRAIN_S", 0)
            await gw._drain_inflight()
            await asked
        assert (await lease_of(g.world.org, sid))["expires"] == 0 and g.runner.started == []
        await g.takes_another(sid)
    play(scenario)


# ── a cancel, and whatever comes late, stays with its own turn ───────────────────────────────────

@pytest.mark.parametrize("route", ["response", "session"])
@pytest.mark.parametrize("elapsed", [0, 9])
def test_stop_then_send_waits_for_the_cancelled_turns_checkpoint(play, monkeypatch, route, elapsed):
    async def scenario(g):
        sid, _ = await g.idle_session()
        _, old = await g.running("one", sid)
        saving, tried, resume = asyncio.Event(), asyncio.Event(), asyncio.Event()
        checkpoint, admit = gw._checkpoint, store.lease_admit

        async def save(*a, **kw):
            if kw.get("response_id") == old:
                saving.set()
                await resume.wait()
            return await checkpoint(*a, **kw)

        async def take(*a, **kw):
            got = await admit(*a, **kw)
            if REQUEST.get() == "two" and got["rejected"]:
                if elapsed and not tried.is_set():
                    # Advance only the gateway's clock while the save is pending. asyncio keeps real time.
                    clock = SimpleNamespace(**vars(time))
                    clock.monotonic = lambda: time.monotonic() + elapsed
                    monkeypatch.setattr(gw, "time", clock)
                tried.set()
            return got

        monkeypatch.setattr(gw, "_checkpoint", save)
        monkeypatch.setattr(store, "lease_admit", take)
        try:
            stop = await g.stop(f"/v1/responses/{old}/cancel" if route == "response" else f"/v1/sessions/{sid}/cancel")
            assert stop.status_code == 200
            await saving.wait()
            next_turn = g.ask("two", sid, "again")
            await tried.wait()
            assert g.launched() == ["one"] and await store.idem_get(g.world.org, gw._idem_sha("again")) is None
        finally:
            resume.set()
        answer = await next_turn
        assert answer.status_code == 200, answer.text
        await g.ends_well(answer.json()["id"], sid)
        assert g.launched() == ["one", "two"] and (await g.response(old))["status"] == "cancelled"
    play(scenario)


@pytest.mark.parametrize("recorded", ["turn", "key", "lost_latch"])
def test_a_lost_cancel_is_sent_again_only_to_the_cancelled_owner(play, monkeypatch, recorded):
    async def scenario(g):
        sid, _ = await g.idle_session()
        _, old = await g.running("one", sid)
        lost = []

        async def drop_cancel(path, *a, **kw):
            if path.endswith("/cancel"):
                lost.append(path)
                raise ConnectionError("cancel did not reach the runner")
            return await g.runner(path, *a, **kw)

        with monkeypatch.context() as m:
            m.setattr(gw, "_sandbox_json", drop_cancel)
            if recorded == "lost_latch":
                async def unavailable(*a, **kw):
                    raise ConnectionError("cancel could not be recorded")
                m.setattr(store, "resp_mark_terminal", unavailable)
            assert (await g.stop(f"/v1/responses/{old}/cancel")).json()["status"] == "cancelled"
            await g.settle()
            assert lost and not g.runner.cancelled and old not in gw._cancel_req
            lost.clear()
            await g.refused("session_busy", "lost again", sid)
            assert lost == [f"/turn/rt-{old}/cancel"] and g.launched() == ["one"]
        lease = await lease_of(g.world.org, sid)
        assert not lease["expires"] and lease["work"]["turn"] == f"rt-{old}"
        if recorded == "key":                 # the server went before recording the runner's id
            lease["work"] = {"key": f"{old}:c1", "at": time.time()}
            c = await store._container()
            await c.replace_item(lease["id"], lease, etag=lease["_etag"], match_condition=store._IF_MATCH)
            lease = await lease_of(g.world.org, sid)
        await g.refused("session_busy", "two", sid, "again")
        assert g.runner.cancelled == [("two", old)] and g.launched() == ["one"]
        assert await lease_of(g.world.org, sid) == lease
        assert await store.idem_get(g.world.org, gw._idem_sha("again")) is None
        new = await g.accepted("three", sid, "again")
        await g.ends_well(new["id"], sid)
        assert g.launched() == ["one", "three"] and g.runner.cancelled == [("two", old)]
    play(scenario)


def test_stop_wait_is_bounded_and_never_takes_a_fresh_lease(play, monkeypatch):
    async def scenario(g):
        sid, _ = await g.idle_session()
        org, rid = g.world.org, "resp_held"
        await store.lease_admit(org, sid, rid, 90, work={"turn": f"rt-{rid}", "at": time.time()})
        before = await lease_of(org, sid)
        monkeypatch.setattr(gw, "_STOP_DRAIN_S", 0.02)
        await g.refused("session_busy", "live", sid)
        assert not g.runner.cancelled
        await store.resp_mark_terminal(org, rid, "cancelled", 90)
        await g.refused("session_busy", "stopping", sid)
        assert g.runner.cancelled == [("stopping", rid)]
        assert not g.runner.started and await lease_of(org, sid) == before
    play(scenario)


async def _stop_during_a_poll(g, sid, route):
    # The turn can see the cancel flag and stop itself before the route reaches the runner.
    # Hold its poll until the runner has the route's cancel. Only its acknowledgement stays delayed.
    poll = g.runner.stalls["poll", "one"] = asyncio.Event()
    try:
        _, old = await g.running("one", sid)
        ack = g.runner.stalls["cancel", "stop"] = asyncio.Event()
        stop = g.stop(f"/v1/responses/{old}/cancel" if route == "response" else f"/v1/sessions/{sid}/cancel")
        while ("stop", old) not in g.runner.cancelled:
            assert not stop.done(), stop.result().text
            await asyncio.sleep(0.01)
        return old, ack, stop
    finally:
        poll.set()


@pytest.mark.parametrize("route", ["response", "session"])
def test_a_cancel_acknowledged_after_the_next_turn_began_leaves_that_turn_alone(play, route):
    async def scenario(g):
        sid, _ = await g.idle_session()
        old, ack, stop = await _stop_during_a_poll(g, sid, route)
        await g.free(sid)                                     # the turn has seen the cancel, ended and given the session back
        while (await g.response(old))["status"] != "cancelled":
            await asyncio.sleep(0.01)
        _, new = await g.running("two", sid)
        assert ("stop", old) in g.runner.cancelled and not stop.done()
        ack.set()
        assert (await stop).status_code == 200
        await g.is_running("two", new, sid)
        await g.ends_well(new, sid)
        assert (await g.response(old))["status"] == "cancelled"
    play(scenario)


@pytest.mark.parametrize("route", ["response", "session"])
def test_a_cancel_acknowledged_after_a_call_began_leaves_the_call_alone(play, route):
    """A call leaves the session's last response as it is, so that alone does not tell whose the session is."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        old, ack, stop = await _stop_during_a_poll(g, sid, route)
        await g.free(sid)
        while (await g.response(old))["status"] != "cancelled":
            await asyncio.sleep(0.01)
        assert ("stop", old) in g.runner.cancelled and not stop.done()
        await gw._realtime_card(sid, {"id": "call_x", "session_id": sid, "status": "live"})
        before, killed = await gw._vertex_get(sid), list(g.runner.cancelled)
        base = gw._prefix_from_vertex(sid, before)
        card = await gw._blob_get(gw._manifest_key(base), kb=gw.TRACE_KB)
        assert (before["status"], before["turn_lease"], json.loads(card)["call"]["live"]) == ("live", "call:call_x", True)
        told = len(g.events)
        ack.set()
        assert (await stop).status_code == 200 and g.events[told:] == []     # the lists would show the call as ended
        assert await gw._vertex_get(sid) == before and g.runner.cancelled == killed
        assert await gw._blob_get(gw._manifest_key(base), kb=gw.TRACE_KB) == card
        assert (await g.response(old))["status"] == "cancelled"
    play(scenario)


def test_a_cancel_reaches_the_response_it_names_and_no_other(play, monkeypatch):
    async def scenario(g):
        sid, first = await g.idle_session()
        _, one = await g.running("one", sid)
        assert (await g.stop(f"/v1/responses/{first}/cancel")).json()["status"] == "completed"       # long over
        await g.is_running("one", one, sid)
        for _ in range(2):
            assert (await g.stop(f"/v1/responses/{one}/cancel")).json()["status"] == "cancelled"
        await g.free(sid)
        await g.settle()
        # cancelled as it starts, before the runner has it: it never does
        restoring, restored = asyncio.Event(), asyncio.Event()

        async def restore(*_a, **_k):
            restoring.set()
            await restored.wait()
        with monkeypatch.context() as m:
            m.setattr(gw, "_hydrate", restore)
            two = (await g.accepted("two", sid))["id"]
            await restoring.wait()
            assert (await g.stop(f"/v1/responses/{one}/cancel")).json()["status"] == "cancelled"
            assert (await g.response(two))["status"] == "in_progress"
            assert (await g.stop(f"/v1/responses/{two}/cancel")).json()["status"] == "cancelled"
            restored.set()
            await g.settle()
        assert [n for n, *_ in g.runner.started] == ["one"] and (await g.response(two))["status"] == "cancelled"
        await g.takes_another(sid)
    play(scenario)


async def _taken_over(g, sid, old, monkeypatch):
    """A newer turn has the session of `old`, whose server stood still for longer than its lease and whose runner turn is
    gone."""
    g.runner.gone.add(old)
    with monkeypatch.context() as m:
        m.setattr(gw, "LEASE_FRESH_S", 0)
        _, new = await g.running("two", sid)
    return new


@pytest.mark.parametrize("found", ["done", "still running"])
def test_a_turn_that_wakes_after_its_session_was_taken_changes_nothing_of_the_newer_turn(play, monkeypatch, found):
    async def scenario(g):
        sid, _ = await g.idle_session()
        _, old = await g.running("one", sid)
        wakes = g.runner.stalls["poll", "one"] = asyncio.Event()
        await asyncio.sleep(0.05)
        new = await _taken_over(g, sid, old, monkeypatch)
        if found == "done":
            g.runner.cancelled.append(("elsewhere", old))     # its runner turn ended meanwhile
        before = list(g.writes)
        wakes.set()
        while (await g.response(old))["status"] == "in_progress":
            await asyncio.sleep(0.01)
        await g.is_running("two", new, sid)
        assert [w for w in g.writes[len(before):] if w[0] == "one" and w[2] == sid and w[1] == "upsert"] == []
        assert (await g.response(old))["status"] == "failed"
        await g.ends_well(new, sid)
    play(scenario)


def test_a_checkpoint_that_lands_late_is_not_the_newer_turns(play, monkeypatch):
    async def scenario(g):
        sid, _ = await g.idle_session()
        saving, saved = asyncio.Event(), asyncio.Event()

        async def relay(*_a, **_k):
            if REQUEST.get() != "one":
                return True, 3, "sha-two", "", ""
            saving.set()
            await saved.wait()
            return True, 3, "sha-one", "", ""
        monkeypatch.setattr(gw, "_checkpoint_relay", relay)
        _, old = await g.running("one", sid)
        g.runner.cancelled.append(("elsewhere", old))
        await saving.wait()
        new = await _taken_over(g, sid, old, monkeypatch)
        saved.set()
        while (await g.response(old))["status"] == "in_progress":
            await asyncio.sleep(0.01)
        assert (await gw._vertex_get(sid)).get("ws_sha", "") == ""
        await g.is_running("two", new, sid)
        await g.ends_well(new, sid)
        assert (await gw._vertex_get(sid))["ws_sha"] == "sha-two"
    play(scenario)


def test_a_server_that_wakes_to_find_its_turn_finished_by_another_says_nothing_more(play, monkeypatch):
    """The same response under a newer hold: its record, its events and its session are the other server's."""
    async def scenario(g):
        monkeypatch.setattr(gw, "POOL_ENDPOINT", "http://runner.invalid")
        sid, _ = await g.idle_session()
        _, rid = await g.running("one", sid)
        wakes = g.runner.stalls["poll", "one"] = asyncio.Event()
        await asyncio.sleep(0.05)

        async def adopt():
            REQUEST.set("other server")
            return await gw._adopt_orphan_turn(sid, g.world.org, await gw._vertex_get(sid))
        fence = (await g.lapsed(sid))["fence"]
        adopting = asyncio.create_task(adopt())
        while (await lease_of(g.world.org, sid))["fence"] == fence:
            await asyncio.sleep(0.01)
        g.runner.finish.set()
        assert await adopting is True
        seen, kept = len(g.events), await g.response(rid)
        assert kept["status"] == "completed"
        wakes.set()
        await g.settle()
        assert await g.response(rid) == kept and g.events[seen:] == []
        assert (await gw._vertex_get(sid))["status"] == "done" and g.runner.cancelled == []
        await g.takes_another(sid)
    play(scenario)


# ── a session whose server is gone: the runner is asked before another turn may have it ──────────

ANSWERS = {"does not answer": httpx.ConnectError("no route"), "is starting": httpx.Response(503, json={}),
           "says nothing of it": httpx.Response(200, json={}), "answers another question": httpx.Response(200, text="<html>"),
           "names no turn": httpx.Response(200, json={"deduplicated": True}),
           "names what is no turn": httpx.Response(200, json={"deduplicated": True, "turn_id": None, "done": "no"}),
           "does not say it is that one": httpx.Response(200, json={"deduplicated": "yes", "turn_id": "rt-resp_dead"}),
           "refuses for another reason": httpx.Response(400, json={"detail": "bad request"}),
           "is a proxy without a route": httpx.Response(400, text="proxy: unknown backend for this route"),
           "is a proxy that quotes it": httpx.Response(400, json={"detail": "proxy: unknown backend 'none' here"}),
           "refuses another backend": httpx.Response(400, json={"detail": "unknown backend 'claude' (one of [])"})}


@pytest.mark.parametrize("recorded", ["its turn on record", "only the key it was sent with"])
@pytest.mark.parametrize("runner", ["works on", "is done", "has no such turn", *ANSWERS])
def test_a_lapsed_lease_is_taken_only_once_the_runner_says_the_turn_is_over(play, runner, recorded):
    """Still running: 409. Can't be told: a 503 to be sent again. Both leave the lease as it was."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        work = {"turn": "rt-resp_dead"} if recorded == "its turn on record" else {"key": "resp_dead:c1"}
        await store.lease_admit(g.world.org, sid, "resp_dead", 90, work={**work, "at": time.time()})
        g.runner.started.append(("dead", "resp_dead", sid))
        await g.refused("session_busy", "at once", sid)       # its lease is still fresh: nobody is asked
        before = await g.lapsed(sid)
        if runner == "works on":
            await g.refused("session_busy", "two", sid, "key")
        elif runner in ANSWERS:
            g.runner.says = ANSWERS[runner]
            await g.unanswerable("two", sid, "key")
            g.runner.says = None
        if runner == "works on" or runner in ANSWERS:
            assert await lease_of(g.world.org, sid) == before and g.launched() == ["dead"]
            assert await store.idem_get(g.world.org, gw._idem_sha("key")) is None
            g.runner.gone.add("resp_dead")
        elif runner == "is done":
            g.runner.finish.set()
        else:
            g.runner.gone.add("resp_dead")
        await g.takes_another(sid)
        assert g.launched() == ["dead", "next"]
    play(scenario)


def test_the_runners_own_words_for_no_such_turn_are_understood(monkeypatch):
    """Read from the runner's source: worded otherwise, a session whose server died would answer 503 until it is swept."""
    src = (pathlib.Path(gw.__file__).parents[1] / "runner" / "server.py").read_text()
    said, = re.findall(r"""raise HTTPException\(400, f"(unknown backend [^"]*)"\)""", src)
    said = said.replace("{backend}", "none").replace("{sorted(BACKENDS)}", "['claude', 'codex']")
    assert "{" not in said

    async def answers(*_a, **_k):
        return httpx.Response(400, json={"detail": said})
    monkeypatch.setattr(gw, "_sandbox", answers)
    assert asyncio.run(gw._runner_turn_by_key("s", "resp_x:c1")) == ""


def test_a_lapsed_lease_whose_turn_was_never_sent_needs_no_runner(play):
    async def scenario(g):
        sid, _ = await g.idle_session()
        await store.lease_admit(g.world.org, sid, "resp_dead", 90)
        await g.lapsed(sid)
        g.runner.says = ANSWERS["does not answer"]
        await g.takes_another(sid)
    play(scenario)


def test_a_lapsed_lease_is_asked_about_for_as_long_as_its_turn_can_run(play):
    """Hours after its server went, the lease still says what the runner was sent."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        await store.lease_admit(g.world.org, sid, "resp_dead", gw.LEASE_TTL_S, keep_s=gw._sweep_cap_s(),
                                work={"turn": "rt-resp_dead", "at": time.time() - 7200})
        g.runner.started.append(("dead", "resp_dead", sid))
        c, d = await store._container(), await lease_of(g.world.org, sid)
        await c.replace_item(d["id"], {**d, "ts": time.time() - 7200}, etag=d["_etag"], match_condition=store._IF_MATCH)
        await g.refused("session_busy", "two", sid)
        await g.takes_another(sid)
        assert (await lease_of(g.world.org, sid))["ttl"] >= gw._sweep_cap_s()
    play(scenario)


def test_no_session_stays_shut_for_longer_than_a_turn_can_run(play):
    async def scenario(g):
        sid, _ = await g.idle_session()
        long_ago = time.time() - gw._sweep_cap_s() - 1
        await store.lease_admit(g.world.org, sid, "resp_dead", 90, work={"turn": "rt-resp_dead", "at": long_ago})
        await g.lapsed(sid)
        g.runner.says = ANSWERS["does not answer"]
        await g.takes_another(sid)
    play(scenario)


@pytest.mark.parametrize("says", ["over", "running"])
@pytest.mark.parametrize("meanwhile", ["renewed", "taken by another"])
def test_what_the_runner_said_counts_only_for_the_lease_it_was_asked_about(meanwhile, says):
    """The holder wakes and renews, or another takes the session, between the question and the answer."""
    async def scenario():
        org, sid = f"org-{uuid.uuid4().hex}", f"hsess{uuid.uuid4().hex}"
        old = (await store.lease_admit(org, sid, "resp_old", 90))["fence"]
        now = {}

        async def free(_lease):
            if not now:
                if meanwhile == "renewed":
                    await store.lease_renew(org, sid, "resp_old", old, 90, {"turn": "rt"})
                else:
                    await store.lease_admit(org, sid, "resp_other", 90, fresh_s=0)
                now.update(await lease_of(org, sid))
            return says == "over"
        c = await store._container()
        d = await lease_of(org, sid)
        await c.replace_item(d["id"], {**d, "ts": time.time() - 80}, etag=d["_etag"], match_condition=store._IF_MATCH)
        got = await store.lease_admit(org, sid, "resp_new", 90, free=free)
        assert got["rejected"] and not got["fence"] and await lease_of(org, sid) == now
    asyncio.run(scenario())


def test_a_hold_is_never_mistaken_for_a_later_one(own_store):
    """The lease's record expires with time, and the next one starts afresh: an old hold must not fit it."""
    async def scenario():
        org, sid = "org", "hsess"
        old = (await store.lease_admit(org, sid, "resp", 90))["fence"]
        await (await store._container()).delete_item(f"lease::{org}::{sid}")
        new = (await store.lease_admit(org, sid, "resp", 90))["fence"]
        assert new != old and not await store.lease_still_held(org, sid, old)
        assert (await store.lease_renew(org, sid, "resp", old, 90))["held"] is False
        await store.lease_release(org, sid, "resp", old)
        assert (await lease_of(org, sid))["expires"] > time.time()
        # nor a key's reservation for a later request's
        await store.idem_reserve(org, "sha", "resp_1", "h", 60)
        c = await store._container()
        read = c.read_item

        async def reserved_again(item, *a, **k):
            doc = await read(item, *a, **k)
            await c.delete_item(item)
            await c.create_item({**{k: v for k, v in doc.items() if k != "_etag"}, "resp_id": "resp_2"})
            return doc
        c.read_item = reserved_again
        await store.idem_release(org, "sha", "resp_1")
        del c.read_item
        assert (await store.idem_get(org, "sha"))["resp_id"] == "resp_2"
    asyncio.run(scenario())


# ── a server that dies in the middle of a turn, and the sweep that takes the turn over ───────────

def test_a_turn_whose_server_died_is_taken_over_once_and_run_once(play, monkeypatch):
    """The server of a running turn stands still for good. Two others sweep at once, each with a store client of its own:
    one adopts the turn, under a hold of its own, and nothing starts it again. What the first server does when it
    wakes after all changes nothing. (Simulated in one process: the servers share this gateway's memory.)"""
    async def scenario(g):
        import control_sqlite
        monkeypatch.setattr(gw, "POOL_ENDPOINT", "http://runner.invalid")
        sid, _ = await g.idle_session()
        _, rid = await g.running("one", sid)
        wakes = g.runner.stalls["poll", "one"] = asyncio.Event()
        await asyncio.sleep(0.05)
        old = await lease_of(g.world.org, sid)
        first = await store._container()

        async def sweep(name):
            REQUEST.set(name)
            return await gw._adopt_orphan_turn(sid, g.world.org, await gw._vertex_get(sid))
        assert await sweep("too early") is False              # its hold is fresh: it may well live
        assert (await lease_of(g.world.org, sid))["fence"] == old["fence"]
        await g.lapsed(sid)
        clients = {n: control_sqlite.SqliteContainer(first._path) for n in ("b", "c")}

        async def client():
            return clients.get(REQUEST.get(), first)
        monkeypatch.setattr(store, "_container", client)
        sweeps = [asyncio.create_task(sweep(n)) for n in clients]
        while (now := await lease_of(g.world.org, sid))["fence"] == old["fence"]:
            await asyncio.sleep(0.01)
        assert now["owner"] == rid and now["work"]["turn"] == f"rt-{rid}"
        await g.refused("session_busy", "two", sid)           # still that turn's session
        await store.lease_release(g.world.org, sid, rid, old["fence"])
        assert (await store.lease_renew(g.world.org, sid, rid, old["fence"], 90))["held"] is False
        assert (await lease_of(g.world.org, sid))["expires"] > time.time()
        g.runner.finish.set()
        assert sorted(await asyncio.gather(*sweeps)) == [False, True]
        kept = await g.response(rid)
        assert kept["status"] == "completed" and g.launched() == ["one"]
        wakes.set()
        await g.settle()
        assert await g.response(rid) == kept and g.runner.cancelled == []
        await g.takes_another(sid)
    play(scenario)


@pytest.mark.parametrize("runner", ["works on", "has no such turn", "does not answer"])
@pytest.mark.parametrize("lease_has", ["its turn", "only its key"])
def test_a_server_that_died_before_the_session_named_its_turn_is_recovered_from_the_lease(
        play, monkeypatch, lease_has, runner):
    """The agent was started and its turn is on the lease; the server went before it was on the session."""
    async def scenario(g):
        monkeypatch.setattr(gw, "POOL_ENDPOINT", "http://runner.invalid")
        put, renew, stopped, resume = store.resp_put_running, store.lease_renew, asyncio.Event(), asyncio.Event()

        async def stands_still(*a, **k):
            if REQUEST.get() == "one":
                stopped.set()
                await resume.wait()
            return await put(*a, **k)

        async def renews(*a, **k):
            if REQUEST.get() == "one" and stopped.is_set():
                await resume.wait()
            return await renew(*a, **k)
        monkeypatch.setattr(store, "resp_put_running", stands_still)
        monkeypatch.setattr(store, "lease_renew", renews)
        g.runner.stalls["server", "one"] = resume
        a = await g.accepted("one")
        rid, sid = a["id"], a["metadata"]["session_id"]
        await stopped.wait()
        row, c = await g.lapsed(sid), await store._container()
        assert row["work"]["turn"] == f"rt-{rid}" and (await gw._vertex_get(sid))["runner_turn_id"] == ""
        if lease_has == "only its key":
            work = {"key": f"{rid}:c1", "at": row["work"]["at"]}
            row = {**row, "work": work}
            await c.replace_item(row["id"], row, etag=row["_etag"], match_condition=store._IF_MATCH)
        if runner == "has no such turn":
            g.runner.gone.add(rid)
        elif runner == "does not answer":
            g.runner.says = ANSWERS["does not answer"]

        async def sweep():
            REQUEST.set("sweep")
            with monkeypatch.context() as m:
                m.setattr(gw, "_RECONCILE_STALE_S", 0)
                await gw._reconcile_session({**await gw._vertex_get(sid), "id": sid})
            return await gw._vertex_get(sid)
        before = await gw._vertex_get(sid)
        v = await asyncio.create_task(sweep())
        if runner == "works on" or lease_has == "its turn":
            assert (v["status"], v["runner_turn_id"]) == ("running", f"rt-{rid}")      # on record; asked about next
            if runner == "does not answer":
                assert (await asyncio.create_task(sweep()))["status"] == "running"
        elif runner == "does not answer":
            assert v == before                                 # can't be told: nothing is said of it
        if runner == "has no such turn":
            v = await asyncio.create_task(sweep())
            assert (v["status"], v["end_reason"]) == ("failed", "interrupted")
        elif runner == "works on":
            await asyncio.create_task(sweep())
            while (now := await lease_of(g.world.org, sid))["fence"] == row["fence"]:
                await asyncio.sleep(0.01)
            assert now["owner"] == rid
            await g.refused("session_busy", "two", sid)
            g.runner.finish.set()
            while (await g.response(rid))["status"] == "in_progress":
                await asyncio.sleep(0.01)
            assert (await g.response(rid))["status"] == "completed"
        assert g.launched() == ["one"]
        g.runner.says = None
        resume.set()
        g.runner.finish.set()
        await g.settle()
        await g.takes_another(sid)
        assert g.launched() == ["one", "next"]
    play(scenario)


@pytest.mark.parametrize("stage", ["reads", "connects", "before the agent"])
def test_a_turn_that_wakes_after_its_session_was_taken_never_starts_the_agent(play, monkeypatch, stage):
    """It stood still after its last look at the lease: it looks again directly before each start."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        entered, resume = asyncio.Event(), asyncio.Event()
        name = {"reads": "_harness_plugins", "connects": "_get_connection", "before the agent": "_past_cap_stand_down"}[stage]
        real = getattr(gw, name)

        async def slow(*a, **k):
            if REQUEST.get() == "one":
                entered.set()
                await resume.wait()
            return await real(*a, **k)
        monkeypatch.setattr(gw, name, slow)
        monkeypatch.setattr(gw, "LEASE_RENEW_EVERY", 1000)
        old = (await g.accepted("one", sid))["id"]
        await entered.wait()
        await g.lapsed(sid)
        _, new = await g.running("two", sid)
        resume.set()
        while (await g.response(old))["status"] == "in_progress":
            await asyncio.sleep(0.01)
        await g.is_running("two", new, sid)
        await g.ends_well(new, sid)
        assert g.launched() == ["two"]
    play(scenario)


@pytest.mark.parametrize("ends", ["taken", "unsure", "cancelled"])
def test_the_tries_to_start_the_agent_stop_when_the_turn_may_not_start(monkeypatch, ends):
    """A start is tried again for minutes: what allowed the first try is asked before every one."""
    asked, sent = [], []

    async def before():
        asked.append(1)
        if len(asked) == 3:
            raise {"taken": gw._SessionTaken(False), "unsure": gw._SessionUnsure("x"), "cancelled": gw._TurnStopped()}[ends]

    async def sandbox(*a, **k):
        sent.append(1)
        return httpx.Response(503)
    monkeypatch.setattr(gw, "_sandbox", sandbox)
    with pytest.raises((gw._SessionTaken, gw._SessionUnsure, gw._TurnStopped)):
        asyncio.run(gw._sandbox_json("/turn", "s", base=0, before=before))
    assert len(sent) == 2


def test_no_agent_is_started_while_the_hold_cannot_be_renewed(play, monkeypatch):
    async def scenario(g):
        sid, _ = await g.idle_session()
        renew, away = store.lease_renew, []

        async def renewed(org, s, owner, fence, ttl, work=None):
            if (work or {}).get("key") or away:
                away.append(1)
                return {"held": None, "owner": ""}
            return await renew(org, s, owner, fence, ttl, work)
        real_sleep = asyncio.sleep
        with monkeypatch.context() as m:
            m.setattr(store, "lease_renew", renewed)
            m.setattr(gw.asyncio, "sleep", lambda s, *a: real_sleep(min(s, 0.02)))
            rid = (await g.accepted("one", sid))["id"]
            while (await g.response(rid))["status"] == "in_progress":
                await real_sleep(0.01)
            await g.settle()
        assert away and g.runner.started == [] and (await g.response(rid))["status"] == "failed"
        await g.takes_another(sid)
    play(scenario)


# ── a request that is cut before its turn begins takes back what it wrote, and nothing else ──────

CUTS = {"as it takes the session": ("control_store", "lease_admit"), "as its key is reserved": ("control_store", "idem_reserve"),
        "as the session is marked": ("_SessionLease", "stamp"), "as its record is written": ("", "_resp_put")}


@pytest.mark.parametrize("landed", [False, True], ids=["not written", "written"])
@pytest.mark.parametrize("where", CUTS)
def test_a_request_cut_before_its_turn_begins_leaves_the_session_as_it_was(play, monkeypatch, where, landed):
    async def scenario(g):
        sid, first = await g.idle_session()
        at, name = CUTS[where]
        owner = getattr(gw, at) if at else gw
        real, entered = getattr(owner, name), asyncio.Event()

        async def slow(*a, **k):
            if REQUEST.get() != "one":
                return await real(*a, **k)
            if landed:
                await real(*a, **k)
            entered.set()
            await asyncio.Event().wait()
        with monkeypatch.context() as m:
            m.setattr(owner, name, slow)
            asked = g.ask("one", sid, "key")
            await entered.wait()
            asked.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await asked
            await g.settle()
        assert g.runner.started == []
        held = await store.idem_get(g.world.org, gw._idem_sha("key"))
        on_record = where == "as its record is written" and landed
        # the session says what its last turn on record came to
        assert (await gw._vertex_get(sid))["status"] == ("failed" if on_record else "done")
        if on_record:
            # already what the key is answered with: it stays, ended
            again = await g.ask("one", sid, "key")
            assert again.json()["id"] == held["resp_id"] and again.json()["status"] == "failed"
        else:
            assert held is None
        if where != "as it takes the session" or not landed:
            assert (await lease_of(g.world.org, sid))["expires"] == 0
        else:
            await g.lapsed(sid)                               # nobody knew it was written: it lapses, and nothing was sent
        await g.takes_another(sid)
    play(scenario)


def test_a_session_that_cannot_be_marked_as_the_turns_runs_nothing(play, monkeypatch):
    async def scenario(g):
        sid, _ = await g.idle_session()

        async def no(self, props):
            return False
        with monkeypatch.context() as m:
            m.setattr(gw._SessionLease, "stamp", no)
            r = await g.ask("one", sid, "key")
        assert r.status_code == 503 and int(r.headers["Retry-After"]) > 0
        assert g.runner.started == [] and await store.idem_get(g.world.org, gw._idem_sha("key")) is None
        await g.takes_another(sid)
    play(scenario)


def test_a_call_made_without_a_lease_of_its_own_gives_the_session_back_too(play):
    async def scenario(g):
        sid, _ = await g.idle_session()
        g.runner.finish.set()

        async def called():
            REQUEST.set("one")
            request = gw.Request({"type": "http", "headers": [(b"authorization", b"Bearer a")]})
            return await gw.create_response(gw.CreateResponseBody(**g.body("one", sid, "plain")), request)
        assert (await asyncio.create_task(called()))["status"] == "completed"
        assert (await lease_of(g.world.org, sid))["expires"] == 0
    play(scenario)


# ── what an older turn publishes or saves late ───────────────────────────────────────────────────

@pytest.mark.parametrize("newer", ["runs", "has ended"])
def test_a_card_written_late_is_not_what_the_lists_show(play, monkeypatch, newer):
    async def scenario(g):
        sid, _ = await g.idle_session()
        entered, resume, put = asyncio.Event(), asyncio.Event(), gw._trace_put
        # Hold the first poll until Stop starts writing the card. Otherwise the turn can
        # finish on the cancel flag first, leaving Stop no live turn to write a card for.
        g.runner.stalls["poll", "one"] = entered
        _, old = await g.running("one", sid)

        async def slow(key, data):
            if REQUEST.get() == "stop" and "/idx" in key:
                entered.set()
                await resume.wait()
            return await put(key, data)
        monkeypatch.setattr(gw, "_trace_put", slow)
        stop = g.stop(f"/v1/responses/{old}/cancel")
        try:
            await entered.wait()
            await g.free(sid)
            _, new = await g.running("two", sid)
            if newer == "has ended":
                g.runner.finish.set()
                await g.free(sid)
                while (await g.response(new))["status"] == "in_progress":
                    await asyncio.sleep(0.01)
        finally:
            resume.set()
        assert (await stop).status_code == 200
        assert await g.card(sid) == (("running", new) if newer == "runs" else ("done", new))
        for item in [x["file_id"] for x in await gw._blob_list_all(f"{g.world.org}/idx")]:
            m = json.loads(await gw._blob_get(item, kb=gw.TRACE_KB))
            assert m["session_id"] != sid or m["last_response_id"] == new, item
        if newer == "runs":
            await g.ends_well(new, sid)
    play(scenario)


def test_a_call_and_a_typed_turn_leave_each_others_session_and_card_alone(play, monkeypatch):
    """What a turn publishes late after a call began, and what a call says of its end after a turn began."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        call = {"id": "call_x", "session_id": sid, "status": "live"}

        async def calls():
            m = json.loads(await gw._blob_get(gw._manifest_key(gw._prefix_from_vertex(sid, await gw._vertex_get(sid))),
                                              kb=gw.TRACE_KB))
            return (m.get("call") or {}).get("live"), m["status"]
        v = await gw._vertex_get(sid)
        base = gw._prefix_from_vertex(sid, v)
        late = json.loads(await gw._blob_get(gw._manifest_key(base), kb=gw.TRACE_KB))
        await gw._realtime_card(sid, call)
        assert await calls() == (True, "running")
        await gw._index_manifest(base, late, turn=v["turn_lease"])         # the turn before the call
        assert await calls() == (True, "running")
        await gw._realtime_card(sid, {**call, "status": "ended"})
        assert await calls() == (False, "completed") and (await gw._vertex_get(sid))["status"] == "done"
        _, rid = await g.running("one", sid)
        await gw._realtime_card(sid, {**call, "status": "ended"})           # the call's end, said again late
        await g.is_running("one", rid, sid)
        await g.ends_well(rid, sid)
    play(scenario)


def _saves(g, monkeypatch, content):
    """The gateway's own save and restore, over a runner whose workspace is `content()`: what was restored to it."""
    restored = []

    class Relay:
        async def get(self, *_a, **_k):
            return httpx.Response(200, content=content())

        async def request(self, *_a, content=b"", **_k):
            restored.append(content)
            return httpx.Response(200, json={})
    monkeypatch.setattr(gw, "_checkpoint_relay", CHECKPOINT_RELAY)
    monkeypatch.setattr(gw, "_blob_streaming", lambda: False)
    monkeypatch.setattr(gw, "_relay_client", lambda: Relay())
    return restored


def test_a_workspace_saved_late_never_replaces_the_newer_turns(play, monkeypatch):
    async def scenario(g):
        sid, _ = await g.idle_session()
        saving, resume, put = asyncio.Event(), asyncio.Event(), gw.BACKING.blob.put
        restored = _saves(g, monkeypatch, lambda: REQUEST.get().encode())

        async def slow(kb, key, data):
            if data == b"one":
                saving.set()
                await resume.wait()
            return await put(kb, key, data)
        monkeypatch.setattr(gw.BACKING.blob, "put", slow)
        _, old = await g.running("one", sid)
        g.runner.cancelled.append(("elsewhere", old))
        await saving.wait()
        await _taken_over(g, sid, old, monkeypatch)
        g.runner.finish.set()
        await g.free(sid)

        async def saved():
            v = await gw._vertex_get(sid)
            data = await gw._blob_get(await gw._ws_blob_now(sid))
            assert v["ws_sha"] == hashlib.sha256(data).hexdigest()
            await gw._hydrate_relay(sid, None)
            return data, restored[-1]
        assert await saved() == (b"two", b"two")
        resume.set()
        await g.settle()
        assert await saved() == (b"two", b"two")
        kept = [x["file_id"] for x in await gw._blob_list_all(f"sessions/{sid}/", kb=gw.BLOB_KB)]
        assert kept == [await gw._ws_blob_now(sid)], "the late save is still stored"
    play(scenario)


CALL = {"id": "call_x", "session_id": "", "status": "live", "rt_workspace_changed": "1", "rt_shell": "1"}


async def _call_ended(g, sid):
    """A call of the session that changed its files, over and not saved yet."""
    call = {**CALL, "session_id": sid, "tenant": g.world.org}
    await gw._realtime_card(sid, call)
    await gw._realtime_card(sid, {**call, "status": "ended"})
    return {**call, "status": "ended"}


def _slow_put(g, monkeypatch, data):
    """The store takes its time over a save of `data`: (it has begun, let it go on)."""
    saving, resume, put = asyncio.Event(), asyncio.Event(), gw.BACKING.blob.put
    g.runner.stalls["put", str(data)] = resume

    async def slow(kb, key, content):
        if content == data:
            saving.set()
            await resume.wait()
        return await put(kb, key, content)
    monkeypatch.setattr(gw.BACKING.blob, "put", slow)
    return saving, resume


@pytest.mark.parametrize("save", ["at the call's end", "at the end of its turn"])
def test_a_calls_files_are_saved_before_a_typed_turn_can_have_the_session(play, monkeypatch, save):
    """The runner takes the files as saved once it has packed them. A typed turn accepted before the save counts would
    have the save before it restored over them, so it is told the task is busy, and then starts from the call's files."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        restored = _saves(g, monkeypatch, lambda: REQUEST.get().encode())
        saving, resume = _slow_put(g, monkeypatch, b"voice")
        ended = await _call_ended(g, sid)
        kept = {}

        async def saves():
            REQUEST.set("voice")
            if save == "at the call's end":
                await gw._realtime_workspace("call_x", ended)
            else:
                kept.update(tenant=g.world.org)
                await gw._realtime_checkpoint("call_x", sid, kept, "resp_said")
        voice = asyncio.create_task(saves())
        await saving.wait()
        await g.refused("session_busy", "typed", sid)
        resume.set()
        await voice
        assert await gw._blob_get(await gw._ws_blob_now(sid)) == b"voice"
        assert save == "at the call's end" or kept["checkpointed"] is True
        await gw._hydrate_relay(sid, None)
        assert restored[-1] == b"voice"
        await g.takes_another(sid)
        assert await gw._blob_get(await gw._ws_blob_now(sid)) == b"next"
    play(scenario)


@pytest.mark.parametrize("late", ["it stood still while saving", "it comes to it afterwards"])
def test_a_calls_files_saved_late_never_replace_a_typed_turns(play, monkeypatch, late):
    async def scenario(g):
        sid, _ = await g.idle_session()
        packed = []
        restored = _saves(g, monkeypatch, lambda: packed.append(REQUEST.get()) or REQUEST.get().encode())
        saving, resume = _slow_put(g, monkeypatch, b"voice")
        ended = await _call_ended(g, sid)

        async def saves():
            REQUEST.set("voice")
            with pytest.raises(RuntimeError, match="later turn"):      # not said to be kept
                await gw._realtime_workspace("call_x", ended)
        if late == "it stood still while saving":
            voice = asyncio.create_task(saves())
            await saving.wait()
        with monkeypatch.context() as m:
            m.setattr(gw, "LEASE_FRESH_S", 0)                 # the hold of a server that stood still lapsed
            _, rid = await g.running("typed", sid)
        g.runner.finish.set()
        await g.free(sid)
        key = await gw._ws_blob_now(sid)
        assert await gw._blob_get(key) == b"typed"
        resume.set()
        if late != "it stood still while saving":
            voice = asyncio.create_task(saves())
        await voice
        assert await gw._ws_blob_now(sid) == key and await gw._blob_get(key) == b"typed"
        await gw._hydrate_relay(sid, None)
        assert restored[-1] == b"typed" and packed.count("voice") == (late == "it stood still while saving")
        assert [x["file_id"] for x in await gw._blob_list_all(f"sessions/{sid}/", kb=gw.BLOB_KB)] == [key]
        await g.settle()
        await g.takes_another(sid)
    play(scenario)


@pytest.mark.parametrize("typed", ["is cancelled", "completes"])
@pytest.mark.parametrize("end", ["in time", "late"])
def test_a_calls_end_never_changes_how_the_typed_turn_after_it_ended(play, end, typed):
    async def scenario(g):
        sid, _ = await g.idle_session()
        call = {**CALL, "tenant": g.world.org, "session_id": sid}
        await gw._realtime_card(sid, call)
        if end == "in time":
            await gw._realtime_card(sid, {**call, "status": "ended"})
            assert (await gw._vertex_get(sid))["status"] == "done"
        _, rid = await g.running("typed", sid)
        if typed == "is cancelled":
            assert (await g.stop(f"/v1/responses/{rid}/cancel")).status_code == 200
        g.runner.finish.set()
        await g.free(sid)
        await g.settle()
        before = await gw._vertex_get(sid)
        card = gw._manifest_key(gw._prefix_from_vertex(sid, before))
        shown = await gw._blob_get(card, kb=gw.TRACE_KB)
        assert before["status"] == ("cancelled" if typed == "is cancelled" else "done")
        if end == "late":
            await gw._realtime_card(sid, {**call, "status": "ended"})
        assert await gw._vertex_get(sid) == before and await gw._blob_get(card, kb=gw.TRACE_KB) == shown
        await g.takes_another(sid)
    play(scenario)


def test_the_end_of_a_call_placed_before_calls_had_a_mark_is_still_written(play):
    """The session carries the mark of the typed turn before that call, and would say "live" for good."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        assert (await gw._vertex_get(sid))["turn_lease"]
        await gw._vertex_upsert(sid, {"status": "live", "rt_call": "call_x"})
        await gw._realtime_card(sid, {**CALL, "tenant": g.world.org, "session_id": sid, "status": "ended"})
        assert (await gw._vertex_get(sid))["status"] == "done"
        await g.takes_another(sid)
    play(scenario)


@pytest.mark.parametrize("first_write", ["lands", "fails"])
def test_a_calls_files_count_as_saved_only_once_the_session_names_them(play, monkeypatch, first_write):
    """The files are stored, and the write that makes them the session's fails: the call's end saves them again."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        call = {**CALL, "tenant": g.world.org, "session_id": sid}
        await gw._realtime_card(sid, call)
        st = {"ran": 1, "saved": 0, "lock": asyncio.Lock()}
        monkeypatch.setitem(gw._CALL_SHELL, "call_x", st)
        _saves(g, monkeypatch, lambda: b"voice")
        write, named = gw.BACKING.graph.update_if, []

        async def writes(label, target, was, props):
            if target == sid and "ws_key" in props:
                named.append(props["ws_key"])
                if first_write == "fails" and len(named) == 1:
                    raise OSError("away")
            return await write(label, target, was, props)
        monkeypatch.setattr(gw.BACKING.graph, "update_if", writes)
        ran = [{"type": "function_call", "name": gw.call_shell.TOOL}]
        _, point = await gw._realtime_turn_end("call_x", call, sid, "resp_said", ran, None)
        landed = first_write == "lands"
        assert st["saved"] == int(landed) and ((await gw._vertex_get(sid)).get("ws_key") == named[0]) is landed
        assert landed or point is None                      # no reply can be branched from files nobody can read
        await gw._realtime_card(sid, {**call, "status": "ended"})
        await gw._realtime_workspace("call_x", {**call, "status": "ended"})
        assert len(named) == (1 if landed else 2)           # what was saved is not saved again
        assert await gw._ws_blob_now(sid) == named[-1] and await gw._blob_get(named[-1]) == b"voice"
        await g.takes_another(sid)
    play(scenario)


def test_a_typed_turns_files_saved_late_never_replace_a_calls(play, monkeypatch):
    async def scenario(g):
        sid, _ = await g.idle_session()
        _saves(g, monkeypatch, lambda: REQUEST.get().encode())
        saving, resume = _slow_put(g, monkeypatch, b"one")
        _, old = await g.running("one", sid)
        g.runner.cancelled.append(("elsewhere", old))
        await saving.wait()

        async def calls():
            REQUEST.set("voice")
            with monkeypatch.context() as m:
                m.setattr(gw, "LEASE_FRESH_S", 0)
                await gw._realtime_workspace("call_x", await _call_ended(g, sid))
        await asyncio.create_task(calls())
        key = await gw._ws_blob_now(sid)
        assert await gw._blob_get(key) == b"voice"
        resume.set()
        await g.settle()
        assert await gw._ws_blob_now(sid) == key and await gw._blob_get(key) == b"voice"
        assert (await gw._vertex_get(sid))["turn_lease"] == "call:call_x"
        await g.takes_another(sid)
    play(scenario)


@pytest.mark.parametrize("move", [False, True])
def test_a_file_change_cannot_displace_a_live_calls_lapsed_save(play, monkeypatch, move):
    """A lease can lapse while the call is saving. It still needs its mark for the next save."""
    from test_session_file_changes import _files, _tar

    async def scenario(g):
        data = _tar({"x": b"first"})
        _saves(g, monkeypatch, lambda: data)
        sid, _ = await g.idle_session()
        ws = gw.backing.CheckpointWorkspaceFiles(gw.BACKING.blob, gw.BLOB_KB, gw._ws_blob, gw._checkpoint_rewritten)
        ws.key_now = gw._ws_blob_now
        monkeypatch.setattr(gw.BACKING, "workspace", ws)
        call = {**CALL, "tenant": g.world.org, "session_id": sid}
        await gw._realtime_card(sid, call)

        async def change():
            path = f"/v1/sessions/{sid}/files/x"
            return await g.api.post(path + ":move", json={"to": "y"}) if move else await g.api.delete(path)

        data = _tar({"x": b"voice"})
        saving, resume = _slow_put(g, monkeypatch, data)
        voice = asyncio.create_task(gw._realtime_checkpoint("call_x", sid, {"tenant": g.world.org}))
        try:
            await saving.wait()
            before = await g.lapsed(sid)
            refused = await change()
            assert refused.status_code == 409 and refused.json()["error"]["code"] == "session_busy", refused.text
            assert await lease_of(g.world.org, sid) == before
        finally:
            resume.set()
            await voice
        data = _tar({"x": b"last", "other": b"kept"})
        ended = {**call, "status": "ended"}
        await gw._realtime_card(sid, ended)
        await gw._realtime_workspace("call_x", ended)
        assert _files(await gw._blob_get(await gw._ws_blob_now(sid)))["x"] == b"last"
        assert (await change()).status_code == 200
        assert _files(await gw._blob_get(await gw._ws_blob_now(sid))) == {"other": b"kept", **({"y": b"last"} if move else {})}
    play(scenario)


@pytest.mark.parametrize("move", [False, True])
@pytest.mark.parametrize("lapsed", [False, True])
def test_file_removal_and_the_last_save_cannot_overlap(play, monkeypatch, move, lapsed):
    """The turn says done before its checkpoint lands. A file change must wait for the lease, and a
    start on another gateway must not race the change either."""
    from test_session_file_changes import _files, _tar

    async def scenario(g):
        data = _tar({"x": b"first", "other": b"keep"})
        _saves(g, monkeypatch, lambda: data)
        sid, _ = await g.idle_session()
        old = await gw._ws_blob_now(sid)
        ws = gw.backing.CheckpointWorkspaceFiles(gw.BACKING.blob, gw.BLOB_KB, gw._ws_blob, gw._checkpoint_rewritten)
        ws.key_now = gw._ws_blob_now
        monkeypatch.setattr(gw.BACKING, "workspace", ws)

        async def change():
            path = f"/v1/sessions/{sid}/files/x"
            return await g.api.post(path + ":move", json={"to": "y"}) if move else await g.api.delete(path)

        data = _tar({"x": b"last", "other": b"keep"})
        saving, publish = _slow_put(g, monkeypatch, data)
        g.runner.finish.set()
        last = (await g.accepted("last", sid))["id"]
        await saving.wait()
        try:
            assert (await gw._vertex_get(sid))["status"] == "done"
            if lapsed:
                g.runner.gone.add(last)
                async def says_nothing(*a, **kw):
                    return {}
                with monkeypatch.context() as m:        # a server that is gone renews nothing meanwhile
                    m.setattr(store, "lease_renew", says_nothing)
                    await g.lapsed(sid)
                    changed = await change()
                assert changed.status_code == 200, changed.text
            else:
                before = await lease_of(g.world.org, sid)
                refused = await change()
                assert refused.status_code == 409 and refused.json()["error"]["code"] == "session_busy", refused.text
                assert await lease_of(g.world.org, sid) == before
                assert _files(await gw._blob_get(old))["x"] == b"first"
        finally:
            publish.set()
        await g.settle()
        if lapsed:
            assert await gw._ws_blob_now(sid) == old
            assert _files(await gw._blob_get(old)) == {"other": b"keep", **({"y": b"first"} if move else {})}
            await g.takes_another(sid)
            return
        assert await gw._ws_blob_now(sid) != old

        retire = gw._retire_old_saves

        async def while_changing(*a, **kw):
            await g.refused("session_busy", "during change", sid)
            return await retire(*a, **kw)
        monkeypatch.setattr(gw, "_retire_old_saves", while_changing)
        changed = await change()
        assert changed.status_code == 200, changed.text
        assert await gw._blob_get(old) is None
        current = _files(await gw._blob_get(await gw._ws_blob_now(sid)))
        assert current == {"other": b"keep", **({"y": b"last"} if move else {})}
        await g.takes_another(sid)
    play(scenario)


def test_the_saves_of_a_session_replace_each_other_and_go_with_it(play, monkeypatch):
    """A session last saved at the one place every save used to go is restored from there, until its next save."""
    async def scenario(g):
        sid, _ = await g.idle_session()
        text = [b"older"]
        restored = _saves(g, monkeypatch, lambda: text[0])
        await gw._blob_put(gw._ws_blob(sid), b"from before")
        await gw._hydrate_relay(sid, None)
        assert restored == [b"from before"]
        g.runner.finish.set()
        for n in range(4):
            text[0] = f"save {n}".encode()
            await g.accepted(f"turn {n}", sid)
            await g.settle()
        await gw._hydrate_relay(sid, None)
        assert restored[-1] == b"save 3"
        left = await gw._blob_list_all(f"sessions/{sid}/saves/", kb=gw.BLOB_KB)
        assert len(left) == 2                                 # the one that counts, and the one before it for its readers
        await gw._session_purge(sid, await gw._vertex_get(sid))
        assert await gw._blob_list_all(f"sessions/{sid}/", kb=gw.BLOB_KB) == []
        assert [x for x in await gw._blob_list_all(f"{g.world.org}/") if sid in x["file_id"]] == []
    play(scenario)


def test_session_detail_keeps_the_lease_and_workspace_keys_private(play):
    async def scenario(g):
        sid, _ = await g.idle_session()
        private = {"turn_lease": "internal-turn", "ws_key": "current-save", "ws_key_before": "previous-save"}
        await gw._vertex_upsert(sid, private)
        stored = await gw._vertex_get(sid)
        assert all(stored[k] == value for k, value in private.items())

        detail = await g.api.get(f"/v1/sessions/{sid}")
        assert detail.status_code == 200 and detail.json()["session_id"] == sid
        assert detail.json()["status"] == stored["status"]
        assert private.keys().isdisjoint(detail.json())
    play(scenario)
