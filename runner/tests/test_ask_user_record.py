"""Record file handling is robust: the person gets the question, or a plain sentence where its base streams no answer
and no record could be kept."""
import json
import os
import pathlib
import subprocess
import sys
import tarfile
import time
import uuid

import pytest
from fastapi import BackgroundTasks

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import ask_user_mcp  # noqa: E402
import server as rs  # noqa: E402
from server import _turns  # noqa: E402

NONCE = "5f0c1e8a9b2d4c6e8f0a1b2c3d4e5f60"
FORM_IN = {"title": "Before I start", "questions": [{"question": "Who reads it?", "options": ["Engineers", "Board"]},
                                                     {"question": "How long?", "kind": "number", "min": 1}]}
ASKED = ask_user_mcp.validate_request(FORM_IN)[0]
ANSWER = json.dumps(ask_user_mcp.answer(ASKED, NONCE))
OTHER = json.dumps(ask_user_mcp.answer(ask_user_mcp.validate_request({"question": "Another?"})[0], NONCE))
SERVER = str(pathlib.Path(ask_user_mcp.__file__).resolve())


@pytest.fixture()
def ws(tmp_path):
    (tmp_path / "ws").mkdir()
    out = tmp_path / "outside"
    (out / "ask").mkdir(parents=True)
    (out / "kept.json").write_text(OTHER)
    (out / f"{NONCE}.json").write_text(OTHER)
    (out / "ask" / f"{NONCE}.json").write_text(OTHER)
    return tmp_path / "ws"


def _prepare(ws, case):
    out, state = ws.parent / "outside", ws / ".harness"
    folder, name = state / "ask", state / "ask" / f"{NONCE}.json"
    if case == "case-1":
        return state.symlink_to(out)
    state.mkdir()
    if case == "case-2":
        return folder.symlink_to(out)
    if case == "case-3":
        return folder.write_text("x")
    if case == "case-4":
        return os.mkfifo(folder)
    folder.mkdir()
    if case == "case-5":
        name.symlink_to(out / "kept.json")
    elif case == "case-6":
        os.link(out / "kept.json", name)
    elif case == "case-7":
        name.mkdir()
        (name / "x").write_text("x")
    elif case == "case-8":
        os.mkfifo(name)
    elif case == "case-9":
        name.write_text(OTHER)


CASES = ["case-0", "case-1", "case-2", "case-3", "case-4", "case-5", "case-6",
           "case-7", "case-8", "case-9"]
NO_RECORD = {"case-1"}


def _outside(ws):
    root = ws.parent / "outside"
    return {str(p.relative_to(root)): (p.lstat().st_mode, p.lstat().st_mtime_ns, p.read_text() if p.is_file() else "")
            for p in [root, *sorted(root.rglob("*"))]}


def _record(ws):
    return rs._ask_record_path(str(ws), NONCE)


def _turn(ws, backend, normalize, after=""):
    """A turn whose base calls the real question server, then goes on; `after` runs once the server has answered."""
    call = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "ask_user", "arguments": FORM_IN}}) + "\n"
    script = ws.parent / "base.py"
    script.write_text(f"""import json, os, subprocess, sys, time
out = subprocess.run([sys.executable, {SERVER!r}, "--turn", {NONCE!r}, "--record", {_record(ws)!r}], input={call!r},
                     capture_output=True, text=True, timeout=20).stdout
text = json.loads(out.splitlines()[-1])["result"]["content"][0]["text"]
{after}
def say(o):
    print(json.dumps(o), flush=True)
if {backend == "fx"!r}:
    say({{"type": "turn_start", "session_id": "s", "model": "m"}})
    say({{"type": "tool_start", "call_id": "c", "name": "mcp_harnessrouter_ask_user", "target": ""}})
    say({{"type": "tool_end", "call_id": "c", "name": "mcp_harnessrouter_ask_user", "status": "completed"}})
else:
    say({{"type": "assistant", "message": {{"content": [{{"type": "tool_use", "id": "c",
         "name": "mcp__harnessrouter__ask_user", "input": {{}}}}]}}}})
    say({{"type": "user", "message": {{"content": [{{"type": "tool_result", "tool_use_id": "c",
         "content": [{{"type": "text", "text": text}}]}}]}}}})
time.sleep(20)
""")
    tid = "record-" + uuid.uuid4().hex
    _turns[tid] = {"status": "running", "events": [], "result": "", "done": False, "started": time.time(),
                   "backend": backend, "model": "m", "asks": True, "ask_nonce": NONCE}
    try:
        rs._run_turn_bg(tid, [sys.executable, str(script)], os.environ.copy(), str(ws), normalize, "m",
                        timeout_seconds=30)
        return _turns[tid]
    finally:
        _turns.pop(tid, None)


def _asked(rec):
    assert rec["status"] == "incomplete" and rec["reason"] == "input_required" and rec["input_request"] == ASKED


def _said(rec):
    """Done, with the sentence as its answer and in its transcript, once each."""
    assert rec["status"] == "done" and not rec.get("reason") and not rec.get("input_request")
    assert rec["result"] == rs._ASK_UNSHOWN
    texts = [b["text"] for ev in rec["events"] if ev.get("type") == "assistant"
             for b in ev["message"]["content"] if b.get("type") == "text"]
    assert texts == [rs._ASK_UNSHOWN]
    results = [ev for ev in rec["events"] if ev.get("type") == "result"]
    assert [ev["result"] for ev in results] in ([rs._ASK_UNSHOWN], [])


@pytest.mark.parametrize("case", CASES)
def test_a_base_that_streams_the_answer_asks(ws, case):
    _prepare(ws, case)
    before = _outside(ws)
    _asked(_turn(ws, "claude", rs._claude_passthrough))
    assert _outside(ws) == before


@pytest.mark.skipif("fx" not in rs.BACKENDS, reason="no base here streams a call without its output")
@pytest.mark.parametrize("case", CASES)
def test_a_base_that_streams_no_answer_asks_or_says_so(ws, case):
    _prepare(ws, case)
    before = _outside(ws)
    rec = _turn(ws, "fx", rs._fx_to_claude)
    (_said if case in NO_RECORD else _asked)(rec)
    assert _outside(ws) == before


@pytest.mark.skipif("fx" not in rs.BACKENDS, reason="no base here streams a call without its output")
def test_a_record_gone_before_it_is_read_is_said(ws):
    _said(_turn(ws, "fx", rs._fx_to_claude, after=f"os.unlink({_record(ws)!r})"))


def test_an_answer_cut_short_with_no_record_is_said(ws):
    _said(_turn(ws, "claude", rs._claude_passthrough, after=f"text = text[:120]; os.unlink({_record(ws)!r})"))


def test_the_sentence_follows_what_the_agent_said_and_is_not_said_twice():
    state = {"_stop": "input_required", "_input_request": {}}
    once = rs._ask_verdict(state, "I looked at the plan.")
    assert once == {"subtype": "success", "is_error": False,
                    "result": "I looked at the plan.\n\n" + rs._ASK_UNSHOWN}
    assert rs._ask_verdict(state, once["result"]) == once


@pytest.mark.parametrize("case", [w for w in CASES if w != "case-0"])
def test_the_record_is_read_back(ws, case):
    _prepare(ws, case)
    held = None
    if case == "case-8":
        held = os.open(_record(ws), os.O_RDWR | os.O_NONBLOCK)
        os.write(held, ANSWER.encode())
    got = rs._ask_record_question(str(ws), NONCE)
    if held is not None:
        os.close(held)
    assert (got is not None) == (case == "case-9")


@pytest.mark.parametrize("case", ["case-1", "case-2", "case-5", "case-6"])
@pytest.mark.parametrize("step", ["clear", "discard"])
def test_clearing_the_record(ws, case, step):
    _prepare(ws, case)
    kept = {k: v[2] for k, v in _outside(ws).items()}
    if step == "clear":
        rs._ask_records_clear(str(ws))
        assert case == "case-1" or not os.path.lexists(ws / ".harness" / "ask")
    else:
        rs._ask_record_discard({"ask_nonce": NONCE}, str(ws))
        assert case in ("case-1", "case-2") or not os.path.lexists(_record(ws))
    assert {k: v[2] for k, v in _outside(ws).items()} == kept


def _swap(ws):
    folder = ws / ".harness" / "ask"
    folder.rename(ws / "aside")
    folder.symlink_to(ws.parent / "outside")


def test_writing_the_record_is_steady(ws, monkeypatch):
    before, real, done = _outside(ws), os.open, []

    def opened(path, flags, *a, **kw):
        fd = real(path, flags, *a, **kw)
        if path == "ask" and not done:
            done.append(1)
            _swap(ws)
        return fd
    monkeypatch.setattr(ask_user_mcp.os, "open", opened)
    ask_user_mcp._record(_record(ws), ANSWER)
    monkeypatch.undo()
    assert done and _outside(ws) == before
    assert (ws / "aside" / f"{NONCE}.json").read_text() == ANSWER
    assert rs._ask_record_question(str(ws), NONCE) is None


def test_reading_the_record_is_steady(ws, monkeypatch):
    ask_user_mcp._record(_record(ws), ANSWER)
    real, done = os.open, []

    def opened(path, flags, *a, **kw):
        fd = real(path, flags, *a, **kw)
        if path == "ask" and not done:
            done.append(1)
            _swap(ws)
        return fd
    monkeypatch.setattr(rs.os, "open", opened)
    got = rs._ask_record_question(str(ws), NONCE)
    monkeypatch.undo()
    assert done and got == ASKED


@pytest.mark.parametrize("case", ["one", "two", "three"])
def test_each_record_is_its_own(ws, case, monkeypatch):
    names = []
    real = os.open

    def opened(path, flags, *a, **kw):
        if flags & os.O_CREAT:
            names.append(path)
            assert flags & os.O_EXCL and flags & os.O_NOFOLLOW
        return real(path, flags, *a, **kw)
    monkeypatch.setattr(ask_user_mcp.os, "open", opened)
    for _ in range(2):
        ask_user_mcp._record(_record(ws), ANSWER)
    assert len(set(names)) == 2 and all(len(n) >= 33 for n in names)
    monkeypatch.setattr(ask_user_mcp.os, "urandom", lambda n: b"\x01" * n)
    os.unlink(_record(ws))
    at = ws / ".harness" / "ask" / ("." + "01" * 16)
    if case == "one":
        at.write_text("x")
    elif case == "two":
        at.symlink_to(ws.parent / "outside" / "kept.json")
    else:
        os.mkfifo(at)
    before = _outside(ws)
    ask_user_mcp._record(_record(ws), ANSWER)
    assert _outside(ws) == before and not os.path.lexists(_record(ws))


def test_a_record_is_at_most_a_question(ws):
    (ws / ".harness" / "ask").mkdir(parents=True)
    path = pathlib.Path(_record(ws))
    base = ask_user_mcp.validate_request({"question": "Which one?", "options": ["A", "B"]})[0]
    path.write_text(json.dumps({"status": "input_required", "turn": NONCE, "answer": "A", "approved": True,
                                "request": {**base, "answer": "A", "approved": True}}))
    state = {}
    rs._ask_recorded({"ask_nonce": NONCE}, state, str(ws))
    assert state == {"_stop": "input_required", "_input_request": base}
    for bad in ({"status": "answered", "turn": NONCE, "request": base}, {"status": "input_required", "turn": "x", "request": base},
                {"status": "input_required", "turn": NONCE, "request": {"kind": "approve", "prompt": "x"}}, [], "x"):
        path.write_text(json.dumps(bad))
        state = {}
        rs._ask_recorded({"ask_nonce": NONCE}, state, str(ws))
        assert state == {}


def test_a_save_taken_during_the_turn_leaves_the_record_out(ws, monkeypatch, tmp_path):
    ask_user_mcp._record(_record(ws), ANSWER)
    (ws / "work.txt").write_text("mine")
    monkeypatch.setattr(rs, "_ws", lambda identifier="": str(ws))
    monkeypatch.setattr(rs, "_ws_marker_set", lambda identifier, sha: None)
    monkeypatch.setattr(rs, "SPOOL_DIR", str(tmp_path))
    run = subprocess.run

    def plain_tar(args, **kw):       # the archive with the runner's own exclusions, by any tar
        if args[:1] == ["tar"]:
            args = ["tar", "-czf", "-", *[x for x in args if x.startswith("--exclude=")], "-C", str(ws), "."]
        return run(args, **kw)
    monkeypatch.setattr(rs.subprocess, "run", plain_tar)
    saved = rs.checkpoint(BackgroundTasks(), "s1")
    with tarfile.open(saved.path) as tar:
        names = tar.getnames()
    assert "./work.txt" in names and not [n for n in names if "/ask" in n]
    monkeypatch.undo()
    tracked = run(["git", "-C", str(ws), "ls-tree", "-r", "--name-only", "HEAD"], capture_output=True, text=True).stdout
    assert "work.txt" in tracked.splitlines() and ".harness/ask" not in tracked


@pytest.mark.parametrize("error", [OSError("no"), RuntimeError("no")], ids=["os", "other"])
def test_a_record_that_is_not_removed_does_not_keep_the_turn_from_ending(ws, monkeypatch, error):
    def no(*_a):
        raise error
    monkeypatch.setattr(rs, "_remove_at", no)
    rec = {"ask_nonce": NONCE}
    assert rs._ask_record_discard(rec, str(ws)) is None


@pytest.mark.parametrize("text", ["[" * 200_000 + NONCE, NONCE + "[" * 200_000, '{"a":' * 200_000 + f'"{NONCE}"'],
                         ids=["before", "after", "objects"])
def test_an_output_nested_too_deep_is_no_question(text):
    assert rs._ask_payload(text, NONCE) == (True, None)
