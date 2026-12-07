"""Harness Tag core (harness_tag/core.py): accounts, admission, messages and tasks.

Each test runs on the real record store (a SQLite file of its own), with its create-only, compare-and-set and range
semantics, so a redelivered update, two racing turns and an expired pairing code behave as live."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import pytest

import _tag_store  # noqa: E402
from harness_tag import core  # noqa: E402

ORG, OWNER, HARNESS, OTHER_HARNESS = "org.acme.1a2b3c4d", "member.owner.acme.co", "hr_main", "hr_other"
BOT = "8123456789"


@pytest.fixture
def g(monkeypatch, tmp_path):
    monkeypatch.setattr(core, "SWEEP_PACE_S", 0)
    return _tag_store.install(monkeypatch, tmp_path)


@pytest.fixture
def clock(monkeypatch):
    t = {"now": 1_790_000_000.0}
    monkeypatch.setattr(core, "_now", lambda: t["now"])
    return t


async def _account(**settings):
    return await core.create_account(org_id=ORG, owner_member=OWNER, channel="telegram", external_account_id=BOT,
                                     harness_id=HARNESS, account_label="@acme_helper_bot",
                                     settings=settings)


# ── Accounts and bindings ────────────────────────────────────────────────────
async def test_account_id_is_the_shape_a_hook_admits(g, clock):
    import re
    acct = await _account()
    assert re.fullmatch(r"tacc_[0-9a-f]{32}", acct["id"]) and core.is_account_id(acct["id"])
    assert not core.is_account_id("tacc_../x") and not core.is_account_id(acct["id"] + "0")
    assert core.secret_name(acct["id"], "bot-token") == f"tag-{acct['id'].replace('_', '-')}-bot-token"


async def test_new_account_is_connecting_with_defaults_and_bound(g, clock):
    acct = await _account()
    assert acct["status"] == "connecting"
    assert acct["settings"]["dm_policy"] == "pairing" and acct["settings"]["group_policy"] == "allowlist"
    assert acct["settings"]["history_limit"] == 50 and "monthly_cap_usd" not in acct["settings"]
    assert await core.harness_for(acct["id"], "-100123") == HARNESS
    assert [a["id"] for a in await core.accounts_for_harness(HARNESS)] == [acct["id"]]
    assert (await core.find_account("telegram", BOT))["id"] == acct["id"]


@pytest.mark.parametrize("patch", [{"dm_policy": "everyone"}, {"history_limit": 0}, {"history_limit": 999},
                                   {"monthly_cap_usd": 20}, {"token": "x"}, {"ack_reaction": "too long emoji"}])
async def test_bad_settings_are_refused(g, clock, patch):
    acct = await _account()
    with pytest.raises(core.TagError):
        await core.update_settings(acct["id"], patch)


async def test_settings_merge(g, clock):
    acct = await _account()
    merged = await core.update_settings(acct["id"], {"group_policy": "open", "history_limit": 20})
    assert merged["group_policy"] == "open" and merged["history_limit"] == 20 and merged["dm_policy"] == "pairing"
    assert (await core.get_account(acct["id"]))["settings"] == merged


async def test_a_chat_binding_overrides_the_default(g, clock):
    acct = await _account()
    await core.set_binding(acct["id"], OTHER_HARNESS, peer="-100777")
    assert await core.harness_for(acct["id"], "-100777") == OTHER_HARNESS
    assert await core.harness_for(acct["id"], "-100123") == HARNESS


# ── Who it answers: anyone admitted, as the harness ─────────────
async def test_a_binding_is_only_which_harness_answers(g, clock):
    acct = await _account()
    b = await core.binding_for(acct["id"], "-100123")
    assert set(b) == {"id", "account_id", "peer", "harness_id"} and b["harness_id"] == HARNESS


async def test_a_disconnect_erases_everything_the_account_kept_and_frees_its_bot(g, clock):
    """Deleting a connection removes its records at once: its bindings, people and groups, chats, messages and tasks, and
    the account. Another account's stay."""
    acct = await _account()
    other = await core.create_account(org_id=ORG, owner_member=OWNER, channel="telegram", external_account_id="999",
                                      harness_id=HARNESS, account_label="@other_bot", settings={})
    for a in (acct, other):
        await core.set_chat(a["id"], "-100123", chat_notes="standup at 10")
        await core.ensure_task(a["id"], "-100123", core.MAIN_THREAD, harness_id=HARNESS, requester="42")
        await core.decide_peer(a["id"], "group", "-100123", "allowed", OWNER)
        await core.store_message(a["id"], chat_id="-100123", message_id="1", thread_key="x",
                                 sender={"platform_id": "42"}, text="hi")
    await core.delete_account(acct["id"])
    assert not [v for v in g.values() if acct["id"] in (v["id"], v.get("account_id"))]
    assert {v["label"] for v in g.values() if other["id"] in (v["id"], v.get("account_id"))} == {
        core.ACCOUNT, core.BINDING, core.CHAT, core.TASK, core.PEER, core.MESSAGE}
    assert await core.get_account(acct["id"]) is None and await core.find_account("telegram", BOT) is None
    assert [a["id"] for a in await core.accounts_for_harness(HARNESS)] == [other["id"]]
    again = await _account()                                                   # the same bot, a new account
    assert again["id"] != acct["id"] and (await core.find_account("telegram", BOT))["id"] == again["id"]


async def test_a_turn_still_writing_after_a_disconnect_leaves_nothing_behind(g, clock):
    acct = await _account()
    t = await core.ensure_task(acct["id"], "-1", "x", harness_id=HARNESS, requester="42")
    await core.delete_account(acct["id"])
    await core.note_turn(t["id"], response_id="resp_1", beat="1")
    await core.finish_turn(t["id"], core.TASK_DONE)
    await core.set_account_status(acct["id"], "paused")
    assert t["id"] not in g and acct["id"] not in g


@pytest.mark.parametrize("who,key", [("123456789", "123456789"), (" 42 ", "42"), ("@Alice_Bot", "@alice_bot"),
                                     ("alice_b", "@alice_b"), ("@abcd", "@abcd")])
def test_a_person_added_ahead_is_kept_by_id_or_username(who, key):
    assert core.person_key(who) == key


@pytest.mark.parametrize("who", ["", "0123", "-5", "@ab", "@1alice", "alice bot", "@" + "a" * 33, "https://t.me/alice"])
def test_anything_else_is_refused_in_plain_words(who):
    with pytest.raises(core.TagError, match="Telegram user ID"):
        core.person_key(who)


async def test_an_added_username_is_pinned_to_the_id_on_the_first_dm(g, clock):
    acct = await _account(dm_policy="allowlist")
    p = await core.decide_peer(acct["id"], "user", "@Alice", "allowed", OWNER)
    assert p["external_id"] == "@alice"
    assert await core.admission(acct, is_group=False, chat_id="501", sender_id="501") == core.DENY
    assert await core.admission(acct, is_group=False, chat_id="502", sender_id="502", username="bob") == core.DENY
    assert await core.admission(acct, is_group=False, chat_id="501", sender_id="501", username="ALICE",
                                label="Alice Ng") == core.ALLOW
    pinned = await core.get_peer(acct["id"], "user", "501")
    assert pinned["state"] == "allowed" and pinned["username"] == "alice" and pinned["decided_by"] == OWNER
    assert pinned["title"] == "Alice Ng"
    assert await core.get_peer(acct["id"], "user", "@alice") is None          # the username no longer admits anyone
    assert await core.admission(acct, is_group=False, chat_id="503", sender_id="503", username="alice") == core.DENY
    assert await core.admission(acct, is_group=False, chat_id="501", sender_id="501", username="renamed") == core.ALLOW


async def test_a_blocked_id_wins_over_an_added_username(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "user", "501", "blocked", OWNER)
    await core.decide_peer(acct["id"], "user", "@alice", "allowed", OWNER)
    assert await core.admission(acct, is_group=False, chat_id="501", sender_id="501", username="alice") == core.DENY
    assert await core.get_peer(acct["id"], "user", "@alice") is None          # settled: it admits no one later
    assert (await core.get_peer(acct["id"], "user", "501"))["state"] == "blocked"


# ── a review's cases: usernames, blocks and renames ──────────────────────────
async def test_a_person_blocked_by_username_stays_blocked_after_renaming(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "group", "-100777", "allowed", OWNER)
    await core.decide_peer(acct["id"], "user", "@mallory", "blocked", OWNER)
    group = dict(is_group=True, chat_id="-100777", sender_id="601")
    assert await core.admission(acct, **group, username="mallory") == core.DENY
    assert await core.admission(acct, **group, username="mallory_2") == core.DENY                       # renamed
    assert await core.admission(acct, is_group=False, chat_id="601", sender_id="601") == core.DENY       # no username: no code
    wide = {**acct, "settings": {**acct["settings"], "dm_policy": "open", "group_policy": "open"}}
    assert await core.admission(wide, is_group=True, chat_id="-1", sender_id="601", username="x") == core.DENY


async def test_an_added_username_is_settled_when_its_owner_writes_only_in_groups(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "group", "-100777", "allowed", OWNER)
    await core.decide_peer(acct["id"], "user", "777", "allowed", OWNER)
    await core.decide_peer(acct["id"], "user", "@ben_o", "allowed", OWNER)
    assert await core.admission(acct, is_group=True, chat_id="-100777", sender_id="777", username="ben_o") == core.ALLOW
    assert await core.admission(acct, is_group=False, chat_id="888", sender_id="888", username="ben_o") == core.PAIR


async def test_an_added_username_of_a_person_blocked_by_id_admits_nobody_else(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "user", "@alice", "allowed", OWNER)
    await core.decide_peer(acct["id"], "user", "501", "blocked", OWNER)
    assert await core.admission(acct, is_group=False, chat_id="501", sender_id="501", username="alice") == core.DENY
    assert await core.admission(acct, is_group=False, chat_id="503", sender_id="503", username="alice") == core.PAIR


async def test_an_added_username_first_seen_in_a_group_is_pinned_to_the_id(g, clock):
    acct = await _account(group_policy="open")
    await core.decide_peer(acct["id"], "user", "@cara", "allowed", OWNER)
    assert await core.admission(acct, is_group=True, chat_id="-1", sender_id="702", username="cara") == core.ALLOW
    assert await core.get_peer(acct["id"], "user", "@cara") is None
    assert (await core.get_peer(acct["id"], "user", "702"))["state"] == "allowed"
    assert await core.admission(acct, is_group=False, chat_id="702", sender_id="702", username="cara_new") == core.ALLOW


async def test_settling_a_username_never_writes_over_a_block_placed_meanwhile(g, clock, monkeypatch):
    acct = await _account()
    await core.decide_peer(acct["id"], "user", "@danny_o", "allowed", OWNER)
    real, blocked = core.get_peer, []

    async def owner_blocks_during_the_pin(aid, kind, ext):
        if ext == "@danny_o" and not blocked and await real(aid, "user", "703"):   # ID row written: the owner blocks now
            blocked.append(1)
            await core.decide_peer(aid, "user", "@danny_o", "blocked", OWNER)
        return await real(aid, kind, ext)
    monkeypatch.setattr(core, "get_peer", owner_blocks_during_the_pin)
    assert await core.admission(acct, is_group=False, chat_id="703", sender_id="703", username="danny_o") == core.DENY
    assert (await real(acct["id"], "user", "703"))["state"] == "blocked"


async def test_a_blocked_person_is_refused_in_approved_groups_and_under_open_policies(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "group", "-100777", "allowed", OWNER)
    await core.decide_peer(acct["id"], "user", "501", "blocked", OWNER)
    group = dict(is_group=True, chat_id="-100777")
    assert await core.admission(acct, **group, sender_id="501") == core.DENY          # blocked by ID, in a group
    assert await core.admission(acct, **group, sender_id="502") == core.ALLOW
    wide = {**acct, "settings": {**acct["settings"], "dm_policy": "open", "group_policy": "open"}}
    assert await core.admission(wide, is_group=False, chat_id="501", sender_id="501") == core.DENY
    assert await core.admission(wide, is_group=True, chat_id="-1", sender_id="501") == core.DENY
    assert await core.admission(wide, is_group=False, chat_id="503", sender_id="503") == core.ALLOW


async def test_a_blocked_username_is_refused_not_offered_a_code(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "group", "-100777", "allowed", OWNER)
    await core.decide_peer(acct["id"], "user", "@mallory", "blocked", OWNER)
    assert await core.admission(acct, is_group=False, chat_id="601", sender_id="601", username="Mallory") == core.DENY
    assert await core.admission(acct, is_group=True, chat_id="-100777", sender_id="601", username="mallory") == core.DENY
    assert await core.admission(acct, is_group=False, chat_id="602", sender_id="602", username="someone") == core.PAIR


async def test_someone_allowed_by_id_drops_their_added_username(g, clock):
    """Otherwise it waits for a first message that never comes, and admits whoever takes the username next."""
    acct = await _account()
    await core.decide_peer(acct["id"], "user", "777", "allowed", OWNER)
    await core.decide_peer(acct["id"], "user", "@ben_o", "allowed", OWNER)
    assert await core.admission(acct, is_group=False, chat_id="777", sender_id="777", username="Ben_O") == core.ALLOW
    assert await core.get_peer(acct["id"], "user", "@ben_o") is None
    assert await core.admission(acct, is_group=False, chat_id="888", sender_id="888", username="ben_o") == core.PAIR


async def test_an_added_id_is_admitted_without_a_code(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "user", "777", "allowed", OWNER)
    assert (await core.get_peer(acct["id"], "user", "777"))["title"] == ""
    assert await core.admission(acct, is_group=False, chat_id="777", sender_id="777", username="Ben_O",
                                label="Ben Okafor") == core.ALLOW
    p = await core.get_peer(acct["id"], "user", "777")
    assert (p["title"], p["username"]) == ("Ben Okafor", "ben_o")                # named on their first message
    await core.admission(acct, is_group=False, chat_id="777", sender_id="777", username="renamed", label="B")
    assert (await core.get_peer(acct["id"], "user", "777"))["title"] == "Ben Okafor"   # once, not every message
    assert await core.admission(acct, is_group=False, chat_id="778", sender_id="778") == core.PAIR


async def test_the_turn_records_who_asked(g, clock):
    acct = await _account()
    t = await core.ensure_task(acct["id"], "501", "dm", harness_id=HARNESS, requester="501")
    await core.note_turn(t["id"], speaker="501", acted_for="member.x")
    t = await core.get_task(t["id"])
    assert t["speaker"] == "501" and "acted_for" not in t


# ── Admission ────────────────────────────────────────────────────────────────
async def test_a_new_group_waits_for_the_owner(g, clock):
    acct = await _account()
    peer = await core.group_joined(acct["id"], "-100123", "Ops")
    assert peer["state"] == "pending"
    assert await core.admission(acct, is_group=True, chat_id="-100123", sender_id="42") == core.DENY
    await core.decide_peer(acct["id"], "group", "-100123", "allowed", OWNER)
    assert await core.admission(acct, is_group=True, chat_id="-100123", sender_id="42") == core.ALLOW


# ── A group upgraded to a supergroup ────────────────────────────
OLD, NEW = "-4001", "-1004001"


async def test_an_upgraded_group_keeps_its_approval_settings_harness_and_last_messages(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "group", OLD, "allowed", OWNER, title="Ops")
    await core.set_chat(acct["id"], OLD, chat_notes="weekly report on Fridays")
    await core.set_binding(acct["id"], OTHER_HARNESS, peer=OLD)
    for i in range(5):
        clock["now"] += 1
        await core.store_message(acct["id"], chat_id=OLD, message_id=str(10 + i), thread_key=f"msg:{10 + i}",
                                 sender={"platform_id": "501", "label": "Ana"}, text=f"m{i}")
    assert await core.group_migrated(acct["id"], OLD, NEW, "Ops", keep=3) == "allowed"
    p = await core.get_peer(acct["id"], "group", NEW)
    assert (p["state"], p["title"], p["decided_by"]) == ("allowed", "Ops", OWNER)
    assert await core.get_peer(acct["id"], "group", OLD) is None             # one row in the console, not two
    assert (await core.get_chat(acct["id"], NEW))["chat_notes"] == "weekly report on Fridays"
    assert await core.harness_for(acct["id"], NEW) == OTHER_HARNESS
    assert [m["text"] for m in await core.recent_messages(acct["id"], NEW, 50)] == ["m2", "m3", "m4"]
    assert await core.admission(acct, is_group=True, chat_id=NEW, sender_id="42") == core.ALLOW
    assert await core.group_migrated(acct["id"], OLD, NEW, "Ops", keep=3) == ""      # a redelivery does nothing


async def test_an_upgrade_moves_the_last_messages_with_their_files(g, clock):
    """A moved message keeps its attachments (SaaS #408, HAR-158): a file's ref is the bot's own, so a turn on the new
    id still fetches it. A message without any gets none."""
    acct = await _account()
    await core.decide_peer(acct["id"], "group", OLD, "allowed", OWNER)
    photo = {"kind": "photo", "ref": "AgAD-ref", "uid": "u1", "name": "shot.jpg", "mime": "image/jpeg", "size": 1200}
    await core.store_message(acct["id"], chat_id=OLD, message_id="10", thread_key="msg:10",
                             sender={"platform_id": "501", "label": "Ana"}, text="see this", files=[photo])
    clock["now"] += 1
    await core.store_message(acct["id"], chat_id=OLD, message_id="11", thread_key="msg:11",
                             sender={"platform_id": "501", "label": "Ana"}, text="no file")
    assert await core.group_migrated(acct["id"], OLD, NEW, "Ops", keep=50) == "allowed"
    moved = await core.recent_messages(acct["id"], NEW, 50)
    assert [(m["text"], m["files"]) for m in moved] == [("see this", [photo]), ("no file", [])]


async def test_an_upgrade_never_lets_a_blocked_group_in_and_never_overrides_a_decision_on_the_new_id(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "group", OLD, "blocked", OWNER)
    await core.group_joined(acct["id"], NEW, "Ops")                         # the new id was seen first: pending
    assert await core.group_migrated(acct["id"], OLD, NEW, "Ops", keep=50) == "blocked"
    assert await core.admission(acct, is_group=True, chat_id=NEW, sender_id="42") == core.DENY
    await core.decide_peer(acct["id"], "group", "-4002", "allowed", OWNER)
    await core.decide_peer(acct["id"], "group", "-1004002", "blocked", OWNER)   # decided after the upgrade
    assert await core.group_migrated(acct["id"], "-4002", "-1004002", "Ops", keep=50) == "blocked"
    assert await core.group_migrated(acct["id"], "-9", "-1009", "Never seen", keep=50) == ""


async def test_an_upgrade_of_a_group_the_bot_had_left_waits_for_approval_again(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "group", OLD, "allowed", OWNER)
    await core.group_left(acct["id"], OLD)                                  # removed from it before the upgrade
    assert await core.group_migrated(acct["id"], OLD, NEW, "Ops", keep=50) == "pending"
    p = await core.get_peer(acct["id"], "group", NEW)
    assert (p["state"], p["blocked_reason"], p["decided_by"]) == ("pending", "", "")
    assert await core.admission(acct, is_group=True, chat_id=NEW, sender_id="42") == core.DENY


async def test_a_group_approval_never_opens_dms(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "group", "-100123", "allowed", OWNER)
    assert await core.admission(acct, is_group=False, chat_id="42", sender_id="42") == core.PAIR


async def test_owner_block_survives_rejoin_but_leaving_does_not(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "group", "-1", "blocked", OWNER)
    assert (await core.group_joined(acct["id"], "-1", "Spam"))["state"] == "blocked"
    await core.decide_peer(acct["id"], "group", "-2", "allowed", OWNER)
    await core.group_left(acct["id"], "-2")
    assert await core.admission(acct, is_group=True, chat_id="-2", sender_id="42") == core.DENY
    assert (await core.group_joined(acct["id"], "-2", "Ops"))["state"] == "pending"


async def test_policies(g, clock):
    acct = await _account(group_policy="open", dm_policy="disabled")
    assert await core.admission(acct, is_group=True, chat_id="-9", sender_id="1") == core.ALLOW
    assert await core.admission(acct, is_group=False, chat_id="1", sender_id="1") == core.DENY
    acct = await core.get_account(acct["id"])
    acct["settings"]["dm_policy"] = "allowlist"
    assert await core.admission(acct, is_group=False, chat_id="1", sender_id="1") == core.DENY


async def test_pairing_code_admits_its_sender_only(g, clock):
    acct = await _account()
    code = await core.request_pairing(acct["id"], "42", "Ana")
    assert code and len(code) == core.PAIRING_LEN and set(code) <= set(core.PAIRING_ALPHABET)
    assert await core.request_pairing(acct["id"], "42", "Ana") is None        # one waiting code per sender
    assert code not in str(g)                                                  # only its hash is kept
    with pytest.raises(core.TagError):
        await core.approve_pairing(acct["id"], "WRONGCDE", OWNER)
    peer = await core.approve_pairing(acct["id"], code.lower(), OWNER)
    assert peer["external_id"] == "42" and peer["state"] == "allowed"
    assert await core.admission(acct, is_group=False, chat_id="42", sender_id="42") == core.ALLOW
    assert await core.admission(acct, is_group=False, chat_id="43", sender_id="43") == core.PAIR


async def test_pairing_codes_expire_and_are_capped(g, clock):
    acct = await _account()
    codes = [await core.request_pairing(acct["id"], str(s), "x") for s in (1, 2, 3, 4)]
    assert all(codes[:3]) and codes[3] is None
    clock["now"] += core.PAIRING_TTL_S + 1
    with pytest.raises(core.TagError, match="expired"):
        await core.approve_pairing(acct["id"], codes[0], OWNER)
    assert await core.request_pairing(acct["id"], "4", "x")                     # expired ones free the slots


async def test_a_blocked_sender_gets_no_code(g, clock):
    acct = await _account()
    await core.decide_peer(acct["id"], "user", "42", "blocked", OWNER)
    assert await core.admission(acct, is_group=False, chat_id="42", sender_id="42") == core.DENY


# ── Messages ─────────────────────────────────────────────────────────────────
async def test_a_redelivered_trigger_runs_once(g, clock):
    acct = await _account()
    sender = {"platform_id": "42", "label": "Ana"}
    for _ in range(2):
        await core.store_message(acct["id"], chat_id="-1", message_id="10", thread_key="10", sender=sender,
                                 text="@acme_helper_bot check the deploy")
    assert await core.claim_trigger(acct["id"], "-1", "10") is True
    assert await core.claim_trigger(acct["id"], "-1", "10") is False
    assert len([v for v in g.values() if v["label"] == core.MESSAGE]) == 1


async def test_history_windows(g, clock):
    acct = await _account()
    t0 = clock["now"]
    for i in range(6):
        clock["now"] = t0 + i * 10
        await core.store_message(acct["id"], chat_id="-1", message_id=str(i), thread_key="0" if i % 2 else "x",
                                 sender={"platform_id": "42"}, text=f"m{i}")
    assert [m["text"] for m in await core.recent_messages(acct["id"], "-1", 3)] == ["m3", "m4", "m5"]
    since = await core.messages_between(acct["id"], "-1", t0 + 15, thread_key="0")
    assert [m["text"] for m in since] == ["m3", "m5"]
    clock["now"] = t0 + core.MESSAGE_KEEP_S + 25
    assert [m["text"] for m in await core.recent_messages(acct["id"], "-1", 10)] == ["m3", "m4", "m5"]


async def test_the_sweep_drops_by_day_past_retention_only(g, clock):
    acct = await _account()
    day = 86400
    for i, age in enumerate((core.MESSAGE_KEEP_DAYS + 3, core.MESSAGE_KEEP_DAYS + 1, core.MESSAGE_KEEP_DAYS - 1, 0)):
        await core.store_message(acct["id"], chat_id="-1", message_id=str(i), thread_key=str(i),
                                 sender={"platform_id": "42"}, text=f"m{i}", at=clock["now"] - age * day)
    g["tacc_other_kind"] = {"label": core.TASK, "id": "tacc_other_kind", "day": core.day_of(clock["now"] - 16 * day)}
    assert await core.sweep_messages() == 2
    left = sorted(v["text"] for v in g.values() if v["label"] == core.MESSAGE)
    assert left == ["m2", "m3"] and "tacc_other_kind" in g
    assert await core.sweep_messages() == 0


# ── Tasks ────────────────────────────────────────────────────────────────────
async def test_one_turn_at_a_time_and_followups(g, clock):
    acct = await _account()
    task = await core.ensure_task(acct["id"], "-1", "10", harness_id=HARNESS, requester="42")
    again = await core.ensure_task(acct["id"], "-1", "10", harness_id=OTHER_HARNESS, requester="43")
    assert again["id"] == task["id"] and again["harness_id"] == HARNESS
    assert await core.start_turn(task["id"]) is True
    assert await core.start_turn(task["id"]) is False
    await core.note_turn(task["id"], response_id="resp_1", progress_message_id="11", secret="no")
    t = await core.get_task(task["id"])
    assert t["response_id"] == "resp_1" and t["progress_message_id"] == "11" and "secret" not in g[task["id"]]
    await core.mark_followup(task["id"])
    assert await core.finish_turn(task["id"], core.TASK_DONE, session_id="s1", turn_cost_usd=0.5) is True
    t = await core.get_task(task["id"])
    assert t["status"] == core.TASK_DONE and t["session_id"] == "s1" and t["response_id"] == ""
    assert await core.start_turn(task["id"]) is True and not (await core.get_task(task["id"]))["followup"]
    assert await core.finish_turn(task["id"], core.TASK_STOPPED, turn_cost_usd=0.25) is False
    assert (await core.get_task(task["id"]))["cost_usd"] == 0.75





async def test_chat_settings(g, clock):
    acct = await _account()
    assert (await core.get_chat(acct["id"], "-1"))["ambient"] is False
    c = await core.set_chat(acct["id"], "-1", ambient=True, muted_until=clock["now"] + 3600)
    assert c["ambient"] is True and c["muted_until"] == core.ts(clock["now"] + 3600)
    assert (await core.set_chat(acct["id"], "-1", ambient=False))["ambient"] is False
