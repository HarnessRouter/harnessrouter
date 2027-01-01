"""Files made while a server is replaced are shown with their task.

A turn whose server goes away is finished by another one (_adopt_orphan_turn). That path collected the files and put
their cards on the live stream, but never wrote the session's changed-files record, so ?changed=true answered the turn
before; and the answer it stored was rebuilt from the trace, which holds no card.

Through the real collection (against a stand-in runner), the real record (local blob store), the real trace and its
replay, the real end of a turn (_resp_execute) for the first one, and the real routes. The runner's polls, the save and
the trace's finalize are stand-ins."""
import asyncio
import io
import json
import os
import pathlib
import sys
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402
import test_served_model_trace as S  # noqa: E402

ORG = "org_adoptfiles"
REAL = {n: getattr(gw, n) for n in ("_blob_put", "_collect_produced", "_trace_flush", "_vertex_upsert", "_vertex_get")}
FIRST = {"charts/q1.png": b"q1" * 10, "charts/q2.png": b"q2" * 10}
SECOND = {"film/scene-1.mp4": b"s1" * 10, "film/scene-2.mp4": b"s2" * 10, "film/cut.mp4": b"ct" * 10}


class _Resp:
    def __init__(self, status, doc):
        self.status_code, self.doc = status, doc

    def json(self):
        return self.doc


class Runner:
    """/produced lists what was written since the last ack, /produced/ack moves on, /file serves each one."""
    def __init__(self):
        self.listing, self.data, self.refuse, self.acks = [], {}, 0, 0

    def wrote(self, files):
        self.listing = [{"path": p, "mtime": 1_700_000_000 + i, "size": len(d)} for i, (p, d) in enumerate(files.items())]
        self.data.update(files)

    async def sandbox(self, path, sid, method="POST", body=None, params=None, **kw):
        if path == "/produced":
            return _Resp(self.refuse, {}) if self.refuse else _Resp(200, {"files": self.listing})
        if path == "/produced/ack":
            self.acks += 1
            self.listing = []
        return _Resp(200, {})

    async def file(self, sid, path, cap):
        return 200, self.data[path], "video/mp4", len(self.data[path])


class Store(S._Store):
    """The control store as both ends of a turn read it; `lost`: another server took the session since."""
    lost = False

    async def lease_still_held(self, org, sid, fence):
        return fence == 7 and not self.lost

    async def resp_get_cursor(self, *a, **k):
        return 1                                  # the first server's words are in the trace already


def _say(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


class World:
    def __init__(self, monkeypatch):
        self.mp, self.runner, self.published = monkeypatch, Runner(), []
        self.sid = "hsessadopt" + os.urandom(5).hex()
        self.base = f"{ORG}/inv_{self.sid}"
        asyncio.run(gw._vertex_upsert(self.sid, {"tenant": ORG, "status": "done", "turn_status": "done", "member_id": "me@local",
                                                 "trace_blob": self.base, "model": "gpt-5.4", "backend": "claude", "harness_id": "h1"}))

    def _collection(self, mp):
        mp.setattr(gw, "_blob_put", REAL["_blob_put"])
        mp.setattr(gw, "_collect_produced", REAL["_collect_produced"])
        mp.setattr(gw, "_sandbox", self.runner.sandbox)
        mp.setattr(gw, "_sandbox_file", self.runner.file)

    def _keep(self, rid, obj, status, prev, created):
        asyncio.run(gw._resp_put(rid, {**obj, "_session_id": self.sid, "_org": ORG, "_member": "me@local",
                                       "_input": [{"role": "user", "content": "go"}]}, ORG, self.sid, prev, status, created, True))

    def own_turn(self, files, store=None):
        """A turn finished by the server that started it."""
        rid, created = "resp_" + os.urandom(8).hex(), time.time()
        self.runner.wrote(files)
        tr = gw._RespTranslator(rid, "gpt-5.4", None, True, created, sid=self.sid)
        with self.mp.context() as mp:
            S._stubs(mp, S._turn([_say("Two charts.")]), [])
            self._collection(mp)
            lease = gw._SessionLease()
            if store is not None:
                mp.setattr(gw, "control_store", store)
                lease.org, lease.sid, lease.owner, lease.fence = ORG, self.sid, rid, 7      # held since its request
            status, produced, _rec = asyncio.run(gw._resp_execute(
                tr, org=ORG, member="me@local", sid=self.sid, backend="claude", chain=["anthropic"], prompt="hi",
                files_in=[], resume=None, emit=lambda ev: asyncio.sleep(0), lease=lease))
        tr.complete(status, produced)
        self._keep(rid, tr._response_obj(status), status, None, created)
        return rid

    def start_turn(self, prev):
        """The second turn as its first server started it, with the agent's first words in the trace."""
        rid, created = "resp_" + os.urandom(8).hex(), time.time()
        asyncio.run(gw._vertex_upsert(self.sid, {"status": "running", "turn_status": "running", "turn_at": str(created),
                                                 "running_response_id": rid, "runner_turn_id": "rt2"}))
        self._keep(rid, {"id": rid, "object": "response", "status": "in_progress", "output": [], "created_at": created},
                   "running", prev, created)
        time.sleep(0.01)
        asyncio.run(gw._trace_flush({"prefix": self.base, "seq": 0, "count": 0, "last_ms": 0, "org": ORG},
                                    {"events": [_say("Here is the film. ")], "n_total": 1}))
        return rid

    def adopt(self, files, status="done", lost=False, raises=False):
        """Another server takes the turn over and finishes it."""
        self.runner.wrote(files)
        store = Store()
        store.lost = lost
        polls = iter([{"done": False, "events": [], "n_total": 1},
                      {"done": False, "events": [_say("All three scenes are cut.")], "n_total": 2},
                      {"done": True, "status": status, "events": [], "n_total": 2}])

        async def sandbox_json(path, sid, *a, **k):
            return next(polls)

        async def checkpoint(sid, rec, **k):
            rec["checkpointed"] = True

        async def nothing(*a, **k):
            return None

        async def no(*a, **k):
            return False

        async def boom(*a, **k):
            raise RuntimeError("the listing blew up")
        v = asyncio.run(gw._vertex_get(self.sid))
        with self.mp.context() as mp:
            self._collection(mp)
            if raises:
                mp.setattr(gw, "_collect_produced", boom)
            for name, fn in (("control_store", store), ("POOL_ENDPOINT", "http://runner"),
                             ("RESP_POLL_S", 0), ("_sandbox_json", sandbox_json), ("_checkpoint", checkpoint),
                             ("_trace_finalize", nothing), ("_turn_cancelled", no), ("_browser_close", nothing),
                             ("_bus_publish", lambda *a, **k: self.published.append(a[-1]))):
                mp.setattr(gw, name, fn)
            assert asyncio.run(gw._adopt_orphan_turn(self.sid, ORG, v)) is True

    def raw(self):
        return asyncio.run(gw._blob_get(f"sessions/{self.sid}/changed.json", kb=gw.RESP_BLOB_KB))

    def get(self, path):
        async def principal(request):
            return {"org": ORG, "member": "me@local"}
        with self.mp.context() as mp:
            mp.setattr(gw, "_principal", principal)
            return TestClient(gw.app).get(path)

    def changed(self):
        r = self.get(f"/v1/sessions/{self.sid}/files?changed=true")
        assert r.status_code == 200, r.text
        return r.json()


def _cards(answer):
    return sorted(a["filename"] for o in answer["output"] if o.get("type") == "message" for p in o["content"]
                  for a in p.get("annotations") or [] if a.get("type") == "container_file_citation")


@pytest.mark.parametrize("status", ["done", "cancelled", "failed"])
def test_a_turn_finished_by_another_server_shows_its_own_files_everywhere(monkeypatch, status):
    w = World(monkeypatch)
    first = w.own_turn(FIRST)
    assert json.loads(w.raw())["response_id"] == first                  # a turn's own end names its turn too
    second = w.start_turn(first)
    w.adopt(SECOND, status=status)
    live = [e["annotation"]["filename"] for e in w.published if e.get("type") == "response.output_text.annotation.added"]
    assert sorted(live) == sorted(SECOND)
    got = w.changed()
    assert sorted(f["path"] for f in got["files"]) == sorted(SECOND) and got["produced"] == 3
    assert got["changed_for"] == second and "reason" not in got
    answer = w.get(f"/v1/responses/{second}").json()
    assert _cards(answer) == sorted(SECOND), answer["output"]           # each once, on the whole answer
    text = "".join(p.get("text", "") for o in answer["output"] if o.get("type") == "message" for p in o["content"])
    assert "Here is the film." in text and "All three scenes are cut." in text
    z = zipfile.ZipFile(io.BytesIO(w.get(f"/v1/sessions/{w.sid}/files/archive?changed=true").content))
    assert sorted(z.namelist()) == sorted(SECOND)


def test_a_turn_finished_by_another_server_that_made_no_file_has_an_empty_record_of_its_own(monkeypatch):
    w = World(monkeypatch)
    second = w.start_turn(w.own_turn(FIRST))
    w.adopt({})
    got = w.changed()
    assert got["files"] == [] and got["produced"] == 0 and got["changed_for"] == second and "reason" not in got


@pytest.mark.parametrize("raises", [False, True], ids=["refused", "raised"])
def test_a_listing_that_failed_leaves_the_record_and_is_said(monkeypatch, capsys, raises):
    w = World(monkeypatch)
    first = w.own_turn(FIRST)
    before = w.raw()
    second = w.start_turn(first)
    w.runner.refuse = 0 if raises else 503
    w.adopt(SECOND, raises=raises)
    assert w.raw() == before and "not written: the collection failed" in capsys.readouterr().out
    assert w.runner.acks == 1                                           # the second's files stay for the next collection
    got = w.changed()
    assert got["files"] == [] and got["changed_for"] == first and got["latest_response_id"] == second
    assert got["reason"] == "no_record_for_latest_turn"
    # and an earlier turn's files are not handed over as this one's in the archive
    none = w.get(f"/v1/sessions/{w.sid}/files/archive?changed=true")
    assert none.status_code == 404 and "no list of files for the latest turn" in none.json()["error"]["message"]


def test_a_listing_that_failed_at_a_turns_own_end_leaves_the_record(monkeypatch):
    w = World(monkeypatch)
    w.own_turn(FIRST)
    before = w.raw()
    w.runner.refuse = 502
    w.own_turn(SECOND)
    assert w.raw() == before


def test_while_a_turn_runs_the_files_of_the_one_before_are_not_its_own(monkeypatch):
    w = World(monkeypatch)
    first = w.own_turn(FIRST)
    w.start_turn(first)
    got = w.changed()
    assert got["files"] == [] and got["changed_for"] == first and got["reason"] == "latest_turn_running"
    none = w.get(f"/v1/sessions/{w.sid}/files/archive?changed=true")
    assert none.status_code == 404 and none.json()["error"]["message"].startswith("The latest turn is still running.")


def test_a_server_that_no_longer_holds_the_session_writes_no_record(monkeypatch, capsys):
    w = World(monkeypatch)
    first = w.own_turn(FIRST)
    before = w.raw()
    w.start_turn(first)
    w.adopt(SECOND, lost=True)
    assert w.raw() == before and "another server holds the session" in capsys.readouterr().out
    assert w.sid not in gw._produced_total


def test_the_first_server_ending_a_turn_that_was_taken_over_writes_no_record(monkeypatch):
    w = World(monkeypatch)
    w.own_turn(FIRST)
    before = w.raw()
    store = Store()
    store.lost = True
    w.own_turn(SECOND, store=store)
    assert w.raw() == before
    store.lost = False
    assert json.loads(w.raw())["response_id"] != w.own_turn(SECOND, store=store) == json.loads(w.raw())["response_id"]


def test_a_record_that_does_not_land_is_tried_once_more_then_said(monkeypatch, capsys):
    tries, lands = [], [False, True, False, False]

    async def put(key, data, kb=None):
        tries.append(key)
        return lands[len(tries) - 1]
    monkeypatch.setattr(gw, "_blob_put", put)
    assert asyncio.run(gw._changed_put("hsess1", [], "resp_a")) is True and len(tries) == 2
    assert asyncio.run(gw._changed_put("hsess1", [], "resp_a")) is False and len(tries) == 4
    assert "tried twice" in capsys.readouterr().out


def test_cards_already_on_the_rebuilt_answer_are_not_added_twice():
    card = {"type": "container_file_citation", "container_id": "s", "file_id": "cfile_1", "filename": "a.png",
            "download_url": "u", "start_index": 0, "end_index": 5}
    cards = {"id": "msg_x", "type": "message", "content": [{"type": "output_text", "text": "done.", "annotations": [card]}]}
    rebuilt = [{"id": "msg_y", "type": "message", "content": [{"type": "output_text", "text": "All done.", "annotations": []}]}]
    once = gw._cards_carried(rebuilt, cards)
    assert once[-1]["content"][0]["annotations"] == [{**card, "end_index": len("All done.")}] and len(once) == 1
    assert gw._cards_carried(once, cards) == once
    bare = {**cards, "content": [{"type": "output_text", "text": "", "annotations": [card]}]}
    tool = [{"type": "function_call", "name": "x", "arguments": "{}", "call_id": "c1"}]
    assert gw._cards_carried(tool, bare) == [*tool, bare]               # a message opened only for the cards
