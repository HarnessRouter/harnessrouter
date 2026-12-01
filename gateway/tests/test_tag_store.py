"""Harness Tag's record store (harness_tag/store.py): one SQLite table per kind, in the control store's file, with the
semantics core.py is written against. Every property a task carries is kept and read back, the ones a thread
branches from (`root`, `points`) and the ones a turn reads the next from (`seen_ids`, `next_trigger`) among them."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

import asyncio  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

import pytest  # noqa: E402

import _tag_store  # noqa: E402
import control_store  # noqa: E402
from harness_tag import core, store  # noqa: E402


@pytest.fixture
def g(monkeypatch, tmp_path):
    return _tag_store.install(monkeypatch, tmp_path)


def test_the_records_live_in_the_control_stores_file_by_default(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "_path", None)
    monkeypatch.setenv("HR_DATA_DIR", str(tmp_path))
    assert store.path() == control_store.sqlite_path() == str(tmp_path / "control.db")


async def test_one_table_per_kind(g):
    await core.create_account(org_id="org.a", owner_member="m@a.example", channel="telegram", external_account_id="1",
                              harness_id="hr_1")
    con = sqlite3.connect(store.path())
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"tag_accounts", "tag_bindings", "tag_peers", "tag_chats", "tag_messages", "tag_tasks"} <= tables
    assert con.execute("SELECT count(*) FROM tag_accounts").fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM tag_bindings").fetchone()[0] == 1


async def test_create_is_create_only_and_upsert_merges(g):
    await store.create_vertex(core.TASK, "ttask.1", {"status": "idle", "a": "1"})
    await store.create_vertex(core.TASK, "ttask.1", {"status": "running", "b": "2"})
    assert (await store.value_map("ttask.1"))["status"] == "idle" and "b" not in g["ttask.1"]
    await store.upsert_vertex(core.TASK, "ttask.1", {"b": "2"})
    assert {k: v for k, v in g["ttask.1"].items()} == {"label": core.TASK, "id": "ttask.1", "status": "idle", "a": "1", "b": "2"}


async def test_set_props_never_makes_a_record(g):
    await store.set_props(core.TASK, "ttask.gone", {"beat": "1"})
    assert await store.value_map("ttask.gone") is None
    assert await store.update_existing(core.TASK, "ttask.gone", {"beat": "1"}) is False
    await store.create_vertex(core.TASK, "ttask.2", {"status": "idle"})
    assert await store.update_existing(core.TASK, "ttask.2", {"beat": "1"}, where=("status", "running")) is False
    assert await store.update_existing(core.TASK, "ttask.2", {"beat": "1"}, where=("status", "idle")) is True


async def test_values_are_kept_as_text(g):
    await store.create_vertex(core.CHAT, "tchat.1", {"ambient": True, "n": 3, "notes": {"a": [1]}, "gone": None})
    v = g["tchat.1"]
    assert (v["ambient"], v["n"], json.loads(v["notes"])) == ("true", "3", {"a": [1]}) and "gone" not in v


async def test_a_compare_and_set_has_one_winner_across_threads(g):
    await store.create_vertex(core.TASK, "ttask.race", {"status": "idle"})

    def claim():
        return asyncio.run(store.claim(core.TASK, "ttask.race", "status", "idle", "running"))
    with ThreadPoolExecutor(8) as pool:
        won = list(pool.map(lambda _: claim(), range(16)))
    assert won.count(True) == 1 and g["ttask.race"]["status"] == "running"
    assert await store.claim(core.TASK, "ttask.nosuch", "status", "idle", "running") is False
    assert await store.claim(core.MESSAGE, "ttask.race", "status", "running", "idle") is False   # another kind's


async def test_find_filters_by_column_and_by_property(g):
    for i, (chat, state) in enumerate((("c1", "allowed"), ("c1", "blocked"), ("c2", "allowed"))):
        await store.create_vertex(core.PEER, f"tpeer.{i}", {"account_id": "a1", "chat": chat, "state": state})
    await store.create_vertex(core.PEER, "tpeer.x", {"account_id": "a2", "state": "allowed"})
    assert {r["id"] for r in await store.find(core.PEER, {"account_id": "a1", "state": "allowed"})} == {"tpeer.0", "tpeer.2"}
    assert {r["id"] for r in await store.find(core.PEER, {"account_id": "a1", "chat": "c1"})} == {"tpeer.0", "tpeer.1"}
    assert await store.find(core.PEER, {"account_id": "a1", "chat": ""}) == []          # a missing property is not ""
    assert len(await store.ids(core.PEER, {"state": "allowed"}, 2)) == 2


async def test_a_range_is_after_and_up_to_as_text(g):
    for i, t in enumerate(("0000000010", "0000000020", "0000000030")):
        await store.create_vertex(core.MESSAGE, f"tmsg.{i}", {"account_id": "a", "chat_id": "c", "ts": t})
    got = await store.find_range(core.MESSAGE, {"account_id": "a", "chat_id": "c"}, "ts", "0000000010", "0000000030")
    assert sorted(r["id"] for r in got) == ["tmsg.1", "tmsg.2"]


async def test_a_drop_with_a_label_drops_only_that_kind(g):
    await store.create_vertex(core.TASK, "x.1", {"status": "idle"})
    await store.drop("x.1", label=core.MESSAGE)
    assert "x.1" in g
    await store.drop("x.1", label=core.TASK)
    assert "x.1" not in g


async def test_a_kind_not_kept_here_is_refused(g):
    with pytest.raises(store.StoreError):
        await store.find("Member", {})
    with pytest.raises(store.StoreError):
        await store.find(core.TASK, {"a') OR 1=1 --": "x"})


async def test_a_tasks_branch_and_reading_fields_survive_the_store(g):
    """The fields a thread branches from and the next turn reads from, written as a turn writes them and read back
    from the file by a fresh connection."""
    t = await core.ensure_task("tacc_" + "a" * 32, "C1", "thread:1.2", harness_id="hr_1", requester="U1", root="1.2")
    await core.note_turn(t["id"], seen_upto="0000000100", seen_ids="1.2,1.3", next_trigger="1.4")
    await core.add_point(t["id"], rid="resp_1", upto="0000000100", last="1.3", trigger="1.2")
    con = sqlite3.connect(store.path())
    raw = json.loads(con.execute("SELECT props FROM tag_tasks WHERE id=?", (t["id"],)).fetchone()[0])
    assert (raw["root"], raw["seen_ids"], raw["next_trigger"]) == ("1.2", "1.2,1.3", "1.4")
    assert json.loads(raw["points"]) == [{"rid": "resp_1", "upto": "0000000100", "last": "1.3", "trigger": "1.2", "n": 1}]
    back = await core.get_task(t["id"])
    assert (back["root"], back["seen_ids"], back["next_trigger"]) == ("1.2", "1.2,1.3", "1.4")
    assert core.points_of(back)[0]["rid"] == "resp_1" and core.turns_of(back) == 1
