"""A file put into a session's workspace between turns is in its list, its archive and its share page at once.

Self-hosted, PUT /v1/sessions/{sid}/files/{path} writes the live directory and keeps a copy; the list, the archive and
the links by path read the archive saved when the last turn ended, which holds neither. A task with one file sent with
its message and a second one put there listed only the first until the next turn ended, and a file somebody replaced
was listed and downloaded as it was before. Everything here is the gateway's own code and its local store; only the
runner's file door is a stand-in.
"""
from __future__ import annotations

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
    """One session, its owner, and the runner's file door over a plain dict."""
    sid, live, vertex = "hsess" + uuid.uuid4().hex, {}, {}

    async def door(request):
        path = request.url.params["path"]
        if request.method == "PUT":
            live[path] = await request.aread()
            return httpx.Response(200, json={"written": True})
        return httpx.Response(200, content=live[path]) if path in live else httpx.Response(404)

    async def owned(*_a, **_k):
        return "local", vertex

    async def get(_sid):
        return vertex

    async def share(token):
        return sid if token == "shared" else None
    ws = backing.RunnerWorkspaceFiles("http://runner", "", gw.BACKING.blob, gw.RESP_BLOB_KB, gw.BLOB_KB, gw._ws_blob)
    ws._client = httpx.AsyncClient(transport=httpx.MockTransport(door))
    monkeypatch.setattr(gw.BACKING, "workspace", ws, raising=False)
    monkeypatch.setattr(gw, "_owned_session", owned)
    monkeypatch.setattr(gw, "_vertex_get", get)
    monkeypatch.setattr(gw, "_share_sid", share)
    monkeypatch.setattr(gw, "_WS_TAR_DIR", str(tmp_path))

    class Box:
        pass
    b = Box()
    b.sid, b.vertex = sid, vertex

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
        return {f["path"]: f["bytes"] for f in (await gw.share_files("shared"))["files"]}
    b.turn_ended, b.put, b.listed, b.zipped, b.shared = turn_ended, put, listed, zipped, shared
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
    assert (await gw._serve_workspace_path(box.sid, "plans/big.bin")).body == BIG


async def test_a_file_replaced_after_the_turn_is_the_new_one_everywhere(box):
    await box.turn_ended({"notes.md": b"old"})
    await box.put("notes.md", b"newer words")
    assert (await box.listed())["notes.md"]["bytes"] == 11
    assert await box.zipped() == {"notes.md": b"newer words"}
    assert await box.shared() == {"notes.md": 11}
    assert (await gw._serve_workspace_path(box.sid, "notes.md")).body == b"newer words"


async def test_a_file_too_large_for_the_cached_pass_is_still_the_new_one(box, monkeypatch):
    monkeypatch.setattr(gw, "_WS_FILE_CAP", 4)
    await box.turn_ended({"notes.md": b"old, and long"})
    await box.put("notes.md", b"newer words")
    assert (await gw._serve_workspace_path(box.sid, "notes.md")).body == b"newer words"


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


async def test_an_archive_saved_while_a_turn_ran_counts_from_when_it_was_saved(box):
    """It commits nothing, so its git folder is as old as the turn before; the session says when it was taken."""
    now = time.time()
    await box.put("draft.md", b"by a person")
    await box.turn_ended({"kept.md": b"x"}, taken=now - 600)
    assert set(await box.listed()) == {"draft.md", "kept.md"}
    box.vertex["ws_mid_turn_at"] = str(time.time() + 5)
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
