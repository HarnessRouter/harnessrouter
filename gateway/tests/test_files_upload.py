"""POST /v1/files on the local backing (#198, CE 0.17.3).

The upload streamed into the blob plane through the VG-only URL/header helpers, unconditionally;
the file-backed store has neither, so on every self-hosted instance the endpoint answered 500
(`'FileBlobStore' object has no attribute 'headers'`) and the only way to attach a file was the
inline `data:` form. The other relays (checkpoint, hydrate, workspace tar) already branch on the
backing; this one did not. X-05 passes with the inline form, which is why the suite did not see it.
"""
import asyncio
import io
import json
import os
import tarfile

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402

HEADERS = {"x-harness-internal": "test-internal-key", "x-harness-org": "local", "x-harness-member": "m"}


def _upload(client, name: str, data: bytes, media: str = "text/plain"):
    return client.post("/v1/files", headers=HEADERS, data={"purpose": "user_data"},
                       files={"file": (name, io.BytesIO(data), media)})


def test_an_upload_lands_in_the_local_store_and_answers_the_file_object():
    c = TestClient(gw.app)
    r = _upload(c, "brief.txt", b"The secret token is uhp-198.\n")
    assert r.status_code == 200, r.text
    f = r.json()
    assert f["object"] == "file" and f["id"].startswith("file_")
    assert f["filename"] == "brief.txt" and f["bytes"] == 29 and f["purpose"] == "user_data"
    assert isinstance(f["created_at"], int)
    # the bytes and the sidecar the turn reads (the input_file resolver in create_response)
    assert asyncio.run(gw._blob_get(f"uploads/{f['id']}", kb=gw.RESP_BLOB_KB)) == b"The secret token is uhp-198.\n"
    meta = json.loads(asyncio.run(gw._blob_get(f"uploads/{f['id']}.meta", kb=gw.RESP_BLOB_KB)))
    # and the workspace it was made in, which a key held to one workspace is held to (GHSA-v5g2-v776-6jgm)
    assert meta == {"filename": "brief.txt", "media_type": "text/plain", "bytes": 29, "org": "local", "workspace": ""}


def test_an_upload_is_served_to_its_owner_only_and_an_unknown_id_is_a_404():
    """Files §5: a file_id from another principal answers 404, never the bytes. The sidecar carried
    no owner, so a task by any org that named a file_id was handed the file; and an unknown id
    was dropped in silence, the task running without its file."""
    import base64
    c = TestClient(gw.app)
    f = _upload(c, "brief.txt", b"The secret token is uhp-198.\n").json()
    mine = [{"file_id": f["id"], "content_b64": None, "filename": ""}]
    asyncio.run(gw._resolve_uploads(mine, "local"))
    assert mine[0]["filename"] == "brief.txt"
    assert mine[0]["content_b64"] == base64.b64encode(b"The secret token is uhp-198.\n").decode()
    theirs = [{"file_id": f["id"], "content_b64": None, "filename": ""}]
    try:
        asyncio.run(gw._resolve_uploads(theirs, "another-org"))
    except HTTPException as e:
        assert e.status_code == 404 and e.detail["code"] == "file_not_found"
        assert theirs[0]["content_b64"] is None          # never the bytes
    else:
        raise AssertionError("another org was handed the upload")
    try:
        asyncio.run(gw._resolve_uploads([{"file_id": "file_doesnotexist", "content_b64": None, "filename": ""}], "local"))
    except HTTPException as e:
        assert e.status_code == 404 and e.detail["code"] == "file_not_found"
    else:
        raise AssertionError("an unknown file_id was dropped in silence")
    # an upload made before the owner was recorded has no org in its sidecar and is served
    asyncio.run(gw._blob_put(f"uploads/{f['id']}.meta", json.dumps({"filename": "brief.txt", "media_type": "text/plain"}).encode(), kb=gw.RESP_BLOB_KB))
    legacy = [{"file_id": f["id"], "content_b64": None, "filename": ""}]
    asyncio.run(gw._resolve_uploads(legacy, "another-org"))
    assert legacy[0]["content_b64"]


def test_an_oversized_upload_is_refused_as_file_too_large_and_stores_nothing(monkeypatch):
    monkeypatch.setattr(gw, "_UPLOAD_MAX_BYTES", 64)
    c = TestClient(gw.app)
    r = _upload(c, "big.bin", b"\x00" * 65)
    assert r.status_code == 413, r.text
    assert r.json()["error"]["code"] == "file_too_large"
    listing = asyncio.run(gw.BACKING.blob.list(gw.RESP_BLOB_KB, "uploads/", limit=100))
    names = json.dumps(listing)
    assert "big.bin" not in names and names.count("file_") == names.count("file_") // 2 * 2  # only pairs (data + .meta) ever land


def _resolved(fid, org="local"):
    files = [{"file_id": fid, "content_b64": None, "filename": ""}]
    try:
        asyncio.run(gw._resolve_uploads(files, org))
    except HTTPException as e:
        return e.status_code
    return files[0]["filename"], files[0]["content_b64"]


def test_an_empty_upload_is_an_empty_file_in_a_task_until_it_is_deleted():
    c = TestClient(gw.app)
    r = _upload(c, "empty.txt", b"")
    assert r.status_code == 200, r.text
    f = r.json()
    assert (f["bytes"], f["filename"]) == (0, "empty.txt")
    assert _resolved(f["id"]) == ("empty.txt", "")
    assert _resolved(f["id"], "org.other") == 404
    assert asyncio.run(gw._memory_file_meta("local", f["id"])) == {"name": "empty.txt", "media_type": "text/plain", "bytes": 0}
    assert asyncio.run(gw._memory_file_bytes("local", f["id"])) == b""
    assert asyncio.run(gw._memory_file_bytes("org.other", f["id"])) is None
    assert c.delete(f"/v1/files/{f['id']}", headers=HEADERS).json()["deleted"] is True
    assert _resolved(f["id"]) == 404
    try:
        asyncio.run(gw.retention_restore(gw.RetentionRestoreBody(kind="uploads", id=f["id"])))
    except HTTPException as e:
        assert e.status_code == 200, e.detail
    assert _resolved(f["id"]) == ("empty.txt", "")


@pytest.mark.parametrize("size", [None, 5, False, "0"])
def test_a_file_whose_bytes_cannot_be_read_is_never_an_empty_one(size):
    fid = "file_" + "d4" * 16
    meta = {"filename": "a.txt", "org": "local", **({} if size is None else {"bytes": size})}
    asyncio.run(gw._blob_put(f"uploads/{fid}.meta", json.dumps(meta).encode(), kb=gw.RESP_BLOB_KB))
    assert _resolved(fid) == 404


def test_an_empty_upload_that_could_not_be_recorded_is_not_answered_with_an_id(monkeypatch):
    async def away(*_a, **_k):
        return False
    monkeypatch.setattr(gw, "_blob_put", away)
    r = _upload(TestClient(gw.app), "empty.txt", b"")
    assert r.status_code == 502, r.text


def test_a_deleted_empty_upload_is_removed_after_30_days_with_its_record():
    c = TestClient(gw.app)
    fid = _upload(c, "empty.txt", b"").json()["id"]
    assert c.delete(f"/v1/files/{fid}", headers=HEADERS).status_code == 200
    day, deleted = 86400 * 1000, gw._now_ms()

    def swept(now):
        monkey = pytest.MonkeyPatch()
        with monkey.context() as m:
            m.setattr(gw, "_now_ms", lambda: now)
            out = asyncio.run(gw._retention_sweep(False, ["uploads"]))
        return fid in out["removed"]["uploads"]
    assert not swept(deleted + 29 * day)
    assert swept(deleted + 31 * day)
    left = asyncio.run(gw._blob_list_all(f"uploads/{fid}", kb=gw.RESP_BLOB_KB))
    assert left == []


def test_an_empty_file_of_a_task_is_downloaded_as_0_bytes(monkeypatch):
    sid = "hsess" + os.urandom(6).hex()
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as tar:
        tar.addfile(tarfile.TarInfo("./empty.txt"))
    asyncio.run(gw._blob_put(gw._ws_blob(sid), packed.getvalue(), kb=gw.BLOB_KB))

    async def owned(_request, _sid):
        return "org.a", {"status": "done"}
    monkeypatch.setattr(gw, "_owned_session", owned)
    c = TestClient(gw.app)
    for name, there in (("empty.txt", True), ("other.txt", False)):
        for address in (f"/v1/containers/{sid}/files/{gw._wf_id(name)}/content", f"/v1/sessions/{sid}/files/{name}"):
            r = c.get(address)
            assert (r.status_code, r.content if there else b"") == (200 if there else 404, b""), address
