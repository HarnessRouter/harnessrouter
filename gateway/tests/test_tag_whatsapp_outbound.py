"""Harness Tag for WhatsApp, what a turn shows (whatsapp_outbound): no progress message;
the ack and "typing…" when the turn starts, "typing…" again once its 25 s are out, one Stop message past
LONG_TURN_S, the result as WhatsApp text quoting the trigger, then ✅ (⚠️ stopped or failed) on what the turn read.
Outside the 24-hour window the rest waits on the task for the person's next message.

The Cloud API is a fake that records each call (whatsapp_graph_api's functions); the records are the real store
(_tag_store)."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import asyncio
import json
import time

import pytest

from harness_tag import whatsapp_graph_api as wg
from harness_tag import core, turns, whatsapp_outbound as wo
import _tag_store

ORG, OWNER, HID = "org.acme.1a2b3c4d", "member.olga.acme.co", "hr_main"
TOKEN = "EAAtest0000000000000000000000000000000000"
PNID, BSUID = "100000000000001", "US.13491208655302741918"
TRIG, LATER = "wamid.trigger", "wamid.later"


def run(coro):
    return _tag_store.run(coro)


@pytest.fixture
def w(monkeypatch, tmp_path):
    w = type("W", (), {})()
    w.g = _tag_store.install(monkeypatch, tmp_path)
    w.calls, w.fail, w.slept = [], {}, []
    keys = _tag_store.fake_secrets(monkeypatch)

    def fake(name):
        async def call(token, pnid, *args, **kwargs):
            assert (token, pnid) == (TOKEN, PNID)
            w.calls.append((name, args, kwargs))
            err = w.fail.get(name)
            if isinstance(err, list):
                err = err.pop(0) if err else None
            if err:
                raise err
            return f"wamid.out{len(w.calls)}" if name.startswith("send") else None
        return call

    async def sleep(s):
        w.slept.append(s)

    for name in ("send_text", "send_buttons", "react", "typing"):
        monkeypatch.setattr(wg, name, fake(name))
    monkeypatch.setattr(wo.asyncio, "sleep", sleep)
    wo._tokens.clear()

    acct = run(core.create_account(org_id=ORG, owner_member=OWNER, channel="whatsapp", external_account_id=PNID,
                                   harness_id=HID, account_label="+1 555-010-0001", settings={}))
    run(core.set_account_status(acct["id"], "active"))
    keys[(ORG, core.secret_name(acct["id"], "wa-token"))] = TOKEN
    w.acct, w.keys = acct, keys
    w.port = wo.WhatsAppPort(acct, TOKEN)
    w.task = run(core.ensure_task(acct["id"], BSUID, core.DM_THREAD, harness_id=HID, requester=BSUID))
    w.task = {**w.task, "trigger_message_id": TRIG}
    return w


def named(w, name):
    return [(a, k) for n, a, k in w.calls if n == name]


def reactions(w):
    return [(a[1], a[2]) for a, _ in named(w, "react")]


def outside_window(method="send_text"):
    return wg.GraphError(wg.OUTSIDE_WINDOW, method, "131047: Re-engagement message", 131047)


def stored(w):
    return {v["message_id"]: v for v in w.g.values() if v["label"] == core.MESSAGE}


def age_typing(w, seconds):
    w.port._typed[w.task["id"]] -= seconds


# ── a turn ───────────────────────────────────────────────────────────────────
def test_a_turn_starts_with_the_ack_and_typing_and_no_progress_message(w):
    assert run(w.port.begin(w.task)) == ""
    assert reactions(w) == [(TRIG, "👀")]
    assert named(w, "typing") == [((TRIG,), {})]
    assert not named(w, "send_text") and not named(w, "send_buttons")


def test_typing_is_sent_again_only_once_its_25_seconds_are_out(w):
    run(w.port.begin(w.task))
    run(w.port.progress(w.task, 6, []))
    run(w.port.progress(w.task, 12, []))
    assert len(named(w, "typing")) == 1                              # a resend while it shows is ignored by WhatsApp
    age_typing(w, wo.TYPING_EVERY_S)
    run(w.port.progress(w.task, 30, []))
    assert len(named(w, "typing")) == 2


def test_a_long_turn_gets_one_stop_message_quoting_the_trigger(w):
    run(w.port.begin(w.task))
    run(w.port.progress(w.task, wo.LONG_TURN_S - 1, []))
    assert not named(w, "send_buttons")
    run(w.port.progress(w.task, wo.LONG_TURN_S, []))
    run(w.port.progress(w.task, wo.LONG_TURN_S + 6, []))
    [(args, kwargs)] = named(w, "send_buttons")
    assert args == (BSUID, "Still working on it…", [("Stop", f"stop:{w.task['id']}")]) and kwargs == {"quote": TRIG}
    assert run(core.get_task(w.task["id"]))["progress_message_id"] == "wamid.out3"
    assert stored(w)["wamid.out3"]["thread_key"] == core.DM_THREAD     # a swipe-reply to it continues the task


def test_the_stop_message_is_not_sent_outside_the_window(w, caplog):
    w.fail["send_buttons"] = outside_window("send_buttons")
    run(w.port.begin(w.task))
    with caplog.at_level("WARNING", logger="harness.tag"):
        run(w.port.progress(w.task, wo.LONG_TURN_S, []))
        run(w.port.progress(w.task, wo.LONG_TURN_S + 6, []))
    assert len(named(w, "send_buttons")) == 1                        # tried once, never again this turn
    assert not caplog.records                                        # expected there, not a failure
    assert run(core.get_task(w.task["id"]))["progress_message_id"] == ""
    assert run(core.get_account(w.acct["id"]))["status"] == "active"


def test_the_answer_quotes_the_trigger_in_whatsapp_formatting_then_done(w):
    run(w.port.begin(w.task))
    run(w.port.result(w.task, "# Plan\n\n**Ship** it, see [docs](https://example.com/d).", 12))
    [(args, kwargs)] = named(w, "send_text")
    assert args == (BSUID, "*Plan*\n\n*Ship* it, see docs: https://example.com/d.") and kwargs == {"quote": TRIG}
    assert reactions(w) == [(TRIG, "👀"), (TRIG, "✅")]
    assert stored(w)["wamid.out3"]["text"].startswith("*Plan*")


def test_a_long_answer_goes_in_parts_only_the_first_quoting(w):
    run(w.port.result(w.task, ("a" * 3000 + "\n\n") * 3, 40))
    sent = named(w, "send_text")
    assert len(sent) == 3 and all(len(a[1]) <= wg.MAX_TEXT for a, _ in sent)
    assert [k["quote"] for _, k in sent] == [TRIG, None, None]


def test_every_message_the_turn_read_gets_the_closing_reaction(w):
    run(w.port.settle(w.task, [LATER], True))                         # a follow-up that waited with ✍ is read
    run(w.port.begin(w.task))
    run(w.port.result(w.task, "done", 5))
    assert reactions(w) == [(LATER, "👀"), (TRIG, "👀"), (LATER, "✅"), (TRIG, "✅")]


def test_stopped_and_failed_say_so_quoting_the_trigger_with_a_warning(w):
    run(w.port.begin(w.task))
    run(w.port.stopped(w.task, 75))
    run(w.port.failed(w.task, turns.FAILED))
    texts = [(a[1], k["quote"]) for a, k in named(w, "send_text")]
    assert texts == [("Stopped after 1m 15s. Reply here to pick it up again.", TRIG), (turns.FAILED, TRIG)]
    assert reactions(w)[1:] == [(TRIG, "⚠️"), (TRIG, "⚠️")]


def test_with_the_ack_set_to_none_no_reaction_is_ever_sent(w):
    w.port.account = {**w.acct, "settings": {**w.acct["settings"], "ack_reaction": ""}}
    run(w.port.settle(w.task, [LATER], True))
    run(w.port.begin(w.task))
    run(w.port.result(w.task, "done", 5))
    assert reactions(w) == [(LATER, "")]                             # only ✍ taken off the follow-up
    assert len(named(w, "send_text")) == 1


def test_settle_turns_the_wait_into_the_ack_or_takes_it_off(w):
    run(w.port.settle(w.task, [LATER, "wamid.b"], True))
    run(w.port.settle(w.task, ["wamid.c"], False))
    assert reactions(w) == [(LATER, "👀"), ("wamid.b", "👀"), ("wamid.c", "")]


def test_no_file_is_opened_in_phase_1(w):
    with pytest.raises(turns.FileSkipped) as e:
        run(w.port.fetch_file({"kind": "photo", "ref": "media.1"}))
    assert e.value.reason == turns.UNAVAILABLE


# ── failures ─────────────────────────────────────────────────────────────────
def test_a_rate_limit_waits_once(w):
    w.fail["send_text"] = [wg.GraphError(wg.RATE_LIMITED, "send_text", "131056: pair rate limit", 131056)]
    run(w.port.result(w.task, "hi", 2))
    assert len(named(w, "send_text")) == 2 and w.slept == [wo.RATE_WAIT_S]
    assert reactions(w) == [(TRIG, "✅")]


def test_a_revoked_token_puts_the_connection_in_error_and_stops(w):
    w.fail["send_text"] = wg.GraphError(wg.UNAUTHORIZED, "send_text", "190: token expired", 190)
    run(wo.token_of(w.acct))
    run(w.port.result(w.task, ("a" * 3000 + "\n\n") * 2, 3))
    assert run(core.get_account(w.acct["id"]))["status"] == "error"
    assert w.acct["id"] not in wo._tokens
    assert len(named(w, "send_text")) == 1 and reactions(w) == []    # no second part, no ✅ over nothing


def test_another_refusal_is_logged_and_the_rest_still_goes(w):
    w.fail["send_text"] = [wg.GraphError(wg.BAD_REQUEST, "send_text", "131009: bad parameter", 131009)]
    run(w.port.result(w.task, ("a" * 3000 + "\n\n") * 2, 3))
    assert len(named(w, "send_text")) == 2 and reactions(w) == [(TRIG, "✅")]
    assert run(core.get_account(w.acct["id"]))["status"] == "active"


# ── the 24-hour window ───────────────────────────────────────────────────────
def test_outside_the_window_the_rest_and_the_closing_reaction_are_held(w):
    w.fail["send_text"] = [None, outside_window()]
    run(w.port.settle(w.task, [LATER], True))
    run(w.port.begin(w.task))
    run(w.port.result(w.task, "a" * 4000 + "\n\n" + "b" * 4000 + "\n\n" + "c" * 4000, 9))
    held = run(core.get_task(w.task["id"]))["held"]
    assert held["parts"] == ["b" * 4000, "c" * 4000] and held["reaction"] == "✅"
    assert held["on"] == [LATER, TRIG] and held["trigger"] == ""       # the first part went, so the rest quotes nothing
    assert reactions(w) == [(LATER, "👀"), (TRIG, "👀")]              # ✅ waits with its text
    assert len(named(w, "send_text")) == 2


def test_the_persons_next_message_delivers_what_was_held(w):
    w.fail["send_text"] = [outside_window()]
    run(w.port.begin(w.task))
    run(w.port.result(w.task, "the answer", 9))
    assert run(core.get_task(w.task["id"]))["held"]["trigger"] == TRIG
    w.calls.clear()
    assert run(wo.deliver_held(w.acct, BSUID)) == 1
    [(args, kwargs)] = named(w, "send_text")
    assert args == (BSUID, "the answer") and kwargs == {"quote": TRIG}
    assert reactions(w) == [(TRIG, "✅")]
    assert run(core.get_task(w.task["id"]))["held"] == {}
    assert run(wo.deliver_held(w.acct, BSUID)) == 0                   # taken once


def test_a_held_result_whose_window_closed_again_stays_held(w):
    w.fail["send_text"] = [outside_window(), outside_window()]
    run(w.port.result(w.task, "the answer", 9))
    assert run(wo.deliver_held(w.acct, BSUID)) == 0
    assert run(core.get_task(w.task["id"]))["held"]["parts"] == ["the answer"]


def test_a_second_hold_on_the_same_task_adds_to_the_first(w):
    run(core.hold_result(w.task["id"], parts=["first"], reaction="✅", on=[TRIG], trigger=TRIG))
    run(core.hold_result(w.task["id"], parts=["second"], reaction="⚠️", on=[LATER], trigger=LATER))
    held = run(core.get_task(w.task["id"]))["held"]
    assert held["parts"] == ["first", "second"] and held["reaction"] == "⚠️"
    assert held["on"] == [TRIG, LATER] and held["trigger"] == TRIG


def test_held_results_are_delivered_oldest_first(w):
    other = run(core.ensure_task(w.acct["id"], BSUID, "dm:2", harness_id=HID, requester=BSUID))
    run(core.hold_result(w.task["id"], parts=["older"], reaction="✅", on=[TRIG], trigger=TRIG))
    w.g[w.task["id"]]["held"] = json.dumps({**json.loads(w.g[w.task["id"]]["held"]), "at": core.ts(time.time() - 60)})
    run(core.hold_result(other["id"], parts=["newer"], reaction="✅", on=[LATER], trigger=LATER))
    assert run(wo.deliver_held(w.acct, BSUID)) == 2
    assert [a[1] for a, _ in named(w, "send_text")] == ["older", "newer"]


def test_the_sweep_drops_a_hold_past_its_days_and_marks_it_undelivered(w, monkeypatch):
    async def no_wait(s):
        return None
    monkeypatch.setattr(core.asyncio, "sleep", no_wait)
    run(core.hold_result(w.task["id"], parts=["late"], reaction="✅", on=[TRIG], trigger=TRIG))
    now = time.time()
    assert run(core.sweep_held(now)) == 0                             # held today: kept
    assert run(core.sweep_held(now + (core.HOLD_DAYS + 1) * 86400)) == 1
    t = run(core.get_task(w.task["id"]))
    assert t["held"] == {} and t["undelivered_at"]
    assert run(wo.deliver_held(w.acct, BSUID)) == 0


# ── Markdown → WhatsApp ──────────────────────────────────────────────────────
@pytest.mark.parametrize("md,out", [
    ("# Heading", "*Heading*"), ("### **Bold** heading ##", "*Bold heading*"),
    ("**bold** and __bold__", "*bold* and *bold*"), ("*italic* and _italic_", "_italic_ and _italic_"),
    ("~~gone~~", "~gone~"), ("[docs](https://example.com)", "docs: https://example.com"),
    ("<https://example.com>", "<https://example.com>"), ("[https://example.com](https://example.com)", "https://example.com"),
    ("![chart](https://example.com/c.png)", "chart: https://example.com/c.png"),
    ("[Foo](https://e.com/Foo_(bar)_baz) ok", "Foo: https://e.com/Foo_(bar)_baz ok"),
    ("[Foo](https://e.com/Foo_(bar)#History)", "Foo: https://e.com/Foo_(bar)#History"),
    ("[https://e.com/Foo_(bar)](https://e.com/Foo_(bar))", "https://e.com/Foo_(bar)"),
    ("([Foo](https://e.com/Foo_(bar)))", "(Foo: https://e.com/Foo_(bar))"),
    ("![a](https://e.com/a_(1).png \"t\")", "a: https://e.com/a_(1).png"),
    ("`**not bold**` stays", "`**not bold**` stays"), ("* one\n+ two\n- three", "- one\n- two\n- three"),
    ("1. first\n2. second", "1. first\n2. second"), ("> quoted", "> quoted"),
    ("| a | b |\n|---|:-:|\n| 1 | **2** |", "a · b\n1 · *2*"),
    ("| `a \\| b` | either \\| or |", "`a | b` · either | or"), ("| a \\||", "a |"), ("| a | | c", "a · c"),
    ("```python\nx = 2 * 3 * 4  # **no**\n```", "```python\nx = 2 * 3 * 4  # **no**\n```"),
    ("a * b * c", "a * b * c"), ("snake_case_name", "snake_case_name"), ("2*3", "2*3"),
    ("```npm i```\n**bold**", "```npm i```\n*bold*"), ("Use ```a **b** c``` *now*", "Use ```a **b** c``` _now_"),
    ("**[link](https://e.com)**", "*link: https://e.com*"), ("", ""),
    ("***both***", "*_both_*"), ("___both___", "*_both_*"), ("**bold *both***", "*bold _both_*"),
    ("**bold *both* bold** and *italic*", "*bold _both_ bold* and _italic_"), ("## ***Both***", "*_Both_*"),
    ("Used mcp__github__create_issue", "Used mcp__github__create_issue"), ("MY__ENV__VAR", "MY__ENV__VAR"),
    ("## mcp__github__create_issue", "*mcp__github__create_issue*"), ("(__bold__), a__b", "(*bold*), a__b"),
    ("**bold**text", "*bold*text"),
    ("In https://e.com/src/__init__.py.", "In https://e.com/src/__init__.py."),
    ("https://e.com/__a__ and https://e.com/__b__.", "https://e.com/__a__ and https://e.com/__b__."),
    ("## See https://e.com/__tests__/a **now**", "*See https://e.com/__tests__/a now*"),
    ("**https://e.com/__tests__/a**, __b__", "*https://e.com/__tests__/a*, *b*"), ("__https://e.com/a__", "*https://e.com/a*"),
    ("| https://e.com/__a__/b | __c__ |", "https://e.com/__a__/b · *c*"),
    ("https://e.com/a,**b** https://e.com/a。__b__", "https://e.com/a,*b* https://e.com/a。*b*"),
    ("## Fix `__init__` in `app.py`", "*Fix `__init__` in `app.py`*"),
    ("## `**not bold**` and **bold**", "*`**not bold**` and bold*"),
    ("## **`__init__`**", "*`__init__`*"),
    ("## Use ```__a__``` now", "*Use ```__a__``` now*"),
    ("# Learn C#", "*Learn C#*"), ("## **F#** or C# ##", "*F# or C#*"), ("## ##", "")])
def test_markdown_becomes_whatsapp_formatting(md, out):
    assert wo.to_whatsapp(md) == out


@pytest.mark.parametrize("part", ["__a ", "[a"])
def test_a_very_long_line_is_sent_unformatted(part):
    long = (part * 32000)[:32000].strip()
    began = time.monotonic()
    assert wo.to_whatsapp(f"**a**\n{long}\n**b**") == f"*a*\n{long}\n*b*"
    assert time.monotonic() - began < 0.5


# ── the port turns.py reaches ────────────────────────────────────────────────
def test_the_port_is_registered_for_whatsapp_with_the_stored_token(w):
    port = run(turns.PORTS["whatsapp"](w.acct))
    assert isinstance(port, wo.WhatsAppPort) and port.token == TOKEN and port.pnid == PNID
    w.keys.clear()
    wo.forget_token(w.acct["id"])
    with pytest.raises(RuntimeError):
        run(turns.PORTS["whatsapp"](w.acct))


def test_the_port_names_the_bot_by_the_name_people_see_not_the_number(w):
    assert run(turns.PORTS["whatsapp"](w.acct)).bot_label == ""        # none kept yet: turns falls back to the label
    run(core.set_account_extra(w.acct["id"], display_name="Acme Support"))
    assert run(turns.PORTS["whatsapp"](w.acct)).bot_label == "Acme Support"


# ── a reply Meta refuses is shown until one goes ──
def refused(code=131030, kind=wg.BAD_REQUEST, method="send_text"):
    return wg.GraphError(kind, method, f"{code}: Recipient phone number not in allowed list", code)


def kept(w):
    x = run(core.account_extra(w.acct["id"]))
    return x["send_failed_at"], x["send_failed_code"]


def test_a_refused_reply_is_kept_with_metas_code_and_cleared_by_the_next_that_goes(w):
    run(w.port.begin(w.task))
    w.fail["send_text"] = refused()
    run(w.port.result(w.task, "the answer", 5))
    at, code = kept(w)
    assert at and code == "131030"
    w.fail.clear()
    port = run(turns.PORTS["whatsapp"](w.acct))                       # a later turn's port knows one is kept
    assert port.reply_failing is True
    run(port.result(w.task, "the next answer", 5))
    assert kept(w) == ("", "")


def test_a_reply_that_goes_writes_nothing_when_none_was_refused(w, monkeypatch):
    writes = []

    async def spy(account_id, **props):
        writes.append(props)
    monkeypatch.setattr(core, "set_account_extra", spy)
    run(w.port.result(w.task, "the answer", 5))
    assert writes == []


def test_one_part_refused_then_one_that_goes_leaves_nothing_shown(w):
    w.fail["send_text"] = [refused(), None]
    run(w.port.result(w.task, "a" * (wg.MAX_TEXT + 10), 5))           # two parts
    assert kept(w) == ("", "")


def test_the_stop_message_refused_is_kept_but_not_outside_the_window(w):
    run(w.port.begin(w.task))
    w.fail["send_buttons"] = outside_window("send_buttons")
    run(w.port.progress(w.task, wo.LONG_TURN_S, []))
    assert kept(w) == ("", "")                                        # past the window: held, not refused
    w.port._long.clear()
    w.fail["send_buttons"] = refused(method="send_buttons")
    run(w.port.progress(w.task, wo.LONG_TURN_S, []))
    assert kept(w)[1] == "131030"


def test_a_result_held_for_the_window_is_not_a_refusal(w):
    w.fail["send_text"] = outside_window()
    run(w.port.result(w.task, "the answer", 5))
    assert kept(w) == ("", "") and run(core.get_task(w.task["id"]))["held"]


def test_a_reaction_or_typing_refused_is_not_a_reply_refused(w):
    w.fail["react"] = refused(method="react")
    w.fail["typing"] = refused(method="typing")
    run(w.port.begin(w.task))
    assert kept(w) == ("", "")


def test_a_refusal_that_cant_be_kept_never_stops_the_turn(w, monkeypatch):
    async def down(account_id, **props):
        raise RuntimeError("store down")
    monkeypatch.setattr(core, "set_account_extra", down)
    w.fail["send_text"] = [refused(), None]
    run(w.port.result(w.task, "a" * (wg.MAX_TEXT + 10), 5))
    assert len(named(w, "send_text")) == 2
