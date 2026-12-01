"""Harness Tag's console API for Slack (harness_tag/slack_console.py, and Slack through the shared routes).

As the Telegram routes' tests: the real record store, and fakes for Slack, the secret store, the caller and the harness
read that keep what they were asked, so a test can show a secret never comes back out and a refusal stores nothing."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import asyncio  # noqa: E402
import hashlib  # noqa: E402
import hmac  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402
from urllib.parse import urlencode  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import _tag_store  # noqa: E402
from app import app  # noqa: E402
from harness_tag import console, core, hooks, routes, secret_store, slack_console, slack_inbound  # noqa: E402
from harness_tag import slack_web_api as sl  # noqa: E402

ORG = "org.acme.1a2b3c4d"
OWNER, MEMBER = "olga@acme.example", "mia@acme.example"
HID, OTHER_HID = "hr_main", "hr_other"
TOKEN = "-".join(("xoxb", "1111111111", "2222222222", "test0not0a0real0token"))   # made up, never a real token
SECRET = "8f2b1c0d9e8a7b6c5d4e3f2a1b0c9d8e"
TEAM, BOT, ANA = "T0TEAM0001", "U0BOT00001", "U0ANA00001"


def run(coro):
    return _tag_store.run(coro)


@pytest.fixture
def w(monkeypatch, tmp_path):
    w = type("W", (), {})()
    w.g = _tag_store.install(monkeypatch, tmp_path)
    w.secrets = _tag_store.fake_secrets(monkeypatch)
    w.sl, w.claims, w.sl_fail = [], {"org": ORG, "member": OWNER}, None
    w.me = {"ok": True, "team_id": TEAM, "team": "Acme", "user_id": BOT, "user": "ops_helper", "bot_id": "B0BOT00001"}
    w.harness_name = "Ops helper"
    _tag_store.as_console(monkeypatch, lambda: w.claims, lambda: {
        h: {"org": ORG, "workspace": "ws.acme", "name": w.harness_name} for h in (HID, OTHER_HID)})

    async def sl_call(token, method, params=None, *, as_json=True):
        w.sl.append((method, params or {}))
        if w.sl_fail and method == w.sl_fail[0]:
            raise sl.SendError(w.sl_fail[1], method, w.sl_fail[2] if len(w.sl_fail) > 2 else "said no")
        if method == "auth.test":
            return w.me
        if method == "users.info":
            return {"ok": True, "user": {"id": params["user"], "profile": {"display_name": "Ops helper", "real_name": ""}}}
        if method == "users.lookupByEmail":
            return {"ok": True, "user": {"id": ANA, "profile": {"display_name": "", "real_name": "Ana Lima"}}}
        if method == "chat.postMessage":
            return {"ok": True, "ts": "1.1"}
        return {"ok": True}

    monkeypatch.setattr(sl, "call", sl_call)
    slack_console._hook_secrets.clear()
    slack_inbound.DROPS.clear()
    w.c = TestClient(app)
    yield w


def _start(w, hid=HID):
    return w.c.post(f"/v1/tag/harnesses/{hid}/slack")


def _creds(w, aid, token=TOKEN, secret=SECRET):
    return w.c.post(f"/v1/tag/accounts/{aid}/slack-credentials", json={"bot_token": token, "signing_secret": secret})


def _connected(w):
    a = _start(w).json()
    assert _creds(w, a["id"]).status_code == 200
    return a["id"]


# ── starting ─────────────────────────────────────────────────────────────────
def test_start_gives_a_connecting_account_and_its_manifest(w):
    r = _start(w)
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["channel"] == "slack" and a["status"] == "connecting" and a["bot_username"] == "Ops helper"
    m = a["manifest"]
    assert m["display_information"]["name"] == "Ops helper"
    assert m["settings"]["event_subscriptions"]["request_url"].endswith(f"/v1/tag/hooks/slack/{a['id']}/events")
    assert m["settings"]["interactivity"]["request_url"].endswith(f"/v1/tag/hooks/slack/{a['id']}/interactivity")
    assert not w.sl and not w.secrets                                       # nothing asked of Slack, nothing stored


def test_start_twice_answers_the_same_waiting_account(w):
    first, again = _start(w).json(), _start(w).json()
    assert first["id"] == again["id"]
    assert _start(w, OTHER_HID).json()["id"] != first["id"]               # another harness has its own
    assert len([a for a in w.c.get(f"/v1/tag/harnesses/{HID}/accounts").json()["accounts"]]) == 1


def test_a_harness_without_a_name_cannot_start(w):
    w.harness_name = ""
    r = _start(w)
    assert r.status_code == 400 and "name" in r.json()["detail"]


def test_anyone_in_the_workspace_starts_and_the_harness_keeps_one_app(w):
    """The one waiting for credentials is answered again only to the one who started it; anyone else is told the
    harness has one, and sees it without the manifest."""
    w.claims = {**w.claims, "member": MEMBER}
    first = _start(w).json()
    assert first["owner_member"] == MEMBER and _start(w).json()["id"] == first["id"]
    w.claims = {**w.claims, "member": OWNER}
    r = _start(w)
    assert r.status_code == 409 and "already has a Slack app" in r.json()["detail"]
    d = w.c.get(f"/v1/tag/accounts/{first['id']}").json()
    assert d["can_manage"] is False and "manifest" not in d and "credentials_saved" not in d
    assert _creds(w, first["id"]).status_code == 403 and not w.secrets


# ── credentials ──────────────────────────────────────────────────────────────
def test_credentials_are_checked_stored_and_never_shown(w):
    aid = _start(w).json()["id"]
    r = _creds(w, aid)
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["status"] == "connecting" and a["bot_username"] == "Ops helper"     # live with its first signed request
    assert [m for m, _ in w.sl] == ["auth.test", "users.info"]
    assert w.secrets[(ORG, core.secret_name(aid, "bot-token"))] == TOKEN
    assert w.secrets[(ORG, core.secret_name(aid, "signing-secret"))] == SECRET
    d = w.c.get(f"/v1/tag/accounts/{aid}").json()
    assert TOKEN not in str(d) and SECRET not in str(d)
    assert d["credentials_saved"] is True and d["manifest"]["display_information"]["name"] == "Ops helper"
    assert d["live"]["token_ok"] is True and d["live"]["workspace_name"] == "Acme"
    assert d["live"]["reads_all_group_messages"] is True


@pytest.mark.parametrize("token,secret,word", [
    ("xapp-1-A0-1-abc", SECRET, "bot token"), (TOKEN, "not a secret!", "signing secret")])
def test_credentials_of_the_wrong_shape_are_refused_before_slack(w, token, secret, word):
    aid = _start(w).json()["id"]
    r = _creds(w, aid, token, secret)
    assert r.status_code == 400 and word in r.json()["detail"] and not w.sl and not w.secrets


def test_a_token_slack_refuses_stores_nothing(w):
    aid = _start(w).json()["id"]
    w.sl_fail = ("auth.test", sl.UNAUTHORIZED, "invalid_auth")
    r = _creds(w, aid)
    assert r.status_code == 400 and "OAuth & Permissions" in r.json()["detail"] and not w.secrets


def test_an_app_backs_one_connection(w):
    _connected(w)
    other = _start(w, OTHER_HID).json()["id"]
    r = _creds(w, other)
    assert r.status_code == 409 and "already connected" in r.json()["detail"]


def test_new_credentials_rotate_for_the_same_app_only(w):
    aid = _connected(w)
    assert _creds(w, aid, secret="0" * 32).status_code == 200
    assert w.secrets[(ORG, core.secret_name(aid, "signing-secret"))] == "0" * 32
    w.me = {**w.me, "user_id": "U0BOT00002"}
    r = _creds(w, aid)
    assert r.status_code == 409 and "different app" in r.json()["detail"]


def test_credentials_go_to_a_slack_connection_only(w):
    tacc = run(core.create_account(
        org_id=ORG, owner_member=OWNER, channel="telegram", external_account_id="8123456789", harness_id=HID))
    assert _creds(w, tacc["id"]).status_code == 404


# ── the shared routes, for Slack ─────────────────────────────────────────────
def test_resume_waits_for_the_credentials(w):
    aid = _start(w).json()["id"]
    assert w.c.post(f"/v1/tag/accounts/{aid}/pause").json()["status"] == "paused"
    r = w.c.post(f"/v1/tag/accounts/{aid}/resume")
    assert r.status_code == 409 and "Finish connecting" in r.json()["detail"]
    _creds(w, aid)
    assert w.c.post(f"/v1/tag/accounts/{aid}/resume").json()["status"] == "active"


def test_resume_asks_slack_and_a_removed_app_stays_in_error_with_its_fields(w):
    # the app removed in Slack: Resume must not say "Resumed" and take away the fields to fix it
    aid = _connected(w)
    run(core.set_account_status(aid, "error"))
    w.sl, w.sl_fail = [], ("auth.test", sl.UNAUTHORIZED, "token_revoked")
    r = w.c.post(f"/v1/tag/accounts/{aid}/resume")
    assert r.status_code == 409 and "install it again in Slack" in r.json()["detail"] and "token_revoked" not in r.text
    assert [m for m, _ in w.sl] == ["auth.test"] and w.c.get(f"/v1/tag/accounts/{aid}").json()["status"] == "error"
    w.c.post(f"/v1/tag/accounts/{aid}/pause")                     # paused with a dead token: Resume puts it in error
    assert w.c.post(f"/v1/tag/accounts/{aid}/resume").status_code == 409
    assert w.c.get(f"/v1/tag/accounts/{aid}").json()["status"] == "error"
    w.sl_fail = ("auth.test", sl.RETRIABLE, "fatal_error")         # Slack down: refused, and left as it was
    w.c.post(f"/v1/tag/accounts/{aid}/pause")
    assert w.c.post(f"/v1/tag/accounts/{aid}/resume").status_code == 502
    assert w.c.get(f"/v1/tag/accounts/{aid}").json()["status"] == "paused"
    w.sl_fail = None                                              # the token works: active
    assert w.c.post(f"/v1/tag/accounts/{aid}/resume").json()["status"] == "active"


def test_the_detail_of_a_live_connection_carries_no_manifest(w):
    aid = _connected(w)
    w.c.post(f"/v1/tag/accounts/{aid}/pause")
    w.c.post(f"/v1/tag/accounts/{aid}/resume")
    d = w.c.get(f"/v1/tag/accounts/{aid}").json()
    assert d["status"] == "active" and "manifest" not in d and "credentials_saved" not in d


def test_people_by_member_id_or_email(w):
    aid = _connected(w)
    r = w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "user", "external_id": "u0ana00001", "state": "allowed"})
    assert r.status_code == 200 and r.json()["external_id"] == ANA and not r.json()["waiting_first_message"]
    r = w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "user", "external_id": "ana@acme.co", "state": "blocked"})
    assert r.status_code == 200 and r.json()["external_id"] == ANA and r.json()["title"] == "Ana Lima"
    assert r.json()["state"] == "blocked"
    assert ("users.lookupByEmail", {"email": "ana@acme.co"}) in w.sl
    bad = w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "user", "external_id": "@ana", "state": "allowed"})
    assert bad.status_code == 400 and "member ID" in bad.json()["detail"]


def test_an_email_no_one_has(w):
    aid = _connected(w)
    w.sl_fail = ("users.lookupByEmail", sl.BAD_REQUEST, "users_not_found")
    r = w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "user", "external_id": "x@acme.co", "state": "allowed"})
    assert r.status_code == 400 and "No one in this Slack workspace" in r.json()["detail"]


def test_an_email_before_the_credentials(w):
    aid = _start(w).json()["id"]
    r = w.c.post(f"/v1/tag/accounts/{aid}/peers", json={"kind": "user", "external_id": "ana@acme.co", "state": "allowed"})
    assert r.status_code == 400 and "Finish connecting" in r.json()["detail"] and not w.sl


def test_an_approved_pairing_is_told_in_a_dm(w):
    aid = _connected(w)
    code = run(core.request_pairing(aid, ANA, "Ana"))
    r = w.c.post(f"/v1/tag/accounts/{aid}/pairing", json={"code": code})
    assert r.status_code == 200 and r.json()["state"] == "allowed"
    method, params = w.sl[-1]
    assert method == "chat.postMessage" and params["channel"] == ANA and params["markdown_text"] == routes.APPROVED


def test_disconnect_deletes_the_secrets_and_frees_the_app(w):
    aid = _connected(w)
    assert w.c.delete(f"/v1/tag/accounts/{aid}").json() == {"ok": True}
    assert not w.secrets
    assert w.c.get(f"/v1/tag/accounts/{aid}").status_code == 404
    again = _start(w).json()["id"]
    assert _creds(w, again).status_code == 200                           # the same app can be connected again


# ── the hooks ────────────────────────────────────────────────────────────────
def _signed(body: bytes, secret=SECRET, at=None) -> dict:
    ts = str(int(time.time() if at is None else at))
    sig = "v0=" + hmac.new(secret.encode(), b"v0:" + ts.encode() + b":" + body, hashlib.sha256).hexdigest()
    return {"x-slack-request-timestamp": ts, "x-slack-signature": sig}


def _event(w, aid, payload, *, secret=SECRET, headers=None):
    body = json.dumps(payload).encode()
    return w.c.post(f"/v1/tag/hooks/slack/{aid}/events", content=body,
                    headers={"content-type": "application/json", **(headers if headers is not None else _signed(body, secret))})


def _status(w, aid):
    return run(core.get_account(aid))["status"]


CHALLENGE = {"token": "x", "challenge": "c0ffee", "type": "url_verification"}


def _message(team=TEAM, user=ANA):
    return {"type": "event_callback", "team_id": team, "api_app_id": "A0APP00001", "event_id": "Ev01",
            "event": {"type": "message", "channel": "D0DM000001", "channel_type": "im", "user": user,
                      "text": "hi", "ts": "1700000000.000100", "team": team}}


UNINSTALL = {"type": "event_callback", "team_id": TEAM, "api_app_id": "A0APP00001", "event_id": "Ev02",
             "event": {"type": "app_uninstalled"}}


def test_a_challenge_before_the_credentials_is_refused_and_nothing_changes(w):
    """Nothing is read before a signature holds, so an unsigned challenge is refused like any unsigned request: the
    owner pastes the signing secret first, then clicks Retry in Slack, which sends the challenge signed."""
    aid = _start(w).json()["id"]
    r = _event(w, aid, CHALLENGE, headers={})
    assert r.status_code == 403 and "c0ffee" not in r.text
    assert _status(w, aid) == "connecting"


@pytest.mark.parametrize("challenge", ["<script>alert(1)</script>", "a b", "x" * 101, ""])
def test_a_signed_challenge_that_isnt_a_plain_token_is_never_echoed(w, challenge):
    aid = _connected(w)
    r = _event(w, aid, {**CHALLENGE, "challenge": challenge})
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_the_manifest_names_the_public_base_never_the_callers_host(w):
    m = w.c.post(f"/v1/tag/harnesses/{HID}/slack", json={}, headers={"host": "evil.example"}).json()["manifest"]
    assert m["settings"]["event_subscriptions"]["request_url"].startswith("https://hooks.example.test/v1/tag/hooks/slack/")
    assert "evil.example" not in json.dumps(m)


def test_without_a_public_base_connecting_is_refused_and_nothing_is_made(w, monkeypatch):
    monkeypatch.setattr(console, "_public_base", lambda: "")
    r = w.c.post(f"/v1/tag/harnesses/{HID}/slack", json={})
    assert r.status_code == 409 and "HARNESS_PUBLIC_BASE_URL" in r.json()["detail"]
    assert _start(w).status_code == 409
    monkeypatch.setattr(console, "_public_base", lambda: "https://hooks.example.test")
    assert _start(w).status_code == 200   # the refusals left no account behind holding the harness


def test_a_signed_challenge_after_the_credentials_makes_it_live(w):
    aid = _connected(w)
    r = _event(w, aid, CHALLENGE)
    assert r.status_code == 200 and r.text == "c0ffee" and _status(w, aid) == "active"


def test_a_signed_event_makes_it_live_too(w):
    aid = _connected(w)
    assert _event(w, aid, _message()).status_code == 200 and _status(w, aid) == "active"


@pytest.mark.parametrize("how", ["wrong secret", "stale", "no headers"])
def test_a_bad_signature_is_refused_and_changes_nothing(w, how):
    aid = _connected(w)
    body = json.dumps(CHALLENGE).encode()
    headers = {"wrong secret": _signed(body, "f" * 32), "stale": _signed(body, at=time.time() - 600),
               "no headers": {}}[how]
    assert _event(w, aid, CHALLENGE, headers=headers).status_code == 403
    assert _status(w, aid) == "connecting"


DEEP = b"[" * 100_000 + b"]" * 100_000        # JSON nested past the parser's depth: never a 500


def _raw(w, aid, body, headers):
    return w.c.post(f"/v1/tag/hooks/slack/{aid}/events", content=body, headers={"content-type": "application/json", **headers})


def test_a_deeply_nested_body_is_never_a_500(w):
    aid = _start(w).json()["id"]
    assert _raw(w, aid, DEEP, {}).status_code == 403                 # before the credentials: refused unread
    _creds(w, aid)
    assert _raw(w, aid, DEEP, {}).status_code == 403                 # unsigned: refused before it is read
    assert _raw(w, aid, DEEP, _signed(DEEP)).status_code == 200      # signed: read as nothing
    assert _status(w, aid) == "active"


def test_an_event_before_the_credentials_is_refused_unread(w):
    aid = _start(w).json()["id"]
    assert _event(w, aid, _message(), headers={}).status_code == 403
    assert _status(w, aid) == "connecting" and slack_inbound.DROPS["unsigned or bad signature"] == 1


def test_new_credentials_are_used_at_once(w):
    aid = _connected(w)
    assert _event(w, aid, CHALLENGE).status_code == 200              # the secret is now cached
    assert _creds(w, aid, secret="0" * 32).status_code == 200
    assert _event(w, aid, CHALLENGE, secret="0" * 32).status_code == 200
    assert _event(w, aid, CHALLENGE).status_code == 403


def test_a_paused_connection_reads_nothing(w):
    aid = _connected(w)
    w.c.post(f"/v1/tag/accounts/{aid}/pause")
    assert _event(w, aid, UNINSTALL).status_code == 200 and _status(w, aid) == "paused"


def test_the_app_removed_puts_the_connection_in_error(w):
    aid = _connected(w)
    assert _event(w, aid, UNINSTALL).status_code == 200 and _status(w, aid) == "error"


def test_an_event_for_another_workspace_is_dropped(w):
    aid = _connected(w)
    _event(w, aid, CHALLENGE)
    bad = {**UNINSTALL, "team_id": "T0OTHER001"}
    assert _event(w, aid, bad).status_code == 200 and _status(w, aid) == "active"
    assert slack_inbound.DROPS["another workspace"] == 1


def test_unknown_and_telegram_accounts_are_refused_as_a_bad_signature_is(w):
    tacc = run(core.create_account(
        org_id=ORG, owner_member=OWNER, channel="telegram", external_account_id="8123456789", harness_id=HID))
    aid = _connected(w)
    bad = _event(w, aid, CHALLENGE, secret="f" * 32)
    for other in ("tacc_nosuch", "not_an_id", tacc["id"], "tacc_" + "0" * 32):
        for r in (_event(w, other, CHALLENGE, headers={}), _event(w, other, CHALLENGE),
                  w.c.post(f"/v1/tag/hooks/slack/{other}/interactivity")):
            assert (r.status_code, r.content) == (bad.status_code, bad.content) == (403, b'{"ok":false}')


def test_an_unreadable_secret_asks_slack_to_retry(w, monkeypatch):
    aid = _connected(w)

    async def down(t, name):
        raise OSError("the store is down")
    monkeypatch.setattr(secret_store, "_get", down)
    slack_console._hook_secrets.clear()
    assert _event(w, aid, CHALLENGE).status_code == 503


def _press(w, aid, team=TEAM, *, headers=None):
    payload = {"type": "block_actions", "user": {"id": ANA}, "team": {"id": team},
               "container": {"channel_id": "C0PUB00001", "message_ts": "1.2"},
               "actions": [{"action_id": "stop", "value": "task_1"}]}
    body = urlencode({"payload": json.dumps(payload)}).encode()
    return w.c.post(f"/v1/tag/hooks/slack/{aid}/interactivity", content=body,
                    headers={"content-type": "application/x-www-form-urlencoded",
                             **(headers if headers is not None else _signed(body))})


def test_a_button_press_is_signed_and_read(w):
    aid = _connected(w)
    assert _press(w, aid, headers={"x-slack-request-timestamp": "1", "x-slack-signature": "v0=00"}).status_code == 403
    assert _press(w, aid).status_code == 200 and _status(w, aid) == "active"
    assert slack_inbound.DROPS["stop for another chat"] == 1          # no such task here
    assert _press(w, aid, "T0OTHER001").status_code == 200 and slack_inbound.DROPS["another workspace"] == 1


# ── drops: counted, logged at most once a minute per account and kind ──
@pytest.fixture
def drops(monkeypatch):
    monkeypatch.setattr(slack_inbound, "DROPS", slack_inbound.Counter())
    monkeypatch.setattr(slack_inbound, "_drop_logged", {})
    return slack_inbound


def test_an_unsigned_event_on_a_connecting_account_is_counted_and_logged_without_its_body(w, drops, caplog):
    aid = _start(w).json()["id"]
    with caplog.at_level("INFO", logger="harness.tag"):
        assert _event(w, aid, _message(), headers={}).json() == {"ok": False}
    assert drops.DROPS["unsigned or bad signature"] == 1
    lines = [r.getMessage() for r in caplog.records if "slack dropped" in r.getMessage()]
    assert len(lines) == 1 and "(unsigned or bad signature)" in lines[0] and f"h:{hooks.handle(aid)}" in lines[0]
    for leak in (aid, TEAM, ANA, "D0DM000001", "1700000000.000100"):
        assert leak not in lines[0]


def test_a_drop_is_logged_once_a_minute_per_account_and_kind(drops, monkeypatch, caplog):
    now = [1000.0]
    monkeypatch.setattr(drops.time, "monotonic", lambda: now[0])
    with caplog.at_level("INFO", logger="harness.tag"):
        for _ in range(5):
            drops.drop("tacc_" + "a" * 32, "busy")
        drops.drop("tacc_" + "a" * 32, "not_admitted")     # another kind: its own line
        drops.drop("tacc_" + "b" * 32, "busy")             # another account: its own line
        now[0] += 61
        drops.drop("tacc_" + "a" * 32, "busy")             # a minute on: again
    assert drops.DROPS == {"busy": 7, "not_admitted": 1}
    assert len([r for r in caplog.records if "slack dropped" in r.getMessage()]) == 4


def test_the_drop_line_reaches_the_containers_log():
    # A process that sets up no log handler writes only what Python's last-resort handler passes: WARNING and above, to
    # stderr, so a drop line is a warning. A fresh process with no logging set up:
    import pathlib
    import subprocess
    import sys
    gateway = pathlib.Path(__file__).resolve().parents[1]
    code = "from harness_tag import slack_inbound as s; s.drop('tacc_' + 'a' * 32, 'busy')"
    r = subprocess.run([sys.executable, "-c", code], cwd=gateway, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-400:]
    assert "tag: slack dropped (busy) for h:" in r.stderr and "tacc_" not in r.stderr

def test_every_slack_drop_goes_through_the_one_counted_and_logged_place():
    import inspect
    body = inspect.getsource(slack_inbound.drop)
    for mod in (slack_inbound, slack_console):
        src = inspect.getsource(mod).replace(body, "")
        assert "DROPS[" not in src, f"{mod.__name__} counts a drop without logging it: use slack_inbound.drop"


@pytest.mark.parametrize("kind", ["events", "interactivity"])
def test_a_bad_signature_is_counted_and_logged_too(w, drops, caplog, kind):
    # A wrong signing secret pasted on Save leaves the account connecting and every delivery refused: seen in the log
    aid = _connected(w)
    body = json.dumps(CHALLENGE).encode()
    with caplog.at_level("INFO", logger="harness.tag"):
        r = w.c.post(f"/v1/tag/hooks/slack/{aid}/{kind}", content=body,
                     headers={"content-type": "application/json", **_signed(body, "f" * 32)})
    assert r.status_code == 403 and drops.DROPS["unsigned or bad signature"] == 1 and _status(w, aid) == "connecting"
    lines = [x.getMessage() for x in caplog.records if "slack dropped" in x.getMessage()]
    assert len(lines) == 1 and f"(unsigned or bad signature) for h:{hooks.handle(aid)}" in lines[0] and aid not in lines[0]

# ── an id with no account: refused before any secret is read, so made-up ids cost one record read each ──
@pytest.mark.parametrize("kind", ["events", "interactivity"])
@pytest.mark.parametrize("which", ["made up", "deleted"])
def test_an_id_with_no_account_is_refused_before_a_secret_is_read(w, monkeypatch, kind, which):
    aid = "tacc_" + "0" * 32
    if which == "deleted":
        aid = _connected(w)
        assert w.c.delete(f"/v1/tag/accounts/{aid}").json() == {"ok": True}

    async def no_secret(*a, **k):
        raise AssertionError("a secret was read for an id with no account")

    monkeypatch.setattr(secret_store, "_get", no_secret)
    body = json.dumps(CHALLENGE).encode()
    r = w.c.post(f"/v1/tag/hooks/slack/{aid}/{kind}", content=body,
                 headers={"content-type": "application/json", **_signed(body)})
    assert r.status_code == 403
