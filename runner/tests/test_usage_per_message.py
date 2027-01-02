"""Goose and Codex count a whole conversation; a message reports what it added."""
import json
import os
import pathlib
import sqlite3
import threading

import pytest

import server as rn

COUNTS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


def _goose_db(cwd, sessions, ledger=()):
    """goose 1.50.0's own columns: (id, name, parent, in, out, read, write), and its ledger of the same counts."""
    d = rn._goose_root(str(cwd)) / "data" / "sessions"
    d.mkdir(parents=True)
    with sqlite3.connect(d / "sessions.db") as db:
        db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, name TEXT, parent_session_id TEXT, "
                   + ", ".join(f"accumulated_{c} INTEGER" for c in COUNTS) + ")")
        db.execute("CREATE TABLE usage_ledger (session_id TEXT, " + ", ".join(f"{c} INTEGER" for c in COUNTS) + ")")
        db.executemany("INSERT INTO sessions VALUES (?,?,?,?,?,?,?)", sessions)
        db.executemany("INSERT INTO usage_ledger VALUES (?,?,?,?,?)", ledger)


def _goose_says(cwd, state_before, **total):
    ev, = rn._goose_to_claude({"type": "complete", **total}, {"final": "done", "usage_before": state_before})
    return ev


MINE = rn._GOOSE_SESSION_NAME
RESUMED, NEW = ["goose", "run", "-t", "-r", "-r"], ["goose", "run", "-t", "-r", "--max-turns", "4"]


def test_goose_reports_what_the_message_added(tmp_path):
    _goose_db(tmp_path, [("a", MINE, None, 1000, 50, 400, 100)])
    before = rn._usage_before(rn._goose_to_claude, RESUMED, {}, str(tmp_path))
    ev = _goose_says(tmp_path, before, input_tokens=1700, output_tokens=80, cache_read_input_tokens=900, cache_write_input_tokens=150)
    assert ev["usage"] == {"input_tokens": 200, "output_tokens": 30, "cache_read_tokens": 500, "cache_write_tokens": 50}
    assert "usage_unread" not in ev


def test_goose_s_first_message_reports_its_total(tmp_path):
    before = rn._usage_before(rn._goose_to_claude, NEW, {}, str(tmp_path))
    assert before == {} and _goose_says(tmp_path, before, input_tokens=7, output_tokens=2)["usage"] == {"input_tokens": 7, "output_tokens": 2}


def test_goose_s_earlier_total_is_added_up_as_goose_adds_it(tmp_path):
    """Its subagents' sessions count, another conversation's doesn't, and of its two counts the larger one stands."""
    _goose_db(tmp_path, [("a", MINE, None, 100, 10, 0, 0), ("b", "helper", "a", 20, 2, 0, 0), ("c", "other", None, 999, 999, 0, 0)],
              [("a", 60, 6, 0, 0), ("a", 70, 7, 0, 0)])
    assert rn._goose_total(rn._goose_root(str(tmp_path))) == {"input_tokens": 150, "output_tokens": 15}


@pytest.mark.parametrize("total", [
    {"input_tokens": 1000, "output_tokens": 50, "cache_read_input_tokens": 400, "cache_write_input_tokens": 100},    # it failed before a model call
    {}])                                                                                                            # and one goose can't count
def test_a_message_that_added_nothing_reports_nothing(tmp_path, total):
    _goose_db(tmp_path, [("a", MINE, None, 1000, 50, 400, 100)])
    ev = _goose_says(tmp_path, rn._usage_before(rn._goose_to_claude, RESUMED, {}, str(tmp_path)), **total)
    assert ev["usage"] == {} and "usage_unread" not in ev


@pytest.mark.parametrize("sessions", [None, [], [("a", MINE, None, 1, 1, 0, 0), ("b", MINE, None, 5, 5, 0, 0)], [("a", MINE, None, 9000, 1, 0, 0)]],
                         ids=["no database", "not in it", "two of that name", "a total that went down"])
def test_a_goose_total_that_cannot_be_compared_is_unread(tmp_path, sessions):
    if sessions is not None:
        _goose_db(tmp_path, sessions)
    ev = _goose_says(tmp_path, rn._usage_before(rn._goose_to_claude, RESUMED, {}, str(tmp_path)), input_tokens=1700, output_tokens=80)
    assert ev["usage"] == {} and ev["usage_unread"] is True


def _tokens(i, o, c=0):
    return {"input_tokens": i, "cached_input_tokens": c, "output_tokens": o, "total_tokens": i + o}


def _rollout(home, *totals, thread="t-1"):
    """codex's record of a thread: its counts among other lines, the last one the newest."""
    d = pathlib.Path(home) / "sessions" / "2027" / "01" / "02"
    d.mkdir(parents=True, exist_ok=True)
    rows = [{"type": "session_meta", "payload": {"id": thread}}]
    rows += [{"type": "event_msg", "payload": {"type": "token_count", "info": t and {"total_token_usage": t, "last_token_usage": _tokens(1, 1)}}} for t in totals]
    (d / f"rollout-2027-01-02T00-00-00-{thread}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def _exec(before, total):
    ev, = rn._codex_to_claude({"type": "turn.completed", "usage": total}, {"final": "done", "usage_before": before})
    return ev


EXEC = ["codex", "exec", "resume", "--last"]


@pytest.mark.parametrize("totals, now, added", [
    ([_tokens(500, 5), _tokens(1000, 50, 400)], _tokens(1700, 80, 900), {"input_tokens": 200, "output_tokens": 30, "cache_read_tokens": 500}),
    ([_tokens(1000, 50, 400), None], _tokens(1700, 80, 900), {"input_tokens": 200, "output_tokens": 30, "cache_read_tokens": 500}),   # a count with no tokens in it
    ([], _tokens(7, 2), {"input_tokens": 7, "output_tokens": 2}),                          # nothing was counted before
    ([_tokens(1000, 50)], _tokens(1000, 50), {}),                                          # it failed before a model call
    ([_tokens(1000, 50)], _tokens(300, 60), None),                                         # codex started its count again
])
def test_codex_exec_reports_what_the_message_added(tmp_path, totals, now, added):
    _rollout(tmp_path, *totals)
    ev = _exec(rn._usage_before(rn._codex_to_claude, EXEC, {"CODEX_HOME": str(tmp_path)}, str(tmp_path)), now)
    assert ev["usage"] == (added or {}) and ev.get("usage_unread", False) is (added is None)


def test_a_codex_record_that_cannot_be_read_is_unread(tmp_path):
    assert rn._codex_total(tmp_path, "t-1") is None
    assert _exec(None, _tokens(1700, 80))["usage_unread"] is True
    assert rn._usage_before(rn._codex_to_claude, ["codex", "exec", "hi"], {"CODEX_HOME": str(tmp_path)}, str(tmp_path)) == {}


META = json.dumps({"type": "session_meta", "payload": {"id": "t-1"}}) + "\n"


def _counted(n):
    return META + '{"payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": %s}}}}\n' % n


def _pipe(f):
    os.mkfifo(f)


@pytest.mark.parametrize("plant", [
    lambda f: f.write_text(META + '{"payload": ' + "[" * 200_000 + "\n"), _pipe,
    lambda f: f.write_text(_counted('"x"')), lambda f: f.write_text(_counted("1e999")),
], ids=["a line nested without end", "a pipe", "a count that is no number", "a count without end"])
@pytest.mark.parametrize("path", ["exec", "app-server"])
def test_a_rollout_the_agent_wrote_never_keeps_a_message_from_starting(tmp_path, plant, path):
    _rollout(tmp_path, _tokens(1000, 50))
    f, = tmp_path.glob("sessions/**/*.jsonl")
    f.unlink()
    plant(f)
    got = _within(8, lambda: rn._usage_before(rn._codex_to_claude, EXEC, {"CODEX_HOME": str(tmp_path)}, str(tmp_path))
                  if path == "exec" else rn._codex_total(tmp_path, "t-1"))
    assert got is None and _exec(got, _tokens(1700, 80))["usage_unread"] is True


@pytest.mark.parametrize("plant", ["a view without end", "a pipe", "words for counts"])
def test_a_goose_database_the_agent_wrote_never_keeps_a_message_from_starting(tmp_path, plant):
    if plant == "words for counts":
        _goose_db(tmp_path, [("a", MINE, None, "many", "x", 0, 0)])
    else:
        d = rn._goose_root(str(tmp_path)) / "data" / "sessions"
        d.mkdir(parents=True)
        if plant == "a pipe":
            os.mkfifo(d / "sessions.db")
        else:
            with sqlite3.connect(d / "sessions.db") as db:
                db.execute("CREATE VIEW sessions AS WITH RECURSIVE n(id) AS (SELECT 1 UNION ALL SELECT id + 1 FROM n) "
                           "SELECT id, 'x' AS name FROM n")
    got = _within(8, lambda: rn._usage_before(rn._goose_to_claude, RESUMED, {}, str(tmp_path)))
    assert got is None
    assert _goose_says(tmp_path, got, input_tokens=1700, output_tokens=80)["usage_unread"] is True


def _within(seconds, ask):
    """What `ask` answers, or a failure when it doesn't in that time."""
    got = []
    t = threading.Thread(target=lambda: got.append(ask()), daemon=True)
    t.start()
    t.join(seconds)
    assert got, "no answer: the message would not start"
    return got[0]


SERVER = '''#!/usr/bin/env python3
import json, os, sys
say = lambda **m: print(json.dumps(m), flush=True)
def count(t): say(method="thread/tokenUsage/updated", params={"threadId": "t-1", "turnId": "x", "tokenUsage": {"total": t, "last": {"inputTokens": 1, "outputTokens": 1}}})
old, now = json.loads(os.environ["COUNTS"])
for line in sys.stdin:
    q = json.loads(line); m = q.get("method")
    if m == "initialize": say(id=q["id"], result={})
    if m in ("thread/start", "thread/resume"):
        say(id=q["id"], result={"thread": {"id": "t-1"}})
        if m == "thread/resume" and old: count(old)         # a resumed thread says its old total first
    if m == "turn/start":
        say(id=q["id"], result={})
        if not now:
            say(method="turn/failed", params={"message": "no connection to the model"}); continue
        say(method="item/completed", params={"item": {"id": "m", "type": "agentMessage", "text": "done"}})
        count(now); say(method="turn/completed", params={"turn": {"status": "completed"}})
'''


@pytest.mark.parametrize("saved, old, now, added", [
    (None, None, (900, 30), (900, 30)),                   # a new conversation
    ((1000, 50), (1000, 50), (1700, 80), (700, 30)),      # its second message, on this machine or on another
    ((1000, 50), (1000, 50), None, ()),                   # one that failed before a model call
    ((1000, 50), (1000, 50), (300, 60), None),            # codex started its count again
    ("a line nested without end", (1000, 50), (1700, 80), None),     # the message runs, its count is unread
])
def test_the_app_server_reports_what_the_message_added(tmp_path, monkeypatch, saved, old, now, added):
    def camel(t): return t and {"inputTokens": t[0], "outputTokens": t[1]}
    home, bins = tmp_path / "home", tmp_path / "bin"
    home.mkdir(), bins.mkdir()
    (bins / "codex").write_text(SERVER)
    (bins / "codex").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bins}:{os.environ['PATH']}")
    if isinstance(saved, str):
        _rollout(home)
        f, = home.glob("sessions/**/*.jsonl")
        f.write_text(META + '{"payload": ' + "[" * 200_000 + "\n")
    elif saved:
        _rollout(home, _tokens(*saved))
    env = {**os.environ, "CODEX_HOME": str(home), "HOME": str(home), "COUNTS": json.dumps([camel(old), camel(now)])}
    rn._turns["u-1"] = {"events": [], "done": False, "status": "running", "created": 0}
    try:
        rn._run_codex_appserver_bg("u-1", str(tmp_path), env, "gpt-5.5", "hi", "t-1" if saved else None, 60, None)
        ev = [e for e in rn._turns["u-1"]["events"] if e.get("type") == "result"][-1]
    finally:
        rn._turns.pop("u-1", None)
    assert ev["usage"] == (dict(zip(("input_tokens", "output_tokens"), added)) if added else {})
    assert ev.get("usage_unread", False) is (added is None) and ev["is_error"] is (now is None)
