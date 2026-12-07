"""A Slack channel as one conversation, and its threads as branches of it: from the signed event to
the turn's request, through the real Slack port, short of the network.

  * A channel is one task and one session: each mention gives the session only what came since its last turn, and
    the first turn alone is told who it is and how to read the chat.
  * It answers in the mention's thread. A reply there branches the channel's conversation at that answer
    (`branch: true` from its response) and goes on in the branch; the channel's conversation never sees it,
    unless it was sent to the channel too.
  * A thread under a message the bot never answered branches from the channel's last turn before that message.
  * Where a branch is refused, the thread starts fresh: the channel up to its root, then the thread, framed."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import asyncio
import hashlib
import hmac
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from harness_tag import slack_web_api as sl
from app import app
from harness_tag import core, slack_console, slack_inbound, slack_outbound, turns  # noqa: F401
import _tag_store

ORG, OWNER, HID = "org.acme.1a2b3c4d", "member.olga.acme.co", "hr_main"
TOKEN = "-".join(("xoxb", "1111111111", "2222222222", "test0not0a0real0token"))   # made up, never a real token
SECRET = "8f2b1c0d9e8a7b6c5d4e3f2a1b0c9d8e"
TEAM, BOT, ANA, BEN = "T0TEAM0001", "U0BOT00001", "U0ANA00001", "U0BEN00001"
PUB = "C0PUB00001"
NAMES = {ANA: "Ana", BEN: "Ben", BOT: "Quill"}
NOW = int(time.time()) - 50          # each message its own second, all within the read window


def T(sec: int) -> str:
    return f"{NOW + sec}.000100"


def run(coro):
    return _tag_store.run(coro)


@pytest.fixture
def w(monkeypatch, tmp_path):
    w = type("W", (), {})()
    w.g = _tag_store.install(monkeypatch, tmp_path)
    w.sl, w.started, w.posts, w.sec, w.refuse_branch, w.titles = [], [], [], 0, False, {}
    w.cancelled = set()                  # responses that end cancelled (Stop)
    keys = _tag_store.fake_secrets(monkeypatch)

    async def sl_call(token, method, params=None, *, as_json=True):
        w.sl.append((method, params or {}))
        if method == "users.info":
            return {"ok": True, "user": {"id": params["user"], "profile": {"display_name": NAMES.get(params["user"], "")}}}
        if method == "conversations.info":
            return {"ok": True, "channel": {"id": params["channel"], "name": "ops"}}
        if method == "chat.postMessage":     # the bot's messages land in the second of the last message sent
            return {"ok": True, "ts": f"{NOW + w.sec}.{900000 + len(w.sl):06d}"}
        return {"ok": True}

    def gateway(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.method == "POST" and path == "/v1/responses":
            body = json.loads(req.content)
            w.posts.append(body)
            n = len(w.posts)
            if body.get("branch") and w.refuse_branch:
                return httpx.Response(400, json={"error": {"code": "invalid_input"}})
            sid = (body.get("metadata") or {}).get("session_id") or (f"sess_b{n}" if body.get("branch") else f"sess_{n}")
            return httpx.Response(200, json={"id": f"resp_{n}", "status": "running", "metadata": {"session_id": sid}})
        if req.method == "GET" and path.startswith("/v1/responses/resp_"):
            rid = path.rsplit("/", 1)[1]
            if rid in w.cancelled:
                return httpx.Response(200, json={"id": rid, "status": "cancelled", "output": []})
            return httpx.Response(200, json={"id": rid, "status": "completed", "output": [
                {"type": "message", "content": [{"type": "output_text", "text": f"answer {rid}"}]}]})
        if req.method == "PATCH" and path.startswith("/v1/sessions/"):
            w.titles[path.rsplit("/", 1)[1]] = json.loads(req.content)["title"]
            return httpx.Response(200, json={"object": "session"})
        if req.method == "GET" and path.startswith("/v1/sessions/"):
            return httpx.Response(200, json={"spend_usd": "0", "turns": []})
        return httpx.Response(404)

    monkeypatch.setattr(turns, "_transport", httpx.MockTransport(gateway))
    monkeypatch.setattr(sl, "call", sl_call)
    monkeypatch.setattr(turns, "start", lambda account, task: w.started.append(task))
    monkeypatch.setattr(turns, "POLL_S", 0)
    monkeypatch.setattr(turns, "PROGRESS_EVERY_S", 0)
    slack_console._hook_secrets.clear()
    slack_inbound._names.clear()
    slack_outbound._tokens.clear()

    acct = run(core.create_account(org_id=ORG, owner_member=OWNER, channel="slack", external_account_id=f"{TEAM}:{BOT}",
                                   harness_id=HID, account_label="Quill"))
    run(core.set_account_status(acct["id"], "active"))
    keys[(ORG, core.secret_name(acct["id"], "bot-token"))] = TOKEN
    keys[(ORG, core.secret_name(acct["id"], "signing-secret"))] = SECRET
    w.aid = acct["id"]
    run(core.decide_peer(w.aid, "group", PUB, "allowed", OWNER, title="ops", channel="slack"))
    w.c = TestClient(app)
    w.n = 0
    return w


def _event(w, event: dict):
    w.n += 1
    body = json.dumps({"type": "event_callback", "team_id": TEAM, "api_app_id": "A0APP00001",
                       "event_id": f"Ev{w.n:04d}", "event": event}).encode()
    ts = str(int(time.time()))
    sig = "v0=" + hmac.new(SECRET.encode(), b"v0:" + ts.encode() + b":" + body, hashlib.sha256).hexdigest()
    r = w.c.post(f"/v1/tag/hooks/slack/{w.aid}/events", content=body,
                 headers={"content-type": "application/json", "x-slack-request-timestamp": ts, "x-slack-signature": sig})
    assert r.status_code == 200, r.text


def _ev(sec, user, text, thread=None, to_channel=False) -> dict:
    e = {"type": "app_mention" if f"<@{BOT}>" in text else "message", "channel": PUB, "channel_type": "channel",
         "user": user, "text": text, "ts": T(sec), "team": TEAM}
    if thread:
        e["thread_ts"] = thread
    if to_channel:
        e["subtype"] = "thread_broadcast"
    return e


def say(w, sec, user, text, *, thread=None, to_channel=False):
    """A message in the channel, at NOW + sec; a mention when the text names the bot."""
    w.sec = sec
    _event(w, _ev(sec, user, text, thread, to_channel))


def while_turn_1_works(w, monkeypatch, *said):
    """Messages that come once the first turn has read the chat, while it works, as in a chat."""
    real, n = turns._unread, {"calls": 0}

    async def unread(account, task):
        rows = await real(account, task)
        n["calls"] += 1
        if n["calls"] == 1:
            for sec, user, text in said:
                w.sec = sec
                payload = {"type": "event_callback", "team_id": TEAM, "event_id": f"Ev9{sec:03d}",
                           "event": _ev(sec, user, text)}
                await slack_inbound.handle(account, TOKEN, sl.parse_event(payload, BOT))
        return rows
    monkeypatch.setattr(turns, "_unread", unread)


def turn(w):
    """Run the turn the last event started, as the gateway does (detached there), and answer its request."""
    task = w.started.pop(0)
    run(turns._run(run(core.get_account(w.aid)), task["id"]))
    return w.posts[-1]


def posted_in(w):
    return [(p.get("thread_ts"), p.get("markdown_text")) for m, p in w.sl if m == "chat.postMessage" and p.get("markdown_text")]


def _main(w):
    return run(core.get_task(core.task_id(w.aid, PUB, core.MAIN_THREAD)))


def test_a_channel_is_one_conversation_and_each_turn_gives_only_what_is_new(w):
    say(w, 1, ANA, "we need a launch demo date")
    say(w, 2, BEN, "WhatsApp is not ready before Tuesday")
    say(w, 3, ANA, f"<@{BOT}> which date?")
    first = turn(w)
    assert first["input"].startswith("You are Quill in a group chat.")
    assert '"Ben": "WhatsApp is not ready before Tuesday"' in first["input"]
    assert '"Ana": "@Quill which date?"  <- this one is for you' in first["input"]
    assert "session_id" not in first["metadata"] and "branch" not in first
    assert posted_in(w)[-1] == (T(3), "answer resp_1")                 # answered in the mention's thread

    say(w, 4, BEN, "budget is $500")
    say(w, 5, ANA, f"<@{BOT}> and the venue?")
    second = turn(w)
    # the same conversation, and only what came since, never framed again
    assert second["metadata"]["session_id"] == "sess_1" and second["metadata"]["conversation_id"] == _main(w)["id"]
    assert second["input"].splitlines() == [
        f'[{time.strftime("%H:%M UTC", time.gmtime(NOW + 4))}] "Ben": "budget is $500"',
        f'[{time.strftime("%H:%M UTC", time.gmtime(NOW + 5))}] "Ana": "@Quill and the venue?"  <- this one is for you']
    assert posted_in(w)[-1] == (T(5), "answer resp_2")
    assert [p["trigger"] for p in core.points_of(_main(w))] == [T(3), T(5)]


def test_a_reply_in_the_answer_s_thread_branches_from_that_answer_and_goes_on_there(w):
    say(w, 1, ANA, f"<@{BOT}> plan the demo")
    turn(w)                                                              # resp_1 in sess_1, answered in T(1)'s thread
    say(w, 2, BEN, "can we do Thursday?", thread=T(1))                   # no mention: the bot is in this thread
    branch = turn(w)
    assert branch["previous_response_id"] == "resp_1" and branch["branch"] is True
    assert "session_id" not in branch["metadata"] and "You are" not in branch["input"]
    assert "plan the demo" not in branch["input"] and "answer resp_1" not in branch["input"]   # the branch holds them
    assert branch["input"].splitlines()[0].startswith("Replies in the thread under the message at")
    assert branch["input"].splitlines()[1].endswith('"Ben": "can we do Thursday?"  <- this one is for you')
    assert posted_in(w)[-1] == (T(1), "answer resp_2")
    thread = run(core.get_task(core.task_id(w.aid, PUB, f"thread:{T(1)}")))
    assert thread["session_id"] == "sess_b2"

    say(w, 3, ANA, "and who presents?", thread=T(1))
    more = turn(w)                                                       # goes on in the branch
    assert more["metadata"]["session_id"] == "sess_b2" and "branch" not in more
    assert more["input"].splitlines() == [
        f'[{time.strftime("%H:%M UTC", time.gmtime(NOW + 3))}] "Ana": "and who presents?"  <- this one is for you']

    say(w, 4, ANA, f"<@{BOT}> summary?")
    main = turn(w)                                                       # the channel never saw the thread
    assert main["metadata"]["session_id"] == "sess_1"
    assert "Thursday" not in main["input"] and "who presents" not in main["input"]


def test_a_thread_reply_sent_to_the_channel_too_is_the_channel_s_as_well(w):
    say(w, 1, ANA, f"<@{BOT}> plan the demo")
    turn(w)
    say(w, 2, BEN, "private detail", thread=T(1))
    turn(w)
    say(w, 3, BEN, "decision: Thursday", thread=T(1), to_channel=True)
    in_thread = turn(w)
    assert "decision: Thursday" in in_thread["input"] and "private detail" not in in_thread["input"]
    say(w, 4, ANA, f"<@{BOT}> what did we decide?")
    main = turn(w)
    assert "decision: Thursday" in main["input"] and "private detail" not in main["input"]


def test_a_thread_under_a_message_never_answered_branches_from_the_turn_before_it(w):
    say(w, 1, ANA, f"<@{BOT}> hello")
    turn(w)                                                              # resp_1: read up to T(1)
    say(w, 2, BEN, "the venue costs $400")                               # top level, no mention
    say(w, 3, ANA, f"<@{BOT}> is that within budget?", thread=T(2))
    branch = turn(w)
    assert branch["previous_response_id"] == "resp_1" and branch["branch"] is True
    got = branch["input"].splitlines()
    assert got[0].endswith('"Ben": "the venue costs $400"')            # the channel since resp_1, up to the root
    assert got[1].startswith("Replies in the thread under the message at") and '"Ben"' in got[1]
    assert got[2].endswith("is that within budget?\"  <- this one is for you")
    assert posted_in(w)[-1] == (T(2), "answer resp_2")


def test_a_refused_branch_starts_the_thread_fresh_with_the_channel_up_to_its_root(w):
    say(w, 1, BEN, "context before")
    say(w, 2, ANA, f"<@{BOT}> plan the demo")
    turn(w)
    w.refuse_branch = True                                               # e.g. branching off for the organization
    say(w, 3, BEN, "can we do Thursday?", thread=T(2))
    say(w, 4, ANA, "later in the channel")                              # after the root: not the thread's
    fresh = turn(w)
    assert w.posts[-2].get("branch") is True and "branch" not in fresh and "previous_response_id" not in fresh
    assert fresh["input"].startswith("You are Quill in a group chat.") and "session_id" not in fresh["metadata"]
    for line in ("context before", "@Quill plan the demo", "answer resp_1", "can we do Thursday?"):
        assert line in fresh["input"]
    assert "later in the channel" not in fresh["input"]
    thread = run(core.get_task(core.task_id(w.aid, PUB, f"thread:{T(2)}")))
    assert thread["session_id"] == f"sess_{len(w.posts)}" and posted_in(w)[-1] == (T(2), f"answer resp_{len(w.posts)}")


def test_a_reply_while_the_channel_is_still_answering_its_root_waits_for_that_answer(w):
    say(w, 1, ANA, f"<@{BOT}> plan the demo")                            # started, not yet run
    say(w, 2, BEN, "Thursday works for me", thread=T(1))
    assert len(w.started) == 1 and ("reactions.add", {"channel": PUB, "timestamp": T(2), "name": "writing_hand"}) in w.sl
    turn(w)                                                              # the answer, then the thread starts
    (waiting,) = w.started
    assert waiting["thread_key"] == f"thread:{T(1)}"
    branch = turn(w)
    assert branch["previous_response_id"] == "resp_1" and "Thursday works for me" in branch["input"]


def test_a_mention_while_the_channel_works_is_answered_next_in_its_own_thread(w, monkeypatch):
    say(w, 1, ANA, f"<@{BOT}> plan the demo")
    # a follow-up of the same conversation, then more chat, while the first turn works
    while_turn_1_works(w, monkeypatch, (2, BEN, f"<@{BOT}> and the budget?"), (3, ANA, "fine by me"))
    turn(w)                                                              # runs both turns
    assert not w.started and ("reactions.add", {"channel": PUB, "timestamp": T(2), "name": "writing_hand"}) in w.sl
    assert [t for t, _ in posted_in(w)] == [T(1), T(2)]
    second = w.posts[-1]
    assert second["metadata"]["session_id"] == "sess_1" and second["input"].count("<- this one is for you") == 1
    assert '"Ben": "@Quill and the budget?"  <- this one is for you' in second["input"]


def test_new_forgets_the_conversation_and_its_branch_points(w):
    say(w, 1, ANA, f"<@{BOT}> plan the demo")
    turn(w)
    say(w, 2, ANA, f"<@{BOT}> new")
    main = _main(w)
    assert main["session_id"] == "" and core.points_of(main) == []
    say(w, 3, ANA, f"<@{BOT}> start over")
    assert turn(w)["input"].startswith("You are Quill in a group chat.")


def test_stop_in_the_thread_stops_the_channel_s_turn_answering_it(w, monkeypatch):
    cancelled = []

    async def cancel(account, task):
        cancelled.append(task["thread_key"])
        return True
    monkeypatch.setattr(turns, "cancel", cancel)
    say(w, 1, ANA, f"<@{BOT}> plan the demo")                            # running, answering in T(1)'s thread
    say(w, 2, BEN, f"<@{BOT}> plan a party")                             # a follow-up, its thread T(2)
    say(w, 3, ANA, f"<@{BOT}> stop", thread=T(2))                        # T(2) is not what the turn answers
    assert cancelled == []
    say(w, 4, ANA, f"<@{BOT}> stop", thread=T(1))
    assert cancelled == [core.MAIN_THREAD]


def test_a_new_channel_conversation_reads_earlier_answers_as_answered_and_never_a_thread_s_talk(w):
    # an earlier question, answered in its thread, with talk in that thread after
    say(w, 1, ANA, f"<@{BOT}> what's the weather in Paris?")
    turn(w)
    say(w, 2, BEN, "nice, and in Rome?", thread=T(1))
    turn(w)                                                              # the thread's own turn
    run(core.forget_sessions(w.aid, PUB))                                # a new conversation of the channel
    say(w, 3, ANA, f"<@{BOT}> what is still open?")
    fresh = turn(w)
    assert fresh["input"].startswith("You are Quill in a group chat.")
    got = fresh["input"]
    assert got.index("what's the weather in Paris?") < got.index('"Quill": "answer resp_1"') < got.index("what is still open?")
    assert "in Rome" not in got and "answer resp_2" not in got           # the thread's talk is the thread's


def test_the_console_lists_the_channel_and_each_thread_by_name_and_names_each_once(w):
    say(w, 1, ANA, f"<@{BOT}> plan the demo for the launch of the new Harness Tag channels next week please")
    turn(w)
    say(w, 2, BEN, "can we do Thursday?", thread=T(1))
    turn(w)
    say(w, 3, ANA, f"<@{BOT}> and the budget?")
    turn(w)
    assert w.titles == {"sess_1": "#ops",
                        "sess_b2": "#ops · thread: @Quill plan the demo for the launch of the new Harness Tag c…"}


def test_the_guard_line_is_said_again_every_guard_every_turns_and_a_branch_counts_on_from_its_point(w, monkeypatch):
    # the framing is said once, so a compacted summary can lose its guard; the guard alone
    # is said again every GUARD_EVERY turns of a conversation, and a branch counts on from the turn it branches from
    monkeypatch.setattr(core, "GUARD_EVERY", 2)
    inputs = []
    for i in range(1, 5):
        say(w, i, ANA, f"<@{BOT}> step {i}")
        inputs.append(turn(w)["input"])
    assert inputs[0].startswith("You are Quill in a group chat.") and turns.GUARD in inputs[0]
    assert [x.startswith(turns.GUARD_AGAIN + "\n") for x in inputs] == [False, False, True, False]
    assert turns.GUARD not in inputs[2]                                  # one line, never the framing again
    assert [p["n"] for p in core.points_of(_main(w))] == [1, 2, 3, 4]

    say(w, 5, BEN, "and the venue?", thread=T(2))                         # a branch from turn 2's answer
    branch = turn(w)
    assert branch["previous_response_id"] == "resp_2" and branch["input"].startswith(turns.GUARD_AGAIN + "\n")
    say(w, 6, BEN, "ok, Thursday", thread=T(2))
    later = turn(w)
    assert later["metadata"]["session_id"] == "sess_b5" and not later["input"].startswith(turns.GUARD_AGAIN)
    thread = run(core.get_task(core.task_id(w.aid, PUB, core.thread_of_root(T(2)))))
    assert [p["n"] for p in core.points_of(thread)] == [3, 4]


# ── ✍ on what waits: 👀 when its turn starts, gone when Stop ends what it waited for ──
def reacted(w, ts):
    """What happened to one message's reactions, in order: ('+', name) or ('-', name)."""
    return [("+" if m == "reactions.add" else "-", p["name"]) for m, p in w.sl
            if m in ("reactions.add", "reactions.remove") and p["timestamp"] == ts]


def test_a_mention_that_waited_gets_the_ack_in_place_of_its_pen_when_its_turn_starts(w, monkeypatch):
    say(w, 1, ANA, f"<@{BOT}> plan the demo")
    while_turn_1_works(w, monkeypatch, (2, BEN, f"<@{BOT}> and the budget?"))
    turn(w)
    assert reacted(w, T(2)) == [("+", "writing_hand"), ("-", "writing_hand"), ("+", "eyes")]
    # settled before its turn showed anything: the pen goes before the second progress message
    at = [i for i, (m, p) in enumerate(w.sl) if m == "reactions.remove" or (m == "chat.postMessage" and p.get("blocks"))]
    assert [w.sl[i][0] for i in at] == ["chat.postMessage", "reactions.remove", "chat.postMessage"]
    assert reacted(w, T(1)) == [("+", "eyes")]                            # what started a turn at once: untouched


def test_stop_takes_the_pen_off_a_mention_that_waited_for_the_stopped_turn(w, monkeypatch):
    say(w, 1, ANA, f"<@{BOT}> plan the demo")
    while_turn_1_works(w, monkeypatch, (2, BEN, f"<@{BOT}> and the budget?"))
    w.cancelled.add("resp_1")
    turn(w)
    assert _main(w)["status"] == core.TASK_STOPPED and len(w.posts) == 1   # no turn for it
    assert reacted(w, T(2)) == [("+", "writing_hand"), ("-", "writing_hand")]
    # it is answered once someone writes again: the next turn reads it, and finds nothing left to settle
    say(w, 3, ANA, f"<@{BOT}> go on")
    nxt = turn(w)
    assert "and the budget?" in nxt["input"] and reacted(w, T(2))[-1] == ("-", "writing_hand")


def test_stop_takes_the_pen_off_a_reply_waiting_to_branch_from_the_stopped_answer(w):
    say(w, 1, ANA, f"<@{BOT}> plan the demo")                            # started, not yet run
    say(w, 2, BEN, "add a pricing chapter", thread=T(1))                  # waits for that answer (✍)
    w.cancelled.add("resp_1")
    turn(w)
    assert not w.started and len(w.posts) == 1                           # the thread never started
    assert reacted(w, T(2)) == [("+", "writing_hand"), ("-", "writing_hand")]
    say(w, 3, BEN, "go on, just the pricing chapter", thread=T(1))        # D2-8: writing again starts the thread
    branch = turn(w)
    assert "add a pricing chapter" in branch["input"] and "just the pricing chapter" in branch["input"]
    assert reacted(w, T(2))[-1] == ("-", "writing_hand")                  # nothing left to settle
