"""The task tools of the public MCP endpoint (#916)."""
from __future__ import annotations

import asyncio
import json
import time
import uuid

import httpx
import pytest
from fastapi import HTTPException
from test_mcp_harness_tools import (LEAK, LEGACY, MODERN, call, client, gw, ok, refused, rest, rpc,  # noqa: F401
                                    world)  # (client and world are fixtures)

UNKNOWN = "resp_" + "0" * 32


def test_task_get_reads_the_task_rest_reads(client, world):
    rid, sid = f"resp_{uuid.uuid4().hex}", f"hsess{uuid.uuid4().hex}"

    async def running_task():
        await gw._vertex_upsert(sid, {"tenant": world.org, "workspace": "space.a", "harness_id": world.a,
                                      "status": "running", "heartbeat": str(time.time())})
        await gw._resp_put(rid, {"id": rid, "status": "running", "_org": world.org, "_session_id": sid,
                                 "output": [], "metadata": {"session_id": sid}},
                           world.org, sid, None, "running", time.time(), True)
    asyncio.run(running_task())

    # controls: REST reads this task, and this key's MCP calls work
    answer = rest(client, f"/v1/responses/{rid}")
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "in_progress"
    assert ok(client, "harness_get", {"harness_id": world.a})["id"] == world.a

    task = ok(client, "task_get", {"response_id": rid})
    assert task["response_id"] == rid
    assert task["session_id"] == sid
    assert task["status"] == "in_progress"


def _stored(world, status="completed", **fields) -> tuple[str, str]:
    """A response of a session in space.a, as the store keeps it."""
    rid, sid = f"resp_{uuid.uuid4().hex}", f"hsess{uuid.uuid4().hex}"
    record = {"id": rid, "status": status, "_org": world.org, "_session_id": sid, "output": [],
              "metadata": {"session_id": sid}, **fields}

    async def put():
        await gw._vertex_upsert(sid, {"tenant": world.org, "workspace": "space.a", "harness_id": world.a,
                                      "status": "running", "heartbeat": str(time.time())})
        await gw._resp_put(rid, record, world.org, sid, None, status, time.time(), True)
    asyncio.run(put())
    return rid, sid


@pytest.fixture
def lookups(world, monkeypatch):
    """Every credential looked up, in order."""
    seen, real = [], gw._key_principal

    async def counted(token):
        seen.append(token)
        return await real(token)
    monkeypatch.setattr(gw, "_key_principal", counted)
    return seen


@pytest.mark.parametrize("version", [MODERN, LEGACY])
def test_task_get_is_listed(client, version):
    tools = {t["name"]: t for t in client.post("/v1/mcp", **rpc("tools/list", version=version)).json()["result"]["tools"]}
    assert tools["task_get"]["annotations"] == {"readOnlyHint": True}
    assert tools["task_get"]["inputSchema"]["required"] == ["response_id"]
    assert tools["task_get"]["inputSchema"]["additionalProperties"] is False


@pytest.mark.parametrize("version", [MODERN, LEGACY])
def test_only_the_named_fields_leave_and_the_caller_is_looked_up_once(client, world, lookups, version):
    rid, sid = _stored(world, _input=LEAK, connection=LEAK, added_later=LEAK, error={"message": LEAK},
                       output=[{"type": "function_call", "arguments": LEAK}],
                       metadata={"session_id": None, "added_later": LEAK})
    answer = call(client, "task_get", {"response_id": rid}, version=version)
    assert answer.json()["result"]["structuredContent"] == {"response_id": rid, "session_id": None, "status": "completed"}
    assert LEAK not in answer.text and sid not in answer.text
    assert lookups == ["a"]


def test_rest_still_signs_in_its_own_caller(client, world, lookups, monkeypatch):
    rid, _ = _stored(world)
    path = f"/v1/responses/{rid}"
    assert rest(client, path).status_code == 200 and lookups == ["a"]
    assert client.get(path).status_code == 401
    assert rest(client, path, "nobody").status_code == 401
    monkeypatch.setattr(gw, "INTERNAL_KEY", "console-key")
    internal = {"X-Harness-Internal": "console-key"}
    assert client.get(path, headers={**internal, "X-Harness-Org": world.org}).status_code == 200
    # an internal call naming no organization is told the response is not there, not that it has no credential
    unnamed = client.get(path, headers=internal)
    assert (unnamed.status_code, unnamed.json()["error"]["code"]) == (404, "response_not_found")


@pytest.mark.parametrize("key", ["b", "foreign"])
def test_a_task_out_of_reach_reads_as_one_that_is_not_there(client, world, key):
    rid, _ = _stored(world)
    assert ok(client, "task_get", {"response_id": rid}, key="org")["response_id"] == rid
    said = refused(client, "task_get", {"response_id": rid}, key=key)
    assert said == refused(client, "task_get", {"response_id": UNKNOWN}, key=key)
    answer = rest(client, f"/v1/responses/{rid}", key)
    assert answer.status_code == 404
    assert said == {f: answer.json()["error"][f] for f in ("type", "code", "message", "param")}


def test_a_store_that_cannot_answer_is_not_a_missing_task(client, world, monkeypatch):
    async def down(*args, **kwargs):
        raise gw.backing.BlobUnavailable(LEAK)
    monkeypatch.setattr(gw, "_blob_get_or_raise", down)
    answer = call(client, "task_get", {"response_id": UNKNOWN})
    error = answer.json()["result"]["structuredContent"]["error"]
    assert answer.json()["result"]["isError"] is True and error["code"] == "server_error"
    assert LEAK not in answer.text
    assert rest(client, f"/v1/responses/{UNKNOWN}").status_code == 503


def test_an_error_the_protocol_does_not_name_is_not_passed_on(client, world, monkeypatch):
    async def fails(*args, **kwargs):
        raise HTTPException(500, LEAK)
    monkeypatch.setattr(gw, "_resp_get", fails)
    answer = call(client, "task_get", {"response_id": UNKNOWN})
    assert answer.json()["error"]["code"] == -32603 and LEAK not in answer.text


@pytest.mark.parametrize("arguments", [{}, {"response_id": 7}, {"response_id": "resp_1"}, {"response_id": "../" + UNKNOWN},
                                       {"response_id": UNKNOWN + "\n"}, {"response_id": UNKNOWN, "org": "other"}])
def test_malformed_arguments_never_reach_the_store(client, world, monkeypatch, arguments):
    read = []

    async def never(*args, **kwargs):
        read.append(args)
    monkeypatch.setattr(gw, "_resp_get", never)
    result = call(client, "task_get", arguments).json()["result"]
    assert result["isError"] is True and "Invalid tool arguments" in result["content"][0]["text"]
    assert read == []


@pytest.mark.parametrize("stored, public", [("queued", "in_progress"), ("completed", "completed"), ("failed", "failed"),
                                            ("incomplete", "incomplete"), ("cancelled", "cancelled")])
def test_a_status_is_told_in_the_public_words(client, world, stored, public):
    rid, _ = _stored(world, stored)
    assert ok(client, "task_get", {"response_id": rid})["status"] == public
    assert rest(client, f"/v1/responses/{rid}").json()["status"] == public


def test_a_task_started_over_rest_is_read_while_it_runs_and_after(world, monkeypatch):
    """The record is the one POST /v1/responses writes. Only the choice of provider and the run itself are stood in for."""
    async def chain(*args):
        return ["c1"]
    monkeypatch.setattr(gw, "_resolve_chain", chain)

    async def scenario():
        finish = asyncio.Event()

        async def run(translator, **kwargs):
            await finish.wait()
            return "completed", [], {"status": "done"}
        monkeypatch.setattr(gw, "_resp_execute", run)

        async with (asyncio.timeout(10),       # around every step: any of them can be the one that never answers
                    httpx.AsyncClient(transport=httpx.ASGITransport(app=gw.app), base_url="http://testserver") as c):
            async def task_get():
                r = await c.post("/v1/mcp", **rpc("tools/call", {"name": "task_get", "arguments": {"response_id": rid}}))
                return r.json()["result"]["structuredContent"]
            try:
                started = await c.post("/v1/responses", headers={"Authorization": "Bearer a"}, json={
                    "input": "hello", "background": True, "metadata": {"harness_id": world.a}})
                assert started.status_code == 200, started.text
                rid = started.json()["id"]
                running = await task_get()
            finally:
                finish.set()                   # also when a step above fails: the run is not left waiting
            while (ended := await task_get())["status"] == "in_progress":
                await asyncio.sleep(0.01)
            return rid, running, ended, await gw._vertex_get(running["session_id"])

    rid, running, ended, session = asyncio.run(scenario())
    assert (running["response_id"], running["status"]) == (rid, "in_progress")
    assert ended == {**running, "status": "completed"}
    assert (session["harness_id"], session["tenant"]) == (world.a, world.org)


class _Runner:
    """The sandbox's runner, the one thing a turn needs that is not here: it starts a turn, is asked how it stands, and
    is told to cancel it. A turn runs until the test ends it or the gateway cancels it."""

    def __init__(self):
        self.turns, self.asked, self.cancelled = {}, set(), []

    async def __call__(self, path, sid, method="POST", **kwargs):
        if path == "/turn":
            name = ("older", "newer")[len(self.turns)]
            self.turns[name] = "running"
            return {"turn_id": name, "status": "running"}
        name = path.split("/")[2]
        if path.endswith("/cancel"):
            self.cancelled.append(name)
            self.end(name, "cancelled")
            return {}
        self.asked.add(name)           # the gateway asks once the turn is on record as running
        return {"done": self.turns[name] != "running", "status": self.turns[name], "events": [], "n_total": 0}

    def end(self, name, status="done"):
        if self.turns[name] == "running":
            self.turns[name] = status


@pytest.fixture
def runner(world, monkeypatch):
    """The gateway's own turns, records and cancel signals, with a runner and a provider that are not there."""
    world.put(world.a, base="claude", base_label="Claude")
    stand_in = _Runner()

    def answers(value):
        async def answer(*args, **kwargs):
            return value
        return answer
    for name, does in {"_sandbox_json": stand_in, "_resolve_chain": answers(["c1"]),
                       "_get_connection": answers(({"name": "c1", "provider": "anthropic", "api_key": "fake",
                                                    "base_url": "https://provider.example"}, "tenant")),
                       "_hydrate": answers(None), "_collect_produced": answers([])}.items():
        monkeypatch.setattr(gw, name, does)
    monkeypatch.setattr(gw, "RESP_POLL_S", 0.01)
    return stand_in


async def _until(seen):
    """Bounded by the scenario's own timeout."""
    while not seen():
        await asyncio.sleep(0.005)


class _Tasks:
    """One client's calls. `way` is how it cancels: REST is the control, and passes with or without the tool."""

    def __init__(self, client, world, runner, way):
        self.client, self.world, self.runner, self.way = client, world, runner, way

    async def start(self, name, **metadata):
        r = await self.client.post("/v1/responses", json={"input": name, "background": True,
                                                          "metadata": {"harness_id": self.world.a, **metadata}})
        assert r.status_code == 200, r.text
        await _until(lambda: name in self.runner.asked)
        return r.json()["id"], r.json()["metadata"]["session_id"]

    async def tool(self, name, rid):
        r = await self.client.post("/v1/mcp", **rpc("tools/call", {"name": name, "arguments": {"response_id": rid}}))
        assert "result" in r.json(), f"{name}: {r.text}"
        return r.json()["result"]["structuredContent"]

    async def status(self, rid):
        return (await self.tool("task_get", rid))["status"]

    async def ended(self, rid):
        while (status := await self.status(rid)) == "in_progress":
            await asyncio.sleep(0.005)
        return status

    async def cancel(self, rid):
        if self.way == "task_cancel":
            return await self.tool("task_cancel", rid)
        r = await self.client.post(f"/v1/responses/{rid}/cancel")
        assert r.status_code == 200, r.text
        return {"response_id": r.json()["id"], "session_id": r.json()["metadata"]["session_id"], "status": r.json()["status"]}


def _run(world, runner, way, scenario):
    async def bounded():
        async with (asyncio.timeout(10),
                    httpx.AsyncClient(transport=httpx.ASGITransport(app=gw.app), base_url="http://testserver",
                                      headers={"Authorization": "Bearer a"}) as c):
            try:
                await scenario(_Tasks(c, world, runner, way))
            finally:
                for name in runner.turns:      # also when a step fails: no turn is left running
                    runner.end(name)
    asyncio.run(bounded())


@pytest.mark.parametrize("way", ["rest", "task_cancel"])
def test_a_cancel_stops_the_task_it_names_not_what_its_session_runs(world, runner, monkeypatch, way):
    looks, real = [], gw._turn_cancelled

    async def look(sid, org, rid, *, check_store=True):
        said = await real(sid, org, rid, check_store=check_store)
        if check_store:
            looks.append(rid)
        return said
    monkeypatch.setattr(gw, "_turn_cancelled", look)

    async def scenario(tasks):
        older, sid = await tasks.start("older")
        runner.end("older")
        assert await tasks.ended(older) == "completed"
        newer, same = await tasks.start("newer", session_id=sid)
        assert same == sid

        assert await tasks.cancel(older) == {"response_id": older, "session_id": sid, "status": "completed"}
        # one look at the cancel signals may have been under way: the second began after the cancel
        after = looks.count(newer) + 2
        await _until(lambda: runner.cancelled or looks.count(newer) >= after)
        assert runner.cancelled == [] and await tasks.status(newer) == "in_progress"

        told = await tasks.cancel(newer)
        assert (told["response_id"], told["session_id"]) == (newer, sid)
        assert await tasks.ended(newer) == "cancelled"
        await _until(lambda: runner.cancelled)
        assert set(runner.cancelled) == {"newer"} and await tasks.status(older) == "completed"
    _run(world, runner, way, scenario)


@pytest.mark.parametrize("way", ["rest", "task_cancel"])
def test_a_cancel_of_the_older_of_two_running_tasks_leaves_the_newer_one_s_runner_alone(world, runner, way):
    """What the session itself says meanwhile is not checked: it can read cancelled while the newer task runs, over REST
    as well, and that is not a behaviour to keep."""
    async def scenario(tasks):
        older, sid = await tasks.start("older")
        newer, same = await tasks.start("newer", session_id=sid)
        assert same == sid
        assert [await tasks.status(rid) for rid in (older, newer)] == ["in_progress", "in_progress"]

        told = await tasks.cancel(older)
        assert (told["response_id"], told["session_id"]) == (older, sid)
        assert await tasks.ended(older) == "cancelled"
        await _until(lambda: runner.cancelled)
        # a turn looks for a cancel once more as it ends, so one meant for the newer task would show here
        runner.end("newer")
        assert await tasks.ended(newer) == "completed"
        assert set(runner.cancelled) == {"older"}
    _run(world, runner, way, scenario)


@pytest.mark.parametrize("version", [MODERN, LEGACY])
def test_task_cancel_is_listed_as_a_change_that_can_be_repeated(client, version):
    tools = {t["name"]: t for t in client.post("/v1/mcp", **rpc("tools/list", version=version)).json()["result"]["tools"]}
    assert tools["task_cancel"]["annotations"] == {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True}
    assert tools["task_cancel"]["inputSchema"] == tools["task_get"]["inputSchema"]


QUESTION = {"id": "inreq_1", "kind": "free_text", "prompt": "Which language?", "state": "pending"}


@pytest.mark.parametrize("status, more", [
    ("completed", {}), ("failed", {}), ("cancelled", {}), ("incomplete", {}),
    ("incomplete", {"incomplete_details": {"reason": "input_required"}, "_pending_input": QUESTION})],
    ids=["completed", "failed", "cancelled", "incomplete", "asking-the-person"])
def test_cancelling_a_task_that_has_ended_changes_nothing_however_often(client, world, status, more):
    rid, sid = _stored(world, status, **more)

    def kept():
        return asyncio.run(gw._resp_stored(rid)), asyncio.run(gw._vertex_get(sid))
    before = kept()
    assert before[0]["status"] == status and before[0].get("_pending_input") == more.get("_pending_input")
    for _ in range(2):
        assert ok(client, "task_cancel", {"response_id": rid}) == {"response_id": rid, "session_id": sid, "status": status}
    assert kept() == before


@pytest.mark.parametrize("version", [MODERN, LEGACY])
def test_a_cancel_answers_the_named_fields_only_and_looks_the_caller_up_once(client, world, lookups, version):
    rid, sid = _stored(world, _input=LEAK, connection=LEAK, added_later=LEAK, error={"message": LEAK},
                       output=[{"type": "function_call", "arguments": LEAK}], _pending_input={**QUESTION, "prompt": LEAK},
                       metadata={"session_id": None, "added_later": LEAK})
    answer = call(client, "task_cancel", {"response_id": rid}, version=version)
    assert answer.json()["result"]["structuredContent"] == {"response_id": rid, "session_id": None, "status": "completed"}
    assert LEAK not in answer.text and sid not in answer.text
    assert lookups == ["a"]


def test_a_cancel_refused_leaves_the_task_running(world, runner, lookups):
    """Another workspace's key, another organization's and no key of ours, on a task that runs."""
    async def scenario(tasks):
        rid, sid = await tasks.start("older")

        async def asked(key, wanted):
            lookups.clear()
            r = await tasks.client.post("/v1/mcp", **rpc("tools/call", {"name": "task_cancel",
                                                                       "arguments": {"response_id": wanted}}, key=key))
            assert lookups == [key]
            return r
        for key in ("b", "foreign"):
            r = await asked(key, rid)
            result = r.json()["result"]
            assert result["isError"] is True and json.loads(result["content"][0]["text"]) == result["structuredContent"]
            assert result == (await asked(key, UNKNOWN)).json()["result"]        # as one that is not there
            rest_says = await tasks.client.post(f"/v1/responses/{rid}/cancel", headers={"Authorization": f"Bearer {key}"})
            assert rest_says.status_code == 404
            assert result["structuredContent"]["error"] == {f: rest_says.json()["error"][f]
                                                            for f in ("type", "code", "message", "param")}
        assert (await asked("nobody", rid)).status_code == 401
        # a turn looks for a cancel once more as it ends: one that got through would show here
        assert runner.cancelled == [] and await tasks.status(rid) == "in_progress"
        runner.end("older")
        assert await tasks.ended(rid) == "completed"
        assert runner.cancelled == []
    _run(world, runner, "task_cancel", scenario)


def test_rest_still_signs_in_its_own_caller_to_cancel(client, world, lookups, monkeypatch):
    rid, _ = _stored(world)
    path = f"/v1/responses/{rid}/cancel"
    assert client.post(path, headers={"Authorization": "Bearer a"}).status_code == 200 and lookups == ["a"]
    assert client.post(path).status_code == 401
    assert client.post(path, headers={"Authorization": "Bearer nobody"}).status_code == 401
    monkeypatch.setattr(gw, "INTERNAL_KEY", "console-key")
    internal = {"X-Harness-Internal": "console-key"}
    assert client.post(path, headers={**internal, "X-Harness-Org": world.org}).status_code == 200
    unnamed = client.post(path, headers=internal)
    assert (unnamed.status_code, unnamed.json()["error"]["code"]) == (404, "response_not_found")


@pytest.mark.parametrize("arguments", [{}, {"response_id": 7}, {"response_id": "resp_1"}, {"response_id": "../" + UNKNOWN},
                                       {"response_id": UNKNOWN + "\n"}, {"response_id": UNKNOWN, "org": "other"}])
def test_a_cancel_with_malformed_arguments_never_reaches_the_store(client, world, monkeypatch, arguments):
    reached = []

    async def never(*args, **kwargs):
        reached.append(args)
    monkeypatch.setattr(gw, "_resp_get", never)
    monkeypatch.setattr(gw.control_store, "resp_mark_terminal", never)
    result = call(client, "task_cancel", arguments).json()["result"]
    assert result["isError"] is True and "Invalid tool arguments" in result["content"][0]["text"]
    assert "structuredContent" not in result and reached == []


class _Jobs:
    """The runner again, for tasks in sessions of their own. A turn runs until the test lets it go, and what the runner
    was sent is kept by session, so a second execution would show. A stop is acknowledged when the test says so."""

    def __init__(self):
        self.sent, self.stops, self.over = {}, [], {}
        self.go, self.acknowledge = asyncio.Event(), asyncio.Event()

    async def __call__(self, path, sid, method="POST", body=None, **kwargs):
        if path == "/turn":
            self.sent.setdefault(sid, []).append(body)
            return {"turn_id": f"turn-{sid}", "status": "running"}
        if path.endswith("/cancel"):
            self.stops.append(sid)
            await self.acknowledge.wait()
            self.over.setdefault(sid, "cancelled")
            return {}
        if self.go.is_set():
            self.over.setdefault(sid, "done")
        return {"done": sid in self.over, "status": self.over.get(sid, "running"), "events": [], "n_total": 0}


@pytest.fixture
def jobs(runner, monkeypatch):
    held = _Jobs()
    monkeypatch.setattr(gw, "_sandbox_json", held)
    return held


def _held(jobs, scenario):
    """Run a scenario within a time limit. Whatever it does, every turn is let go and has ended before the loop closes."""
    async def bounded():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gw.app), base_url="http://testserver") as c:
            try:
                async with asyncio.timeout(15):
                    await scenario(c)
            finally:
                jobs.go.set()
                jobs.acknowledge.set()
                mine = [t for t in gw._inflight if t.get_loop() is asyncio.get_running_loop()]
                if mine:
                    await asyncio.wait(mine, timeout=5)
    asyncio.run(bounded())


async def _mcp(c, tool, arguments, *, version=MODERN):
    sent = rpc("tools/call", {"name": tool, "arguments": arguments}, version=version)
    return await c.post("/v1/mcp", **sent)


def _said(answer, *, error=False):
    """A tool's structured content, having checked that its text says the same and that it is, or is not, an error."""
    assert answer.status_code == 200 and "result" in answer.json(), answer.text
    result = answer.json()["result"]
    assert result["isError"] is error, answer.text
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"]["error"] if error else result["structuredContent"]


async def _sessions(org):
    return [row["id"] for row in await gw.BACKING.graph.find_strict("HarnessSession", {"tenant": org})]


async def _ended(c, rid):
    while (task := _said(await _mcp(c, "task_get", {"response_id": rid})))["status"] == "in_progress":
        await asyncio.sleep(0.005)
    return task["status"]


@pytest.mark.parametrize("version", [MODERN, LEGACY])
def test_task_run_answers_the_task_s_id_while_the_work_is_held(world, jobs, lookups, version):
    chosen = f"chrn_{uuid.uuid4().hex}"
    world.put(chosen, name="Chosen", base="claude", base_label="Claude", max_step="7")
    asked = "  Read the notes.\nSay what is \"missing\": é 漢 \n"

    async def scenario(c):
        # controls: REST starts such a task on another harness, and this key's MCP calls work
        control = await c.post("/v1/responses", headers={"Authorization": "Bearer a"}, json={
            "input": "control", "background": True, "metadata": {"harness_id": world.a}})
        assert control.status_code == 200 and control.json()["status"] == "in_progress", control.text
        apart = control.json()["metadata"]["session_id"]
        assert _said(await _mcp(c, "harness_get", {"harness_id": chosen}, version=version))["id"] == chosen

        listed = (await c.post("/v1/mcp", **rpc("tools/list", version=version))).json()["result"]["tools"]
        assert {"harness_get", "task_get", "task_cancel"} <= {t["name"] for t in listed}
        assert "task_run" in {t["name"] for t in listed}, "task_run is not offered"

        lookups.clear()
        task = _said(await _mcp(c, "task_run", {"harness_id": chosen, "input": asked}, version=version))
        assert lookups == ["a"]
        rid, sid = task["response_id"], task["session_id"]
        assert task == {"response_id": rid, "session_id": sid, "status": "in_progress"} and sid != apart

        await _until(lambda: sid in jobs.sent)
        assert not jobs.over                                       # nothing has ended: the id came first
        record, session = await gw._resp_stored(rid), await gw._vertex_get(sid)
        assert (record["_org"], record["_session_id"], record["store"]) == (world.org, sid, True)
        assert record["_input"] == [{"role": "user", "content": asked}]
        assert (session["tenant"], session["workspace"], session["harness_id"]) == (world.org, "space.a", chosen)
        assert asked in jobs.sent[sid][0]["prompt"] and jobs.sent[sid][0]["max_turns"] == 7
        assert _said(await _mcp(c, "task_get", {"response_id": rid}, version=version)) == task

        jobs.go.set()
        assert await _ended(c, rid) == "completed"
        assert sorted(await _sessions(world.org)) == sorted([apart, sid])
        assert {s: len(turns) for s, turns in jobs.sent.items() if s != apart} == {sid: 1}
    _held(jobs, scenario)


@pytest.mark.parametrize("version", [MODERN, LEGACY])
def test_task_run_is_listed_as_a_change_that_starts_new_work(client, version):
    tools = {t["name"]: t for t in client.post("/v1/mcp", **rpc("tools/list", version=version)).json()["result"]["tools"]}
    assert tools["task_run"]["annotations"] == {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False}
    schema = tools["task_run"]["inputSchema"]
    assert (schema["type"], schema["additionalProperties"]) == ("object", False)
    assert sorted(schema["required"]) == sorted(schema["properties"]) == ["harness_id", "input"]
    # an id is what the harness tools take, a trailing newline refused by the schema itself
    ids = [tools[name]["inputSchema"]["properties"]["harness_id"] for name in ("task_run", "harness_get")]
    assert [(i["type"], i["pattern"], i["maxLength"]) for i in ids] == [("string", "^chrn_[0-9a-f]{32}$", 37)] * 2


def test_two_identical_runs_are_two_tasks_and_stopping_one_leaves_the_other(world, jobs):
    async def scenario(c):
        same = {"harness_id": world.a, "input": "hello"}
        one, two = [_said(await _mcp(c, "task_run", same)) for _ in range(2)]
        assert one["response_id"] != two["response_id"] and one["session_id"] != two["session_id"]
        await _until(lambda: len(jobs.sent) == 2)

        cancel = asyncio.create_task(_mcp(c, "task_cancel", {"response_id": one["response_id"]}))
        await _until(lambda: jobs.stops)                     # the runner was told, and has not acknowledged it
        assert _said(await _mcp(c, "task_get", {"response_id": two["response_id"]})) == two
        jobs.over[two["session_id"]] = "done"
        assert await _ended(c, two["response_id"]) == "completed"
        jobs.acknowledge.set()
        assert _said(await cancel)["response_id"] == one["response_id"]
        assert await _ended(c, one["response_id"]) == "cancelled"
        assert set(jobs.stops) == {one["session_id"]}
        assert {s: len(turns) for s, turns in jobs.sent.items()} == {one["session_id"]: 1, two["session_id"]: 1}
    _held(jobs, scenario)


def _nothing_started(world, jobs):
    assert [asyncio.run(_sessions(org)) for org in (world.org, world.other)] == [[], []] and jobs.sent == {}


def test_a_start_out_of_the_key_s_reach_starts_nothing(client, world, jobs):
    for key, hid in (("a", world.b), ("a", world.default), ("a", world.unstamped), ("a", world.deleted),
                     ("a", world.foreign), ("a", f"chrn_{'0' * 32}"), ("b", world.a), ("foreign", world.a),
                     ("org", world.deleted)):
        said = refused(client, "task_run", {"harness_id": hid, "input": "hello"}, key=key)
        answer = client.post("/v1/responses", headers={"Authorization": f"Bearer {key}"}, json={
            "input": "hello", "background": True, "metadata": {"harness_id": hid}})
        assert answer.status_code == 404 and said["code"] == "harness_not_found"
        assert said == {f: answer.json()["error"][f] for f in ("type", "code", "message", "param")}
    sent = {"name": "task_run", "arguments": {"harness_id": world.a, "input": "hello"}}
    assert client.post("/v1/mcp", **rpc("tools/call", sent, key="nobody")).status_code == 401
    unsigned = rpc("tools/call", sent)
    unsigned["headers"].pop("Authorization")
    assert client.post("/v1/mcp", **unsigned).status_code == 401
    one_harness = gw._mint_calibration_token("hsess_x", world.org, world.a, 600)
    assert client.post("/v1/mcp", **rpc("tools/call", sent, key=one_harness)).status_code == 403
    _nothing_started(world, jobs)


@pytest.mark.parametrize("change", [
    {"harness_id": None}, {"harness_id": 7}, {"harness_id": "codex"}, {"harness_id": "../sessions"},
    {"harness_id": "chrn_" + "0" * 32 + "\n"}, {"input": None}, {"input": ""}, {"input": " \n\t "}, {"input": 7},
    {"input": [{"role": "user", "content": "hello"}]}, {"input": "\ud800"},
    *[{field: LEAK} for field in ("metadata", "session_id", "previous_response_id", "branch", "files", "stream", "store",
                                  "background", "model")]],
    ids=lambda change: "-".join(change))
def test_a_run_with_malformed_arguments_starts_nothing(client, world, jobs, monkeypatch, change):
    reached = []
    monkeypatch.setattr(gw, "_response_caller", lambda request: reached.append(request))
    sent = rpc("tools/call", {"name": "task_run", "arguments": {"harness_id": world.a, "input": "hello", **change}})
    # as escaped JSON: half of a surrogate pair is legal there and is not UTF-8
    answer = client.post("/v1/mcp", content=json.dumps(sent["json"]), headers=sent["headers"])
    result = answer.json()["result"]
    assert result["isError"] is True and "Invalid tool arguments" in result["content"][0]["text"]
    assert "structuredContent" not in result and LEAK not in answer.text and reached == []
    _nothing_started(world, jobs)


def test_a_notification_a_bad_id_and_a_body_too_large_start_nothing(client, world, jobs):
    def sent(**envelope):
        r = rpc("tools/call", {"name": "task_run", "arguments": {"harness_id": world.a, "input": "hello"}})
        r["json"].update(envelope)
        return r
    notification = sent()
    del notification["json"]["id"]
    answer = client.post("/v1/mcp", **notification)
    assert (answer.status_code, answer.content) == (202, b"")
    answer = client.post("/v1/mcp", **sent(id=None))
    assert (answer.status_code, answer.json()["error"]["code"]) == (400, -32600)
    large = sent()
    large["json"]["params"]["arguments"]["input"] = "x" * (1024 * 1024)
    answer = client.post("/v1/mcp", **large)
    assert (answer.status_code, answer.json()["error"]["code"]) == (413, -32001)
    _nothing_started(world, jobs)


def test_a_refusal_never_quotes_the_harness_s_configuration(client, world, jobs, caplog):
    asked = {"harness_id": world.a, "input": "hello"}
    world.put(world.a, base="gonebase", base_label=LEAK)
    answer = call(client, "task_run", asked)
    assert _said(answer, error=True) == {"type": "invalid_request_error", "code": "unsupported_base", "param": "harness_id",
                                         "message": "The gateway did not start this task."}
    assert LEAK not in answer.text
    # a header the harness's server needs and the request does not bring: REST names both
    world.put(world.a, base="claude", base_label="Claude", mcp_servers=json.dumps([
        {"id": "s", "name": LEAK, "url": "https://tool.example/mcp", "enabled": True, "headers": {"X-T": "$headers.X-Mine"}}]))
    answer = call(client, "task_run", asked)
    said = _said(answer, error=True)
    assert (said["type"], said["code"], said["param"]) == ("invalid_request_error", "invalid_input", None)
    assert LEAK not in answer.text and "X-Mine" not in answer.text and LEAK not in caplog.text
    _nothing_started(world, jobs)


@pytest.mark.parametrize("raised, code", [
    (HTTPException(503, LEAK), "unavailable"), (gw.backing.SecretsNotConfigured(LEAK), "secrets_not_configured"),
    (HTTPException(402, LEAK), None), (HTTPException(500, LEAK), -32603), (RuntimeError(LEAK), -32603)],
    ids=["unavailable", "secrets", "refused", "failed", "bug"])
def test_a_start_that_fails_says_what_kind_and_nothing_else(client, world, jobs, monkeypatch, caplog, raised, code):
    async def fails(*args, **kwargs):
        raise raised
    monkeypatch.setattr(gw, "_resolve_chain", fails)
    answer = call(client, "task_run", {"harness_id": world.a, "input": "hello"})
    if code == -32603:
        assert answer.json()["error"] == {"code": -32603, "message": "Internal error"}
    elif code is None:
        assert answer.json()["result"] == {**answer.json()["result"], "isError": True, "content": [
            {"type": "text", "text": "The gateway did not start this task."}]}
        assert "structuredContent" not in answer.json()["result"]
    else:
        said = _said(answer, error=True)
        assert (said["type"], said["code"]) == ("server_error", code)
    assert LEAK not in answer.text and LEAK not in caplog.text
    _nothing_started(world, jobs)


def test_a_key_that_cannot_be_checked_starts_nothing(client, world, jobs, monkeypatch):
    async def down(*args):
        raise RuntimeError(LEAK)
    monkeypatch.setattr(gw.control_store, "idem_get", down)
    sent = rpc("tools/call", {"name": "task_run", "arguments": {"harness_id": world.a, "input": "hello"}})
    sent["headers"]["Idempotency-Key"] = "k-1"
    answer = client.post("/v1/mcp", **sent)
    assert _said(answer, error=True)["code"] == "unavailable" and LEAK not in answer.text
    _nothing_started(world, jobs)


def test_rest_still_signs_in_its_own_caller_to_start(world, jobs, lookups, monkeypatch):
    monkeypatch.setattr(gw, "INTERNAL_KEY", "console-key")

    async def scenario(c):
        async def start(headers):
            return await c.post("/v1/responses", headers=headers, json={
                "input": "hello", "background": True, "metadata": {"harness_id": world.a}})
        assert (await start({"Authorization": "Bearer a"})).status_code == 200 and lookups == ["a"]
        assert (await start({})).status_code == 401
        assert (await start({"Authorization": "Bearer nobody"})).status_code == 401
        internal = {"X-Harness-Internal": "console-key"}
        assert (await start({**internal, "X-Harness-Org": world.org})).status_code == 200
        unnamed = await start(internal)
        assert (unnamed.status_code, unnamed.json()["error"]["code"]) == (400, "invalid_input")
        await _until(lambda: len(jobs.sent) == 2)
    _held(jobs, scenario)
