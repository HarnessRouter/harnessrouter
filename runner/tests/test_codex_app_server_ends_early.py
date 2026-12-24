"""codex's app-server says when a turn is over (turn/completed). One that goes away without saying it didn't finish the
turn: the turn failed, with a sentence a person can act on, and what it had said, done and used until then is kept."""
import json
import os
import pathlib
import sys
import threading
import time
import uuid

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import ask_user_mcp  # noqa: E402
import server as rs  # noqa: E402

NONCE = "5f0c1e8a9b2d4c6e8f0a1b2c3d4e5f60"
ASKED = ask_user_mcp.validate_request({"questions": [{"question": "Who reads it?", "options": ["Engineers", "Board"]}]})[0]

# Plays FAKE_PLAY, one step a letter, then ends the way FAKE_END says.
FAKE = r'''
import json, os, sys, time
def out(o):
    sys.stdout.write(json.dumps(o) + "\n"); sys.stdout.flush()
def end():
    how = os.environ["FAKE_END"]
    if how == "noise":
        out({"method": "error", "params": {"error": {"message": "Reconnecting... 5/5"}, "willRetry": True}})
    if how == "words":
        print("thread 'main' panicked at core.rs:1", flush=True)
    if how == "half":
        sys.stdout.write('{"method": "turn/comp'); sys.stdout.flush()
    if how == "closed":
        os.close(1); os.close(2); time.sleep(20)
    if how == "hangs":
        time.sleep(20)
    if how == "killed":
        os.kill(os.getpid(), 9)
    os._exit(int(how) if how.isdigit() else 0)
STEPS = {
    "u": {"method": "thread/tokenUsage/updated", "params": {"tokenUsage": {"total": {"inputTokens": 100, "outputTokens": 10}}}},
    "t": {"method": "item/agentMessage/delta", "params": {"delta": "Half an ans"}},
    "c": {"method": "item/completed", "params": {"item": {"type": "fileChange", "id": "c1", "status": "completed",
          "changes": [{"path": "a.txt", "kind": {"type": "add"}, "diff": "x"}]}}},
    "D": {"method": "turn/completed", "params": {"turn": {"status": "completed"}}},
    "F": {"method": "turn/completed", "params": {"turn": {"status": "failed"}}},
}
play = os.environ["FAKE_PLAY"]
if play == "0":
    end()
for line in sys.stdin:
    m = json.loads(line)
    if m.get("method") == "initialize":
        if play == "1":
            sys.stdin.close(); os.close(0); out({"id": m["id"], "result": {}}); time.sleep(0.5); end()
        out({"id": m["id"], "result": {}})
    elif m.get("method") == "thread/start":
        out({"id": m["id"], "result": {"thread": {"id": "th1"}}})
    elif m.get("method") == "turn/start":
        out({"id": m["id"], "result": {"turn": {"id": "tu1"}}})
        for step in play:
            out(STEPS[step])
        end()
'''


def turn(tmp_path, play, end="0", timeout=30, during=None, asked=False):
    b = tmp_path / "bin"
    b.mkdir()
    (b / "codex").write_text(f"#!{sys.executable}\n" + FAKE)
    (b / "codex").chmod(0o755)
    env = {**os.environ, "PATH": f"{b}:{os.environ.get('PATH', '')}", "FAKE_PLAY": play, "FAKE_END": end,
           "CODEX_HOME": str(tmp_path / "codex-home")}
    tid = "early-" + uuid.uuid4().hex
    rec = rs._turns[tid] = {"status": "running", "events": [], "result": "", "done": False, "started": time.time(),
                            "backend": "codex", "model": "m"}
    if asked:                                                  # the question its server recorded, seen only at the end
        rec.update(asks=True, ask_nonce=NONCE)
        record = pathlib.Path(rs._ask_record_path(str(tmp_path), NONCE))
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps(ask_user_mcp.answer(ASKED, NONCE)))
    try:
        if during:
            threading.Thread(target=during, args=(rec,), daemon=True).start()
        rs._run_codex_appserver_bg(tid, str(tmp_path), env, "m", "go", None, timeout, None)
        return rec, [e for e in rec["events"] if e.get("type") == "result"]
    finally:
        rs._turns.pop(tid, None)


def said(rec, key="text"):
    return "".join(b.get(key) or "" for e in rec["events"] if e.get("type") == "assistant" for b in e["message"]["content"])


@pytest.mark.parametrize("end", ["0", "3", "killed", "closed", "half", "noise", "words"])
@pytest.mark.parametrize("play", ["u", "ut", "utc", "uct"])
def test_an_end_without_turn_completed_is_a_failed_turn(tmp_path, play, end):
    rec, results = turn(tmp_path, play, end)
    assert rec["status"] == "failed" and rec["done"] and rec["error"] == rs._CODEX_LOST
    assert len(results) == 1 and results[0]["is_error"] and results[0]["subtype"] == "error"
    assert said(rec) == ("Half an ans" if "t" in play else "") == rec["result"]      # what it had said is kept
    assert results[0]["result"].endswith(rs._CODEX_LOST)
    assert bool([1 for e in rec["events"] if e.get("type") == "assistant" for b in e["message"]["content"]
                 if b.get("type") == "tool_use"]) == ("c" in play)
    assert (results[0]["usage"]["input_tokens"], results[0]["usage"]["output_tokens"]) == (100, 10)
    detail = rec["error_detail"]["exception"]
    assert "ended without turn/completed" in detail and ("panicked" in detail) == (end == "words")


@pytest.mark.parametrize("play", ["0", "1"])
def test_one_that_goes_away_before_the_turn_starts_is_the_same(tmp_path, play):
    rec, results = turn(tmp_path, play, "3")
    assert rec["status"] == "failed" and rec["error"] == rs._CODEX_LOST and results[0]["is_error"]


def test_a_turn_that_was_completed_is_done(tmp_path):
    rec, results = turn(tmp_path, "utD", "3")
    assert rec["status"] == "done" and rec["result"] == "Half an ans" and not rec.get("error") and not results[0]["is_error"]


def test_an_answer_whose_close_codex_called_failed_stays_an_answer(tmp_path):
    assert turn(tmp_path, "utF")[0]["status"] == "done"


def test_a_failure_codex_reports_keeps_its_own_words(tmp_path):
    rec, _r = turn(tmp_path, "uF")
    assert rec["status"] == "failed" and rec["error"] != rs._CODEX_LOST


def test_a_stop_by_the_person_stays_a_stop(tmp_path):
    def stop(rec):
        while not rec.get("proc") or not said(rec):
            time.sleep(0.02)
        rec["cancelled"] = True
        rs._kill_proc_tree(rec["proc"])
    rec, _r = turn(tmp_path, "ut", "hangs", during=stop)
    assert rec["status"] == "cancelled" and rec.get("error") != rs._CODEX_LOST


def test_a_turn_past_its_time_stays_a_timeout(tmp_path):
    rec, _r = turn(tmp_path, "ut", "hangs", timeout=2)
    assert rec["status"] == "timeout" and rec.get("error") != rs._CODEX_LOST


@pytest.mark.parametrize("play", ["uF", "utF", "ut", "utD"])
def test_a_question_on_record_is_the_turns_end_whatever_codex_said(tmp_path, play):
    """The question its server recorded, read at the end: a turn codex called failed is settled as it always was."""
    rec, results = turn(tmp_path, play, asked=True)
    text = "Half an ans" if "t" in play else ""
    assert (rec["status"], rec["reason"], rec["input_request"], rec.get("error")) == ("incomplete", "input_required", ASKED, None)
    assert [(e["subtype"], e["is_error"], e["result"]) for e in results] == [("incomplete", False, text)] and rec["result"] == text


def test_a_failed_turn_without_a_question_stays_failed(tmp_path):
    rec, results = turn(tmp_path, "uF", asked=False)
    assert rec["status"] == "failed" and results[0]["is_error"]
