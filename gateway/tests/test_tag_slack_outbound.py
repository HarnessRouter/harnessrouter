"""Harness Tag for Slack, what a turn shows (slack_outbound): the progress message with its Stop button in the task's
thread, kept up to date at most every PROGRESS_EVERY_S, then the result as Markdown and the progress message closed.
Slack is a fake that records each Web API call; the shapes sent are the ones tested on Slack."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import asyncio
import time

import pytest

from harness_tag import slack_web_api as sl
from harness_tag import core, slack_inbound, slack_outbound, turns
import _tag_store

ORG, OWNER, HID = "org.acme.1a2b3c4d", "member.olga.acme.co", "hr_main"
TOKEN = "-".join(("xoxb", "1111111111", "2222222222", "test0not0a0real0token"))   # made up, never a real token
TEAM, BOT, PUB, DM = "T0TEAM0001", "U0BOT00001", "C0PUB00001", "D0DM000001"
ROOT = f"{int(time.time())}.000100"


def run(coro):
    return _tag_store.run(coro)


@pytest.fixture
def w(monkeypatch, tmp_path):
    w = type("W", (), {})()
    w.g = _tag_store.install(monkeypatch, tmp_path)
    w.sl, w.fail, w.slept = [], {}, []
    keys = _tag_store.fake_secrets(monkeypatch)

    async def sl_call(token, method, params=None, *, as_json=True):
        w.sl.append((method, params or {}))
        err = w.fail.get(method)
        if err:
            if not isinstance(err, list):
                raise err
            if err:
                raise err.pop(0)
        return {"ok": True, "ts": f"{int(time.time())}.{len(w.sl):06d}"} if method == "chat.postMessage" else {"ok": True}

    async def sleep(s):
        w.slept.append(s)

    monkeypatch.setattr(sl, "call", sl_call)
    monkeypatch.setattr(slack_outbound.asyncio, "sleep", sleep)
    slack_outbound._tokens.clear()

    acct = run(core.create_account(org_id=ORG, owner_member=OWNER, channel="slack", external_account_id=f"{TEAM}:{BOT}",
                                   harness_id=HID, account_label="Ops helper", settings={}))
    run(core.set_account_status(acct["id"], "active"))
    keys[(ORG, core.secret_name(acct["id"], "bot-token"))] = TOKEN
    w.acct, w.keys = acct, keys
    w.port = slack_outbound.SlackPort(acct, TOKEN)
    return w


def task(chat=PUB, thread_key=f"thread:{ROOT}", progress=""):
    return {"id": "ttask.x", "chat_id": chat, "thread_key": thread_key, "trigger_message_id": ROOT,
            "progress_message_id": progress}


def calls(w, method):
    return [p for m, p in w.sl if m == method]


def stored(w):
    return {v["message_id"]: v for v in w.g.values() if v["label"] == core.MESSAGE}


def tick(w):
    """As if PROGRESS_EVERY_S had passed since the progress message was last edited."""
    w.port._shown -= slack_outbound.PROGRESS_EVERY_S


# ── the progress message ─────────────────────────────────────────────────────
def test_work_starts_in_the_tasks_thread_with_a_stop_button(w):
    t = task()
    pid = run(w.port.begin(t))
    p = calls(w, "chat.postMessage")[0]
    assert p["channel"] == PUB and p["thread_ts"] == ROOT and p["text"] == turns.WORKING
    section, actions = p["blocks"]
    assert section["text"] == {"type": "plain_text", "text": turns.WORKING, "emoji": True}
    button = actions["elements"][0]
    assert button["text"]["text"] == "Stop" and button["value"] == "ttask.x"
    assert button["action_id"] == slack_inbound.STOP_ACTION          # the press the hook takes
    # it is the thread's, so later turns see what the bot said
    kept = stored(w)[pid]
    assert kept["thread_key"] == f"thread:{ROOT}" and kept["sender_id"] == BOT and kept["reply_to"] == ROOT


def test_in_a_dms_main_view_it_goes_to_the_dm_itself(w):
    run(w.port.begin(task(chat=DM, thread_key="dm:1")))
    assert not calls(w, "chat.postMessage")[0].get("thread_ts")


def test_progress_is_shown_at_most_every_ten_seconds_as_plain_text_with_the_button(w):
    t = task()
    t["progress_message_id"] = run(w.port.begin(t))
    run(w.port.progress(t, 6, [("Read a file", True)]))
    assert not calls(w, "chat.update")                              # 6 s after it began: not yet
    tick(w)
    run(w.port.progress(t, 12, [("Read a file", True), ("Used *Hubspot*_x", False)]))
    run(w.port.progress(t, 18, []))                                 # right after: not yet again
    (u,) = calls(w, "chat.update")
    assert u["ts"] == t["progress_message_id"] and "markdown_text" not in u
    section, actions = u["blocks"]
    assert section["text"]["type"] == "plain_text"                 # a step's words are never markup
    assert section["text"]["text"] == turns.progress_text(12, [("Read a file", True), ("Used *Hubspot*_x", False)])
    assert actions["elements"][0]["value"] == "ttask.x"


def test_a_progress_text_past_a_sections_limit_is_cut(w):
    blocks = slack_outbound.progress_blocks("ttask.x", "x" * 5000)
    assert len(blocks[0]["text"]["text"]) == slack_outbound.MAX_SECTION and blocks[0]["text"]["text"].endswith("…")


# ── how it ends ──────────────────────────────────────────────────────────────
def test_the_answer_goes_in_the_thread_as_markdown_and_then_the_progress_message_goes(w):
    t = task()
    t["progress_message_id"] = run(w.port.begin(t))
    run(w.port.result(t, "## Done\n- **one**\n- two", 65))
    # no "Done in 1m 05s." under the answer: the progress message is deleted once the answer is in
    assert not calls(w, "chat.update")
    assert calls(w, "chat.delete") == [{"channel": PUB, "ts": t["progress_message_id"]}]
    assert [m for m, _ in w.sl if m in ("chat.postMessage", "chat.delete")][-2:] == ["chat.postMessage", "chat.delete"]
    answer = calls(w, "chat.postMessage")[-1]
    assert answer["markdown_text"] == "## Done\n- **one**\n- two" and answer["thread_ts"] == ROOT
    assert "## Done\n- **one**\n- two" in [v["text"] for v in stored(w).values()]


def test_a_progress_message_that_cannot_be_deleted_closes_so_it_never_reads_as_working(w):
    w.fail["chat.delete"] = sl.SendError(sl.FORBIDDEN, "chat.delete", "cant_delete_message")
    run(w.port.result(task(progress="1.1"), "the answer", 65))
    (close,) = calls(w, "chat.update")
    assert close == {"channel": PUB, "ts": "1.1", "markdown_text": "Done in 1m 05s."}


def test_a_long_answer_goes_in_parts(w):
    t = task(progress="1.1")
    run(w.port.result(t, ("word " * 3000).strip(), 3))
    parts = [p["markdown_text"] for p in calls(w, "chat.postMessage")]
    assert len(parts) == 2 and all(len(p) <= sl.MAX_TEXT for p in parts)


def test_markdown_slack_wont_take_goes_again_as_plain_text(w):
    w.fail["chat.postMessage"] = [sl.SendError(sl.BAD_REQUEST, "chat.postMessage", "invalid_arguments")]
    run(w.port.result(task(progress="1.1"), "a | b", 3))
    first, again = calls(w, "chat.postMessage")
    assert first["markdown_text"] == "a | b" and again["text"] == "a | b" and again["mrkdwn"] is False
    assert again["thread_ts"] == ROOT and len(stored(w)) == 1


def test_an_answer_slack_takes_in_no_form_is_said_in_the_progress_message(w):
    w.fail["chat.postMessage"] = [sl.SendError(sl.BAD_REQUEST, "chat.postMessage", "invalid_arguments"),
                                  sl.SendError(sl.BAD_REQUEST, "chat.postMessage", "invalid_arguments")]
    run(w.port.result(task(progress="1.1"), "a | b", 3))
    assert len(calls(w, "chat.postMessage")) == 2 and not stored(w)     # Markdown, then plain text: neither went
    assert not calls(w, "chat.delete")
    (close,) = calls(w, "chat.update")
    assert close["ts"] == "1.1" and close["markdown_text"] == turns.FAILED


def test_stopped_says_how_long_it_worked_and_how_to_go_on(w):
    run(w.port.stopped(task(progress="1.1"), 22))
    (close,) = calls(w, "chat.update")
    assert close["markdown_text"] == "Stopped after 22s. Reply here to pick it up again." and "blocks" not in close


def test_a_failure_closes_the_progress_message_or_says_so_in_the_thread(w):
    run(w.port.failed(task(progress="1.1"), turns.FAILED))
    assert calls(w, "chat.update")[0]["markdown_text"] == turns.FAILED
    run(w.port.failed(task(), core.AT_CAPACITY))
    p = calls(w, "chat.postMessage")[0]
    assert p["markdown_text"] == core.AT_CAPACITY and p["thread_ts"] == ROOT


# ── when Slack refuses ───────────────────────────────────────────────────────
def test_a_rate_limit_waits_retry_after_once(w):
    w.fail["chat.update"] = [sl.SendError(sl.RATE_LIMITED, "chat.update", "ratelimited", retry_after=3)]
    run(w.port.stopped(task(progress="1.1"), 5))
    assert w.slept == [3] and len(calls(w, "chat.update")) == 2


def test_a_long_rate_limit_is_not_waited_for(w):
    w.fail["chat.update"] = sl.SendError(sl.RATE_LIMITED, "chat.update", "ratelimited", retry_after=120)
    run(w.port.stopped(task(progress="1.1"), 5))
    assert not w.slept and len(calls(w, "chat.update")) == 1


def test_a_channel_the_bot_was_removed_from_closes(w):
    run(core.decide_peer(w.acct["id"], "group", PUB, "allowed", OWNER, title="ops", channel="slack"))
    w.fail["chat.postMessage"] = sl.SendError(sl.FORBIDDEN, "chat.postMessage", "not_in_channel")
    assert run(w.port.begin(task())) == ""
    peer = run(core.get_peer(w.acct["id"], "group", PUB))
    assert peer["state"] == "blocked" and peer["blocked_reason"] == "left"


def test_a_revoked_token_puts_the_connection_in_error_and_stops_answering(w):
    w.fail["chat.postMessage"] = sl.SendError(sl.UNAUTHORIZED, "chat.postMessage", "token_revoked")
    run(slack_outbound.token_of(w.acct))
    run(w.port.result(task(progress="1.1"), "one\n\ntwo", 3))
    assert run(core.get_account(w.acct["id"]))["status"] == "error"
    assert w.acct["id"] not in slack_outbound._tokens
    assert len(calls(w, "chat.postMessage")) == 1                    # no plain-text retry, no second part


# ── the port turns.py reaches ────────────────────────────────────────────────
def test_the_port_is_registered_for_slack_with_the_stored_token(w):
    port = run(turns.PORTS["slack"](w.acct))
    assert isinstance(port, slack_outbound.SlackPort) and port.token == TOKEN
    w.keys.clear()
    run(slack_outbound.token_of(w.acct))                             # still the cached one
    slack_outbound.forget_token(w.acct["id"])
    with pytest.raises(RuntimeError):
        run(turns.PORTS["slack"](w.acct))
