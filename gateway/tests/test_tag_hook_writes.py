"""Telegram's webhook is a public door: what it may write, and when it refuses.

A webhook update, and the turn it starts, writes only Harness Tag records (Tag* labels) and nothing of the gateway's
own (a harness, a session, a key, a member), so a Telegram message can never make or change an account. A request
for a known account is refused (403) without the right secret, and an account whose stored secret is empty or
missing refuses every request, whatever header it carries."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import ast
import json
import pathlib

from harness_tag import core, store, telegram_console  # noqa: E402
from harness_tag import secret_store  # noqa: E402
from test_tag_flow import (  # noqa: F401,E402 (w and gw are the flow tests' fixtures)
    ANA, BEN, BOT, GROUP, SECRET, TOKEN, allow_group, gw, msg, post, run, stored, w)

GATEWAY = pathlib.Path(__file__).resolve().parents[1]
TAG_LABELS = {core.ACCOUNT, core.BINDING, core.PEER, core.CHAT, core.MESSAGE, core.TASK}
_LABELLED = ("create_vertex", "upsert_vertex", "set_props", "claim", "update_existing")


def _record(w, monkeypatch) -> list:
    """Every store write from here on, as (call, label). A write the Telegram code never makes is recorded too."""
    writes: list = []
    for name in _LABELLED:
        real = getattr(store, name)

        async def spy(label, vid, *a, _real=real, _name=name, **kw):
            writes.append((_name, label))
            return await _real(label, vid, *a, **kw)
        monkeypatch.setattr(store, name, spy)
    real_drop = store.drop

    async def drop(vid, label=""):
        writes.append(("drop", label or (w.g.get(vid) or {}).get("label", "")))
        return await real_drop(vid, label=label)
    monkeypatch.setattr(store, "drop", drop)

    async def never(*a, **kw):
        writes.append(("secret", None))
    monkeypatch.setattr(secret_store, "_put", never)
    monkeypatch.setattr(secret_store, "_delete", never)
    return writes


def test_an_update_and_its_turn_write_only_tag_records(w, gw, monkeypatch):
    from harness_tag import turns
    w.make()
    allow_group(w)                                       # the console's step, before the door is watched
    writes = _record(w, monkeypatch)
    people = {vid for vid, v in w.g.items() if v["label"] not in TAG_LABELS}

    post(w, msg(w, ANA, ANA, "hello"))                    # a stranger's DM: a pairing code
    post(w, msg(w, ANA, ANA, "hello?"))
    post(w, {"my_chat_member": {"chat": {"id": -100888, "type": "supergroup", "title": "New"}, "from": {"id": 501},
                                "date": 1, "old_chat_member": {"status": "left"},
                                "new_chat_member": {"status": "member"}}})
    post(w, msg(w, GROUP, ANA, "the deploy is at 5"))
    post(w, msg(w, GROUP, BEN, "@acme_helper_bot what time is the deploy?", mid=300))
    post(w, msg(w, GROUP, ANA, "/help"))
    assert w.started, "the mention starts a turn"
    run(turns._run(run(core.get_account(w.aid)), w.started[-1]["id"]))   # the turn the update started, to its end
    assert run(core.get_task(w.started[-1]["id"]))["status"] != core.TASK_RUNNING

    assert writes, "the door wrote nothing, so this proves nothing"
    assert not [x for x in writes if x[1] not in TAG_LABELS], writes
    assert {vid for vid, v in w.g.items() if v["label"] not in TAG_LABELS} == people


def test_a_known_account_with_an_empty_or_missing_secret_refuses_every_request(w, monkeypatch):
    w.make()
    for kept in ("", None):
        telegram_console._secrets.clear()

        async def get_key(t, name, _kept=kept):
            return _kept if name == core.secret_name(w.aid, "webhook-secret") else TOKEN
        monkeypatch.setattr(secret_store, "_get", get_key)
        for header in (SECRET, "anything", None):
            assert post(w, msg(w, ANA, ANA, "hi"), secret=header).status_code == 403
        r = w.c.post(f"/v1/tag/hooks/telegram/{w.aid}", content=json.dumps({"update_id": 1, **msg(w, ANA, ANA, "hi")}),
                     headers={"x-telegram-bot-api-secret-token": ""})
        assert r.status_code == 403
    assert not w.tg and not stored(w) and not w.started


def test_no_secret_and_a_wrong_secret_are_refused_before_anything_is_read(w, monkeypatch):
    w.make()
    writes = _record(w, monkeypatch)
    assert post(w, msg(w, ANA, ANA, "hi"), secret=None).status_code == 403
    assert post(w, msg(w, ANA, ANA, "hi"), secret=SECRET + "x").status_code == 403
    assert post(w, msg(w, ANA, ANA, "hi"), secret=SECRET.upper()).status_code == 403
    assert not writes and not w.tg and not w.started


def test_the_door_and_the_turn_import_nothing_of_the_gateway():
    """The webhook's own modules can't reach the gateway's sign-in, keys or records: what they take from it is bound in
    (routes.install), and only the console routes resolve a caller, never the hook."""
    for rel in ("harness_tag/core.py", "harness_tag/store.py", "harness_tag/hooks.py", "harness_tag/secret_store.py",
                "harness_tag/telegram_inbound.py", "harness_tag/telegram_outbound.py", "harness_tag/turns.py",
                "harness_tag/telegram_bot_api.py", "harness_tag/slack_inbound.py", "harness_tag/slack_outbound.py",
                "harness_tag/slack_web_api.py", "harness_tag/whatsapp_inbound.py", "harness_tag/whatsapp_outbound.py",
                "harness_tag/whatsapp_graph_api.py"):
        tree = ast.parse((GATEWAY / rel).read_text())
        mods = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module:
                mods.add(n.module)
            elif isinstance(n, ast.Import):
                mods.update(a.name for a in n.names)
        hit = [m for m in mods if m.split(".")[0] in ("app", "backing", "memory_routes", "memory_plane", "plugs_plane")]
        assert not hit, (rel, hit)
