"""A render lands on its placeholder whichever copy of its job lands it.

The landing looked for the placeholder by the element id held in the copy of the job that landed, and only that. The
bind writes the element id into the job's record, but not every copy that lands is read after the bind: a film is cut
from the copy its export started with, and that copy's element id is empty. So a film placed on the canvas while it
was being cut landed, was stored, and its placeholder said "running" for good.

The placeholder itself always carries its job's id (`media_plane.media_element` writes `jobId`, a film's included).

What these pin:
  - a landing, or a failure, finds its placeholder by the placeholder's own job id as well as by the element id;
  - a render whose placeholder is not on the canvas (never placed, or taken off) never writes the scene;
  - a film placed while it is being cut becomes the film when it lands.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import backing  # noqa: E402
import media_plane  # noqa: E402

JID = "mjob_onelanding1"
SID = "hsess_one"


def _job(**kw):
    return {"id": JID, "session": SID, "org": "org.x", "harness": "h1", "capability": "image_to_video",
            "model": "kling-v3", "provider": "p1", "provider_task_id": "t1", "status": "running",
            "usd": 0.56, "metered": "", "next_poll_at": 0, "element_id": "", "media_id": "",
            "params": {"prompt": "x"}, "attempts": [], **kw}


@pytest.fixture
def scene(monkeypatch):
    st = {"scene": {"elements": [
        {"id": "el_ph", "type": "embeddable", "customData": {"media": {"v": 1, "kind": "video", "status": "running",
                                                                       "jobId": JID}}},
        {"id": "el_other", "type": "embeddable", "customData": {"media": {"v": 1, "kind": "video", "status": "running",
                                                                          "jobId": "mjob_someoneelse"}}}]}}

    async def touch(sid, mutate):
        out = mutate(st["scene"])
        return 2, out

    async def read(sid):
        return st["scene"]

    monkeypatch.setattr(app, "_media_scene_touch", touch)
    monkeypatch.setattr(app, "_media_scene_read", read)
    monkeypatch.setattr(app, "_media_url", lambda *a: "/m")
    return app, st


def _status(st, eid):
    return next(e for e in st["scene"]["elements"] if e["id"] == eid)["customData"]["media"]["status"]


def test_a_landing_finds_its_placeholder_by_the_placeholders_own_job_id(scene):
    app, st = scene
    asyncio.run(app._media_element_ready(_job(status="succeeded", element_id=""),
                                         {"media_id": "med_9", "mime": "video/mp4", "seconds": 5.0, "width": 720,
                                          "height": 1280}))
    assert _status(st, "el_ph") == "ready" and _status(st, "el_other") == "running"


def test_a_failure_finds_its_placeholder_the_same_way(scene):
    app, st = scene
    asyncio.run(app._media_element_failed(_job(status="failed", element_id="")))
    assert _status(st, "el_ph") == "failed" and _status(st, "el_other") == "running"


def test_a_render_nobody_placed_never_writes_the_scene(scene, monkeypatch):
    """Never placed (no element id, no placeholder naming it), or placed and then taken off the canvas (an element id
    the scene no longer holds): either way there is nothing to swap, and the scene is not written."""
    app, st = scene
    wrote = []

    async def touch(sid, mutate):
        wrote.append(sid)
        return 2, None

    monkeypatch.setattr(app, "_media_scene_touch", touch)
    for eid in ("", "el_taken_off"):
        asyncio.run(app._media_element_ready(_job(id="mjob_unplaced", status="succeeded", element_id=eid),
                                             {"media_id": "med_9", "mime": "video/mp4"}))
        asyncio.run(app._media_element_failed(_job(id="mjob_unplaced", status="failed", element_id=eid)))
    assert wrote == [], f"the scene was written {len(wrote)} times for a render with no placeholder on it"


# ── a film placed while it is being cut ──────────────────────────────────────────────────────────
def test_a_film_placed_while_it_was_being_cut_becomes_the_film_when_it_lands(monkeypatch, tmp_path):
    """The real export start, `place` and the export run, on the local store. Only the cut itself (ffmpeg) and the
    check of the finished file are stood in for, so this runs on a box without ffmpeg.

    The film is placed while it is still being cut: the bind writes the element id into the job's record, and the
    export lands from its own copy, whose element id is still empty."""
    graph = backing.SqliteGraphStore(str(tmp_path / "graph.db"))
    shot = media_plane.media_element("video", x=0, y=0, media_id="med_shot1", status="ready", seconds=2.0,
                                     width=320, height=180)
    st = {"scene": {**media_plane.new_scene(), "elements": [shot]}}
    st["scene"]["timeline"]["shots"] = [{"elementId": shot["id"], "inS": 0, "outS": 2.0}]
    cut = threading.Event()

    async def scene_read(sid):
        return copy.deepcopy(st["scene"])

    async def scene_write(sid, scene):
        scene["meta"] = {**(scene.get("meta") or {}), "rev": int((scene.get("meta") or {}).get("rev") or 0) + 1}
        st["scene"] = copy.deepcopy(scene)
        return scene["meta"]["rev"]

    async def meta(sid, med):
        return {"media_id": med, "ext": "mp4", "mime": "video/mp4", "kind": "video", "seconds": 2.0}

    async def blob_to_file(key, path, kb=None):
        Path(path).write_bytes(b"shot bytes")
        return 10

    def assemble(shots, tracks, *, fps, resolution, out_path, overlays=None):
        assert cut.wait(10), "the film was never let through the cut"
        Path(out_path).write_bytes(b"film bytes")
        return {"seconds": 2.0, "bytes": 10}

    async def store(sid, kind, data, meta, *, path=None):
        return {"media_id": "med_film", "kind": kind, "ext": "mp4", "mime": "video/mp4", "bytes": os.path.getsize(path),
                "width": 320, "height": 180, "seconds": 2.0}

    monkeypatch.setattr(app.BACKING, "graph", graph)
    monkeypatch.setattr(app, "_media_job_locks", {})
    monkeypatch.setattr(app, "_media_scene_locks", {})
    monkeypatch.setattr(app, "_media_scene_read", scene_read)
    monkeypatch.setattr(app, "_media_scene_write", scene_write)
    monkeypatch.setattr(app, "_media_meta", meta)
    monkeypatch.setattr(app, "_blob_to_file", blob_to_file)
    monkeypatch.setattr(app, "_media_store", store)
    monkeypatch.setattr(app, "_media_url", lambda hid, entry, sid, med: f"/m/{med}")
    monkeypatch.setattr(media_plane, "assemble", assemble)

    async def run():
        film = await app._media_export_start("h1", SID, "org.x", "mcp.media", "")
        res = await app._media_tool_call("place", {"items": [{"job_id": film["id"]}]}, "h1", SID, "org.x",
                                         "mcp.media")
        assert res.get("isError") is not True, res
        eid = json.loads(res["content"][0]["text"])["placed"][0]["element_id"]
        placed = media_plane.media_of(next(e for e in st["scene"]["elements"] if e["id"] == eid))
        assert placed.get("status") == "running" and placed.get("jobId") == film["id"]
        cut.set()
        for _ in range(500):
            rec = await graph.get(film["id"], label=app._MEDIA_JOB_LABEL) or {}
            if rec.get("status") != "running":
                break
            await asyncio.sleep(0.01)
        return film, eid, rec

    film, eid, rec = asyncio.run(run())
    assert rec.get("status") == "succeeded" and rec.get("media_id") == "med_film", rec
    # Not asserted: that the job's record holds the element id. The film's progress saves run alongside the placing
    # and the local store merges each write from its own read, so the tie can be written over; the landing does not
    # depend on it.
    assert film.get("element_id") == "", "the export's own copy of its job was expected to hold no element id"
    m = media_plane.media_of(next(e for e in st["scene"]["elements"] if e["id"] == eid))
    assert m.get("status") == "ready", f"the film landed and its placeholder still says {m.get('status')!r}"
    assert m.get("mediaId") == "med_film"
    assert next(e for e in st["scene"]["elements"] if e["id"] == eid).get("link") == "/m/med_film"
