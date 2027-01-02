"""A file put into a session's workspace between turns is in its list, its archive and its share page at once.

Self-hosted, PUT /v1/sessions/{sid}/files/{path} writes the live directory and keeps a copy; the list, the archive and
the links by path read the archive saved when the last turn ended, which holds neither. A task with one file sent with
its message and a second one put there listed only the first until the next turn ended, and a file somebody replaced
was listed and downloaded as it was before. Everything here is the gateway's own code and its local store; only the
runner's file door is a stand-in.
"""
from __future__ import annotations

import base64
import io
import json
import sys
import tarfile
import time
import uuid
import zipfile
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402  (environment: conftest.py)
import backing  # noqa: E402

pytestmark = pytest.mark.asyncio
BIG = b"b" * (3 * 1024 * 1024)


def _tar(files: dict[str, bytes], taken: float) -> bytes:
    """A checkpoint as the runner packs it: the files, their git folder written just before, and names with `./`."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in {**files, ".git/logs/HEAD": b"x"}.items():
            m = tarfile.TarInfo(f"./{name}")
            m.size, m.mtime = len(data), int(taken if name.startswith(".git/") else taken - 60)
            tf.addfile(m, io.BytesIO(data))
    return buf.getvalue()


@pytest.fixture
async def box(monkeypatch, tmp_path):
    """One shared session in the local store, its owner, and the runner's file door over a plain dict."""
    sid, token, live = "hsess" + uuid.uuid4().hex, "shr" + uuid.uuid4().hex, {}
    await gw.BACKING.graph.upsert("HarnessSession", sid, {"tenant": "local", "status": "done", "turn_status": "done",
                                                          "shared": "1", "share_token": token})

    async def door(request):
        path = request.url.params["path"]
        if request.method == "PUT":
            live[path] = await request.aread()
            return httpx.Response(200, json={"written": True})
        return httpx.Response(200, content=live[path]) if path in live else httpx.Response(404)

    async def who(_request):
        return {"org": "local", "member": "me@local"}

    async def record(**props):
        await gw.BACKING.graph.upsert("HarnessSession", sid, props)
    ws = backing.RunnerWorkspaceFiles("http://runner", "", gw.BACKING.blob, gw.RESP_BLOB_KB, gw.BLOB_KB, gw._ws_blob)
    ws._client = httpx.AsyncClient(transport=httpx.MockTransport(door))
    monkeypatch.setattr(gw.BACKING, "workspace", ws, raising=False)
    monkeypatch.setattr(gw, "_principal", who)
    monkeypatch.setattr(gw, "_APP_WRITE_AT", {})          # as after a restart: only the record knows
    monkeypatch.setattr(gw, "_WS_TAR_DIR", str(tmp_path))

    class Box:
        pass
    b = Box()
    b.sid, b.record, b.live, b.ws, b.token = sid, record, live, ws, token

    async def turn_ended(files, taken=None):
        assert await gw.BACKING.blob.put(gw.BLOB_KB, gw._ws_blob(sid), _tar(files, taken or time.time() - 5))
        gw._ws_changed(sid)

    async def put(path, data):
        import base64
        r = await gw.write_session_file(sid, path, gw.WorkspaceWrite(content_b64=base64.b64encode(data).decode()), None)
        assert r["written"] is True

    async def listed():
        return {f["path"]: f for f in (await gw.session_workspace_files(sid, None))["files"]}

    async def zipped():
        r = await gw.session_files_archive(sid, None)
        with zipfile.ZipFile(r.path) as z:
            assert len(z.namelist()) == len(set(z.namelist())), "a file twice in the archive"
            return {n: z.read(n) for n in z.namelist()}

    async def shared():
        return {f["path"]: f["bytes"] for f in (await gw.share_files(token))["files"]}

    async def linked(path):
        return (await gw.artifact_by_path(sid, path, None)).body
    b.turn_ended, b.put, b.listed, b.zipped, b.shared, b.linked = turn_ended, put, listed, zipped, shared, linked
    yield b
    await ws._client.aclose()


async def test_a_file_put_after_the_turn_is_listed_beside_the_one_sent_with_it(box):
    await box.turn_ended({"gate.txt": b"blue card"})
    await box.listed()                                   # the list was read before: what it cached does not stand
    await box.put("plans/big.bin", BIG)
    files = await box.listed()
    assert {p: f["bytes"] for p, f in files.items()} == {"gate.txt": 9, "plans/big.bin": len(BIG)}
    # the id the list gives opens it, and so do the archive, the share page and the link by path
    got = await gw._container_file_bytes(box.sid, files["plans/big.bin"]["file_id"])
    assert got[0] == BIG and got[2] == "plans/big.bin"
    assert await box.zipped() == {"gate.txt": b"blue card", "plans/big.bin": BIG}
    assert await box.shared() == {"gate.txt": 9, "plans/big.bin": len(BIG)}
    assert await box.linked("plans/big.bin") == BIG


async def test_a_file_replaced_after_the_turn_is_the_new_one_everywhere(box):
    await box.turn_ended({"notes.md": b"old"})
    await box.put("notes.md", b"newer words")
    assert (await box.listed())["notes.md"]["bytes"] == 11
    assert await box.zipped() == {"notes.md": b"newer words"}
    assert await box.shared() == {"notes.md": 11}
    assert await box.linked("notes.md") == b"newer words"


async def test_a_file_too_large_for_the_cached_pass_is_still_the_new_one(box, monkeypatch):
    monkeypatch.setattr(gw, "_WS_FILE_CAP", 4)
    await box.turn_ended({"notes.md": b"old"})
    await box.put("notes.md", b"newer words")
    assert await box.linked("notes.md") == b"newer words"
    assert "notes.md" not in await box.shared()          # left out for its size, never the old one in its place


async def test_a_put_before_any_turn_saved_the_workspace_is_listed(box):
    with pytest.raises(gw.HTTPException) as e:
        await box.listed()
    assert e.value.status_code == 404
    await box.put("plan.md", b"plan")
    assert set(await box.listed()) == {"plan.md"} and await box.zipped() == {"plan.md": b"plan"}


async def test_what_the_agent_did_with_the_file_in_a_later_turn_stands(box):
    await box.put("draft.md", b"by a person")
    await box.put("kept.md", b"by a person too")
    # the next turn removed one and rewrote the other; its archive is the newer word on both
    await box.turn_ended({"kept.md": b"by the agent"}, taken=time.time() + 5)
    assert {p: f["bytes"] for p, f in (await box.listed()).items()} == {"kept.md": 12}
    assert await box.zipped() == {"kept.md": b"by the agent"}


async def test_cold_restore_keeps_the_agents_changes_and_only_replays_later_app_saves(box, monkeypatch):
    await box.put("draft.md", b"old draft")
    await box.put("sheet.json", b"old sheet")
    # The agent deletes one file and rewrites the other without producing a new capture.
    del box.live["draft.md"]
    box.live["sheet.json"] = b"agent edit"

    async def runner(request):
        if request.url.path == "/checkpoint":
            # A Git timestamp can predate the save (the archive stores whole seconds).
            return httpx.Response(200, content=_tar(box.live, time.time() - 1))
        assert request.url.path == "/hydrate"
        box.live.clear()
        with tarfile.open(fileobj=io.BytesIO(request.content)) as tf:
            for m in tf.getmembers():
                if not m.name.startswith("./.git/"):
                    box.live[m.name.removeprefix("./")] = tf.extractfile(m).read()
        return httpx.Response(200, json={"restored": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(runner)) as client:
        monkeypatch.setattr(gw, "_relay_client", lambda: client)
        monkeypatch.setattr(gw, "POOL_ENDPOINT", "http://runner")
        rec = {}
        await gw._checkpoint(box.sid, rec)
        assert rec["checkpointed"]
        await box.put("notes.md", b"later save")
        files = await box.listed()
        assert set(files) == {"sheet.json", "notes.md"}
        assert (await gw._container_file_bytes(box.sid, files["sheet.json"]["file_id"]))[0] == b"agent edit"
        assert await box.zipped() == {"sheet.json": b"agent edit", "notes.md": b"later save"}
        await gw._hydrate(box.sid, rec, force=True)
    assert rec["hydrated"]
    assert box.live == {"sheet.json": b"agent edit", "notes.md": b"later save"}
    assert rec["app_writes_reapplied"] == 1


@pytest.mark.parametrize("fails", ["the write", "the read of what was saved"])
async def test_a_save_that_could_not_be_put_back_is_tried_again(box, monkeypatch, capsys, fails):
    """The turn's own checkpoint is newer than the save, so no later restore would put it back."""
    for name in ("a.md", "b.md"):
        await box.put(name, b"by a person")
    box.live.clear()                                     # a cold sandbox
    monkeypatch.setattr(gw, "_REAPPLY_PAUSES", (0, 0), raising=False)
    on, name = (gw.BACKING.workspace, "write") if fails == "the write" else (gw, "_capture_state")
    real, calls = getattr(on, name), []

    async def once(*a, **k):
        calls.append(a[1] if fails == "the write" else "")
        if len(calls) == 1:
            raise httpx.ConnectError("gone for a moment")
        return await real(*a, **k)
    monkeypatch.setattr(on, name, once)
    assert await gw._reapply_app_writes(box.sid, 1.0) == 2
    assert box.live == {"a.md": b"by a person", "b.md": b"by a person"}
    assert len(calls) == (3 if fails == "the write" else 2)      # only what failed is asked again
    assert "not put back" not in capsys.readouterr().out


async def test_a_save_that_can_never_be_put_back_ends_the_tries_and_is_logged(box, monkeypatch, capsys):
    await box.put("a.md", b"by a person")
    monkeypatch.setattr(gw, "_REAPPLY_PAUSES", (0, 0), raising=False)
    calls = []

    async def never(*a):
        calls.append(a)
        return False
    monkeypatch.setattr(gw.BACKING.workspace, "write", never)
    assert await gw._reapply_app_writes(box.sid, 1.0) == 0 and len(calls) == 3
    out = capsys.readouterr().out
    assert "app writes not put back" in out and "a.md" not in out


async def test_the_time_of_the_save_is_not_in_the_sessions_answer(box):
    await box.record(ws_checkpoint_at="300.0")
    assert "ws_checkpoint_at" not in await gw.session_detail(box.sid, None)


async def test_an_archive_saved_while_a_turn_ran_counts_from_when_it_was_saved(box):
    """It commits nothing, so its git folder is as old as the turn before; the session says when it was taken."""
    now = time.time()
    await box.put("draft.md", b"by a person")
    await box.turn_ended({"kept.md": b"x"}, taken=now - 600)
    assert set(await box.listed()) == {"draft.md", "kept.md"}
    await box.record(ws_mid_turn_at=str(time.time() + 5))
    gw._ws_changed(box.sid)
    assert set(await box.listed()) == {"kept.md"}


async def test_a_copy_kept_without_its_size_is_measured(box):
    await box.turn_ended({"gate.txt": b"blue card"})
    await box.put("old.md", b"12345")
    key = f"containers/{box.sid}/{backing.app_capture_id('old.md')}.meta"
    meta = json.loads(await gw.BACKING.blob.get(gw.RESP_BLOB_KB, key))
    assert meta.pop("bytes") == 5
    await gw.BACKING.blob.put(gw.RESP_BLOB_KB, key, json.dumps(meta).encode())
    assert (await box.listed())["old.md"]["bytes"] == 5


@pytest.mark.parametrize("sized", [True, False])
@pytest.mark.parametrize("cached", [True, False])
async def test_a_put_whose_copy_cannot_be_read_leaves_the_turns_file(box, monkeypatch, cached, sized):
    if not cached:
        monkeypatch.setattr(gw, "_WS_FILE_CAP", 2)           # notes.md is past the cached pass: read on its own
    await box.turn_ended({"notes.md": b"old", "a.txt": b"a"})
    await box.put("notes.md", b"newer words")
    await box.put("only.md", b"never in a turn")
    for path in ("notes.md", "only.md"):          # its bytes are gone; its record says their size, or is from before
        key = f"containers/{box.sid}/{backing.app_capture_id(path)}"
        meta = json.loads(await gw.BACKING.blob.get(gw.RESP_BLOB_KB, key + ".meta"))
        if not sized:
            del meta["bytes"]
            await gw.BACKING.blob.put(gw.RESP_BLOB_KB, key + ".meta", json.dumps(meta).encode())
        await gw.BACKING.blob.delete(gw.RESP_BLOB_KB, key)
    gw._ws_changed(box.sid)
    files = await box.listed()
    assert {p: f["bytes"] for p, f in files.items()} == {"a.txt": 1, "notes.md": 3}
    assert (await gw._container_file_bytes(box.sid, files["notes.md"]["file_id"]))[0] == b"old"
    assert await box.zipped() == {"a.txt": b"a", "notes.md": b"old"}
    if cached:
        assert await box.shared() == {"a.txt": 1, "notes.md": 3}
    gw._ws_changed(box.sid)
    assert await box.linked("notes.md") == b"old"


async def test_a_file_whose_kept_copy_is_gone_is_listed_by_an_id_that_opens(box):
    """The put is in the turn's workspace since; its old record must not name the file."""
    await box.put("notes.md", b"words")
    await box.turn_ended({"notes.md": b"words"}, time.time() + 5)
    assert (await box.listed())["notes.md"]["file_id"] == backing.app_capture_id("notes.md")
    await gw.BACKING.blob.delete(gw.RESP_BLOB_KB, f"containers/{box.sid}/{backing.app_capture_id('notes.md')}")
    listed = (await box.listed())["notes.md"]
    assert (await gw._container_file_bytes(box.sid, listed["file_id"]))[0] == b"words"


async def test_a_put_whose_content_the_listing_missed_is_still_listed(box, monkeypatch):
    """It was stored while the listing was read: the listing alone never drops a file."""
    await box.turn_ended({"notes.md": b"old"})
    await box.put("notes.md", b"newer words")
    real, cid = gw._blob_list_all, backing.app_capture_id("notes.md")

    async def missed(*a, **k):
        return [i for i in await real(*a, **k) if not i["file_id"].endswith(cid)]
    monkeypatch.setattr(gw, "_blob_list_all", missed)
    listed = (await box.listed())["notes.md"]
    assert (listed["bytes"], listed["file_id"]) == (11, cid)


async def test_a_put_is_still_there_after_a_restart(box, monkeypatch):
    await box.turn_ended({"a.txt": b"a"})
    await box.put("plan.md", b"plan")
    for cache in ("_APP_WRITE_AT", "_WS_FILES_CACHE", "_WS_TAR_CACHE"):
        monkeypatch.setattr(gw, cache, {})
    want = {"a.txt": b"a", "plan.md": b"plan"}
    assert await box.shared() == {p: len(d) for p, d in want.items()}
    assert await box.zipped() == want and await box.linked("plan.md") == b"plan"


async def test_two_puts_of_one_path_are_one_file_and_the_last_one(box):
    await box.turn_ended({"notes.md": b"old", "a.txt": b"a"})
    await box.put("notes.md", b"first words")
    await box.put("notes.md", b"the second")
    assert {p: f["bytes"] for p, f in (await box.listed()).items()} == {"a.txt": 1, "notes.md": 10}
    assert await box.zipped() == {"a.txt": b"a", "notes.md": b"the second"}        # zipped() refuses a path twice
    assert await box.shared() == {"a.txt": 1, "notes.md": 10}
    assert await box.linked("notes.md") == b"the second"


async def test_a_put_is_refused_while_a_turn_runs_and_leaves_nothing_behind(box):
    await box.turn_ended({"notes.md": b"old"})
    await box.record(turn_status="running")
    with pytest.raises(gw.HTTPException) as e:
        await box.put("notes.md", b"by a person")
    assert e.value.status_code == 409 and e.value.detail["code"] == "session_busy"
    await box.turn_ended({"notes.md": b"by the agent"})
    await box.record(turn_status="done")
    assert await box.zipped() == {"notes.md": b"by the agent"} and await box.shared() == {"notes.md": 12}


@pytest.mark.parametrize("saved", ["while the turn runs", "at its end"])
async def test_a_file_an_app_wrote_during_a_turn_and_the_agent_then_changed_is_the_agents(box, saved):
    """The media canvas is written into the workspace while the turn that made it runs; the agent may change that
    file before the turn ends. Whichever archive is taken after that holds the agent's word."""
    await box.turn_ended({"a.txt": b"a"}, taken=time.time() - 600)
    await box.record(turn_status="running")
    await gw._media_project(box.sid, {"elements": [{"id": "e1"}]})
    name = gw._MEDIA_SCENE_FILE
    assert name in box.live and name in await box.listed() and (await box.zipped())[name] == box.live[name]
    box.live[name] = b"changed by the agent"
    if saved == "at its end":
        await box.turn_ended({"a.txt": b"a", name: box.live[name]}, taken=time.time() + 5)
        await box.record(turn_status="done", ws_mid_turn_at="")
    else:                                                  # it commits nothing; the session says when
        await box.turn_ended({"a.txt": b"a", name: box.live[name]}, taken=time.time() - 600)
        await box.record(ws_mid_turn_at=str(time.time() + 5))
    want = {"a.txt": b"a", name: b"changed by the agent"}
    assert {p: f["bytes"] for p, f in (await box.listed()).items()} == {p: len(d) for p, d in want.items()}
    assert await box.zipped() == want
    assert await box.shared() == {p: len(d) for p, d in want.items()} and await box.linked(name) == want[name]


@pytest.mark.parametrize("sent", [
    "____aGVsbG8=",                                        # the URL-safe alphabet: three bytes, then "hello"
    "data:text/plain;base64,aGVsbG8=",                     # a data URL
    "aGVsbG8gd29y...",                                     # shortened by whatever showed it
])
async def test_a_put_whose_content_is_not_base64_is_refused_and_writes_nothing(box, sent):
    """The decoder passes over every character outside the alphabet unless it is told not to, so each of these was
    written as bytes the caller never sent, over the file that was there, and answered `written: true`."""
    box.live["notes.txt"] = b"as it was"
    with pytest.raises(gw.HTTPException) as e:
        await gw.write_session_file(box.sid, "notes.txt", gw.WorkspaceWrite(content_b64=sent), None)
    assert e.value.status_code == 400 and "not valid base64" in e.value.detail["message"]
    assert box.live == {"notes.txt": b"as it was"}


async def test_a_put_takes_base64_in_lines_and_a_file_with_nothing_in_it(box):
    data = bytes(range(256))
    for sent, kept in ((base64.encodebytes(data).decode(), data), ("", b"")):      # in lines, as `base64` prints it
        r = await gw.write_session_file(box.sid, "data.bin", gw.WorkspaceWrite(content_b64=sent), None)
        assert r["bytes"] == len(kept) and box.live["data.bin"] == kept


# What each route read from the store before files put since the turn were laid over the archive. One of them is the
# session's record, read directly before the archive is fetched: it names the save that counts (_ws_blob_now).
READS = {"list": 7, "zip": 3, "share": 4, "link": 3, "list with no archive": 3}


@pytest.mark.parametrize("route", READS)
async def test_a_session_nobody_put_a_file_into_costs_no_store_read_more(box, monkeypatch, route):
    if route != "list with no archive":
        await box.turn_ended({"a.txt": b"a", "b.txt": b"b"})
    for name in ("a.txt", "b.txt"):                       # what the agent made, kept with its response
        await gw.BACKING.blob.put(gw.RESP_BLOB_KB, f"containers/{box.sid}/cfile_{name[0]}", b"x")
        await gw.BACKING.blob.put(gw.RESP_BLOB_KB, f"containers/{box.sid}/cfile_{name[0]}.meta",
                                  json.dumps({"filename": name, "written_at": time.time() - 9}).encode())
    reads = []

    def counted(on, name):
        real = getattr(on, name)

        async def read(*a, **k):
            reads.append(name)
            return await real(*a, **k)
        monkeypatch.setattr(on, name, read)
    for on, names in ((gw.BACKING.blob, ("get", "list")), (gw.BACKING.graph, ("get", "find", "find_strict"))):
        for name in names:
            if hasattr(on, name):
                counted(on, name)
    if route == "list":
        assert set(await box.listed()) == {"a.txt", "b.txt"}
    elif route == "zip":
        assert set(await box.zipped()) == {"a.txt", "b.txt"}
    elif route == "share":
        assert set(await box.shared()) == {"a.txt", "b.txt"}
    elif route == "link":
        assert await box.linked("a.txt") == b"a"
    else:
        with pytest.raises(gw.HTTPException):
            await box.listed()
    assert len(reads) == READS[route], reads
