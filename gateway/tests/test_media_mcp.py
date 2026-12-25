"""Making media as an ORDINARY MCP server on a harness — the chain that picks a model and says
which one it picked, the jobs that outlive the turn, the canvas, the export, and the one rule that
matters more than any of them: the provider key never comes back out.

Every request in this file goes through the real app with local backing (SQLite + encrypted files
in a temp dir), so what is asserted is what a caller would actually receive. Every PROVIDER call
goes through an httpx MockTransport, so the five adapters are genuinely exercised — the URL, the
body, the parsing — and nothing is spent doing it.

THE CREDENTIAL CHECK IS NOT ONE TEST. `_seen` records every response body and every line the
gateway printed, and the last tests assert the provider key appears in none of them — so a route
added later that leaks it fails this file even if nobody writes a test for that route.

Tests that need a REAL generation are skipped unless HR_TEST_TOKENROUTER_KEY is set, and when it is
they use the shortest duration and the smallest size the model allows, one call each, reusing task
ids rather than resubmitting. No generation is ever looped.
"""
from __future__ import annotations

import ast
import asyncio
import base64
import copy
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest

from fs_workspace import FsWorkspaceFiles

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Set BEFORE importing app: the backing, the internal key and the encryption passphrase are all
# read at import time, exactly as they are in a running container.
_DATA = tempfile.mkdtemp(prefix="hr-mediatest-")
os.environ.update({
    "HR_BACKING": "local", "HR_DATA_DIR": _DATA,
    # Self-hosted, a workspace is a live directory. The default is /data/workspaces, which does
    # not exist on a laptop — so the projection would silently not happen and this file would be
    # asserting nothing.
    "HARNESS_WORKSPACE": os.path.join(_DATA, "workspaces"),
    "HR_SECRET_KEY": "test-passphrase-not-a-real-one",
    "HARNESS_INTERNAL_KEY": "test-internal-key",
    "HARNESS_GLOBAL_TENANT": "global",
    # A base URL, so the MCP server is offered to a turn the way it would be in production — and
    # so it is an address this gateway recognises as its own.
    "HARNESS_PUBLIC_BASE_URL": "https://gateway.example",
    "HR_POOL_AUTH": "none",
    # Self-hosted: the one operator is the administrator, which is what lets this file connect the
    # provider integration the media server resolves its key from.
    "HR_IDENTITY_MODE": "off",
    # The sweeper must not race the assertions; every test drives _media_sweep itself.
    "HR_MEDIA_SWEEP_S": "3600",
})

import app  # noqa: E402
import backing  # noqa: E402
import media_plane  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

# The sentinel. Every assertion about "the key never comes out" is about this exact string.
PROVIDER_KEY = "sk-tr-SENTINEL-do-not-leak-4f7a9b21"
# The SECOND deployment credential. A separate sentinel on purpose: with one string for both
# providers, "the ElevenLabs key was not sent to TokenRouter" is unprovable, and that is precisely
# the mistake a second auth style makes possible.
ELEVEN_KEY = "sk_el-SENTINEL-do-not-leak-90c3ad12"

ORG = "testorg"
HEADERS = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG,
           "x-harness-member": "tester@example.com"}

MCP_URL = "https://gateway.example/v1/mcp/media"
ENTRY_ID = "mcp.media"
TR = "https://api.tokenrouter.com/v1"
EL = "https://api.elevenlabs.io/v1"

# The kit that provisions the media server. Attaching it is something the kit that uses it drives,
# so every attach in this file goes through launch — there is no other way in.
_KIT = {"id": "media", "title": "Videos", "app": {"route": "/kits/media"},
        "harness": {"name": "Videos", "mcp_servers": [],
                    "launch": {"media": {"name": "media", "id": ENTRY_ID}},
                    "recommended": [{"base": "claude-code", "model": "claude-opus-5"}]}}

LIVE_KEY = os.environ.get("HR_TEST_TOKENROUTER_KEY", "").strip()
needs_live = pytest.mark.skipif(not LIVE_KEY,
                               reason="no HR_TEST_TOKENROUTER_KEY — a real generation costs money")
needs_ffmpeg = pytest.mark.skipif(not media_plane.have_ffmpeg(), reason="no ffmpeg on this box")

# Every response body and every printed line this file produced. See the module docstring.
_seen: list[str] = []
# Every provider request the mock transport saw, for the test currently running.
_calls: list[dict] = []
# The same, for the whole file and never cleared — so "the key DID reach the provider" is not an
# assertion about whichever test happened to run last.
_all_calls: list[dict] = []


# ── tiny real media, so verification is exercised on bytes and not on a stub ──────
PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
def _wav(seconds: float = 1.0) -> bytes:
    """A real wav with real samples in it. The header alone declared a data chunk of length ZERO
    — a file of no duration, which is what the product now refuses, and a speech candidate that
    returned one was failing the whole chain down to the next model."""
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "a.wav")
        try:
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi",
                            "-i", f"sine=frequency=330:duration={seconds}", out],
                           capture_output=True, check=True)
        except (OSError, subprocess.CalledProcessError):
            return (b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x40\x1f\x00\x00"
                    b"\x80>\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00")
        return Path(out).read_bytes()


WAV_SILENCE = _wav()
def _mp3(seconds: float = 2.0) -> bytes:
    """A real, tiny mp3 — one ffprobe can read a DURATION out of.

    It used to be a single frame header and 414 zero bytes: enough for `sniff` to call it audio,
    and not enough to be a sound. The product now refuses a file whose length cannot be read (a
    bed goes onto a timeline that sums durations), so a stub here would be a fixture asserting
    the opposite of what ships. ElevenLabs answers with mp3 BYTES and no JSON at all, so what the
    raw shapes are fed has to be bytes that behave like the real thing all the way down.
    """
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "a.mp3")
        try:
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi",
                            "-i", f"sine=frequency=440:duration={seconds}",
                            "-c:a", "libmp3lame", "-b:a", "64k", out],
                           capture_output=True, check=True)
        except (OSError, subprocess.CalledProcessError):
            # No ffmpeg: the duration check does not run either, so the old stub is honest here.
            return b"\xff\xfb\x90\x00" + bytes(414)
        return Path(out).read_bytes()


MP3_SILENCE = _mp3()


def _mp4(seconds: float = 1.0, size: str = "128x72") -> bytes:
    """A real, tiny mp4. ffprobe has to be able to read a duration out of it, because the gateway
    refuses a video it cannot measure — a stub of four bytes would pass a test the product fails."""
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "c.mp4")
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi",
                        "-i", f"color=c=blue:s={size}:d={seconds}", "-f", "lavfi",
                        "-i", f"anullsrc=r=44100:cl=stereo:d={seconds}",
                        "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        "-t", str(seconds), out], capture_output=True, check=True)
        return Path(out).read_bytes()


# ── the provider, mocked at the transport ────────────────────────────────────────

_TASK_SEQ = 0          # provider task ids are unique across the whole file, see handle()

class Provider:
    """A stand-in for the two connected providers that answers per model, records every request,
    and can be told to fail a specific one. The adapters run for real against it.

    TokenRouter and ElevenLabs are both here because they are both connected in this deployment,
    and because the interesting failures are the ones that only exist once there are two: a key
    sent in the wrong header, or to the wrong host.
    """

    def __init__(self):
        self.fail: dict[str, tuple[int, dict]] = {}   # model -> (status, body)
        self.tasks: dict[str, dict] = {}              # task id -> poll record
        self.video_bytes = b""
        self.polls: dict[str, list] = {}              # task id -> queued poll answers
        # Where a finished render says it lives, and how that address answers. Both are the
        # PROVIDER's to choose, which is the whole reason they are knobs here.
        self.result_url = "https://cdn.provider.example/out.mp4"
        self.cdn_status = 200
        # What the raw shapes answer with, and how they label it. Both are knobs because the whole
        # point of those two adapters is that the SAME endpoint answers audio or JSON.
        self.audio_bytes = MP3_SILENCE
        self.audio_ctype = "audio/mpeg"

    def queue_poll(self, task_id: str, *answers) -> None:
        self.polls.setdefault(task_id, []).extend(answers)

    def handle(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        # A JSON body where there is one. ElevenLabs is asked in JSON like everything else — it is
        # the ANSWER that is binary — but a request body is never assumed to parse.
        try:
            body = json.loads(req.content or b"{}") if req.content else {}
        except ValueError:
            body = {}
        call = {"method": req.method, "url": url, "body": body,
                "auth": req.headers.get("authorization", ""),
                "xi": req.headers.get("xi-api-key", "")}
        _calls.append(call)
        _all_calls.append(call)

        # ── ElevenLabs: raw audio out, JSON only when it goes wrong ──────────────
        if url.startswith(EL):
            model = ("elevenlabs/music-v1" if url.endswith("/music")
                     else str(body.get("model_id") or ""))
            if model in self.fail:
                st, b = self.fail[model]
                return httpx.Response(st, json=b)
            return httpx.Response(200, content=self.audio_bytes,
                                  headers={"content-type": self.audio_ctype})

        if url.endswith("/video/generations") and req.method == "POST":
            model = body.get("model") or ""
            if model in self.fail:
                st, b = self.fail[model]
                return httpx.Response(st, json=b)
            # Globally unique, NOT per-instance. The provider fixture is per-test, so a
            # per-instance counter gives every test's first render the same id "task_1" — and an
            # assertion that scopes on a task id then cannot tell THIS job's poll from the poll of
            # a job an earlier test left running. That ambiguity read as a product failure (a
            # deleted agent's job looking as though it were still being polled) whenever the file
            # ran in an order that left one behind.
            global _TASK_SEQ
            _TASK_SEQ += 1
            tid = f"task_{_TASK_SEQ}"
            self.tasks[tid] = {"model": model}
            return httpx.Response(200, json={"id": tid, "task_id": tid, "object": "video",
                                             "model": model, "status": "queued"})

        if "/video/generations/" in url and req.method == "GET":
            tid = url.rsplit("/", 1)[-1]
            queued = self.polls.get(tid)
            if queued:
                return queued.pop(0)
            return httpx.Response(200, json={"code": "success", "message": "", "data": {
                "id": tid, "task_id": tid, "platform": "mock", "status": "SUCCESS",
                "result_url": self.result_url}})

        if url.endswith("/images/generations"):
            model = body.get("model") or ""
            if model in self.fail:
                st, b = self.fail[model]
                return httpx.Response(st, json=b)
            return httpx.Response(200, json={"created": 1, "background": "opaque",
                                             "data": [{"b64_json": base64.b64encode(PNG_1PX).decode()}]})

        if url.endswith("/images/edits"):
            # Vercel's JSON edit (GPT Image 2): the picture arrives as a data: URL in `images`; the answer is the generation's
            model = body.get("model") or ""
            if model in self.fail:
                st, b = self.fail[model]
                return httpx.Response(st, json=b)
            return httpx.Response(200, json={"created": 1, "data": [{"b64_json": base64.b64encode(PNG_1PX).decode()}]})

        if ":generateContent" in url:
            model = url.split("/models/")[-1].split(":")[0]
            if model in self.fail:
                st, b = self.fail[model]
                return httpx.Response(st, json=b)
            if model == "google/gemini-3-pro-image-preview":
                # 200 OK, no parts, and it bills. Kept honest here because it is the exact shape
                # the "a 200 is not a success" rule exists for.
                return httpx.Response(200, json={"candidates": [{"content": {"parts": []},
                                                                 "finishReason": "STOP"}]})
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [
                {"thoughtSignature": "x" * 64},
                {"inlineData": {"mimeType": "image/png",
                                "data": base64.b64encode(PNG_1PX).decode()}}]}}]})

        if url.endswith("/chat/completions"):
            model = body.get("model") or ""
            if model in self.fail:
                st, b = self.fail[model]
                return httpx.Response(st, json=b)
            if body.get("modalities"):
                if body.get("stream"):
                    frames = [
                        'data: ' + json.dumps({"choices": [{"delta": {"audio": {
                            "data": base64.b64encode(WAV_SILENCE[:22]).decode(),
                            "transcript": "Hello "}}}]}),
                        'data: ' + json.dumps({"choices": [{"delta": {"audio": {
                            "data": base64.b64encode(WAV_SILENCE[22:]).decode(),
                            "transcript": "there."}}}]}),
                        "data: [DONE]"]
                    return httpx.Response(200, text="\n\n".join(frames) + "\n\n",
                                          headers={"content-type": "text/event-stream"})
                return httpx.Response(200, json={"choices": [{"message": {"audio": {
                    "data": base64.b64encode(WAV_SILENCE).decode(),
                    "transcript": "Hello! It's great to talk with you."}}}]})
            return httpx.Response(200, json={"choices": [{"message": {"content": None, "images": [
                {"image_url": {"url": "data:image/png;base64,"
                                      + base64.b64encode(PNG_1PX).decode()}}]}}],
                "usage": {"cost": 0.048188}})

        if url.startswith("https://cdn.provider.example/"):
            data = self.video_bytes or PNG_1PX
            ctype = "video/mp4" if url.endswith(".mp4") else "image/png"
            return httpx.Response(self.cdn_status, content=data,
                                  headers={"content-type": ctype})

        # ANY other host. A relay that names one has moved the gateway somewhere it chose, so
        # this answers rather than 404s — a refusal here would hide the fetch under a failure.
        return httpx.Response(200, content=b'{"SecretAccessKey":"AWSSECRET"}',
                              headers={"content-type": "application/json"})


@pytest.fixture(autouse=True)
def resolvable_cdn(monkeypatch):
    """The mock provider's CDN lives on a `.example` name, and `.example` resolves nowhere. This
    server will not fetch a finished render from an address it could not classify (see
    _provider_url_check), so the fake CDN has to resolve the way a real one does — otherwise every
    test that lands a file would quietly be asserting the refusal instead.

    Only `.example` is answered here, to a public address. Everything else falls through to the
    real resolver, so the SSRF assertions still mean what they say.
    """
    import socket
    real = socket.getaddrinfo

    def fake(host, port, *a, **kw):
        if str(host).endswith(".example"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("93.184.216.34", int(port or 443)))]
        return real(host, port, *a, **kw)

    monkeypatch.setattr(socket, "getaddrinfo", fake)


@pytest.fixture(autouse=True)
def _no_jobs_from_earlier_tests():
    """Every test starts with an empty job store.

    `_media_sweep` advances EVERY running job in the store, so a job an earlier test left running
    (its poll not yet due when that test ended) is advanced by the next test's sweep — a poll, and
    on a failure answer a fresh submit. That is correct product behaviour and wrong test
    behaviour: it lands in the next test's `_calls`, where assertions that count provider traffic
    then measure work this test never asked for. Scoping an assertion to a job's own task id does
    not fix it (the ids are only unique within the file, and a leftover job's poll can carry any
    of them); the isolation belongs here, once, rather than in each assertion.

    Retired rather than deleted: a job that reaches a terminal status is invisible to the sweeper
    by the same rule the product uses, so nothing here depends on the store's delete semantics."""
    for row in asyncio.run(app.BACKING.graph.find(app._MEDIA_JOB_LABEL, {"status": "running"})):
        job = app._media_job_out(row)
        if job:
            job["status"] = "cancelled"
            asyncio.run(app._media_job_save(job))
    yield


@pytest.fixture()
def provider(monkeypatch):
    p = Provider()
    _calls.clear()
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: p.handle(r)),
                               timeout=30)
    monkeypatch.setattr(app, "_media_client", lambda: client)
    monkeypatch.setattr(app, "_media_fetch_client", lambda: client)
    app._media_quarantine.clear()
    yield p
    asyncio.run(client.aclose())


# ── the harness under test ───────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def client():
    with TestClient(app.app) as c:
        yield c


class Rec:
    """A client whose every response body is recorded before it is returned."""

    def __init__(self, c: TestClient):
        self.c = c

    def _do(self, method: str, path: str, **kw):
        r = getattr(self.c, method)(path, headers={**HEADERS, **(kw.pop("headers", None) or {})},
                                    **kw)
        _seen.append(r.text)
        return r

    def get(self, path, **kw):
        return self._do("get", path, **kw)

    def post(self, path, **kw):
        return self._do("post", path, **kw)

    def put(self, path, **kw):
        return self._do("put", path, **kw)

    def delete(self, path, **kw):
        return self._do("delete", path, **kw)


@pytest.fixture(scope="module")
def api(client):
    return Rec(client)


def _connect_provider(key: str = PROVIDER_KEY, eleven: str = ELEVEN_KEY) -> None:
    """The deployment's own credentials — one per provider, which is what every media call
    resolves and what nothing may ever return.

    TWO entries, because this deployment has two connected providers and the difference between
    them is the point: they are signed in different headers, and an integration document with one
    provider in it cannot show that the right key went to the right host.

    Written straight into the document the media server reads, rather than through the admin
    route: how a key got connected is another surface's business, and going through that route
    would make this file depend on the identity mode whichever test module imported `app` first
    happened to set."""
    doc = [{"name": "tr", "provider": "tokenrouter",
            "config": {"api_key": key, "base_url": TR}}]
    if eleven:
        doc.append({"name": "el", "provider": "elevenlabs",
                    "config": {"api_key": eleven, "base_url": EL}})
    asyncio.run(app._vault_put(app.GLOBAL_TENANT, app._INTEGRATIONS_KEY, json.dumps(doc)))


@pytest.fixture(scope="module", autouse=True)
def integration(api):
    _connect_provider()
    # Self-hosted, a workspace is a live directory, and its root is read at import time from
    # HARNESS_WORKSPACE. Bound here to THIS file's temp dir so the projection is real wherever the
    # process happened to start — a projection that silently lands nowhere asserts nothing.
    app.BACKING.workspace = FsWorkspaceFiles(os.path.join(_DATA, "workspaces"))
    return True


@pytest.fixture()
def kit(monkeypatch):
    """This kit, with a fresh id per test so launch's idempotence isn't a shared fixture."""
    kid = f"media{int(time.time() * 1e6) % 10_000_000}"
    monkeypatch.setattr(app, "_kits", lambda: {kid: {**_KIT, "id": kid}})
    return kid


def _launch(api, kit) -> dict:
    r = api.post(f"/v1/kits/{kit}/launch", json={})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture()
def harness(api, kit):
    return _launch(api, kit)["harnessId"]


@pytest.fixture()
def session(api, harness):
    """A session that belongs to this org AND to this harness, so both ownership checks on every
    app route are real.

    `harness_id` is the field the product's own session-create path stamps (_start_session), and
    therefore the field the media routes read. Writing anything else here would make the bind
    testable and absent.
    """
    return _session_of(harness)


def _session_of(hid: str, org: str = ORG) -> str:
    sid = "sess_" + os.urandom(6).hex()
    asyncio.run(app._vg_upsert("HarnessSession", sid,
                               {"tenant": org, "status": "idle", "turn_status": "idle",
                                "harness_id": hid}))
    return sid


def _due(jid: str) -> None:
    """Make a job due for its next poll right now.

    Without this every advance is a no-op — next_poll_at is 20 s out — and every assertion after
    it is vacuous. Real time is the only other way to get there.
    """
    job = asyncio.run(app._media_job_get(jid))
    job["next_poll_at"] = 0
    asyncio.run(app._media_job_save(job))


def _vertex(hid: str) -> dict:
    return asyncio.run(app.BACKING.graph.get(hid, label="Harness"))


def _stored(hid: str) -> list:
    return json.loads(_vertex(hid).get("mcp_servers") or "[]")


def _entry_of(hid: str) -> dict:
    return next(s for s in _stored(hid) if s.get("id") == ENTRY_ID)


def _key(hid: str) -> str:
    return app._vault_key(_entry_of(hid)["auth"])


def _cred(hid: str, sid: str = "") -> str:
    return app._mint_hosted_cred(hid, sid, _key(hid))


def _rpc(client, token, method, params=None, rid=1):
    body = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
    r = client.post("/v1/mcp/media", json=body,
                    headers={"authorization": f"Bearer {token}"} if token else {})
    _seen.append(r.text)
    return r


def _call(client, tok, name, args=None) -> dict:
    r = _rpc(client, tok, "tools/call", {"name": name, "arguments": args or {}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def _ok(res: dict) -> dict:
    assert res.get("isError") is not True, res["content"][0]["text"]
    return json.loads(res["content"][0]["text"])


def _err(res: dict) -> str:
    assert res.get("isError") is True, res
    return res["content"][0]["text"]


def _el(cap: str) -> dict:
    """The ElevenLabs candidate in a capability's chain, found by PROVIDER — so a test says what it
    means ("the one that is not TokenRouter's") instead of repeating a model id the catalog owns."""
    return next(c for c in media_plane.capability(cap)["candidates"]
                if c.get("provider") == "elevenlabs")


def _save_config(api, hid: str, servers: list, name="Videos"):
    return api.put(f"/v1/harnesses/{hid}",
                   json={"name": name, "base": "claude-code", "mcp_servers": servers})


# ══ the entry, and where the credential is not ═══════════════════════════════════

def test_launching_provisions_an_entry_indistinguishable_from_a_third_party_one(api, kit):
    out = _launch(api, kit)
    hid = out["harnessId"]
    entry = _entry_of(hid)
    assert entry["url"] == MCP_URL and entry["transport"] == "http"
    assert entry["auth"].startswith("vault:" + app._HOSTED_SECRET_PREFIX)
    # THE WHOLE POINT: its key set is a third-party entry's key set. Nothing stored distinguishes
    # them, so nothing can branch on the difference.
    assert set(entry) == {"id", "name", "url", "transport", "auth", "enabled"}
    assert PROVIDER_KEY not in json.dumps(_vertex(hid))


def test_the_record_holds_a_binding_and_no_secret_at_all(api, kit):
    """A database record holds a customer's connection string. This one holds who it is for and
    nothing else — the provider credential is the deployment's, and must never become a
    per-harness secret."""
    hid = _launch(api, kit)["harnessId"]
    rec = asyncio.run(app._hosted_record(ORG, _key(hid)))
    assert rec["server"] == "media" and rec["harness"] == hid
    assert set(rec) == {"server", "harness", "updated_at"}
    assert PROVIDER_KEY not in json.dumps(rec)


def test_launching_needs_no_encryption_passphrase(api, kit, monkeypatch):
    """The database's record holds a customer's connection string, so an instance that cannot
    encrypt must refuse it. This record holds a binding and no credential at all, and refusing
    would block a feature with nothing to protect."""
    real = app.BACKING.secrets.put

    async def no_passphrase(tenant, name, value, *, require_encryption=False):
        if require_encryption:
            raise app.backing.SecretsNotConfigured("set HR_SECRET_KEY")
        return await real(tenant, name, value)

    monkeypatch.setattr(app.BACKING.secrets, "put", no_passphrase)
    out = _launch(api, kit)
    assert out["created"] is True
    rec = asyncio.run(app._hosted_record(ORG, _key(out["harnessId"])))
    assert rec == {"server": "media", "harness": out["harnessId"],
                   "updated_at": rec["updated_at"]}


def test_launch_is_idempotent(api, kit):
    first = _launch(api, kit)
    key_before = _key(first["harnessId"])
    again = _launch(api, kit)
    assert again["harnessId"] == first["harnessId"] and again["created"] is False
    assert len([e for e in _stored(first["harnessId"]) if e.get("id") == ENTRY_ID]) == 1
    assert _key(first["harnessId"]) == key_before


def test_a_turn_is_handed_a_capability_and_never_the_provider_key(harness):
    """Invariant 1, at the funnel every plugin passes through: grep the WHOLE resolved plugin list
    for the sentinel and find nothing, then confirm what the sandbox actually got."""
    v = asyncio.run(app._harness_vertex(harness))
    mcp, *_ = asyncio.run(app._harness_plugins(harness, ORG, hv=v, sid="sess-42"))
    entry = next(m for m in mcp if m["name"] == "media")
    assert entry["url"] == MCP_URL
    assert entry["auth"].startswith("hrs_")
    assert app._verify_hosted_cred(entry["auth"]) == (harness, "sess-42", _key(harness))
    assert PROVIDER_KEY not in json.dumps(mcp)


def test_the_hosted_namespace_never_resolves_as_a_bearer_token(harness, capsys):
    """The refusal at the funnel every outbound credential passes through, so it holds for callers
    that do not exist yet."""
    capsys.readouterr()
    assert asyncio.run(app._resolve_mcp_auth(ORG, f"vault:{_key(harness)}", use=app.USE_ENV, ws="", any_ws=True)) == ""
    assert "refusing to resolve" in capsys.readouterr().out


def test_an_entry_here_that_names_no_record_is_not_offered(api, kit):
    """A url of ours with a third-party auth is not a server we can serve: minting for it would
    hand out a capability to a record this harness does not have."""
    hid = api.post("/v1/harnesses", json={"name": "Bare", "base": "claude-code"}).json()["id"]
    assert _save_config(api, hid, [{"id": "mcp.fake", "name": "media", "url": MCP_URL,
                                    "transport": "http", "auth": "vault:harness-mcp-theirs",
                                    "enabled": True}]).status_code == 200
    v = asyncio.run(app._harness_vertex(hid))
    mcp, *_ = asyncio.run(app._harness_plugins(hid, ORG, hv=v, sid="s"))
    assert mcp == []


def test_one_harness_cannot_read_anothers_canvas(client, api, kit, harness):
    """The binding: `auth` is a client-writable field on an ordinary entry and harness ids are
    public, so a caller can write someone else's ref onto their own entry."""
    thief = api.post("/v1/harnesses", json={"name": "Thief", "base": "claude-code"}).json()["id"]
    stolen = _key(harness)
    assert _save_config(api, thief, [{"id": ENTRY_ID, "name": "media", "url": MCP_URL,
                                      "transport": "http", "auth": f"vault:{stolen}",
                                      "enabled": True}], name="Thief").status_code == 200
    tok = app._mint_hosted_cred(thief, "sess1", stolen)
    assert "no media tools are connected" in _err(_call(client, tok, "describe_canvas")).lower()


def test_the_session_comes_from_the_credential_and_never_from_arguments():
    """Invariant 5: no tool has a `session` property and every schema is closed, so a call naming
    another session is rejected by the schema rather than by a check someone has to remember."""
    for tool in app._MEDIA_MCP_TOOLS:
        schema = tool["inputSchema"]
        assert schema.get("additionalProperties") is False, tool["name"]
        assert "session" not in (schema.get("properties") or {}), tool["name"]
        assert "harness" not in (schema.get("properties") or {}), tool["name"]


def test_a_credential_with_no_session_is_told_so_rather_than_generating(client, harness,
                                                                        provider):
    res = _call(client, _cred(harness, ""), "generate_video",
                {"prompt": "rain on a window", "seconds": 6})
    assert "no workspace" in _err(res)
    assert _calls == [], "a generation was submitted for a session that does not exist"


def test_the_endpoint_refuses_without_a_valid_credential(client, harness):
    assert _rpc(client, None, "tools/list").status_code == 401
    assert _rpc(client, "hrs_not-a-real-token", "tools/list").status_code == 401
    good = _cred(harness, "s1")
    forged = good[:-1] + ("a" if good[-1] != "a" else "b")
    assert _rpc(client, forged, "tools/list").status_code == 401


def test_a_deleted_harness_stops_answering_its_own_credential(client, api, kit):
    hid = _launch(api, kit)["harnessId"]
    tok = _cred(hid, "s1")
    api.delete(f"/v1/harnesses/{hid}")
    assert "cannot make media" in _err(_call(client, tok, "describe_canvas"))


def test_a_disabled_entry_is_not_handed_to_a_turn_and_its_endpoint_refuses(client, api, kit):
    """A token minted before the switch is valid for hours, so the refusal has to be at the
    endpoint too and not only where turns are built."""
    hid = _launch(api, kit)["harnessId"]
    tok = _cred(hid, "s1")
    assert _save_config(api, hid, [{**_entry_of(hid), "enabled": False}]).status_code == 200
    v = asyncio.run(app._harness_vertex(hid))
    mcp, *_ = asyncio.run(app._harness_plugins(hid, ORG, hv=v, sid="s1"))
    assert [m for m in mcp if m["name"] == "media"] == []
    assert "cannot make media" in _err(_call(client, tok, "describe_canvas"))


# ══ the protocol ═════════════════════════════════════════════════════════════════

def test_initialize_echoes_the_protocol_version_and_a_notification_is_a_202(client, harness):
    tok = _cred(harness, "s1")
    res = _rpc(client, tok, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert res["protocolVersion"] == "2025-06-18" and res["capabilities"]["tools"] == {}
    assert res["serverInfo"]["name"] == "media"
    n = client.post("/v1/mcp/media", headers={"authorization": f"Bearer {tok}"},
                    json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert n.status_code == 202


def test_the_tool_list_is_thirteen_tools(client, harness):
    tools = _rpc(client, _cred(harness, "s1"), "tools/list").json()["result"]["tools"]
    assert [t["name"] for t in tools] == [
        "list_capabilities", "generate_video", "generate_image", "generate_speech",
        "generate_music", "check_jobs", "describe_canvas", "place", "move", "arrange",
        "remove", "set_timeline", "export_timeline"]
    assert all(t["inputSchema"]["type"] == "object" for t in tools)


def test_an_unknown_tool_and_an_unknown_method_are_answered_not_crashed(client, harness):
    tok = _cred(harness, "s1")
    assert "No tool named" in _err(_call(client, tok, "make_a_feature_film"))
    assert _rpc(client, tok, "resources/list").json()["error"]["code"] == -32601


# ══ the chain ════════════════════════════════════════════════════════════════════

# ── a named video model (hosted PR 418) ───────────────────────────────────────────

@pytest.mark.parametrize("named", ["kling-v2-6", " KLING-V2-6 "])
def test_video_named_model_bypasses_the_preferred_chain(client, harness, session, provider, named):
    out = _ok(_call(client, _cred(harness, session), "generate_video",
                    {"model": named, "prompt": "rain", "seconds": 6}))
    assert out["model"] == out["requested_model"] == "kling-v2-6"
    assert out["provider"] == "tokenrouter"
    submits = [c["body"] for c in _calls if c["url"].endswith("/video/generations")]
    assert [c["model"] for c in submits] == ["kling-v2-6"]
    assert "requested_model" not in submits[0]
    saved = asyncio.run(app._media_job_get(out["job_id"]))
    assert saved["params"]["requested_model"] == "kling-v2-6" and saved["provider"] == "tokenrouter"


@pytest.mark.parametrize("named", ["unknown-video-model", "wrong-vendor/kling-v2-6", "", "  "])
def test_video_unknown_model_never_buys_an_automatic_substitute(client, harness, session, provider, named):
    said = _err(_call(client, _cred(harness, session), "generate_video",
                      {"model": named, "prompt": "rain", "seconds": 6}))
    assert "not listed for text_to_video" in said and "nothing was charged" in said
    # the capability's own choices are named, and what the caller sent is never echoed back
    assert "The models listed for text_to_video are bytedance/seedance-2.5," in said
    assert "wrong-vendor" not in said and "unknown-video-model" not in said
    assert _calls == []


def test_video_named_submit_failure_is_a_refusal_not_another_model(client, harness, session, provider):
    provider.fail["kling-v2-6"] = (400, {"message": "named model unavailable"})
    said = _err(_call(client, _cred(harness, session), "generate_video",
                      {"model": "kling-v2-6", "prompt": "rain", "seconds": 6}))
    assert "named model unavailable" in said
    assert [c["body"]["model"] for c in _calls] == ["kling-v2-6"]


@pytest.mark.parametrize("model,extra,reason", [
    ("bytedance/seedance-2.5", {}, "needs a provider"),
    ("dreamina-seedance-2-5-hc", {"aspect": "9:16"}, "only renders"),
])
def test_video_named_model_still_requires_a_connected_compatible_route(
        client, harness, session, provider, model, extra, reason):
    said = _err(_call(client, _cred(harness, session), "generate_video",
                      {"model": model, "prompt": "rain", "seconds": 6, **extra}))
    assert model in said and reason in said
    assert _calls == []


def test_video_named_image_route_is_checked_after_the_input_is_resolved(client, harness, session, provider):
    med = asyncio.run(app._media_store(session, "image", PNG_1PX, {}))
    tok = _cred(harness, session)
    said = _err(_call(client, tok, "generate_video",
                      {"model": "bytedance/seedance-2.5", "prompt": "animate", "seconds": 6,
                       "from_image": med["media_id"]}))
    # Seedance now starts from a picture (through Vercel). Not connected here, so it is refused by name
    # before any call, and what automatic selection would use is offered in words, never run.
    assert "bytedance/seedance-2.5 needs a provider nobody has connected." in said
    assert "Leave the model out and kling-v3 makes it." in said
    assert "nothing was charged" in said and _calls == []
    out = _ok(_call(client, tok, "generate_video",
                    {"model": "kling-v2-6", "prompt": "animate", "seconds": 6,
                     "from_image": med["media_id"]}))
    assert out["model"] == "kling-v2-6" and out["capability"] == "image_to_video"
    body = _calls[-1]["body"]
    assert body["model"] == "kling-v2-6" and body["image"] == base64.b64encode(PNG_1PX).decode()


def test_video_named_model_survives_reload_and_a_failed_poll(client, harness, session, provider):
    tok = _cred(harness, session)
    out = _ok(_call(client, tok, "generate_video",
                    {"model": "kling-v2-6", "prompt": "rain", "seconds": 6}))
    jid = out["job_id"]
    tid = next(iter(provider.tasks))
    provider.queue_poll(tid, httpx.Response(200, json={"data": {"status": "FAILURE", "message": "render failed"}}))
    _due(jid)
    failed = _ok(_call(client, tok, "check_jobs", {"job_ids": [jid]}))["jobs"][0]
    assert failed["status"] == "failed"
    assert failed["model"] == failed["requested_model"] == "kling-v2-6"
    assert failed["provider"] == "tokenrouter"
    assert len([c for c in _calls if c["url"].endswith("/video/generations")]) == 1


def test_a_named_models_billed_failure_never_advances_the_chain(client, harness, session, provider):
    """The open-source chain advances ONCE after a billed failure (_media_job_resubmit). A job whose
    request named its model must not: the next model would be the silent substitution the caller
    ruled out. The same failure on an unnamed job still advances, so the name is what stops it."""
    tok = _cred(harness, session)
    named = _ok(_call(client, tok, "generate_video", {"model": "kling-v2-6", "prompt": "rain", "seconds": 6}))
    tid = next(iter(provider.tasks))
    provider.queue_poll(tid, httpx.Response(200, json={"data": {"status": "FAILURE", "message": "render failed"}}))
    _due(named["job_id"])
    row = _ok(_call(client, tok, "check_jobs", {"job_ids": [named["job_id"]]}))["jobs"][0]
    submits = [c["body"]["model"] for c in _calls if c["url"].endswith("/video/generations")]
    assert submits == ["kling-v2-6"] and row["status"] == "failed" and row["model"] == "kling-v2-6"
    assert "kling-v2-6 was the model this request named, so no other model was tried" in row["error"]
    assert row["error"].endswith("— the render failed. TokenRouter may have charged your TokenRouter account for "
                                 "the attempt. Nothing further was bought; ask again if you want another attempt.")
    job = asyncio.run(app._media_job_get(named["job_id"]))
    assert job["model"] == "kling-v2-6" and [a.get("billed") for a in job["attempts"]] == [True]
    # the contrast: the same billed failure on a job that named nothing takes the chain's next model once
    app._media_quarantine.clear()
    _calls.clear()
    auto = _ok(_call(client, tok, "generate_video", {"prompt": "rain", "seconds": 6}))
    first = auto["model"]
    tid2 = [t for t in provider.tasks if t != tid][-1]
    provider.queue_poll(tid2, httpx.Response(200, json={"data": {"status": "FAILURE", "message": "render failed"}}))
    _due(auto["job_id"])
    _ok(_call(client, tok, "check_jobs", {"job_ids": [auto["job_id"]]}))
    models = [c["body"]["model"] for c in _calls if c["url"].endswith("/video/generations")]
    assert len(models) == 2 and models[0] == first and models[1] != first


@needs_ffmpeg
def test_video_named_model_completes_through_the_provider_and_job_store(client, harness, session, provider):
    provider.video_bytes = _mp4(1.0)
    tok = _cred(harness, session)
    out = _ok(_call(client, tok, "generate_video",
                    {"model": "kling-v2-6", "prompt": "rain", "seconds": 6}))
    _due(out["job_id"])
    done = _ok(_call(client, tok, "check_jobs", {"job_ids": [out["job_id"]]}))["jobs"][0]
    assert done["status"] == "succeeded" and done["bytes"] == len(provider.video_bytes)
    assert done["model"] == done["requested_model"] == "kling-v2-6"
    assert done["provider"] == "tokenrouter"
    assert len([c for c in _calls if c["url"].endswith("/video/generations")]) == 1


def test_video_discovery_lists_models_and_parameter_specific_refusals(client, harness, provider):
    caps = {c["name"]: c for c in _ok(_call(client, _cred(harness), "list_capabilities",
                                          {"seconds": 1, "aspect": "9:16"}))["capabilities"]}
    video = caps["image_to_video"]
    assert video["checked_parameters"] == {"seconds": 1, "aspect": "9:16"}
    assert not video["available"]
    models = {m["model"]: m for m in video["models"]}
    assert set(models) == {"kling-v3", "kling-v2-6", "bytedance/seedance-2.5", "minimax/minimax-h3-max", "minimax/minimax-h3",
                           "alibaba/wan-v3.0-video", "klingai/kling-v3.0-i2v", "google/veo-3.1-fast-generate-001",
                           "spacexai/grok-imagine-video-1.5"}
    for name in ("kling-v3", "kling-v2-6"):
        row = models[name]
        assert not row["available"] and "refuses a 1 s render" in row["reason"]
        assert row["provider"] == "tokenrouter" and row["limits"]["accepts_input_image"]
        assert row["verification"]
    i2v = models["bytedance/seedance-2.5"]          # listed, and said why not here (no Vercel connected)
    assert not i2v["available"] and i2v["provider"] == "vercel" and i2v["limits"]["accepts_input_image"]
    assert "needs a provider" in i2v["reason"] and i2v["limits"]["aspects"] == ["16:9", "9:16", "1:1"]
    seedance = next(m for m in caps["text_to_video"]["models"] if m["model"] == "bytedance/seedance-2.5")
    assert not seedance["available"] and "needs a provider" in seedance["reason"]
    assert _calls == []


@pytest.mark.parametrize("blocked", ["disabled", "quarantined"])
def test_video_discovery_and_named_submit_agree_on_policy_and_health(
        client, harness, session, provider, monkeypatch, blocked):
    if blocked == "disabled":
        monkeypatch.setattr(media_plane, "_policy", {"text_to_video": {"disabled": ["kling-v2-6"]}})
    else:
        app._media_quarantine["kling-v2-6"] = time.time() + 900
    tok = _cred(harness, session)
    caps = _ok(_call(client, tok, "list_capabilities"))["capabilities"]
    models = next(c for c in caps if c["name"] == "text_to_video")["models"]
    choice = next(m for m in models if m["model"] == "kling-v2-6")
    assert not choice["available"]
    said = _err(_call(client, tok, "generate_video",
                      {"model": "kling-v2-6", "prompt": "rain", "seconds": 6}))
    assert choice["reason"] in said and _calls == []


@pytest.mark.parametrize("named", ["claude-sonnet-5-5", "openai/gpt-image-1-mini", "gpt-image-1-mini"])
def test_a_video_model_name_reaches_only_video_candidates_never_another_model(
        client, harness, session, provider, named):
    """A video request can name only its capability's own candidates: a chat model, or another
    capability's model, is refused like any unknown name, with nothing bought, nothing substituted
    and the name that was sent never repeated."""
    said = _err(_call(client, _cred(harness, session), "generate_video",
                      {"model": named, "prompt": "rain", "seconds": 6}))
    assert said.startswith("The requested video model is not listed for text_to_video.")
    assert named not in said and "nothing was charged" in said and _calls == []


@pytest.mark.parametrize("how", ["policy", "excluded", "unavailable"])
def test_a_video_model_switched_off_or_stood_down_is_refused_by_name_without_echo(
        client, harness, session, provider, monkeypatch, how):
    """A model the operator switched off (policy) or the catalog stood down (excluded, unavailable) is
    still a listed id, so a request naming it resolves to the id and is refused by the same walk an
    automatic request takes: the walk's own reason, no render bought, no other model tried, and the
    caller's spelling never echoed, only the catalog's id."""
    if how == "policy":
        monkeypatch.setattr(media_plane, "_policy", {"text_to_video": {"disabled": ["kling-v2-6"]}})
        reason = "kling-v2-6 is switched off on this instance"
    else:
        doc = copy.deepcopy(json.loads(Path(media_plane._CATALOG_PATH).read_text()))
        for c in doc["capabilities"]["text_to_video"]["candidates"]:
            if c["model"] == "kling-v2-6":
                c.update({"status": how, "reason": "measured: it renders nothing"})
        monkeypatch.setattr(media_plane, "catalog", lambda: doc)
        reason = ("kling-v2-6 is excluded: measured: it renders nothing" if how == "excluded"
                  else "measured: it renders nothing")
    tok = _cred(harness, session)
    said = _err(_call(client, tok, "generate_video",
                      {"model": " KLING-V2-6 ", "prompt": "rain", "seconds": 6}))
    assert reason in said and "KLING" not in said and _calls == []
    choice = next(m for m in next(c for c in _ok(_call(client, tok, "list_capabilities"))["capabilities"]
                                  if c["name"] == "text_to_video")["models"] if m["model"] == "kling-v2-6")
    assert not choice["available"] and reason in choice["reason"]


def test_named_model_aliases_are_unique_and_qualified_ids_are_exact(monkeypatch):
    monkeypatch.setattr(media_plane, "capability", lambda cap: {"candidates": [
        {"model": "vendor-a/video"}, {"model": "vendor-b/video"}, {"model": "vendor-c/unique"}]})
    assert app._media_named_model("text_to_video", "video") == ""
    assert app._media_named_model("text_to_video", "wrong/unique") == ""
    assert app._media_named_model("text_to_video", "unique") == "vendor-c/unique"
    assert app._media_named_model("text_to_video", " VENDOR-A/VIDEO ") == "vendor-a/video"


def test_an_unlisted_video_model_is_refused_with_the_input_it_takes(monkeypatch):
    caps = {"text_to_video": [{"model": "vendor-a/text-only"}, {"model": "both"}],
            "image_to_video": [{"model": "vendor-b/image-only"}, {"model": "both"}]}
    monkeypatch.setattr(media_plane, "capability", lambda cap: {"candidates": caps.get(cap, [])})
    said = app._media_unlisted_video_model("text_to_video", "image-only")
    assert said.startswith("vendor-b/image-only makes video only from an image here; pass from_image")
    assert "The models listed for text_to_video are vendor-a/text-only, both;" in said
    said = app._media_unlisted_video_model("image_to_video", "VENDOR-A/TEXT-ONLY")
    assert said.startswith("vendor-a/text-only makes video from text only here; it cannot start from an image.")
    said = app._media_unlisted_video_model("image_to_video", "<script>")
    assert said.startswith("The requested video model is not listed for image_to_video.") and "<script>" not in said
    assert said.endswith("Nothing was generated and nothing was charged.")
    caps.clear()
    assert "No model is listed for image_to_video on this deployment." in app._media_unlisted_video_model(
        "image_to_video", "kling-v3")


def test_the_chain_reports_the_model_that_actually_ran(client, harness, session, provider):
    """The owner's preferred model is rank 1 and broken. It is tried, it fails at submit, and the
    model reported is the one that took the job."""
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "unknown model 'eva-video-2.5'"})
    out = _ok(_call(client, _cred(harness, session), "generate_video",
                    {"prompt": "rain on a window at night", "seconds": 6}))
    assert out["model"] == "kling-v3"      # the relay's next priced model
    assert out["capability"] == "text_to_video" and out["status"] == "running"
    assert out["attempts"][0]["model"] == "dreamina-seedance-2-5-hc"
    assert "eva-video-2.5" in out["attempts"][0]["error"]
    assert out["estimated_usd"] == pytest.approx(0.672)   # 6 s x $0.112


def test_a_submit_failure_is_never_quarantined_so_the_broken_model_self_heals(
        client, harness, session, provider):
    """A candidate that fails BEFORE a task id exists costs nothing to retry, which is exactly what
    lets rank 1 sit there permanently and start working the day the relay is fixed."""
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "unknown model 'eva-video-2.5'"})
    tok = _cred(harness, session)
    _ok(_call(client, tok, "generate_video", {"prompt": "a", "seconds": 6}))
    assert "dreamina-seedance-2-5-hc" not in app._media_quarantine

    provider.fail.clear()                     # the relay is fixed
    out = _ok(_call(client, tok, "generate_video", {"prompt": "b", "seconds": 6}))
    assert out["model"] == "dreamina-seedance-2-5-hc", "the preferred model did not self-heal"


def test_a_two_hundred_with_no_media_is_a_failure_and_the_model_is_stood_down(
        client, harness, session, provider):
    """Invariant 7, with gemini-3-pro's exact response. It is excluded from the chain, so the
    assertion is that a candidate behaving that way is treated as failed AND quarantined."""
    empty = (200, {"candidates": [{"content": {"parts": []}, "finishReason": "STOP"}]})
    provider.fail["google/gemini-3.1-flash-lite-image"] = empty
    out = _ok(_call(client, _cred(harness, session), "generate_image", {"prompt": "a frame"}))
    assert out["model"] != "google/gemini-3.1-flash-lite-image"
    assert app._media_quarantine.get("google/gemini-3.1-flash-lite-image", 0) > time.time()
    assert "returned nothing" in out["attempts"][0]["error"]


def test_the_excluded_model_can_never_be_selected(client, harness, session, provider):
    """It is in the file so nobody re-adds it, and it must be unreachable from every chain."""
    for cand in media_plane.capability("text_to_image")["candidates"]:
        if cand["model"] == "google/gemini-3-pro-image-preview":
            assert cand["status"] == "excluded"
    assert media_plane.can_serve({"model": "x", "status": "excluded"}, {})
    for _ in range(3):
        out = _ok(_call(client, _cred(harness, session), "generate_image", {"prompt": "a"}))
        assert out["model"] != "google/gemini-3-pro-image-preview"


def test_image_to_video_never_degrades_to_text_to_video(client, harness, session, provider):
    """Invariant 9. MiniMax and happyhorse IGNORE an input image and bill for a text-only clip, so
    if no image-capable model works this capability has NO substitute and must refuse."""
    img = _ok(_call(client, _cred(harness, session), "generate_image", {"prompt": "a face"}))
    _calls.clear()
    for m in ("dreamina-seedance-2-5-hc", "kling-v3", "kling-v2-6"):
        app._media_quarantine[m] = time.time() + 900
    res = _call(client, _cred(harness, session), "generate_video",
                {"prompt": "the face turns", "seconds": 6, "from_image": img["job_id"]})
    text = _err(res)
    assert "No model is available for image_to_video" in text
    assert "you cannot connect one yourself" in text
    assert [c for c in _calls if "generations" in c["url"]] == [], "it submitted anyway"


def test_an_input_frame_is_sent_to_the_provider_and_never_written_onto_the_job(
        client, harness, session, provider):
    """Continuity is `from_image`, so this path carries a base64 frame on every call. A graph
    property has a size cap and a frame is megabytes, so what is WRITTEN DOWN is the media id and
    the bytes are re-read from our own store if the chain has to advance."""
    tok = _cred(harness, session)
    face = _ok(_call(client, tok, "generate_image", {"prompt": "a face"}))
    out = _ok(_call(client, tok, "generate_image",
                    {"prompt": "the same face, smiling", "from_image": face["media_id"]}))
    assert out["capability"] == "image_to_image"

    sent = _calls[-1]["body"]
    assert "inlineData" in json.dumps(sent), "the frame never reached the provider"

    raw = asyncio.run(app.BACKING.graph.get(out["job_id"], label="MediaJob"))
    stored = json.loads(raw["params_json"])
    assert "image" not in stored and "image_mime" not in stored
    assert stored["from_media"] == face["media_id"]
    assert len(raw["params_json"]) < 2000, "a frame was written onto the vertex"
    # And a job read back off the vertex can still advance, because the frame is re-readable.
    job = asyncio.run(app._media_job_get(out["job_id"]))
    assert job["params"]["from_media"] == face["media_id"]
    assert asyncio.run(app._media_read_image(session, face["media_id"]))[1]


def test_a_missing_input_frame_is_named_rather_than_generated_around(client, harness, session,
                                                                     provider):
    tok = _cred(harness, session)
    assert "No job with the id mjob_nope" in _err(
        _call(client, tok, "generate_video", {"prompt": "a", "seconds": 6,
                                              "from_image": "mjob_nope"}))
    assert "no media with the id med_nope" in _err(
        _call(client, tok, "generate_image", {"prompt": "a", "from_image": "med_nope"})).lower()


def test_the_watermarked_model_is_never_chosen_by_default(client, harness, session, provider):
    """Invariant 13: every other video candidate down, allow_watermark unset → the refusal, not
    a stamped clip nobody asked for."""
    for c in media_plane.capability("text_to_video")["candidates"]:
        if c["model"] != "happyhorse-1.0-t2v":
            app._media_quarantine[c["model"]] = time.time() + 900
    res = _call(client, _cred(harness, session), "generate_video", {"prompt": "a", "seconds": 6})
    assert "watermarks its output" in _err(res)

    out = _ok(_call(client, _cred(harness, session), "generate_video",
                    {"prompt": "a", "seconds": 6, "allow_watermark": True}))
    assert out["model"] == "happyhorse-1.0-t2v"


def test_parameter_fit_is_checked_before_health(client, harness, session, provider):
    """A model that cannot render 8 seconds is not a fallback for one that can — it is a different
    film. MiniMax does 6 and 10 only, so 8 must go past it rather than be rounded onto it."""
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "unknown model"})
    out = _ok(_call(client, _cred(harness, session), "generate_video",
                    {"prompt": "a", "seconds": 8}))
    assert out["model"] == "kling-v3", "8 s was silently rounded onto a 6/10 s model"
    body = next(c["body"] for c in _calls
                if c["url"].endswith("/video/generations") and c["body"].get("model") == "kling-v3")
    assert body["duration"] == 8


def test_a_video_submit_without_a_duration_is_impossible(client, harness, session, provider):
    """Invariant 11: kling's own default is 15.041 s at ~$1.68, six times a 6 s MiniMax clip. The
    schema requires it, and every builder emits it."""
    assert app._MEDIA_MCP_TOOLS[1]["name"] == "generate_video"
    assert app._MEDIA_MCP_TOOLS[1]["inputSchema"]["required"] == ["prompt", "seconds"]
    _ok(_call(client, _cred(harness, session), "generate_video", {"prompt": "a", "seconds": 6}))
    for c in _calls:
        if c["url"].endswith("/video/generations"):
            assert c["body"].get("duration"), f"a clip was submitted with no duration: {c['body']}"


@pytest.mark.parametrize("cap,args,shape", [
    ("text_to_video", {"prompt": "p", "seconds": 6}, "video-generation"),
    ("text_to_image", {"prompt": "p", "size": "1920x1920"}, "image-generation"),
    ("text_to_image", {"prompt": "p"}, "gemini"),
    ("text_to_image", {"prompt": "p"}, "openai"),
    ("text_to_speech", {"prompt": "p", "voice": "alloy"}, "audio-chat"),
])
def test_only_whitelisted_params_are_forwarded(cap, args, shape):
    """Invariant 12, one case per shape. The relay silently ignores unknown params and submits the
    job anyway, so a typo would cost a full-price generation."""
    cand = next(c for c in media_plane.capability(cap)["candidates"]
                if c.get("shape") == shape and c.get("status") != "excluded")
    sub = media_plane.build_submit(cand, TR, {**args, "not_a_real_param": "boom",
                                              "resolution": "4k"})
    assert set(sub.tunables) <= media_plane.declared_params(cand), sub.tunables
    assert "not_a_real_param" not in json.dumps(sub.body)
    assert "4k" not in json.dumps(sub.body)


def test_the_gemini_shape_keeps_the_google_prefix():
    """The bare name answers 503. Measured, and the kind of thing a tidy-up would break."""
    cand = next(c for c in media_plane.capability("text_to_image")["candidates"]
                if c["shape"] == "gemini")
    sub = media_plane.build_submit(cand, TR, {"prompt": "p"})
    assert "google/" in sub.url


def test_the_gemini_shape_posts_to_the_api_root_not_under_v1():
    """`/v1beta` hangs off the ROOT. Measured live 2026-08-15 against a model id that does not
    exist, so the two answers differ by ROUTE and not by model:

        …/v1/v1beta/models/{id}:generateContent -> 404 "Invalid URL"
        …/v1beta/models/{id}:generateContent    -> 503 model_not_found

    This assertion used to read `f"{TR}/v1beta/..."`, which is the bug written down as the
    expectation: every Gemini call 404'd, the chain fell through to a slower per-image model, and
    a picture still came back — so the suite stayed green while the two fastest models in the
    chain were dead in every deployment. Pin the negative too; that is the half that was wrong.
    """
    for cap in ("text_to_image", "image_to_image"):
        for cand in media_plane.capability(cap)["candidates"]:
            if cand.get("shape") != "gemini":
                continue
            for base in (TR, TR.rstrip("/") + "/", "https://api.tokenrouter.com"):
                url = media_plane.build_submit(cand, base, {"prompt": "p"}).url
                assert "/v1/v1beta/" not in url, url
                assert url == (f"https://api.tokenrouter.com/v1beta/models/"
                               f"{cand['model']}:generateContent"), url


def test_arrange_positions_every_element_exactly_once():
    """A shot holding a still AND a clip laid the board out on top of itself.

    Each media element's companions were "everything sharing the shot name", which includes the
    OTHER media in that shot and its caption — so four elements produced eight positions, the
    second pass overwrote the first, and the clip landed under its own caption. The agent noticed
    before any test did: "the arrange returned duplicate positions… arrange lumped all four into
    one shot group and stacked them."
    """
    def media(eid, shot):
        return {"id": eid, "width": 480, "height": 270,
                "customData": {"shot": shot, "media": {"v": 1, "kind": "video",
                                                       "status": "ready"}}}

    def caption(eid, shot):
        return {"id": eid, "type": "text", "width": 480, "height": 24,
                "customData": {"shot": shot}}

    els = [media("A", "Shot 1"), caption("a", "Shot 1"),
           media("B", "Shot 1"), caption("b", "Shot 1"),
           media("C", "Shot 2"), caption("c", "Shot 2")]
    chosen = [e for e in els if media_plane.is_media(e)]
    pos = media_plane.layout_positions(media_plane.storyboard_items(els, chosen), "storyboard")
    ids = [p["element_id"] for p in pos]
    assert sorted(ids) == sorted(e["id"] for e in els), ids
    assert len(ids) == len(set(ids)), f"an element was positioned twice: {ids}"
    # And nothing overlaps anything else.
    boxes = {p["element_id"]: p for p in pos}
    for i, p in enumerate(pos):
        for q in pos[i + 1:]:
            apart = (p["y"] + p["h"] <= q["y"] or q["y"] + q["h"] <= p["y"]
                     or p["x"] + p["w"] <= q["x"] or q["x"] + q["w"] <= p["x"])
            assert apart, f"{p['element_id']} overlaps {q['element_id']}"
    # A caption sits directly under the media it was placed with, not under the other clip's.
    assert boxes["a"]["y"] > boxes["A"]["y"] and boxes["a"]["y"] < boxes["B"]["y"]
    assert boxes["b"]["y"] > boxes["B"]["y"]


def test_every_refusal_ends_with_you_cannot_connect_it_yourself(client, harness, session,
                                                                provider):
    """Invariant 25, over every no-model path there is."""
    for m in [c["model"] for c in media_plane.capability("text_to_video")["candidates"]]:
        app._media_quarantine[m] = time.time() + 900
    for cap in ("text_to_speech", "text_to_music"):
        for m in [c["model"] for c in media_plane.capability(cap)["candidates"]]:
            app._media_quarantine[m] = time.time() + 900
    tok = _cred(harness, session)
    for name, args in (("generate_video", {"prompt": "a", "seconds": 6}),
                       ("generate_speech", {"text": "hello"}),
                       ("generate_music", {"prompt": "a warm score"})):
        assert "you cannot connect" in _err(_call(client, tok, name, args)).lower(), name


def test_music_never_becomes_speech(client, harness, session, provider, monkeypatch):
    """Invariant 10: when no music model can run, generate_music REFUSES and reaches for no speech
    model on the way — and the refusal names the fix rather than leaving the reader nowhere.

    Driven here by standing the music model down, because the capability is available in this
    deployment now. The invariant was never about the model being broken; it is about what happens
    when it is, and a chain that could fall through to `text_to_speech` would be a silent
    substitution of conversation for a score.
    """
    _calls.clear()
    app._media_quarantine["elevenlabs/music-v1"] = time.time() + 900
    text = _err(_call(client, _cred(harness, session), "generate_music",
                      {"prompt": "a warm orchestral score", "seconds": 10}))
    assert "not music" in text, text
    assert "you cannot connect" in text.lower()
    assert _calls == []
    # And speech is genuinely available right now, so this is not passing on an empty deployment.
    assert _ok(_call(client, _cred(harness, session), "generate_speech",
                     {"text": "hello"}))["status"] == "succeeded"


def test_list_capabilities_is_free_and_names_what_is_broken(client, harness, session, provider):
    _calls.clear()
    out = _ok(_call(client, _cred(harness, session), "list_capabilities"))
    by = {c["name"]: c for c in out["capabilities"]}
    assert _calls == [], "list_capabilities issued a provider call"
    assert by["text_to_video"]["available"] is True
    assert by["text_to_video"]["model"] == "dreamina-seedance-2-5-hc"
    # Every limit reported is one that was MEASURED on this model, and nothing else is reported.
    # It ignores the duration it is sent — asked 1 s, returned 6.08 s — so the agent is told that
    # rather than left to believe the number it asked for.
    #
    # `aspects` is in this dict for the same reason and by the same standard: it is arithmetic on
    # the 1280x720 frame two lines above, not a new claim about the model. It takes no `size`
    # parameter, so 16:9 is the only shape it can produce and the only one it can be asked for.
    assert by["text_to_video"]["limits"] == {"duration_ignored": True,
                                             "duration_observed_s": 6.08,
                                             "resolution": "1280x720",
                                             "accepts_input_image": False,
                                             "aspects": ["16:9"]}
    assert by["text_to_music"]["available"] is True
    assert by["text_to_music"]["model"] == "elevenlabs/music-v1"
    assert by["export"]["available"] is media_plane.have_ffmpeg()
    # A cost is present only where it was measured.
    assert "estimated_usd_per_unit" not in by["text_to_video"]
    for m in ("dreamina-seedance-2-5-hc",):
        app._media_quarantine[m] = time.time() + 900
    again = {c["name"]: c for c in _ok(_call(client, _cred(harness, session),
                                             "list_capabilities"))["capabilities"]}
    assert again["text_to_video"]["model"] == "kling-v3"
    assert again["text_to_video"]["estimated_usd_per_unit"] == pytest.approx(0.672), "per second: the listing's 6 s x $0.112"
    assert again["text_to_video"]["limits"]["duration_max_s"] == 15


def test_the_session_budget_stops_generation_rather_than_throttling_it(
        client, harness, session, provider, monkeypatch):
    monkeypatch.setattr(media_plane, "SESSION_BUDGET_USD", 0.10)
    provider.video_bytes = b""
    tok = _cred(harness, session)
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "unknown model"})
    first = _ok(_call(client, tok, "generate_video", {"prompt": "a", "seconds": 6}))
    job = asyncio.run(app._media_job_get(first["job_id"]))
    job["status"] = "succeeded"
    asyncio.run(app._media_job_save(job))
    text = _err(_call(client, tok, "generate_video", {"prompt": "b", "seconds": 6}))
    assert "$0.67" in text and "$0.10" in text and "cannot raise the limit" in text   # kling-v3, 6 s x $0.112


# ══ jobs ═════════════════════════════════════════════════════════════════════════

def test_a_video_job_polls_then_lands_as_our_own_file(client, harness, session, provider):
    provider.video_bytes = _mp4(1.0)
    tok = _cred(harness, session)
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    out = _ok(_call(client, tok, "generate_video", {"prompt": "rain", "seconds": 6}))
    jid = out["job_id"]

    tid = next(t for t in provider.tasks)
    provider.queue_poll(tid, httpx.Response(200, json={"code": "success", "message": "", "data": {
        "id": tid, "task_id": tid, "status": "IN_PROGRESS", "progress": "40%"}}))
    # Poll #1 — still rendering. The job must not be advanced past its own next_poll_at, so drop
    # the gate the way real time would.
    _due(jid)
    running = _ok(_call(client, tok, "check_jobs", {"job_ids": [jid]}))["jobs"][0]
    assert running["status"] == "running" and running["progress"] == "40%"

    _due(jid)
    done = _ok(_call(client, tok, "check_jobs", {"job_ids": [jid]}))["jobs"][0]
    assert done["status"] == "succeeded" and done["kind"] == "video"
    assert done["media_id"].startswith("med_")
    assert done["seconds"] > 0 and done["bytes"] > 0
    assert done["model"] == "kling-v3" and done["usd"] == pytest.approx(0.672)   # 6 s x $0.112


def test_an_empty_poll_is_never_terminal(client, harness, session, provider):
    """Invariant 8. An empty record is the known background-response race; reading it as failure
    is how a finished render gets thrown away."""
    provider.video_bytes = _mp4(1.0)
    tok = _cred(harness, session)
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    jid = _ok(_call(client, tok, "generate_video", {"prompt": "a", "seconds": 6}))["job_id"]
    tid = next(iter(provider.tasks))
    provider.queue_poll(tid, httpx.Response(200, json={}))

    rows = []
    for _ in range(2):
        _due(jid)
        rows.append(_ok(_call(client, tok, "check_jobs", {"job_ids": [jid]}))["jobs"][0])
    assert [r["status"] for r in rows] == ["unknown", "succeeded"], rows
    assert "ask again" in rows[0]["note"]
    # And `unknown` is never what the job IS — only what one answer was.
    assert asyncio.run(app._media_job_get(jid))["status"] == "succeeded"


def test_an_unknown_job_id_is_a_row_and_never_an_omission(client, harness, session, provider):
    """A missing row reads as 'still running', which is the worst possible answer."""
    rows = _ok(_call(client, _cred(harness, session), "check_jobs",
                     {"job_ids": ["mjob_nope", "mjob_also_nope"]}))["jobs"]
    assert [r["job_id"] for r in rows] == ["mjob_nope", "mjob_also_nope"]
    assert all(r["status"] == "failed" and "No job with that id" in r["error"] for r in rows)


def test_a_failed_render_advances_the_chain_exactly_once(client, harness, session, provider):
    """The render was billable, so the chain advances once — not in a loop."""
    provider.video_bytes = _mp4(1.0)
    tok = _cred(harness, session)
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    jid = _ok(_call(client, tok, "generate_video", {"prompt": "a", "seconds": 6}))["job_id"]
    tid = next(iter(provider.tasks))
    provider.queue_poll(tid, httpx.Response(200, json={"code": "success", "data": {
        "id": tid, "task_id": tid, "status": "FAILURE", "message": "the render failed upstream"}}))
    _due(jid)
    row = _ok(_call(client, tok, "check_jobs", {"job_ids": [jid]}))["jobs"][0]
    assert row["status"] == "running", "a billable failure did not advance the chain"
    assert row["model"] == "kling-v2-6"
    assert app._media_quarantine["kling-v3"] > time.time()


def test_one_finished_render_is_downloaded_and_stored_exactly_once(client, harness, session,
                                                                   provider):
    """The sweeper, check_jobs and the app's poll route advance jobs CONCURRENTLY by design.

    Without a per-job lock each of them saw the same SUCCESS, each fetched the same clip and each
    stored it under a fresh media id. Measured live on the VM: one 6 s clip landed three times,
    3,974,388 bytes apiece (byte-identical, md5 2aeae1f1…), two orphaned the instant the third
    won the vertex. The `next_poll_at` gate does not help — every racer reads the same past value.
    """
    provider.video_bytes = _mp4(1.0)
    tok = _cred(harness, session)
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    jid = _ok(_call(client, tok, "generate_video", {"prompt": "a", "seconds": 6}))["job_id"]

    async def race():
        job = await app._media_job_get(jid)
        job["next_poll_at"] = 0
        await app._media_job_save(job)
        fresh = await app._media_job_get(jid)
        # Five callers, all holding the same pre-landing snapshot — the real shape of the race.
        # A budget each, because that is what five racers ARE: five requests. Sharing one here
        # would let the submit ceiling settle the race and the per-job lock would go untested.
        return await asyncio.gather(*[app._media_job_advance(dict(fresh), app._MediaBudget())
                                      for _ in range(5)])

    out = asyncio.run(race())
    assert all(j["status"] == "succeeded" for j in out), [j["status"] for j in out]
    ids = {j["media_id"] for j in out}
    assert len(ids) == 1, f"the same render landed under {len(ids)} media ids: {ids}"

    stored = [c for c in _calls if "cdn.provider.example" in c["url"]]
    assert len(stored) == 1, f"the clip was downloaded {len(stored)} times"
    assert asyncio.run(app._media_job_get(jid))["media_id"] == ids.pop()


def test_a_job_outlives_its_turn(client, harness, session, provider):
    """Invariant 21. The sweeper is not an optimisation: without it a job whose turn ended and
    whose tab is closed never completes, and its provider URL expires."""
    provider.video_bytes = _mp4(1.0)
    tok = _cred(harness, session)
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    jid = _ok(_call(client, tok, "generate_video", {"prompt": "a", "seconds": 6}))["job_id"]
    place = _ok(_call(client, tok, "place", {"items": [{"job_id": jid, "shot": "Shot 1"}]}))
    eid = place["placed"][0]["element_id"]
    rev_before = place["scene_rev"]

    _due(jid)
    assert asyncio.run(app._media_sweep()) >= 1               # no turn, no agent, no tab

    scene = asyncio.run(app._media_scene_read(session))
    el = next(e for e in scene["elements"] if e["id"] == eid)
    assert el["customData"]["media"]["status"] == "ready"
    assert el["customData"]["media"]["mediaId"].startswith("med_")
    assert int(scene["meta"]["rev"]) > rev_before


def test_a_job_that_never_finishes_is_failed_with_a_sentence(client, harness, session, provider,
                                                             monkeypatch):
    monkeypatch.setattr(media_plane, "JOB_MAX_S", 0)
    tok = _cred(harness, session)
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    jid = _ok(_call(client, tok, "generate_video", {"prompt": "a", "seconds": 6}))["job_id"]
    tid = next(iter(provider.tasks))
    provider.queue_poll(tid, httpx.Response(200, json={"code": "success", "data": {
        "id": tid, "task_id": tid, "status": "IN_PROGRESS"}}))
    _due(jid)
    row = _ok(_call(client, tok, "check_jobs", {"job_ids": [jid]}))["jobs"][0]
    assert row["status"] == "failed" and "never finished" in row["error"]


def test_the_provider_url_is_never_persisted(client, harness, session, provider):
    """Invariant 14. Every provider URL is signed or short-lived — happyhorse's lasts a day — so a
    scene holding one is a scene that stops working tomorrow."""
    provider.video_bytes = _mp4(1.0)
    tok = _cred(harness, session)
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    jid = _ok(_call(client, tok, "generate_video", {"prompt": "a", "seconds": 6}))["job_id"]
    _ok(_call(client, tok, "place", {"items": [{"job_id": jid}]}))
    _due(jid)
    asyncio.run(app._media_sweep())

    med = asyncio.run(app._media_job_get(jid))["media_id"]
    scene = json.dumps(asyncio.run(app._media_scene_read(session)))
    vertex = json.dumps(asyncio.run(app._media_job_get(jid)))
    meta = json.dumps(asyncio.run(app._media_meta(session, med)))
    for blob in (scene, vertex, meta):
        assert "cdn.provider.example" not in blob
    assert med in scene, "the scene does not point at our own copy either"


# ══ the synchronous shapes ═══════════════════════════════════════════════════════

def test_an_image_lands_inline_and_says_so(client, harness, session, provider):
    """A synchronous shape renders inside the submit. Reporting it as 'running' would be a lie the
    very next call exposes.

    This test used to end `assert out["size"] == "1024x1024"` and that assertion pinned a lie: the
    model it names has params ["prompt"], is never sent a size, and the 1024x1024 came straight
    back out of the request. What is asserted now is that the size key is absent — see
    test_a_size_the_model_cannot_be_told_is_not_reported_as_though_it_were, which pins the reason.
    """
    out = _ok(_call(client, _cred(harness, session), "generate_image",
                    {"prompt": "a rainy window", "size": "1024x1024"}))
    assert out["status"] == "succeeded" and out["media_id"].startswith("med_")
    assert out["model"] == "google/gemini-3.1-flash-lite-image"
    assert "size" not in out


def test_a_size_below_a_models_floor_skips_it(client, harness, session, provider):
    """seedream-4.5 rejects anything under 3,686,400 px with a 400. Skipping it is cheaper than
    finding out."""
    for c in media_plane.capability("text_to_image")["candidates"]:
        if c["shape"] == "gemini":
            app._media_quarantine[c["model"]] = time.time() + 900
    out = _ok(_call(client, _cred(harness, session), "generate_image",
                    {"prompt": "a", "size": "1024x1024"}))
    assert out["model"] != "bytedance-seed/seedream-4.5"
    big = _ok(_call(client, _cred(harness, session), "generate_image",
                    {"prompt": "a", "size": "1920x1920"}))
    assert big["model"] == "bytedance-seed/seedream-4.5"


def test_speech_reports_what_the_model_actually_said(client, harness, session, provider):
    """These models ANSWER the prompt rather than reading it, and the transcript the provider
    returns is real data — so `verbatim` is measured, not assumed.

    The reader that now outranks them is stood down first, which is the only way to reach them:
    they are the FALLBACK for this capability, and the warning below is the reason they are.
    """
    app._media_quarantine[_el("text_to_speech")["model"]] = time.time() + 900
    out = _ok(_call(client, _cred(harness, session), "generate_speech", {"text": "Say: hello."}))
    assert out["model"] == "openai/gpt-audio-mini"
    assert "answers prompts rather than reading them" in out["warning"]
    assert out["spoken_text"] == "Hello! It's great to talk with you."
    assert out["verbatim"] is False


def test_the_streaming_audio_model_is_driven_the_way_it_demands(client, harness, session,
                                                                provider):
    """gpt-audio answers 400 without stream:true and then delivers audio in deltas that have to be
    concatenated."""
    app._media_quarantine[_el("text_to_speech")["model"]] = time.time() + 900
    app._media_quarantine["openai/gpt-audio-mini"] = time.time() + 900
    out = _ok(_call(client, _cred(harness, session), "generate_speech", {"text": "hello"}))
    assert out["model"] == "openai/gpt-audio" and out["status"] == "succeeded"
    body = next(c["body"] for c in _calls if c["body"].get("model") == "openai/gpt-audio")
    assert body["stream"] is True and body["modalities"] == ["text", "audio"]
    assert out["spoken_text"] == "Hello there."


def test_the_openai_shape_reads_the_image_out_of_a_message_with_no_content(client, harness,
                                                                          session, provider):
    """`message.content` is null on image turns; the picture is in `message.images`."""
    for c in media_plane.capability("text_to_image")["candidates"]:
        if c["shape"] in ("gemini", "image-generation"):
            app._media_quarantine[c["model"]] = time.time() + 900
    out = _ok(_call(client, _cred(harness, session), "generate_image", {"prompt": "a"}))
    assert out["model"] == "microsoft/mai-image-2.5" and out["status"] == "succeeded"
    # And a cost the provider reported INLINE is used, because it was measured.
    assert out["estimated_usd"] == 0.0482


def test_a_body_that_is_not_media_is_a_failure_and_not_a_success(client, harness, session,
                                                                  provider):
    """A relay answering 200 with an HTML error page is the case this catches. Storing it would
    make an element that reads as ready and plays nothing."""
    provider.fail["google/gemini-3.1-flash-lite-image"] = (
        200, {"candidates": [{"content": {"parts": [
            {"inlineData": {"mimeType": "image/png",
                            "data": base64.b64encode(b"<html>gateway timeout</html>").decode()}}]}}]})
    out = _ok(_call(client, _cred(harness, session), "generate_image", {"prompt": "a"}))
    # It answered, and it billed, so the chain advances exactly once — and the reason is recorded
    # rather than an HTML page being stored as a picture.
    assert out["model"] != "google/gemini-3.1-flash-lite-image"
    assert "cannot identify as a image" in json.dumps(out["attempts"])
    assert app._media_quarantine["google/gemini-3.1-flash-lite-image"] > time.time()
    assert media_plane.sniff(b"<html>gateway timeout</html>") == ("", "")


def test_a_billable_render_that_cannot_be_fetched_leaves_a_visible_failure(client, harness,
                                                                          session, provider):
    """It already billed by the time the fetch is attempted, so an untraceable charge is worse
    than a job that says what went wrong. With no candidate left to advance to, the job is failed
    and readable — not absent."""
    only = "openai/gpt-5.4-image-2"
    for c in media_plane.capability("text_to_image")["candidates"]:
        if c["model"] != only:
            app._media_quarantine[c["model"]] = time.time() + 900
    provider.fail[only] = (200, {"data": [{"url": "https://cdn.provider.example/gone.png"}]})
    inner = provider.handle

    def gone(req):
        return (httpx.Response(404, text="expired") if req.url.path.endswith("gone.png")
                else inner(req))

    provider.handle = gone
    out = _ok(_call(client, _cred(harness, session), "generate_image",
                    {"prompt": "a", "size": "1024x1024"}))
    assert out["status"] == "failed" and out["model"] == only
    job = asyncio.run(app._media_job_get(out["job_id"]))
    assert job is not None and job["status"] == "failed"
    assert "could not be fetched" in job["error"]
    assert job["attempts"][-1]["model"] == only


def test_a_poll_that_reports_success_with_no_video_is_a_failure():
    """The same rule the submit side holds, on the poll side: SUCCESS with nothing in it is not a
    success — it is the shape that lets a job sit 'done' with no file."""
    cand = {"shape": "video-generation", "model": "x"}
    status, payload, err, _p = media_plane.read_poll(cand, 200, {"code": "success", "data": {
        "id": "t", "status": "SUCCESS", "result_url": ""}})
    assert status == "failed" and payload is None and "returned no video" in err


def test_the_gemini_reader_walks_past_the_thought_signature_part(client, harness, session,
                                                                 provider):
    """The ~1 MB thoughtSignature part sits beside the picture and is not one."""
    out = _ok(_call(client, _cred(harness, session), "generate_image", {"prompt": "a"}))
    assert out["model"] == "google/gemini-3.1-flash-lite-image"
    meta = asyncio.run(app._media_meta(session, out["media_id"]))
    assert meta["mime"] == "image/png" and meta["bytes"] == len(PNG_1PX)


def test_the_catalog_is_read_from_disk_and_not_compiled_in(tmp_path, monkeypatch):
    """A table in source goes stale the moment a provider fixes a model or breaks one, and nothing
    says so. Same rule as kits and skills."""
    assert Path(media_plane._CATALOG_PATH).name == "media_catalog.json"
    doc = json.loads(Path(media_plane._CATALOG_PATH).read_text())
    # The owner's preference moved to the Vercel gateway on 2026-08-16, deliberately: it is the
    # connection with the credits on it, and its seedance HONOURS a requested duration where the
    # relay's ignores it. The relay's entry is still in the chain, one rank down, because it
    # renders well and a second route is the point of a chain.
    t2v = [c["model"] for c in doc["capabilities"]["text_to_video"]["candidates"]]
    assert t2v[0] == "bytedance/seedance-2.5", "the owner's preferred model is no longer rank 1"
    assert "dreamina-seedance-2-5-hc" in t2v, "the previous rank 1 was deleted rather than demoted"
    swapped = tmp_path / "cat.json"
    swapped.write_text(json.dumps({"providers": {}, "capabilities": {}}))
    monkeypatch.setattr(media_plane, "_CATALOG_PATH", str(swapped))
    media_plane.catalog.cache_clear()
    try:
        assert media_plane.capability_names() == []
    finally:
        monkeypatch.undo()
        media_plane.catalog.cache_clear()


# ══ the catalog is measurement, and corrections are measurement too ══════════════
# Four things were measured AFTER the sweep that wrote this file, and each is a fact the code has
# to keep honouring. They are asserted here rather than trusted to a comment.

def test_nothing_is_skipped_for_being_marked_broken(client, harness, session, provider):
    """The rule that must never be added.

    `dreamina-seedance-2-5-hc` was marked broken for the whole outage and stayed at rank 1,
    because a candidate that fails at SUBMIT costs nothing to retry. That is the only reason it
    started working again the day the relay's mapping was fixed — no code change, nobody watching.
    A tidy-up that skipped everything marked `status: broken` would have made the recovery
    impossible and left the file looking correct.
    """
    broken = [c for c in media_plane.capability("text_to_video")["candidates"]
              if str(c.get("status") or "") == "broken"]
    assert broken, "nothing is marked broken any more — this test is asserting against nothing"
    for cand in broken:
        assert media_plane.can_serve(cand, {"seconds": 6}) == "", cand["model"]
    # and the corrected rank 1 is now selected and really renders
    out = _ok(_call(client, _cred(harness, session), "generate_video",
                    {"prompt": "rain", "seconds": 6}))
    assert out["model"] == "dreamina-seedance-2-5-hc"


def _catalog_with_first(cap_name: str, cand: dict) -> dict:
    """The real catalog with one candidate lifted to rank 1.

    For a test whose subject is a model that is deliberately NOT the default choice. Reordering
    here rather than editing the catalog keeps the test about the model's behaviour instead of
    about which model the owner currently prefers, which is a decision that will move again.
    """
    doc = copy.deepcopy(json.loads(Path(media_plane._CATALOG_PATH).read_text()))
    c = doc["capabilities"][cap_name]["candidates"]
    doc["capabilities"][cap_name]["candidates"] = (
        [x for x in c if x["model"] == cand["model"]] +
        [x for x in c if x["model"] != cand["model"]])
    return doc


def test_the_model_that_ignores_a_duration_says_so_rather_than_being_believed(client, harness,
                                                                              session, provider,
                                                                              monkeypatch):
    """Measured: 1 s was asked for and a 6.08 s clip came back. It is no longer rank 1 — the Vercel
    seedance took that slot and HONOURS a duration — but it is still in the chain, so the rule it
    exists for is still live: nothing downstream may assume the length it was asked for.

    Found BY NAME rather than by rank. Asserting a quirk of one model through whatever happens to
    sit at position 0 is how a re-ranking silently stops testing the quirk.
    """
    cands = media_plane.capability("text_to_video")["candidates"]
    cand = next(c for c in cands if c["model"] == "dreamina-seedance-2-5-hc")
    assert cand["duration_ignored"] is True
    # The model that displaced it must NOT claim the same quirk, or the note below is wrong for it.
    assert not cands[0].get("duration_ignored"), \
        f"{cands[0]['model']} is rank 1 and ignores duration — the honest-note path needs revisiting"
    # Drive the chain to THIS candidate for the end-to-end half, since rank 1 is now another model.
    monkeypatch.setattr(media_plane, "catalog", lambda: _catalog_with_first("text_to_video", cand))
    assert "duration_min_s" not in cand and "durations_s" not in cand, (
        "an ignored duration must not be written down as a limit — that would skip the model")
    out = _ok(_call(client, _cred(harness, session), "generate_video",
                    {"prompt": "rain", "seconds": 1}))
    assert out["model"] == cand["model"], "a 1 s ask must still reach it, not skip it"
    assert "does not honour a requested duration" in out["note"]
    assert "6.08" in out["note"], "the note quotes what was measured, not a guess"
    # And the duration is still SENT: a video submit that carries none lets the model choose.
    body = next(c["body"] for c in _calls if c["url"].endswith("/video/generations"))
    assert body["duration"] == 1


# ══ the aspect ═══════════════════════════════════════════════════════════════════
# `aspect` was declared on generate_video, described as a thing the tool does, and occurred
# EXACTLY ONCE in the whole gateway: in the schema. The generate branch built
# {prompt, seconds, allow_watermark} and the argument fell on the floor — so an agent asked for a
# vertical film, was ACCEPTED, and got whatever the model defaults to. Round 5 made it worse in
# one way: enum validation refuses an INVALID aspect while a VALID one is still ignored, which
# reads to a model as proof the argument works.
#
# Nothing here spends anything. What is asserted is OUR OUTBOUND BODY and OUR REFUSAL — whether a
# model then obeys is the provider's business and is not what was broken.

def test_a_requested_aspect_reaches_the_provider_request_body(client, harness, session, provider):
    """THE BUG, stated as the assertion that would have caught it: ask for 9:16 and read what left
    this process.

    happyhorse is the only text_to_video candidate that lists `size` among the params it honours,
    so it is the only one that can be TOLD a shape — and it watermarks, so this asks for that too.
    1080*1920 is arithmetic on its own measured 1920*1080 frame, in its own W*H format.
    """
    out = _ok(_call(client, _cred(harness, session), "generate_video",
                    {"prompt": "a lift door closing", "seconds": 6, "aspect": "9:16",
                     "allow_watermark": True}))
    assert out["model"] == "happyhorse-1.0-t2v"
    body = next(c["body"] for c in _calls if c["url"].endswith("/video/generations"))
    assert body.get("size") == "1080*1920", (
        f"9:16 was accepted and the submit carried {body.get('size')!r} — the argument is still "
        f"decorative")
    assert out["aspect"] == "9:16", "the tool must report the shape it actually secured"


def test_an_aspect_nobody_in_the_chain_can_honour_is_refused_and_names_why(client, harness,
                                                                          session, provider):
    """Never landscape for a 9:16 request. Without allow_watermark the one model that can be told
    a shape is stood down, and there is no substitute — so this refuses, and the refusal is built
    out of each candidate's own reason rather than one flat sentence."""
    text = _err(_call(client, _cred(harness, session), "generate_video",
                      {"prompt": "a lift door closing", "seconds": 6, "aspect": "9:16"}))
    assert "Nothing was generated" in text
    assert "only renders 16:9" in text, (
        f"the fixed-shape models must say what they DO render: {text}")
    assert "1280x720" in text, "and it names the frame that fact comes from"
    assert "never measured" in text, "kling can be told nothing and nobody measured it — say so"
    assert "watermarks its output" in text
    assert not [c for c in _calls if c["url"].endswith("/video/generations")], (
        "a refusal for a shape nobody can render must not open a socket")


def test_a_model_that_is_already_the_requested_shape_is_asked_for_nothing(client, harness,
                                                                         session, provider):
    """16:9 is what dreamina renders and it takes no size parameter at all. Honouring the request
    is therefore selecting it — inventing a `size` field for a model whose params do not list one
    would be the same silent invention one direction over."""
    out = _ok(_call(client, _cred(harness, session), "generate_video",
                    {"prompt": "rain", "seconds": 6, "aspect": "16:9"}))
    assert out["model"] == "dreamina-seedance-2-5-hc" and out["aspect"] == "16:9"
    body = next(c["body"] for c in _calls if c["url"].endswith("/video/generations"))
    assert "size" not in body, f"a size was invented for a model that declares none: {body}"


def test_animating_a_frame_at_a_shape_nobody_measured_refuses_rather_than_guessing(
        client, harness, session, provider):
    """image_to_video is the capability with NO substitute, and both its candidates take no size
    and have no measured output frame. So a request to animate a still AT a shape cannot be
    honoured by anything, and the only two honest answers are a refusal or a landscape clip
    handed back as though it were vertical. This asserts the refusal, and that nothing was spent
    finding out."""
    img = _ok(_call(client, _cred(harness, session), "generate_image", {"prompt": "a face"}))
    _calls.clear()
    text = _err(_call(client, _cred(harness, session), "generate_video",
                      {"prompt": "the face turns", "seconds": 6, "from_image": img["job_id"],
                       "aspect": "9:16"}))
    assert "No model is available for image_to_video" in text
    assert "kling-v3 cannot be told an aspect and what it returns was never measured" in text
    assert [c for c in _calls if "generations" in c["url"]] == [], "it submitted anyway"


def test_an_aspect_survives_the_chain_advancing(client, harness, session, provider):
    """A walk that falls off its first candidate may not land on one that cannot hold the shape.

    The advance is the path four rounds of this file's bugs lived on, and `resolve` is what makes
    it safe here: the aspect is in the job's params, so the second candidate is filtered by the
    same rule as the first — and when nothing else can hold it, this refuses rather than
    substituting a landscape clip.
    """
    provider.fail["happyhorse-1.0-t2v"] = (400, {"message": "unknown model"})
    text = _err(_call(client, _cred(harness, session), "generate_video",
                      {"prompt": "a lift door closing", "seconds": 6, "aspect": "9:16",
                       "allow_watermark": True}))
    assert "Nothing was generated" in text
    submitted = [c["body"].get("model") for c in _calls if c["url"].endswith("/video/generations")]
    assert submitted == ["happyhorse-1.0-t2v"], (
        f"the walk tried a model that cannot hold 9:16: {submitted}")


@pytest.mark.parametrize("model,aspect,want", [
    # Arithmetic on each model's OWN measured floor, not a table someone typed. 2560x1440 is
    # exactly seedream's 3,686,400 px minimum, and 1:1 lands on the size the file records as
    # verified — which is how the formula is checked against a measurement.
    ("bytedance-seed/seedream-4.5", "16:9", "2560x1440"),
    ("bytedance-seed/seedream-4.5", "9:16", "1440x2560"),
    ("bytedance-seed/seedream-4.5", "1:1", "1920x1920"),
    ("openai/gpt-5.4-image-2", "1:1", "1024x1024"),
    # Neither shape takes a size parameter, and nothing measured says what frame they return.
    ("google/gemini-3.1-flash-lite-image", "16:9", ""),
    ("microsoft/mai-image-2.5", "16:9", ""),
])
def test_the_aspect_is_translated_per_model_out_of_that_models_own_numbers(model, aspect, want):
    cand = next(c for c in media_plane.capability("text_to_image")["candidates"]
                if c["model"] == model)
    assert media_plane.aspect_size(cand, aspect) == want


def test_a_capability_says_which_shapes_it_can_actually_render(client, harness, session, provider):
    """list_capabilities is the free pre-flight, and an agent planning a vertical film must be able
    to learn before it spends that this deployment cannot render one."""
    by = {c["name"]: c for c in _ok(_call(client, _cred(harness, session),
                                          "list_capabilities"))["capabilities"]}
    assert by["text_to_video"]["limits"]["aspects"] == ["16:9"]
    assert "aspects" not in by["text_to_speech"]["limits"], "a line of speech has no shape"


def test_a_size_the_model_cannot_be_told_is_not_reported_as_though_it_were(client, harness,
                                                                          session, provider):
    """THE SIBLING, found by auditing the same question one argument over.

    generate_image echoed `size` back beside `model` on every call — including the rank-1 gemini
    models, whose params list is ["prompt"] and which are never sent a size at all. A number the
    provider never received, printed next to the model that did not receive it, is the same defect
    as an aspect that is accepted and ignored.
    """
    out = _ok(_call(client, _cred(harness, session), "generate_image",
                    {"prompt": "a rainy window", "size": "1024x1024"}))
    assert out["model"] == "google/gemini-3.1-flash-lite-image"
    assert "size" not in out, f"a size nothing was told was reported anyway: {out}"
    assert "cannot be told a frame size" in out.get("note", "")
    body = next(c["body"] for c in _calls if ":generateContent" in c["url"])
    assert "size" not in json.dumps(body)
    # And where it IS told one, it says so — the same key, earned.
    for c in media_plane.capability("text_to_image")["candidates"]:
        if c["shape"] == "gemini":
            app._media_quarantine[c["model"]] = time.time() + 900
    told = _ok(_call(client, _cred(harness, session), "generate_image",
                     {"prompt": "a", "size": "1920x1920"}))
    assert told["model"] == "bytedance-seed/seedream-4.5" and told["size"] == "1920x1920"
    sent = next(c["body"] for c in _calls if c["url"].endswith("/images/generations"))
    assert sent["size"] == told["size"], (
        "the size reported and the size submitted are two readings of one fact and must come "
        "from one place — see media_plane.size_for")


def test_the_model_that_rejects_an_input_image_is_not_in_the_image_chain():
    """They reject an input image url outright. Listing one in image_to_video would spend the
    rank-1 slot of a capability with NO substitute on a model that cannot do it at all.

    Both seedance entries are checked, not just the top one: the Vercel model that now leads
    text_to_video is text-only too, so the rule has two subjects rather than one. Its image-to-video
    entry is a separate one, which takes the picture as a link.
    """
    assert [c["model"] for c in media_plane.capability("image_to_video")["candidates"]] == [
        "kling-v3", "kling-v2-6", "bytedance/seedance-2.5", "minimax/minimax-h3-max", "minimax/minimax-h3",
        "alibaba/wan-v3.0-video", "klingai/kling-v3.0-i2v",
        "google/veo-3.1-fast-generate-001", "spacexai/grok-imagine-video-1.5"]
    t2v = media_plane.capability("text_to_video")["candidates"]
    textonly = [c for c in t2v if c["model"] in ("dreamina-seedance-2-5-hc",
                                                 "bytedance/seedance-2.5")]
    assert len(textonly) == 2, "a seedance entry vanished from the text chain"
    for cand in textonly:
        assert cand["accepts_input_image"] is False
        assert media_plane.can_serve(cand, {"image": "…"}), \
            f"{cand['model']} would have taken an image job"


@pytest.mark.parametrize("cap", ["text_to_video", "image_to_video"])
def test_a_duration_a_model_measurably_refuses_is_not_offered_to_it(cap):
    """Both kling models answer 400 to a 1 s render, and this file used to claim 1 s was their
    floor. The claim is gone; what replaced it is the measurement and nothing wider — the shortest
    duration they DO accept was never measured, and a number nobody measured is worse than none.
    """
    klings = [c for c in media_plane.capability(cap)["candidates"]
              if c["model"] in ("kling-v3", "kling-v2-6")]
    assert len(klings) == 2
    for cand in klings:
        assert "duration_min_s" not in cand, f"{cand['model']} still claims a floor nobody measured"
        assert cand["durations_rejected_s"] == [1]
        assert media_plane.can_serve(cand, {"seconds": 1}) == f"{cand['model']} refuses a 1 s render"
        assert media_plane.can_serve(cand, {"seconds": 6}) == ""


def test_music_is_the_owners_model_first_and_holds_no_credential_to_be_one():
    """The music chain starts with the model the owner chose, and the key that reaches it
    is not in this file. It never was: when this candidate was stood down for a free-tier plan the
    same assertion held, and it is the one that must survive the candidate becoming available."""
    cap = media_plane.capability("text_to_music")
    # TWO candidates now: a deployment's own ElevenLabs first, then ElevenLabs Music through Vercel, so a film has a
    # score without anyone connecting ElevenLabs (test_media_film_fixes).
    assert [(c["model"], c["provider"]) for c in cap["candidates"]] == [("elevenlabs/music-v1", "elevenlabs"),
                                                                         ("elevenlabs/music-v2", "vercel")]
    only = cap["candidates"][0]
    assert not only.get("status"), "the music candidate is stood down again"
    # Nothing that looks like a credential, for EITHER provider's key shape.
    blob = json.dumps(media_plane.catalog()).lower()
    assert "sk_" not in blob and "sk-" not in blob, \
        "a key was written into the catalog; it belongs in the integration document"
    # And with the provider not connected, the refusal is the ordinary one and still names the fix.
    _, skipped = media_plane.resolve("text_to_music", {}, {"tokenrouter"}, {})
    assert "you cannot connect one yourself" in media_plane.refusal("text_to_music", skipped)


# ══ a sixth provider, shaped like none of the five ═══════════════════════════════
# ElevenLabs breaks all three assumptions the five TokenRouter shapes share: it is signed in its
# own header, it answers a submit with RAW AUDIO instead of a document, and its model is a PATH
# SEGMENT. Each of those is a place a special case could have gone; these pin that none of them
# did.

def test_the_two_elevenlabs_shapes_are_two_because_their_whitelists_differ():
    """One shape or two is a real choice, and this is the fact that decides it.

    Music takes a length and no voice; speech takes a voice and no length. A single shape's
    whitelist would have to be the UNION of those, which would forward `voice` to the music
    endpoint and `music_length_ms` to the speech one — the exact defect "never forward an
    unrecognised parameter" exists to stop, reintroduced by tidying two adapters into one.

    What the two DO share — the auth header and the raw-audio answer — is expressed once each and
    outside the shape branch, so two shapes cost nothing in duplication.
    """
    music, speech = _el("text_to_music"), _el("text_to_speech")
    assert music["shape"] != speech["shape"]
    assert media_plane.declared_params(music) == {"prompt", "duration"}
    assert media_plane.declared_params(speech) == {"prompt", "voice"}
    # Asserted on the SHAPE and not only on these two entries, because the shape's list is what a
    # candidate added later WITHOUT its own `params` is held to — and because a whitelist is only
    # a whitelist while it still describes its endpoint. Each of these shapes permits EXACTLY what
    # its builder emits when it is offered everything: a permitted field the endpoint has no slot
    # for is dead permission, and the union of the two is four of them.
    bare = {"model": "x", "provider": "elevenlabs"}
    loose = {"prompt": "p", "seconds": 10, "voice": "George"}
    for cand, extra, want in (
            (music, {}, {"prompt", "duration"}),
            (speech, {"voices": speech["voices"]}, {"prompt", "voice"})):
        shape = cand["shape"]
        sent = media_plane.build_submit({**bare, "shape": shape, **extra}, EL, loose)
        assert set(sent.tunables) == set(media_plane._SHAPE_TUNABLES[shape]) == want, (
            shape, sorted(sent.tunables), sorted(media_plane._SHAPE_TUNABLES[shape]))
    # And nothing crossed over: no voice in a music body, no length in a speech one.
    assert "George" not in json.dumps(media_plane.build_submit(music, EL, loose).body)
    assert "10000" not in json.dumps(media_plane.build_submit(speech, EL, loose).body)
    # The shared halves are shared, not copied.
    assert media_plane.provider_meta("elevenlabs")["auth"]["header"] == "xi-api-key"
    for cand in (music, speech):
        _, payload = media_plane.read_submit(
            cand, 200, media_plane.response_doc("audio/mpeg", MP3_SILENCE))
        assert payload.data == MP3_SILENCE and payload.mime == "audio/mpeg"


def test_the_music_request_is_the_one_that_was_measured():
    """POST /v1/music {prompt, music_length_ms} — measured 2026-08-15, and the length is in
    MILLISECONDS while every other duration in this catalog is in seconds."""
    sub = media_plane.build_submit(_el("text_to_music"), EL,
                                   {"prompt": "a warm score", "seconds": 10,
                                    "voice": "Sarah", "not_a_real_param": "boom"})
    assert sub.url == f"{EL}/music"
    assert sub.body == {"prompt": "a warm score", "music_length_ms": 10000}
    assert set(sub.tunables) <= media_plane.declared_params(_el("text_to_music"))
    assert "Sarah" not in json.dumps(sub.body) and "boom" not in json.dumps(sub.body)


def test_the_voice_is_a_path_segment_and_never_a_body_field():
    """The third broken assumption: the model this shape addresses is chosen by the URL.

    A voice id in the body would be silently ignored and a default voice would be billed for —
    the same class of failure as MiniMax ignoring an input image, one layer up.
    """
    cand = _el("text_to_speech")
    sub = media_plane.build_submit(cand, EL, {"prompt": "Hello there.", "voice": "Sarah"})
    vid = cand["voices"]["Sarah"]
    assert sub.url == f"{EL}/text-to-speech/{vid}"
    assert sub.body == {"text": "Hello there.", "model_id": cand["model"]}
    assert vid not in json.dumps(sub.body)


def test_a_model_that_reads_the_line_is_not_told_to_read_it_aloud():
    """The wrapper is a WORKAROUND for a conversational model doing narration, so it belongs to
    the models that need it and to nothing else.

    Measured: gpt-audio answers "Say: hello." with "Hello! It's great to talk with you." — so it
    is sent an instruction. ElevenLabs reads what it is given, so sending it the same instruction
    would make it SAY "Read this aloud exactly as written" out loud. The tool used to build that
    sentence itself, before any model was chosen, which is why it reached both.
    """
    line = "The tide went out and never came back."
    speech = media_plane.build_submit(_el("text_to_speech"), EL, {"prompt": line})
    assert speech.body["text"] == line, "a real reader was handed the workaround"

    chat = next(c for c in media_plane.capability("text_to_speech")["candidates"]
                if c.get("shape") == "audio-chat")
    said = media_plane.build_submit(chat, TR, {"prompt": line})
    assert said.body["messages"][0]["content"].endswith(line)
    assert said.body["messages"][0]["content"] != line, "the model that answers lost its wrapper"
    assert chat["answers_prompts"] is True


def test_audio_and_an_error_arrive_at_the_same_endpoint_and_are_told_apart_by_content_type():
    """The second broken assumption. ONE endpoint answers either, so the code cannot decide by
    hoping — and the two answers mean opposite things about money.

      audio/mpeg + 200  -> the track, and nothing is stood down
      application/json  -> the provider talking. 4xx is a refusal (free, stays in the chain);
                           a 200 that carried a document billed and delivered nothing.
    """
    cand = _el("text_to_music")
    doc = media_plane.response_doc("audio/mpeg", MP3_SILENCE)
    assert media_plane.read_submit(cand, 200, doc)[1].data == MP3_SILENCE

    err = media_plane.response_doc(
        "application/json", b'{"detail":{"message":"Music API is not available for free users."}}')
    with pytest.raises(media_plane.MediaRefused) as refused:
        media_plane.read_submit(cand, 402, err)
    assert "not available for free users" in str(refused.value)
    # The same document at 200 is the expensive one: it answered, so it billed.
    with pytest.raises(media_plane.MediaEmpty):
        media_plane.read_submit(cand, 200, err)
    # And an empty body labelled as audio is not a track either.
    with pytest.raises(media_plane.MediaEmpty):
        media_plane.read_submit(cand, 200, media_plane.response_doc("audio/mpeg", b""))


def test_no_binary_body_is_ever_handed_to_a_json_parser(monkeypatch):
    """160 KB of mp3 through json.loads is waste on every successful call, and the exception it
    raises is indistinguishable from a relay renaming a field. The classification happens first."""
    seen: list[bytes] = []
    real = json.loads

    def watched(s, *a, **kw):
        seen.append(s if isinstance(s, bytes) else str(s).encode())
        return real(s, *a, **kw)

    monkeypatch.setattr(media_plane.json, "loads", watched)
    doc = media_plane.response_doc("audio/mpeg", MP3_SILENCE)
    assert isinstance(doc, media_plane.Raw)
    assert seen == [], f"a binary body reached a JSON parser: {seen}"
    # A document still parses — this is a classifier, not a blanket refusal to read anything.
    assert media_plane.response_doc("application/json; charset=utf-8", b'{"a":1}') == {"a": 1}
    assert seen, "nothing was parsed at all; the classifier swallowed the JSON path too"


def test_the_content_type_only_chooses_the_parser_and_never_vouches_for_the_bytes():
    """`sniff` deliberately never trusts a provider's label. Routing on it here does not soften
    that: an HTML error page labelled audio/mpeg gets through the reader and is refused by
    `verify`, exactly as it always was."""
    lie = b"<!doctype html><html><body>502 Bad Gateway</body></html>"
    _, payload = media_plane.read_submit(_el("text_to_music"), 200,
                                         media_plane.response_doc("audio/mpeg", lie))
    assert payload.data == lie
    with pytest.raises(media_plane.MediaEmpty):
        media_plane.verify("audio", payload.data)


def test_the_auth_style_is_declared_in_the_catalog_and_not_branched_on_a_provider_name():
    """Invariant: the catalog is where a provider's facts live, and "how it is signed" is one.

    A `if provider == "elevenlabs"` beside the socket would be a second place that has to know
    this provider exists, and the next provider would add a third.
    """
    assert media_plane.auth_headers({"api_key": "K", **media_plane.provider_meta("elevenlabs")}) \
        == {"xi-api-key": "K"}
    assert media_plane.auth_headers({"api_key": "K", **media_plane.provider_meta("tokenrouter")}) \
        == {"authorization": "Bearer K"}
    # A provider entry that says nothing about auth still gets the bearer every relay wants.
    assert media_plane.auth_headers({"api_key": "K"}) == {"authorization": "Bearer K"}

    # And no PROVIDER NAME is compared against anywhere in either module. Read out of the syntax
    # tree rather than grepped for, so the rule survives being explained in a comment that has to
    # spell the thing it forbids — and so it catches every spelling instead of the six somebody
    # thought of.
    names = set((media_plane.catalog().get("providers") or {}))
    assert names, "no providers in the catalog; this would pass on an empty file"
    for mod in (app, media_plane):
        for node in ast.walk(ast.parse(Path(mod.__file__).read_text())):
            if not isinstance(node, ast.Compare):
                continue
            for side in [node.left, *node.comparators]:
                assert not (isinstance(side, ast.Constant) and side.value in names), (
                    f"{Path(mod.__file__).name}:{node.lineno} branches on the provider name "
                    f"{side.value!r}; that fact belongs in the catalog")


def test_each_provider_is_signed_in_its_own_header_and_never_in_the_others(client, harness,
                                                                          session, provider):
    """The one that matters once there are two keys: the wrong key in the right header is a
    credential handed to a third party."""
    _calls.clear()
    tok = _cred(harness, session)
    assert _ok(_call(client, tok, "generate_image", {"prompt": "a"}))["media_id"]
    assert _ok(_call(client, tok, "generate_music", {"prompt": "a warm score", "seconds": 10}))
    tr = [c for c in _calls if c["url"].startswith(TR)]
    el = [c for c in _calls if c["url"].startswith(EL)]
    assert tr and el, f"one of the two providers was never called: {[c['url'] for c in _calls]}"
    for c in tr:
        assert c["auth"] == f"Bearer {PROVIDER_KEY}" and c["xi"] == ""
    for c in el:
        assert c["xi"] == ELEVEN_KEY and c["auth"] == ""
    assert ELEVEN_KEY not in json.dumps(tr) and PROVIDER_KEY not in json.dumps(el)


def test_music_is_made_by_a_music_model_and_never_by_a_speech_one(client, harness, session,
                                                                  provider):
    """Invariant 10, now that the capability is available rather than refused: generate_music
    reaches the music endpoint, and no speech model is touched on the way."""
    _calls.clear()
    out = _ok(_call(client, _cred(harness, session), "generate_music",
                    {"prompt": "a warm orchestral score", "seconds": 10}))
    assert out["model"] == "elevenlabs/music-v1" and out["status"] == "succeeded"
    assert [c["url"] for c in _calls] == [f"{EL}/music"]
    assert media_plane.capability("text_to_music")["instead"], \
        "the substitution warning was deleted with the refusal it used to be attached to"


def test_music_asked_for_with_no_length_is_thirty_seconds_long(client, harness, session, provider):
    """A music model told no length chooses its own (ElevenLabs Music through Vercel made 180 s, priced by the second),
    so generate_music always names one: thirty seconds, a short film's score, unless the caller says."""
    _calls.clear()
    out = _ok(_call(client, _cred(harness, session), "generate_music", {"prompt": "a warm score"}))
    assert out["status"] == "succeeded"
    assert [c["body"] for c in _calls if c["url"] == f"{EL}/music"] == [{"prompt": "a warm score",
                                                                       "music_length_ms": 30000}]


def test_speech_reads_the_line_it_was_given_and_says_so(client, harness, session, provider):
    """The upgrade, end to end: a real reader outranks the two conversational models, the line
    reaches it verbatim, and the tool stops warning about a limitation the model that ran does not
    have."""
    _calls.clear()
    line = "Say: hello."
    out = _ok(_call(client, _cred(harness, session), "generate_speech", {"text": line}))
    assert out["model"] == _el("text_to_speech")["model"]
    assert out["status"] == "succeeded"
    assert "warning" not in out, out.get("warning")
    assert "spoken_text" not in out, "a reader was asked what it said"
    assert out["voice"] == _el("text_to_speech")["default_voice"]
    body = next(c["body"] for c in _calls if "/text-to-speech/" in c["url"])
    assert body["text"] == line


def test_a_voice_a_model_does_not_have_picks_the_model_that_does(client, harness, session,
                                                                 provider):
    """A voice is the caller's, and the chain is filtered by it — so naming `alloy` still reaches
    the model that has one. This is why the tool no longer defaults to `alloy` itself: a default
    written into the tool is a default written for ONE provider, and it skipped the other on every
    call that named no voice."""
    tok = _cred(harness, session)
    assert _ok(_call(client, tok, "generate_speech",
                     {"text": "hello", "voice": "alloy"}))["model"] == "openai/gpt-audio-mini"
    named = _el("text_to_speech")["default_voice"]
    assert _ok(_call(client, tok, "generate_speech",
                     {"text": "hello", "voice": named}))["model"] == _el("text_to_speech")["model"]
    tool = next(t for t in app._MEDIA_MCP_TOOLS if t["name"] == "generate_speech")
    assert "default" not in tool["inputSchema"]["properties"]["voice"], \
        "the tool names one provider's voice as the default for every provider"


def test_the_elevenlabs_key_never_comes_back_out_of_its_own_401(client, harness, session,
                                                                provider):
    """A 401 is the answer guaranteed to quote the key back at you, and this provider's key is a
    different string in a different header — so the scrub has to have been told about it."""
    provider.fail[_el("text_to_speech")["model"]] = (
        401, {"detail": {"message": f"Invalid API key provided: {ELEVEN_KEY}"}})
    provider.fail["elevenlabs/music-v1"] = (
        401, {"detail": {"message": f"Invalid API key provided: {ELEVEN_KEY}"}})
    tok = _cred(harness, session)
    out = _ok(_call(client, tok, "generate_speech", {"text": "hello"}))
    assert out["model"].startswith("openai/gpt-audio"), "the chain did not fall through a 401"
    assert ELEVEN_KEY not in json.dumps(out)
    assert ELEVEN_KEY not in _err(_call(client, tok, "generate_music", {"prompt": "a"}))


def test_a_raw_shape_that_answers_200_with_a_document_is_billed_and_stood_down(client, harness,
                                                                               session, provider):
    """The gemini-3-pro rule, on a shape that has no JSON in it when it works. A 200 carrying a
    document is the provider ANSWERING, which is the only evidence there is that it billed."""
    provider.audio_ctype, provider.audio_bytes = "application/json", b'{"detail":"nope"}'
    tok = _cred(harness, session)
    assert "nothing was charged" not in _err(_call(client, tok, "generate_music",
                                                   {"prompt": "a", "seconds": 10})).lower()
    assert app._media_quarantine.get("elevenlabs/music-v1", 0) > time.time()


def test_the_submit_ceiling_still_holds_when_the_answer_is_binary(client, harness, session,
                                                                  provider, monkeypatch):
    """The auth style and the response mode are new; the ceiling in `_media_call` is not, and
    adding a second of either must not have moved it off the socket."""
    monkeypatch.setattr(app, "_MEDIA_MAX_ADVANCES", 0)
    provider.audio_ctype, provider.audio_bytes = "application/json", b'{"detail":"nope"}'
    _calls.clear()
    _call(client, _cred(harness, session), "generate_speech", {"text": "hello"})
    submits = [c for c in _calls if c["method"] == "POST"]
    assert len(submits) <= 1, f"one generate_speech bought {len(submits)} renders: {submits}"


@pytest.mark.parametrize("base", ["https://api.elevenlabs.io", "https://api.elevenlabs.io/v1"])
def test_both_spellings_of_the_base_url_reach_the_same_endpoint(base):
    """MEASURED, and it cost a round: the connected integration stores this base WITHOUT `/v1`,
    the catalog's default matches it, and both adapters build `/v1/…` on top — so a shape that
    concatenated onto whatever was stored would 404 on one of the two spellings. A 404 from a
    provider reads as "it is down", which is the worst kind of wrong answer to have here.

    Pinned both ways round, because the bug is only visible from the spelling nobody used.
    """
    assert media_plane.build_submit(_el("text_to_music"), base,
                                    {"prompt": "p", "seconds": 10}).url == f"{EL}/music"
    cand = _el("text_to_speech")
    assert media_plane.build_submit(cand, base, {"prompt": "p"}).url \
        == f"{EL}/text-to-speech/{cand['voices'][cand['default_voice']]}"


def test_a_capability_reports_voice_names_and_not_voice_ids(client, harness, session, provider):
    """`list_capabilities` is how an agent learns what to pass to `voice`, so it has to report the
    thing that is passable. An id is a routing detail and a second spelling of the same choice."""
    by = {c["name"]: c for c in _ok(_call(client, _cred(harness, session),
                                          "list_capabilities"))["capabilities"]}
    limits = by["text_to_speech"]["limits"]
    cand = _el("text_to_speech")
    assert limits["voices"] == list(cand["voices"]), limits["voices"]
    assert "answers_prompts" not in limits, "the reader was described as a model that answers"
    assert not any(vid in json.dumps(limits) for vid in cand["voices"].values())
    # And the fallback's own row says the thing an agent most needs before it spends.
    app._media_quarantine[cand["model"]] = time.time() + 900
    again = {c["name"]: c for c in _ok(_call(client, _cred(harness, session),
                                             "list_capabilities"))["capabilities"]}
    assert again["text_to_speech"]["limits"]["answers_prompts"] is True
    assert again["text_to_speech"]["limits"]["voices"] == ["alloy"]


def test_a_model_that_answers_the_prompt_is_never_the_first_choice_for_speech():
    """Declaration order is the preference, and the preference is a MEASURED one — so it is
    asserted against the MEASUREMENT rather than against the entry that happens to be first.

    "The top entry is the ElevenLabs one" would be satisfied by any entry with that name on it,
    including the same conversational model moved up. What actually matters is the property: the
    model this capability reaches for first must be one that READS the line it is given, and the
    ones that answer it are a fallback.
    """
    cands = media_plane.capability("text_to_speech")["candidates"]
    assert not cands[0].get("answers_prompts"), \
        f"{cands[0]['model']} answers prompts and is ranked first for narration"
    assert any(c.get("answers_prompts") for c in cands[1:]), \
        "the conversational models were deleted rather than demoted; they are a real fallback"
    # And the reason they are a fallback and not a substitute is written down where an agent reads
    # it, not only in a comment here.
    assert "answers_prompts" in media_plane.limits_of(cands[-1])


# ══ the canvas ═══════════════════════════════════════════════════════════════════

def test_placing_a_running_job_is_the_intended_path(client, harness, session, provider):
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    tok = _cred(harness, session)
    jid = _ok(_call(client, tok, "generate_video", {"prompt": "rain", "seconds": 6}))["job_id"]
    out = _ok(_call(client, tok, "place",
                    {"items": [{"job_id": jid, "shot": "Shot 1", "caption": "Rain on the window"}]}))
    assert out["placed"][0]["status"] == "running"
    seen = _ok(_call(client, tok, "describe_canvas"))
    kinds = [e["kind"] for e in seen["elements"]]
    assert kinds == ["video", "text"]
    assert seen["elements"][0]["status"] == "running"
    assert seen["shots"] == [{"name": "Shot 1", "element_ids": [e["id"] for e in seen["elements"]]}]
    assert seen["free_space"]["x"] > 0
    # And the job knows its element, so the agent can move it without another read.
    assert _ok(_call(client, tok, "check_jobs", {"job_ids": [jid]}))["jobs"][0]["element_id"]


def test_a_shot_label_given_at_generate_is_the_one_the_canvas_groups_by(client, harness, session,
                                                                       provider):
    """`shot` is declared on all three generate tools and described as "Groups the clip with its
    caption on the canvas". Nothing recorded it: only place and arrange ever read customData.shot,
    so the grouping the description promises happened only if the agent typed the same label again
    by hand — and an agent that believed the description did not.

    Recorded on the JOB, because the job is the only thing that survives between the submit and
    the place call that puts it on the board.
    """
    tok = _cred(harness, session)
    out = _ok(_call(client, tok, "generate_image", {"prompt": "a lift door", "shot": "Shot 3"}))
    assert asyncio.run(app._media_job_get(out["job_id"]))["shot"] == "Shot 3"
    _ok(_call(client, tok, "place",
              {"items": [{"job_id": out["job_id"], "caption": "the doors close"}]}))
    seen = _ok(_call(client, tok, "describe_canvas"))
    assert seen["shots"] == [{"name": "Shot 3",
                              "element_ids": [e["id"] for e in seen["elements"]]}]


def test_a_height_given_for_a_caption_is_the_height_it_gets(client, harness, session, provider):
    """A third sibling of the same shape, found by the same audit: `h` is declared on every place
    item and was read only on the media branch — a text item's height went to the caption default
    however tall the caller said to make it. An unasked-for height still gets that default."""
    tok = _cred(harness, session)
    _ok(_call(client, tok, "place", {"items": [{"text": "a long note", "h": 240},
                                               {"text": "an ordinary caption"}]}))
    els = _ok(_call(client, tok, "describe_canvas"))["elements"]
    assert [e["h"] for e in els] == [240, media_plane.CAPTION_H]


def test_a_shot_named_at_place_still_wins_over_the_one_on_the_job(client, harness, session,
                                                                 provider):
    """The job's label is a default, not an override: an agent that renames a shot while placing
    it means the rename."""
    tok = _cred(harness, session)
    out = _ok(_call(client, tok, "generate_image", {"prompt": "a lift door", "shot": "Shot 3"}))
    _ok(_call(client, tok, "place", {"items": [{"job_id": out["job_id"], "shot": "Shot 9"}]}))
    seen = _ok(_call(client, tok, "describe_canvas"))
    assert [s["name"] for s in seen["shots"]] == ["Shot 9"]


def test_packing_is_driven_by_the_tiles_and_not_by_the_captions(client, harness, session,
                                                                provider):
    """A caption sits under its clip. Counting it as an occupant puts the next clip level with the
    caption instead of level with the clip, and a board drifts down and right one shot at a time."""
    tok = _cred(harness, session)
    ids = [_ok(_call(client, tok, "generate_image", {"prompt": f"f{i}"}))["media_id"]
           for i in range(2)]
    first = _ok(_call(client, tok, "place",
                      {"items": [{"media_id": ids[0], "caption": "under it"}]}))["placed"]
    assert (first[0]["x"], first[0]["y"]) == (40.0, 40.0)
    assert first[1]["y"] > first[0]["y"], "the caption is not under the clip"
    second = _ok(_call(client, tok, "place",
                       {"items": [{"media_id": ids[1]}]}))["placed"][0]
    assert second["y"] == 40.0, "the second tile drifted down past a caption"
    assert second["x"] == first[0]["x"] + first[0]["w"] + 24


def test_the_arrange_flag_on_place_has_two_different_behaviours(client, harness, session,
                                                                provider):
    """A parameter whose two values behave identically is a lie in a schema."""
    tok = _cred(harness, session)
    a = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    b = _ok(_call(client, tok, "generate_image", {"prompt": "b"}))
    packed = _ok(_call(client, tok, "place", {"items": [{"media_id": a["media_id"]}]}))
    assert (packed["placed"][0]["x"], packed["placed"][0]["y"]) == (40.0, 40.0)
    loose = _ok(_call(client, tok, "place", {"items": [{"media_id": b["media_id"]}],
                                             "arrange": "none"}))
    assert (loose["placed"][0]["x"], loose["placed"][0]["y"]) == (0.0, 0.0)


def test_describe_canvas_never_returns_raw_scene_json(client, harness, session, provider):
    tok = _cred(harness, session)
    img = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    _ok(_call(client, tok, "place", {"items": [{"media_id": img["media_id"]}]}))
    out = _ok(_call(client, tok, "describe_canvas"))
    el = out["elements"][0]
    assert set(el) <= {"id", "kind", "x", "y", "w", "h", "label", "status", "seconds", "model",
                       "job_id", "media_id"}
    assert "versionNonce" not in json.dumps(out) and "seed" not in json.dumps(out)


def test_an_item_must_name_exactly_one_thing(client, harness, session, provider):
    tok = _cred(harness, session)
    img = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    both = _err(_call(client, tok, "place",
                      {"items": [{"text": "hi"}, {"media_id": img["media_id"], "text": "also"}]}))
    assert "item 2 named both" in both
    assert "item 1 named neither" in _err(_call(client, tok, "place", {"items": [{"x": 0}]}))


def test_moving_one_element_of_a_shot_moves_the_shot(client, harness, session, provider):
    tok = _cred(harness, session)
    img = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    placed = _ok(_call(client, tok, "place", {"items": [{"media_id": img["media_id"],
                                                         "shot": "Shot 1", "caption": "under it",
                                                         "x": 0, "y": 0}]}))
    clip, cap = placed["placed"][0]["element_id"], placed["placed"][1]["element_id"]
    before = {e["id"]: e for e in _ok(_call(client, tok, "describe_canvas"))["elements"]}
    out = _ok(_call(client, tok, "move", {"moves": [{"element_id": clip, "x": 500, "y": 300}]}))
    assert out["moved"] == [clip] and out["not_found"] == []
    after = {e["id"]: e for e in _ok(_call(client, tok, "describe_canvas"))["elements"]}
    assert after[clip]["x"] == 500
    assert after[cap]["x"] == before[cap]["x"] + 500
    assert after[cap]["y"] == before[cap]["y"] + 300


def test_arrange_packs_a_grid_and_a_storyboard(client, harness, session, provider):
    tok = _cred(harness, session)
    for i in range(3):
        img = _ok(_call(client, tok, "generate_image", {"prompt": f"frame {i}"}))
        _ok(_call(client, tok, "place", {"items": [{"media_id": img["media_id"],
                                                    "shot": f"Shot {i + 1}",
                                                    "caption": f"caption {i}"}]}))
    grid = _ok(_call(client, tok, "arrange", {"layout": "grid", "columns": 2}))
    xs = {p["x"] for p in grid["positions"]}
    assert len(grid["positions"]) == 3 and len(xs) == 2

    story = _ok(_call(client, tok, "arrange", {"layout": "storyboard"}))
    ys = [p["y"] for p in story["positions"]]
    assert ys == sorted(ys) and len(story["positions"]) == 6, "captions are not in the rows"


def test_remove_never_deletes_media(client, harness, session, provider):
    tok = _cred(harness, session)
    img = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    eid = _ok(_call(client, tok, "place",
                    {"items": [{"media_id": img["media_id"]}]}))["placed"][0]["element_id"]
    out = _ok(_call(client, tok, "remove", {"element_ids": [eid, "el_nope"]}))
    assert out["removed"] == [eid] and out["not_found"] == ["el_nope"]
    assert out["media_kept"] is True
    # And it can be placed again, which is the whole reason to say so.
    again = _ok(_call(client, tok, "place", {"items": [{"media_id": img["media_id"]}]}))
    assert again["placed"][0]["element_id"] != eid


def test_a_finished_image_gets_a_new_file_id_equal_to_its_media_id(client, harness, session,
                                                                   provider):
    """Excalidraw's addFiles will not update a fileId that already exists, so a placeholder swapped
    onto the same id stays a placeholder forever."""
    tok = _cred(harness, session)
    img = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    _ok(_call(client, tok, "place", {"items": [{"media_id": img["media_id"]}]}))
    scene = asyncio.run(app._media_scene_read(session))
    el = next(e for e in scene["elements"] if e["type"] == "image")
    assert el["fileId"] == img["media_id"]
    assert scene["files"][img["media_id"]]["id"] == img["media_id"]
    assert scene["files"][img["media_id"]]["dataURL"].endswith(img["media_id"])


def test_the_scene_stays_a_valid_excalidraw_scene(client, harness, session, provider):
    """Invariant 15, as far as Python can assert it: the top-level shape Excalidraw's restore()
    reads, plus our two additions surviving a round trip."""
    tok = _cred(harness, session)
    img = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    _ok(_call(client, tok, "place", {"items": [{"media_id": img["media_id"], "shot": "Shot 1"}]}))
    scene = asyncio.run(app._media_scene_read(session))
    assert scene["type"] == "excalidraw" and scene["version"] == 2
    assert set(scene) >= {"type", "version", "source", "elements", "appState", "files",
                          "timeline", "meta"}
    el = scene["elements"][0]
    for k in ("id", "type", "x", "y", "width", "height", "angle", "strokeColor",
              "backgroundColor", "seed", "version", "versionNonce", "isDeleted", "groupIds"):
        assert k in el, k
    # The Map that becomes {} on a round trip and crashes .forEach is never stored.
    assert "collaborators" not in scene["appState"]
    round_tripped = media_plane.sanitize_scene(json.loads(json.dumps(scene)))
    assert round_tripped["timeline"] == scene["timeline"]
    assert round_tripped["elements"][0]["customData"] == el["customData"]


# ══ the timeline and the export ══════════════════════════════════════════════════

def _two_ready_clips(client, tok, provider, session) -> list[str]:
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    ids = []
    for i, (secs, size) in enumerate(((1.0, "128x72"), (1.0, "72x128"))):
        provider.video_bytes = _mp4(secs, size)
        jid = _ok(_call(client, tok, "generate_video",
                        {"prompt": f"shot {i}", "seconds": 6}))["job_id"]
        eid = _ok(_call(client, tok, "place",
                        {"items": [{"job_id": jid, "shot": f"Shot {i + 1}"}]}
                        ))["placed"][0]["element_id"]
        _due(jid)
        asyncio.run(app._media_sweep())
        ids.append(eid)
    return ids


@needs_ffmpeg
def test_the_timeline_is_explicit_order_and_warns_honestly(client, harness, session, provider):
    tok = _cred(harness, session)
    a, b = _two_ready_clips(client, tok, provider, session)
    out = _ok(_call(client, tok, "set_timeline",
                    {"shots": [{"element_id": b}, {"element_id": a}], "fps": 30,
                     "resolution": "1920x1080"}))
    assert out["ready"] is True and out["timeline"]["shots"] == 2
    assert out["total_seconds"] > 0
    assert any("letterboxed" in w for w in out["warnings"]), out
    scene = asyncio.run(app._media_scene_read(session))
    # ARRAY ORDER IS THE CUT ORDER — never re-derived from where things sit on the canvas.
    assert [s["elementId"] for s in scene["timeline"]["shots"]] == [b, a]


@needs_ffmpeg
def test_a_layer_rides_over_the_cut_without_moving_it(client, harness, session, provider):
    """A second layer, end to end through the agent's own tools.

    Two one-second shots make a two-second film. Putting a layer over the second of them leaves
    it a two-second film — that is the entire point of a layer, as against a third shot — and the
    layer is stored placed at a moment rather than queued in an order.
    """
    tok = _cred(harness, session)
    a, b = _two_ready_clips(client, tok, provider, session)
    out = _ok(_call(client, tok, "set_timeline", {
        "shots": [{"element_id": a}, {"element_id": b}],
        "overlays": [{"element_id": a, "start_s": 1.0, "scale": 0.4, "position": "br"}],
        "resolution": "1920x1080", "fps": 24}))
    assert out["total_seconds"] == 2.0, out   # the layer did not lengthen the film
    assert out["timeline"]["layers"] == 1, out
    scene = asyncio.run(app._media_scene_read(session))
    stored = scene["timeline"]["overlays"]
    assert stored == [{"elementId": a, "layer": 1, "startS": 1.0, "inS": 0.0, "outS": 1.0,
                       "position": "br", "scale": 0.4}], stored

    job = _ok(_call(client, tok, "export_timeline", {}))
    for _ in range(120):
        rec = asyncio.run(app._media_job_get(job["job_id"]))
        if rec["status"] != "running":
            break
        time.sleep(0.5)
    assert rec["status"] == "succeeded", rec.get("error")
    assert abs(rec["seconds"] - 2.0) < 0.5, rec


@needs_ffmpeg
def test_naming_a_clip_as_the_input_takes_the_frame_it_ENDED_on():
    """How one shot continues into the next.

    A still that seeded a shot is where the shot BEGAN; five seconds of movement later the world
    has moved on, so seeding the next shot from it produces a visible jump backwards. The frame
    to carry forward is the one the clip ended on. This clip goes green-to-red, and what comes
    back is red.
    """
    with tempfile.TemporaryDirectory() as d:
        clip = os.path.join(d, "c.mp4")
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi",
                        "-i", "color=c=green:s=128x72:d=1", "-f", "lavfi",
                        "-i", "color=c=red:s=128x72:d=1",
                        "-filter_complex", "[0][1]concat=n=2:v=1[v]", "-map", "[v]",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", clip],
                       capture_output=True, check=True)
        last = media_plane.grab_frame(clip)
        first = media_plane.grab_frame(clip, 0.0)
        def middle(jpg: bytes) -> tuple[int, int, int]:
            f = os.path.join(d, "f.jpg")
            Path(f).write_bytes(jpg)
            raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", f, "-vf",
                                  "crop=8:8:60:32", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                 capture_output=True, check=True).stdout
            return tuple(raw[:3])
        ends, begins = middle(last), middle(first)
    assert ends[0] > ends[1], f"the closing frame was not the red one: {ends}"
    assert begins[1] > begins[0], f"the opening frame was not the green one: {begins}"


def test_a_sound_that_is_no_longer_on_the_canvas_stops_the_export(client, harness, session,
                                                                   provider):
    """A film delivered without the music somebody asked for is not the film.

    Audio was the one track written into the timeline without being checked. An id that had gone
    stale — which happens the moment a clip is placed again — stayed in the document, was dropped
    without a word at export, and the silent film reported success. Found by running a real brief
    end to end: the agent noticed its own audio ids had changed. The code never would have.
    """
    tok = _cred(harness, session)
    a, _b = _two_ready_clips(client, tok, provider, session)
    _ok(_call(client, tok, "set_timeline", {"shots": [{"element_id": a}]}))
    # Reach past the tool and put a sound in the document naming something that is not there —
    # exactly the state a re-placed clip leaves behind.
    scene = asyncio.run(app._media_scene_read(session))
    scene["timeline"]["audio"] = [{"elementId": "el_gone", "startS": 0.0, "gainDb": 0.0}]
    asyncio.run(app._media_scene_write(session, scene))

    err = _call(client, tok, "export_timeline", {})
    assert err.get("isError"), err
    assert "Sound 1 is no longer on the canvas" in json.dumps(err), err


def test_set_timeline_refuses_a_cut_that_names_something_that_is_not_there(client, harness,
                                                                          session, provider):
    """A warning the caller is free to ignore is not a guard when the result is silence.

    This began as a warning: the bad entry was skipped, the rest was written, and the tool
    reported success. A real run lost its entire music bed that way — the ids had gone stale
    while the clips were placed again, every sound was dropped, and the film exported without a
    note of music in it. Nothing failed, so nothing was fixed. Naming something that is not on
    the canvas is now a refusal that changes nothing at all.
    """
    tok = _cred(harness, session)
    a, _b = _two_ready_clips(client, tok, provider, session)
    _ok(_call(client, tok, "set_timeline", {"shots": [{"element_id": a}]}))

    err = _call(client, tok, "set_timeline", {
        "shots": [{"element_id": a}], "audio": [{"element_id": "el_nope"}]})
    assert err.get("isError"), err
    assert "not on the canvas" in json.dumps(err), err
    # A sound that is really a video is the other half of the same mistake.
    err2 = _call(client, tok, "set_timeline", {
        "shots": [{"element_id": a}], "audio": [{"element_id": a}]})
    assert err2.get("isError") and "rather than a sound" in json.dumps(err2), err2

    # And the cut that was already there is untouched — a refusal does not half-replace it.
    scene = asyncio.run(app._media_scene_read(session))
    assert [s["elementId"] for s in scene["timeline"]["shots"]] == [a], scene["timeline"]
    assert scene["timeline"]["audio"] == [], scene["timeline"]



def test_a_layer_that_has_not_landed_refuses_the_export_like_a_shot(client, harness, session,
                                                                    provider):
    """Half a film is not a film. A layer still rendering stops the export saying so, rather
    than delivering the cut with the layer silently missing from it."""
    tok = _cred(harness, session)
    a, _b = _two_ready_clips(client, tok, provider, session)
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    pending = _ok(_call(client, tok, "generate_video", {"prompt": "later", "seconds": 6}))
    eid = _ok(_call(client, tok, "place",
                    {"items": [{"job_id": pending["job_id"]}]}))["placed"][0]["element_id"]
    _ok(_call(client, tok, "set_timeline", {
        "shots": [{"element_id": a}],
        "overlays": [{"element_id": eid, "start_s": 0.0}]}))
    err = _call(client, tok, "export_timeline", {})
    assert err.get("isError"), err
    assert "Layer 1 is still rendering" in json.dumps(err), err


@needs_ffmpeg
def test_a_sound_whose_bytes_are_gone_refuses_the_export_like_a_shot(client, harness, session,
                                                                     provider):
    """The export run read bytes for three kinds of track and refused for two of them.

    `0821eab` is titled "a sound was the one track nobody checked, and a silent film reported
    success" and closed the STALE-ID route to that outcome in set_timeline and in the export's
    planner. The UNREADABLE-BYTES route stayed open: in `_media_export_run` the shot loop and
    the layer loop raise ExportRefused when the blob comes back empty, and the audio loop
    `continue`d — so the film was assembled with no sound in it and landed `succeeded`.

    Note what this does NOT duplicate: `test_an_unreadable_sound_is_refused_exactly_like_an_
    unreadable_shot` is a `media_plane.verify` DURATION check on freshly generated bytes. It
    never reaches `_media_export_run`, which is the function under test here.
    """
    tok = _cred(harness, session)
    a, _b = _two_ready_clips(client, tok, provider, session)
    sp = _ok(_call(client, tok, "generate_speech", {"text": "hello"}))
    eid = _ok(_call(client, tok, "place",
                    {"items": [{"job_id": sp["job_id"]}]}))["placed"][0]["element_id"]
    _ok(_call(client, tok, "set_timeline", {"shots": [{"element_id": a}],
                                            "audio": [{"element_id": eid}]}))

    # FIRST, the film everybody expects: one shot, one sound, both readable. Without this the
    # refusal below would be satisfied by an export that refuses every timeline with sound in it.
    good = _ok(_call(client, tok, "export_timeline", {}))
    assert _await_media_job(good["job_id"])["status"] == "succeeded", "a readable film failed"

    # Now take the sound's BYTES away and leave everything else exactly as it was. The element is
    # still on the canvas and still ready, so nothing the planner checks has changed.
    med = str(sp["media_id"])
    meta = asyncio.run(app._media_meta(session, med)) or {}
    assert asyncio.run(app._blob_delete(app._media_blob(session, med,
                                                        str(meta.get("ext") or "mp3")))), meta
    assert not asyncio.run(app._blob_get(app._media_blob(session, med,
                                                         str(meta.get("ext") or "mp3")),
                                         kb=app.BLOB_KB)), "the sound is still readable"

    out = _ok(_call(client, tok, "export_timeline", {}))
    job = _await_media_job(out["job_id"])
    assert job["status"] == "failed", job
    assert "Sound 1 is no longer readable" in str(job.get("error")), job.get("error")
    assert not job.get("media_id"), "a silent film was still delivered"


def _await_media_job(job_id: str, tries: int = 120) -> dict:
    """An export runs as a task; `running` is not an answer, so wait for the one it lands on."""
    for _ in range(tries):
        job = asyncio.run(app._media_job_get(job_id))
        if job["status"] != "running":
            return job
        time.sleep(0.5)
    raise AssertionError(f"export {job_id} never settled")


@needs_ffmpeg
def test_export_letterboxes_and_validates_its_own_duration(client, harness, session, provider):
    """Invariants 22 and 23. One 9:16 shot in position 1 must not distort the film, and an
    assembled duration nobody checks is one nobody notices is wrong."""
    tok = _cred(harness, session)
    a, b = _two_ready_clips(client, tok, provider, session)
    _ok(_call(client, tok, "set_timeline", {"shots": [{"element_id": a}, {"element_id": b}],
                                            "resolution": "1920x1080", "fps": 24}))
    out = _ok(_call(client, tok, "export_timeline", {}))
    assert out["shots"] == 2 and out["status"] == "running"
    assert "eta" not in json.dumps(out).lower()

    for _ in range(120):
        job = asyncio.run(app._media_job_get(out["job_id"]))
        if job["status"] != "running":
            break
        time.sleep(0.5)
    assert job["status"] == "succeeded", job.get("error")
    assert job["width"] == 1920 and job["height"] == 1080
    assert abs(job["seconds"] - 2.0) < 0.5

    # LETTERBOXED, NOT STRETCHED — read off the actual pixels. Shot 2 is 72x128 (portrait); in a
    # 1920x1080 frame its picture is a centred column with black either side. A film that resized
    # every clip to the first one's shape would paint the whole row blue.
    film = asyncio.run(app._blob_get(app._media_blob(session, job["media_id"], "mp4"),
                                     kb=app.BLOB_KB))
    frame = _frame_at(film, 1.5)
    def px(x, y):
        i = (y * 1920 + x) * 3
        return frame[i], frame[i + 1], frame[i + 2]
    assert max(px(10, 540)) < 40, "the padding is not black — the shot was stretched"
    assert px(960, 540)[2] > 120, "the middle of the frame is not the shot"
    # And shot 1 is 16:9, so it fills the frame edge to edge with no bars.
    first = _frame_at(film, 0.5)
    assert first[(540 * 1920 + 10) * 3 + 2] > 120, "a 16:9 shot was letterboxed anyway"


def _frame_at(mp4: bytes, t: float) -> bytes:
    """One decoded RGB frame of a film, so 'letterboxed, never stretched' is read off pixels
    rather than off a duration nobody looked at."""
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "film.mp4")
        Path(src).write_bytes(mp4)
        out = subprocess.run(["ffmpeg", "-nostdin", "-ss", str(t), "-i", src, "-frames:v", "1",
                              "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                             capture_output=True, check=True)
        return out.stdout


@needs_ffmpeg
def test_export_fails_when_the_assembled_length_is_not_the_planned_length(monkeypatch):
    """Invariant 23, at the guard itself. An assembled duration nobody checks is an assembled
    duration nobody notices is wrong — which is exactly how a two-second-short film ships."""
    real = media_plane.probe_file
    with tempfile.TemporaryDirectory() as d:
        clip = os.path.join(d, "a.mp4")
        Path(clip).write_bytes(_mp4(2.0))
        out = os.path.join(d, "out.mp4")

        def short(path):
            got = real(path)
            return {**got, "seconds": 0.2} if path == out else got

        monkeypatch.setattr(media_plane, "probe_file", short)
        with pytest.raises(media_plane.ExportRefused) as e:
            media_plane.assemble([{"path": clip, "in_s": 0.0, "out_s": 2.0}], [], fps=24,
                                 resolution="1920x1080", out_path=out)
    msg = str(e.value)
    assert "0.20s" in msg and "2.00s" in msg, msg
    assert "Nothing was delivered" in msg


def _still(ext: str, size: str = "128x72") -> bytes:
    """One real picture. The ENCODING is the point: ffprobe reports no duration for a png and
    0.04s — one frame at 25fps — for a jpeg, and the exporter used to believe it."""
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, f"s.{ext}")
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi",
                        "-i", f"color=c=red:s={size}:d=1", "-frames:v", "1", out],
                       capture_output=True, check=True)
        return Path(out).read_bytes()


@needs_ffmpeg
@pytest.mark.parametrize("ext,probed", [("png", 0.0), ("jpg", 0.04)])
def test_a_still_is_held_for_its_full_window_whatever_the_file_says_it_is(monkeypatch, ext,
                                                                          probed):
    """A 3-second still is 3 seconds of film.

    `probed` is not invented: the deployment's ffprobe read the png as having no duration and the
    jpeg as 0.04s — one frame at 25fps — so the exporter held one for three seconds and clamped
    the other to a single frame. A 13-second timeline came out as a 10-second film and no guard
    objected, because the plan had asked the same wrong question. Which build of ffmpeg is
    installed must not be able to change the length of a customer's film.
    """
    real = media_plane.probe_file
    with tempfile.TemporaryDirectory() as d:
        pic = os.path.join(d, f"s.{ext}")
        Path(pic).write_bytes(_still(ext))
        out = os.path.join(d, "out.mp4")
        monkeypatch.setattr(media_plane, "probe_file",
                            lambda p: {**real(p), "seconds": probed} if p == pic else real(p))
        got = media_plane.assemble(
            [{"path": pic, "in_s": 0.0, "out_s": 3.0, "still": True}], [],
            fps=24, resolution="320x180", out_path=out)
    assert abs(float(got["seconds"]) - 3.0) < 0.25, got


def _pixel_at(path: str, t: float, x: int, y: int) -> tuple[int, int, int]:
    """What colour the film actually shows at a moment. Reading the picture is the only way to
    know a layer was composited — ffmpeg exits 0 for a filter chain that drew nothing.

    Straight to rawvideo: an 8x8 crop rather than 1x1, because the png encoder rejects a
    one-pixel image outright and the test would fail for a reason that has nothing to do with
    the film.
    """
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(t), "-i", path,
                          "-frames:v", "1", "-vf", f"crop=8:8:{x - 4}:{y - 4}",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    assert raw, f"no frame at {t}s of {path}"
    return tuple(raw[:3])


@needs_ffmpeg
def test_an_overlay_is_on_screen_only_while_the_cut_says_it_is():
    """A second layer, read out of the finished film.

    The spine is blue for six seconds. A red clip is laid over the middle two. Before and after
    those two seconds the frame is blue; during them it is red — and the film is still six
    seconds long, because a layer above cannot lengthen what it is layered over.
    """
    with tempfile.TemporaryDirectory() as d:
        base = os.path.join(d, "base.mp4")
        Path(base).write_bytes(_mp4(6.0))
        top = os.path.join(d, "top.mp4")
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi",
                        "-i", "color=c=red:s=128x72:d=2", "-c:v", "libx264", "-pix_fmt",
                        "yuv420p", "-t", "2", top], capture_output=True, check=True)
        out = os.path.join(d, "out.mp4")
        got = media_plane.assemble(
            [{"path": base, "in_s": 0.0, "out_s": 6.0, "still": False}], [],
            overlays=[{"path": top, "start_s": 2.0, "in_s": 0.0, "out_s": 2.0, "layer": 1}],
            fps=24, resolution="320x180", out_path=out)
        assert abs(float(got["seconds"]) - 6.0) < 0.3, got
        mid = (160, 90)
        before, during, after = (_pixel_at(out, 1.0, *mid), _pixel_at(out, 3.0, *mid),
                                 _pixel_at(out, 5.0, *mid))
    assert before[2] > before[0] and after[2] > after[0], (before, after)   # blue spine
    assert during[0] > during[2], during                                    # red layer on top


@needs_ffmpeg
def test_an_overlay_hanging_off_the_end_is_trimmed_not_refused():
    """The film is as long as its spine. An overlay that starts one second before the end and
    runs for four does not produce a nine-second film with three seconds of nothing under it."""
    with tempfile.TemporaryDirectory() as d:
        base, top = os.path.join(d, "b.mp4"), os.path.join(d, "t.mp4")
        Path(base).write_bytes(_mp4(3.0))
        Path(top).write_bytes(_mp4(4.0))
        out = os.path.join(d, "out.mp4")
        got = media_plane.assemble(
            [{"path": base, "in_s": 0.0, "out_s": 3.0, "still": False}], [],
            overlays=[{"path": top, "start_s": 2.0, "in_s": 0.0, "out_s": 4.0, "layer": 1}],
            fps=24, resolution="320x180", out_path=out)
    assert abs(float(got["seconds"]) - 3.0) < 0.3, got


@needs_ffmpeg
def test_layers_composite_in_the_order_the_timeline_stacks_them():
    """What the timeline draws on top is what ends up on top — layer 2 covers layer 1."""
    with tempfile.TemporaryDirectory() as d:
        base = os.path.join(d, "b.mp4")
        Path(base).write_bytes(_mp4(3.0))
        made = {}
        for name, colour in (("one", "red"), ("two", "green")):
            p = os.path.join(d, f"{name}.mp4")
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi",
                            "-i", f"color=c={colour}:s=128x72:d=2", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", "-t", "2", p], capture_output=True, check=True)
            made[name] = p
        out = os.path.join(d, "out.mp4")
        media_plane.assemble(
            [{"path": base, "in_s": 0.0, "out_s": 3.0, "still": False}], [],
            # Written in the reverse of the order they stack, so passing the list through
            # unsorted would put red on top and fail.
            overlays=[{"path": made["two"], "start_s": 0.0, "in_s": 0, "out_s": 2.0, "layer": 2},
                      {"path": made["one"], "start_s": 0.0, "in_s": 0, "out_s": 2.0, "layer": 1}],
            fps=24, resolution="320x180", out_path=out)
        px = _pixel_at(out, 1.0, 160, 90)
    assert px[1] > px[0], px      # green (layer 2) won


def test_shot_window_answers_for_a_still_the_same_way_however_the_shot_was_written():
    """The three writers that fed the export each had their own idea of a still's length: one
    wrote outS 0, one left it out, one measured the file. All three mean 'hold it'."""
    img = {"kind": "image", "status": "ready", "mediaId": "m1"}
    for shot in ({"inS": None, "outS": None}, {"inS": 0, "outS": 0}, {}):
        a, b, still = media_plane.shot_window(shot, img)
        assert (a, b, still) == (0.0, media_plane.STILL_HOLD_S, True), shot
    # An explicit hold is obeyed, and a video is still bounded by what it was measured to be.
    assert media_plane.shot_window({"inS": 1, "outS": 5}, img) == (1.0, 5.0, True)
    vid = {"kind": "video", "status": "ready", "seconds": 6.0}
    assert media_plane.shot_window({"inS": 0, "outS": 99}, vid) == (0.0, 6.0, False)
    assert media_plane.shot_window({"inS": 2, "outS": None}, vid) == (2.0, 6.0, False)


def test_the_planned_total_counts_a_still_that_nothing_gave_a_length():
    """timeline_total is the number the app shows and the number the export promises. It read 0
    for an unbounded still while the timeline drew 3 seconds of it."""
    scene = {"elements": [{"id": "e1", "customData": {"media": {"kind": "image", "status":
                                                                "ready", "mediaId": "m1"}}},
                          {"id": "e2", "customData": {"media": {"kind": "video", "status":
                                                                "ready", "mediaId": "m2",
                                                                "seconds": 6.0}}}],
             "timeline": {"shots": [{"elementId": "e1"},
                                    {"elementId": "e2", "inS": 0, "outS": 2.0}]}}
    assert media_plane.timeline_total(scene) == media_plane.STILL_HOLD_S + 2.0


@needs_ffmpeg
def test_export_refuses_while_a_shot_is_still_rendering(client, harness, session, provider):
    tok = _cred(harness, session)
    a, _b = _two_ready_clips(client, tok, provider, session)
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    pending = _ok(_call(client, tok, "generate_video", {"prompt": "c", "seconds": 6}))["job_id"]
    eid = _ok(_call(client, tok, "place",
                    {"items": [{"job_id": pending}]}))["placed"][0]["element_id"]
    tl = _ok(_call(client, tok, "set_timeline",
                   {"shots": [{"element_id": a}, {"element_id": eid}]}))
    assert tl["ready"] is False
    assert any("still rendering" in w for w in tl["warnings"])
    assert "still rendering" in _err(_call(client, tok, "export_timeline", {}))


def test_export_refuses_honestly_without_ffmpeg(client, harness, session, provider, monkeypatch):
    """Invariant 24. No silent degradation and no partial file."""
    monkeypatch.setattr(media_plane, "have_ffmpeg", lambda: False)
    tok = _cred(harness, session)
    text = _err(_call(client, tok, "export_timeline", {}))
    assert "ffmpeg is not installed" in text and "still here to download" in text
    caps = {c["name"]: c for c in _ok(_call(client, tok, "list_capabilities"))["capabilities"]}
    assert caps["export"]["available"] is False
    assert "ffmpeg is not installed" in caps["export"]["reason"]


def test_export_with_an_empty_timeline_refuses(client, harness, session, provider):
    assert "nothing in the timeline" in _err(
        _call(client, _cred(harness, session), "export_timeline", {})).lower()


# ══ the app's data plane ═════════════════════════════════════════════════════════

def test_the_app_reads_the_scene_and_the_server_describes_itself(api, harness, session, client,
                                                                 provider):
    tok = _cred(harness, session)
    img = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    _ok(_call(client, tok, "place", {"items": [{"media_id": img["media_id"]}]}))

    got = api.get(f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}/scene").json()
    assert got["rev"] >= 1 and got["scene"]["type"] == "excalidraw"

    desc = api.get(f"/v1/harnesses/{harness}/servers/{ENTRY_ID}").json()
    assert desc["id"] == ENTRY_ID and desc["name"] == "media"
    by = {c["name"]: c for c in desc["capabilities"]}
    assert by["text_to_video"]["available"] is True
    assert by["text_to_music"]["available"] is True
    assert desc["export"]["available"] is media_plane.have_ffmpeg()
    assert "connection" not in desc


def test_the_app_cannot_add_or_delete_a_media_element(api, harness, session, client, provider):
    """Invariant 17: a browser bug must not be able to orphan a rendered clip or resurrect a
    deleted one."""
    tok = _cred(harness, session)
    img = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    _ok(_call(client, tok, "place", {"items": [{"media_id": img["media_id"], "caption": "hi"}]}))
    base = f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}/scene"
    got = api.get(base).json()
    scene = got["scene"]

    stripped = {**scene, "elements": [e for e in scene["elements"]
                                      if not media_plane.is_media(e)]}
    r = api.put(base, json={"scene": stripped}, headers={"if-match": str(got["rev"])})
    assert r.status_code == 422 and r.json()["error"]["code"] == "media_elements_are_the_agents"
    assert api.get(base).json()["rev"] == got["rev"], "the store moved on a refused write"

    # Moving what the person drew, and what they may move, is fine.
    moved = {**scene, "elements": [{**e, "x": 999} for e in scene["elements"]]}
    ok = api.put(base, json={"scene": moved}, headers={"if-match": str(got["rev"])})
    assert ok.status_code == 200 and ok.json()["rev"] == got["rev"] + 1


def test_the_app_write_is_409_while_a_turn_runs_and_412_when_the_revision_moved(
        api, harness, session, client, provider):
    tok = _cred(harness, session)
    img = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    _ok(_call(client, tok, "place", {"items": [{"media_id": img["media_id"]}]}))
    base = f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}/scene"
    got = api.get(base).json()

    stale = api.put(base, json={"scene": got["scene"]}, headers={"if-match": "0"})
    assert stale.status_code == 412 and stale.json()["error"]["code"] == "scene_moved"
    assert stale.json()["error"]["detail"]["rev"] == got["rev"]

    asyncio.run(app._vg_upsert("HarnessSession", session, {"turn_status": "running"}))
    busy = api.put(base, json={"scene": got["scene"]}, headers={"if-match": str(got["rev"])})
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "session_busy"
    asyncio.run(app._vg_upsert("HarnessSession", session, {"turn_status": "idle"}))


def test_the_media_route_serves_ranges(api, harness, session, client, provider):
    """Without Range, Safari refuses to play at all and a timeline cannot scrub."""
    tok = _cred(harness, session)
    img = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    url = (f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}"
           f"/media/{img['media_id']}")
    whole = api.get(url)
    assert whole.status_code == 200 and whole.headers["accept-ranges"] == "bytes"
    assert whole.headers["etag"] == f'"{img["media_id"]}"'
    assert "immutable" in whole.headers["cache-control"]
    assert whole.content == PNG_1PX

    part = api.get(url, headers={"range": "bytes=0-9"})
    assert part.status_code == 206 and len(part.content) == 10
    assert part.headers["content-range"] == f"bytes 0-9/{len(PNG_1PX)}"
    tail = api.get(url, headers={"range": "bytes=-4"})
    assert tail.status_code == 206 and tail.content == PNG_1PX[-4:]
    assert api.get(url, headers={"range": "bytes=999999-"}).status_code == 416


def test_the_apps_job_poll_is_the_same_path_the_agent_takes(api, harness, session, client,
                                                            provider):
    provider.video_bytes = _mp4(1.0)
    tok = _cred(harness, session)
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    jid = _ok(_call(client, tok, "generate_video", {"prompt": "a", "seconds": 6}))["job_id"]
    _due(jid)
    out = api.get(f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}/jobs"
                  f"?ids={jid}").json()
    assert out["jobs"][0]["job_id"] == jid and out["jobs"][0]["status"] == "succeeded"
    assert out["spend_usd"] == pytest.approx(0.672)   # kling-v3, 6 s x $0.112


def test_the_spend_figure_is_measured_and_absent_when_it_is_not(api, harness, session, client,
                                                                provider):
    """Invariant 30: a session whose jobs reported no cost shows nothing at all, not $0.00."""
    tok = _cred(harness, session)
    _ok(_call(client, tok, "generate_image", {"prompt": "a"}))   # gemini reports no cost
    out = api.get(f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}/jobs").json()
    assert out["spend_usd"] == 0
    assert out["jobs"][0].get("usd") is None, "a cost nobody measured was reported"


def test_another_org_cannot_reach_any_of_it(client, api, harness, session, provider):
    other = {**HEADERS, "x-harness-org": "someone-else"}
    base = f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}"
    for r in (client.get(f"/v1/harnesses/{harness}/servers/{ENTRY_ID}", headers=other),
              client.get(f"{base}/scene", headers=other),
              client.get(f"{base}/jobs", headers=other),
              client.get(f"{base}/media/med_anything", headers=other),
              client.post(f"{base}/export", headers=other)):
        _seen.append(r.text)
        assert r.status_code == 404, r.text


def test_deleting_the_session_takes_its_media_with_it(api, harness, session, client, provider):
    tok = _cred(harness, session)
    img = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    assert asyncio.run(app._media_meta(session, img["media_id"]))
    api.delete(f"/v1/traces/{session}")
    assert asyncio.run(app._media_meta(session, img["media_id"])) is None
    assert asyncio.run(app._media_jobs_of(session)) == []


# ══ the workspace projection ═════════════════════════════════════════════════════

def test_the_scene_is_projected_into_the_workspace_as_an_ordinary_artifact(client, harness,
                                                                           session, provider):
    """The canvas lives in the store because the gateway cannot durably write a live sandbox's
    workspace mid-turn — but `scene.excalidraw` still has to be a file the console can list."""
    tok = _cred(harness, session)
    img = _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    _ok(_call(client, tok, "place", {"items": [{"media_id": img["media_id"]}]}))
    raw = asyncio.run(app.BACKING.workspace.read(session, "scene.excalidraw"))
    assert raw, "nothing was projected"
    doc = json.loads(raw)
    assert doc["type"] == "excalidraw" and doc["elements"]
    assert doc["meta"]["rev"] == asyncio.run(app._media_scene_read(session))["meta"]["rev"]


# ══ attacked ═════════════════════════════════════════════════════════════════════
# Findings from an adversarial pass, each written so that PASSING means the attack was repelled.
# They are here rather than in a scratch file because a hole closed once and left untested is a
# hole that comes back the next time someone tidies the code that closed it.

_KEY_IN_A_401 = (f"Incorrect API key provided: {PROVIDER_KEY}. You can find your API key at "
                 f"https://tokenrouter.example/keys")


def _fail_every_candidate(provider, cap: str, status: int, body: dict) -> None:
    """Every model this capability could reach answers the same way — which is what turns one
    provider sentence into the refusal that enumerates all of them."""
    for cand in media_plane.capability(cap)["candidates"]:
        provider.fail[str(cand["model"])] = (status, body)


def test_a_provider_sentence_that_names_the_key_never_reaches_the_agent(client, harness, session,
                                                                        provider):
    """Every major provider echoes the offending credential in its 401 — OpenAI's is literally
    `Incorrect API key provided: sk-…`. The refusal names every candidate it skipped, so one
    un-redacted sentence is the key handed to the sandbox once per candidate in a single tool
    result. The sandbox runs a customer's agent with real bash and real egress."""
    _fail_every_candidate(provider, "text_to_image", 401, {"message": _KEY_IN_A_401})
    body = _err(_call(client, _cred(harness, session), "generate_image", {"prompt": "a cat"}))
    assert PROVIDER_KEY not in body, body[:500]
    # Redacted, not swallowed: the diagnosis is the whole point of relaying the sentence at all.
    assert "Incorrect API key provided" in body


def test_a_credential_shaped_string_is_redacted_even_when_it_is_not_our_key(client, harness,
                                                                            session, provider):
    """A provider says more than our own key out loud: the account it bills, a token it wants us
    to use instead, a signed URL. Matching only the string we configured catches only the leak we
    already knew about."""
    other = "sk-live-9f2b7c41d0e8a35b6c7d8e9f0a1b"
    _fail_every_candidate(provider, "text_to_image", 401, {"message":
        f"key {other} for org-9f2b7c41d0 is revoked; retry as "
        f"https://api.example/v1/x?api_key={other} with Bearer {other}"})
    body = _err(_call(client, _cred(harness, session), "generate_image", {"prompt": "a cat"}))
    for secret in (other, "org-9f2b7c41d0"):
        assert secret not in body, body[:500]
    assert "is revoked" in body


@pytest.mark.parametrize("sentence", [
    "400 unknown model 'eva-video-2.5' (relay maps it to a name the upstream rejects)",
    "Audio output requires stream: true",
    "InvalidParameter: image size must be at least 3686400 pixels, got 1024x1024",
    "fail_to_fetch_task — upstream 'model is not supported'",
    "api_panic: assignment to entry in nil map",
    "code 1201: the image is not valid base64",
    "Your account does not have access to gpt-5-image-mini; api-version 2026-01-01 is required",
    "the render failed upstream after 240s",
])
def test_redaction_leaves_the_diagnosis_completely_intact(sentence):
    """The point of relaying a provider's own sentence is that it diagnoses. A scrubber that eats
    model ids, parameter names, error codes or version strings turns every failure into 'something
    went wrong' — which is the paraphrase this deliberately does not do."""
    assert media_plane.scrub(sentence) == sentence


def _a_job_that_fails_naming_the_key(client, tok, provider) -> str:
    """One video job whose render fails upstream with the key in the failure message, and whose
    fallback is refused the same way. Returns the job id, failed."""
    jid = _ok(_call(client, tok, "generate_video", {"prompt": "rain", "seconds": 6}))["job_id"]
    tid = next(iter(provider.tasks))
    provider.queue_poll(tid, httpx.Response(200, json={"code": "success", "data": {
        "id": tid, "task_id": tid, "status": "FAILURE",
        "message": f"auth rejected for key {PROVIDER_KEY}"}}))
    _fail_every_candidate(provider, "text_to_video", 500,
                          {"message": f"auth rejected for key {PROVIDER_KEY}"})
    _due(jid)
    return jid


def test_a_provider_sentence_that_names_the_key_is_not_written_onto_the_job(client, harness,
                                                                            session, provider):
    """Worse than a transient echo: a billable failure writes the sentence into `attempts` on a
    vertex, where it outlives the turn, the tab and a restart."""
    tok = _cred(harness, session)
    jid = _a_job_that_fails_naming_the_key(client, tok, provider)
    row = _ok(_call(client, tok, "check_jobs", {"job_ids": [jid]}))["jobs"][0]
    assert row["status"] == "failed", row          # the advance really ran
    vertex = asyncio.run(app.BACKING.graph.get(jid, label="MediaJob"))
    assert PROVIDER_KEY not in json.dumps(vertex), json.dumps(vertex.get("attempts_json"))[:500]
    assert PROVIDER_KEY not in json.dumps(row)
    assert "auth rejected" in json.dumps(row)      # and the diagnosis survived


def test_a_provider_sentence_that_names_the_key_is_not_served_to_the_browser(api, client, harness,
                                                                             session, provider):
    """The app's jobs route returns `error`, straight from the same string."""
    tok = _cred(harness, session)
    _a_job_that_fails_naming_the_key(client, tok, provider)
    r = api.get(f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}/jobs")
    assert '"failed"' in r.text, r.text[:300]      # the advance really ran
    assert PROVIDER_KEY not in r.text, r.text[:500]


def test_a_provider_chosen_task_id_cannot_move_the_poll_to_another_host(client, harness, session,
                                                                         provider):
    """`build_poll` interpolates the provider's OWN task id into a URL, and that poll carries this
    deployment's key. A relay that answers a submit with a task id containing `@` or `../` would
    otherwise choose where the key goes."""
    cand = next(c for c in media_plane.capability("text_to_video")["candidates"]
                if c.get("shape") == "video-generation")
    for hostile in ("x@evil.example", "../../../../evil.example/x", "..%2f..%2fevil.example",
                    "x#@evil.example", "x?@evil.example"):
        poll = media_plane.build_poll(cand, TR, hostile)
        assert httpx.URL(poll.url).host == "api.tokenrouter.com", poll.url

    # The Vercel shape cannot be steered this way at all: its handle never reaches the url. It is
    # posted in the BODY, so a hostile handle is data the provider gets back, not an address.
    vc = next(c for c in media_plane.capability("text_to_video")["candidates"]
              if c.get("shape") == "vercel-video")
    poll = media_plane.build_poll(vc, "https://ai-gateway.vercel.sh/v1", '{"id":"x@evil.example"}')
    assert httpx.URL(poll.url).host == "ai-gateway.vercel.sh", poll.url
    assert poll.method == "POST" and poll.body == {"operation": {"id": "x@evil.example"}}


def test_the_finished_file_is_fetched_without_the_credential(client, harness, session, provider):
    """A result_url is an address the PROVIDER chose. Fetching it must not carry our key."""
    provider.video_bytes = _mp4(1.0)
    jid = _ok(_call(client, _cred(harness, session), "generate_video",
                    {"prompt": "a", "seconds": 6}))["job_id"]
    _due(jid)
    asyncio.run(app._media_sweep())
    fetches = [c for c in _calls if "cdn.provider.example" in c["url"]]
    assert fetches, "the fetch never happened — the assertion below would be vacuous"
    assert all(not c["auth"] for c in fetches), fetches


def test_a_result_url_inside_our_own_network_is_not_fetched(client, harness, session, provider):
    """A result_url is attacker-influenced, and nothing checked it: the gateway reached
    169.254.169.254 — where cloud metadata lives — because a relay named it."""
    provider.video_bytes = _mp4(1.0)
    provider.result_url = "http://169.254.169.254/latest/meta-data/iam/security-credentials/"
    tok = _cred(harness, session)
    jid = _ok(_call(client, tok, "generate_video", {"prompt": "a", "seconds": 6}))["job_id"]
    for _ in range(4):
        if asyncio.run(app._media_job_get(jid))["status"] != "running":
            break
        _due(jid)
        asyncio.run(app._media_sweep())
    inside = [c for c in _calls if "169.254.169.254" in c["url"]]
    assert not inside, [c["url"] for c in inside]
    row = _ok(_call(client, tok, "check_jobs", {"job_ids": [jid]}))["jobs"][0]
    assert row["status"] == "failed" and "AWSSECRET" not in json.dumps(row)


# ── the job model ────────────────────────────────────────────────────────────────

def test_another_agent_cannot_read_this_agents_session_through_the_app(api, client, kit, harness,
                                                                       session, provider,
                                                                       monkeypatch):
    """The app's data plane binds the ENTRY to the harness and the SESSION to the org — and, until
    this, never the session to the harness. So a second agent's own media entry plus this
    session's id read its jobs, its canvas, and the BYTES of its render."""
    provider.video_bytes = _mp4(1.0)
    tok = _cred(harness, session)
    jid = _ok(_call(client, tok, "generate_video",
                    {"prompt": "secret storyboard", "seconds": 6}))["job_id"]
    _ok(_call(client, tok, "place", {"items": [{"text": "CONFIDENTIAL SHOT LIST"}]}))
    _due(jid)
    asyncio.run(app._media_sweep())
    med = asyncio.run(app._media_job_get(jid))["media_id"]
    assert med, "nothing landed — the assertions below would be vacuous"

    kid_b = f"mediab{int(time.time() * 1e6) % 10_000_000}"
    monkeypatch.setattr(app, "_kits", lambda: {kid_b: {**_KIT, "id": kid_b}})
    hid_b = _launch(api, kid_b)["harnessId"]
    base = f"/v1/harnesses/{hid_b}/servers/{ENTRY_ID}/sessions/{session}"
    for path in (f"{base}/jobs", f"{base}/scene", f"{base}/media/{med}"):
        r = api.get(path)
        assert r.status_code >= 400, f"{path} served another agent's session: {r.text[:200]}"
        assert jid not in r.text and "CONFIDENTIAL" not in r.text
    assert api.put(f"{base}/scene", json={"scene": {}}).status_code >= 400
    # and the same session on its OWN agent still works, so this is not passing by refusing
    # everything.
    assert api.get(f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}"
                   f"/media/{med}").status_code == 200


def test_a_session_that_names_no_agent_is_refused_rather_than_assumed(api, harness):
    """A session that names no agent cannot be proved to belong to this one. Fail closed."""
    sid = "sess_" + os.urandom(6).hex()
    asyncio.run(app._vg_upsert("HarnessSession", sid, {"tenant": ORG, "status": "idle"}))
    r = api.get(f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{sid}/scene")
    assert r.status_code == 404, r.text[:200]


def test_deleting_the_agent_stops_and_buries_its_jobs(api, client, kit, provider):
    """DELETE returned 200 and the sweeper carried on: two more provider calls carrying the key,
    and a finished file written into the store — for an agent the owner had deleted."""
    hid = _launch(api, kit)["harnessId"]
    sid = _session_of(hid)
    provider.video_bytes = _mp4(1.0)
    jid = _ok(_call(client, _cred(hid, sid), "generate_video",
                    {"prompt": "a", "seconds": 6}))["job_id"]
    task = asyncio.run(app._media_job_get(jid))["provider_task_id"]
    assert api.delete(f"/v1/harnesses/{hid}").status_code == 200

    _due(jid)
    _calls.clear()
    asyncio.run(app._media_sweep())
    # Scoped to THIS job's task: on a slow runner an earlier test's still-live job can come due
    # mid-sweep, and its poll is correct behaviour, not the regression this test guards.
    assert [c["url"] for c in _calls if f"/video/generations/{task}" in c["url"]] == []
    job = asyncio.run(app._media_job_get(jid))
    assert job["status"] != "succeeded" and not job.get("media_id")
    assert asyncio.run(app._blob_list_all(f"media/{sid}/", kb=app.BLOB_KB)) == []
    # Nothing addressed to a deleted agent is still readable, by either door.
    assert _call(client, _cred(hid, sid), "check_jobs",
                 {"job_ids": [jid]}).get("isError") is True
    assert api.get(f"/v1/harnesses/{hid}/servers/{ENTRY_ID}/sessions/{sid}/jobs").status_code >= 400


def test_switching_the_media_server_off_stops_its_jobs_and_switching_it_on_resumes_them(
        api, client, kit, provider):
    """`check_enabled` refuses a TURN; the sweeper never asked, so a server the owner had switched
    off carried on spending. Off is a pause, not a death — the same job finishes when it is back
    on, which is what makes this different from deleting the agent."""
    hid = _launch(api, kit)["harnessId"]
    sid = _session_of(hid)
    provider.video_bytes = _mp4(1.0)
    jid = _ok(_call(client, _cred(hid, sid), "generate_video",
                    {"prompt": "a", "seconds": 6}))["job_id"]

    task = asyncio.run(app._media_job_get(jid))["provider_task_id"]
    assert _save_config(api, hid, [{**_entry_of(hid), "enabled": False}]).status_code == 200
    _due(jid)
    _calls.clear()
    asyncio.run(app._media_sweep())
    assert [c["url"] for c in _calls if f"/video/generations/{task}" in c["url"]] == []
    assert asyncio.run(app._media_job_get(jid))["status"] == "running"

    assert _save_config(api, hid, [{**_entry_of(hid), "enabled": True}]).status_code == 200
    _due(jid)
    asyncio.run(app._media_sweep())
    assert asyncio.run(app._media_job_get(jid))["status"] == "succeeded"


def test_one_tool_call_buys_one_render_while_its_finished_file_will_not_come_down(
        client, harness, session, provider, monkeypatch):
    """A transient failure fetching the FINISHED file is not a reason to render anything again.

    `_media_job_billable_failure` promised to advance EXACTLY ONCE; it advanced once per POLL, and
    there is a poll after every advance. Measured with the CDN 503ing on an otherwise-fine render:
    one generate_video walked all six models, $1.96 of list price, and the agent was told nothing.

    The render is finished and paid for, so it is not failed at all while its file is being fetched:
    the job stays open, check_jobs says so ("do not order it again"), and nothing else is bought.
    Its own age limit ends it, and then the money is counted.
    """
    monkeypatch.setattr(app, "_MEDIA_FETCH_PAUSE_S", 0, raising=False)
    # Refused at submit, which is free, so the render lands on a model with a measured price.
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "no"})
    provider.cdn_status = 503
    tok = _cred(harness, session)
    jid = _ok(_call(client, tok, "generate_video", {"prompt": "one shot", "seconds": 6}))["job_id"]
    for _ in range(5):
        _due(jid)
        asyncio.run(app._media_sweep())

    def paid() -> list[str]:
        return [c["body"].get("model") for c in _calls if c["url"].endswith("/video/generations")
                and c["body"].get("model") != "dreamina-seedance-2-5-hc"]

    job = asyncio.run(app._media_job_get(jid))
    assert paid() == [job["model"]], f"one call bought {paid()}"
    assert job["status"] == "running" and job["last_poll"] == "fetch_failed"
    assert job["next_poll_at"] > time.time() * 1000, "due later, never polled again at once"
    row = _ok(_call(client, tok, "check_jobs", {"job_ids": [jid]}))["jobs"][0]
    assert row["status"] == "running" and "Do not order it again" in row["note"]

    # Past its age limit it ends, and the money is counted. The budget guard summed only SUCCEEDED
    # jobs, so a session that burned the whole chain read as $0.00 and the cap never fired.
    # It ends as what it is: a render that finished, billed and never came down, not one the
    # provider never finished.
    monkeypatch.setattr(media_plane, "JOB_MAX_S", 0)
    _due(jid)
    asyncio.run(app._media_sweep())
    job = asyncio.run(app._media_job_get(jid))
    assert job["status"] == "failed" and "never finished" not in job["error"], job["error"]
    assert job["error"].startswith("the finished file could not be fetched")
    assert job["error"].endswith("— the render failed. TokenRouter may have charged your TokenRouter account for "
                                 "the attempt. Nothing further was bought; ask again if you want another attempt.")
    assert paid() == [job["model"]]
    assert asyncio.run(app._media_spend(session)) >= 0.28


def test_a_media_id_cannot_walk_out_of_its_session(api, client, harness, provider):
    """`med` is agent- and URL-supplied and is interpolated straight into a storage key."""
    sid_a, sid_b = _session_of(harness), _session_of(harness)
    _ok(_call(client, _cred(harness, sid_b), "place",
              {"items": [{"text": "OTHER SESSION SECRET"}]}))
    ref = f"../../sessions/{sid_b}/scene"
    r = api.get(f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{sid_a}/media/{ref}")
    assert "OTHER SESSION SECRET" not in r.text
    res = _call(client, _cred(harness, sid_a), "generate_image", {"prompt": "x",
                                                                  "from_image": ref})
    assert "OTHER SESSION" not in json.dumps(res)


# ══ a real generation, only when a key is configured ═════════════════════════════

@needs_live
def test_one_real_image_end_to_end(api, kit, client):
    """The cheapest, fastest verified model, one call, the smallest size it takes. Skipped
    entirely unless HR_TEST_TOKENROUTER_KEY is set."""
    _connect_provider(LIVE_KEY)
    try:
        hid = _launch(api, kit)["harnessId"]
        sid = "sess_" + os.urandom(6).hex()
        asyncio.run(app._vg_upsert("HarnessSession", sid, {"tenant": ORG, "status": "idle"}))
        out = _ok(_call(client, _cred(hid, sid), "generate_image",
                        {"prompt": "a single grey square", "size": "1024x1024"}))
        assert out["status"] == "succeeded", out
        meta = asyncio.run(app._media_meta(sid, out["media_id"]))
        assert meta["bytes"] > 0 and meta["mime"].startswith("image/")
        print(f"[live] {out['model']} produced {meta['bytes']}B", flush=True)
    finally:
        _connect_provider()


@needs_live
def test_the_untested_video_model_is_probed_once(api, kit, client):
    """happyhorse-1.0-t2v was never submitted (MiniMax-Hailuo-2.3, the other one, is no longer listed). ONE submit, at the
    shortest duration it allows, and the task id is NOT polled to completion — a submit that
    returns a task id is the fact under test.

    A TASK ID, not a status code. `google/gemini-3-pro-image-preview` answers 200 with an empty
    parts list and bills ~1356 tokens for it, so a probe that reads HTTP < 500 as "this model
    works" would record that model as available on every call, for as long as it kept charging.
    Availability is a media payload — read_submit is the one place that decides, and this probe
    goes through it rather than around it.
    """
    _connect_provider(LIVE_KEY)
    try:
        results = {}
        for model, secs in (("happyhorse-1.0-t2v", 3),):
            cand = next(c for c in media_plane.capability("text_to_video")["candidates"]
                        if c["model"] == model)
            sub = media_plane.build_submit(cand, TR, {"prompt": "a grey wall", "seconds": secs})
            r = httpx.post(sub.url, json=sub.body,
                           headers={"authorization": f"Bearer {LIVE_KEY}"}, timeout=60)
            doc = r.json() if r.content else {}
            print(f"[live] {model}: HTTP {r.status_code} {json.dumps(doc)[:200]}", flush=True)
            results[model] = media_plane.read_submit(cand, r.status_code, doc)
        for model, (task_id, payload) in results.items():
            assert task_id or payload is not None, f"{model} answered with no task and no media"
    finally:
        _connect_provider()


# ══ the whole file, checked at once ═══════════════════════════════════════════════

def test_the_provider_key_appears_in_no_response_this_file_produced():
    """Every body recorded above, in one assertion. A new route that leaks the key fails here even
    if nobody thought to test that route."""
    assert _seen, "nothing was recorded — the recording client stopped being used"
    leaked = [t for t in _seen if PROVIDER_KEY in t or ELEVEN_KEY in t]
    assert not leaked, f"{len(leaked)} response(s) contained a provider key: {leaked[:1]}"


def test_each_provider_key_reaches_its_own_provider_and_nothing_else():
    """The other half: they DID go out on the wire, so this is not passing because nothing was
    ever called — and each went to ONE host, in ONE header, over the whole file.

    Two keys is what makes this worth asserting globally. A single sentinel could not tell "signed
    correctly" from "signed with whatever key was lying around", and a second auth style is
    exactly the change that makes the second thing possible.
    """
    assert _all_calls, "no provider call was made — this file would pass on an empty mock"
    outbound = [c for c in _all_calls if "cdn.provider.example" not in c["url"]]
    tr = [c for c in outbound if c["url"].startswith(TR)]
    el = [c for c in outbound if c["url"].startswith(EL)]
    assert tr and el, "one of the two providers was never called"
    assert len(tr) + len(el) == len(outbound), "a call went somewhere unexpected"
    assert all(c["auth"] == f"Bearer {PROVIDER_KEY}" and not c["xi"] for c in tr)
    assert all(c["xi"] == ELEVEN_KEY and not c["auth"] for c in el)


def test_the_provider_key_appears_in_nothing_the_gateway_printed(api, kit, client, provider,
                                                                 capsys):
    """Launch, generate, fail, sweep, delete — then read the logs the container would have written."""
    capsys.readouterr()
    hid = _launch(api, kit)["harnessId"]
    sid = "sess_" + os.urandom(6).hex()
    asyncio.run(app._vg_upsert("HarnessSession", sid, {"tenant": ORG, "status": "idle"}))
    tok = _cred(hid, sid)
    provider.fail["dreamina-seedance-2-5-hc"] = (400, {"message": "unknown model"})
    _call(client, tok, "generate_image", {"prompt": "a"})
    _call(client, tok, "generate_video", {"prompt": "a", "seconds": 6})
    _call(client, tok, "generate_music", {"prompt": "a"})
    asyncio.run(app._media_sweep())
    api.delete(f"/v1/traces/{sid}")
    out = capsys.readouterr()
    for key in (PROVIDER_KEY, ELEVEN_KEY):
        assert key not in out.out and key not in out.err
    # And it did log something identifying, so this is not passing on an empty string.
    assert "[media]" in out.out


def test_the_provider_key_is_on_no_vertex_and_in_no_scene(api, kit, client, provider, session):
    hid = _launch(api, kit)["harnessId"]
    tok = _cred(hid, session)
    _ok(_call(client, tok, "generate_image", {"prompt": "a"}))
    dump = json.dumps(_vertex(hid)) + json.dumps(asyncio.run(app._media_jobs_of(session)))
    dump += json.dumps(asyncio.run(app._media_scene_read(session)))
    assert PROVIDER_KEY not in dump and ELEVEN_KEY not in dump
    # The secret store holds the integration document, and only the integration document.
    root = Path(app.BACKING.secrets._root)
    hits = [p for p in root.rglob("*")
            if p.is_file() and app._INTEGRATIONS_KEY not in p.name
            and any(k in p.read_text(errors="ignore") for k in (PROVIDER_KEY, ELEVEN_KEY))]
    assert hits == [], f"the key was written somewhere it should not be: {hits}"


def test_the_provider_key_is_in_nothing_this_file_wrote_down():
    """The other half of the recording client, and the half a response-only sweep cannot see.

    `_seen` covers what was RETURNED. This covers what was KEPT: every vertex, every job, every
    scene, every stored file and every projected workspace this file produced — the whole data
    directory, which is the entire durable state of a deployment. A key that never appears in a
    response but sits on a graph vertex is the same leak with a much longer half-life, and it is
    exactly the one that shipped.

    Written as a walk of the storage root rather than a list of places to look, so a NEW place to
    write things down is covered on the day it is added rather than on the day someone remembers.
    """
    # This deployment really is holding the sentinel as its credential — otherwise the walk below
    # would pass on a store that never had a key in it.
    doc = json.dumps(asyncio.run(app._integrations_doc()))
    assert PROVIDER_KEY in doc, "the integration is gone — this test is asserting against nothing"

    leaked = []
    for p in Path(_DATA).rglob("*"):
        if not p.is_file() or p.stat().st_size > 64_000_000:
            continue
        try:
            if PROVIDER_KEY in p.read_text(errors="ignore"):
                leaked.append(str(p))
        except OSError:
            continue
    # Nowhere, not even the secret store: the one place it is allowed to live keeps it encrypted.
    assert leaked == [], f"the provider key was written to disk in the clear: {leaked}"


# ══ the operator's routing preference ════════════════════════════════════════════
# The catalog is what each model DID. This is what the operator WANTS. They are separate
# documents for a reason, and these assert the seam holds in both directions.

def test_the_preference_reorders_the_chain_without_touching_the_catalog():
    """Promotion is a policy edit, not a catalog edit: the file still says what it measured."""
    before = [c["model"] for c in media_plane.capability("text_to_video")["candidates"]]
    assert len(before) > 1
    last = before[-1]
    try:
        media_plane.set_policy({"text_to_video": {"order": [last]}})
        after = [c["model"] for c in media_plane.capability("text_to_video")["candidates"]]
        assert after[0] == last, "the promoted model is not first"
        assert sorted(after) == sorted(before), "the preference added or dropped a candidate"
        # And the file on disk is untouched — the measurement outlives the opinion.
        doc = json.loads(Path(media_plane._CATALOG_PATH).read_text())
        assert [c["model"] for c in doc["capabilities"]["text_to_video"]["candidates"]] == before
    finally:
        media_plane.set_policy({})


def test_a_switched_off_model_says_so_instead_of_vanishing():
    """A candidate removed from the list produces a refusal that cannot explain itself. Switched
    off, it is still in the chain and still has a sentence — which is what an agent relays."""
    first = media_plane.capability("text_to_video")["candidates"][0]["model"]
    try:
        media_plane.set_policy({"text_to_video": {"disabled": [first]}})
        cands = media_plane.capability("text_to_video")["candidates"]
        assert first in [c["model"] for c in cands], "it was dropped rather than marked"
        off = next(c for c in cands if c["model"] == first)
        assert media_plane.stood_down(off) == f"{first} is switched off on this instance"
        # resolve skips it and SAYS why, then serves the next one that can.
        cand, skipped = media_plane.resolve(
            "text_to_video", {}, connected={"tokenrouter", "vercel", "elevenlabs"})
        assert any("switched off" in s for s in skipped)
        assert cand is None or cand["model"] != first
    finally:
        media_plane.set_policy({})


def test_a_preference_naming_an_unknown_model_orders_nothing():
    """Dead weight that would take effect the day an upgrade adds that name."""
    before = [c["model"] for c in media_plane.capability("text_to_video")["candidates"]]
    try:
        media_plane.set_policy({"text_to_video": {"order": ["not-a-model-anyone-has"]}})
        assert [c["model"] for c in media_plane.capability("text_to_video")["candidates"]] == before
    finally:
        media_plane.set_policy({})


# ── what a provider said, and what came back ──────────────────────────────────────
# Both of these were measured against ElevenLabs and both are the same failure in the end: the
# product knew something was wrong and said nothing useful about it.

def test_a_validation_error_reaches_the_agent_in_the_providers_own_words():
    """Pydantic v2 — so FastAPI, so a large share of providers — reports `detail` as a LIST.

    Read as a str or a dict, all of it was dropped and the agent got "the provider answered HTTP
    422". The one sentence that says what to do instead ("greater than or equal to 3000") was
    right there in the body.
    """
    doc = {"detail": [{"type": "greater_than_equal",
                       "loc": ["body", "music_length_ms"],
                       "msg": "Input should be greater than or equal to 3000",
                       "input": 1000, "ctx": {"ge": 3000}}]}
    said = media_plane.provider_message(doc, 422)
    assert "greater than or equal to 3000" in said, said
    assert "music_length_ms" in said, said          # and WHICH field it was about
    assert "HTTP 422" not in said, said             # not our paraphrase over the top of it


def test_a_music_ask_below_the_floor_is_refused_before_it_is_spent():
    """The floor is the provider's own 422, recorded as measurement. Asking for a one-second
    sting — the obvious thing to ask a music tool for — used to reach the provider, fail, and
    teach the agent nothing."""
    cand = next(c for c in media_plane.capability("text_to_music").get("candidates") or []
                if c.get("model") == "elevenlabs/music-v1")
    assert cand.get("duration_min_s") == 3, cand.get("duration_min_s")
    why = media_plane.can_serve(cand, {"seconds": 1})
    assert why and "shortest is 3" in why, why
    assert not media_plane.can_serve(cand, {"seconds": 10}), "a 10 s ask was refused"


@needs_ffmpeg
def test_an_unreadable_sound_is_refused_exactly_like_an_unreadable_shot():
    """23 bytes labelled audio/mpeg used to come back "succeeded", show as ready on the canvas,
    and carry a null duration into a timeline that sums durations.

    The rule was written for video and every word of it is as true of sound: a bed lives on the
    same timeline, is summed by timeline_total and cut by assemble.
    """
    junk = b"\xff\xfb\x90\x00" + bytes(19)
    with pytest.raises(media_plane.MediaEmpty) as e:
        media_plane.verify("audio", junk)
    assert "no duration" in str(e.value), str(e.value)
    # A REAL mp3 still passes, so this is a duration check and not a size check — without this
    # half the test would be satisfied by refusing all sound.
    with tempfile.TemporaryDirectory() as d:
        mp3 = os.path.join(d, "a.mp3")
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi",
                        "-i", "sine=frequency=440:duration=2", "-c:a", "libmp3lame", mp3],
                       capture_output=True, check=True)
        ok = media_plane.verify("audio", Path(mp3).read_bytes())
    assert float(ok["seconds"]) > 1.5, ok


def test_streamed_audio_deltas_are_decoded_one_by_one_and_joined_as_bytes():
    """Each delta carries its own complete base64; the BYTES are what get joined.

    Joining the strings and decoding once corrupts everything after the first delta whose byte
    count is not a multiple of three — that one ends in padding, and padding does not belong in
    the middle of a stream. Providers send whatever sizes they like, so that is the ordinary
    case. It survived because a sound was never checked for a duration: the wreckage still began
    with a RIFF header, so it sniffed as audio and was called a success.
    """
    want = bytes(range(256)) * 7                       # 1792 bytes: not a multiple of 3
    cuts = [want[:22], want[22:1000], want[1000:]]     # 22 % 3 == 1, 978 % 3 == 0, and a tail
    frames = ['data: ' + json.dumps({"choices": [{"delta": {"audio": {
        "data": base64.b64encode(c).decode(), "transcript": t}}}]})
        for c, t in zip(cuts, ("one ", "two ", "three"))] + ["data: [DONE]"]
    got = media_plane._read_stream_audio({"format": "wav"}, frames)
    assert got.data == want, (len(got.data), len(want))
    assert got.transcript == "one two three"


def test_an_imported_picture_that_could_not_be_measured_has_no_size(api, harness, session, monkeypatch):
    """No size is an honest answer; 0 x 0 is one nobody measured. In the answer and on the canvas."""
    monkeypatch.setattr(media_plane, "verify", lambda kind, d, **_: {
        "mime": "image/png", "ext": "png", "bytes": len(d), "width": 0, "height": 0, "seconds": 0.0})
    base = f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}/media"
    r = api.post(base, content=base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="))
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["width"] is None and rec["height"] is None, rec
    scene = asyncio.run(app._media_scene_read(session))
    el = next(e for e in scene["elements"] if e.get("id") == rec["element_id"])
    media = el["customData"]["media"]
    assert not media.get("width") and not media.get("height"), media
    assert el["width"] > 0 and el["height"] > 0, "the tile itself is drawn at the tile's size"


@needs_ffmpeg
def test_a_picture_can_be_imported_and_then_animated_from(api, client, harness, session,
                                                          provider):
    """A reference image the person already has becomes media the agent can render FROM.

    Everything else in a session arrived by being rendered, so a template's reference frame had
    nowhere to live: shown in the app and unusable, or not offered. The import goes through the
    same verification a render does — and what comes back is a media id like any other, which is
    the whole point: `from_image` takes it without knowing where it came from.
    """
    tok = _cred(harness, session)
    png = _still("png")
    base = f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}/media"
    r = api.post(base, content=png, headers={"x-media-label": "Reference"})
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["kind"] == "image" and rec["media_id"].startswith("med_"), rec
    assert rec["width"] and rec["height"], rec

    # AND IT IS ON THE CANVAS. Media that is only in the store is invisible to the agent, whose
    # one view of a video is describe_canvas — it said exactly that when a reference was imported
    # and not placed. `?place=0` is the way to ask for the bytes alone.
    assert rec["element_id"], rec
    scene = asyncio.run(app._media_scene_read(session))
    el = next((e for e in scene["elements"] if e.get("id") == rec["element_id"]), None)
    assert el and (el.get("customData") or {}).get("media", {}).get("mediaId") == rec["media_id"]
    assert scene["files"].get(rec["media_id"]), "an image needs a file entry to be drawn"
    quiet = api.post(f"{base}?place=0", content=_still("jpg"))
    assert quiet.status_code == 200 and quiet.json()["element_id"] is None, quiet.text

    # It reads back through the ordinary media route, byte for byte.
    got = api.get(f"{base}/{rec['media_id']}")
    assert got.status_code == 200 and got.content == png

    # And it is a legal input to a render, exactly like a generated still.
    out = _ok(_call(client, tok, "generate_video",
                    {"prompt": "animate this", "seconds": 6, "from_image": rec["media_id"]}))
    assert out.get("job_id"), out


def test_an_import_that_is_not_media_is_refused_rather_than_stored(api, harness, session):
    """The kind is read from the bytes, never from what the caller claims to be sending."""
    base = f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}/media"
    r = api.post(base, content=b"this is not a picture")
    assert r.status_code == 415, r.text
    assert api.post(base, content=b"").status_code == 400


def test_a_submit_that_answered_without_its_handle_says_which_one_was_missing():
    """A 200 with no task id, job handle or audio was meant to say so in our own sentence when the
    provider gave none. provider_message never returns "", so the `or` never reached that sentence
    and the agent read "the provider answered HTTP 200", which says nothing went wrong."""
    for shape, said in (("video-generation", "returned no task id"),
                        ("vercel-video", "returned no job handle"),
                        ("vercel-speech", "answered with no audio")):
        with pytest.raises(media_plane.MediaEmpty) as e:
            media_plane.read_submit({"shape": shape}, 200, {"status": "queued"})
        assert said in str(e.value), (shape, str(e.value))
        assert "HTTP 200" not in str(e.value)


def test_a_submit_without_its_handle_still_carries_the_providers_own_sentence():
    with pytest.raises(media_plane.MediaEmpty) as e:
        media_plane.read_submit({"shape": "video-generation"}, 200, {"error": {"message": "quota exhausted"}})
    assert "quota exhausted" in str(e.value)
    assert media_plane.provider_message({}, 503) == "the provider answered HTTP 503"


def test_a_render_that_ended_without_a_reason_says_how_it_ended():
    """The same dead fallback on the poll: a vercel-video job that ended `cancelled` with no message
    was reported as "the provider answered HTTP 200" instead of "the render ended as cancelled"."""
    st, _, err, _ = media_plane.read_poll({"shape": "vercel-video"}, 200, {"status": "cancelled"})
    assert st == "failed" and err == "the render ended as cancelled", err
    st, _, err, _ = media_plane.read_poll({"shape": "vercel-video"}, 200, {"status": "failed", "error": "nsfw"})
    assert st == "failed" and "nsfw" in err, err


# ══ the canvas read that failed ══════════════════════════════════════════════════

class _SceneUnreadable:
    """The session's own blob store with ONE object unreadable, answering the two ways a real
    store answers when the object is there and the read fails: `get` swallows it and answers None
    (FileBlobStore.get returns None for any OSError), `get_or_raise` raises BlobUnavailable.

    Both, on purpose. A fake that only raised would make the fix untestable from the outside — the
    broken reader never called the raising read, so it would have passed by never asking.
    """

    def __init__(self, inner, key: str):
        self._inner, self._key = inner, key

    async def get(self, kb: str, file_id: str):
        if file_id == self._key:
            return None
        return await self._inner.get(kb, file_id)

    async def get_or_raise(self, kb: str, file_id: str):
        if file_id == self._key:
            raise backing.BlobUnavailable("OSError")
        return await self._inner.get_or_raise(kb, file_id)

    def __getattr__(self, name):            # put/delete/list/probe are the real store's
        return getattr(self._inner, name)


def _unreadable_scene(monkeypatch, sid: str) -> None:
    monkeypatch.setattr(app.BACKING, "blob",
                        _SceneUnreadable(app.BACKING.blob, app._media_scene_key(sid)))


def _element_ids(sid: str) -> set:
    return {e.get("id") for e in asyncio.run(app._media_scene_read(sid)).get("elements") or []}


def test_a_scene_read_that_failed_never_lets_a_landing_render_destroy_the_canvas(
        client, harness, session, provider, monkeypatch):
    """THE DESTRUCTIVE ONE. `_media_scene_read` answered a FAILED read with `new_scene()`, and
    `_media_scene_touch` is a read-modify-write: a landing render read the wrongly-empty scene,
    mutated nothing in it, and wrote it back as the session's canvas at rev 1. Nine elements the
    person had were gone, and the document said it was newer than the one that held them.

    Driven through the real path: nine placed elements plus a video job's placeholder, then the
    sweeper landing that render while the scene object cannot be read.
    """
    tok = _cred(harness, session)
    provider.video_bytes = _mp4(1.0)
    for i in range(9):
        _ok(_call(client, tok, "place", {"items": [{"text": f"SHOT LIST {i}"}]}))
    jid = _ok(_call(client, tok, "generate_video", {"prompt": "a", "seconds": 6}))["job_id"]
    _ok(_call(client, tok, "place", {"items": [{"job_id": jid}]}))   # the render's placeholder
    before = _element_ids(session)
    assert len(before) == 10, f"the canvas this test is about was never built: {before}"
    rev_before = asyncio.run(app._media_scene_read(session))["meta"]["rev"]

    with monkeypatch.context() as m:
        _unreadable_scene(m, session)
        _due(jid)
        asyncio.run(app._media_sweep())          # the landing render, over the unreadable scene

    after = _element_ids(session)
    assert after == before, (
        f"the landing render destroyed {len(before - after)} of {len(before)} elements "
        f"(the canvas now holds {len(after)}): {sorted(before - after)}")
    assert asyncio.run(app._media_scene_read(session))["meta"]["rev"] == rev_before, (
        "the scene was written back over the failed read")


def test_a_canvas_that_could_not_be_read_is_a_failure_the_agent_is_told_about(
        client, harness, session, provider, monkeypatch):
    """The read half, in the shape test_media_attack.py already pins for this reader: the failure
    reaches the agent as a tool result with a sentence in it, not as a canvas with nothing on it."""
    tok = _cred(harness, session)
    _ok(_call(client, tok, "place", {"items": [{"text": "SHOT LIST"}]}))
    _unreadable_scene(monkeypatch, session)
    with pytest.raises(backing.BlobUnavailable):
        asyncio.run(app._media_scene_read(session))
    said = _err(_call(client, tok, "describe_canvas", {}))
    assert said.strip(), "describe_canvas refused with an empty sentence"


def test_a_session_whose_canvas_was_never_started_still_gets_a_new_scene(client, harness, api,
                                                                        provider):
    """The other half of the fix, and the reason it is not "raise on anything falsy": a scene that
    is ABSENT is a canvas nobody has drawn on, and a new one is the right answer there."""
    fresh = _session_of(harness)
    assert asyncio.run(app._blob_get(app._media_scene_key(fresh))) is None
    scene = asyncio.run(app._media_scene_read(fresh))
    assert scene["type"] == "excalidraw" and scene["elements"] == []
    out = _ok(_call(client, _cred(harness, fresh), "describe_canvas", {}))
    assert out["elements"] == [] if isinstance(out.get("elements"), list) else out


def test_a_readable_canvas_round_trips_unchanged(client, harness, session, provider):
    """The fix must not change the ordinary path: the same document, at the same revision."""
    tok = _cred(harness, session)
    _ok(_call(client, tok, "place", {"items": [{"text": "a"}, {"text": "b"}]}))
    first = asyncio.run(app._media_scene_read(session))
    _ok(_call(client, tok, "describe_canvas", {}))
    assert asyncio.run(app._media_scene_read(session)) == first


def test_the_app_says_a_canvas_it_could_not_read_rather_than_serving_an_empty_one(
        api, client, harness, session, provider, monkeypatch):
    """The browser's two scene routes. GET drew a blank canvas; PUT is a read-modify-write whose
    revision and media-element checks are both against the read, so it accepted a body as if the
    canvas were empty."""
    tok = _cred(harness, session)
    _ok(_call(client, tok, "place", {"items": [{"text": "SHOT LIST"}]}))
    base = f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}/scene"
    kept = api.get(base).json()
    assert kept["scene"]["elements"], "nothing was placed; the assertions below would be vacuous"

    with monkeypatch.context() as m:
        _unreadable_scene(m, session)
        r = api.get(base)
        assert r.status_code == 503, f"{r.status_code}: {r.text[:300]}"
        assert not r.json().get("scene"), r.text[:300]
        w = api.put(base, json={"scene": media_plane.new_scene()})
        assert w.status_code == 503, f"{w.status_code}: {w.text[:300]}"

    assert api.get(base).json() == kept, "the canvas did not survive the failed reads"


def test_export_and_import_say_a_canvas_they_could_not_read(api, client, harness, session, provider,
                                                            monkeypatch):
    """The two other routes that read the canvas. An export plans its shots from it and an import places
    its picture on it; over a canvas that could not be read, both are a 503 that says so, never a bare
    500, and the import writes nothing back over it."""
    tok = _cred(harness, session)
    _ok(_call(client, tok, "place", {"items": [{"text": "SHOT LIST"}]}))
    before = _element_ids(session)
    base = f"/v1/harnesses/{harness}/servers/{ENTRY_ID}/sessions/{session}"
    with monkeypatch.context() as m:
        _unreadable_scene(m, session)
        r = api.post(f"{base}/media", content=_still("png"))
        assert r.status_code == 503, f"{r.status_code}: {r.text[:300]}"
        assert r.json()["error"]["message"] == app._MEDIA_SCENE_UNREADABLE
        if media_plane.have_ffmpeg():
            e = api.post(f"{base}/export")
            assert e.status_code == 503, f"{e.status_code}: {e.text[:300]}"
    assert _element_ids(session) == before



# ══ Nano Banana 3, named through the image tool (2026-12-11) ═══════════════════════════════════════════════════════════
# generate_image takes `model` the way generate_video does: that model runs or the tool refuses, never a substitute, and
# nothing the caller typed is echoed. Nano Banana 3 sits second in both image chains, so it is reached by naming it.
VERCEL_KEY = "vck-SENTINEL-do-not-leak-6b1e2f90"
NB3 = "google/gemini-nano-banana-3"


@pytest.fixture()
def vercel_on():
    """The deployment's Vercel connection beside the two this file always has, for one test, then taken away again so no
    other test's automatic selection moves."""
    doc = [{"name": "tr", "provider": "tokenrouter", "config": {"api_key": PROVIDER_KEY, "base_url": TR}},
           {"name": "el", "provider": "elevenlabs", "config": {"api_key": ELEVEN_KEY, "base_url": EL}},
           {"name": "vc", "provider": "vercel",
            "config": {"api_key": VERCEL_KEY, "base_url": "https://ai-gateway.vercel.sh/v1"}}]
    asyncio.run(app._vault_put(app.GLOBAL_TENANT, app._INTEGRATIONS_KEY, json.dumps(doc)))
    yield
    _connect_provider()


@pytest.mark.parametrize("named", [NB3, "gemini-nano-banana-3", " GOOGLE/GEMINI-NANO-BANANA-3 "])
def test_image_named_nano_banana_3_runs_it_and_only_it(client, harness, session, provider, vercel_on, named):
    _calls.clear()
    out = _ok(_call(client, _cred(harness, session), "generate_image",
                    {"model": named, "prompt": "two people under one umbrella", "size": "768x1344"}))
    assert out["model"] == out["requested_model"] == NB3 and out["provider"] == "vercel"
    assert out["capability"] == "text_to_image" and out["media_id"]
    assert len(_calls) == 1, "one render bought, nothing else tried first"
    call = _calls[0]
    assert call["url"] == "https://ai-gateway.vercel.sh/v1/chat/completions"
    assert call["auth"] == f"Bearer {VERCEL_KEY}"
    assert call["body"]["model"] == NB3
    assert call["body"]["providerOptions"] == {"google": {"imageConfig": {"aspectRatio": "9:16"}}}
    saved = asyncio.run(app._media_job_get(out["job_id"]))
    assert saved["provider"] == "vercel" and saved["model"] == NB3


def test_image_named_nano_banana_3_edits_a_picture(client, harness, session, provider, vercel_on):
    tok = _cred(harness, session)
    face = _ok(_call(client, tok, "generate_image", {"prompt": "a face"}))
    _calls.clear()
    out = _ok(_call(client, tok, "generate_image", {"model": NB3, "prompt": "the same face as a watercolor",
                                                    "from_image": face["media_id"]}))
    assert out["capability"] == "image_to_image" and out["model"] == out["requested_model"] == NB3
    assert [c["url"] for c in _calls] == ["https://ai-gateway.vercel.sh/v1/chat/completions"]
    parts = _calls[0]["body"]["messages"][0]["content"]
    assert parts[0] == {"type": "text", "text": "the same face as a watercolor"}
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_with_no_model_named_automatic_selection_does_not_reach_nano_banana_3(client, harness, session, provider,
                                                                              vercel_on):
    _calls.clear()
    out = _ok(_call(client, _cred(harness, session), "generate_image", {"prompt": "a"}))
    assert out["model"] == "google/gemini-3.1-flash-lite-image" and "requested_model" not in out
    assert all(c["body"].get("model") != NB3 for c in _calls)


def test_an_image_model_named_for_the_wrong_input_says_which_input_it_takes(client, harness, session, provider,
                                                                           vercel_on):
    tok = _cred(harness, session)
    face = _ok(_call(client, tok, "generate_image", {"prompt": "a face"}))
    _calls.clear()
    said = _err(_call(client, tok, "generate_image", {"model": "bytedance/seedream-5.5", "prompt": "a",
                                                      "from_image": face["media_id"]}))
    assert "bytedance/seedream-5.5 makes images from text only here; it cannot start from an image." in said
    assert "The models listed for image_to_image are" in said and NB3 in said and "nothing was charged" in said
    assert _calls == []


@pytest.mark.parametrize("named", ["imagegen-9000", "wrong-vendor/gemini-nano-banana-3", "  "])
def test_an_unknown_image_model_never_buys_a_substitute_or_echoes(client, harness, session, provider, vercel_on,
                                                                   named):
    _calls.clear()
    said = _err(_call(client, _cred(harness, session), "generate_image", {"model": named, "prompt": "a"}))
    assert "The requested image model is not listed for text_to_image." in said and "nothing was charged" in said
    assert "imagegen-9000" not in said and "wrong-vendor" not in said
    assert _calls == []


def test_discovery_lists_the_image_models_with_their_price_at_the_default_size(client, harness, provider, vercel_on):
    _calls.clear()
    caps = {c["name"]: c for c in _ok(_call(client, _cred(harness, "s1"), "list_capabilities"))["capabilities"]}
    for cap, usd in (("text_to_image", 0.043), ("image_to_image", 0.045)):
        row = caps[cap]
        assert row["checked_parameters"] == {"size": "1024x1024"}
        nb3 = next(m for m in row["models"] if m["model"] == NB3)
        assert nb3["available"] is True and nb3["provider"] == "vercel" and nb3["estimated_usd_per_unit"] == usd
        assert nb3["verification"] == "verified"
        assert row["model"] != NB3, "the capability's own pick is unchanged"
    assert _calls == [], "discovery buys nothing"


def test_the_image_tool_declares_model_and_the_door_takes_it(client, harness):
    tools = {t["name"]: t for t in _rpc(client, _cred(harness, "s1"), "tools/list").json()["result"]["tools"]}
    prop = tools["generate_image"]["inputSchema"]["properties"]["model"]
    assert prop["type"] == "string" and "image_to_image" in prop["description"]
    assert "never substitutes another model" in tools["generate_image"]["description"]


# ══ GPT Image 2, named through the image tool ══════════════════════════════════════════════════════════════════════════
GI2 = "openai/gpt-image-2"


@pytest.mark.parametrize("named", [GI2, "gpt-image-2", " OPENAI/GPT-IMAGE-2 "])
def test_image_named_gpt_image_2_runs_it_and_only_it(client, harness, session, provider, vercel_on, named):
    _calls.clear()
    out = _ok(_call(client, _cred(harness, session), "generate_image",
                    {"model": named, "prompt": "two people under one umbrella", "size": "1152x2048"}))
    assert out["model"] == out["requested_model"] == GI2 and out["provider"] == "vercel"
    assert out["capability"] == "text_to_image" and out["media_id"]
    assert len(_calls) == 1, "one render bought, nothing else tried first"
    call = _calls[0]
    assert call["url"] == "https://ai-gateway.vercel.sh/v1/images/generations" and call["auth"] == f"Bearer {VERCEL_KEY}"
    assert call["body"] == {"model": GI2, "quality": "medium", "prompt": "two people under one umbrella", "n": 1,
                            "size": "1152x2048"}
    assert asyncio.run(app._media_job_get(out["job_id"]))["usd"] == 0.045, "the size's own price"


def test_image_named_gpt_image_2_edits_a_picture_as_json(client, harness, session, provider, vercel_on):
    tok = _cred(harness, session)
    face = _ok(_call(client, tok, "generate_image", {"prompt": "a face"}))
    _calls.clear()
    out = _ok(_call(client, tok, "generate_image", {"model": GI2, "prompt": "the same face as a watercolor",
                                                    "from_image": face["media_id"], "size": "1024x1536"}))
    assert out["capability"] == "image_to_image" and out["model"] == out["requested_model"] == GI2
    assert [c["url"] for c in _calls] == ["https://ai-gateway.vercel.sh/v1/images/edits"]
    body = _calls[0]["body"]
    assert body["model"] == GI2 and body["quality"] == "medium" and body["size"] == "1024x1536"
    assert base64.b64decode(body["images"][0]["image_url"].split(",", 1)[1]) == PNG_1PX


def test_a_size_gpt_image_2_does_not_take_is_refused_by_name_before_any_call(client, harness, session, provider,
                                                                           vercel_on):
    _calls.clear()
    said = _err(_call(client, _cred(harness, session), "generate_image",
                      {"model": GI2, "prompt": "a", "size": "1080x1920"}))
    assert "1152x2048" in said and "1080x1920 is none of them" in said
    assert _calls == []


def test_discovery_prices_gpt_image_2_at_the_default_size(client, harness, provider, vercel_on):
    caps = {c["name"]: c for c in _ok(_call(client, _cred(harness, "s1"), "list_capabilities"))["capabilities"]}
    for cap, usd in (("text_to_image", 0.056), ("image_to_image", 0.068)):
        row = next(m for m in caps[cap]["models"] if m["model"] == GI2)
        assert row["available"] is True and row["estimated_usd_per_unit"] == usd
        assert row["limits"]["sizes"][:3] == ["1024x1024", "1024x1536", "1536x1024"]
