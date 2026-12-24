"""A file a person deletes between two turns is gone at once wherever the workspace is read, and stays gone through
the next restore: the list, the archive, the share page, the link by path, and the id made from its path."""
from __future__ import annotations

import asyncio
import io
import os
import tarfile
import time

import httpx
import pytest
from test_session_files_put_since_turn import _tar, box  # noqa: F401  (the fixture)

import app as gw
import backing

pytestmark = pytest.mark.asyncio


@pytest.fixture
def desk(box):  # noqa: F811
    """`box`, with the runner's delete and move, and `gone(path)`: every way a file is read says it is not there."""
    box.dirs = set()

    async def door(request):
        path = request.url.params["path"]
        if request.method == "PUT":
            box.live[path] = await request.aread()
            return httpx.Response(200, json={"written": True})
        under = [p for p in box.live if p == path or p.startswith(path + "/")]
        if request.method == "DELETE":
            for p in under:
                del box.live[p]
            return httpx.Response(200 if under else 404, json={})
        if request.url.path.endswith("/mkdir"):
            new = path not in box.dirs
            box.dirs.add(path)
            return httpx.Response(200, json={"created": new})
        if request.method == "POST":
            to = request.url.params["to"]
            for p in under:
                box.live[to + p[len(path):]] = box.live.pop(p)
            return httpx.Response(200 if under else 404, json={})
        return httpx.Response(200, content=box.live[path]) if path in box.live else httpx.Response(404)
    box.ws._client = httpx.AsyncClient(transport=httpx.MockTransport(door))

    async def reads(path):
        out = {"list": path in await box.listed(), "zip": path in await box.zipped(), "share": path in await box.shared(),
               "made-up id": await gw._container_file_bytes(box.sid, gw._wf_id(path)) is not None}
        for name, call in (("link", lambda: gw.artifact_by_path(box.sid, path, None)),
                           ("share link", lambda: gw.share_file(box.token, path))):
            try:
                await call()
                out[name] = True
            except gw.HTTPException as e:
                assert e.status_code == 404
                out[name] = False
        return {k for k, v in out.items() if v}
    box.reads = reads
    box.remove = lambda path: gw.delete_session_file(box.sid, path, None)
    return box


@pytest.mark.parametrize("live", ["live", "reaped"])
@pytest.mark.parametrize("made", ["the agent", "a person", "both"])
async def test_a_deleted_file_is_gone_everywhere_at_once_and_after_a_restore(desk, made, live):
    await desk.turn_ended({"a.txt": b"a", **({"doc/x.md": b"old"} if made != "a person" else {})})
    if made != "a person":
        desk.live["doc/x.md"] = b"old"
    if made != "the agent":
        await desk.put("doc/x.md", b"put")
    if live == "reaped":
        desk.live.clear()
    assert len(await desk.reads("doc/x.md")) == 6
    await desk.remove("doc/x.md")
    assert await desk.reads("doc/x.md") == set() and len(await desk.reads("a.txt")) == 6
    # the next turn restores the archive and puts back what an app wrote
    desk.live.clear()
    await gw._reapply_app_writes(desk.sid)
    assert "doc/x.md" not in desk.live and await desk.reads("doc/x.md") == set()


async def test_a_deleted_folder_takes_every_file_in_it(desk):
    await desk.turn_ended({"doc/a.md": b"a", "doc/b.md": b"b", "docs.md": b"c"})
    desk.live.update({"doc/a.md": b"a", "doc/b.md": b"b", "docs.md": b"c"})
    await desk.put("doc/c.md", b"put")
    await desk.remove("doc")
    for path in ("doc/a.md", "doc/b.md", "doc/c.md"):
        assert await desk.reads(path) == set()
    assert len(await desk.reads("docs.md")) == 6


async def test_a_deleted_file_put_again_is_the_new_one(desk):
    await desk.turn_ended({"x.md": b"old"})
    desk.live["x.md"] = b"old"
    await desk.remove("x.md")
    await desk.put("x.md", b"again")
    assert len(await desk.reads("x.md")) == 6 and await desk.linked("x.md") == b"again"


@pytest.mark.parametrize("change", ["delete", "move", "mkdir"])
@pytest.mark.parametrize("fails", ["refuses", "raises", "cannot be read"])
async def test_a_change_the_saved_workspace_did_not_take_is_not_called_done(desk, monkeypatch, fails, change):
    """Refused in words that ask to try again; until then the file stays listed, and asked again the change is made."""
    ask = {"delete": lambda: desk.remove("x.md"),
           "move": lambda: gw.move_session_file(desk.sid, "x.md", gw.WorkspaceMove(to="y.md"), None),
           "mkdir": lambda: gw.mkdir_session_file(desk.sid, "new", None)}[change]
    await desk.turn_ended({"x.md": b"old", "a.txt": b"a"})
    desk.live["x.md"] = b"old"
    real, broken = gw.BACKING.blob.put, [True]

    async def put(kb, key, data, *a, **k):
        if fails != "cannot be read" and broken[0] and key == gw._ws_blob(desk.sid):
            if fails == "raises":
                raise RuntimeError("store away")
            return False
        return await real(kb, key, data, *a, **k)
    monkeypatch.setattr(gw.BACKING.blob, "put", put)
    if fails == "cannot be read":
        read = gw.BACKING.blob.get_or_raise

        async def unread(kb, key):
            if broken[0]:
                raise backing.BlobUnavailable("OSError")
            return await read(kb, key)
        monkeypatch.setattr(gw.BACKING.blob, "get_or_raise", unread)
    with pytest.raises(gw.HTTPException) as e:
        await ask()
    assert e.value.status_code == 502 and "Try again" in str(e.value.detail)
    broken[0] = False
    gw._ws_changed(desk.sid)
    assert len(await desk.reads("x.md")) == 6 and await desk.reads("y.md") == set()
    await ask()
    if change == "mkdir":
        with tarfile.open(fileobj=io.BytesIO(await gw.BACKING.blob.get(gw.BLOB_KB, gw._ws_blob(desk.sid)))) as tf:
            assert any(m.isdir() and m.name.removeprefix("./") == "new" for m in tf.getmembers())
    else:
        assert await desk.reads("x.md") == set()
        assert change == "delete" or len(await desk.reads("y.md")) == 6


async def test_a_read_under_way_when_a_file_is_deleted_does_not_keep_it_for_the_next(desk, monkeypatch):
    await desk.turn_ended({"x.md": b"old", "a.txt": b"a"})
    desk.live["x.md"] = b"old"
    real, half, on = gw._app_writes_since, asyncio.Event(), asyncio.Event()

    async def slow(*a, **k):
        out = await real(*a, **k)
        half.set()
        await on.wait()
        return out
    monkeypatch.setattr(gw, "_app_writes_since", slow)
    reading = asyncio.create_task(gw.share_files(desk.token))
    await half.wait()
    monkeypatch.setattr(gw, "_app_writes_since", real)
    await desk.remove("x.md")
    on.set()
    await reading                                   # began before the delete: either answer is right
    assert await desk.reads("x.md") == set()


async def test_an_archive_being_fetched_when_a_file_is_deleted_is_not_kept_for_the_next(desk, monkeypatch):
    await desk.turn_ended({"x.md": b"old", "a.txt": b"a"})
    desk.live["x.md"] = b"old"
    real, half, on = gw.BACKING.blob.get, asyncio.Event(), asyncio.Event()

    async def slow(kb, key, *a, **k):
        out = await real(kb, key, *a, **k)
        if key == gw._ws_blob(desk.sid) and not half.is_set():
            half.set()
            await on.wait()
        return out
    monkeypatch.setattr(gw.BACKING.blob, "get", slow)
    reading = asyncio.create_task(gw.share_files(desk.token))
    await half.wait()
    await desk.remove("x.md")
    on.set()
    await reading
    assert await desk.reads("x.md") == set()


@pytest.mark.parametrize("change", ["delete", "move"])
async def test_a_read_between_the_change_and_its_record_does_not_keep_a_put_file(desk, monkeypatch, change):
    """The kept copy of a put file is hidden by the record of its removal: a share page read just before that record
    is written shows the file, and must not leave it for the next reader."""
    await desk.turn_ended({"a.txt": b"a"})
    await desk.put("x.md", b"put")
    real = gw._put_tombstone

    async def read_first(*a, **k):
        await gw.share_files(desk.token)
        return await real(*a, **k)
    monkeypatch.setattr(gw, "_put_tombstone", read_first)
    if change == "delete":
        await desk.remove("x.md")
    else:
        await gw.move_session_file(desk.sid, "x.md", gw.WorkspaceMove(to="y.md"), None)
    assert await desk.reads("x.md") == set()
    assert change == "delete" or len(await desk.reads("y.md")) == 6


async def test_a_page_read_while_the_turns_files_are_saved_does_not_keep_the_ones_from_before(desk, monkeypatch):
    """The agent removed x.md in its turn; the share page is opened while the turn's workspace is being stored."""
    await desk.turn_ended({"x.md": b"old", "a.txt": b"a"})

    async def relay(*_a, **_k):
        await gw.share_files(desk.token)
        tar = _tar({"a.txt": b"a"}, time.time() - 5)
        assert await gw.BACKING.blob.put(gw.BLOB_KB, gw._ws_blob(desk.sid), tar)
        return True, len(tar), "sha", "", ""
    monkeypatch.setattr(gw, "_checkpoint_relay", relay)
    await gw._checkpoint(desk.sid, {"tenant": "local"})
    assert await desk.reads("x.md") == set() and len(await desk.reads("a.txt")) == 6


async def test_a_workspace_that_changes_all_the_time_still_answers_its_reader(desk, monkeypatch):
    """Every fetch of the archive is overtaken by a change: three, then the last one is served and not kept."""
    await desk.turn_ended({"a.txt": b"a"})
    real, fetched = gw.BACKING.blob.get, []

    async def overtaken(kb, key, *a, **k):
        out = await real(kb, key, *a, **k)
        if key == gw._ws_blob(desk.sid):
            fetched.append(key)
            gw._ws_changed(desk.sid)
        return out
    monkeypatch.setattr(gw.BACKING.blob, "get", overtaken)
    tf = await asyncio.wait_for(gw._workspace_tar(desk.sid), 5)
    with tf:
        assert tf.extractfile("./a.txt").read() == b"a"
    assert len(fetched) == 3 and desk.sid not in gw._WS_TAR_CACHE
    assert not [f for f in os.listdir(gw._WS_TAR_DIR) if f.endswith(".tgz")], "its file is removed"
    assert [f["path"] for f in (await gw.share_files(desk.token))["files"]] == ["a.txt"] and len(fetched) == 6
    assert desk.sid not in gw._WS_FILES_CACHE
