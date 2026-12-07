"""Harness Tag's public surface, through the gateway as it is wired (app.py → harness_tag.routes.install): the real
sign-in (the console's internal key and identity headers), the real encrypted secret store, the real record store.

  1. only /v1/tag/hooks/* answers without a credential;
  2. every hook checks its platform's signature over the raw body before parsing it, constant-time, and an unknown
     account, one with no secret yet, one paused, and a bad signature get the same refusal from anyone who can't sign;
  3. secrets live in the encrypted secret store only: never in a record, a log line, an error or an answer;
  4. calls out go only to the platforms' fixed API hosts;
  5. HARNESS_PUBLIC_BASE_URL must be https to connect anything;
  6. each account's hook has a rate limit (429) and a body cap (413).
"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import ast  # noqa: E402
import hashlib  # noqa: E402
import hmac  # noqa: E402
import inspect  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
from urllib.parse import urlencode  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import _tag_store  # noqa: E402
import app as gw  # noqa: E402
from harness_tag import (console, core, hooks, secret_store, slack_console, store,  # noqa: E402
                         telegram_console, turns, whatsapp_console)
from harness_tag import slack_web_api as sl  # noqa: E402
from harness_tag import telegram_bot_api as tg  # noqa: E402
from harness_tag import whatsapp_graph_api as wg  # noqa: E402

KEY = "k-internal-for-tag"
ORG, OWNER, HID = "org.acme.1a2b3c4d", "olga@acme.example", "hr_tag_sec"
TOKEN = "8123456789:AAHk3x_Zx9vQ-2b1c3d4e5f6g7h8i9j0kLmN"
CONSOLE = {"x-harness-internal": KEY, "x-harness-org": ORG, "x-harness-member": OWNER}
run = _tag_store.run

# The HTTP contract the console is built against: every route, by method and path.
CONTRACT = {
    ("GET", "/v1/tag/harnesses/{hid}/accounts"), ("GET", "/v1/tag/accounts/{aid}"),
    ("PATCH", "/v1/tag/accounts/{aid}"), ("DELETE", "/v1/tag/accounts/{aid}"),
    ("POST", "/v1/tag/accounts/{aid}/pause"), ("POST", "/v1/tag/accounts/{aid}/resume"),
    ("POST", "/v1/tag/accounts/{aid}/pairing"), ("POST", "/v1/tag/accounts/{aid}/peers"),
    ("POST", "/v1/tag/harnesses/{hid}/telegram"), ("POST", "/v1/tag/harnesses/{hid}/slack"),
    ("POST", "/v1/tag/accounts/{aid}/slack-credentials"), ("POST", "/v1/tag/harnesses/{hid}/whatsapp"),
    ("POST", "/v1/tag/accounts/{aid}/whatsapp-credentials"),
    ("POST", "/v1/tag/hooks/telegram/{aid}"), ("POST", "/v1/tag/hooks/slack/{aid}/events"),
    ("POST", "/v1/tag/hooks/slack/{aid}/interactivity"),
    ("GET", "/v1/tag/hooks/whatsapp/{aid}"), ("POST", "/v1/tag/hooks/whatsapp/{aid}"),
}


def _tag_routes() -> set[tuple[str, str]]:
    out = set()
    for r in gw.app.routes:
        path = getattr(r, "path", "")
        if path.startswith("/v1/tag/"):
            out |= {(m, path) for m in (getattr(r, "methods", None) or ()) if m != "HEAD"}
    return out


@pytest.fixture
def g(monkeypatch, tmp_path):
    """The gateway as wired, on a record store of this test's own, with a harness of the console's organization."""
    view = _tag_store.install(monkeypatch, tmp_path)
    monkeypatch.setattr(gw, "INTERNAL_KEY", KEY)
    monkeypatch.setattr(gw, "PUBLIC_BASE_URL", "https://hooks.example.test/api/harness")
    monkeypatch.setattr(gw.control_store, "enabled", lambda: False)
    run(gw.BACKING.graph.upsert("Harness", HID, {"org": ORG, "name": "Quill", "workspace": "", "member": OWNER}))
    telegram_console._secrets.clear()
    slack_console._hook_secrets.clear()
    whatsapp_console._hook_secrets.clear()
    hooks._buckets.clear()
    calls: list = []

    async def tg_call(token, method, params=None):
        calls.append((method, params or {}))
        if method == "getMe":
            return {"id": 8123456789, "is_bot": True, "username": "acme_helper_bot"}
        if method == "getWebhookInfo":
            return {"pending_update_count": 0}
        return {"message_id": 7} if method == "sendMessage" else True
    monkeypatch.setattr(tg, "call", tg_call)
    view.tg = calls
    view.c = TestClient(gw.app)
    return view


def _connect(g):
    r = g.c.post(f"/v1/tag/harnesses/{HID}/telegram", json={"token": TOKEN}, headers=CONSOLE)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _space():
    return secret_store._space(ORG)


# ── the contract and the wiring ──────────────────────────────────────────────
def test_the_routes_are_the_contract_the_console_is_built_against():
    assert _tag_routes() == CONTRACT


def test_through_the_console_the_gateway_signs_the_person_in(g):
    aid = _connect(g)
    assert [m for m, _ in g.tg] == ["getMe", "setWebhook", "setMyCommands"]
    d = g.c.get(f"/v1/tag/accounts/{aid}", headers=CONSOLE).json()
    assert d["owner_member"] == OWNER and d["can_manage"] is True and d["harness_id"] == HID
    hook = dict(g.tg)["setWebhook"]
    assert hook["url"] == f"https://hooks.example.test/api/harness/v1/tag/hooks/telegram/{aid}"
    other = {**CONSOLE, "x-harness-member": "mia@acme.example"}
    assert g.c.get(f"/v1/tag/accounts/{aid}", headers=other).json()["can_manage"] is False
    assert g.c.post(f"/v1/tag/accounts/{aid}/pause", headers=other).status_code == 403
    assert g.c.get(f"/v1/tag/accounts/{aid}", headers={**CONSOLE, "x-harness-org": "org.other.1"}).status_code == 404


# ── 1. only the hooks answer without a credential ────────────────────────────
@pytest.mark.parametrize("auth", [{}, {"authorization": "Bearer sk-hr-not-a-key"}, {"x-harness-internal": "wrong"}])
def test_every_route_but_the_hooks_needs_a_credential(g, auth):
    aid = "tacc_" + "1" * 32
    for method, path in sorted(_tag_routes()):
        url = path.replace("{hid}", HID).replace("{aid}", aid)
        r = g.c.request(method, url, headers=auth, json={} if method in ("POST", "PATCH") else None)
        if path.startswith("/v1/tag/hooks/"):
            assert r.status_code == 403, (method, path, r.status_code)       # reached, and refused as unproven
        else:
            assert r.status_code == 401, (method, path, r.status_code)
    assert not g.tg


def test_an_api_key_cannot_manage_chat_connections(g, monkeypatch):
    async def resolve(tok):
        return {"org": ORG, "member": OWNER, "workspace": "", "workspace_default": False, "via": "api_key",
                "key_id": "k1"} if tok == "sk-hr-test" else None
    monkeypatch.setattr(gw, "_apikey_resolve", resolve)
    r = g.c.post(f"/v1/tag/harnesses/{HID}/telegram", json={"token": TOKEN}, headers={"authorization": "Bearer sk-hr-test"})
    assert r.status_code == 403 and r.json()["detail"] == console.SIGN_IN and not g.tg


# ── 2. the signature, over the raw body, before anything is parsed ───────────
def _slack_sig(secret: str, body: bytes, at: float | None = None) -> dict:
    ts = str(int(time.time() if at is None else at))
    return {"x-slack-request-timestamp": ts,
            "x-slack-signature": "v0=" + hmac.new(secret.encode(), b"v0:" + ts.encode() + b":" + body,
                                                  hashlib.sha256).hexdigest()}


def test_every_signature_check_is_constant_time():
    for fn in (tg.verify_secret, sl.verify_signature, wg.verify_signature, whatsapp_console.whatsapp_handshake):
        src = inspect.getsource(fn)
        assert "hmac.compare_digest" in src, fn.__name__
        assert not re.search(r"(secret|sig|signature|want|given|header)\s*==|==\s*(secret|sig|signature|want|given)", src)


class _NoParse:
    """A json module whose loads must never run: the hook reached the body before the signature held."""
    @staticmethod
    def loads(*a, **k):
        raise AssertionError("the body was parsed before its signature was checked")


def test_no_hook_parses_a_body_whose_signature_does_not_hold(g, monkeypatch):
    aid = _connect(g)
    for mod in (telegram_console, slack_console, whatsapp_console):
        monkeypatch.setattr(mod, "json", _NoParse)
    monkeypatch.setattr(sl, "parse_action", _NoParse.loads)
    deep = b"[" * 50_000 + b"]" * 50_000
    assert g.c.post(f"/v1/tag/hooks/telegram/{aid}", content=deep,
                    headers={"x-telegram-bot-api-secret-token": "wrong"}).status_code == 403
    slack = run(core.create_account(org_id=ORG, owner_member=OWNER, channel="slack", external_account_id="T1:U1",
                                    harness_id="hr_other"))
    run(secret_store.put(ORG, core.secret_name(slack["id"], "signing-secret"), "a" * 32))
    for kind in ("events", "interactivity"):
        r = g.c.post(f"/v1/tag/hooks/slack/{slack['id']}/{kind}", content=deep, headers=_slack_sig("b" * 32, deep))
        assert r.status_code == 403
    wa = run(core.create_account(org_id=ORG, owner_member=OWNER, channel="whatsapp", external_account_id="1001",
                                 harness_id="hr_third"))
    run(secret_store.put(ORG, core.secret_name(wa["id"], "wa-app-secret"), "c" * 32))
    assert g.c.post(f"/v1/tag/hooks/whatsapp/{wa['id']}", content=deep,
                    headers={"x-hub-signature-256": "sha256=" + "0" * 64}).status_code == 403


def test_a_slack_timestamp_more_than_five_minutes_off_is_refused():
    body, secret = b'{"type":"url_verification","challenge":"c0ffee"}', "a" * 32
    for off, ok in ((299, True), (301, False), (-299, True), (-301, False)):
        h = _slack_sig(secret, body, at=time.time() - off)
        assert sl.verify_signature(secret, h["x-slack-request-timestamp"], h["x-slack-signature"], body) is ok, off


def test_unknown_paused_and_unsigned_are_one_answer(g):
    """Nothing about which accounts exist, or what state they are in, can be learned without the platform's secret."""
    aid = _connect(g)
    body = json.dumps({"update_id": 1, "message": {"message_id": 1, "date": 1, "text": "hi",
                                                   "chat": {"id": 5, "type": "private"}, "from": {"id": 5}}}).encode()
    answers = set()
    for status in ("active", "paused"):
        run(core.set_account_status(aid, status))
        for target, secret in ((aid, "wrong"), (aid, None), ("tacc_" + "0" * 32, "wrong"), ("tacc_nope", None)):
            r = g.c.post(f"/v1/tag/hooks/telegram/{target}", content=body,
                         headers={"x-telegram-bot-api-secret-token": secret} if secret else {})
            answers.add((r.status_code, r.content))
    assert answers == {(403, b'{"ok":false}')}
    # the platform, which holds the secret, is answered 200 for a paused bot, and nothing is read
    right = run(secret_store.get(ORG, core.secret_name(aid, "webhook-secret")))
    r = g.c.post(f"/v1/tag/hooks/telegram/{aid}", content=body, headers={"x-telegram-bot-api-secret-token": right})
    assert r.status_code == 200 and not [v for v in g.values() if v["label"] == core.MESSAGE]


# ── 3. secrets: in the encrypted store only ──────────────────────────────────
def test_a_bot_token_is_kept_encrypted_and_nowhere_else(g, caplog):
    with caplog.at_level(logging.DEBUG):
        aid = _connect(g)
        detail = g.c.get(f"/v1/tag/accounts/{aid}", headers=CONSOLE).text
        listing = g.c.get(f"/v1/tag/harnesses/{HID}/accounts", headers=CONSOLE).text
    secret = run(secret_store.get(ORG, core.secret_name(aid, "webhook-secret")))
    assert run(secret_store.get(ORG, core.secret_name(aid, "bot-token"))) == TOKEN and len(secret) > 40
    records = _Path(store.path()).read_bytes()
    for value in (TOKEN, secret):
        assert value not in detail and value not in listing and value not in caplog.text
        assert value.encode() not in records
    root = _Path(gw.BACKING.secrets._root) / _space()
    files = {f.name: f.read_text() for f in root.iterdir() if f.name.startswith(core.secret_name(aid, ""))}
    assert set(files) == {core.secret_name(aid, "bot-token"), core.secret_name(aid, "webhook-secret")}
    assert all(v.startswith("hrenc1:") and TOKEN not in v and secret not in v for v in files.values())
    assert g.c.delete(f"/v1/tag/accounts/{aid}", headers=CONSOLE).json() == {"ok": True}
    assert not [f for f in root.iterdir() if f.name.startswith(core.secret_name(aid, ""))]      # erased with it


def test_a_server_that_cannot_encrypt_refuses_to_connect_before_anything_is_made(g, monkeypatch):
    monkeypatch.setattr(gw.BACKING.secrets, "_key", None)
    r = g.c.post(f"/v1/tag/harnesses/{HID}/telegram", json={"token": TOKEN}, headers=CONSOLE)
    assert r.status_code == 501 and "HR_SECRET_KEY" in r.json()["detail"]
    assert not g.tg and not [v for v in g.values() if v["label"] == core.ACCOUNT]


def test_a_refusal_never_carries_the_token(g, monkeypatch):
    async def refused(token, method, params=None):
        raise tg.SendError(tg.UNAUTHORIZED, method, "Unauthorized")
    monkeypatch.setattr(tg, "call", refused)
    r = g.c.post(f"/v1/tag/harnesses/{HID}/telegram", json={"token": TOKEN}, headers=CONSOLE)
    assert r.status_code == 400 and TOKEN not in r.text and TOKEN.split(":")[1] not in r.text


# ── 4. calls out go only to the platforms' own hosts ─────────────────────────
ALLOWED = {"api.telegram.org", "slack.com", "graph.facebook.com"}


def test_every_adapter_calls_its_fixed_host_only(monkeypatch):
    seen: list[httpx.URL] = []

    def answer(req: httpx.Request) -> httpx.Response:
        seen.append(req.url)
        if req.url.host == "api.telegram.org":
            if "/file/bot" in req.url.path:
                return httpx.Response(200, content=b"%PDF-1.4")
            res = {"file_path": "documents/a.pdf", "file_size": 8} if req.url.path.endswith("/getFile") else {"id": 1}
            return httpx.Response(200, json={"ok": True, "result": res})
        if req.url.host == "slack.com":
            return httpx.Response(200, json={"ok": True, "ts": "1.1", "team_id": "T1", "user_id": "U1", "bot_id": "B1"})
        return httpx.Response(200, json={"id": "1", "messages": [{"id": "wamid.1"}], "success": True})
    for mod in (tg, sl, wg):
        monkeypatch.setattr(mod, "_http", httpx.AsyncClient(base_url=mod.API_BASE, transport=httpx.MockTransport(answer)))

    async def go():
        await tg.get_me(TOKEN)
        await tg.send_message(TOKEN, "5", "hi")
        meta = await tg.get_file(TOKEN, "file-1")
        await tg.download_file(TOKEN, meta["file_path"])
        bot = "-".join(("xoxb", "1111111111", "2222"))
        await sl.auth_test(bot)
        await sl.post_message(bot, "C1", "hi")
        await wg.get_number("EAAtest0000000000000000000000000", "100")
        await wg.send_text("EAAtest0000000000000000000000000", "100", "15550100001", "hi")
    run(go())
    assert seen and {u.host for u in seen} <= ALLOWED and {u.scheme for u in seen} == {"https"}
    assert all(u.path.startswith("/api/") for u in seen if u.host == "slack.com")


@pytest.mark.parametrize("path", ["../../etc/passwd", "https://evil.example/x", "//evil.example/x", "a/../../b"])
def test_a_file_path_telegram_names_never_leaves_its_host(monkeypatch, path):
    seen: list = []

    def answer(req):
        seen.append(req.url)
        return httpx.Response(200, json={"ok": True, "result": {"file_path": path, "file_size": 1}})
    monkeypatch.setattr(tg, "_http", httpx.AsyncClient(base_url=tg.API_BASE, transport=httpx.MockTransport(answer)))
    with pytest.raises(tg.FileFetchError):
        run(tg.get_file(TOKEN, "file-1"))
    with pytest.raises(tg.FileFetchError):
        run(tg.download_file(TOKEN, path))
    assert {u.host for u in seen} == {"api.telegram.org"} and len(seen) == 1


def test_no_url_from_a_message_or_a_field_is_ever_fetched():
    """The adapters' only outbound address is their API_BASE; no module builds a client for another, and Slack's
    response_url (the one platform-given address a button press carries) is never used."""
    root = _Path(__file__).resolve().parents[1] / "harness_tag"
    for f in root.glob("*.py"):
        src = f.read_text()
        assert "response_url" not in src or f.name == "slack_console.py", f.name
        tree = ast.parse(src)
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "AsyncClient":
                kw = {k.arg for k in n.keywords}
                assert f.name == "turns.py" or "base_url" in kw, f.name       # turns: the gateway itself, in process
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith("https://"):
                host = re.match(r"https://([^/{]+)", n.value)
                assert not host or host.group(1) in ALLOWED or host.group(1).endswith("example.test"), (f.name, n.value)
    assert tg.API_BASE == "https://api.telegram.org" and sl.API_BASE == "https://slack.com/api"
    assert wg.API_BASE.startswith("https://graph.facebook.com/")


def test_a_turn_runs_on_this_gateway_in_process_with_its_internal_key(g):
    assert isinstance(turns._transport, httpx.ASGITransport)
    acct = {"org_id": ORG, "workspace": ""}

    async def ask(headers):
        async with turns._client(timeout=10, headers=headers) as c:
            return await c.get(f"{turns.BASE}/v1/sessions/sess_nosuch")
    assert run(ask(run(turns._headers(acct)))).status_code == 404              # signed in: the session isn't there
    assert run(ask({"x-harness-org": ORG})).status_code == 401                 # no key: no identity


# ── 5. the public address must be https ──────────────────────────────────────
@pytest.mark.parametrize("base,ok", [("", False), ("http://hooks.example.test", False),
                                     ("https://hooks.example.test", True), ("http://localhost:8080", False)])
def test_connecting_needs_an_https_public_address(g, monkeypatch, base, ok):
    monkeypatch.setattr(gw, "PUBLIC_BASE_URL", base)
    r = g.c.post(f"/v1/tag/harnesses/{HID}/telegram", json={"token": TOKEN}, headers=CONSOLE)
    if ok:
        assert r.status_code == 200
    else:
        assert r.status_code == 409 and "HARNESS_PUBLIC_BASE_URL" in r.json()["detail"] and not g.tg


# ── 6. a rate and a size per hook ────────────────────────────────────────────
def test_a_hook_over_its_rate_is_429_for_any_id(g, monkeypatch):
    monkeypatch.setattr(hooks, "RATE_BURST", 3)
    monkeypatch.setattr(hooks, "RATE_PER_S", 0.0)
    aid = _connect(g)
    for target in (aid, "tacc_" + "0" * 32):
        codes = [g.c.post(f"/v1/tag/hooks/telegram/{target}", content=b"{}").status_code for _ in range(5)]
        assert codes == [403, 403, 403, 429, 429]
    other = run(core.create_account(org_id=ORG, owner_member=OWNER, channel="whatsapp", external_account_id="",
                                    harness_id="hr_x"))
    assert g.c.get(f"/v1/tag/hooks/whatsapp/{other['id']}").status_code == 403    # each account has its own bucket


def test_the_bucket_refills_at_its_rate():
    hooks._buckets.clear()
    assert all(hooks.allow("k", now=0.0) for _ in range(hooks.RATE_BURST))
    assert not hooks.allow("k", now=0.0)
    assert hooks.allow("k", now=1.0 / hooks.RATE_PER_S)


@pytest.mark.parametrize("chunked", [False, True])
def test_a_body_over_the_cap_is_413_before_it_is_read(g, monkeypatch, chunked):
    monkeypatch.setattr(hooks, "BODY_MAX", {**hooks.BODY_MAX, "telegram": 100, "slack": 100, "whatsapp": 100})
    big = b"x" * 1000
    for path in ("telegram/tacc_" + "0" * 32, "slack/tacc_" + "0" * 32 + "/events", "whatsapp/tacc_" + "0" * 32):
        r = g.c.post(f"/v1/tag/hooks/{path}", content=iter([big[:500], big[500:]]) if chunked else big)
        assert r.status_code == 413, path


def test_the_limits_are_documented():
    doc = (_Path(__file__).resolve().parents[2] / "docs" / "harness-tag.md").read_text()
    assert f"{int(hooks.RATE_PER_S)} requests a second" in doc and f"bursts of {hooks.RATE_BURST}" in doc
    assert "1 MiB" in doc and "3 MiB" in doc
