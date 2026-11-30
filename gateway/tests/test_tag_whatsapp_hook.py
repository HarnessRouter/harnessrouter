"""Harness Tag's WhatsApp hook (whatsapp_console): Meta's handshake, the signature over the raw body, the account's
state, only the account's own number handed on, and 200 for every signed delivery not acted on so Meta stops
resending. An unknown account, one with no App Secret yet and a bad signature are all refused alike (403).

The fixtures and fakes are the console's tests' (test_tag_whatsapp_console.py); whatsapp_inbound.handle is a fake that
records what it was handed (its own tests are test_tag_whatsapp_inbound.py)."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import hashlib
import hmac
import json
import time

import pytest  # noqa: E402

from harness_tag import core, secret_store, whatsapp_inbound  # noqa: E402
from harness_tag import whatsapp_console as wc  # noqa: E402
from harness_tag import whatsapp_graph_api as wg  # noqa: E402
from test_tag_whatsapp_console import (  # noqa: F401,E402 — `w` is the fixture
    APP_SECRET, BSUID, HID, ORG, OWNER, PNID, TOKEN, WABA, _connected, _creds, _key, _start, error, run, w)


@pytest.fixture
def hook(w, monkeypatch):  # noqa: F811
    w.handled = []
    w.handle_fail = None

    async def handle(acct, token, payload):
        w.handled.append((acct["id"], acct["status"], token, payload))
        if w.handle_fail:
            raise w.handle_fail
    monkeypatch.setattr(whatsapp_inbound, "handle", handle)
    whatsapp_inbound.DROPS.clear()
    whatsapp_inbound._drop_logged.clear()
    wc._hook_secrets.clear()
    return w


def _delivery(pnid=PNID, *more_pnids, obj="whatsapp_business_account") -> dict:
    def change(n):
        return {"field": "messages", "value": {
            "messaging_product": "whatsapp", "metadata": {"display_phone_number": "15550100001", "phone_number_id": n},
            "messages": [{"from_user_id": BSUID, "id": f"wamid.{n}", "type": "text", "text": {"body": "hi"}}]}}
    return {"object": obj, "entry": [{"id": WABA, "changes": [change(n) for n in (pnid, *more_pnids)]}]}


def _sig(body: bytes, secret=APP_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _post(w, aid, payload=None, *, raw: bytes | None = None, secret=APP_SECRET, sig: str | None = None):  # noqa: F811
    body = raw if raw is not None else json.dumps(payload if payload is not None else _delivery()).encode()
    headers = {"content-type": "application/json", "x-hub-signature-256": sig if sig is not None else _sig(body, secret)}
    return w.c.post(f"/v1/tag/hooks/whatsapp/{aid}", content=body, headers=headers)


def _shake(w, aid, *, mode="subscribe", token=None, challenge="1158201444"):  # noqa: F811
    verify = token if token is not None else w.secrets.get(_key(aid, "wa-verify-token"), "")
    return w.c.get(f"/v1/tag/hooks/whatsapp/{aid}",
                   params={"hub.mode": mode, "hub.verify_token": verify, "hub.challenge": challenge})


# ── the handshake ────────────────────────────────────────────────────────────
def test_the_handshake_echoes_the_challenge_for_the_accounts_verify_token_only(hook):
    aid = _connected(hook)
    r = _shake(hook, aid)
    assert r.status_code == 200 and r.text == "1158201444"
    for bad in (dict(token="wrong"), dict(mode="unsubscribe"), dict(token="")):
        assert _shake(hook, aid, **bad).status_code == 403
    assert whatsapp_inbound.DROPS["bad handshake"] == 3


@pytest.mark.parametrize("challenge", ["<script>alert(1)</script>", "a b", "x" * 101, ""])
def test_a_challenge_that_isnt_a_plain_token_is_never_echoed(hook, challenge):
    aid = _connected(hook)
    r = _shake(hook, aid, challenge=challenge)
    assert r.status_code == 403 and (not challenge or challenge not in r.text)


def test_the_handshake_answers_while_paused_or_in_error_so_resume_can_set_the_callback(hook):
    aid = _connected(hook)
    for status in ("paused", "error"):
        run(core.set_account_status(aid, status))
        assert _shake(hook, aid).status_code == 200


def test_the_handshake_before_the_credentials_is_refused(hook):
    aid = _start(hook).json()["id"]
    assert _shake(hook, aid, token="").status_code == 403


def test_an_id_with_no_account_is_refused_by_the_handshake_before_a_secret_is_read(hook, monkeypatch):
    slack = run(core.create_account(org_id=ORG, owner_member=OWNER, channel="slack", external_account_id="",
                                    harness_id=HID))
    aid = _connected(hook)
    bad = _shake(hook, aid, token="wrong")

    async def boom(t, name):
        raise AssertionError("a secret was read")
    monkeypatch.setattr(secret_store, "_get", boom)
    for other in ("tacc_" + "0" * 32, "nope", slack["id"]):
        r = _shake(hook, other, token="x")
        assert (r.status_code, r.content) == (bad.status_code, bad.content) == (403, b'{"ok":false}')


# ── deliveries ───────────────────────────────────────────────────────────────
def test_a_signed_delivery_is_handed_on_with_the_token(hook):
    aid = _connected(hook)
    r = _post(hook, aid)
    assert r.status_code == 200 and r.json() == {"ok": True}
    [(got, status, token, payload)] = hook.handled
    assert (got, status, token) == (aid, "active", TOKEN) and payload == _delivery()


@pytest.mark.parametrize("how", ["other secret", "no header", "tampered", "not ascii"])
def test_a_bad_signature_is_refused_counted_and_changes_nothing(hook, how):
    aid = _connected(hook)
    body = json.dumps(_delivery()).encode()
    sig = {"other secret": _sig(body, "f" * 32), "no header": "", "tampered": _sig(body + b" "),
           "not ascii": b"sha256=" + b"\xe9" * 64}[how]          # anyone can send it: a 403, never a 500
    r = _post(hook, aid, raw=body, sig=sig)
    assert r.status_code == 403 and not hook.handled and whatsapp_inbound.DROPS["unsigned or bad signature"] == 1


def test_a_callback_pasted_by_hand_goes_live_on_the_first_signed_delivery(hook):
    aid = _start(hook).json()["id"]
    hook.fail["set_number_callback"] = error(200, wg.UNAUTHORIZED)
    assert _creds(hook, aid).json()["status"] == "connecting"
    assert _post(hook, aid, sig="sha256=00").status_code == 403
    assert run(core.get_account(aid))["status"] == "connecting"           # an unsigned one changes nothing
    assert _post(hook, aid).status_code == 200
    assert run(core.get_account(aid))["status"] == "active" and hook.handled[0][1] == "active"


def test_only_the_accounts_own_number_is_handed_on(hook):
    aid = _connected(hook)
    _post(hook, aid, _delivery(PNID, "999999"))
    [(_, _, _, payload)] = hook.handled
    assert [c["value"]["metadata"]["phone_number_id"] for c in payload["entry"][0]["changes"]] == [PNID]
    assert whatsapp_inbound.DROPS["another number"] == 1
    hook.handled.clear()
    assert _post(hook, aid, _delivery("999999")).status_code == 200 and not hook.handled   # nothing of ours


def test_a_change_without_its_number_is_not_ours(hook):
    aid = _connected(hook)
    payload = _delivery()
    del payload["entry"][0]["changes"][0]["value"]["metadata"]
    payload["entry"].append("junk")
    assert _post(hook, aid, payload).status_code == 200 and not hook.handled


def test_what_isnt_a_whatsapp_delivery_is_dropped_never_a_500(hook):
    aid = _connected(hook)
    for raw in (json.dumps(_delivery(obj="page")).encode(), b"not json", b"[1, 2]", b"[" * 100000):
        assert _post(hook, aid, raw=raw).status_code == 200
    assert not hook.handled and whatsapp_inbound.DROPS["not a WhatsApp delivery"] == 4


def test_a_paused_connection_reads_nothing_and_meta_resends_nothing(hook):
    aid = _connected(hook)
    hook.c.post(f"/v1/tag/accounts/{aid}/pause")
    assert _post(hook, aid).status_code == 200 and not hook.handled
    assert whatsapp_inbound.DROPS["paused or in error"] == 1


def test_before_the_credentials_and_for_an_unknown_account_the_answer_is_a_bad_signatures(hook, caplog):
    aid = _start(hook).json()["id"]
    first = _post(hook, aid)
    assert first.status_code == 403
    made_up = [f"tacc_{i:032x}" for i in range(1, 6)]
    with caplog.at_level("WARNING", logger="harness.tag"):
        for gone in made_up:
            r = _post(hook, gone)
            assert (r.status_code, r.content) == (first.status_code, first.content)
    assert not hook.handled
    assert whatsapp_inbound.DROPS["unsigned or bad signature"] == 1
    # ids the caller makes up leave no line and no counted kind of their own: nothing to learn them by
    assert not [r for r in caplog.records if "unknown" in r.getMessage()]


def test_a_delivery_not_handled_is_a_500_so_meta_resends_it(hook):
    aid = _connected(hook)
    hook.handle_fail = RuntimeError("boom")
    assert _post(hook, aid).status_code == 500


def test_an_unreadable_secret_asks_meta_to_resend(hook, monkeypatch):
    aid = _connected(hook)

    async def down(t, name):
        raise OSError("the store is down")
    monkeypatch.setattr(secret_store, "_get", down)
    assert _post(hook, aid).status_code == 503
    assert _shake(hook, aid, token="x").status_code == 503
    assert not hook.handled


def test_new_credentials_are_used_at_once(hook):
    aid = _connected(hook)
    assert _post(hook, aid).status_code == 200                            # the App Secret is now cached
    other = "fedcba9876543210fedcba9876543210"
    assert _creds(hook, aid, app_secret=other).status_code == 200
    assert _post(hook, aid, secret=other).status_code == 200
    assert _post(hook, aid).status_code == 403


def test_a_drop_is_logged_without_the_delivery_once_a_minute(hook, caplog):
    aid = _connected(hook)
    body = json.dumps(_delivery()).encode()
    with caplog.at_level("WARNING", logger="harness.tag"):
        for _ in range(3):
            _post(hook, aid, raw=body, sig="sha256=00")
    lines = [r.getMessage() for r in caplog.records if "whatsapp dropped" in r.getMessage()]
    assert len(lines) == 1 and "bad signature" in lines[0] and "wamid" not in caplog.text and BSUID not in caplog.text


# ── after the connection is deleted ───────────────────────────────────────────
def test_a_delivery_to_a_deleted_account_stores_nothing(hook):
    """Deleting the connection takes the account, everything that names it, its secrets and this process's cached App
    Secret: the hook finds no account first, and refuses as for any id it doesn't know."""
    aid = _connected(hook)
    run(core.decide_peer(aid, "user", "+15550100002", "allowed", OWNER, channel="whatsapp"))
    run(core.set_chat(aid, BSUID, chat_notes="prefers mornings"))
    run(core.store_message(aid, chat_id=BSUID, message_id="wamid.1", thread_key=core.DM_THREAD,
                           sender={"platform_id": BSUID, "label": "Kim"}, text="hi"))
    run(core.ensure_task(aid, BSUID, core.DM_THREAD, harness_id=HID, requester=BSUID))
    assert _post(hook, aid).status_code == 200 and len(hook.handled) == 1         # live, its App Secret now cached
    assert (aid, "wa-app-secret") in wc._hook_secrets
    assert hook.c.delete(f"/v1/tag/accounts/{aid}").json() == {"ok": True}
    assert not [v for v in hook.g.values() if aid in (v.get("id"), v.get("account_id"))]
    assert not [k for k in hook.secrets if k[1].startswith(core.secret_name(aid, ""))]
    assert not [k for k in wc._hook_secrets if k[0] == aid]                       # this process's: dropped
    before = {k: dict(v) for k, v in hook.g.items()}
    r = _post(hook, aid)
    assert r.status_code == 403 and len(hook.handled) == 1                         # nothing handed on
    assert {k: dict(v) for k, v in hook.g.items()} == before                        # nothing stored
    assert _shake(hook, aid, token="anything").status_code == 403
