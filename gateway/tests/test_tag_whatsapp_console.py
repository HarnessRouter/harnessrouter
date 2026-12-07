"""Harness Tag's console API for WhatsApp (harness_tag/whatsapp_console.py, and WhatsApp through the shared routes):
start with the stated use and attestation, save the credentials (the six steps in order), resume, people by phone
number, disconnect.

As the Slack console's tests: the real record store, and fakes for the Cloud API, the secret store, the caller and the
harness read that keep what they were asked, so a test can show a secret never comes back out and a refusal stores
nothing."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import asyncio  # noqa: E402
import logging  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import _tag_store  # noqa: E402
from app import app  # noqa: E402
from harness_tag import console, core, routes, whatsapp_outbound  # noqa: E402
from harness_tag import whatsapp_console as wc  # noqa: E402
from harness_tag import whatsapp_graph_api as wg  # noqa: E402

ORG = "org.acme.1a2b3c4d"
OWNER, MEMBER = "olga@acme.example", "mia@acme.example"
HID, OTHER_HID = "hr_main", "hr_other"
TOKEN = "EAAtest0000000000000000000000000000000000"
PNID, WABA = "100000000000001", "200000000000002"
APP_SECRET = "0123456789abcdef0123456789abcdef"
USE = "Answers our support team's questions about orders."
BSUID = "US.13491208655302741918"
BASE = "https://hooks.example.test"


def run(coro):
    return _tag_store.run(coro)


@pytest.fixture
def w(monkeypatch, tmp_path):
    w = type("W", (), {})()
    w.g = _tag_store.install(monkeypatch, tmp_path)
    w.secrets = _tag_store.fake_secrets(monkeypatch)
    w.calls, w.fail = [], {}
    w.claims = {"org": ORG, "member": OWNER}
    _tag_store.as_console(monkeypatch, lambda: w.claims, lambda: {
        h: {"org": ORG, "workspace": "ws.acme", "name": "Ops helper"} for h in (HID, OTHER_HID)}, base=BASE)

    def fake(name, answer=None):
        async def call(*args, **kwargs):
            w.calls.append((name, args, kwargs))
            err = w.fail.get(name)
            if err:
                raise err
            return answer
        return call

    monkeypatch.setattr(wg, "get_number", fake("get_number", wg.Number(PNID, "+1 555-010-0001", "Acme Support")))
    for name in ("subscribe_app", "set_number_callback", "clear_number_callback"):
        monkeypatch.setattr(wg, name, fake(name))
    monkeypatch.setattr(wg, "send_text", fake("send_text", "wamid.out"))
    whatsapp_outbound._tokens.clear()
    w.c = TestClient(app)
    yield w


def _start(w, hid=HID, use=USE, attested=True):
    return w.c.post(f"/v1/tag/harnesses/{hid}/whatsapp", json={"use_text": use, "attested": attested})


def _creds(w, aid, **over):
    body = {"token": TOKEN, "phone_number_id": PNID, "waba_id": WABA, "app_secret": APP_SECRET, **over}
    return w.c.post(f"/v1/tag/accounts/{aid}/whatsapp-credentials", json=body)


def _connected(w):
    aid = _start(w).json()["id"]
    r = _creds(w, aid)
    assert r.status_code == 200, r.text
    return aid


def _key(aid, name):
    return (ORG, core.secret_name(aid, name))


def called(w):
    return [n for n, _, _ in w.calls]


def error(code, kind, subcode=None, words="refused", method="set_number_callback"):
    return wg.GraphError(kind, method, f"{code}{'/' + str(subcode) if subcode else ''}: {words}", code, subcode)


# ── starting ─────────────────────────────────────────────────────────────────
def test_start_keeps_the_use_and_who_attested_and_asks_meta_nothing(w):
    r = _start(w, use="  Answers our support team's\nquestions about orders.  ")
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["channel"] == "whatsapp" and a["status"] == "connecting" and a["hook_url"] == f"{BASE}/v1/tag/hooks/whatsapp/{a['id']}"
    extra = run(core.account_extra(a["id"]))
    assert extra["use_text"] == USE and extra["attest_version"] == wc.ATTEST_VERSION
    assert extra["attested_by"] == OWNER and extra["attested_at"]
    assert not w.calls and not w.secrets


@pytest.mark.parametrize("use,attested,word", [
    (USE, False, "Confirm how"), ("too short", True, "10 to 200"), ("x" * 201, True, "10 to 200")])
def test_start_needs_the_use_and_the_attestation(w, use, attested, word):
    r = _start(w, use=use, attested=attested)
    assert r.status_code == 400 and word in r.json()["detail"]
    assert not [v for v in w.g.values() if v["label"] == core.ACCOUNT]


def test_start_twice_answers_the_same_waiting_account_with_the_new_use(w):
    first = _start(w).json()
    again = _start(w, use="Drafts replies for our sales team.").json()
    assert first["id"] == again["id"]
    assert run(core.account_extra(first["id"]))["use_text"] == "Drafts replies for our sales team."
    assert _start(w, OTHER_HID).json()["id"] != first["id"]


def test_a_harness_keeps_one_number(w):
    _connected(w)
    r = _start(w)
    assert r.status_code == 409 and "already has a WhatsApp number (+1 555-010-0001)" in r.json()["detail"]


def test_without_a_public_base_nothing_is_made(w, monkeypatch):
    monkeypatch.setattr(console, "_public_base", lambda: "")
    r = _start(w)
    assert r.status_code == 409 and "HARNESS_PUBLIC_BASE_URL" in r.json()["detail"]
    assert not [v for v in w.g.values() if v["label"] == core.ACCOUNT]


# ── the credentials ──────────────────────────────────────────────────────────
def test_credentials_go_through_the_six_steps_in_order_and_are_never_shown(w):
    aid = _start(w).json()["id"]
    r = _creds(w, aid)
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["status"] == "active" and a["bot_username"] == "+1 555-010-0001" and a["verified_name"] == "Acme Support"
    assert called(w) == ["get_number", "subscribe_app", "set_number_callback"]
    assert w.calls[0][1] == (TOKEN, PNID) and w.calls[1][1] == (TOKEN, WABA)
    url, verify = w.calls[2][1][2], w.calls[2][1][3]
    assert url == f"{BASE}/v1/tag/hooks/whatsapp/{aid}" and verify == w.secrets[_key(aid, "wa-verify-token")]
    assert w.secrets[_key(aid, "wa-token")] == TOKEN and w.secrets[_key(aid, "wa-app-secret")] == APP_SECRET
    acct = run(core.get_account(aid))
    assert acct["external_account_id"] == PNID and run(core.account_extra(aid))["waba_id"] == WABA
    detail = w.c.get(f"/v1/tag/accounts/{aid}").text
    for secret in (TOKEN, APP_SECRET, verify):
        assert secret not in a.__repr__() and secret not in detail


def test_the_secrets_are_stored_before_meta_checks_the_callback(w, monkeypatch):
    aid = _start(w).json()["id"]
    seen = {}

    async def set_cb(token, pnid, url, verify):
        seen["verify_kept"] = w.secrets.get(_key(aid, "wa-verify-token")) == verify
    monkeypatch.setattr(wg, "set_number_callback", set_cb)
    assert _creds(w, aid).status_code == 200 and seen == {"verify_kept": True}


@pytest.mark.parametrize("over,word", [
    ({"token": "has spaces in it 000000000"}, "look like a token"), ({"phone_number_id": "12ab"}, "phone number ID"),
    ({"waba_id": "../1"}, "WhatsApp Business account ID"), ({"app_secret": "not-hex-not-hex-not"}, "App Secret")])
def test_credentials_of_the_wrong_shape_are_refused_before_meta(w, over, word):
    aid = _start(w).json()["id"]
    r = _creds(w, aid, **over)
    assert r.status_code == 400 and word in r.json()["detail"]
    assert not w.calls and not w.secrets


@pytest.mark.parametrize("err,status,word", [
    (error(190, wg.UNAUTHORIZED, 463, method="get_number"), 400, "isn't valid or has expired"),
    (error(100, wg.BAD_REQUEST, 33, method="get_number"), 400, "hasn't been given the WhatsApp account"),
    (error(10, wg.UNAUTHORIZED, method="get_number"), 400, "missing the WhatsApp permissions"),
    (error(200, wg.UNAUTHORIZED, method="get_number"), 400, "missing the WhatsApp permissions"),
    (error(133010, wg.BAD_REQUEST, method="get_number"), 400, "isn't registered for the Cloud API"),
    (error(4, wg.RATE_LIMITED, method="get_number"), 429, "slow down"),
    (wg.GraphError(wg.RETRIABLE, "get_number", "HTTP 502"), 502, "didn't answer"),
    (error(100, wg.BAD_REQUEST, words="Invalid parameter", method="get_number"), 400, "Meta refused this: Invalid parameter")])
def test_a_number_meta_refuses_is_said_in_the_owners_terms_and_stores_nothing(w, err, status, word):
    aid = _start(w).json()["id"]
    w.fail["get_number"] = err
    r = _creds(w, aid)
    assert r.status_code == status and word in r.json()["detail"]
    assert not w.secrets and run(core.get_account(aid))["external_account_id"] == ""


def test_a_number_another_connection_holds_is_refused_after_meta_proves_it(w):
    aid = _start(w).json()["id"]
    assert _creds(w, aid).status_code == 200
    other = _start(w, OTHER_HID).json()["id"]
    w.calls.clear()
    r = _creds(w, other)
    assert r.status_code == 409 and r.json()["detail"] == wc.IN_USE
    assert called(w) == ["get_number"]                                    # proven to be the token's, nothing else done
    assert not [k for k in w.secrets if k[1].startswith(core.secret_name(other, ""))]


def test_new_credentials_rotate_for_the_same_number_only_and_keep_the_verify_token(w):
    aid = _connected(w)
    verify = w.secrets[_key(aid, "wa-verify-token")]
    new_token = "EAAnew00000000000000000000000000000000000"
    assert _creds(w, aid, token=new_token).status_code == 200
    assert w.secrets[_key(aid, "wa-token")] == new_token and w.secrets[_key(aid, "wa-verify-token")] == verify
    run(core.set_account_identity(aid, "999", "+1 555-010-0009"))
    r = _creds(w, aid)
    assert r.status_code == 409 and "another number" in r.json()["detail"]


def test_credentials_go_to_a_whatsapp_connection_only(w):
    acct = run(core.create_account(org_id=ORG, owner_member=OWNER, channel="slack", external_account_id="",
                                   harness_id=HID))
    assert _creds(w, acct["id"]).status_code == 404 and not w.calls


def test_a_subscription_meta_refuses_stops_before_the_callback(w):
    aid = _start(w).json()["id"]
    w.fail["subscribe_app"] = error(200, wg.UNAUTHORIZED, method="subscribe_app")
    r = _creds(w, aid)
    assert r.status_code == 400 and "permissions" in r.json()["detail"]
    assert called(w) == ["get_number", "subscribe_app"] and run(core.get_account(aid))["status"] == "connecting"


@pytest.mark.parametrize("err", [error(200, wg.UNAUTHORIZED), error(100, wg.BAD_REQUEST, words="not allowed")])
def test_a_callback_meta_wont_take_from_us_is_left_to_paste_by_hand(w, err):
    aid = _start(w).json()["id"]
    w.fail["set_number_callback"] = err
    r = _creds(w, aid)
    assert r.status_code == 200, r.text
    a = r.json()
    verify = w.secrets[_key(aid, "wa-verify-token")]
    assert a["status"] == "connecting" and a["callback"] == {"url": f"{BASE}/v1/tag/hooks/whatsapp/{aid}", "verify_token": verify}
    d = w.c.get(f"/v1/tag/accounts/{aid}").json()
    assert d["credentials_saved"] is True and d["callback"]["verify_token"] == verify


@pytest.mark.parametrize("err,status", [
    (error(2200, wg.BAD_REQUEST, words="Callback verification failed"), 502), (error(4, wg.RATE_LIMITED), 429),
    (wg.GraphError(wg.RETRIABLE, "set_number_callback", "timed out"), 502), (error(190, wg.UNAUTHORIZED), 400)])
def test_a_callback_refused_for_a_reason_of_ours_or_a_moment_is_an_error_not_a_paste(w, err, status):
    aid = _start(w).json()["id"]
    w.fail["set_number_callback"] = err
    r = _creds(w, aid)
    assert r.status_code == status and "callback" not in r.json()
    if err.code == 2200:
        assert "HARNESS_PUBLIC_BASE_URL" in r.json()["detail"]          # Meta couldn't reach this server's address
    assert run(core.get_account(aid))["status"] == "connecting"


# ── resume, the detail, people, disconnect ───────────────────────────────────
def test_resume_waits_for_the_credentials(w):
    aid = _start(w).json()["id"]
    w.c.post(f"/v1/tag/accounts/{aid}/pause")
    r = w.c.post(f"/v1/tag/accounts/{aid}/resume")
    assert r.status_code == 409 and "Finish connecting" in r.json()["detail"]


def test_resume_sets_the_callback_again_and_a_revoked_token_stays_in_error(w):
    aid = _connected(w)
    w.c.post(f"/v1/tag/accounts/{aid}/pause")
    w.calls.clear()
    assert w.c.post(f"/v1/tag/accounts/{aid}/resume").json()["status"] == "active"
    assert called(w) == ["set_number_callback"] and w.calls[0][1][2].endswith(f"/whatsapp/{aid}")
    run(whatsapp_outbound.token_of(run(core.get_account(aid))))
    w.c.post(f"/v1/tag/accounts/{aid}/pause")
    w.fail["set_number_callback"] = error(190, wg.UNAUTHORIZED, 460, words="Session expired")
    r = w.c.post(f"/v1/tag/accounts/{aid}/resume")
    assert r.status_code == 409 and r.json()["detail"] == wc.REVOKED and "Session expired" not in r.text
    assert w.c.get(f"/v1/tag/accounts/{aid}").json()["status"] == "error" and aid not in whatsapp_outbound._tokens
    w.fail["set_number_callback"] = wg.GraphError(wg.RETRIABLE, "set_number_callback", "timed out")
    w.c.post(f"/v1/tag/accounts/{aid}/pause")
    assert w.c.post(f"/v1/tag/accounts/{aid}/resume").status_code == 502
    assert w.c.get(f"/v1/tag/accounts/{aid}").json()["status"] == "paused"     # Meta down: left as it was
    w.fail.clear()
    assert w.c.post(f"/v1/tag/accounts/{aid}/resume").json()["status"] == "active"


@pytest.mark.parametrize("err", [error(200, wg.UNAUTHORIZED), error(100, wg.BAD_REQUEST, words="not allowed")])
def test_resume_keeps_a_callback_pasted_by_hand(w, err):
    # a number connected the manual way: Meta wouldn't take the callback from us, so the owner pasted it in Meta.
    # Resume asks again, Meta refuses the same way, and the pasted callback still stands: resumed, not refused.
    aid = _connected(w)
    w.c.post(f"/v1/tag/accounts/{aid}/pause")
    w.fail["set_number_callback"] = err
    r = w.c.post(f"/v1/tag/accounts/{aid}/resume")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active" and w.c.get(f"/v1/tag/accounts/{aid}").json()["status"] == "active"


def test_a_refused_subscription_leaves_the_credentials_to_paste_again_not_the_callback(w):
    # the subscription failed, not the callback: after a reload the row asks for the credentials again, and never says
    # to paste a callback that was never the problem
    aid = _start(w).json()["id"]
    w.fail["subscribe_app"] = error(200, wg.UNAUTHORIZED, method="subscribe_app")
    assert _creds(w, aid).status_code == 400
    d = w.c.get(f"/v1/tag/accounts/{aid}").json()
    assert d["credentials_saved"] is False and "callback" not in d
    w.fail.clear()
    r = _creds(w, aid)                                   # pasting them again goes through
    assert r.status_code == 200, r.text and r.json()["status"] == "active"


def test_the_detail_shows_the_use_and_meta_now(w):
    aid = _connected(w)
    d = w.c.get(f"/v1/tag/accounts/{aid}").json()
    assert d["use_text"] == USE and d["attested_at"] and "callback" not in d and "credentials_saved" not in d
    assert d["live"]["token_ok"] is True and d["live"]["number"] == "+1 555-010-0001"
    assert d["live"]["verified_name"] == "Acme Support"
    w.fail["get_number"] = error(190, wg.UNAUTHORIZED, method="get_number")
    assert w.c.get(f"/v1/tag/accounts/{aid}").json()["live"]["token_ok"] is False
    w.fail["get_number"] = wg.GraphError(wg.RETRIABLE, "get_number", "timed out")
    assert w.c.get(f"/v1/tag/accounts/{aid}").json()["live"]["token_ok"] is None


def test_the_name_people_see_is_kept_on_save_and_follows_meta(w, monkeypatch):
    # the harness is told this name (turns.render), as Telegram's @username and Slack's app name; the console still
    # lists the number
    aid = _connected(w)
    assert run(core.account_extra(aid))["display_name"] == "Acme Support"
    assert run(core.get_account(aid))["account_label"] == "+1 555-010-0001"

    def meta_says(name):
        async def get_number(token, pnid):
            return wg.Number(PNID, "+1 555-010-0001", name)
        monkeypatch.setattr(wg, "get_number", get_number)

    meta_says("Acme\n  Stores " + "x" * 200)                 # renamed in Meta; one line, cut to NAME_MAX
    w.c.get(f"/v1/tag/accounts/{aid}")
    kept = run(core.account_extra(aid))["display_name"]
    assert kept.startswith("Acme Stores x") and "\n" not in kept and len(kept) == wc.NAME_MAX
    meta_says("")                                           # Meta gave none: the last one stays
    w.c.get(f"/v1/tag/accounts/{aid}")
    assert run(core.account_extra(aid))["display_name"] == kept


def test_a_name_that_cant_be_kept_never_breaks_the_page(w, monkeypatch):
    aid = _connected(w)

    async def down(account_id, **props):
        raise RuntimeError("store down")
    monkeypatch.setattr(core, "set_account_extra", down)
    monkeypatch.setattr(wg, "get_number", lambda *a: _number("Acme Stores"))
    r = w.c.get(f"/v1/tag/accounts/{aid}")
    assert r.status_code == 200 and r.json()["live"]["verified_name"] == "Acme Stores"


async def _number(name):
    return wg.Number(PNID, "+1 555-010-0001", name)


def test_people_are_added_by_phone_number(w):
    aid = _connected(w)
    r = w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "user", "external_id": "+1 (555) 010-0002", "state": "allowed"})
    assert r.status_code == 200, r.text
    assert r.json()["external_id"] == "tel:+15550100002" and r.json()["waiting_first_message"] is True
    bad = w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "user", "external_id": "@ana", "state": "allowed"})
    assert bad.status_code == 400 and "international format" in bad.json()["detail"]


def test_an_approved_pairing_is_told_on_whatsapp(w):
    aid = _connected(w)
    code = run(core.request_pairing(aid, BSUID, "Ana"))
    w.calls.clear()
    r = w.c.post(f"/v1/tag/accounts/{aid}/pairing", json={"code": code})
    assert r.status_code == 200 and r.json()["state"] == "allowed"
    [(name, args, _)] = w.calls
    assert name == "send_text" and args == (TOKEN, PNID, BSUID, routes.APPROVED)


def test_an_approval_meta_refuses_still_stands_and_is_a_warning_with_metas_code(w, caplog):
    """A process with no log set up writes WARNING and above, so a notice that never arrived must be one to be found.
    Meta's code, never the person."""
    aid = _connected(w)
    code = run(core.request_pairing(aid, BSUID, "Ana"))
    w.fail["send_text"] = error(131030, wg.BAD_REQUEST, words="Recipient phone number not in allowed list",
                                method="send_text")
    with caplog.at_level(logging.WARNING, logger="harness.tag"):
        r = w.c.post(f"/v1/tag/accounts/{aid}/pairing", json={"code": code})
    assert r.status_code == 200 and r.json()["state"] == "allowed"
    [rec] = [x for x in caplog.records if "approval not told" in x.getMessage()]
    assert rec.levelno == logging.WARNING and rec.getMessage() == "tag: approval not told: bad_request 131030"
    assert BSUID not in caplog.text
    assert w.c.get(f"/v1/tag/accounts/{aid}").json()["send_failed"]["code"] == "131030"   # and the page says so


def test_an_approval_past_the_persons_window_is_not_shown_as_refused(w):
    aid = _connected(w)
    code = run(core.request_pairing(aid, BSUID, "Ana"))
    w.fail["send_text"] = error(131047, wg.OUTSIDE_WINDOW, words="Re-engagement message", method="send_text")
    assert w.c.post(f"/v1/tag/accounts/{aid}/pairing", json={"code": code}).status_code == 200
    assert "send_failed" not in w.c.get(f"/v1/tag/accounts/{aid}").json()


# ── what the page says when Meta stops taking the number's messages ──────────────────────────────
def test_a_refused_reply_is_on_the_page_for_who_manages_it_until_one_goes(w):
    aid = _connected(w)
    assert "send_failed" not in w.c.get(f"/v1/tag/accounts/{aid}").json()
    run(whatsapp_outbound.reply_refused(aid, 131030))
    sf = w.c.get(f"/v1/tag/accounts/{aid}").json()["send_failed"]
    assert sf["code"] == "131030" and float(sf["at"]) > 0
    w.claims = {**w.claims, "member": MEMBER}                    # one who only sees it: not the channel's own part
    assert "send_failed" not in w.c.get(f"/v1/tag/accounts/{aid}").json()


def test_a_token_meta_refuses_on_a_read_puts_the_connection_in_error_at_once(w, caplog):
    # until something was sent, a dead token would only be a red line under a row that read Connected
    aid = _connected(w)
    w.fail["get_number"] = error(190, wg.UNAUTHORIZED, words="Session has expired", method="get_number")
    with caplog.at_level(logging.WARNING, logger="harness.tag"):
        d = w.c.get(f"/v1/tag/accounts/{aid}").json()
    assert d["live"]["token_ok"] is False and d["status"] == "error"          # this answer too, not the next
    assert run(core.get_account(aid))["status"] == "error" and "token refused" in caplog.text
    listed = w.c.get(f"/v1/tag/harnesses/{HID}/accounts").json()["accounts"]
    assert [a["status"] for a in listed if a["id"] == aid] == ["error"]


@pytest.mark.parametrize("err", [error(10, wg.UNAUTHORIZED, method="get_number"),
                                 error(200, wg.UNAUTHORIZED, method="get_number"),
                                 wg.GraphError(wg.RETRIABLE, "get_number", "timed out"),
                                 error(4, wg.RATE_LIMITED, method="get_number")])
def test_a_read_that_fails_for_another_reason_leaves_it_connected(w, err):
    aid = _connected(w)
    w.fail["get_number"] = err
    assert w.c.get(f"/v1/tag/accounts/{aid}").json()["status"] == "active"


def test_a_paused_connection_with_a_dead_token_stays_paused(w):
    aid = _connected(w)
    w.c.post(f"/v1/tag/accounts/{aid}/pause")
    w.fail["get_number"] = error(190, wg.UNAUTHORIZED, method="get_number")
    assert w.c.get(f"/v1/tag/accounts/{aid}").json()["status"] == "paused"


def test_disconnect_clears_the_callback_then_the_secrets_and_frees_the_number(w):
    aid = _connected(w)
    w.calls.clear()
    assert w.c.delete(f"/v1/tag/accounts/{aid}").json() == {"ok": True}
    assert called(w) == ["clear_number_callback"] and w.calls[0][1] == (TOKEN, PNID)
    assert not w.secrets and w.c.get(f"/v1/tag/accounts/{aid}").status_code == 404
    again = _start(w).json()["id"]
    assert _creds(w, again).status_code == 200


def test_disconnect_is_refused_when_meta_cant_clear_the_callback(w):
    aid = _connected(w)
    w.fail["clear_number_callback"] = wg.GraphError(wg.RETRIABLE, "clear_number_callback", "timed out")
    assert w.c.delete(f"/v1/tag/accounts/{aid}").status_code == 503
    assert w.secrets[_key(aid, "wa-token")] == TOKEN and w.c.get(f"/v1/tag/accounts/{aid}").status_code == 200


def test_disconnect_with_a_revoked_token_still_removes_our_side(w):
    aid = _connected(w)
    w.fail["clear_number_callback"] = error(190, wg.UNAUTHORIZED, method="clear_number_callback")
    assert w.c.delete(f"/v1/tag/accounts/{aid}").json() == {"ok": True}
    assert not w.secrets


def test_disconnect_before_the_credentials_asks_meta_nothing(w):
    aid = _start(w).json()["id"]
    assert w.c.delete(f"/v1/tag/accounts/{aid}").json() == {"ok": True} and not w.calls


def test_only_the_one_who_connected_it_changes_it(w):
    aid = _connected(w)
    w.claims = {**w.claims, "member": MEMBER}
    assert _creds(w, aid).status_code == 403
    assert w.c.delete(f"/v1/tag/accounts/{aid}").status_code == 403
    assert w.c.get(f"/v1/tag/accounts/{aid}").json()["can_manage"] is False


# ── what the WhatsApp row shows and offers ─────────────────────────────
def test_anyone_may_message_it_is_not_offered_on_whatsapp(w):
    r = w.c.post(f"/v1/tag/harnesses/{HID}/whatsapp", json={"use_text": USE, "attested": True,
                                                             "settings": {"dm_policy": "open"}})
    assert r.status_code == 400 and "only people you approve" in r.json()["detail"]
    aid = _connected(w)
    assert w.c.patch(f"/v1/tag/accounts/{aid}", json={"dm_policy": "open"}).status_code == 400
    assert w.c.patch(f"/v1/tag/accounts/{aid}", json={"dm_policy": "allowlist"}).json()["settings"]["dm_policy"] == "allowlist"


def test_a_persons_shared_number_is_on_the_people_list(w):
    aid = _connected(w)
    code = run(core.request_pairing(aid, BSUID, "Ana", phone="15550100002"))
    run(core.approve_pairing(aid, code, OWNER))
    w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "user", "external_id": "+1 555 010 0003", "state": "allowed"})
    people = {p["external_id"]: p for p in w.c.get(f"/v1/tag/accounts/{aid}").json()["people"]}
    assert people[BSUID]["phone"] == "+15550100002" and people[BSUID]["waiting_first_message"] is False
    assert people["tel:+15550100003"]["waiting_first_message"] is True and people["tel:+15550100003"]["phone"] == ""


def test_the_number_of_someone_blocked_is_not_added_back_and_says_how(w):
    """A block wins when a number added ahead is settled onto its sender (core._settle_username), so adding a blocked
    person's number used to show them allowed and waiting, then change nothing. Refused instead, with
    the way that works; nothing is written. Blocking by number, another number, and Allow itself are unchanged."""
    aid = _connected(w)
    code = run(core.request_pairing(aid, BSUID, "Ana", phone="15550100002"))
    run(core.approve_pairing(aid, code, OWNER))
    peers = lambda: {p["external_id"]: p["state"] for p in w.c.get(f"/v1/tag/accounts/{aid}").json()["people"]}
    add = lambda who, state="allowed": w.c.post(f"/v1/tag/accounts/{aid}/peers",
                                                json={"kind": "user", "external_id": who, "state": state})
    assert add(BSUID, "blocked").status_code == 200
    r = add("+1 555 010 0002")
    assert r.status_code == 400 and r.json()["detail"] == core.BLOCKED_NUMBER
    assert peers() == {BSUID: "blocked"}
    assert add("+1 555 010 0002", "blocked").status_code == 200           # blocking it ahead stays possible
    assert add("+1 555 010 0003").status_code == 200                      # someone else's number is added
    assert add(BSUID).json()["state"] == "allowed"                        # Allow beside them is the way back
    assert add("+1 555 010 0004").status_code == 200 and peers()[BSUID] == "allowed"
