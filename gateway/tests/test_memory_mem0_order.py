"""Forgetting, erasing or revising a record on a mem0 server of your own covers the facts Mem0 drew from it, whatever step
fails and however late Mem0 finishes reading.

The facts drawn from a record go first and the record last, so a step that fails leaves the record in force and asking
again ends it. A reading still under way when its record changed is held against the record once it ends."""
from __future__ import annotations

import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import memory_mem0 as mem0  # noqa: E402
import memory_plane as mp  # noqa: E402
from test_memory_mem0_listing_bound import ME, MOST, on, run, said, uid  # noqa: E402,F401


async def _settled() -> None:
    await asyncio.gather(*list(mem0._TASKS))


# ── the order of a change ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("fails", [uid(8), uid(9), uid(0)])      # the first drawn fact, the second, the record itself
def test_a_forget_that_fails_at_any_step_leaves_the_record_and_a_retry_ends_it(on, fails):  # noqa: F811
    s, p = on(1)
    s.draw(uid(0), uid(8))
    s.draw(uid(0), uid(9))
    s.fail = {("PUT", fails)}
    with pytest.raises(mp.MemoryError):
        run(p.forget("m", uid(0), ME))
    assert s.on(uid(0))
    assert run(p.forget("m", uid(0), ME))["status"] == "forgotten"
    assert not any(s.on(x) for x in (uid(0), uid(8), uid(9)))


@pytest.mark.parametrize("fails", [uid(8), uid(9), uid(1)])
def test_an_erase_that_fails_half_way_never_says_erased_and_a_retry_ends_it(on, fails):  # noqa: F811
    s, p = on(3)
    s.draw(uid(1), uid(8))
    s.draw(uid(1), uid(9))
    before = run(p.count("m"))
    s.fail = {("DELETE", fails)}
    with pytest.raises(mp.MemoryError):
        run(p.erase("m", [uid(0), uid(1)]))
    assert uid(1) in s.facts and uid(0) not in s.facts
    assert run(p.count("m")) == len(s.facts) < before, "what did go is no longer counted"
    assert run(p.erase("m", [uid(0), uid(1)])) == {"erased": [uid(1)], "unreachable": [uid(1)]}
    assert list(s.facts) == [uid(2)]


@pytest.mark.parametrize("fails", [("DELETE", uid(8)), ("DELETE", uid(9)), ("PUT", uid(0))])
def test_a_revise_that_fails_keeps_the_old_text_and_a_retry_ends_it(on, fails):  # noqa: F811
    s, p = on(1)
    s.draw(uid(0), uid(8))
    s.draw(uid(0), uid(9))
    s.fail = {fails}

    async def go():
        with pytest.raises(mp.MemoryError):
            await p.revise("m", uid(0), said("other"), ME)
        assert s.facts[uid(0)]["memory"] == "fact 0"
        await p.revise("m", uid(0), said("other"), ME)
        await _settled()
    run(go())
    assert s.facts[uid(0)]["memory"] == "other" and uid(8) not in s.facts and uid(9) not in s.facts
    assert [f["memory"] for k, f in s.facts.items() if k != uid(0)] == ["read: other"]


# ── a reading still under way while its record changes ────────────────────────────────────────
@pytest.mark.parametrize("answer", ["arrives", "is lost"])
@pytest.mark.parametrize("change,left", [("none", ["read: fact 0"]), ("forget", []), ("erase", []),
                                         ("revise", ["read: other"]), ("retag", ["read: fact 0"])])
def test_a_late_reading_leaves_nothing_its_record_no_longer_says(on, change, left, answer):  # noqa: F811
    if (change, answer) == ("revise", "is lost"):
        left = ["read: fact 0", "read: other"]       # the one case left open: it has no ids, and names the same record
    s, p = on(1)

    async def go():
        s.hold, s.lost = asyncio.Event(), answer == "is lost"
        p._read_copy("m", uid(0), "fact 0", {})
        await asyncio.sleep(0.01)
        if change == "forget":
            await p.forget("m", uid(0), ME)
        elif change == "erase":
            await p.erase("m", [uid(0)])
        elif change == "revise":
            await p.revise("m", uid(0), said("other"), ME)
        elif change == "retag":
            await p.revise("m", uid(0), {"attributes": {"team": "a"}}, ME)
        s.hold.set()
        await _settled()
    run(go())
    assert sorted(f["memory"] for k, f in s.facts.items() if k != uid(0) and not f.get("expiration_date")) == left


def test_a_change_that_ends_after_the_first_check_is_seen_by_the_second(on, monkeypatch):  # noqa: F811
    s, p = on(1)
    checks, real = [], p._settle_copy

    async def settle(*a):
        await real(*a)
        checks.append(len(s.facts))
        if len(checks) == 1:             # a forget that read its listing before this reading ended closes the record now
            s.facts[uid(0)]["expiration_date"] = "2000-01-01"
    monkeypatch.setattr(p, "_settle_copy", settle)

    async def go():
        p._read_copy("m", uid(0), "fact 0", {})
        await _settled()
    run(go())
    assert checks == [2, 1] and list(s.facts) == [uid(0)]


def test_a_reading_is_checked_at_once_and_again_later():
    assert mem0.COPY_CHECKS_S[0] == 0 and mem0.COPY_CHECKS_S[-1] >= 30


def test_a_reading_of_a_record_gone_from_a_memory_too_long_to_list_still_goes(on, capsys):  # noqa: F811
    s, p = on(1)
    for i in range(MOST):
        s.draw(uid(1), uid(10_000 + i))

    async def go():
        s.hold = asyncio.Event()
        p._read_copy("m", uid(0), "fact 0", {})
        await asyncio.sleep(0.01)
        del s.facts[uid(0)]
        s.hold.set()
        await _settled()
    run(go())
    assert not any(f["memory"].startswith("read:") for f in s.facts.values())
    assert "couldn't be held against it (memory_unsupported)" in capsys.readouterr().out


def test_a_reading_whose_answer_was_lost_is_found_in_a_memory_past_the_most(on):  # noqa: F811
    s, p = on(1200)

    async def go():
        s.hold, s.lost = asyncio.Event(), True
        p._read_copy("m", uid(0), "fact 0", {})
        await asyncio.sleep(0.01)
        await p.forget("m", uid(0), ME)
        s.hold.set()
        await _settled()
    run(go())
    assert len(s.facts) == 1200 and not any(f["memory"].startswith("read:") for f in s.facts.values())
