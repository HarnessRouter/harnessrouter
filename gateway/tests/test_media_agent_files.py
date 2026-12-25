"""The agent's own file routes on the media server, and several input images on generate_image.

Written the way tests/test_media_attack.py is: PASSING means the attack was repelled, and a failure
is a finding. Three properties are held here.

  THE TWO FILE ROUTES TAKE THE MEDIA SERVER'S CREDENTIAL AND NOTHING ELSE, and the session, the
  agent and the organization are all read out of it. There is no session in either address, so the
  only id a caller can change is the media id, and one that is not in the credential's own session
  is a 404 that reads the same as an id that does not exist.

  AN UPLOAD IS A PICTURE, OF A LIMITED SIZE, AND A SESSION HOLDS A LIMITED NUMBER. Each limit is
  held before the store is written, a refused upload leaves nothing behind, and what is kept is
  counted in the organization's storage.

  SEVERAL INPUT IMAGES ARE ALL SENT OR THE CALL IS REFUSED, and the request for ONE image is the
  same bytes on the wire as it was before several could be named.

Zero generation endpoints are touched: every provider byte goes through httpx.MockTransport.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import struct
import sys
import tempfile
import time
import zlib
from pathlib import Path

import httpx
import pytest

from fs_workspace import FsWorkspaceFiles

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_DATA = tempfile.mkdtemp(prefix="hr-mediafiles-")
os.environ.update({
    "HR_BACKING": "local", "HR_DATA_DIR": _DATA,
    "HARNESS_WORKSPACE": os.path.join(_DATA, "workspaces"),
    "HR_SECRET_KEY": "test-passphrase-not-a-real-one",
    "HARNESS_INTERNAL_KEY": "test-internal-key",
    "HARNESS_GLOBAL_TENANT": "global",
    "HARNESS_PUBLIC_BASE_URL": "https://gateway.example",
    "HR_POOL_AUTH": "none",
    "HR_IDENTITY_MODE": "off",
    "HR_MEDIA_SWEEP_S": "3600",
})

import app  # noqa: E402
import media_plane  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

app._MEDIA_SWEEP_EVERY_S = 3600

PROVIDER_KEY = "sk-tr-SENTINEL-do-not-leak-7c1d0e55"
ORG = "filesorg"
HEADERS = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG,
           "x-harness-member": "tester@example.com"}
ENTRY_ID = "mcp.media"
TR = "https://api.tokenrouter.com/v1"
FILES = "/v1/mcp/media/files"

_KIT = {"id": "media", "title": "Videos", "app": {"route": "/kits/media"},
        "harness": {"name": "Videos", "mcp_servers": [],
                    "launch": {"media": {"name": "media", "id": ENTRY_ID}},
                    "recommended": [{"base": "claude-code", "model": "claude-opus-5"}]}}


needs_ffmpeg = pytest.mark.skipif(not media_plane.have_ffmpeg(), reason="no ffmpeg on this box")


def _png(seed: int, w: int = 2, h: int = 2) -> bytes:
    """A real PNG whose bytes differ with `seed`, so two pictures cannot be mistaken for one."""
    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))
    row = b"\x00" + bytes([seed % 256, (seed * 7) % 256, (seed * 13) % 256]) * w
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * h)) + chunk(b"IEND", b""))


JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 32 + b"\xff\xd9"
MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 32
WAV = b"RIFF" + (44).to_bytes(4, "little") + b"WAVEfmt " + b"\x00" * 32
GIF = b"GIF89a" + b"\x00" * 32
HTML = b"<!doctype html><html><body><script>alert(1)</script></body></html>"
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


class Provider:
    """A relay that answers every image request with a picture and records what it was sent."""

    def __init__(self):
        self.calls: list[dict] = []
        self.fail_models: set[str] = set()

    def handle(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append({"url": url, "raw": bytes(req.content or b""),
                           "body": json.loads(req.content or b"{}") if req.content else {}})
        out = base64.b64encode(_png(200 + len(self.calls))).decode()
        if ":generateContent" in url:
            if any(m in url for m in self.fail_models):
                return httpx.Response(500, json={"error": {"message": "upstream failed"}})
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [
                {"inlineData": {"mimeType": "image/png", "data": out}}]}}]})
        if url.endswith("/images/generations"):
            return httpx.Response(200, json={"created": 1, "data": [{"b64_json": out}]})
        if url.endswith("/chat/completions"):
            return httpx.Response(200, json={"choices": [{"message": {"content": None, "images": [
                {"image_url": {"url": "data:image/png;base64," + out}}]}}]})
        return httpx.Response(404, json={"error": {"message": "no such route"}})


@pytest.fixture()
def provider(monkeypatch):
    p = Provider()
    cl = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: p.handle(r)), timeout=30)
    monkeypatch.setattr(app, "_media_client", lambda: cl)
    monkeypatch.setattr(app, "_media_fetch_client", lambda: cl)
    app._media_quarantine.clear()
    yield p
    asyncio.run(cl.aclose())


@pytest.fixture(autouse=True)
def fresh_windows():
    app._media_agent_hits.clear()
    yield
    app._media_agent_hits.clear()


@pytest.fixture(scope="module")
def client():
    with TestClient(app.app) as c:
        yield c


@pytest.fixture(scope="module", autouse=True)
def integration(client):
    asyncio.run(app._vault_put(app.GLOBAL_TENANT, app._INTEGRATIONS_KEY, json.dumps(
        [{"name": "tr", "provider": "tokenrouter",
          "config": {"api_key": PROVIDER_KEY, "base_url": TR}}])))
    app.BACKING.workspace = FsWorkspaceFiles(os.path.join(_DATA, "workspaces"))
    return True


@pytest.fixture()
def kit(monkeypatch):
    kid = f"mediafiles{int(time.time() * 1e6) % 10_000_000}"
    monkeypatch.setattr(app, "_kits", lambda: {kid: {**_KIT, "id": kid}})
    return kid


def _launch(client, kit, org: str = ORG) -> str:
    r = client.post(f"/v1/kits/{kit}/launch", json={}, headers={**HEADERS, "x-harness-org": org})
    assert r.status_code == 200, r.text
    return r.json()["harnessId"]


def _session(hid: str, org: str = ORG) -> str:
    sid = "sess_" + os.urandom(6).hex()
    asyncio.run(app._vg_upsert("HarnessSession", sid,
                               {"tenant": org, "status": "idle", "turn_status": "idle",
                                "harness_id": hid}))
    return sid


def _stored(hid: str) -> list:
    return json.loads(asyncio.run(
        app.BACKING.graph.get(hid, label="Harness")).get("mcp_servers") or "[]")


def _key(hid: str) -> str:
    return app._vault_key(next(s for s in _stored(hid) if s.get("id") == ENTRY_ID)["auth"])


def _cred(hid: str, sid: str = "", ttl_s: int | None = None) -> str:
    return app._mint_hosted_cred(hid, sid, _key(hid), ttl_s)


def _expired(hid: str, sid: str) -> str:
    """A credential this gateway really signed, a minute past its end."""
    import hashlib
    import hmac
    body = f"{hid}|{sid}|{_key(hid)}|{int(time.time()) - 60}"
    sig = hmac.new(app._signing_key(), body.encode(), hashlib.sha256).hexdigest()
    return f"hrs_{base64.urlsafe_b64encode(body.encode()).decode().rstrip('=')}.{sig}"


def _auth(tok: str) -> dict:
    return {"authorization": f"Bearer {tok}"}


def _call(client, tok, name, args=None) -> dict:
    r = client.post("/v1/mcp/media", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                           "params": {"name": name, "arguments": args or {}}},
                    headers=_auth(tok))
    assert r.status_code == 200, r.text
    return r.json()["result"]


def _text(res: dict) -> str:
    return res["content"][0]["text"]


def _ok(res: dict) -> dict:
    assert res.get("isError") is not True, _text(res)
    return json.loads(_text(res))


def _upload(client, tok, data: bytes, **headers):
    return client.post(FILES, content=data, headers={**_auth(tok), **headers})


def _put(client, tok, data: bytes) -> str:
    r = _upload(client, tok, data)
    assert r.status_code == 200, r.text
    return r.json()["media_id"]


def _blobs(sid: str) -> list[str]:
    return sorted(str(it.get("file_id") or "") for it in
                  asyncio.run(app._blob_list_all(f"media/{sid}/", kb=app.BLOB_KB)))


def _session_vertex(sid: str) -> dict:
    return asyncio.run(app._vertex_get(sid)) or {}


def _two_sessions(client, kit):
    hid = _launch(client, kit)
    a, b = _session(hid), _session(hid)
    return hid, a, b


# ── the fetch route ───────────────────────────────────────────────────────────────────────────
def test_a_picture_the_agent_made_reads_back_as_the_bytes_that_were_stored(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    made = _ok(_call(client, tok, "generate_image", {"prompt": "a lighthouse"}))
    med = made["media_id"]
    r = client.get(f"{FILES}/{med}", headers=_auth(tok))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("image/png")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "no-store" in r.headers["cache-control"]
    meta = asyncio.run(app._media_meta(sid, med))
    assert r.content == asyncio.run(app._blob_get(app._media_blob(sid, med, meta["ext"]), kb=app.BLOB_KB))
    assert r.content.startswith(b"\x89PNG")


def test_another_sessions_media_id_is_a_404_that_reads_as_an_unknown_id(client, kit, provider):
    hid, a, b = _two_sessions(client, kit)
    med = _put(client, _cred(hid, a), _png(1))
    theirs = client.get(f"{FILES}/{med}", headers=_auth(_cred(hid, b)))
    unknown = client.get(f"{FILES}/med_{'0' * 16}", headers=_auth(_cred(hid, b)))
    assert theirs.status_code == unknown.status_code == 404
    assert theirs.json() == unknown.json()          # nothing says "that one exists, elsewhere"
    assert _png(1) not in theirs.content
    assert client.get(f"{FILES}/{med}", headers=_auth(_cred(hid, a))).status_code == 200


def test_another_agents_session_is_a_404_too(client, kit, provider, monkeypatch):
    other = kit + "b"
    monkeypatch.setattr(app, "_kits", lambda: {kit: {**_KIT, "id": kit}, other: {**_KIT, "id": other}})
    hid_a, hid_b = _launch(client, kit), _launch(client, other)
    assert hid_a != hid_b
    sa, sb = _session(hid_a), _session(hid_b)
    med = _put(client, _cred(hid_a, sa), _png(2))
    assert client.get(f"{FILES}/{med}", headers=_auth(_cred(hid_b, sb))).status_code == 404
    # a credential that names agent B and agent A's session: it cannot be minted by an agent, and
    # it is refused all the same, because the session is not that agent's
    assert client.get(f"{FILES}/{med}", headers=_auth(_cred(hid_b, sa))).status_code == 404


@pytest.mark.parametrize("address", ["?session_id={a}", "?sid={a}", "?session={a}"])
def test_no_part_of_the_address_names_a_session(client, kit, provider, address):
    hid, a, b = _two_sessions(client, kit)
    med = _put(client, _cred(hid, a), _png(3))
    r = client.get(f"{FILES}/{med}" + address.format(a=a), headers=_auth(_cred(hid, b)))
    assert r.status_code == 404
    up = client.post(FILES + address.format(a=a), content=_png(4), headers=_auth(_cred(hid, b)))
    assert up.status_code == 200
    landed = up.json()["media_id"]
    assert any(landed in f for f in _blobs(b)) and not any(landed in f for f in _blobs(a))
    assert client.get(f"{FILES}/{landed}", headers=_auth(_cred(hid, a))).status_code == 404


def test_session_headers_are_not_read(client, kit, provider):
    hid, a, b = _two_sessions(client, kit)
    med = _put(client, _cred(hid, a), _png(5))
    r = client.get(f"{FILES}/{med}", headers={**_auth(_cred(hid, b)), "x-harness-session": a,
                                             "x-session-id": a, "x-harness-org": ORG})
    assert r.status_code == 404


@pytest.mark.parametrize("med", [
    "med_", "med_zzzzzzzzzzzzzzzz", "med_0123456789abcdef0", "med_0123456789abcde", "MED_0123456789abcdef",
    "med_0123456789abcdef.png", "med_0123456789abcdef.meta", "..%2Fmed_0123456789abcdef",
    "%2e%2e%2f%2e%2e%2fsecrets", "med_%2A", "*", "med_0123456789abcde%00",
])
def test_a_media_id_of_any_other_shape_is_a_404(client, kit, provider, med):
    hid = _launch(client, kit)
    sid = _session(hid)
    _put(client, _cred(hid, sid), _png(6))
    r = client.get(f"{FILES}/{med}", headers=_auth(_cred(hid, sid)))
    assert r.status_code == 404, r.text
    assert b"PNG" not in r.content


def test_an_id_of_another_shape_never_reaches_the_store(client, kit, provider, monkeypatch):
    """The lookup is by prefix, so what is looked up is only ever an id of the one shape."""
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    looked: list[str] = []
    real = app._media_meta

    async def meta(s, m):
        looked.append(m)
        return await real(s, m)

    monkeypatch.setattr(app, "_media_meta", meta)
    for med in ("med_", "x", "med_0123456789abcdef.png", "med_0123456789abcdeg", "med_0123456789ABCDEF"):
        assert client.get(f"{FILES}/{med}", headers=_auth(tok)).status_code == 404
    assert looked == []
    assert client.get(f"{FILES}/med_0123456789abcdef", headers=_auth(tok)).status_code == 404
    assert looked == ["med_0123456789abcdef"]


def test_a_prefix_of_a_real_id_does_not_find_it(client, kit, provider):
    """The store is looked up by prefix (`media/<sid>/<med>.`), so an id cut short must not match."""
    hid = _launch(client, kit)
    sid = _session(hid)
    med = _put(client, _cred(hid, sid), _png(7))
    assert client.get(f"{FILES}/{med[:-1]}", headers=_auth(_cred(hid, sid))).status_code == 404


def _both(client, tok_headers: dict):
    return [client.get(f"{FILES}/med_{'1' * 16}", headers=tok_headers),
            client.post(FILES, content=_png(8), headers=tok_headers)]


def test_an_organization_members_key_is_not_accepted(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    before = _blobs(sid)
    for r in _both(client, HEADERS) + _both(client, {**HEADERS, "x-harness-session": sid}):
        assert r.status_code == 401, r.text
    assert _blobs(sid) == before


def test_no_credential_or_another_kind_of_credential_is_refused(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    good = _cred(hid, sid)
    body, sig = good[4:].rsplit(".", 1)
    forged_body = base64.urlsafe_b64encode(
        f"{hid}|{_session(hid)}|{_key(hid)}|{int(time.time()) + 600}".encode()).decode().rstrip("=")
    for tok in ["", "nonsense", "hrs_", "hrs_" + body, "hrs_" + body + "." + "0" * 64,
                f"hrs_{forged_body}.{sig}",                      # another session, this one's signature
                good[:-1] + ("0" if good[-1] != "0" else "1"),
                app._mint_turn_cred(sid, "conn"),                # the model broker's credential
                _expired(hid, sid)]:
        for r in _both(client, _auth(tok) if tok else {}):
            assert r.status_code == 401, (tok[:12], r.status_code, r.text)
    assert _blobs(sid) == []


def test_a_credential_for_no_session_has_no_files(client, kit, provider):
    hid = _launch(client, kit)
    for r in _both(client, _auth(_cred(hid, ""))):
        assert r.status_code == 404, r.text


def test_a_credential_outlives_nothing_it_was_minted_for(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    med = _put(client, tok, _png(9))
    # the session is deleted
    asyncio.run(app._vg_upsert("HarnessSession", sid, {"status": "deleted"}))
    assert [r.status_code for r in _both(client, _auth(tok))] == [404, 404]
    assert client.get(f"{FILES}/{med}", headers=_auth(tok)).status_code == 404
    # the media tools are switched off on the agent
    sid2 = _session(hid)
    tok2 = _cred(hid, sid2)
    assert _upload(client, tok2, _png(10)).status_code == 200
    servers = [{**s, "enabled": False} if s.get("id") == ENTRY_ID else s for s in _stored(hid)]
    asyncio.run(app._mcp_write(hid, servers))
    assert [r.status_code for r in _both(client, _auth(tok2))] == [404, 404]


def test_a_credential_does_not_outlive_its_agent(client, kit, provider):
    """Marked deleted and nothing else changed, so it is this check that answers and not the
    connection having gone with the agent."""
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    med = _put(client, tok, _png(15))
    asyncio.run(app._vg_upsert("Harness", hid, {"deleted": "1"}))
    assert [r.status_code for r in _both(client, _auth(tok))] == [404, 404]
    assert client.get(f"{FILES}/{med}", headers=_auth(tok)).status_code == 404


def test_a_session_of_another_organization_is_refused(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid, org="someone-else")
    assert [r.status_code for r in _both(client, _auth(_cred(hid, sid)))] == [404, 404]


# ── limits on how often ───────────────────────────────────────────────────────────────────────
def test_fetches_are_limited_per_session_and_say_when_to_come_back(client, kit, provider, monkeypatch):
    monkeypatch.setitem(app._MEDIA_AGENT_PER_MINUTE, "fetch", 3)
    hid, a, b = _two_sessions(client, kit)
    med = _put(client, _cred(hid, a), _png(11))
    codes = [client.get(f"{FILES}/{med}", headers=_auth(_cred(hid, a))).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    slow = client.get(f"{FILES}/{med}", headers=_auth(_cred(hid, a)))
    assert slow.status_code == 429 and 1 <= int(slow.headers["retry-after"]) <= 61
    assert slow.json()["error"]["code"] == "rate_limited" and b"PNG" not in slow.content
    # another session is not slowed by this one, and uploads have their own count
    other = _put(client, _cred(hid, b), _png(12))
    assert client.get(f"{FILES}/{other}", headers=_auth(_cred(hid, b))).status_code == 200
    assert _upload(client, _cred(hid, a), _png(13)).status_code == 200


def test_uploads_are_limited_per_session_and_a_refused_one_keeps_nothing(client, kit, provider, monkeypatch):
    monkeypatch.setitem(app._MEDIA_AGENT_PER_MINUTE, "upload", 2)
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    codes = [_upload(client, tok, _png(20 + i)).status_code for i in range(4)]
    assert codes == [200, 200, 429, 429]
    assert len([f for f in _blobs(sid) if not f.endswith(".meta")]) == 2
    assert _session_vertex(sid)["media_upload_count"] == "2"


def test_the_window_passes_and_refusals_do_not_extend_it(monkeypatch):
    monkeypatch.setitem(app._MEDIA_AGENT_PER_MINUTE, "fetch", 2)
    assert [app._media_agent_wait("s", "fetch", now=t) for t in (0.0, 1.0)] == [0, 0]
    assert app._media_agent_wait("s", "fetch", now=30.0) > 0
    assert app._media_agent_wait("s", "fetch", now=59.0) > 0       # asked again and again: not counted
    assert app._media_agent_wait("s", "fetch", now=60.5) == 0      # the first one is a minute old
    assert app._media_agent_wait("s", "fetch", now=60.6) > 0
    assert app._media_agent_wait("s", "fetch", now=61.5) == 0


def test_a_request_without_a_valid_credential_does_not_use_a_sessions_allowance(client, kit, provider, monkeypatch):
    monkeypatch.setitem(app._MEDIA_AGENT_PER_MINUTE, "fetch", 2)
    hid = _launch(client, kit)
    sid = _session(hid)
    med = _put(client, _cred(hid, sid), _png(14))
    for _ in range(10):
        assert client.get(f"{FILES}/{med}", headers=_auth("hrs_forged.0")).status_code == 401
    assert client.get(f"{FILES}/{med}", headers=_auth(_cred(hid, sid))).status_code == 200


# ── what an upload may be ─────────────────────────────────────────────────────────────────────
def test_an_uploaded_picture_reads_back_byte_for_byte_and_can_seed_a_render(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    data = _png(30)
    r = _upload(client, tok, data)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["kind"] == "image" and out["mime"] == "image/png" and out["bytes"] == len(data)
    assert set(out) == {"media_id", "kind", "mime", "bytes", "width", "height"}
    assert client.get(f"{FILES}/{out['media_id']}", headers=_auth(tok)).content == data
    _ok(_call(client, tok, "generate_image", {"prompt": "the same room at night",
                                              "from_image": out["media_id"]}))
    assert base64.b64encode(data).decode() in provider.calls[-1]["raw"].decode()


@pytest.mark.parametrize("name,data,status", [
    ("a clip", MP4, 415), ("a sound", WAV, 415), ("a gif", GIF, 415), ("a page", HTML, 415),
    ("an svg", SVG, 415), ("text", b"hello", 415), ("nothing", b"", 400),
    ("a png header and nothing else", b"\x89PN", 415),
])
def test_only_a_picture_is_kept_whatever_the_request_says_it_is(client, kit, provider, name, data, status):
    hid = _launch(client, kit)
    sid = _session(hid)
    r = _upload(client, _cred(hid, sid), data, **{"content-type": "image/png",
                                                 "x-media-kind": "image"})
    assert r.status_code == status, (name, r.text)
    assert _blobs(sid) == []
    assert "media_upload_count" not in _session_vertex(sid)


@pytest.mark.parametrize("width,height,status", [
    (64, 64, 200), (8192, 8192, 200), (8193, 8192, 415), (100_000, 100_000, 415), (0, 0, 415), (64, 0, 415),
])
def test_where_a_picture_can_be_measured_its_frame_is_held_to_a_limit(client, kit, provider, monkeypatch,
                                                                      width, height, status):
    """The rule, with the measurement stood in for: a deployment that has ffmpeg refuses a picture
    it could not measure and one whose frame is beyond what a render takes."""
    data = _png(33)
    monkeypatch.setattr(media_plane, "have_ffmpeg", lambda: True)
    monkeypatch.setattr(media_plane, "verify", lambda kind, d: {
        "mime": "image/png", "ext": "png", "bytes": len(d), "width": width, "height": height, "seconds": 0.0})
    hid = _launch(client, kit)
    sid = _session(hid)
    r = _upload(client, _cred(hid, sid), data)
    assert r.status_code == status, r.text
    assert bool(_blobs(sid)) == (status == 200)


def test_where_it_cannot_be_measured_a_picture_is_kept_on_what_its_bytes_say(client, kit, provider, monkeypatch):
    monkeypatch.setattr(media_plane, "have_ffmpeg", lambda: False)
    hid = _launch(client, kit)
    sid = _session(hid)
    r = _upload(client, _cred(hid, sid), _png(34))
    assert r.status_code == 200 and r.json()["width"] is None and r.json()["height"] is None       # not measured, never 0 x 0


@needs_ffmpeg
def test_a_real_picture_is_measured_and_one_that_only_starts_like_a_picture_is_refused(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    good = _upload(client, tok, _png(35, w=8, h=4))
    assert good.status_code == 200, good.text
    assert (good.json()["width"], good.json()["height"]) == (8, 4)
    before = _blobs(sid)
    for broken in (b"\x89PNG\r\n\x1a\n" + bytes(64), _png(36)[:40], b"\xff\xd8\xff\xe0" + bytes(64),
                   b"RIFF\x10\x00\x00\x00WEBP" + bytes(64)):
        r = _upload(client, tok, broken)
        assert r.status_code == 415, r.text
    assert _blobs(sid) == before


@needs_ffmpeg
def test_a_small_file_that_declares_an_enormous_frame_is_refused(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    bomb = _png(37, w=2, h=2).replace(struct.pack(">II", 2, 2), struct.pack(">II", 60_000, 60_000), 1)
    r = _upload(client, _cred(hid, sid), bomb)
    assert r.status_code == 415, r.text
    assert _blobs(sid) == []


def test_a_picture_larger_than_the_limit_is_refused_by_its_declared_size(client, kit, provider, monkeypatch):
    monkeypatch.setattr(app, "_MEDIA_AGENT_UPLOAD_MAX", 4096)
    hid = _launch(client, kit)
    sid = _session(hid)
    big = _png(31) + b"\x00" * 5000
    r = _upload(client, _cred(hid, sid), big)
    assert r.status_code == 413 and r.json()["error"]["detail"] == {"max_bytes": 4096}
    assert _blobs(sid) == []


def test_a_body_longer_than_it_declares_is_stopped_at_the_limit(client, kit, provider, monkeypatch):
    monkeypatch.setattr(app, "_MEDIA_AGENT_UPLOAD_MAX", 4096)
    hid = _launch(client, kit)
    sid = _session(hid)
    sent = []

    def body():
        yield _png(32)
        for _ in range(200):                    # no content-length: the size is only what arrives
            sent.append(1)
            yield b"\x00" * 1024

    r = client.post(FILES, content=body(), headers=_auth(_cred(hid, sid)))
    assert r.status_code == 413, r.text
    assert _blobs(sid) == [] and "media_upload_count" not in _session_vertex(sid)


def test_a_session_holds_a_limited_number_of_uploads(client, kit, provider, monkeypatch):
    monkeypatch.setattr(app, "_MEDIA_AGENT_UPLOADS_PER_SESSION", 3)
    hid, a, b = _two_sessions(client, kit)
    codes = [_upload(client, _cred(hid, a), _png(40 + i)).status_code for i in range(5)]
    assert codes == [200, 200, 200, 409, 409]
    last = _upload(client, _cred(hid, a), _png(50))
    assert last.json()["error"]["code"] == "upload_limit_reached"
    assert last.json()["error"]["detail"] == {"max_files": 3}
    assert len([f for f in _blobs(a) if not f.endswith(".meta")]) == 3
    assert _upload(client, _cred(hid, b), _png(51)).status_code == 200     # another session's own count


def test_uploads_sent_at_once_cannot_pass_the_limit_together(client, kit, provider, monkeypatch):
    monkeypatch.setattr(app, "_MEDIA_AGENT_UPLOADS_PER_SESSION", 2)
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)

    async def burst():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app),
                                     base_url="http://gateway.test") as c:
            return await asyncio.gather(*[c.post(FILES, content=_png(60 + i), headers=_auth(tok))
                                          for i in range(8)])

    codes = sorted(r.status_code for r in asyncio.run(burst()))
    assert codes == [200, 200] + [409] * 6
    assert len([f for f in _blobs(sid) if not f.endswith(".meta")]) == 2
    assert _session_vertex(sid)["media_upload_count"] == "2"


def test_what_is_kept_counts_toward_the_organizations_storage(client, kit, provider):
    org = "storageorg" + os.urandom(3).hex()
    hid = _launch(client, kit, org=org)
    sid = _session(hid, org=org)
    tok = _cred(hid, sid)

    def usage() -> int:
        r = client.get("/internal/storage-usage", headers={"x-harness-internal": "test-internal-key"})
        assert r.status_code == 200, r.text
        return int(r.json()["by_org"].get(org, 0))

    assert usage() == 0
    one, two = _png(70), _png(71, w=8, h=8)
    _put(client, tok, one), _put(client, tok, two)
    assert usage() == len(one) + len(two)
    assert _upload(client, tok, HTML).status_code == 415
    assert usage() == len(one) + len(two)                  # a refused upload stores and counts nothing
    asyncio.run(app._vg_upsert("HarnessSession", sid, {"checkpoint_bytes": "1000"}))
    assert usage() == 1000 + len(one) + len(two)           # beside the workspace, not instead of it
    asyncio.run(app._vg_upsert("HarnessSession", sid, {"status": "deleted"}))
    assert usage() == 0


def test_deleting_the_session_removes_what_was_uploaded(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    _put(client, _cred(hid, sid), _png(72))
    assert _blobs(sid)
    asyncio.run(app._media_session_purge(sid))
    assert _blobs(sid) == []


def test_the_provider_key_is_in_neither_routes_answers(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    made = _ok(_call(client, tok, "generate_image", {"prompt": "a harbour"}))
    answers = [_upload(client, tok, _png(73)), client.get(f"{FILES}/{made['media_id']}", headers=_auth(tok)),
               client.get(f"{FILES}/med_{'2' * 16}", headers=_auth(tok)), _upload(client, tok, HTML)]
    for r in answers:
        assert PROVIDER_KEY.encode() not in r.content
        assert PROVIDER_KEY not in json.dumps(dict(r.headers))


# ── what the session may still spend ──────────────────────────────────────────────────────────
def test_list_capabilities_says_the_sessions_limit_and_what_it_has_spent(client, kit, provider, monkeypatch):
    hid, a, b = _two_sessions(client, kit)
    tok = _cred(hid, a)
    first = _ok(_call(client, tok, "list_capabilities"))
    assert first["session"] == {"budget_usd": media_plane.SESSION_BUDGET_USD, "spent_usd": 0}
    made = _ok(_call(client, tok, "generate_image", {"prompt": "a harbour"}))

    async def bill():
        job = await app._media_job_get(made["job_id"])
        job["usd"] = 1.25
        await app._media_job_save(job)

    asyncio.run(bill())
    assert _ok(_call(client, tok, "list_capabilities"))["session"]["spent_usd"] == 1.25
    assert _ok(_call(client, _cred(hid, b), "list_capabilities"))["session"]["spent_usd"] == 0   # its own sum
    # a credential for no session is told nothing about one, and the list itself is what it was
    bare = _ok(_call(client, _cred(hid, ""), "list_capabilities"))
    assert "session" not in bare and bare["capabilities"] == first["capabilities"]


# ── several input images ──────────────────────────────────────────────────────────────────────
def _gemini_parts(call: dict) -> list:
    return call["body"]["contents"][0]["parts"]


def test_the_single_image_request_is_byte_for_byte_what_it_always_was(client, kit, provider):
    """Written out as the literal body, so a change to what one input image sends cannot pass by
    changing both sides of a comparison."""
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    data = _png(80)
    med = _put(client, tok, data)
    _ok(_call(client, tok, "generate_image", {"prompt": "the same face, smiling", "from_image": med}))
    one = provider.calls[-1]
    expected = json.dumps({"contents": [{"parts": [
        {"text": "the same face, smiling"},
        {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(data).decode()}}]}]})
    assert one["url"].endswith("/v1beta/models/google/gemini-3.1-flash-lite-image:generateContent")
    assert json.dumps(one["body"]) == expected
    assert sorted(one["body"]) == ["contents"]
    # a list of one is that same request, to the byte
    _ok(_call(client, tok, "generate_image", {"prompt": "the same face, smiling", "from_images": [med]}))
    assert provider.calls[-1]["raw"] == one["raw"] and provider.calls[-1]["url"] == one["url"]


def test_the_single_image_job_records_what_it_always_recorded(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    med = _put(client, tok, _png(81))
    made = _ok(_call(client, tok, "generate_image", {"prompt": "p", "from_image": med}))
    params = (asyncio.run(app._media_job_get(made["job_id"])) or {}).get("params") or {}
    assert params.get("from_media") == med
    assert not {"from_medias", "images", "image_mimes", "image", "image_mime"} & set(params)
    # and a list of one is recorded as that same request, not as a list
    listed = _ok(_call(client, tok, "generate_image", {"prompt": "p", "from_images": [med]}))
    assert "input_images" not in listed and listed["model"] == made["model"]
    assert (asyncio.run(app._media_job_get(listed["job_id"])) or {}).get("params") == params


def test_every_one_of_several_images_is_sent_in_the_order_named(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    pics = [_png(90 + i) for i in range(4)]
    meds = [_put(client, tok, p) for p in pics]
    made = _ok(_call(client, tok, "generate_image", {"prompt": "her, in that kitchen",
                                                    "from_images": meds}))
    assert made["capability"] == "image_to_image" and made["input_images"] == 4
    parts = _gemini_parts(provider.calls[-1])
    assert parts[0] == {"text": "her, in that kitchen"}
    assert [p["inlineData"]["data"] for p in parts[1:]] == [base64.b64encode(p).decode() for p in pics]
    assert all(p["inlineData"]["mimeType"] == "image/png" for p in parts[1:])


def test_six_are_taken_and_seven_none_or_both_arguments_are_refused_before_anything_is_sent(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    meds = [_put(client, tok, _png(100 + i)) for i in range(7)]
    _ok(_call(client, tok, "generate_image", {"prompt": "p", "from_images": meds[:6]}))
    assert len(_gemini_parts(provider.calls[-1])) == 7
    sent = len(provider.calls)
    for args, said in (({"from_images": meds}, "takes 1 to 6 ids and 7 were sent"),
                       ({"from_images": []}, "takes 1 to 6 ids and 0 were sent"),
                       ({"from_images": meds[:2], "from_image": meds[2]}, "not both"),
                       ({"from_images": [meds[0]], "from_image": meds[1]}, "not both")):
        res = _call(client, tok, "generate_image", {"prompt": "p", **args})
        assert res.get("isError") is True and "Nothing was generated" in _text(res), args
        assert said in _text(res), (args, _text(res))
    for bad in ({"from_images": "med_x"}, {"from_images": [1, 2]}, {"from_images": [meds[0], None]}):
        res = _call(client, tok, "generate_image", {"prompt": "p", **bad})
        assert res.get("isError") is True and "was not run" in _text(res), bad
    assert len(provider.calls) == sent


def test_each_image_is_resolved_inside_the_session(client, kit, provider):
    hid, a, b = _two_sessions(client, kit)
    mine = _put(client, _cred(hid, a), _png(110))
    theirs = _put(client, _cred(hid, b), _png(111))
    their_job = _ok(_call(client, _cred(hid, b), "generate_image", {"prompt": "p"}))["job_id"]
    sent = len(provider.calls)
    for ref in (theirs, their_job, "med_" + "3" * 16, "../" + theirs, f"{b}/{theirs}"):
        res = _call(client, _cred(hid, a), "generate_image", {"prompt": "p", "from_images": [mine, ref]})
        assert res.get("isError") is True and "Nothing was generated" in _text(res), ref
    assert len(provider.calls) == sent
    assert base64.b64encode(_png(111)).decode() not in json.dumps([c["body"] for c in provider.calls[sent:]])


def test_when_no_candidate_takes_that_many_the_call_says_so_and_drops_nothing(client, kit, provider, monkeypatch):
    real = media_plane.input_images_max
    monkeypatch.setattr(media_plane, "input_images_max", lambda cand: min(2, real(cand)))
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    meds = [_put(client, tok, _png(120 + i)) for i in range(3)]
    sent = len(provider.calls)
    res = _call(client, tok, "generate_image", {"prompt": "p", "from_images": meds})
    assert res.get("isError") is True
    assert "takes 2 input images and 3 were sent" in _text(res)
    assert len(provider.calls) == sent                      # not one request, with fewer images or any
    _ok(_call(client, tok, "generate_image", {"prompt": "p", "from_images": meds[:2]}))
    assert len(_gemini_parts(provider.calls[-1])) == 3


def test_the_images_themselves_are_not_written_onto_the_job(client, kit, provider):
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    pics = [_png(130 + i, w=16, h=16) for i in range(3)]
    meds = [_put(client, tok, p) for p in pics]
    made = _ok(_call(client, tok, "generate_image", {"prompt": "p", "from_images": meds}))
    row = json.dumps(asyncio.run(app.BACKING.graph.get(made["job_id"], label="MediaJob")) or {})
    for p in pics:
        assert base64.b64encode(p).decode() not in row
    params = (asyncio.run(app._media_job_get(made["job_id"])) or {}).get("params") or {}
    assert params.get("from_medias") == meds and "images" not in params and "image_mimes" not in params


def test_a_chain_that_moves_on_sends_the_next_model_every_image_again(client, kit, provider, monkeypatch):
    # As measured on 2026-12-02 one candidate takes several images, so there is no second one for a
    # chain to move on to. The rule is held here against the day there is: every gemini candidate
    # that takes an image is given the tool's limit for this test.
    real = media_plane.input_images_max
    monkeypatch.setattr(media_plane, "input_images_max", lambda cand: (
        media_plane.MAX_INPUT_IMAGES if cand.get("shape") == "gemini" and cand.get("accepts_input_image") else real(cand)))
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    pics = [_png(140 + i) for i in range(3)]
    meds = [_put(client, tok, p) for p in pics]
    made = _ok(_call(client, tok, "generate_image", {"prompt": "p", "from_images": meds}))
    first_model = made["model"]

    async def move_on():
        job = await app._media_job_get(made["job_id"])
        assert "images" not in (job.get("params") or {})     # as it comes back off the store
        return await app._media_job_resubmit(job, app._MediaBudget()), job

    sent = len(provider.calls)
    took, job = asyncio.run(move_on())
    assert took is True and job["model"] != first_model
    again = provider.calls[sent:]
    assert len(again) == 1 and first_model not in again[0]["url"]
    assert [p["inlineData"]["data"] for p in _gemini_parts(again[0])[1:]] == \
        [base64.b64encode(p).decode() for p in pics]


def test_images_too_large_to_send_together_are_refused(client, kit, provider, monkeypatch):
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    meds = [_put(client, tok, _png(150 + i)) for i in range(3)]
    monkeypatch.setattr(app, "_MEDIA_INPUT_IMAGES_MAX_B64", 150)
    sent = len(provider.calls)
    res = _call(client, tok, "generate_image", {"prompt": "p", "from_images": meds})
    assert res.get("isError") is True and "too large to send together" in _text(res)
    assert len(provider.calls) == sent


# ── the catalogue's rule, on its own ──────────────────────────────────────────────────────────
def test_how_many_images_a_candidate_is_sent():
    one = {"model": "m", "shape": "gemini", "accepts_input_image": True}
    assert media_plane.input_images_max(one) == 1
    assert media_plane.input_images_max({**one, "max_input_images": 4}) == 4
    assert media_plane.input_images_max({**one, "max_input_images": 99}) == media_plane.MAX_INPUT_IMAGES == 6
    assert media_plane.input_images_max({**one, "max_input_images": "many"}) == 1
    assert media_plane.input_images_max({**one, "max_input_images": 0}) == 1
    assert media_plane.input_images_max({**one, "accepts_input_image": False, "max_input_images": 4}) == 0
    # a shape whose request has one place for an image is sent one, whatever its entry claims
    for shape in ("image-generation", "video-generation", "vercel-video"):
        assert media_plane.input_images_max({**one, "shape": shape, "max_input_images": 6}) == 1


def test_a_candidate_that_takes_fewer_is_skipped_and_one_that_takes_none_says_why():
    cand = {"model": "m", "shape": "gemini", "accepts_input_image": True, "max_input_images": 3}
    assert media_plane.can_serve(cand, {"images": ["a", "b", "c"]}) == ""
    assert media_plane.can_serve(cand, {"images": ["a", "b", "c", "d"]}) == \
        "m takes 3 input images and 4 were sent"
    assert media_plane.can_serve({**cand, "max_input_images": 1}, {"images": ["a", "b"]}) == \
        "m takes 1 input image and 2 were sent"
    assert "ignores an input image" in media_plane.can_serve(
        {"model": "m", "shape": "gemini"}, {"images": ["a", "b"]})
    assert media_plane.can_serve({**cand, "shape": "image-generation"}, {"images": ["a", "b"]}) == \
        "m takes 1 input image and 2 were sent"
    assert media_plane.can_serve(cand, {"image": "a"}) == ""        # the single-image rule is untouched


def test_the_two_shapes_that_carry_several_carry_them_and_record_a_count():
    params = {"prompt": "p", "images": ["AAAA", "BBBB"], "image_mimes": ["image/png", "image/jpeg"]}
    g = media_plane.build_submit({"model": "g", "shape": "gemini", "accepts_input_image": True,
                                  "max_input_images": 6}, TR, params)
    assert g.body == {"contents": [{"parts": [
        {"text": "p"}, {"inlineData": {"mimeType": "image/png", "data": "AAAA"}},
        {"inlineData": {"mimeType": "image/jpeg", "data": "BBBB"}}]}]}
    assert g.tunables == {"prompt": "p", "images": 2}
    o = media_plane.build_submit({"model": "o", "shape": "openai", "accepts_input_image": True,
                                  "max_input_images": 6}, TR, params)
    assert o.body["messages"][0]["content"] == [
        {"type": "text", "text": "p"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,BBBB"}}]
    assert o.tunables == {"prompt": "p", "images": 2}
    # a candidate that does not declare `image` is sent none of them
    bare = media_plane.build_submit({"model": "g", "shape": "gemini", "params": ["prompt"]}, TR, params)
    assert bare.body == {"contents": [{"parts": [{"text": "p"}]}]} and bare.tunables == {"prompt": "p"}


def test_with_the_catalogue_as_measured_several_images_have_one_model_and_no_other_is_tried(client, kit, provider):
    """The catalogue as it stands: one candidate was measured to take several images. When it fails,
    the call says so. It is not retried on a model that would be sent one image of the three."""
    hid = _launch(client, kit)
    sid = _session(hid)
    tok = _cred(hid, sid)
    meds = [_put(client, tok, _png(160 + i)) for i in range(3)]
    made = _ok(_call(client, tok, "generate_image", {"prompt": "p", "from_images": meds}))
    assert made["model"] == "google/gemini-3.1-flash-lite-image"
    provider.fail_models = {"gemini-3.1-flash-lite-image"}
    sent = len(provider.calls)
    res = _call(client, tok, "generate_image", {"prompt": "p", "from_images": meds})
    assert res.get("isError") is True, _text(res)
    after = provider.calls[sent:]
    assert all("gemini-3.1-flash-lite-image" in c["url"] for c in after), [c["url"] for c in after]
    assert "takes 1 input image and 3 were sent" in _text(res)


def test_vercels_two_gemini_image_models_are_sent_several_images_as_measured():
    """Measured 2026-12-06 through Vercel AI Gateway, 1 to 6 input images each. Before it, a call with
    three had no model on an instance whose one provider is Vercel."""
    measured = ["google/gemini-2.5-flash-image", "google/gemini-3.1-flash-lite-image"]
    cands = [c for c in media_plane.capability("image_to_image")["candidates"]
             if c.get("provider") == "vercel" and c.get("model") in measured]
    assert sorted(c["model"] for c in cands) == measured
    base = media_plane.provider_meta("vercel")["base_url"]
    params = {"prompt": "p", "images": ["AAAA", "BBBB", "CCCC"], "image_mimes": ["image/png"] * 3}
    for cand in cands:
        assert media_plane.input_images_max(cand) == 6, cand["model"]
        assert media_plane.can_serve(cand, params) == "", cand["model"]
        sub = media_plane.build_submit(cand, base, params)
        parts = sub.body["messages"][0]["content"]
        assert [x["image_url"]["url"][-4:] for x in parts if x.get("type") == "image_url"] == ["AAAA", "BBBB", "CCCC"]
        assert sub.url.startswith(base) and sub.tunables.get("images") == 3
        seven = {"prompt": "p", "images": ["A"] * 7, "image_mimes": ["image/png"] * 7}
        assert "takes 6 input images and 7 were sent" in media_plane.can_serve(cand, seven)


def test_every_entry_that_claims_several_is_on_a_shape_that_carries_them():
    cat = media_plane.catalog()
    caps = cat.get("capabilities") or cat
    claimed = 0
    for name in media_plane.capability_names():
        for cand in (caps.get(name) or {}).get("candidates") or []:
            if isinstance(cand, dict) and "max_input_images" in cand:
                claimed += 1
                assert cand.get("shape") in media_plane._MULTI_IMAGE_SHAPES, cand.get("model")
                assert cand.get("accepts_input_image") is True, cand.get("model")
                assert 1 < int(cand["max_input_images"]) <= media_plane.MAX_INPUT_IMAGES, cand.get("model")
    assert claimed >= 1
