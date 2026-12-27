"""What a person, an agent or a record reads is whole, and a list is never cut in silence: it is kept whole, or what it
does not list is counted and said, or a list longer than what is kept is refused naming both numbers.

The records a turn kept with the memory tools (counted whole; the note says how many it does not list), the captures a
workspace restore reads (every one), an archive of named or changed files (every one, and every missing name said),
a browser plug's domain lists (refused past 100, naming both numbers), the hosts a browser refused (every one), a
browser screenshot's caption and an imported picture's label (whole).
"""
from __future__ import annotations

import asyncio
import io
import sys
import time
import types
import zipfile
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402  (environment: conftest.py)
import browser_plane  # noqa: E402
import memory_plane  # noqa: E402

ORG = "org.lists"


# ── the records a turn kept with the memory tools ───────────────────────────────────────────────
def test_every_record_a_turn_kept_is_counted_and_the_note_says_how_many_it_does_not_list(monkeypatch):
    store: dict = {}

    async def vget(sid):
        return dict(store.get(sid) or {})

    async def vput(sid, props):
        store.setdefault(sid, {}).update(props)
    notes = []

    async def note(rid, n):
        notes.append(n)

    async def no_memory(org, mid):
        return None
    monkeypatch.setattr(gw, "_vertex_get", vget)
    monkeypatch.setattr(gw, "_vertex_upsert", vput)
    monkeypatch.setattr(gw, "_turn_memory_note", note)
    monkeypatch.setattr(memory_plane, "_load", no_memory)
    asyncio.run(gw._memories_kept_add("s1", [{"id": f"r{i}", "memory_id": "m"} for i in range(150)]))
    asyncio.run(gw._memories_kept_add("s1", [{"id": f"r{i}", "memory_id": "m"} for i in range(150, 320)]))
    kept, more = asyncio.run(gw._memories_kept("s1"))
    assert len(kept) == gw._KEPT_LISTED == 200 and more == 120
    assert kept[-1] == {"id": "r319", "memory_id": "m"} and kept[0] == {"id": "r120", "memory_id": "m"}
    asyncio.run(gw._memories_note(ORG, "s1", "resp_1", kept, [], kept_more=more))
    assert notes[-1]["remembered"] == 320 and notes[-1]["not_listed"] == 120 and len(notes[-1]["records"]) == 200
    # a turn that kept fewer than the list holds says nothing of the kind
    asyncio.run(gw._memories_kept_add("s2", [{"id": "only", "memory_id": "m"}]))
    kept, more = asyncio.run(gw._memories_kept("s2"))
    asyncio.run(gw._memories_note(ORG, "s2", "resp_2", kept, [], kept_more=more))
    assert notes[-1]["remembered"] == 1 and "not_listed" not in notes[-1]


# ── an archive of named or changed files ────────────────────────────────────────────────────────
async def _async_value(v):
    return v


def _wire(monkeypatch, tmp_path, files: dict):
    monkeypatch.setattr(gw, "_owned_session", lambda request, sid: _async_value(("org", {})))
    monkeypatch.setattr(gw, "_reap_spool_dir", lambda: None)
    monkeypatch.setattr(gw, "_WS_TAR_DIR", str(tmp_path))

    async def bytes_of(sid, fid):
        path = gw._wf_path(fid)
        data = files.get(path)
        return None if data is None else (data, "text/plain", path)
    monkeypatch.setattr(gw, "_container_file_bytes", bytes_of)


def test_an_archive_of_named_files_holds_every_one_asked_for(monkeypatch, tmp_path):
    files = {f"out/f{i:03}.txt": b"x" for i in range(250)}
    _wire(monkeypatch, tmp_path, files)
    ids = ",".join(gw._wf_id(p) for p in files)
    r = TestClient(gw.app).get(f"/v1/sessions/s1/files/archive?files={ids}")
    assert r.status_code == 200
    assert sorted(zipfile.ZipFile(io.BytesIO(r.content)).namelist()) == sorted(files)


def test_an_archive_of_a_turns_changed_files_holds_every_one(monkeypatch, tmp_path):
    files = {f"out/f{i:03}.txt": b"x" for i in range(250)}
    _wire(monkeypatch, tmp_path, files)

    async def blob_get(key, kb=None):
        import json
        return json.dumps({"files": [{"file_id": gw._wf_id(p), "path": p} for p in files]}).encode()
    monkeypatch.setattr(gw, "_blob_get", blob_get)
    r = TestClient(gw.app).get("/v1/sessions/s1/files/archive?changed=true")
    assert r.status_code == 200
    assert sorted(zipfile.ZipFile(io.BytesIO(r.content)).namelist()) == sorted(files)


def test_an_archive_refused_for_missing_files_names_every_one(monkeypatch, tmp_path):
    files = {"README.md": b"c", **{f"out/gone{i}.json": None for i in range(8)}}
    _wire(monkeypatch, tmp_path, files)
    ids = ",".join(gw._wf_id(p) for p in files)
    r = TestClient(gw.app).get(f"/v1/sessions/s1/files/archive?files={ids}")
    assert r.status_code == 404 and "8 of 9 files" in r.text
    assert all(f"out/gone{i}.json" in r.text for i in range(8)) and "…" not in r.text


# ── a browser plug's domain lists, and the hosts a browser refused ──────────────────────────────
def test_a_domain_list_is_kept_whole_and_one_past_what_is_kept_is_refused_naming_both_numbers():
    hundred = [f"site{i}.example" for i in range(100)]
    assert gw._plug_domains_ok(hundred, "allow_domains") == hundred
    with pytest.raises(gw.HTTPException) as e:
        gw._plug_domains_ok(hundred + ["one-more.example"], "allow_domains")
    said = str(e.value.detail)
    assert e.value.status_code == 400 and "at most 100 domain names; this one has 101" in said


def test_every_host_a_browser_refused_is_on_its_session_record():
    rec = {"created": time.time() - 60, "last_used": time.time(), "blocked": [f"h{i}.internal" for i in range(25)]}
    out = asyncio.run(browser_plane.close_session_browser(rec, None))
    assert out["blocked"] == [f"h{i}.internal" for i in range(25)]


# ── a screenshot's caption, an imported picture's label ─────────────────────────────────────────
def _png() -> bytes:
    raw = b"\x00\x10\x20\x30\x10\x20\x30"

    def chunk(t: bytes, d: bytes) -> bytes:
        return len(d).to_bytes(4, "big") + t + d + zlib.crc32(t + d).to_bytes(4, "big")
    ihdr = (2).to_bytes(4, "big") + (1).to_bytes(4, "big") + b"\x08\x02\x00\x00\x00"
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def test_a_screenshots_caption_is_kept_whole(monkeypatch):
    caption = "Screenshot of https://example.com/ (" + "A long page title " * 40 + "END)"
    stored = []

    async def media_store(sid, kind, data, meta):
        stored.append(meta)
        return {"media_id": "md_1"}

    async def nothing(*a, **k):
        return None

    class Session:
        allow, deny, host_cache, pointer, opened, closed = [], [], {}, None, False, False

        def __init__(self):
            self.lock = asyncio.Lock()

    async def call(s, tool, args):
        return ("image", _png(), caption)

    async def get_rec(sid):
        return {"vendor_id": "v1"}

    async def attach(rec):
        return Session()
    monkeypatch.setattr(browser_plane, "configured", lambda: True)
    monkeypatch.setattr(browser_plane.registry, "get", get_rec)
    monkeypatch.setattr(browser_plane.registry, "bump", nothing)
    monkeypatch.setattr(browser_plane, "attach", attach)
    monkeypatch.setattr(browser_plane, "call", call)
    monkeypatch.setattr(browser_plane, "viewport_of", nothing)
    monkeypatch.setattr(gw, "_media_store", media_store)
    monkeypatch.setattr(gw, "_plug_call_record", nothing)
    monkeypatch.setattr(gw, "_browser_notice", lambda *a, **k: None)
    spec = {"risk": "read"}
    asyncio.run(gw._browser_plug_call(1, "h1", "s1", ORG, "ws", "screenshot", spec, {},
                                      {"allow_domains": [], "deny_domains": []}, time.time()))
    assert stored and stored[0]["caption"] == caption


def test_an_imported_pictures_label_is_kept_whole(monkeypatch):
    label = "The product photo from the March shoot, " + "front and side views " * 30 + "END"
    stored = []

    async def route(hid, sid, eid, request):
        return ORG, {}, {}

    async def media_store(sid, kind, data, meta):
        stored.append(meta)
        raise gw.media_plane.MediaError("kept nothing here")
    monkeypatch.setattr(gw, "_media_route", route)
    monkeypatch.setattr(gw, "_media_store", media_store)
    request = types.SimpleNamespace(headers={"x-media-label": label}, body=lambda: _async_value(_png()))
    with pytest.raises(gw.HTTPException):
        asyncio.run(gw.post_media_import("h1", "mcp.media", "s1", request))
    assert stored and stored[0]["prompt"] == label
