"""A call's spoken turn ends as a typed turn does: the files it produced are its file cards, and it can be branched from.

On the gateway's own ports, as test_realtime_routes.py stands them in (its World): the harness that relays the call, the
runner a call's run_command reaches, the record and the store. What is asserted is what the session's turns say of a
call's turn (`files`, `branchable`), what was checkpointed and when, and that a branch from a call's turn is a task a
new call goes on in, hearing what was said up to it.
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from test_realtime_routes import ORG, T0, World, _Req, _run, _shell_cred, gw, rp

ASKED = "Please create a file called hello dot md that says hello world."
COMMAND = "printf 'hello world' > hello.md"


@pytest.fixture
def w(monkeypatch):
    world = World(monkeypatch)
    world.produced = {}                    # what the runner lists as produced since the last collection
    world.acks = 0

    async def checkpoint_relay(sid, commit=True):
        # a runner that commits, as the image's does: each checkpoint names the full commit it closed on
        world.checkpoints.append(sid)
        n = len(world.checkpoints)
        return True, 1024, f"sha-{n}", f"{n:07x}", f"{n:040x}"

    inner = gw._sandbox

    async def sandbox(path, sid, method="POST", body=None, params=None, content=None):
        if path == "/produced" and method == "GET":
            return httpx.Response(200, json={"files": [{"path": k, "status": "A", "mtime": 1.0, "size": len(v)}
                                                       for k, v in world.produced.items()]})
        if path == "/produced/ack":
            world.acks += 1
            world.files_kept = dict(world.produced)
            world.produced.clear()
            return httpx.Response(200, json={"ok": True})
        if path == "/exec" and method == "POST" and "hello.md" in str((body or {}).get("command")):
            world.produced["hello.md"] = b"hello world"
        return await inner(path, sid, method, body=body, params=params, content=content)

    async def sandbox_file(sid, path, cap):
        data = world.produced.get(path)
        return (200, data, "text/markdown", len(data)) if data is not None else (404, None, "", None)

    async def graph_delete(vid, label=None, **kw):
        world.graph.pop(vid, None)

    monkeypatch.setattr(gw, "_checkpoint_relay", checkpoint_relay)
    monkeypatch.setattr(gw, "_sandbox", sandbox)
    monkeypatch.setattr(gw, "_sandbox_file", sandbox_file)
    monkeypatch.setattr(gw.BACKING.graph, "delete", graph_delete)
    return world


def _turn(hid: str, said: str, answer: str, command: str | None = None, status: str = "completed") -> dict:
    out = []
    if command:
        out += [{"type": "function_call", "call_id": f"c_{hid}", "name": "run_command",
                 "arguments": json.dumps({"command": command})},
                {"type": "function_call_output", "call_id": f"c_{hid}",
                 "output": {"status": "done", "output": json.dumps({"exit_code": 0, "stdout": "", "stderr": ""})}}]
    out.append({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": answer}]})
    return {"id": hid, "status": status, "created_at": int(T0) + len(hid), "model": rp.MODEL, "usage": None,
            "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": said}]}],
            "output": out}


def _turns(sid: str) -> list[dict]:
    return asyncio.run(gw._session_turns_data(sid, branchable=True))["turns"]


def _point(rid: str) -> dict | None:
    rec = asyncio.run(gw._resp_get(rid))
    return asyncio.run(gw._branch_point_of(rid, rec)) if rec else None


def _said_and_made(w):
    """A call that created hello.md, its turn kept as it completed: (the call's answer, that turn's id)."""
    out = w.create()
    _run(_shell_cred(w), COMMAND)
    hc = w.harness_call(out)
    hc["responses"] = [_turn("resp_h1", ASKED, "Done: hello.md says hello world.", COMMAND)]
    asyncio.run(gw.REALTIME.keep(out["call_id"]))
    return out, rp.turn_id(out["call_id"], "resp_h1")


def test_a_call_turn_that_ran_a_command_shows_the_file_it_made_with_a_download_and_can_be_branched(w):
    out, rid = _said_and_made(w)
    sid = out["session_id"]
    (t,) = _turns(sid)
    assert t["realtime"] is True and t["assistant"] == "Done: hello.md says hello world."
    (card,) = t["files"]
    assert card["filename"] == "hello.md" and card["container_id"] == sid
    assert card["download_url"].endswith(f"/v1/containers/{sid}/files/{card['file_id']}/content")
    got = asyncio.run(gw.container_file_content(sid, card["file_id"], _Req(method="GET")))
    assert got.status_code == 200 and bytes(got.body) == b"hello world"
    assert t["branchable"] is True
    # the turn's end, as a typed turn's: its files collected once, then the task's workspace kept, the commit its point
    assert w.acks == 1 and w.checkpoints == [sid]
    assert _point(rid) == {"commit": f"{1:040x}", "ws_sha": "sha-1", "session_id": sid, "response_id": rid,
                           "backend": "realtime"}
    assert w.graph[sid]["ws_sha"] == "sha-1"
    changed = json.loads(w.blobs[f"sessions/{sid}/changed.json"])
    assert [f["path"] for f in changed["files"]] == ["hello.md"]


def test_a_turn_that_ran_no_command_takes_no_checkpoint_and_branches_from_the_point_before_it(w):
    out, rid = _said_and_made(w)
    call, sid = out["call_id"], out["session_id"]
    hc = w.harness_call(out)
    hc["responses"].append(_turn("resp_h2", "What does it say?", "It says hello world."))
    asyncio.run(gw.REALTIME.keep(call))
    first, second = _turns(sid)
    assert second["files"] == [] and second["branchable"] is True
    assert w.checkpoints == [sid] and w.acks == 1                    # nothing more collected or kept
    after = rp.turn_id(call, "resp_h2")
    assert _point(after) == {**_point(rid), "response_id": after}    # the files as they stood when it ended
    assert first["files"][0]["filename"] == "hello.md"               # kept again unchanged: still its card


def test_a_call_offers_no_branch_before_any_point_stands_and_one_from_its_first_command_on(w):
    out = w.create()
    call, sid = out["call_id"], out["session_id"]
    hc = w.harness_call(out)
    hc["responses"] = [_turn("resp_h1", "Hello there.", "Hi! How can I help?")]
    asyncio.run(gw.REALTIME.keep(call))
    (t,) = _turns(sid)
    assert t["branchable"] is False and t["files"] == []             # a new task: no point to give it, none guessed
    assert w.checkpoints == [] and w.acks == 0                       # its task's sandbox is not touched
    _run(_shell_cred(w), COMMAND)
    hc["responses"].append(_turn("resp_h2", ASKED, "Done.", COMMAND))
    asyncio.run(gw.REALTIME.keep(call))
    first, second = _turns(sid)
    assert first["branchable"] is False and second["branchable"] is True and second["files"][0]["filename"] == "hello.md"


def test_a_call_on_a_task_goes_on_from_its_typed_turns_point(w):
    sid = "hsess" + "3" * 32
    w.graph[sid] = {"tenant": ORG, "harness_id": "chrn_a", "workspace": "space.a", "status": "done",
                    "created_at": str(T0 - 100), "backend": "realtime"}
    typed = "resp_" + "3" * 32
    point = {"commit": "c" * 40, "ws_sha": "typed-sha", "session_id": sid, "response_id": typed, "backend": "realtime"}
    asyncio.run(gw._resp_put(typed, {
        "id": typed, "status": "completed", "_session_id": sid, "_org": ORG, "_branch_point": point,
        "_input": [{"role": "user", "content": [{"type": "input_text", "text": "Make notes."}]}],
        "output": [{"id": "msg_t", "type": "message", "status": "completed", "role": "assistant",
                    "content": [{"type": "output_text", "text": "Made notes.md.", "annotations": []}]}],
        "metadata": {"session_id": sid}}, ORG, sid, None, "completed", T0 - 50, True))
    out = w.create(session_id=sid)
    w.harness_call(out)["responses"] = [_turn("resp_h1", "Thanks.", "You're welcome.")]
    asyncio.run(gw.REALTIME.keep(out["call_id"]))
    typed_turn, spoken = _turns(sid)
    assert spoken["branchable"] is True and w.checkpoints == []
    rid = rp.turn_id(out["call_id"], "resp_h1")
    assert _point(rid) == {**point, "response_id": rid}


def test_a_command_that_never_ran_keeps_nothing_over_the_tasks_files_and_the_first_that_runs_is_kept(w):
    out = w.create()
    call, sid = out["call_id"], out["session_id"]
    hc = w.harness_call(out)
    # the model asked for a command and was told it did not run (the task's files could not be restored): the call
    # never restored the workspace, so its sandbox is not the task's and is not kept over it
    hc["responses"] = [_turn("resp_h1", ASKED, "I could not do that just now.", COMMAND)]
    asyncio.run(gw.REALTIME.keep(call))
    (t,) = _turns(sid)
    assert w.checkpoints == [] and w.acks == 0 and t["files"] == [] and t["branchable"] is False
    _run(_shell_cred(w), COMMAND)                                    # asked again, it runs
    hc["responses"].append(_turn("resp_h2", "Try again please.", "Done.", COMMAND))
    asyncio.run(gw.REALTIME.keep(call))
    assert w.checkpoints == [sid] and _turns(sid)[1]["branchable"] is True


def test_words_said_late_keep_the_turns_files_and_point_and_nothing_is_taken_again(w):
    out, rid = _said_and_made(w)
    hc = w.harness_call(out)
    hc["responses"][0]["input"] = [{"type": "message", "role": "user",
                                    "content": [{"type": "input_text", "text": ASKED + " Thanks."}]}]
    asyncio.run(gw.REALTIME.keep(out["call_id"]))
    (t,) = _turns(out["session_id"])
    assert t["user"].endswith("Thanks.") and t["files"][0]["filename"] == "hello.md" and t["branchable"] is True
    assert w.checkpoints == [out["session_id"]] and w.acks == 1


def test_the_turn_the_hang_up_closes_ends_as_one_kept_during_the_call_and_the_workspace_is_kept_once(w):
    out = w.create()
    call, sid = out["call_id"], out["session_id"]
    _run(_shell_cred(w), COMMAND)
    hc = w.harness_call(out)
    # the last turn completes as the caller hangs up: the follower never kept it; the end does
    hc["responses"] = [_turn("resp_h1", ASKED, "Done.", COMMAND)]
    w.now[0] += 30
    w.end(sid)
    (t,) = _turns(sid)
    assert t["files"][0]["filename"] == "hello.md" and t["branchable"] is True
    # the turn's checkpoint holds every command the call ran, so the end takes no second one
    assert w.checkpoints == [sid]


def test_a_command_after_the_last_kept_turn_is_kept_by_the_end_as_before(w):
    out, _rid = _said_and_made(w)
    _run(_shell_cred(w), "touch later.txt")                         # a command whose turn the harness never closed
    w.now[0] += 30
    w.end(out["session_id"])
    assert w.checkpoints == [out["session_id"]] * 2


def test_keeping_a_calls_turns_twice_at_once_takes_the_turns_end_once(w):
    out = w.create()
    call = out["call_id"]
    _run(_shell_cred(w), COMMAND)
    w.harness_call(out)["responses"] = [_turn("resp_h1", ASKED, "Done.", COMMAND)]

    async def both():
        await asyncio.gather(gw.REALTIME.keep(call), gw.REALTIME.keep(call))
    asyncio.run(both())
    (t,) = _turns(out["session_id"])
    assert w.acks == 1 and w.checkpoints == [out["session_id"]] and t["files"][0]["filename"] == "hello.md"


def _branch_ready(w, monkeypatch) -> list[dict]:
    restores: list[dict] = []

    async def hydrate(target, params, *, source_sid=None):
        restores.append({"target": target, "source": source_sid, "params": dict(params or {})})
        return httpx.Response(200, json={"ok": True, "restored": True, "branched": True})
    monkeypatch.setattr(gw, "_hydrate_relay", hydrate)
    return restores


def test_a_branch_from_a_calls_turn_is_made_as_a_typed_branch_and_a_new_call_on_it_hears_what_was_said(w, monkeypatch):
    out, rid = _said_and_made(w)
    hc = w.harness_call(out)
    hc["responses"].append(_turn("resp_h2", "And make bye.md too.", "Done: bye.md says goodbye.", "touch bye.md"))
    w.now[0] += 30
    w.end(out["session_id"])
    restores = _branch_ready(w, monkeypatch)
    # the typed route's own steps: the reply checked (_branch_source), the new task made from its point (_branch_prepare)
    info = asyncio.run(gw._branch_source(rid, ORG, "chrn_a", dict(w.who)))
    target = "hsess" + "b" * 32
    asyncio.run(gw._branch_prepare(info, target, ORG, w.who["member"], "realtime", "chrn_a", "Neo", info["workspace"],
                                   dict(w.who), T0 + 100, True))
    assert restores == [{"target": target, "source": out["session_id"],
                         "params": {"branch_commit": f"{1:040x}", "branch_backend": "realtime"}}]
    (imported,) = _turns(target)                                     # up to the reply, not the turn after it
    assert imported["imported"] is True and imported["user"] == ASKED
    assert imported["files"][0]["filename"] == "hello.md"            # its card, copied into the branch
    # a new call placed on the branch starts from what was said in it
    again = w.create(session_id=target)
    told = w.rth.body()["harness"]["instructions"]
    assert again["session_id"] == target and again["continued"] is True
    assert ASKED in told and "hello.md says hello world" in told and "bye.md" not in told
    assert w.graph[again["call_id"]]["rt_prev"] == imported["id"]


def test_a_call_placed_with_branch_from_makes_the_branch_and_goes_on_in_it(w, monkeypatch):
    out, rid = _said_and_made(w)
    w.now[0] += 30
    w.end(out["session_id"])
    restores = _branch_ready(w, monkeypatch)
    placed = w.create(branch_from=rid)
    target = placed["session_id"]
    assert target not in (out["session_id"], placed["call_id"]) and placed["continued"] is True
    assert restores[0]["source"] == out["session_id"] and restores[0]["params"]["branch_commit"] == f"{1:040x}"
    assert json.loads(w.graph[target]["branched_from"]) == {"response_id": rid, "session_id": out["session_id"], "turn": 1}
    assert ASKED in w.rth.body()["harness"]["instructions"]
    (imported,) = _turns(target)
    assert imported["imported"] is True and w.graph[placed["call_id"]]["rt_prev"] == imported["id"]


@pytest.mark.parametrize("client", ["stays", "leaves"])
def test_a_call_placed_as_a_branch_is_not_made_once_its_client_left_the_queue(w, monkeypatch, client):
    """As a typed branch: its place in the queue and its hold of the new task go back, and nothing was made."""
    out, rid = _said_and_made(w)
    w.now[0] += 30
    w.end(out["session_id"])
    restores = _branch_ready(w, monkeypatch)
    before, calls, taken, given = set(w.graph), len(w.calls()), [], []
    lock, unlock = gw._realtime_lock, gw._realtime_unlock

    async def locked(name, ttl):
        taken.append(name)
        return await lock(name, ttl)

    async def unlocked(name):
        given.append(name)
        return await unlock(name)
    monkeypatch.setattr(gw, "_realtime_lock", locked)
    monkeypatch.setattr(gw, "_realtime_unlock", unlocked)

    async def main():
        slot, reads, leaves = asyncio.Semaphore(1), asyncio.Event(), asyncio.Event()
        monkeypatch.setattr(gw, "_global_sem", lambda: slot)
        req = _Req()

        async def receive():
            reads.set()
            await leaves.wait()
            return {"type": "http.disconnect"}
        req.receive = receive
        await slot.acquire()                                         # the box is full
        placing = asyncio.create_task(gw.realtime_session_create("chrn_a", req, rp.SessionBody(branch_from=rid)))
        async with asyncio.timeout(5):
            while not taken:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)
            assert not placing.done() and restores == []
            if client == "leaves":
                await reads.wait()
                leaves.set()
                with pytest.raises(gw.HTTPException) as e:
                    await placing
                assert e.value.status_code == 499
            slot.release()
            if client == "stays":
                await placing
            await slot.acquire()                                     # nobody else waits for it, or has it
    asyncio.run(main())
    claim = [n for n in taken if n.startswith("realtime-session::")]
    assert len(claim) == 1 and claim[0] in given
    if client == "leaves":
        assert restores == [] and set(w.graph) == before and len(w.calls()) == calls
    else:
        assert len(restores) == 1 and len(w.calls()) == calls + 1


def test_a_call_branched_from_a_reply_that_cannot_be_branched_is_refused_and_makes_nothing(w, monkeypatch):
    out = w.create()
    w.harness_call(out)["responses"] = [_turn("resp_h1", "Hello there.", "Hi!")]
    asyncio.run(gw.REALTIME.keep(out["call_id"]))
    w.now[0] += 30
    w.end(out["session_id"])
    sessions = {k for k in w.graph if k.startswith("hsess")}
    restores = _branch_ready(w, monkeypatch)
    with pytest.raises(gw.HTTPException) as e:
        w.create(branch_from=rp.turn_id(out["call_id"], "resp_h1"))
    assert e.value.status_code == 409 and e.value.detail["code"] == "branch_unavailable"
    with pytest.raises(gw.HTTPException) as e:
        w.create(branch_from=rp.turn_id(out["call_id"], "resp_h1"), session_id=out["session_id"])
    assert e.value.status_code == 422
    assert restores == [] and {k for k in w.graph if k.startswith("hsess")} == sessions


def test_a_branch_whose_call_did_not_start_is_not_left_behind(w, monkeypatch):
    out, rid = _said_and_made(w)
    w.now[0] += 30
    w.end(out["session_id"])
    _branch_ready(w, monkeypatch)
    w.rth.create_status = 503                                       # the voice service refuses the call
    with pytest.raises(gw.HTTPException):
        w.create(branch_from=rid)
    branched = [k for k, v in w.graph.items() if v.get("branched_from")]
    assert branched and all(w.graph[b]["status"] == "deleted" for b in branched)    # in no list
    assert all(not [r for r, x in w.graph.items() if x.get("session_id") == b and r.startswith("resp_")]
                            for b in branched)                      # its imported turns removed with it


def test_a_call_says_its_start_and_its_end_on_the_setups_feed_as_a_typed_turn_does(w, monkeypatch):
    """Its end was never said: a page that connected during the call was told of the start alone and drew the task as
    running for minutes after the hang-up. The end comes once the card says it, so a list read on it finds it over."""
    said = []
    monkeypatch.setattr(gw, "_bus_publish", lambda org, hid, member, sid, rid, ev: said.append(
        (org, hid, sid, ev["type"], ev.get("realtime"), w.cards[-1]["status"])))
    monkeypatch.setattr(gw, "_redis_out", None)
    out = w.create()
    sid = out["session_id"]
    assert said == [(ORG, "chrn_a", sid, "harness.turn.started", True, "running")]
    w.now[0] += 30
    w.end(sid)
    assert said[1:] == [(ORG, "chrn_a", sid, "response.completed", True, "completed")]
    w.end(sid)                                              # asked again: it is over already, and says nothing more
    assert len(said) == 2


def test_a_page_that_connects_during_a_call_is_told_of_its_start_and_then_of_its_end(w, monkeypatch):
    monkeypatch.setattr(gw, "_redis_out", None)
    monkeypatch.setattr(gw, "_turn_buffers", {})
    out = w.create()
    sid = out["session_id"]
    assert gw._turn_buffers[sid]["events"][0]["type"] == "harness.turn.started"      # replayed to whoever connects
    q: asyncio.Queue = asyncio.Queue()
    monkeypatch.setattr(gw, "_bus", {gw._bus_topic(ORG, "chrn_a"): {q}})
    w.end(sid)
    assert q.get_nowait()["event"]["type"] == "response.completed" and sid not in gw._turn_buffers


@pytest.mark.parametrize("how", ["the device went away", "nobody ended it"])
def test_a_call_that_breaks_off_without_a_hang_up_says_its_end_too(w, monkeypatch, how):
    out = w.create()
    said = []
    monkeypatch.setattr(gw, "_bus_publish", lambda org, hid, member, sid, rid, ev: said.append((sid, ev["type"], w.cards[-1]["status"])))
    if how == "nobody ended it":
        w.now[0] += 3600 * 3                                # past its limit: the sweep ends it
        assert asyncio.run(gw.REALTIME.sweep()) == 1
    else:
        w.harness_call(out)["events"] = [{"type": "realtime.session.ended", "reason": "device_lost"}]
        asyncio.run(gw.REALTIME.follow(out["call_id"]))     # what the harness says of it, heard by the call's follower
    assert said == [(out["session_id"], "response.completed", "completed")]
