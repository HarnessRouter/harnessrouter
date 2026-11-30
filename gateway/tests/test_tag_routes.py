"""Harness Tag's console API (harness_tag/routes.py): who may, connecting a Telegram bot, running the connection.

The records are the real store; Telegram, the secret store and the caller are fakes that keep what they were asked, so
a test can show a token never comes back out and a refusal sends nothing. test_tag_security.py runs the same routes
through the gateway's own sign-in and secret store."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import asyncio  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import _tag_store  # noqa: E402
from app import app  # noqa: E402
from harness_tag import console, core, telegram_console, turns  # noqa: E402
from harness_tag import telegram_bot_api as tg  # noqa: E402

ORG, OTHER_ORG = "org.acme.1a2b3c4d", "org.beta.5e6f7a8b"
OWNER, MEMBER, OUTSIDER = "olga@acme.example", "mia@acme.example", "x@beta.example"
HID = "hr_main"
TOKEN = "8123456789:AAHk3x_Zx9vQ-2b1c3d4e5f6g7h8i9j0kLmN"


def run(coro):
    return _tag_store.run(coro)


def _claims(member, org=ORG, **extra):
    """The principal the gateway resolves for a person signed in through the console (or, with via, a key)."""
    return {"org": org, "member": member, **extra}


@pytest.fixture
def w(monkeypatch, tmp_path):
    w = type("W", (), {})()
    w.g = _tag_store.install(monkeypatch, tmp_path)
    w.secrets = _tag_store.fake_secrets(monkeypatch)
    w.tg, w.claims = [], _claims(OWNER)
    w.me = {"id": 8123456789, "is_bot": True, "username": "acme_helper_bot", "can_read_all_group_messages": False}
    w.tg_fail = None
    w.harnesses = {HID: {"org": ORG, "name": "Helper", "workspace": "ws.acme"}}
    _tag_store.as_console(monkeypatch, lambda: w.claims, lambda: w.harnesses)

    async def tg_call(token, method, params=None):
        w.tg.append((method, params or {}))
        if w.tg_fail and method == w.tg_fail[0]:
            raise tg.SendError(w.tg_fail[1], method, "said no")
        if method == "getMe":
            return w.me
        if method == "getWebhookInfo":
            return {"url": "x", "pending_update_count": 0}
        if method == "sendMessage":
            return {"message_id": len(w.tg)}
        return True

    monkeypatch.setattr(tg, "call", tg_call)
    telegram_console._secrets.clear()
    w.c = TestClient(app)
    yield w


def _connect(w, **extra):
    return w.c.post(f"/v1/tag/harnesses/{HID}/telegram", json={"token": TOKEN, **extra})


def _methods(w):
    return [m for m, _ in w.tg]


# ── connecting ───────────────────────────────────────────────────────────────
def test_connect_a_bot(w):
    r = _connect(w)
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["status"] == "active" and a["bot_username"] == "@acme_helper_bot" and a["owner_member"] == OWNER
    assert a["can_manage"] is True and a["harness_id"] == HID
    assert "monthly_cap_usd" not in a["settings"] and "token" not in r.text and TOKEN not in r.text
    assert _methods(w) == ["getMe", "setWebhook", "setMyCommands"]
    hook = dict(w.tg)["setWebhook"]
    assert hook["url"] == f"https://hooks.example.test/v1/tag/hooks/telegram/{a['id']}"
    assert w.secrets[(ORG, core.secret_name(a["id"], "bot-token"))] == TOKEN
    assert w.secrets[(ORG, core.secret_name(a["id"], "webhook-secret"))] == hook["secret_token"]
    assert TOKEN not in str(w.g) and hook["secret_token"] not in str(w.g)       # in the secret store only
    b = w.c.get(f"/v1/tag/harnesses/{HID}/accounts").json()["accounts"]
    assert [x["id"] for x in b] == [a["id"]]


def test_anyone_who_reaches_the_harness_may_connect_once(w):
    """Whoever reaches the harness connects a chat app it has none of yet; a second bot for the same chat app is refused
    before Telegram is asked."""
    w.claims = _claims(MEMBER)
    r = _connect(w)
    assert r.status_code == 200 and r.json()["owner_member"] == MEMBER and r.json()["can_manage"] is True
    asked = len(w.tg)
    w.claims = _claims(OWNER)
    r = _connect(w)
    assert r.status_code == 409 and "@acme_helper_bot" in r.json()["detail"] and len(w.tg) == asked


@pytest.mark.parametrize("claims,status", [
    (_claims(OWNER, via="api_key", key_id="k1"), 403),               # an API key
    (_claims(OWNER, calibration={"inner": HID}), 403),               # a harness's own credential
    (_claims("", org=ORG), 403),                                     # no one signed in
    (_claims(OWNER, org=""), 400),
    ({}, 401)])                                                      # no credential at all
def test_only_a_person_signed_in_through_the_console(w, claims, status):
    w.claims = claims
    assert _connect(w).status_code == status and not w.tg


def test_another_orgs_harness_is_not_there(w):
    w.claims = _claims(OUTSIDER, org=OTHER_ORG)
    r = _connect(w)
    assert r.status_code == 404 and r.json()["detail"] == "That harness doesn't exist." and not w.tg


def test_refusals_say_what_to_do(w):
    r = w.c.post(f"/v1/tag/harnesses/{HID}/telegram", json={"token": "not a token at all"})
    assert r.status_code == 400 and "BotFather" in r.json()["detail"] and not w.tg
    w.tg_fail = ("getMe", tg.UNAUTHORIZED)
    r = _connect(w)
    assert r.status_code == 400 and "BotFather" in r.json()["detail"] and not w.secrets


def test_a_bot_backs_one_connection(w):
    assert _connect(w).status_code == 200
    r = _connect(w)
    assert r.status_code == 409 and "@acme_helper_bot" in r.json()["detail"]


def test_a_failed_webhook_leaves_the_connection_in_error(w):
    w.tg_fail = ("setWebhook", tg.RETRIABLE)
    r = _connect(w)
    assert r.status_code == 502 and "Telegram" in r.json()["detail"]
    acct = next(v for v in w.g.values() if v["label"] == core.ACCOUNT)
    assert acct["status"] == "error"
    w.tg_fail = None
    assert w.c.post(f"/v1/tag/accounts/{acct['id']}/resume").json()["status"] == "active"


# ── running it ───────────────────────────────────────────────────────────────
def test_the_detail_shows_live_state_and_who_waits_never_a_secret(w):
    aid = _connect(w).json()["id"]
    code = run(core.request_pairing(aid, "501", "Ana"))
    run(core.group_joined(aid, "-100123", "Ops"))
    d = w.c.get(f"/v1/tag/accounts/{aid}").json()
    assert d["live"]["token_ok"] and d["live"]["reads_all_group_messages"] is False and d["live"]["delivery"] == "ok"
    assert [p["external_id"] for p in d["pairing"]] == ["501"]
    assert [(p["external_id"], p["state"]) for p in d["groups"]] == [("-100123", "pending")]
    assert "spend" not in d and d["approvals_wait"] is None
    secret = w.secrets[(ORG, core.secret_name(aid, "webhook-secret"))]
    assert code not in str(d) and TOKEN not in str(d) and secret not in str(d) and "pairing_code_hash" not in str(d)


def test_pairing_admits_its_sender(w):
    aid = _connect(w).json()["id"]
    code = run(core.request_pairing(aid, "501", "Olga", "olga_k"))
    r = w.c.post(f"/v1/tag/accounts/{aid}/pairing", json={"code": code})
    assert r.status_code == 200 and r.json()["state"] == "allowed" and "person" not in r.json()
    told = [p for m, p in w.tg if m == "sendMessage"]
    assert told[-1]["chat_id"] == "501" and "approved" in told[-1]["text"]
    d = w.c.get(f"/v1/tag/accounts/{aid}").json()
    assert [(p["external_id"], p["username"], p["waiting_first_message"]) for p in d["people"]] == [("501", "olga_k", False)]
    assert w.c.post(f"/v1/tag/accounts/{aid}/pairing", json={"code": "ABCDEFGH"}).status_code == 400


def test_add_people_ahead_by_id_or_username(w):
    aid = _connect(w).json()["id"]
    r = w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "user", "external_id": "777", "state": "allowed"})
    assert r.status_code == 200 and r.json()["external_id"] == "777" and not r.json()["waiting_first_message"]
    r = w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "user", "external_id": "@Ana_L", "state": "allowed"})
    assert r.status_code == 200 and r.json()["external_id"] == "@ana_l" and r.json()["waiting_first_message"]
    r = w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "user", "external_id": "ana smith", "state": "allowed"})
    assert r.status_code == 400 and "Telegram user ID" in r.json()["detail"]
    d = w.c.get(f"/v1/tag/accounts/{aid}").json()
    assert sorted(p["external_id"] for p in d["people"]) == ["777", "@ana_l"]


def test_the_owner_decides_people_groups_and_reach(w):
    aid = _connect(w).json()["id"]
    code = run(core.request_pairing(aid, "777", "Adam"))
    assert w.c.post(f"/v1/tag/accounts/{aid}/pairing", json={"code": code}).status_code == 200
    r = w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "group", "external_id": "-100123", "state": "allowed"})
    assert r.status_code == 200 and r.json()["state"] == "allowed"
    assert w.c.patch(f"/v1/tag/accounts/{aid}", json={"dm_policy": "allowlist", "group_policy": "open"}).status_code == 200
    assert w.c.post(f"/v1/tag/accounts/{aid}/grants", json={"member": MEMBER}).status_code in (404, 405)


def test_settings_and_pause(w):
    aid = _connect(w).json()["id"]
    r = w.c.patch(f"/v1/tag/accounts/{aid}", json={"group_policy": "open", "history_limit": 80})
    assert r.json()["settings"]["group_policy"] == "open" and r.json()["settings"]["history_limit"] == 80
    assert w.c.patch(f"/v1/tag/accounts/{aid}", json={"monthly_cap_usd": 50}).status_code == 400   # not a setting
    assert w.c.patch(f"/v1/tag/accounts/{aid}", json={"dm_policy": "everyone"}).status_code == 400
    assert w.c.post(f"/v1/tag/accounts/{aid}/pause").json()["status"] == "paused"
    w.claims = _claims(OUTSIDER, org=OTHER_ORG)
    assert w.c.get(f"/v1/tag/accounts/{aid}").status_code == 404


def test_another_member_sees_it_all_and_changes_nothing(w):
    aid = _connect(w).json()["id"]
    run(core.request_pairing(aid, "501", "Ana"))
    assert w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "user", "external_id": "777", "state": "allowed"}).status_code == 200
    w.claims = _claims(MEMBER)
    [row] = w.c.get(f"/v1/tag/harnesses/{HID}/accounts").json()["accounts"]
    assert row["can_manage"] is False and row["owner_name"] == OWNER
    d = w.c.get(f"/v1/tag/accounts/{aid}").json()
    assert d["can_manage"] is False and d["owner_name"] == OWNER and d["live"]["token_ok"] is True
    assert [p["external_id"] for p in d["people"]] == ["777"] and [p["title"] for p in d["pairing"]] == ["Ana"]
    assert TOKEN not in str(d)
    sent = len(w.tg)
    for method, path, body in [
            ("PATCH", "", {"group_policy": "open"}), ("POST", "/pause", None), ("POST", "/resume", None),
            ("DELETE", "", None), ("POST", "/pairing", {"code": "ABCD1234"}),
            ("POST", "/peers", {"kind": "user", "external_id": "9", "state": "allowed"})]:
        r = w.c.request(method, f"/v1/tag/accounts/{aid}{path}", json=body)
        assert r.status_code == 403 and "who connected it" in r.json()["detail"], (method, path)
    assert len(w.tg) == sent and w.c.get(f"/v1/tag/accounts/{aid}").json()["status"] == "active"


def test_a_harness_out_of_reach_hides_its_connections(w):
    aid = _connect(w).json()["id"]
    w.harnesses = {}                                                 # deleted, or no longer this caller's
    assert w.c.get(f"/v1/tag/accounts/{aid}").status_code == 404
    assert w.c.get(f"/v1/tag/harnesses/{HID}/accounts").status_code == 404
    assert w.c.post(f"/v1/tag/accounts/{aid}/pause").status_code == 404


def test_disconnect_clears_everything_and_frees_the_bot(w):
    aid = _connect(w).json()["id"]
    run(core.group_joined(aid, "-1", "Ops"))
    run(core.store_message(aid, chat_id="-1", message_id="5", thread_key="x", sender={"platform_id": "1"}, text="hi"))
    run(core.ensure_task(aid, "-1", "x", harness_id=HID, requester="1"))
    assert w.c.delete(f"/v1/tag/accounts/{aid}").json() == {"ok": True}
    assert "deleteWebhook" in _methods(w)
    assert (ORG, core.secret_name(aid, "bot-token")) not in w.secrets          # deleted, not blanked
    assert (ORG, core.secret_name(aid, "webhook-secret")) not in w.secrets
    assert not [v for v in w.g.values() if aid in (v["id"], v.get("account_id"))]     # every record of it gone
    assert w.c.get(f"/v1/tag/accounts/{aid}").status_code == 404
    assert _connect(w).status_code == 200


def test_a_disconnect_whose_secrets_cannot_be_deleted_keeps_the_account_for_a_retry(w):
    aid = _connect(w).json()["id"]
    w.secrets.down = True
    r = w.c.delete(f"/v1/tag/accounts/{aid}")
    assert r.status_code == 503
    w.secrets.down = False
    assert w.c.get(f"/v1/tag/accounts/{aid}").status_code == 200          # kept: the next Disconnect deletes them
    assert (ORG, core.secret_name(aid, "bot-token")) in w.secrets
    assert w.c.delete(f"/v1/tag/accounts/{aid}").json() == {"ok": True}
    assert (ORG, core.secret_name(aid, "bot-token")) not in w.secrets and (ORG, core.secret_name(aid, "webhook-secret")) not in w.secrets
    assert w.c.get(f"/v1/tag/accounts/{aid}").status_code == 404


def _running_turn(w, aid):
    task = run(core.ensure_task(aid, "-1", "msg:1", harness_id="hr", requester="501"))
    run(core.start_turn(task["id"]))
    return task["id"]


def test_pause_and_disconnect_stop_the_turns_running(w, monkeypatch):
    stopped = []

    async def cancel(account, task):
        stopped.append(task["id"])
        return True
    monkeypatch.setattr(turns, "cancel", cancel)
    aid = _connect(w).json()["id"]
    tid = _running_turn(w, aid)
    assert w.c.post(f"/v1/tag/accounts/{aid}/pause").json()["status"] == "paused" and stopped == [tid]
    assert w.c.delete(f"/v1/tag/accounts/{aid}").json() == {"ok": True} and stopped == [tid, tid]


def test_a_disconnect_telegram_cannot_take_now_keeps_the_token_and_leaves_the_bot_paused(w):
    aid = _connect(w).json()["id"]
    w.tg_fail = ("deleteWebhook", tg.RETRIABLE)
    r = w.c.delete(f"/v1/tag/accounts/{aid}")
    assert r.status_code == 503
    assert w.c.get(f"/v1/tag/accounts/{aid}").json()["status"] == "paused"
    assert (ORG, core.secret_name(aid, "bot-token")) in w.secrets                # the only way to remove the webhook later
    w.tg_fail = ("deleteWebhook", tg.UNAUTHORIZED)                             # revoked: no webhook left to remove
    assert w.c.delete(f"/v1/tag/accounts/{aid}").json() == {"ok": True}
    assert w.c.get(f"/v1/tag/accounts/{aid}").status_code == 404


def test_the_console_is_told_how_long_messages_are_kept(w):
    aid = _connect(w).json()["id"]
    assert w.c.get(f"/v1/tag/accounts/{aid}").json()["message_keep_days"] == core.MESSAGE_KEEP_DAYS


def test_a_secret_already_gone_counts_as_deleted(w):
    aid = _connect(w).json()["id"]
    w.secrets.pop((ORG, core.secret_name(aid, "webhook-secret")), None)        # gone before the disconnect
    assert w.c.delete(f"/v1/tag/accounts/{aid}").json() == {"ok": True}
    assert (ORG, core.secret_name(aid, "bot-token")) not in w.secrets
    assert w.c.get(f"/v1/tag/accounts/{aid}").status_code == 404


@pytest.mark.parametrize("base", ["", "http://gateway.example", "ftp://gateway.example", "https://user:pw@gateway.example",
                                  "https://gateway.example/?x=1", "http://localhost:8080"])
def test_without_an_https_public_address_a_bot_is_refused_before_anything_is_made(w, monkeypatch, base):
    monkeypatch.setattr(console, "_public_base", lambda: base)
    r = _connect(w)
    assert r.status_code == 409 and "HARNESS_PUBLIC_BASE_URL" in r.json()["detail"]
    assert not w.tg and not [v for v in w.g.values() if v["label"] == core.ACCOUNT]
    monkeypatch.setattr(console, "_public_base", lambda: "https://hooks.example.test/api/harness/")
    r = _connect(w)
    assert r.status_code == 200
    hook = [c for c in w.tg if c[0] == "setWebhook"][-1]
    assert hook[1]["url"] == f"https://hooks.example.test/api/harness/v1/tag/hooks/telegram/{r.json()['id']}"


def test_a_local_http_address_is_for_tests_only(w, monkeypatch):
    monkeypatch.setattr(console, "_public_base", lambda: "http://localhost:3000/api/harness")
    assert _connect(w).status_code == 409
    monkeypatch.setattr(console, "ALLOW_LOCAL_HTTP", True)
    assert _connect(w).status_code == 200
