"""Harness Tag for WhatsApp, a delivery up to the turn started (whatsapp_inbound):
reading Meta's messages, admission with one pairing prompt a day, once per message, held results first, too old,
Stop by button and by word, which conversation a message belongs to, follow-ups with ✍.

The Cloud API is a fake that records each call; turns.start and turns.cancel only record what they were asked (the
turn itself is the port's, test_tag_whatsapp_outbound.py). Message shapes as a test number sent them, with neutral
ids."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import asyncio
import time

import pytest

from harness_tag import whatsapp_graph_api as wg
from harness_tag import core, turns, whatsapp_inbound as wi, whatsapp_outbound as wo
import _tag_store

ORG, OWNER, HID = "org.acme.1a2b3c4d", "member.olga.acme.co", "hr_main"
TOKEN = "EAAtest0000000000000000000000000000000000"
PNID, WABA = "100000000000001", "200000000000002"
ANA, ANA_PHONE = "US.13491208655302741918", "15550100002"
BEN = "US.88812345678901234567"


def run(coro):
    return _tag_store.run(coro)


@pytest.fixture
def w(monkeypatch, tmp_path):
    w = type("W", (), {})()
    w.g = _tag_store.install(monkeypatch, tmp_path)
    w.calls, w.started, w.cancelled = [], [], []
    keys = _tag_store.fake_secrets(monkeypatch)

    def fake(name):
        async def call(token, pnid, *args, **kwargs):
            assert (token, pnid) == (TOKEN, PNID)
            w.calls.append((name, args, kwargs))
            return f"wamid.out{len(w.calls)}" if name.startswith("send") else None
        return call

    async def cancel(account, task):
        w.cancelled.append(task["id"])
        return task["status"] == core.TASK_RUNNING

    for name in ("send_text", "send_buttons", "react", "typing"):
        monkeypatch.setattr(wg, name, fake(name))
    monkeypatch.setattr(turns, "start", lambda account, task: w.started.append(task))
    monkeypatch.setattr(turns, "cancel", cancel)
    wo._tokens.clear()
    wi.DROPS.clear()
    wi._drop_logged.clear()

    def make(**settings):
        acct = run(core.create_account(org_id=ORG, owner_member=OWNER, channel="whatsapp", external_account_id=PNID,
                                       harness_id=HID, account_label="+1 555-010-0001", settings=settings))
        run(core.set_account_status(acct["id"], "active"))
        keys[(ORG, core.secret_name(acct["id"], "wa-token"))] = TOKEN
        w.acct = run(core.get_account(acct["id"]))
        w.aid = acct["id"]
        return w.acct
    w.make = make
    make()
    return w


def allow(w, who=ANA):
    code = run(core.request_pairing(w.aid, who, "Ana"))
    run(core.approve_pairing(w.aid, code, OWNER))


def msg(wamid, text="hi", *, sender=ANA, phone=ANA_PHONE, name="Ana", at=None, quote="", button="", kind=None):
    m = {"id": wamid, "timestamp": str(int(at if at is not None else time.time())), "type": kind or "text"}
    if sender:
        m["from_user_id"] = sender
    if phone:
        m["from"] = phone
    if button:
        m["type"] = "interactive"
        m["interactive"] = {"type": "button_reply", "button_reply": {"id": button, "title": "Stop"}}
    elif (kind or "text") == "text":
        m["text"] = {"body": text}
    if quote:
        m["context"] = {"from": "15550100001", "id": quote}
    contact = {"profile": {"name": name}, **({"user_id": sender} if sender else {}), **({"wa_id": phone} if phone else {})}
    return m, contact


def delivery(*msgs, statuses=None, errors=None) -> dict:
    value = {"messaging_product": "whatsapp", "metadata": {"display_phone_number": "15550100001", "phone_number_id": PNID},
             "contacts": [c for _, c in msgs], "messages": [m for m, _ in msgs]}
    if statuses:
        value["statuses"] = statuses
    if errors:
        value["errors"] = errors
    if not msgs:
        value.pop("messages")
        value.pop("contacts")
    return {"object": "whatsapp_business_account", "entry": [{"id": WABA, "changes": [{"field": "messages", "value": value}]}]}


def send(w, *msgs, **kw):
    run(wi.handle(w.acct, TOKEN, delivery(*msgs, **kw)))


def texts(w):
    return [(a[0], a[1], k.get("quote")) for n, a, k in w.calls if n == "send_text"]


def reactions(w):
    return [(a[1], a[2]) for n, a, k in w.calls if n == "react"]


def task_of(w, chat=ANA, key=core.DM_THREAD):
    return run(core.get_task(core.task_id(w.aid, chat, key)))


# ── reading Meta's messages ──────────────────────────────────────────────────
def test_a_text_is_read_with_its_sender_number_name_time_and_quote():
    m, c = msg("wamid.1", "hello", at=1763100000, quote="wamid.ours")
    [got] = wg.read_messages(delivery((m, c)))
    assert (got.message_id, got.sender, got.phone, got.name, got.at, got.text, got.quote, got.button) == \
        ("wamid.1", ANA, ANA_PHONE, "Ana", 1763100000.0, "hello", "wamid.ours", "")


def test_messages_are_read_oldest_first_and_matched_to_their_own_contact():
    late = msg("wamid.late", "second", at=200, sender=BEN, phone="", name="Ben")
    early = msg("wamid.early", "first", at=100)
    got = wg.read_messages(delivery(late, early))
    assert [(g.message_id, g.name) for g in got] == [("wamid.early", "Ana"), ("wamid.late", "Ben")]


def test_a_sender_without_a_bsuid_is_their_number_and_one_without_a_number_has_none():
    [no_bsuid] = wg.read_messages(delivery(msg("wamid.1", sender="")))
    [no_phone] = wg.read_messages(delivery(msg("wamid.2", phone="")))
    assert (no_bsuid.sender, no_bsuid.phone) == (ANA_PHONE, ANA_PHONE) and (no_phone.sender, no_phone.phone) == (ANA, "")


AHMED = {"wa_id": "96890000000", "user_id": "OM.777", "profile": {"name": "Ahmed"}}


def test_one_contact_with_another_bsuid_lends_the_sender_nothing():
    # The one contact is someone else (its BSUID isn't the message's): never its number, which would be matched
    # against a number added ahead and re-key that person's decision to this sender (whatsapp_cloud._names_another).
    [got] = wg.read_messages(delivery((msg("wamid.1", phone="")[0], AHMED)))
    assert (got.sender, got.phone, got.name) == (ANA, "", "")


def test_one_contact_with_another_number_lends_the_sender_nothing():
    [got] = wg.read_messages(delivery((msg("wamid.1", sender="")[0], AHMED)))
    assert (got.sender, got.phone, got.name) == (ANA_PHONE, ANA_PHONE, "")


def test_one_contact_naming_only_the_sender_still_gives_the_name():
    [got] = wg.read_messages(delivery((msg("wamid.1", phone="")[0], {"profile": {"name": "Lena"}})))
    assert (got.sender, got.phone, got.name) == (ANA, "", "Lena")


def test_a_number_that_isnt_digits_is_not_taken_as_one():
    [got] = wg.read_messages(delivery(msg("wamid.1", phone="+1 555; drop")))
    assert (got.sender, got.phone) == (ANA, "")


def test_a_stop_tap_carries_its_button_id_and_the_message_it_was_on():
    [tap] = wg.read_messages(delivery(msg("wamid.t", button="stop:ttask_1", quote="wamid.long")))
    assert (tap.button, tap.text, tap.quote) == ("stop:ttask_1", "Stop", "wamid.long")


@pytest.mark.parametrize("kind,node,text", [
    ("image", {"caption": "the chart"}, "the chart"), ("image", {}, "[image]"),
    ("audio", {"voice": True}, "[voice message]"), ("audio", {}, "[audio]"),
    ("document", {"filename": "q3.pdf"}, "[document: q3.pdf]"), ("location", {}, "[location]"),
    ("contacts", None, "[contact]"), ("sticker", {}, "[sticker]")])
def test_media_is_its_caption_or_a_placeholder(kind, node, text):
    m, c = msg("wamid.m", kind=kind)
    if node is not None:
        m[kind] = node
    [got] = wg.read_messages(delivery((m, c)))
    assert got.text == text


@pytest.mark.parametrize("kind", ["reaction", "system", "unsupported"])
def test_reactions_system_and_unsupported_messages_are_not_read(kind):
    assert wg.read_messages(delivery(msg("wamid.x", kind=kind))) == []


def test_statuses_junk_and_messages_without_a_sender_or_id_read_as_nothing():
    assert wg.read_messages(delivery(statuses=[{"id": "wamid.out1", "status": "read"}])) == []
    m, c = msg("wamid.x", sender="", phone="")
    nobody = delivery((m, {}))
    no_id = delivery(msg(""))
    for junk in ({}, {"entry": "x"}, {"entry": [1, {"changes": [None, {"value": []}]}]}, nobody, no_id,
                 {"entry": [{"changes": [{"field": "messages", "value": {"messages": [1, {"type": 3}]}}]}]}):
        assert wg.read_messages(junk) == []


def test_a_change_that_isnt_messages_is_not_read():
    d = delivery(msg("wamid.1"))
    d["entry"][0]["changes"][0]["field"] = "smb_message_echoes"
    assert wg.read_messages(d) == []


# ── where a reply goes ──
def test_a_reply_goes_to_the_number_on_the_message_else_to_the_bsuid(w):
    send(w, msg("wamid.1"))
    send(w, msg("wamid.2", sender=BEN, phone="", name="Ben"))
    assert [to for to, _, _ in texts(w)] == [ANA_PHONE, BEN]


def test_a_chat_that_is_a_number_is_written_to_as_it_is(w):
    assert run(wo.address_of(w.aid, ANA_PHONE)) == ANA_PHONE
    assert run(wo.address_of(w.aid, ANA, "+" + ANA_PHONE)) == ANA_PHONE


def test_the_number_kept_on_a_person_follows_what_meta_last_sent(w):
    allow(w)                                              # approved by code, no number kept yet
    assert run(core.get_peer(w.aid, "user", ANA))["phone"] == "" and run(wo.address_of(w.aid, ANA)) == ANA
    send(w, msg("wamid.1"))
    assert run(core.get_peer(w.aid, "user", ANA))["phone"] == "+" + ANA_PHONE
    assert run(wo.address_of(w.aid, ANA)) == ANA_PHONE
    send(w, msg("wamid.2", phone=""))                     # they stopped sharing it: never written to it again
    assert run(core.get_peer(w.aid, "user", ANA))["phone"] == "" and run(wo.address_of(w.aid, ANA)) == ANA


def test_a_result_goes_to_the_number_the_person_last_wrote_from(w):
    allow(w)
    send(w, msg("wamid.1", phone="15550100009"))
    port = run(wo._port(w.acct))
    run(port.result(w.started[0], "done", 3))
    assert texts(w)[-1][:2] == ("15550100009", "done")


# ── people ────────────────────────────────────────────────────────────
def test_a_stranger_gets_one_pairing_prompt_a_day_and_nothing_is_stored(w):
    send(w, msg("wamid.1"))
    [(to, text, quote)] = texts(w)
    peer = run(core.get_peer(w.aid, "user", ANA))
    assert to == ANA_PHONE and "approve code" in text and quote is None
    assert peer["state"] == "pending" and peer["phone"] == "+" + ANA_PHONE and peer["title"] == "Ana" and peer["prompted_at"]
    send(w, msg("wamid.2"))
    assert len(texts(w)) == 1 and wi.DROPS["pairing, prompted today"] == 1
    assert not run(core.get_message(w.aid, ANA, "wamid.1")) and not w.started


def test_the_prompt_goes_again_after_a_day(w):
    send(w, msg("wamid.1"))
    pid = core.peer_id(w.aid, "user", ANA)
    day_ago = core.ts(time.time() - wi.PAIRING_PROMPT_EVERY_S - 1)
    w.g[pid].update({"prompted_at": day_ago, "expires_at": day_ago})
    send(w, msg("wamid.2"))
    assert len(texts(w)) == 2


def test_with_every_code_taken_the_stranger_gets_nothing_and_is_prompted_later(w):
    for i in range(core.PAIRING_MAX_PENDING):
        run(core.request_pairing(w.aid, f"US.{i}000000000", "someone"))
    send(w, msg("wamid.1"))
    assert not texts(w) and wi.DROPS["pairing, no code free"] == 1
    assert not (run(core.get_peer(w.aid, "user", ANA)) or {}).get("prompted_at")


def test_someone_added_by_phone_number_is_admitted_and_rekeyed_to_their_bsuid(w):
    run(core.decide_peer(w.aid, "user", "+1 555 010 0002", "allowed", OWNER, channel="whatsapp"))
    send(w, msg("wamid.1"))
    assert len(w.started) == 1
    peer = run(core.get_peer(w.aid, "user", ANA))
    assert peer["state"] == "allowed" and peer["phone"] == "+" + ANA_PHONE and peer["title"] == "Ana"
    assert not run(core.get_peer(w.aid, "user", "tel:+" + ANA_PHONE))


def test_a_lone_contact_naming_someones_number_never_takes_their_place(w):
    # Ana is allowed by her number. A message from Ben (no number of his own) whose one contact is Ana's number
    # under another BSUID: Ben gets the pairing prompt, and Ana's decision stays on her number for her.
    run(core.decide_peer(w.aid, "user", "+1 555 010 0002", "allowed", OWNER, channel="whatsapp"))
    send(w, (msg("wamid.1", sender=BEN, phone="")[0], {"wa_id": ANA_PHONE, "user_id": "OM.777", "profile": {"name": "Ana"}}))
    assert not w.started and "approve code" in texts(w)[0][1]
    assert run(core.get_peer(w.aid, "user", "tel:+" + ANA_PHONE))["state"] == "allowed"
    assert run(core.get_peer(w.aid, "user", BEN))["state"] == "pending"


def test_someone_who_hides_their_number_cant_be_matched_by_it(w):
    run(core.decide_peer(w.aid, "user", "+15550100002", "allowed", OWNER, channel="whatsapp"))
    send(w, msg("wamid.1", phone=""))
    assert not w.started and "approve code" in texts(w)[0][1]


def test_a_person_who_wrote_can_be_blocked_by_their_bsuid_and_gets_nothing(w):
    allow(w)
    assert core.person_key(ANA, "whatsapp") == ANA and core.person_key("US.ENT.abc123", "whatsapp") == "US.ENT.abc123"
    run(core.decide_peer(w.aid, "user", ANA, "blocked", OWNER, channel="whatsapp"))
    send(w, msg("wamid.1"))
    assert not w.started and not texts(w) and wi.DROPS["not admitted"] == 1


def test_a_paused_account_reads_nothing(w):
    allow(w)
    w.acct = {**w.acct, "status": "paused"}
    send(w, msg("wamid.1"))
    assert not w.started and not w.calls


# ── a message ─────────────────────────────────────────────────────────
def test_a_message_starts_a_turn_with_no_reaction_of_its_own(w):
    allow(w)
    send(w, msg("wamid.1", "summarise the week"))
    [task] = w.started
    assert (task["chat_id"], task["thread_key"], task["trigger_message_id"], task["speaker"]) == \
        (ANA, core.DM_THREAD, "wamid.1", ANA)
    stored = run(core.get_message(w.aid, ANA, "wamid.1"))
    assert stored["text"] == "summarise the week" and stored["sender_label"] == "Ana"
    assert not reactions(w) and not texts(w)                       # the ack comes with the turn's begin (the port)


def test_a_message_meta_sends_again_starts_nothing_twice(w):
    allow(w)
    send(w, msg("wamid.1"))
    send(w, msg("wamid.1"))
    assert len(w.started) == 1 and wi.DROPS["redelivered"] == 1


def test_a_message_sent_again_after_its_task_ended_moves_the_conversation_on_not_at_all(w):
    allow(w)
    send(w, msg("wamid.1"))
    run(core.finish_turn(w.started[0]["id"], core.TASK_DONE))
    send(w, msg("wamid.1"))                                         # Meta resends for days
    assert run(core.get_chat(w.aid, ANA))["dm_thread"] == core.DM_THREAD and len(w.started) == 1


def test_a_message_while_the_task_runs_waits_with_the_followup_reaction(w):
    allow(w)
    send(w, msg("wamid.1", at=time.time() - 5), msg("wamid.2", "and the month"))
    assert len(w.started) == 1 and w.started[0]["trigger_message_id"] == "wamid.1"
    assert reactions(w) == [("wamid.2", core.FOLLOWUP_REACTION)]
    assert run(core.get_message(w.aid, ANA, "wamid.2"))["queued"] and task_of(w)["followup"] is True


def test_with_the_ack_set_to_none_a_followup_waits_without_a_reaction(w):
    w.make(ack_reaction="")
    allow(w)
    send(w, msg("wamid.1", at=time.time() - 5), msg("wamid.2"))
    assert not reactions(w) and run(core.get_message(w.aid, ANA, "wamid.2"))["queued"]


def test_messages_are_handled_oldest_first_whatever_order_meta_sent_them(w):
    allow(w)
    send(w, msg("wamid.2", at=time.time()), msg("wamid.1", at=time.time() - 10))
    assert w.started[0]["trigger_message_id"] == "wamid.1" and reactions(w) == [("wamid.2", core.FOLLOWUP_REACTION)]


def test_after_the_task_ended_the_next_message_starts_a_new_conversation(w):
    allow(w)
    send(w, msg("wamid.1"))
    run(core.finish_turn(w.started[0]["id"], core.TASK_DONE))
    send(w, msg("wamid.2"))
    first, second = w.started
    assert first["thread_key"] == core.DM_THREAD and second["thread_key"].startswith(core.DM_THREAD + ":")
    assert run(core.get_chat(w.aid, ANA))["dm_thread"] == second["thread_key"]


def test_a_swipe_reply_continues_the_task_it_names_even_after_it_ended(w):
    allow(w)
    send(w, msg("wamid.1"))
    old = w.started[0]
    run(core.store_message(w.aid, chat_id=ANA, message_id="wamid.answer1", thread_key=old["thread_key"], text="done",
                           sender={"platform_id": PNID, "label": "bot"}))      # the answer, as the port keeps it
    run(core.finish_turn(old["id"], core.TASK_DONE))
    send(w, msg("wamid.2"))                                                  # a new conversation
    run(core.finish_turn(w.started[1]["id"], core.TASK_DONE))
    send(w, msg("wamid.3", "one more thing", quote="wamid.answer1"))
    assert w.started[2]["id"] == old["id"] and w.started[2]["trigger_message_id"] == "wamid.3"


def test_a_swipe_reply_to_a_message_we_never_kept_is_an_ordinary_message(w):
    allow(w)
    send(w, msg("wamid.1", quote="wamid.unknown"))
    assert w.started[0]["thread_key"] == core.DM_THREAD


def test_at_capacity_the_person_is_told_and_nothing_starts(w, monkeypatch):
    allow(w)

    async def full(aid):
        return [{"id": f"t{i}", "chat_id": f"other{i}"} for i in range(core.ACCOUNT_MAX_RUNNING)]
    monkeypatch.setattr(core, "running_tasks", full)
    send(w, msg("wamid.1"))
    assert not w.started and texts(w) == [(ANA_PHONE, core.AT_CAPACITY, "wamid.1")]


def test_without_a_binding_nothing_starts(w, monkeypatch):
    allow(w)

    async def none(aid, chat):
        return None
    monkeypatch.setattr(core, "binding_for", none)
    send(w, msg("wamid.1"))
    assert not w.started and wi.DROPS["no binding"] == 1


@pytest.mark.parametrize("name,phone,label", [("Ana", ANA_PHONE, "Ana"), ("", ANA_PHONE, "+" + ANA_PHONE),
                                              ("", "", "WhatsApp user")])
def test_the_speakers_label_is_their_name_else_their_number(w, name, phone, label):
    allow(w)
    send(w, msg("wamid.1", name=name, phone=phone))
    assert run(core.get_message(w.aid, ANA, "wamid.1"))["sender_label"] == label


# ── too old ──────────────────────────────────────────────────────────────────
def test_a_message_too_old_is_kept_not_started_and_noted_once_an_hour(w):
    allow(w)
    old = time.time() - wi.STALE_AFTER_S - 60
    send(w, msg("wamid.1", at=old))
    assert not w.started and texts(w) == [(ANA_PHONE, wi.STALE_NOTE, "wamid.1")]
    assert w.g[core.message_id_of(w.aid, ANA, "wamid.1")]["skipped"] == "1"
    send(w, msg("wamid.2", at=old + 1))
    assert len(texts(w)) == 1 and wi.DROPS["too old"] == 2
    send(w, msg("wamid.3"))                                                  # a fresh one still works
    assert [t["trigger_message_id"] for t in w.started] == ["wamid.3"]


def test_a_message_older_than_the_window_gets_no_note(w):
    allow(w)
    send(w, msg("wamid.1", at=time.time() - wi.WINDOW_S - 60))
    assert not w.started and not texts(w)


# ── held results first ───────────────────────────────────────────────────────
def _held(w, parts=("the answer",)):
    task = run(core.ensure_task(w.aid, ANA, "dm:1", harness_id=HID, requester=ANA))
    run(core.hold_result(task["id"], parts=list(parts), reaction="✅", on=["wamid.asked"], trigger="wamid.asked"))
    return task


def test_held_results_go_out_before_the_new_message_is_handled(w):
    allow(w)
    task = _held(w)
    send(w, msg("wamid.1", "new question"))
    assert texts(w)[0] == (ANA_PHONE, "the answer", "wamid.asked") and ("wamid.asked", "✅") in reactions(w)
    assert not run(core.get_task(task["id"]))["held"] and w.started[0]["trigger_message_id"] == "wamid.1"


def test_a_stop_tap_delivers_what_was_held_too(w):
    allow(w)
    _held(w)
    send(w, msg("wamid.t", button="stop:" + core.task_id("tacc_x", ANA, "dm")))
    assert texts(w)[0][1] == "the answer"


def test_a_message_from_outside_the_window_sends_nothing_held(w):
    allow(w)
    task = _held(w)
    send(w, msg("wamid.1", at=time.time() - wi.WINDOW_S - 60))
    assert not texts(w) and run(core.get_task(task["id"]))["held"]


def test_held_results_that_fail_to_go_never_stop_the_message(w, monkeypatch):
    allow(w)
    _held(w)

    async def boom(account, chat):
        raise RuntimeError("store down")
    monkeypatch.setattr(wo, "deliver_held", boom)
    send(w, msg("wamid.1"))
    assert len(w.started) == 1


def test_a_redelivered_message_sends_nothing_held_again(w):
    allow(w)
    send(w, msg("wamid.1"))
    _held(w)
    send(w, msg("wamid.1"))
    assert not texts(w)


# ── Stop ─────────────────────────────────────────────────────────────────────
def test_a_stop_tap_cancels_its_own_task_only(w):
    allow(w)
    send(w, msg("wamid.1"))
    tid = w.started[0]["id"]
    other = run(core.ensure_task(w.aid, BEN, core.DM_THREAD, harness_id=HID, requester=BEN))
    send(w, msg("wamid.t1", button=f"stop:{other['id']}"))                   # someone else's task: nothing
    send(w, msg("wamid.t2", button="stop:" + core.task_id(w.aid, ANA, "dm:never")))
    send(w, msg("wamid.t4", button="stop:" + w.aid))                          # not a task's id: never read
    assert not w.cancelled and wi.DROPS["unknown button"] == 1
    send(w, msg("wamid.t3", button=f"stop:{tid}"))
    assert w.cancelled == [tid] and len(w.started) == 1 and not texts(w)


@pytest.mark.parametrize("ended", [core.TASK_DONE, core.TASK_STOPPED, core.TASK_FAILED])
def test_a_stop_tap_on_a_task_that_has_ended_says_nothing_runs(w, ended):
    # the button stays on the chat after the answer (WhatsApp can't take a message back): a tap on it is answered as
    # the word `stop` is, quoting the tap
    allow(w)
    send(w, msg("wamid.1"))
    tid = w.started[0]["id"]
    run(core.finish_turn(tid, ended))
    w.calls.clear()
    send(w, msg("wamid.t", button=f"stop:{tid}"))
    assert texts(w) == [(ANA_PHONE, wi.NOTHING_TO_STOP, "wamid.t")]
    assert not w.cancelled and len(w.started) == 1


def test_a_stop_tap_on_a_running_task_says_nothing_even_when_its_cancel_fails(w, monkeypatch):
    # "Nothing is running" by the task's status, never by cancel's answer: a cancel the gateway refused still runs
    allow(w)
    send(w, msg("wamid.1"))
    tid = w.started[0]["id"]
    assert run(core.get_task(tid))["status"] == core.TASK_RUNNING

    async def refused(account, task):
        w.cancelled.append(task["id"])
        return False
    monkeypatch.setattr(wi.turns, "cancel", refused)
    send(w, msg("wamid.t", button=f"stop:{tid}"))
    assert w.cancelled == [tid] and not texts(w)


def test_a_stop_tap_on_no_task_of_this_chat_gets_no_answer(w):
    allow(w)
    other = run(core.ensure_task(w.aid, BEN, core.DM_THREAD, harness_id=HID, requester=BEN))
    send(w, msg("wamid.t1", button=f"stop:{other['id']}"))                   # someone else's, ended or not
    send(w, msg("wamid.t2", button="stop:" + core.task_id(w.aid, ANA, "dm:never")))
    send(w, msg("wamid.t3", button="other:1"))
    assert not texts(w) and not w.cancelled


def test_a_button_that_isnt_stop_does_nothing(w):
    allow(w)
    send(w, msg("wamid.t", button="other:1"))
    assert not w.cancelled and not w.started and wi.DROPS["unknown button"] == 1


@pytest.mark.parametrize("word", ["stop", "Stop", " STOP. ", "stop!"])
def test_the_word_stop_cancels_what_runs_in_the_chat(w, word):
    allow(w)
    send(w, msg("wamid.1", at=time.time() - 5))
    send(w, msg("wamid.2", word))
    assert w.cancelled == [w.started[0]["id"]] and len(w.started) == 1 and not texts(w)


def test_the_word_stop_with_nothing_running_says_so(w):
    allow(w)
    send(w, msg("wamid.1", "stop"))
    assert texts(w) == [(ANA_PHONE, wi.NOTHING_TO_STOP, "wamid.1")] and not w.started


def test_a_sentence_with_stop_in_it_is_a_request(w):
    allow(w)
    send(w, msg("wamid.1", "stop the deploy job"))
    assert len(w.started) == 1 and not w.cancelled


def test_a_stop_message_after_the_task_ended_starts_no_new_conversation(w):
    allow(w)
    send(w, msg("wamid.1"))
    run(core.finish_turn(w.started[0]["id"], core.TASK_DONE))
    send(w, msg("wamid.2", "stop"))
    assert run(core.get_chat(w.aid, ANA))["dm_thread"] == core.DM_THREAD


# ── the rest of a delivery ───────────────────────────────────────────────────
def test_metas_errors_are_logged_by_code_only(w, caplog):
    with caplog.at_level("WARNING", logger="harness.tag"):
        send(w, errors=[{"code": 131051, "title": "Unsupported message type", "message": "secret details"}])
    assert "131051" in caplog.text and "secret details" not in caplog.text


def test_statuses_start_nothing(w):
    allow(w)
    send(w, statuses=[{"id": "wamid.out1", "status": "failed", "errors": [{"code": 131047}]}])
    assert not w.calls and not w.started


def _kept(w):
    x = run(core.account_extra(w.aid))
    return x["send_failed_at"], x["send_failed_code"]


def test_a_failed_status_is_a_warning_by_code_and_kept_as_a_refused_reply(w, caplog):
    # Meta took the message and couldn't deliver it: no error on the send, only a `failed` status later
    st = [{"id": "wamid.out1", "status": "failed", "recipient_id": ANA_PHONE,
           "errors": [{"code": 131047, "title": "Re-engagement message", "message": "more than 24 hours"}]},
          {"id": "wamid.out2", "status": "failed", "recipient_id": ANA_PHONE, "errors": [{"code": 131026}]},
          {"id": "wamid.out3", "status": "delivered", "recipient_id": ANA_PHONE}]
    with caplog.at_level("WARNING", logger="harness.tag"):
        send(w, statuses=st)
    assert "131047" in caplog.text and "131026" in caplog.text
    assert ANA_PHONE not in caplog.text and "24 hours" not in caplog.text
    at, code = _kept(w)
    assert at and code == "131026"                                   # the delivery's last


def test_statuses_that_went_keep_nothing(w):
    send(w, statuses=[{"id": "wamid.out1", "status": "sent"}, {"id": "wamid.out1", "status": "read"}])
    assert _kept(w) == ("", "")


def test_a_failed_status_without_a_code_or_with_junk_reads_as_unknown():
    p = delivery(statuses=[{"status": "failed"}, {"status": "failed", "errors": [{"code": "x<script>"}]}, "junk",
                           {"status": "failed", "errors": ["junk"]}])
    assert wg.failed_statuses(p) == ["?", "?", "?"]
    assert wg.failed_statuses({"entry": [1, {"changes": [None, {"value": []}]}]}) == []


def test_a_reply_refused_on_its_call_is_kept_but_not_one_past_the_window(w, monkeypatch):
    async def refusing(token, pnid, to, text, quote=None):
        raise w.error
    monkeypatch.setattr(wg, "send_text", refusing)
    w.error = wg.GraphError(wg.OUTSIDE_WINDOW, "send_text", "131047: Re-engagement message", 131047)
    run(wi._say(w.acct, TOKEN, ANA, wi.NOTHING_TO_STOP, phone=ANA_PHONE))
    assert _kept(w) == ("", "")
    w.error = wg.GraphError(wg.BAD_REQUEST, "send_text", "131030: Recipient not in allowed list", 131030)
    run(wi._say(w.acct, TOKEN, ANA, wi.NOTHING_TO_STOP, phone=ANA_PHONE))
    assert _kept(w)[1] == "131030"
