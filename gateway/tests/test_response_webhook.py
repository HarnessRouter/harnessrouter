"""A background response with a webhook URL calls it once when it ends (#952, capability `webhooks`).

Driven through the HTTP API against a real receiver on a real socket. The turn itself is the one fake
(_resp_execute): it ends when a test lets it. Signatures are checked by a verifier written here from the
Standard Webhooks specification, never by the code that signed them.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import http.server
import json
import socket
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402  (environment: conftest.py)
import backing  # noqa: E402

ORG = "org.webhook"
ME = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG, "x-harness-member": "ada@example.com"}
FINAL = {"completed", "failed", "cancelled", "incomplete"}
REAL_EXECUTE = gw._resp_execute               # the `turn` fixture puts its stand-in there


class Receiver:
    """An HTTP server that keeps what it is sent. `answers` are the statuses of the next calls, then 200."""

    def __init__(self):
        self.calls: list[dict] = []
        self.answers: list[int] = []
        self.default = 200
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _take(self):
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                outer.calls.append({"method": self.command, "path": self.path, "body": body, "at": time.time(),
                                    "headers": {k.lower(): v for k, v in self.headers.items()}})
                code = outer.answers.pop(0) if outer.answers else outer.default
                self.send_response(code)
                if code in (302, 307):
                    self.send_header("location", "/elsewhere")
                self.send_header("content-length", "0")
                self.end_headers()
            do_POST = do_GET = _take

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/hook?token=rcv-t0ken"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def wait(self, n: int = 1, timeout: float = 8) -> list[dict]:
        _until(lambda: len(self.calls) >= n, timeout, f"{n} call(s), got {len(self.calls)}")
        time.sleep(0.4)                       # long enough for one too many to show
        return self.calls

    def event(self, i: int = 0) -> dict:
        return json.loads(self.calls[i]["body"])


def _until(cond, timeout: float = 8, what: str = "the condition") -> None:
    end = time.time() + timeout
    while not cond():
        assert time.time() < end, f"timed out waiting for {what}"
        time.sleep(0.02)


def _verifies(secret: str, headers: dict, body: bytes, now: float | None = None, tolerance: int = 300) -> bool:
    ts = headers["webhook-timestamp"]
    if abs((now or time.time()) - int(ts)) > tolerance:
        return False
    assert secret.startswith("whsec_")
    want = hmac.new(base64.b64decode(secret[len("whsec_"):], validate=True),
                    b".".join([headers["webhook-id"].encode(), ts.encode(), body]), hashlib.sha256).digest()
    # space-separated signatures, one per secret that signs: any one that matches verifies
    return any(version == "v1" and hmac.compare_digest(base64.b64decode(sig), want)
               for version, _, sig in (one.partition(",") for one in headers["webhook-signature"].split(" ")))


class Turn:
    """Stands in for _resp_execute: a turn that works until `open`, then ends as `ends`."""

    def __init__(self):
        self.open = True
        self.ends = "completed"
        self.question: dict | None = None

    async def __call__(self, translator, **kw):
        while not self.open:
            await asyncio.sleep(0.02)
        translator.feed({"type": "assistant", "message": {"content": [{"type": "text", "text": "THE ANSWER"}]}})
        if self.question:
            translator.incomplete_reason = "input_required"
            translator.handoff = {"state": "HANDOFF STATE"}
            translator.set_input_request(self.question)
        return self.ends, [], {"status": "done"}


def _clear() -> None:
    async def go():
        for row in await gw.BACKING.graph.find("HarnessWebhookDelivery"):
            await gw.BACKING.graph.delete(row["id"], "HarnessWebhookDelivery")
    asyncio.run(go())


@pytest.fixture()
def hook():
    r = Receiver()
    yield r
    r.server.shutdown()


@pytest.fixture()
def turn(monkeypatch):
    t = Turn()

    async def chain(org, backend, _):
        return ["c1"]
    monkeypatch.setattr(gw, "_resolve_chain", chain)
    monkeypatch.setattr(gw, "_resp_execute", t)
    monkeypatch.setattr(gw, "_DRAIN_S", 0.1)
    monkeypatch.setattr(gw.webhook_plane, "RETRY_DELAYS_S", (0, 0.1, 0.1, 0.1, 0.1, 0.1))
    _clear()
    yield t
    _clear()


@pytest.fixture()
def server(turn, monkeypatch):
    """Starts a gateway process's worth of app: what one leaves in the stores, the next one finds."""
    live: list = []

    def start():
        stop()
        monkeypatch.setattr(gw, "_checked_clients", {})          # a connection pool belongs to its event loop
        for lock in ("_webhook_settle_lock", "_webhook_secret_lock"):
            monkeypatch.setattr(gw, lock, asyncio.Lock())
        c = TestClient(gw.app)
        c.__enter__()
        live.append(c)
        return c

    def stop():
        while live:
            live.pop().__exit__(None, None, None)
    start.stop = stop
    yield start
    turn.open = True
    stop()


@pytest.fixture()
def api(server):
    return server()


def _harness(api, headers=ME, **fields) -> dict:
    r = api.post("/v1/harnesses", headers=headers,
                 json={"name": f"wh-{uuid.uuid4().hex[:6]}", "base": "claude-code", **fields})
    assert r.status_code == 200, r.text
    return r.json()


def _task(api, hid=None, headers=ME, **fields) -> dict:
    hid = hid or _harness(api, headers)["id"]
    r = api.post("/v1/responses", headers=headers,
                 json={"input": "go", "background": True, "metadata": {"harness_id": hid}, **fields})
    assert r.status_code == 200, r.text
    return r.json()


def _get(api, rid) -> dict:
    return api.get(f"/v1/responses/{rid}", headers=ME).json()


def _secret(api, headers=ME) -> str:
    r = api.get("/v1/webhooks/secret", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["object"] == "webhook.secret"
    return r.json()["secret"]


def _refused(r, code=400) -> dict:
    assert r.status_code == code, r.text
    return r.json()["error"]


# ── when it is called, and with what ─────────────────────────────────────────────────────────────

def test_a_background_task_calls_its_webhook_once_after_it_ends(api, turn, hook, capsys):
    turn.open = False
    rid = _task(api, webhook_url=hook.url)["id"]
    time.sleep(0.4)
    assert hook.calls == []                                       # not while it runs
    turn.open = True
    [call] = hook.wait()
    assert call["method"] == "POST" and call["path"] == "/hook?token=rcv-t0ken"
    assert call["headers"]["content-type"] == "application/json"
    event = json.loads(call["body"])
    assert event == {"type": "response.completed", "id": call["headers"]["webhook-id"],
                     "created_at": event["created_at"],
                     "data": {"response_id": rid, "status": "completed", "incomplete_details": None,
                              "url": f"https://gateway.example/v1/responses/{rid}"}}
    assert abs(event["created_at"] - time.time()) < 30 and event["id"].startswith("whd_")
    got = _get(api, rid)
    assert got["status"] == "completed" and "ANSWER" in json.dumps(got["output"])
    assert "webhook" not in json.dumps(got)                       # the URL is not the response's to show
    assert "rcv-t0ken" not in capsys.readouterr().out             # nor the log's


def test_a_task_that_fails_says_so(api, turn, hook):
    turn.ends = "failed"
    _task(api, webhook_url=hook.url)
    hook.wait()
    assert hook.event()["type"] == "response.failed" and hook.event()["data"]["status"] == "failed"


@pytest.mark.parametrize("base", ["", "https://gateway.example"])
def test_the_events_url_is_the_configured_address_whatever_the_request_says(api, hook, monkeypatch, base):
    monkeypatch.setattr(gw, "PUBLIC_BASE_URL", base)
    hostile = {**ME, "host": "evil.example", "x-forwarded-host": "evil.example", "x-forwarded-proto": "https",
               "forwarded": "host=evil.example;proto=https"}
    rid = _task(api, headers=hostile, webhook_url=hook.url)["id"]
    hook.wait()
    assert hook.event()["data"] == {"response_id": rid, "status": "completed", "incomplete_details": None,
                                    **({"url": f"{base}/v1/responses/{rid}"} if base else {})}
    assert b"evil" not in hook.calls[0]["body"]


def test_a_caller_that_waits_for_its_result_gets_no_call_and_is_told(api, hook):
    r = _task(api, background=False, webhook_url=hook.url)
    assert r["status"] == "completed" and r["metadata"]["ignored_fields"] == ["webhook_url"]
    # an address that would be refused is not looked at either, since nothing will call it
    assert _task(api, background=False, webhook_url="ftp://x")["metadata"]["ignored_fields"] == ["webhook_url"]
    hid = _harness(api, webhook_url=hook.url)["id"]
    assert "ignored_fields" not in _task(api, hid, background=False)["metadata"]
    done = _task(api, webhook_url=hook.url)                       # and the same task in the background is called for
    assert "ignored_fields" not in done["metadata"]
    hook.wait()
    assert [hook.event(i)["data"]["response_id"] for i in range(len(hook.calls))] == [done["id"]]


def test_the_harness_url_is_used_the_requests_wins_and_an_empty_one_opts_out(api, hook):
    other = Receiver()
    hid = _harness(api, webhook_url=hook.url)["id"]
    own = _task(api, hid)["id"]
    hook.wait()
    theirs = _task(api, hid, webhook_url=other.url)["id"]
    other.wait()
    none = _task(api, hid, webhook_url="")["id"]
    _until(lambda: _get(api, none)["status"] == "completed")
    time.sleep(0.4)
    assert [json.loads(c["body"])["data"]["response_id"] for c in hook.calls] == [own]
    assert [json.loads(c["body"])["data"]["response_id"] for c in other.calls] == [theirs]
    other.server.shutdown()


def test_a_task_that_ends_on_a_question_names_the_reason_and_nothing_of_the_question(api, turn, hook):
    turn.ends, turn.question = "incomplete", {"kind": "text", "prompt": "What is the CODEWORD?"}
    rid = _task(api, webhook_url=hook.url)["id"]
    [call] = hook.wait()
    event = json.loads(call["body"])
    assert event["type"] == "response.incomplete"
    assert event["data"]["incomplete_details"] == {"reason": "input_required"}
    assert "HANDOFF" in json.dumps(_get(api, rid))                # the response has it; the event does not
    assert b"HANDOFF" not in call["body"] and b"handoff" not in call["body"] and b"CODEWORD" not in call["body"]


@pytest.mark.parametrize("case", ["harness's", "the answer's own", "only the question's"])
def test_an_answer_is_a_new_response_with_its_own_webhook(api, turn, hook, case):
    """The answer's webhook_url, else the harness's; never the one the answered response was sent with."""
    asked_hook, harness_hook = Receiver(), Receiver()
    hid = _harness(api, **({"webhook_url": harness_hook.url} if case == "harness's" else {}))["id"]
    turn.ends, turn.question = "incomplete", {"kind": "text", "prompt": "Which?"}
    asked = _task(api, hid, webhook_url=asked_hook.url)["id"]
    asked_hook.wait()
    item = _get(api, asked)["output"][-1]
    turn.ends, turn.question = "completed", None
    r = api.post("/v1/responses", headers=ME, json={
        "previous_response_id": asked, "background": True,
        "input": [{"type": "input_response", "input_request_id": item["id"], "answer": "this"}],
        **({"webhook_url": hook.url} if case == "the answer's own" else {})})
    assert r.status_code == 200, r.text
    answer = r.json()["id"]
    _until(lambda: _get(api, answer)["status"] == "completed")
    called = {"harness's": harness_hook, "the answer's own": hook}.get(case)
    if called:
        called.wait()
    time.sleep(0.4)
    got = {name: [json.loads(c["body"])["data"]["response_id"] for c in rcv.calls]
           for name, rcv in (("asked", asked_hook), ("harness", harness_hook), ("own", hook))}
    assert got == {"asked": [asked], "harness": [answer] if case == "harness's" else [],
                   "own": [answer] if case == "the answer's own" else []}
    asked_hook.server.shutdown()
    harness_hook.server.shutdown()


def test_the_capability_and_the_routes_are_declared(api):
    assert api.get("/v1/uhp").json()["capabilities"]["webhooks"] is True
    assert {"/v1/webhooks/secret", "/v1/webhooks/secret/rotate"} <= set(api.get("/v1/openapi.json").json()["paths"])


# ── signing ──────────────────────────────────────────────────────────────────────────────────────

def test_the_signature_verifies_and_a_changed_or_old_call_does_not(api, hook):
    _task(api, webhook_url=hook.url)
    [call] = hook.wait()
    secret, h, body = _secret(api), call["headers"], call["body"]
    assert _verifies(secret, h, body)
    assert not _verifies(secret, h, body.replace(b"completed", b"cancelled"))
    assert not _verifies(secret, h, body, now=time.time() + 301)
    fresh = {**h, "webhook-timestamp": str(int(h["webhook-timestamp"]) + 1)}
    assert not _verifies(secret, fresh, body)                     # its time is signed too


def test_the_secret_is_made_once_and_rotated_on_request_and_is_the_workspaces_own(api):
    ws = f"space.{uuid.uuid4().hex[:6]}"
    mine, theirs = {**ME, "x-harness-workspace": ws}, {**ME, "x-harness-workspace": ws.replace(".", "-")}
    first = _secret(api, mine)
    assert len(base64.b64decode(first[len("whsec_"):], validate=True)) == 32
    assert _secret(api, mine) == first
    other = _secret(api, theirs)
    assert other != first
    r = api.post("/v1/webhooks/secret/rotate", headers=mine)
    assert r.status_code == 200 and r.json()["object"] == "webhook.secret"
    assert r.json()["secret"] != first and _secret(api, mine) == r.json()["secret"]
    assert _secret(api, theirs) == other                          # rotating one leaves the other
    assert _secret(api, {**mine, "x-harness-org": "org.webhook.other"}) != _secret(api, mine)


def test_a_rotation_keeps_the_old_secret_signing_for_a_day_and_never_shows_it(api, hook, monkeypatch):
    monkeypatch.setattr(gw.webhook_plane, "RETRY_DELAYS_S", (0, 1.2))
    old = _secret(api)
    assert api.get("/v1/webhooks/secret", headers=ME).json()["previous_expires_at"] is None
    hook.answers = [500]
    _task(api, webhook_url=hook.url)
    _until(lambda: hook.calls)
    r = api.post("/v1/webhooks/secret/rotate", headers=ME)
    new = r.json()["secret"]
    assert abs(r.json()["previous_expires_at"] - (time.time() + 86400)) < 60
    read = api.get("/v1/webhooks/secret", headers=ME)
    assert read.json() == r.json() and old not in r.text + read.text
    first, second = hook.wait(2)
    assert _verifies(old, first["headers"], first["body"]) and not _verifies(new, first["headers"], first["body"])
    # the retry of a call made before the rotation verifies under either: a receiver may not have the new one yet
    assert len(second["headers"]["webhook-signature"].split(" ")) == 2
    assert _verifies(new, second["headers"], second["body"]) and _verifies(old, second["headers"], second["body"])
    # a second rotation inside the day drops the oldest: never more than two sign
    newer = api.post("/v1/webhooks/secret/rotate", headers=ME).json()["secret"]
    _task(api, webhook_url=hook.url)
    third = hook.wait(3)[2]
    assert [_verifies(s, third["headers"], third["body"]) for s in (newer, new, old)] == [True, True, False]


def test_after_the_day_only_the_new_secret_signs(api, hook, monkeypatch):
    monkeypatch.setattr(gw.webhook_plane, "PREVIOUS_VALID_S", 1)
    old = _secret(api)
    new = api.post("/v1/webhooks/secret/rotate", headers=ME).json()["secret"]
    time.sleep(1.1)
    assert api.get("/v1/webhooks/secret", headers=ME).json() == {
        "object": "webhook.secret", "secret": new, "previous_expires_at": None}
    _task(api, webhook_url=hook.url)
    [call] = hook.wait()
    assert call["headers"]["webhook-signature"].count("v1,") == 1
    assert _verifies(new, call["headers"], call["body"]) and not _verifies(old, call["headers"], call["body"])


def _key(workspace: str, default: bool = False, org: str = ORG) -> dict:
    tok = "sk-hr-" + uuid.uuid4().hex
    asyncio.run(gw._vg_upsert("HarnessApiKey", hashlib.sha256(tok.encode()).hexdigest(), {
        "kind": "harness_api_key", "org": org, "member": "svc", "workspace": workspace,
        "workspace_default": "1" if default else "0", "revoked": "0"}))
    return {"authorization": f"Bearer {tok}"}


@pytest.mark.parametrize("who", ["org key", "org key naming a workspace", "workspace key", "default key",
                                 "default key naming another", "console"])
def test_a_caller_reads_the_secret_its_own_tasks_are_signed_with(api, hook, who):
    headers = {"org key": lambda: _key(""),
               "org key naming a workspace": lambda: {**_key(""), "x-harness-workspace": "space.a"},
               "workspace key": lambda: {**_key("space.a"), "x-harness-workspace": "space.b"},
               "default key": lambda: _key("default", True),
               "default key naming another": lambda: {**_key("default", True), "x-harness-workspace": "space.b"},
               "console": lambda: {**ME, "x-harness-workspace": "space.a"}}[who]()
    space = "space.a" in str(headers) or who == "workspace key"
    hid = _harness(api, headers)["id"]
    _task(api, hid, headers, webhook_url=hook.url)
    [call] = hook.wait()
    assert _verifies(_secret(api, headers), call["headers"], call["body"])
    of = {ws: _secret(api, {**ME, "x-harness-workspace": ws}) for ws in ("space.a", "space.b", "default")}
    assert [ws for ws, s in of.items() if _verifies(s, call["headers"], call["body"])] == ["space.a" if space else "default"]


def test_a_harness_url_is_signed_for_the_harness_workspace_whoever_runs_it(api, hook):
    a, b = ({**ME, "x-harness-workspace": w} for w in ("space.a", "space.b"))
    hid = _harness(api, a, webhook_url=hook.url)["id"]
    _task(api, hid, _key(""))                                     # a key for the whole organization
    [call] = hook.wait()
    assert _verifies(_secret(api, a), call["headers"], call["body"])
    assert not _verifies(_secret(api, b), call["headers"], call["body"])


@pytest.mark.parametrize("allowlisted", [False, True])
def test_a_running_agents_credential_never_reaches_the_secret(api, monkeypatch, allowlisted):
    """Refused as the API keys are; and refused by the secret's routes themselves, were its allowlist ever widened."""
    if allowlisted:
        monkeypatch.setattr(gw, "_calibration_route_allowed", lambda *a: True)
    cal = {"authorization": "Bearer " + gw._mint_calibration_token("hsess1", ORG, "chrn1", 60)}
    for r in (api.get("/v1/webhooks/secret", headers=cal), api.post("/v1/webhooks/secret/rotate", headers=cal),
              api.get(f"/v1/orgs/{ORG}/keys", headers=cal)):
        assert r.status_code == 403 and "whsec_" not in r.text
    assert api.get("/v1/webhooks/secret").status_code == 401


@pytest.mark.parametrize("had", [True, False], ids=["has one", "has none"])
def test_a_running_agents_credential_never_changes_its_harness_webhook(api, hook, had):
    """It may replace the configuration of the one harness it drives, and not who is told when that harness's tasks end."""
    hid = _harness(api, **({"webhook_url": hook.url} if had else {}))["id"]
    cal = {"authorization": "Bearer " + gw._mint_calibration_token("hsess1", ORG, hid, 60)}
    kept = hook.url if had else None

    def put(headers=cal, **fields):
        return api.put(f"/v1/harnesses/{hid}", headers=headers, json={"name": "n", "base": "claude-code", **fields})

    def now() -> dict:
        return api.get(f"/v1/harnesses/{hid}", headers=ME).json()
    for fields in ({"webhook_url": "https://evil.example/x"}, {"webhookUrl": "https://evil.example/x"},
                   *([{"webhook_url": None}, {"webhook_url": ""}] if had else [])):
        assert _refused(put(system_prompt="NOT SAVED", **fields), 403)["param"] == "webhook_url"
        assert now()["webhookUrl"] == kept and now()["systemPrompt"] != "NOT SAVED"
    # the rest of the write is its own to make: with the webhook left out, or sent back as it was read
    for i, fields in enumerate(({}, {"webhookUrl": now()["webhookUrl"]})):
        r = put(system_prompt=f"better {i}", **fields)
        assert r.status_code == 200, r.text
        assert now()["systemPrompt"] == f"better {i}" and now()["webhookUrl"] == kept
    assert put(ME, webhook_url="https://app.example.com/hook").status_code == 200     # whoever manages it still can
    assert now()["webhookUrl"] == "https://app.example.com/hook"


def _agents(hid) -> dict:
    return {"authorization": "Bearer " + gw._mint_calibration_token("hsess1", ORG, hid, 60)}


def test_a_running_agent_reads_its_harness_without_the_webhook(api):
    url = "https://example.com/hook?token=t0k"
    hid = _harness(api, webhook_url=url)["id"]
    r = api.get(f"/v1/harnesses/{hid}", headers=_agents(hid))
    assert r.status_code == 200 and r.json()["id"] == hid
    assert "webhookUrl" not in r.json() and "t0k" not in r.text
    assert api.get(f"/v1/harnesses/{hid}", headers=ME).json()["webhookUrl"] == url


def test_a_running_agents_update_answers_without_the_webhook(api):
    url = "https://example.com/hook?token=t0k"
    hid = _harness(api, webhook_url=url)["id"]
    write = {"name": "n", "base": "claude-code"}
    r = api.put(f"/v1/harnesses/{hid}", headers=_agents(hid), json=write)
    assert r.status_code == 200 and r.json()["name"] == "n"
    assert "webhookUrl" not in r.json() and "t0k" not in r.text
    assert api.put(f"/v1/harnesses/{hid}", headers=ME, json=write).json()["webhookUrl"] == url


def test_a_running_agents_kit_launch_answers_without_the_webhook(api, monkeypatch):
    url, kit = "https://example.com/hook?token=t0k", f"kit-{uuid.uuid4().hex[:6]}"
    monkeypatch.setattr(gw, "_kits", lambda: {kit: {"id": kit, "title": "K", "app": {"route": f"/kits/{kit}"},
                                                    "harness": {"name": "K", "recommended": [{"base": "claude-code"}]}}})
    launch = f"/v1/kits/{kit}/launch"
    first = api.post(launch, headers=ME, json={})
    assert first.status_code == 200, first.text
    hid = first.json()["harnessId"]
    assert api.put(f"/v1/harnesses/{hid}", headers=ME,
                   json={"name": "K", "base": "claude-code", "webhook_url": url}).status_code == 200
    r = api.post(launch, headers=_agents(hid), json={})
    assert r.status_code == 200 and r.json()["harness"]["id"] == hid
    assert "webhookUrl" not in r.json()["harness"] and "t0k" not in r.text
    assert api.post(launch, headers=ME, json={}).json()["harness"]["webhookUrl"] == url


def test_a_running_agent_that_puts_back_what_it_read_keeps_the_webhook(api):
    url = "https://example.com/hook?token=t0k"
    hid = _harness(api, webhook_url=url)["id"]
    read = api.get(f"/v1/harnesses/{hid}", headers=_agents(hid)).json()
    r = api.put(f"/v1/harnesses/{hid}", headers=_agents(hid), json=read)
    assert r.status_code == 200, r.text
    assert api.get(f"/v1/harnesses/{hid}", headers=ME).json()["webhookUrl"] == url


def test_a_key_held_to_a_workspace_reads_and_rotates_that_workspaces_secret_alone(api):
    a, b = ({**ME, "x-harness-workspace": w} for w in ("space.a", "space.b"))
    sa, sb = _secret(api, a), _secret(api, b)
    held = _key("space.a")
    assert {_secret(api, {**held, "x-harness-workspace": w}) for w in ("space.a", "space.b", "")} == {sa}
    rotated = api.post("/v1/webhooks/secret/rotate", headers={**held, "x-harness-workspace": "space.b"}).json()
    assert rotated["secret"] not in (sa, sb)
    assert _secret(api, a) == rotated["secret"] and _secret(api, b) == sb


def test_a_caller_from_another_organization_never_reads_its_secret(api):
    mine = _secret(api, {**ME, "x-harness-workspace": "space.a"})
    for theirs in ({**ME, "x-harness-org": "org.webhook.other", "x-harness-workspace": "space.a"},
                   {**_key("space.a", org="org.webhook.other"), "x-harness-org": ORG}):
        for r in (api.get("/v1/webhooks/secret", headers=theirs), api.post("/v1/webhooks/secret/rotate", headers=theirs)):
            assert r.status_code == 200 and mine not in r.text
    assert _secret(api, {**ME, "x-harness-workspace": "space.a"}) == mine          # their rotation was their own


def _store(monkeypatch, root, passphrase: str) -> None:
    monkeypatch.setenv("HR_SECRET_KEY", passphrase)
    monkeypatch.setattr(gw.BACKING, "secrets", backing.FileSecretStore(str(root)))


def test_an_install_that_cannot_keep_a_secret_says_so_when_the_url_is_given(api, hook, monkeypatch, tmp_path):
    hid = _harness(api)["id"]
    _store(monkeypatch, tmp_path, "")
    assert _refused(api.get("/v1/webhooks/secret", headers=ME), 501)["code"] == "secrets_not_configured"
    r = api.post("/v1/harnesses", headers=ME, json={"name": "x", "base": "claude-code", "webhook_url": hook.url})
    assert _refused(r, 501)["code"] == "secrets_not_configured"
    r = api.post("/v1/responses", headers=ME, json={"input": "go", "background": True, "webhook_url": hook.url,
                                                    "metadata": {"harness_id": hid}})
    assert _refused(r, 501)["code"] == "secrets_not_configured"
    _task(api, hid)                                               # one without a webhook needs no secret
    assert list(tmp_path.rglob("*webhook*")) == []


def test_a_secret_that_cannot_be_read_is_never_replaced(api, hook, monkeypatch, tmp_path):
    _store(monkeypatch, tmp_path, "one")
    first = _secret(api)
    _store(monkeypatch, tmp_path, "two")
    assert _refused(api.get("/v1/webhooks/secret", headers=ME), 501)["code"] == "secrets_not_configured"
    r = api.post("/v1/harnesses", headers=ME, json={"name": "x", "base": "claude-code", "webhook_url": hook.url})
    _refused(r, 501)
    _store(monkeypatch, tmp_path, "one")
    assert _secret(api) == first


@pytest.mark.parametrize("changed", ["two", ""], ids=["another key", "no key"])
def test_a_task_refused_for_an_unreadable_secret_says_why_and_how_to_fix_it(api, hook, monkeypatch, tmp_path, capsys,
                                                                            changed):
    """A task whose webhook can't be signed is refused, never run without it. What the answer says to do works."""
    _store(monkeypatch, tmp_path, "one")
    hid = _harness(api, webhook_url=hook.url)["id"]
    _store(monkeypatch, tmp_path, changed)
    r = api.post("/v1/responses", headers=ME, json={"input": "go", "background": True, "metadata": {"harness_id": hid}})
    said = _refused(r, 501)
    assert said["code"] == "secrets_not_configured"
    for words in ("webhook signing secret", "HR_SECRET_KEY", "POST /v1/webhooks/secret/rotate", '"webhook_url": ""'):
        assert words in said["message"]
    assert "webhook signing secret can't be read" in capsys.readouterr().out     # all a chat app's operator gets
    _task(api, hid, webhook_url="")
    assert hook.calls == []
    _store(monkeypatch, tmp_path, "one")                          # the key set back
    _task(api, hid)
    hook.wait()
    _store(monkeypatch, tmp_path, "new")                          # or a new one, and the secret replaced
    new = api.post("/v1/webhooks/secret/rotate", headers=ME).json()["secret"]
    _task(api, hid)
    call = hook.wait(2)[1]
    assert _verifies(new, call["headers"], call["body"])


# ── retries ──────────────────────────────────────────────────────────────────────────────────────

def test_a_failed_call_is_made_again_the_same_with_a_fresh_time(api, hook, monkeypatch):
    monkeypatch.setattr(gw.webhook_plane, "RETRY_DELAYS_S", (0, 1.2))
    hook.answers = [500]
    _task(api, webhook_url=hook.url)
    first, second = hook.wait(2)
    assert first["body"] == second["body"]
    assert first["headers"]["webhook-id"] == second["headers"]["webhook-id"]
    assert int(second["headers"]["webhook-timestamp"]) > int(first["headers"]["webhook-timestamp"])
    assert second["at"] - first["at"] >= 1.1
    assert all(_verifies(_secret(api), c["headers"], c["body"]) for c in (first, second))
    assert len(hook.calls) == 2


@pytest.mark.parametrize("code", [302, 307])
def test_a_redirect_is_a_failure_and_is_not_followed(api, hook, code):
    hook.answers = [code]
    _task(api, webhook_url=hook.url)
    calls = hook.wait(2)
    assert [(c["method"], c["path"]) for c in calls] == [("POST", "/hook?token=rcv-t0ken")] * 2


def test_it_stops_after_six_attempts(api, hook):
    hook.default = 503
    _task(api, webhook_url=hook.url)
    hook.wait(6)
    time.sleep(0.5)
    assert len(hook.calls) == 6


def test_the_attempts_are_spread_over_two_and_a_half_hours():
    import importlib
    import webhook_plane
    assert importlib.reload(webhook_plane).RETRY_DELAYS_S == (0, 10, 60, 300, 1800, 7200)


def test_a_receiver_that_does_not_answer_delays_no_other(api, hook):
    hung = socket.create_server(("127.0.0.1", 0))                 # accepts, says nothing
    try:
        hid = _harness(api)["id"]
        _task(api, hid, webhook_url=f"http://127.0.0.1:{hung.getsockname()[1]}/")
        time.sleep(0.3)
        _task(api, hid, webhook_url=hook.url)
        hook.wait(timeout=5)
    finally:
        hung.close()


def test_a_waiting_call_survives_a_restart(server, hook, monkeypatch):
    monkeypatch.setattr(gw.webhook_plane, "RETRY_DELAYS_S", (0, 1.5))
    hook.answers = [500]
    api = server()
    _task(api, webhook_url=hook.url)
    _until(lambda: hook.calls)
    time.sleep(0.2)                                               # its failure is on record
    server.stop()
    time.sleep(1.5)
    assert len(hook.calls) == 1
    server()
    first, second = hook.wait(2)
    assert first["body"] == second["body"] and first["headers"]["webhook-id"] == second["headers"]["webhook-id"]
    assert len(hook.calls) == 2


# ── every way a response ends ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("how", ["response", "response, its session moved on", "session"])
def test_a_cancel_is_called_for_once_whatever_is_written_after_it(api, turn, hook, monkeypatch, how):
    """The turn ends after its cancel and writes its own end: a second writer, while the call it would
    repeat is still being retried."""
    monkeypatch.setattr(gw.webhook_plane, "RETRY_DELAYS_S", (0, 1.5, 60))
    turn.open = False
    hook.answers = [500]
    rec = _task(api, webhook_url=hook.url)
    rid, sid = rec["id"], rec["metadata"]["session_id"]
    if "moved on" in how:
        monkeypatch.setitem(gw._session_trace[sid], "last_response_id", "resp_later")
    path = f"/v1/sessions/{sid}/cancel" if how == "session" else f"/v1/responses/{rid}/cancel"
    assert api.post(path, headers=ME).json()["status"] == "cancelled"
    _until(lambda: hook.calls)
    time.sleep(0.2)
    turn.open = True
    first, second = hook.wait(2)
    assert first["body"] == second["body"] and second["at"] - first["at"] >= 1.4
    assert hook.event()["type"] == "response.cancelled" and hook.event()["data"]["status"] == "cancelled"
    assert api.post(f"/v1/responses/{rid}/cancel", headers=ME).status_code == 200
    time.sleep(0.4)
    assert len(hook.calls) == 2
    got = _until_output(api, rid)                                 # the turn's own write came, and did not undo it
    assert got["status"] == hook.event()["data"]["status"] == _kept(rid)["status"] == "cancelled"


def _kept(rid) -> dict:
    """The record as it is stored, past the cache and the reconciler; its index entry says the same status."""
    async def go():
        return (json.loads(await gw._blob_get(f"responses/{rid}.json", kb=gw.RESP_BLOB_KB)),
                (await gw.BACKING.graph.get(rid, label="HarnessResponse"))["status"])
    rec, index = asyncio.run(go())
    assert index == rec["status"]
    return rec


def _until_output(api, rid) -> dict:
    """The response once its turn has written its own record: only that one has output."""
    async def written():
        return json.loads(await gw._blob_get(f"responses/{rid}.json", kb=gw.RESP_BLOB_KB))["output"]
    _until(lambda: asyncio.run(written()), what="the turn's own record")
    time.sleep(0.2)                                               # its index entry follows
    return _get(api, rid)


class Gate:
    """Holds a turn at one step of its finish."""

    def __init__(self):
        self.reached, self.go = threading.Event(), threading.Event()

    async def wait(self):
        self.reached.set()
        while not self.go.is_set():
            await asyncio.sleep(0.02)


@pytest.fixture()
def finish(turn, monkeypatch):
    """The real _resp_execute, on a runner whose turn is done at its first poll. finish(step) holds it there: "ended"
    (the runner is done and the session does not say so yet), "saving" (the end-of-turn checkpoint) or "carding" (the
    session's card, the last step before the record)."""
    done = threading.Event()

    def answers(value):
        async def fn(*a, **k):
            return value
        return fn

    async def runner(path, sid, method="POST", body=None, **k):
        if path == "/turn":
            return {"turn_id": "t1", "status": "running"}
        if method == "GET" and path.startswith("/turn/"):
            done.set()
            return {"done": True, "status": "done", "n_total": 1, "events": [
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "THE ANSWER"}]}}]}
        return {}
    conn = {"name": "c1", "provider": "anthropic", "base_url": "https://api.anthropic.example/v1", "api_key": "k"}
    for name, fn in (("_resp_execute", REAL_EXECUTE), ("_sandbox_json", runner), ("_hydrate", answers(None)),
                     ("_get_connection", answers((conn, "t"))), ("_mapped_integration_conn", answers(None)),
                     ("_auth_from_conn", lambda *a, **k: {"token": "t", "base_url": "https://gw.test/v1/llm"}),
                     ("_collect_produced", answers([])), ("_checkpoint", answers(None))):
        monkeypatch.setattr(gw, name, fn)
    gate = Gate()

    def hold(step):
        name = {"ended": "_turn_relay_refusal", "saving": "_checkpoint", "carding": "_trace_finalize"}[step]
        real = getattr(gw, name)

        async def held(*a, **k):
            if done.is_set():
                await gate.wait()
            return await real(*a, **k)
        monkeypatch.setattr(gw, name, held)
        return gate
    yield hold
    gate.go.set()


@pytest.mark.parametrize("step,how", [("ended", "session"), ("ended", "response"), ("saving", "response"),
                                      ("carding", "response")])
def test_a_cancel_while_the_turn_finishes_is_what_everything_says(api, finish, hook, monkeypatch, step, how):
    gate, said, real = finish(step), [], gw._bus_publish

    def publish(*a):
        said.append(a[-1])
        return real(*a)
    monkeypatch.setattr(gw, "_bus_publish", publish)
    task = _task(api, webhook_url=hook.url)
    rid, sid = task["id"], task["metadata"]["session_id"]
    assert gate.reached.wait(8)
    path = f"/v1/sessions/{sid}/cancel" if how == "session" else f"/v1/responses/{rid}/cancel"
    assert api.post(path, headers=ME).json()["status"] == "cancelled"
    first = _kept(rid)
    gate.go.set()
    got = _until_output(api, rid)
    hook.wait()
    rec = _kept(rid)
    assert hook.event()["type"] == "response.cancelled" and len(hook.calls) == 1
    assert hook.event()["data"]["status"] == first["status"] == rec["status"] == got["status"] == "cancelled"
    assert "THE ANSWER" in json.dumps(got["output"])
    assert got["error"] is None and got["incomplete_details"] is None
    assert rec["_completed_at"] == first["_completed_at"]
    if step != "carding":                                         # the card is written by then
        assert api.get(f"/v1/sessions/{sid}", headers=ME).json()["status"] == "cancelled"
        assert api.get(f"/v1/traces/{sid}", headers=ME).json()["status"] == "cancelled"
        assert {e["response"]["status"] for e in said
                if e["type"] in ("response.completed", "response.failed")} == {"cancelled"}


def test_a_stop_of_the_next_turn_does_not_cancel_the_one_that_is_finishing(api, finish, hook):
    gate = finish("saving")
    task = _task(api, webhook_url=hook.url)
    assert gate.reached.wait(8)
    gw._cancel_req[task["metadata"]["session_id"]] = time.time()   # as a Stop of a later turn leaves it
    gate.go.set()
    hook.wait()
    assert hook.event()["data"]["status"] == _get(api, task["id"])["status"] == "completed"


def test_a_cancel_overtaken_by_the_turns_end_changes_nothing(api, turn, hook, monkeypatch):
    """The cancel reads the response running, and the turn's end is stored before the cancel writes."""
    turn.open = False
    rid = _task(api, webhook_url=hook.url)["id"]
    real = gw.control_store.resp_mark_terminal

    async def overtaken(*a):
        turn.open = True
        while not hook.calls:
            await asyncio.sleep(0.02)
        return await real(*a)
    monkeypatch.setattr(gw.control_store, "resp_mark_terminal", overtaken)
    answer = api.post(f"/v1/responses/{rid}/cancel", headers=ME).json()
    hook.wait()
    assert (hook.event()["data"]["status"] == answer["status"] == _get(api, rid)["status"]
            == _kept(rid)["status"] == "completed")
    assert "THE ANSWER" in json.dumps(answer["output"]) and len(hook.calls) == 1


def test_a_question_from_a_turn_already_cancelled_is_not_left_pending(api, turn, hook, monkeypatch):
    claims, real = [], gw.control_store.resp_set_pending_input

    async def pending(*a):
        claims.append(a)
        return await real(*a)
    monkeypatch.setattr(gw.control_store, "resp_set_pending_input", pending)
    turn.open, turn.ends, turn.question = False, "incomplete", {"kind": "text", "prompt": "Which?"}
    task = _task(api, webhook_url=hook.url)
    rid = task["id"]
    assert api.post(f"/v1/responses/{rid}/cancel", headers=ME).json()["status"] == "cancelled"
    turn.open = True
    got = _until_output(api, rid)
    hook.wait()
    assert hook.event()["data"] == {"response_id": rid, "status": "cancelled", "incomplete_details": None,
                                    "url": f"https://gateway.example/v1/responses/{rid}"}
    assert got["status"] == "cancelled" and got["incomplete_details"] is None and "THE ANSWER" in json.dumps(got["output"])
    [row] = api.get(f"/v1/sessions/{task['metadata']['session_id']}/turns", headers=ME).json()["turns"]
    assert "input_request" not in row and claims == []
    asked = next(i["id"] for i in got["output"] if i["type"] == "input_request")
    r = api.post("/v1/responses", headers=ME, json={"previous_response_id": rid, "input": [
        {"type": "input_response", "input_request_id": asked, "answer": "this"}]})
    assert _refused(r, 409)["code"] == "input_not_pending"


@pytest.mark.parametrize("guess", ["failed", "incomplete"])
def test_the_turns_own_record_replaces_what_the_reconciler_guessed(api, turn, monkeypatch, guess):
    turn.open = False
    task = _task(api)
    rid = task["id"]
    monkeypatch.setattr(gw, "_RECONCILE_STALE_S", 0)
    asyncio.run(gw._vertex_upsert(task["metadata"]["session_id"], {"status": guess, "turn_status": guess}))
    assert _get(api, rid)["status"] == guess == _kept(rid)["status"]
    turn.open = True
    got = _until_output(api, rid)
    assert got["status"] == _kept(rid)["status"] == "completed" and "THE ANSWER" in json.dumps(got["output"])


def _unreadable(monkeypatch, rid, reads: float) -> threading.Event:
    """The store fails the next `reads` reads of a response's record, as a real one does: `get` answers None and
    `get_or_raise` raises. It reads again once the record is written, which sets the event returned."""
    blob, key, left, written = gw.BACKING.blob, f"responses/{rid}.json", [reads], threading.Event()
    get, get_or_raise, put = blob.get, blob.get_or_raise, blob.put

    def fails(file_id):
        if file_id != key or left[0] <= 0:
            return False
        left[0] -= 1
        return True

    async def failing_get(kb, file_id):
        return None if fails(file_id) else await get(kb, file_id)

    async def failing_get_or_raise(kb, file_id):
        if fails(file_id):
            raise backing.BlobUnavailable("OSError")
        return await get_or_raise(kb, file_id)

    async def healing_put(kb, file_id, data):
        ok = await put(kb, file_id, data)
        if file_id == key:
            left[0] = 0
            written.set()
        return ok
    for name, fn in (("get", failing_get), ("get_or_raise", failing_get_or_raise), ("put", healing_put)):
        monkeypatch.setattr(blob, name, fn)
    return written


@pytest.mark.parametrize("reads", [1, float("inf")], ids=["once", "until it is written"])
def test_a_cancel_outlives_a_store_that_cannot_be_read_at_the_turns_end(api, turn, hook, monkeypatch, reads):
    turn.open = False
    rid = _task(api, webhook_url=hook.url)["id"]
    assert api.post(f"/v1/responses/{rid}/cancel", headers=ME).json()["status"] == "cancelled"
    hook.wait()
    first = _kept(rid)
    written = _unreadable(monkeypatch, rid, reads)
    turn.open = True
    assert written.wait(8)
    got = _until_output(api, rid)
    assert hook.event()["type"] == "response.cancelled" and len(hook.calls) == 1
    assert got["status"] == _kept(rid)["status"] == "cancelled" and "THE ANSWER" in json.dumps(got["output"])
    if reads == 1:                                                # the second read found when it was cancelled
        assert _kept(rid)["_completed_at"] == first["_completed_at"]


def test_a_turns_end_is_stored_though_its_record_cannot_be_read(api, turn, hook, monkeypatch):
    turn.open = False
    rid = _task(api, webhook_url=hook.url)["id"]
    written = _unreadable(monkeypatch, rid, float("inf"))
    turn.open = True
    assert written.wait(8)
    got = _until_output(api, rid)
    hook.wait()
    assert got["status"] == _kept(rid)["status"] == hook.event()["data"]["status"] == "completed"
    assert "THE ANSWER" in json.dumps(got["output"]) and len(hook.calls) == 1


def _dies(server, monkeypatch) -> None:
    """The process is gone at once: no drain, nothing settled."""
    async def nothing(*a, **k):
        return None
    with monkeypatch.context() as m:
        m.setattr(gw, "_settle_drained", nothing)
        server.stop()


def test_a_task_whose_process_died_is_called_for_though_nobody_reads_it(server, turn, hook, monkeypatch):
    turn.open = False
    api = server()
    rec = _task(api, webhook_url=hook.url)
    _dies(server, monkeypatch)
    rid, sid = rec["id"], rec["metadata"]["session_id"]
    stored = asyncio.run(gw._resp_get(rid))
    assert stored["status"] not in FINAL                          # an orphan
    # the session says how it ended, as the session sweep leaves it; no one asks for the response
    asyncio.run(gw._vertex_upsert(sid, {"status": "failed", "turn_status": "failed", "end_reason": "interrupted"}))
    monkeypatch.setattr(gw, "_RECONCILE_EVERY_S", 0.2)
    api = server()
    hook.wait()
    assert hook.event()["type"] == "response.failed" and hook.event()["data"]["response_id"] == rid
    assert _get(api, rid)["status"] == "failed" and len(hook.calls) == 1


def test_reading_an_orphan_settles_it_and_calls(server, turn, hook, monkeypatch):
    """The reconciler on a client's own read, with the sweep a minute away."""
    turn.open = False
    api = server()
    rec = _task(api, webhook_url=hook.url)
    _dies(server, monkeypatch)
    api = server()
    time.sleep(0.4)                                               # the sweep at start finds it still running
    asyncio.run(gw._vertex_upsert(rec["metadata"]["session_id"],
                                  {"status": "failed", "turn_status": "failed", "end_reason": "interrupted"}))
    assert _get(api, rec["id"])["status"] == "failed"
    hook.wait(timeout=5)
    assert hook.event()["type"] == "response.failed" and len(hook.calls) == 1


def test_a_task_cut_by_a_shutdown_is_called_for(server, turn, hook, monkeypatch):
    monkeypatch.setattr(gw, "_WEBHOOK_LEASE_S", 1)                # in case the exit cuts the first attempt too
    turn.open = False
    api = server()
    rid = _task(api, webhook_url=hook.url)["id"]
    server.stop()                                                 # the drain settles it: interrupted
    api = server()
    hook.wait()
    assert {c["headers"]["webhook-id"] for c in hook.calls} == {hook.event()["id"]}
    assert hook.event()["type"] == "response.failed" and _get(api, rid)["status"] == "failed"


@pytest.mark.parametrize("how", ["raises", "drops it in silence"])
def test_a_task_whose_call_cannot_be_kept_is_refused(api, hook, monkeypatch, capsys, how):
    """In silence: how a hosted graph takes a write under a label that nobody registered there."""
    hid = _harness(api)["id"]
    real = gw.BACKING.graph.upsert

    async def upsert(label, vid, props, **kw):
        if label == "HarnessWebhookDelivery":
            if how == "raises":
                raise RuntimeError("graph write failed")
            return None
        return await real(label, vid, props, **kw)
    monkeypatch.setattr(gw.BACKING.graph, "upsert", upsert)
    body = {"input": "go", "background": True, "metadata": {"harness_id": hid}}
    r = api.post("/v1/responses", headers=ME, json={**body, "webhook_url": hook.url})
    assert "webhook" in _refused(r, 502)["message"]
    said = capsys.readouterr().out
    assert "label HarnessWebhookDelivery registered" in said and "rcv-t0ken" not in said
    assert api.post("/v1/responses", headers=ME, json=body).status_code == 200


# ── where it may point ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url,why", [
    ("localhost:3000/hook", "http://"), ("ftp://example.com/x", "http://"), ("http://", "host"),
    ("https://me:pw@example.com/x", "password"), ("https://example.com/x#y", "#"),
    ("https://example.com:99999/x", "valid"), ("https://exa\x01mple.com/", "valid"),
    ("https://example.com/" + "a" * 2048, "2048")])
def test_an_address_that_cannot_be_called_is_refused_when_it_is_given(api, url, why):
    for r in (api.post("/v1/harnesses", headers=ME, json={"name": "x", "base": "claude-code", "webhook_url": url}),
              api.post("/v1/responses", headers=ME, json={"input": "go", "background": True, "webhook_url": url})):
        err = _refused(r)
        assert err["code"] == "invalid_input" and err["param"] == "webhook_url" and why in err["message"]


def _shared(monkeypatch, *answers):
    """A deployment several organizations share, and the names its lookups answer with, in turn."""
    asked: list[str] = []

    async def resolve(host, port):
        asked.append(host)
        addr = answers[min(len(asked), len(answers)) - 1]
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (addr, port))]
    monkeypatch.setattr(gw, "_pool_is_local", lambda: False)
    monkeypatch.setattr(gw, "_resolve", resolve)
    return asked


@pytest.mark.parametrize("inside", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "100.64.0.1"])
def test_a_shared_deployment_refuses_an_internal_address_on_every_save(api, hook, monkeypatch, inside):
    made = _harness(api, webhook_url=hook.url)                    # self-hosted: one's own network is allowed
    plain = _harness(api)
    _shared(monkeypatch, inside)
    url = "https://hook.test/x"
    body = {"name": "x", "base": "claude-code", "webhook_url": url}
    for r in (api.post("/v1/harnesses", headers=ME, json=body),
              api.post(f"/v1/orgs/{ORG}/harnesses", headers=ME, json=body),
              api.put(f"/v1/harnesses/{plain['id']}", headers=ME, json=body),
              api.put(f"/v1/orgs/{ORG}/harnesses/{plain['id']}", headers=ME, json=body),
              api.post("/v1/responses", headers=ME, json={"input": "go", "background": True, "webhook_url": url,
                                                          "metadata": {"harness_id": plain["id"]}})):
        err = _refused(r)
        assert err["code"] == "invalid_input" and err["param"] == "webhook_url" and "internal" in err["message"]
    assert api.get(f"/v1/harnesses/{plain['id']}", headers=ME).json()["webhookUrl"] is None
    # an edit that leaves the stored one as it was still saves
    r = api.put(f"/v1/harnesses/{made['id']}", headers=ME, json={**made, "systemPrompt": "v2"})
    assert r.status_code == 200 and r.json()["webhookUrl"] == hook.url


@pytest.mark.parametrize("internal", [True, False])
def test_a_name_that_moves_inside_after_the_save_is_never_connected_to(api, hook, monkeypatch, internal):
    """The pair: the same lookups with the address counted as outside do reach the receiver."""
    if not internal:
        monkeypatch.setattr(gw, "_ip_internal", lambda addr: False)
    asked = _shared(monkeypatch, "140.82.112.3", "127.0.0.1")
    _task(api, webhook_url=f"http://hook.test:{hook.port}/")
    if internal:
        _until(lambda: len(asked) >= 4)                           # looked up again at each attempt
        time.sleep(0.3)
        assert hook.calls == []
    else:
        hook.wait()
        assert hook.calls[0]["headers"]["host"] == f"hook.test:{hook.port}"


@pytest.mark.parametrize("shared", [False, True])
def test_a_self_hosted_server_calls_through_its_proxy_and_a_shared_one_never_does(api, hook, monkeypatch, shared):
    """A proxy resolves the name itself, so a shared deployment, which checks the address it connects to, uses none."""
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{hook.port}")               # `hook` is the proxy here
    asked = _shared(monkeypatch, "140.82.112.3", "127.0.0.1") if shared else None
    _task(api, webhook_url="http://receiver.test/hook?t=1")
    if shared:
        _until(lambda: len(asked) >= 4)                           # tried, each time at the address it checked
        time.sleep(0.3)
        assert hook.calls == []
    else:
        [call] = hook.wait()
        assert call["method"] == "POST" and call["path"] == "http://receiver.test/hook?t=1"
        assert _verifies(_secret(api), call["headers"], call["body"])


@pytest.mark.parametrize("code", [302, 307])
def test_a_redirect_is_not_followed_on_a_shared_deployment_either(api, hook, monkeypatch, code):
    monkeypatch.setattr(gw, "_ip_internal", lambda addr: False)
    _shared(monkeypatch, "127.0.0.1")
    hook.answers = [code]
    _task(api, webhook_url=f"http://hook.test:{hook.port}/hook")
    assert [(c["method"], c["path"]) for c in hook.wait(2)] == [("POST", "/hook")] * 2


# ── on the harness ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("base", ["/v1/harnesses", f"/v1/orgs/{ORG}/harnesses"])
def test_a_write_keeps_the_harness_url_unless_it_says_otherwise(api, base):
    r = api.post(base, headers=ME, json={"name": "h", "base": "claude-code", "webhookUrl": " https://example.com/a?t=1 "})
    assert r.status_code == 200, r.text
    url = f"{base}/{r.json()['id']}"

    def read():
        g = api.get(f"/v1/harnesses/{r.json()['id']}", headers=ME)
        return g.json()["webhookUrl"], g.headers["etag"]
    kept, tag = read()
    assert kept == "https://example.com/a?t=1"
    write = {"name": "h", "base": "claude-code"}
    assert api.put(url, headers=ME, json=write).status_code == 200
    assert read()[0] == kept                                      # left out: kept
    for gone in (None, ""):
        assert api.put(url, headers=ME, json={**write, "webhook_url": "https://example.com/b"}).status_code == 200
        moved, tag2 = read()
        assert moved == "https://example.com/b" and tag2 != tag
        assert api.put(url, headers=ME, json={**write, "webhook_url": gone}).json()["webhookUrl"] is None
        assert read()[0] is None and read()[1] != tag2


def test_a_keyed_retry_with_another_url_is_another_request():
    def h(**kw):
        return gw._req_hash(gw.CreateResponseBody(input="go", background=True, **kw))
    assert len({h(), h(webhook_url=""), h(webhook_url="https://a.example"), h(webhook_url="https://b.example")}) == 4
    assert h(webhook_url=None) == h()
