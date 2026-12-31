"""Harness Tag for Slack, short of the network: a signed event through the hook (slack_console), admission, threads
and triggers (slack_inbound), up to the turn started. The turn itself goes through the Slack port, so here
turns.start and turns.cancel only record what they were asked.

The event shapes are the ones a test workspace sent, with neutral ids."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import asyncio
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from harness_tag import slack_web_api as sl
from app import app
from harness_tag import core, slack_console, slack_inbound, turns
import _tag_store

ORG, OWNER = "org.acme.1a2b3c4d", "member.olga.acme.co"
HID = "hr_main"
TOKEN = "-".join(("xoxb", "1111111111", "2222222222", "test0not0a0real0token"))   # made up, never a real token
SECRET = "8f2b1c0d9e8a7b6c5d4e3f2a1b0c9d8e"
TEAM, BOT, ANA, BEN = "T0TEAM0001", "U0BOT00001", "U0ANA00001", "U0BEN00001"
PUB, DM, MPIM = "C0PUB00001", "D0DM000001", "C0MPIM0001"
NAMES = {ANA: "Ana", BEN: "Ben", BOT: "Ops helper"}
NOW = int(time.time())


def T(n) -> str:
    """A message ts from now (messages older than the keep window are not read back)."""
    return f"{NOW}.{n:06d}"


def run(coro):
    return _tag_store.run(coro)


@pytest.fixture
def w(monkeypatch, tmp_path):
    w = type("W", (), {})()
    w.g = _tag_store.install(monkeypatch, tmp_path)
    w.sl, w.started, w.cancelled = [], [], []
    keys = _tag_store.fake_secrets(monkeypatch)

    async def sl_call(token, method, params=None, *, as_json=True):
        w.sl.append((method, params or {}))
        if method == "users.info":
            return {"ok": True, "user": {"id": params["user"], "profile": {"display_name": NAMES.get(params["user"], "")}}}
        if method == "conversations.info":
            return {"ok": True, "channel": {"id": params["channel"], "name": "ops"}}
        if method == "chat.postMessage":
            return {"ok": True, "ts": f"9.{len(w.sl)}"}
        return {"ok": True}

    async def cancel(account, task):
        w.cancelled.append(task["id"])
        return task["status"] == core.TASK_RUNNING

    monkeypatch.setattr(sl, "call", sl_call)
    monkeypatch.setattr(turns, "start", lambda account, task: w.started.append(task))
    monkeypatch.setattr(turns, "cancel", cancel)
    slack_console._hook_secrets.clear()
    slack_inbound._names.clear()
    slack_inbound.DROPS.clear()

    def make(**settings):
        acct = run(core.create_account(org_id=ORG, owner_member=OWNER, channel="slack",
                                       external_account_id=f"{TEAM}:{BOT}", harness_id=HID,
                                       account_label="Ops helper", settings=settings))
        run(core.set_account_status(acct["id"], "active"))
        keys[(ORG, core.secret_name(acct["id"], "bot-token"))] = TOKEN
        keys[(ORG, core.secret_name(acct["id"], "signing-secret"))] = SECRET
        w.aid = acct["id"]
        return acct
    w.make = make
    w.c = TestClient(app)
    w.n = 0
    return w


def _headers(body: bytes) -> dict:
    ts = str(int(time.time()))
    sig = "v0=" + hmac.new(SECRET.encode(), b"v0:" + ts.encode() + b":" + body, hashlib.sha256).hexdigest()
    return {"x-slack-request-timestamp": ts, "x-slack-signature": sig}


def post(w, event: dict, team=TEAM):
    w.n += 1
    body = json.dumps({"type": "event_callback", "team_id": team, "api_app_id": "A0APP00001",
                       "event_id": f"Ev{w.n:04d}", "event": event}).encode()
    r = w.c.post(f"/v1/tag/hooks/slack/{w.aid}/events", content=body,
                 headers={"content-type": "application/json", **_headers(body)})
    assert r.status_code == 200, r.text
    return r


def msg(channel, user, text, *, ts=None, thread_ts=None, kind=None, **extra):
    kind = kind or ("im" if channel.startswith("D") else "mpim" if channel == MPIM else "channel")
    e = {"type": "message", "channel": channel, "channel_type": kind, "user": user, "text": text,
         "ts": ts or T(abs(hash(text)) % 1_000_000), "team": TEAM, **extra}
    if thread_ts:
        e["thread_ts"] = thread_ts
    return e


def mention(channel, user, text, *, ts, thread_ts=None):
    """An @-mention: Slack sends the message and an app_mention, same ts, different event ids."""
    e = {"type": "app_mention", "channel": channel, "user": user, "text": text, "ts": ts, "team": TEAM}
    if thread_ts:
        e["thread_ts"] = thread_ts
    return e


def said(w):
    return [p for m, p in w.sl if m == "chat.postMessage"]


def reactions(w):
    return [p["name"] for m, p in w.sl if m == "reactions.add"]


def allow(w, kind, external_id):
    run(core.decide_peer(w.aid, kind, external_id, "allowed", OWNER, channel="slack"))


def press(w, value, user=ANA, channel=PUB, team=TEAM, action_id="stop"):
    payload = {"type": "block_actions", "user": {"id": user}, "team": {"id": team},
               "container": {"channel_id": channel, "message_ts": "9.1"},
               "actions": [{"action_id": action_id, "value": value}]}
    body = urlencode({"payload": json.dumps(payload)}).encode()
    return w.c.post(f"/v1/tag/hooks/slack/{w.aid}/interactivity", content=body,
                    headers={"content-type": "application/x-www-form-urlencoded", **_headers(body)})


# ── DMs ──────────────────────────────────────────────────────────────────────
def test_a_stranger_in_a_dm_gets_a_pairing_code_and_nothing_starts(w):
    w.make()
    post(w, msg(DM, ANA, "hello"))
    (p,) = said(w)
    assert p["channel"] == DM and "approve this code" in p["markdown_text"] and ANA in p["markdown_text"]
    assert not p.get("thread_ts")                            # a DM's main view: answered plainly
    assert not w.started and slack_inbound.DROPS["pairing"] == 1
    post(w, msg(DM, ANA, "hello again"))
    assert said(w)[-1]["markdown_text"] == slack_inbound.PAIR_WAIT


def test_an_allowed_dm_starts_a_turn_with_the_ack_reaction(w):
    w.make()
    allow(w, "user", ANA)
    post(w, msg(DM, ANA, "summarise <@U0BEN00001>'s notes", ts=T(100)))
    (task,) = w.started
    assert task["thread_key"] == "dm" and task["chat_id"] == DM
    assert reactions(w) == ["eyes"]
    stored = run(core.recent_messages(w.aid, DM, 5))
    assert stored[-1]["text"] == "summarise @Ben's notes" and stored[-1]["sender_label"] == "Ana"


def test_a_dm_is_one_conversation_and_a_thread_in_it_is_its_own(w):
    w.make()
    allow(w, "user", ANA)
    post(w, msg(DM, ANA, "first", ts=T(11)))
    post(w, msg(DM, ANA, "second", ts=T(12)))
    post(w, msg(DM, ANA, "aside", ts=T(13), thread_ts=T(11)))
    assert [t["thread_key"] for t in w.started] == ["dm", f"thread:{T(11)}"]
    assert reactions(w) == ["eyes", "writing_hand", "eyes"]      # the second joined the running DM task


# ── ignored ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("event", [
    msg(DM, "USLACK", "You have been removed from #ops by Ana"),
    msg(DM, ANA, "x", bot_id="B0OTHER001"),
    msg(DM, BOT, "my own"),
    msg(DM, ANA, "x", subtype="message_deleted"),
    msg(DM, ANA, "x", subtype="channel_join"),
    msg(PUB, "U0EXT00001", "<@U0BOT00001> hi", user_team="T0OTHER001"),
])
def test_bots_slackbot_notices_and_other_workspaces_start_nothing(w, event):
    w.make(dm_policy="open", group_policy="open")
    post(w, event)
    assert not w.started and not said(w)


def test_an_edit_starts_nothing(w):
    w.make(dm_policy="open")
    post(w, {"type": "message", "subtype": "message_changed", "channel": DM, "channel_type": "im",
             "message": {"user": ANA, "text": "edited", "ts": "1.1"}, "ts": "1.2"})
    assert not w.started


def test_a_file_with_a_question_is_read(w):
    w.make(dm_policy="open")
    post(w, msg(DM, ANA, "what's wrong here?", subtype="file_share", files=[{"mimetype": "image/png"}]))
    assert len(w.started) == 1


# ── channels ─────────────────────────────────────────────────────────────────
def _join(w, channel=PUB):
    post(w, {"type": "member_joined_channel", "user": BOT, "channel": channel, "channel_type": "C",
             "team": TEAM, "inviter": ANA})


def test_joining_a_channel_waits_for_the_owner_and_says_so_once(w):
    w.make()
    _join(w)
    _join(w)                                                     # Slack resends it
    assert [p["markdown_text"] for p in said(w)] == [slack_inbound.CHANNEL_WAIT]
    peer = run(core.get_peer(w.aid, "group", PUB))
    assert peer["state"] == "pending" and peer["title"] == "ops"
    post(w, mention(PUB, ANA, "<@U0BOT00001> help", ts=T(21)))
    assert not w.started and not run(core.recent_messages(w.aid, PUB, 5))


def test_a_mention_in_an_approved_channel_starts_one_turn_of_the_channel_answered_in_its_thread(w):
    w.make()
    _join(w)
    allow(w, "group", PUB)
    post(w, msg(PUB, ANA, "<@U0BOT00001> help", ts=T(21)))
    post(w, mention(PUB, ANA, "<@U0BOT00001> help", ts=T(21)))   # the same message's second event
    (task,) = w.started
    # the channel's one conversation, which answers in the mention's thread
    assert task["thread_key"] == core.MAIN_THREAD and task["trigger_message_id"] == T(21)
    assert turns.where_to_post(task)["thread_key"] == f"thread:{T(21)}" and slack_inbound.DROPS["redelivered"] == 1


def test_a_reply_in_the_bots_thread_needs_no_mention_but_elsewhere_it_does(w):
    w.make()
    _join(w)
    allow(w, "group", PUB)
    post(w, mention(PUB, ANA, "<@U0BOT00001> help", ts=T(21)))
    main = w.started[0]["id"]
    run(core.finish_turn(main, core.TASK_DONE))
    run(core.add_point(main, rid="resp_1", upto=core.ts(NOW), last=T(21), trigger=T(21)))   # answered in T(21)'s thread
    post(w, msg(PUB, BEN, "also this", ts=T(22), thread_ts=T(21)))     # in the bot's thread: a new turn
    post(w, msg(PUB, BEN, "unrelated", ts=T(23)))                      # top level, no mention: context only
    post(w, msg(PUB, BEN, "chat", ts=T(25), thread_ts=T(24)))          # another thread: context only
    assert [t["thread_key"] for t in w.started] == [core.MAIN_THREAD, f"thread:{T(21)}"]
    assert w.started[1]["root"] == T(21)                               # a branch of the channel from its root
    assert len(run(core.recent_messages(w.aid, PUB, 10))) == 4


def test_a_channel_reply_goes_into_the_thread(w):
    w.make()
    allow(w, "group", PUB)
    post(w, mention(PUB, ANA, "<@U0BOT00001> help", ts=T(21)))
    post(w, mention(PUB, BEN, "<@U0BOT00001> stop", ts=T(26), thread_ts=T(21)))
    assert said(w)[-1]["thread_ts"] == T(21)


def test_removed_from_a_channel_closes_it_and_stops_its_work(w):
    w.make()
    allow(w, "group", PUB)
    post(w, mention(PUB, ANA, "<@U0BOT00001> help", ts=T(21)))
    post(w, {"type": "channel_left", "channel": PUB, "actor_id": ANA})
    peer = run(core.get_peer(w.aid, "group", PUB))
    assert peer["state"] == "blocked" and peer["blocked_reason"] == "left"
    assert w.cancelled == [w.started[0]["id"]]
    _join(w)                                                     # invited again: waits again, and says so
    assert run(core.get_peer(w.aid, "group", PUB))["state"] == "pending"
    assert said(w)[-1]["markdown_text"] == slack_inbound.CHANNEL_WAIT


def test_a_group_dm_waits_for_the_owner_from_its_first_message(w):
    w.make()
    post(w, msg(MPIM, ANA, "<@U0BOT00001> hi", ts=T(31)))
    assert run(core.get_peer(w.aid, "group", MPIM))["state"] == "pending"
    assert said(w)[-1]["markdown_text"] == slack_inbound.CHANNEL_WAIT
    post(w, msg(MPIM, ANA, "<@U0BOT00001> hi?", ts=T(32)))
    assert len(said(w)) == 1 and not w.started


# ── commands and Stop ────────────────────────────────────────────────────────
def test_word_commands_in_a_dm(w):
    w.make()
    allow(w, "user", ANA)
    post(w, msg(DM, ANA, "first", ts=T(11)))
    post(w, msg(DM, ANA, " New ", ts=T(12)))
    assert said(w)[-1]["markdown_text"] == slack_inbound.NEW_TEXT
    post(w, msg(DM, ANA, "next", ts=T(13)))
    assert w.started[-1]["thread_key"].startswith("dm:")          # a fresh conversation
    post(w, msg(DM, ANA, "stop now please", ts=T(14)))            # more than the word: a request
    assert said(w)[-1]["markdown_text"] == slack_inbound.NEW_TEXT


@pytest.mark.parametrize("bot", ["<@U0BOT00001>", "<@U0BOT00001|ops>"])
def test_stop_by_word_with_a_mention_stops_the_threads_work(w, bot):
    w.make()
    allow(w, "group", PUB)
    post(w, mention(PUB, ANA, "<@U0BOT00001> help", ts=T(21)))
    running = run(core.get_task(w.started[0]["id"]))
    assert running["status"] == core.TASK_RUNNING
    post(w, mention(PUB, BEN, f"{bot} stop", ts=T(22), thread_ts=T(21)))
    assert w.cancelled == [running["id"]] and said(w)[-1]["markdown_text"] == slack_inbound.STOPPING


def test_the_stop_button_works_for_someone_admitted_here_only(w):
    w.make()
    allow(w, "group", PUB)
    post(w, mention(PUB, ANA, "<@U0BOT00001> help", ts=T(21)))
    tid = w.started[0]["id"]
    assert press(w, tid, channel="C0ELSEWHERE").status_code == 200 and not w.cancelled
    run(core.decide_peer(w.aid, "user", BEN, "blocked", OWNER, channel="slack"))
    assert press(w, tid, user=BEN).status_code == 200 and not w.cancelled
    assert press(w, tid).status_code == 200 and w.cancelled == [tid]


def test_the_app_removed_stops_the_work_running(w):
    w.make()
    allow(w, "user", ANA)
    post(w, msg(DM, ANA, "go", ts=T(11)))
    post(w, {"type": "app_uninstalled"})
    assert run(core.get_account(w.aid))["status"] == "error" and w.cancelled == [w.started[0]["id"]]


def test_a_mention_requires_a_full_user_id_boundary(w):
    def parse(text: str):
        return sl.parse_event({
            "type": "event_callback", "team_id": TEAM, "api_app_id": "A0APP00001", "event_id": "EvM",
            "event": {"type": "message", "channel": PUB, "channel_type": "channel",
                      "user": ANA, "ts": T(1), "text": text},
        }, BOT)

    assert not parse(f"hello <@{BOT}2>").mentioned
    assert parse(f"hello <@{BOT}>").mentioned
    assert parse(f"hello <@{BOT}|ops>").mentioned

    w.make()
    allow(w, "group", PUB)
    post(w, msg(PUB, ANA, f"hello <@{BOT}2>", ts=T(41)))
    assert not w.started
    post(w, msg(PUB, ANA, f"hello <@{BOT}|ops>", ts=T(42)))
    assert len(w.started) == 1
    run(core.finish_turn(w.started[0]["id"], core.TASK_DONE))
    post(w, msg(PUB, ANA, f"hello <@{BOT}>", ts=T(43)))
    assert len(w.started) == 2
