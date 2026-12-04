"""A clip placed on the canvas while it renders becomes the clip.

Seen on a film whose agent sent six clips to render and placed all six on the canvas while they rendered. Five
placeholders became their clips. Shot 2's stayed "running" for good, though its job succeeded and was paid for: the
job's record had no element id, so the landing had no placeholder to swap.

How the id was lost: `place` read the job, drew the placeholder, then saved its whole copy of the job, element id
included, OUTSIDE the job's lock. A poll of the same job was in flight under the lock, holding a copy read before
`place` saved. When the poll finished it saved its copy, element id empty, over the one `place` had just written.

A second way to the same dead placeholder, with no lost write at all: the job lands between `place`'s read and its
save. The landing finds no element id and swaps nothing, and `place` has drawn a "running" placeholder for a finished
render. Worse, `place` then saves the copy it read, "running" and not metered, over the landed job.

What these pin:
  - `place` ties a job to its placeholder under the job's own lock, on a fresh read, and a job that finished, or
    failed, while it was being placed has its placeholder swapped or failed then and there;
  - the tie is written ALONE: a save never writes the element id, and the tie writes nothing else, so no older copy
    of a job can untie it, and the tie never puts an older copy over a job that has landed.

The job store underneath is the gateway's own record code (`_media_job_save`, `_media_job_get`) over a store with the
local store's semantics (an upsert sets the properties it names and keeps the rest); the last test runs on the local
store itself.
"""
from __future__ import annotations

import asyncio
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import backing  # noqa: E402

SID = "hsess_place"
JID = "mjob_place1"
LABEL = "MediaJob"


def _job(status="running", **kw):
    return {"id": JID, "session": SID, "org": "org.x", "harness": "h1", "capability": "image_to_video",
            "model": "kling-v3", "provider": "p1", "provider_task_id": "t1", "status": status, "element_id": "",
            "media_id": "", "seconds": 0.0, "width": 0, "height": 0, "usd": 0.56, "metered": "",
            "params": {"prompt": "shot two"}, "attempts": [], **kw}


_LANDED = {"status": "succeeded", "media_id": "med_shot2", "seconds": 5.0, "width": 720, "height": 1280}


class MemGraph:
    """A store with the local store's semantics: properties are strings, and an upsert merges (it sets the properties
    it names and keeps the rest)."""

    def __init__(self):
        self.v: dict[str, tuple[str, dict]] = {}

    async def get(self, vid, label=None):
        row = self.v.get(vid)
        if not row or (label is not None and row[0] != label):
            return None
        return {"id": vid, **copy.deepcopy(row[1])}

    async def upsert(self, label, vid, props, *, raise_on_fail=False):
        old = self.v.get(vid, (label, {}))[1]
        self.v[vid] = (label, {**old, **{k: str(v) for k, v in props.items()}})


class Graph:
    """The store as the gateway reaches it: every write it is asked for logged, and a hook that runs right after the
    Nth read of the job, to put a landing exactly where the race put it. A hook's own writes are not logged."""

    def __init__(self, inner):
        self.inner, self.writes, self.reads, self.after_read, self.quiet = inner, [], 0, {}, False

    async def get(self, vid, label=None):
        got = await self.inner.get(vid, label=label)
        if vid == JID:
            self.reads += 1
            hook = self.after_read.pop(self.reads, None)
            if hook:
                self.quiet = True
                try:
                    await hook()
                finally:
                    self.quiet = False
        return got

    async def upsert(self, label, vid, props, *, raise_on_fail=False):
        if not self.quiet:
            self.writes.append((vid, dict(props)))
        await self.inner.upsert(label, vid, props, raise_on_fail=raise_on_fail)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def _install(monkeypatch, inner):
    graph = Graph(inner)
    st = {"graph": graph, "scene": {"elements": [], "files": {}, "meta": {"rev": 0}}, "reported": []}

    async def scene_read(sid):
        return copy.deepcopy(st["scene"])

    async def scene_write(sid, scene):
        scene["meta"] = {**(scene.get("meta") or {}), "rev": int((scene.get("meta") or {}).get("rev") or 0) + 1}
        st["scene"] = copy.deepcopy(scene)
        return scene["meta"]["rev"]

    async def meta(sid, med):
        return {"media_id": med, "mime": "video/mp4", "kind": "video"}

    monkeypatch.setattr(app.BACKING, "graph", graph)
    monkeypatch.setattr(app, "_media_job_locks", {})
    monkeypatch.setattr(app, "_media_scene_read", scene_read)
    monkeypatch.setattr(app, "_media_scene_write", scene_write)
    monkeypatch.setattr(app, "_media_meta", meta)
    monkeypatch.setattr(app, "_media_url", lambda hid, entry, sid, med: f"/m/{med}")
    monkeypatch.setattr(app, "_report_usage", lambda *a, **k: st["reported"].append((a, k)))
    asyncio.run(app._media_job_save(_job()))
    graph.writes.clear()
    graph.reads = 0
    return app, st


@pytest.fixture
def store(monkeypatch):
    return _install(monkeypatch, MemGraph())


def _record(st) -> dict:
    return asyncio.run(st["graph"].inner.get(JID, label=LABEL)) or {}


def _lands(app, st, **change):
    """A landing (or a failure) as the poll writes it: the job read fresh, ended, and saved whole."""
    async def hook():
        job = app._media_job_out(await st["graph"].inner.get(JID, label=LABEL))
        job.update(change)
        await app._media_job_save(job)
    return hook


def _place(app):
    res = asyncio.run(app._media_tool_call("place", {"items": [{"job_id": JID, "shot": "Shot 2"}]},
                                           "h1", SID, "org.x", "mcp.media"))
    assert res.get("isError") is not True, res
    return json.loads(res["content"][0]["text"])["placed"][0]["element_id"]


def _el(st, eid):
    el = next(e for e in st["scene"]["elements"] if e["id"] == eid)
    return el["customData"]["media"]


def test_a_poll_in_flight_never_erases_the_placeholder_it_will_land_on(store):
    app, st = store

    async def run():
        lock = app._media_job_lock(JID)
        held, release = asyncio.Event(), asyncio.Event()

        async def poll_in_flight():
            # what _media_job_advance does: under the lock, read the job, talk to the provider, save the copy it read
            async with lock:
                stale = await app._media_job_get(JID)
                held.set()
                await release.wait()
                stale["last_poll"] = "running"
                await app._media_job_save(stale)

        poller = asyncio.create_task(poll_in_flight())
        await held.wait()
        placing = asyncio.create_task(app._media_tool_call(
            "place", {"items": [{"job_id": JID, "shot": "Shot 2"}]}, "h1", SID, "org.x", "mcp.media"))
        for _ in range(20):
            await asyncio.sleep(0)
        release.set()
        await poller
        return await placing

    res = asyncio.run(run())
    eid = json.loads(res["content"][0]["text"])["placed"][0]["element_id"]
    assert _record(st).get("element_id") == eid, "the poll's older copy was saved over the placeholder's id"
    assert _el(st, eid)["status"] == "running"


def test_a_job_that_landed_while_it_was_placed_swaps_its_placeholder_then_and_there(store):
    app, st = store
    # place reads the job running; before it ties it, the job lands. The landing saw no element id and swapped nothing.
    st["graph"].after_read[1] = _lands(app, st, **_LANDED)
    eid = _place(app)
    m = _el(st, eid)
    assert m["status"] == "ready" and m["mediaId"] == "med_shot2", m
    rec = _record(st)
    assert rec.get("element_id") == eid and rec["status"] == "succeeded"


def test_a_job_that_failed_while_it_was_placed_fails_its_placeholder(store):
    app, st = store
    st["graph"].after_read[1] = _lands(app, st, status="failed", error="The render failed.")
    eid = _place(app)
    assert _el(st, eid)["status"] == "failed"
    assert _record(st).get("element_id") == eid


def test_a_running_job_is_tied_and_no_older_copy_of_it_unties_it(store):
    app, st = store
    # a copy of the job read before it was placed, saved after: a film being cut saves its progress from its own copy,
    # outside the job's lock, and any other path holding an older copy saves the same way
    older = asyncio.run(app._media_job_get(JID))
    eid = _place(app)
    assert _el(st, eid)["status"] == "running" and not _el(st, eid).get("mediaId")
    assert _record(st).get("element_id") == eid
    older["progress"] = "1/2 shots"
    asyncio.run(app._media_job_save(older))
    assert _record(st).get("element_id") == eid, "a save of an older copy of the job untied its placeholder"
    # and its landing, which reads the job fresh under the lock, finds it
    landed = dict(asyncio.run(app._media_job_get(JID)), **_LANDED)
    asyncio.run(app._media_element_ready(landed, {"media_id": "med_shot2", "mime": "video/mp4", "seconds": 5.0,
                                                  "width": 720, "height": 1280}))
    assert _el(st, eid)["status"] == "ready"


def test_a_job_placed_after_it_landed_is_ready_at_once_and_only_its_tie_is_written(store):
    app, st = store
    asyncio.run(_lands(app, st, **_LANDED)())
    landed = _record(st)
    st["graph"].writes.clear()
    eid = _place(app)
    assert _el(st, eid)["status"] == "ready" and _el(st, eid)["mediaId"] == "med_shot2"
    assert [w for w in st["graph"].writes if w[0] == JID] == [(JID, {"element_id": eid})], \
        "placing the job wrote its whole record back, not just the tie"
    assert _record(st) == {**landed, "element_id": eid}


def test_the_tie_never_writes_an_older_copy_over_a_landed_job_on_the_local_store(monkeypatch, tmp_path):
    """The partial write itself, on the store a self-hosted gateway runs on: whatever `place` read, its tie writes
    the element id and nothing else, so a job that landed (and was metered) stays landed. A whole-job save from here
    would put "running, not metered" back over it, and the next poll would land and bill the same render again."""
    _, st = _install(monkeypatch, backing.SqliteGraphStore(str(tmp_path / "graph.db")))
    st["graph"].after_read[1] = _lands(app, st, **_LANDED)      # lands right after place read it running
    eid = _place(app)
    rec = _record(st)
    assert rec["status"] == "succeeded", "the placing wrote its older, running copy over the landed job"
    assert rec["media_id"] == "med_shot2" and rec["metered"] == "1" and float(rec["seconds"]) == 5.0
    assert rec["element_id"] == eid
    assert [w for w in st["graph"].writes if w[0] == JID] == [(JID, {"element_id": eid})]
    assert len(st["reported"]) == 1, "the render was metered more than once"
