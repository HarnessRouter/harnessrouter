"""Three private reports, closed together (0.44.5):

- GHSA-wg53-345p-g3x8: a key held to one workspace read and replaced the instance's model connections
  and its Deploy to Cloud destinations, because those routes have no id and the workspace rule was
  only ever asked by routes that take one. Self-hosted (identity off), the admin check returned
  every caller.
- GHSA-v5g2-v776-6jgm: uploads (POST /v1/files) recorded only the organization, and every workspace
  of a self-hosted instance shares one, so a workspace's key deleted or attached another workspace's
  upload by its id.
- GHSA-8672-mm27-qr34: a scene write kept a media element's id but changed its mediaId to
  "../<another session>/<id>", and an export read the other session's video by that key.
"""
import ast
import asyncio
import json
import pathlib
import sys

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

ORG = "org-a"
KEY_A = {"org": ORG, "member": "svc-a", "workspace": "space.a", "workspace_default": False, "via": "api_key"}
KEY_DEFAULT = {"org": ORG, "member": "svc-d", "workspace": "default", "workspace_default": True, "via": "api_key"}
KEY_ORG = {"org": ORG, "member": "svc-o", "workspace": "", "workspace_default": False, "via": "api_key"}
CONSOLE_A = {"org": ORG, "member": "ana@example.com", "workspace": "space.a", "workspace_default": False}


class _Req:
    def __init__(self, headers=None):
        self.headers = headers or {}


def _as(monkeypatch, principal):
    async def who(request):
        return dict(principal)
    monkeypatch.setattr(gw, "_principal", who)


def _status(coro) -> int:
    with pytest.raises(HTTPException) as e:
        asyncio.run(coro)
    return e.value.status_code


# ── GHSA-wg53: the instance's connections and destinations ───────────────────────────────────

@pytest.mark.parametrize("mode", ["off", "jwt"])
def test_a_held_key_never_passes_the_integrations_admin_check(monkeypatch, mode):
    monkeypatch.setattr(gw, "HR_IDENTITY_MODE", mode)
    monkeypatch.setattr(gw, "_INTEGRATIONS_ADMIN_ORGS", {ORG})
    _as(monkeypatch, KEY_A)
    assert _status(gw._require_integrations_admin(_Req())) == 403
    for who in (KEY_DEFAULT, KEY_ORG, CONSOLE_A):
        _as(monkeypatch, who)
        assert asyncio.run(gw._require_integrations_admin(_Req()))["member"] == who["member"]


def test_a_held_key_reaches_no_deploy_destination_route(monkeypatch):
    async def no_targets():
        raise AssertionError("a destination was read for a key held to one workspace")
    monkeypatch.setattr(gw, "_cloud_targets", no_targets)
    _as(monkeypatch, KEY_A)
    assert _status(gw.cloud_targets_get(_Req())) == 403
    assert _status(gw.cloud_targets_remove(_Req(), id="t1")) == 403
    assert _status(gw.cloud_upload_status_all(_Req())) == 403
    body = gw.CloudTargetBody(api_key="k", base_url="https://attacker.invalid")
    assert _status(gw.cloud_targets_add(body, _Req())) == 403
    assert _status(gw.cloud_targets_test(body, _Req())) == 403


def test_a_held_key_uploads_no_other_workspaces_harness(monkeypatch):
    graph = {"chrn_a": {"id": "chrn_a", "org": ORG, "workspace": "space.a", "deleted": "0"},
             "chrn_b": {"id": "chrn_b", "org": ORG, "workspace": "space.b", "deleted": "0"}}

    async def vertex_get(vid):
        return dict(graph[vid]) if vid in graph else None

    async def no_upload(*a, **k):
        raise AssertionError("the upload went ahead for another workspace's harness")
    monkeypatch.setattr(gw, "_vertex_get", vertex_get)
    monkeypatch.setattr(gw, "_cloud_base_refused", no_upload)   # the first step past the reach check
    monkeypatch.setattr(gw, "_HID_RE", __import__("re").compile(r"chrn_"))
    row = asyncio.run(gw._cloud_upload_one(ORG, "chrn_b", {"base_url": "https://cloud.example"}, {}, KEY_A))
    assert row == {"id": "chrn_b", "ok": False, "action": "skip", "error": "not found"}


INSTANCE_ROUTES = ("/v1/admin/", "/v1/cloud-upload/")
GUARDS = {"_require_integrations_admin", "_require_instance_wide"}


def test_every_instance_wide_route_refuses_a_key_held_to_one_workspace():
    """The id-less routes that serve the whole instance each go through a guard that refuses a
    held key; the id scan in test_workspace_scope.py cannot see them, which is how wg53 got by."""
    tree = ast.parse(pathlib.Path(gw.__file__).read_text())
    missing, seen = [], 0
    for fn in [n for n in tree.body if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef))]:
        for d in fn.decorator_list:
            if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and getattr(d.func.value, "id", "") == "app"
                    and d.args and isinstance(d.args[0], ast.Constant) and isinstance(d.args[0].value, str)):
                continue
            path = d.args[0].value
            if not path.startswith(INSTANCE_ROUTES):
                continue
            seen += 1
            called = {c.func.id for c in ast.walk(fn) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
            if not called & GUARDS:
                missing.append(f"{d.func.attr.upper()} {path} ({fn.name})")
    assert seen >= 10, "the scan found too few routes, which means it stopped working"
    assert not missing, "instance-wide routes a workspace's key can reach:\n  " + "\n  ".join(sorted(missing))


# ── GHSA-v5g2: uploads are held to their workspace ───────────────────────────────────────────

UPLOADS = {
    "file_a": {"org": ORG, "workspace": "space.a", "filename": "a.txt"},
    "file_b": {"org": ORG, "workspace": "space.b", "filename": "b.txt"},
    "file_old": {"org": ORG, "filename": "old.txt"},          # from before the workspace was recorded
}


@pytest.fixture
def uploads(monkeypatch):
    written = {}

    async def blob_get(key, kb=None):
        fid = key.split("/", 1)[1]
        if fid.endswith(".meta"):
            m = UPLOADS.get(fid[:-5])
            return json.dumps(m).encode() if m else None
        return b"bytes of " + fid.encode() if fid in UPLOADS else None

    async def blob_put(key, data, kb=None):
        written[key] = data
        return True

    async def upload_meta(fid):
        return dict(UPLOADS[fid]) if fid in UPLOADS else None
    monkeypatch.setattr(gw, "_blob_get", blob_get)
    monkeypatch.setattr(gw, "_blob_put", blob_put)
    monkeypatch.setattr(gw, "_upload_meta", upload_meta)
    return written


def test_a_held_key_attaches_only_its_own_workspaces_uploads(uploads):
    def resolve(p, fid):
        files = [{"file_id": fid}]
        asyncio.run(gw._resolve_uploads(files, ORG, p))
        return files[0]
    assert resolve(KEY_A, "file_a")["content_b64"]
    for fid in ("file_b", "file_old"):
        with pytest.raises(HTTPException) as e:
            resolve(KEY_A, fid)
        assert e.value.status_code == 404
    for who in (KEY_ORG, KEY_DEFAULT, CONSOLE_A):
        assert all(resolve(who, fid)["content_b64"] for fid in UPLOADS)


def test_a_held_key_deletes_only_its_own_workspaces_uploads(uploads, monkeypatch):
    _as(monkeypatch, KEY_A)
    assert _status(gw.delete_file("file_b", _Req())) == 404
    assert _status(gw.delete_file("file_old", _Req())) == 404
    assert not uploads, "something was written for an upload outside the key's workspace"
    assert asyncio.run(gw.delete_file("file_a", _Req()))["deleted"] is True
    _as(monkeypatch, KEY_ORG)
    assert asyncio.run(gw.delete_file("file_b", _Req()))["deleted"] is True


def test_an_upload_records_the_workspace_it_was_made_in():
    src = pathlib.Path(gw.__file__).read_text()
    i = src.index('@app.post("/v1/files")')
    assert '"workspace": str(principal.get("workspace") or "")' in src[i:i + 6000]


def test_the_id_scan_covers_file_ids():
    import test_workspace_scope as ws
    assert "file_id" in ws.IDS


# ── GHSA-8672: a media id is a name, never a path ────────────────────────────────────────────

@pytest.mark.parametrize("med", ["../hsess_b/med_1234567890abcdef", "med_1/../../x", "a/b", "..", "", "med.x"])
def test_a_media_key_refuses_anything_but_a_name(med):
    with pytest.raises(HTTPException) as e:
        gw._media_blob("hsess_a", med, "mp4")
    assert e.value.status_code == 404
    assert asyncio.run(gw._media_meta("hsess_a", med)) is None


def test_a_media_key_for_a_minted_id_is_unchanged():
    assert gw._media_blob("hsess_a", "med_1234567890abcdef", "mp4") == "media/hsess_a/med_1234567890abcdef.mp4"
    with pytest.raises(HTTPException):
        gw._media_blob("hsess_a", "med_1234567890abcdef", "mp4/../x")


def _el(eid, med, x=0):
    return {"id": eid, "type": "image", "x": x, "customData": {"media": {"kind": "video", "mediaId": med}}}


def test_a_scene_write_cannot_point_a_media_element_at_other_media(monkeypatch):
    stored = {"elements": [_el("el1", "med_1234567890abcdef")], "meta": {"rev": 3}}
    wrote = []

    async def route(hid, sid, eid, request):
        return ORG, {}, {"status": "idle"}

    async def read(sid):
        return json.loads(json.dumps(stored))

    async def write(sid, doc):
        wrote.append(doc)
        return 4
    monkeypatch.setattr(gw, "_media_route", route)
    monkeypatch.setattr(gw, "_media_scene_read", read)
    monkeypatch.setattr(gw, "_media_scene_write", write)
    for med in ("../hsess_b/med_1234567890abcdef", "med_ffffffffffffffff"):
        body = gw.SceneWrite(scene={"elements": [_el("el1", med)]})
        assert _status(gw.put_media_scene("chrn_a", "e1", "hsess_a", body, _Req())) == 422
    assert not wrote
    moved = gw.SceneWrite(scene={"elements": [_el("el1", "med_1234567890abcdef", x=40)]})
    assert asyncio.run(gw.put_media_scene("chrn_a", "e1", "hsess_a", moved, _Req())) == {"rev": 4}
