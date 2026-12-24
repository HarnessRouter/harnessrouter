"""A turn that ends well and leaves nothing at all is a failed turn, not an empty finished one.

An agent whose model answers with nothing ends with exit 0 and an empty result. fixtures/empty_turns.json is what the
runner read from each of eight agents on such a turn, recorded from the released programs. A turn that did something and
ended without a word stays done: a tool call, a file, a question, a shortened conversation. A turn that stopped at a
limit, was cancelled, or failed by itself keeps its own end. The model calls were made, so what they used still counts.
"""
import json
import os
import pathlib
import subprocess
import sys
import time
import uuid

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402

EMPTY = json.loads((pathlib.Path(__file__).parent / "fixtures" / "empty_turns.json").read_text())
SAID = "The agent ended without an answer. Send the message again."
INIT = {"type": "system", "subtype": "init", "session_id": "s1", "model": "m"}
END = {"type": "result", "subtype": "success", "is_error": False, "result": "",
       "usage": {"input_tokens": 5, "output_tokens": 2}}
CLI = """import json, os, pathlib, sys, time
for step in json.load(open(sys.argv[1])):
    if "write" in step: pathlib.Path(step["write"]).write_text("made")
    elif "remove" in step: os.remove(step["remove"])
    elif "sleep" in step: time.sleep(step["sleep"])
    elif "say" in step: print(step["say"], flush=True)
    else: print(json.dumps(step), flush=True)
sys.exit(int(sys.argv[2]))
"""


def _said(*blocks, role="assistant") -> dict:
    return {"type": role, "message": {"content": list(blocks)}}


@pytest.fixture
def turn(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "WORKSPACE_ROOT", str(tmp_path / "all"))
    ws = tmp_path / "all" / "sess"
    ws.mkdir(parents=True)
    (tmp_path / "cli.py").write_text(CLI)

    def run(steps, backend="claude", rc=0, before=None, rec=None, **kw) -> dict:
        (tmp_path / "steps.json").write_text(json.dumps(steps))
        tid = "empty-" + uuid.uuid4().hex
        rs._collected_at_turn_start(str(ws))        # as every turn starts
        if before:
            before(ws)
        rs._turns[tid] = {"status": "running", "events": [], "result": "", "done": False, "started": time.time(),
                          "backend": backend, "model": "m", **(rec or {})}
        try:
            rs._run_turn_bg(tid, [sys.executable, str(tmp_path / "cli.py"), str(tmp_path / "steps.json"), str(rc)],
                            os.environ.copy(), str(ws), rs.BACKENDS[backend]["normalize"], "m",
                            **{"timeout_seconds": 30, **kw})
            return rs._turns[tid]
        finally:
            rs._turns.pop(tid, None)
    return run


def _failed(rec: dict) -> bool:
    end = rec["events"][-1]
    assert end["type"] == "result" and sum(e["type"] == "result" for e in rec["events"]) == 1
    if rec["status"] != "failed":
        assert rec["reason"] != "no_answer" and SAID not in json.dumps(rec["events"])
        return False
    assert (rec["error"], rec["result"], rec["reason"]) == (SAID, SAID, "no_answer")
    assert (end["is_error"], end["result"]) == (True, SAID)
    return True


@pytest.mark.parametrize("backend", sorted(EMPTY))
def test_each_agents_own_empty_turn_is_failed(turn, backend):
    def vibe(ws):       # its verdict is in a file
        out = pathlib.Path(rs._vibe_out(str(ws)))
        out.mkdir(parents=True, exist_ok=True)
        (out / "export.json").write_text(json.dumps({"outcome": "finished", "usage": {}}))
    assert _failed(turn(EMPTY[backend], backend, before=vibe if backend == "vibe" else None))


@pytest.mark.parametrize("steps", [[], [INIT], [{"say": "a line of the program's own"}, INIT]],
                         ids=["nothing", "only a start", "only a log line"])
def test_a_program_that_ends_without_its_own_end_and_without_a_word_is_failed(turn, steps):
    rec = turn(steps)
    assert rec["status"] == "failed" and rec["reason"] == "no_answer"


def test_blank_words_and_thoughts_are_no_answer(turn):
    assert _failed(turn([INIT, _said({"type": "text", "text": " \n"}, {"type": "thinking", "thinking": "Hm."}), END]))


def test_the_failed_turn_keeps_its_usage_as_it_was(turn, monkeypatch):
    now = turn([INIT, END])
    monkeypatch.setattr(rs, "_did_nothing", lambda *a: False)
    before = turn([INIT, END])
    assert (now["status"], before["status"]) == ("failed", "done")
    assert now["events"][-1]["usage"] == before["events"][-1]["usage"]
    assert now["events"][-1]["usage"]["input_tokens"] == 5 and now["events"][-1]["usage"]["output_tokens"] == 2


# what did something stays as it was
def test_an_answer_is_done(turn):
    rec = turn([INIT, _said({"type": "text", "text": "Hi."}), {**END, "result": "Hi."}])
    assert not _failed(rec) and (rec["status"], rec["result"]) == ("done", "Hi.")


@pytest.mark.parametrize("steps", [[_said({"type": "text", "text": "Hi."}), END], [{**END, "result": "Hi."}]],
                         ids=["only on the way", "only at the end"])
def test_words_said_in_one_place_are_an_answer(turn, steps):
    rec = turn([INIT, *steps])
    assert not _failed(rec) and rec["status"] == "done"


def test_a_blank_result_is_no_answer(turn):
    assert _failed(turn([INIT, {**END, "result": " \n"}]))


def test_a_tool_call_whose_result_never_came_is_done(turn):
    rec = turn([INIT, _said({"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}), END])
    assert not _failed(rec) and rec["status"] == "done"


def test_a_tool_call_and_then_silence_is_done(turn):
    rec = turn([INIT, _said({"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "true"}}),
                _said({"type": "tool_result", "tool_use_id": "t1", "content": ""}, role="user"), END])
    assert not _failed(rec) and rec["status"] == "done"


@pytest.mark.parametrize("step", [{"write": "made.txt"}, {"write": "kept.txt"}, {"remove": "kept.txt"}],
                         ids=["a new file", "a changed file", "a removed file"])
def test_a_file_and_then_silence_is_done(turn, step):
    def kept(ws):
        (ws / "kept.txt").write_text("old")
        rs._produced_ack(str(ws))
    rec = turn([INIT, step, END], before=kept)
    assert not _failed(rec) and rec["status"] == "done"


def test_a_file_the_person_attached_is_not_the_agents_work(turn):
    assert _failed(turn([INIT, END], before=lambda ws: (ws / "attached.txt").write_text("theirs")))


def test_changes_that_cannot_be_read_are_not_called_none(turn, monkeypatch):
    def broken(ws):
        raise OSError("unreadable")
    monkeypatch.setattr(rs, "_produced_list", broken)
    rec = turn([INIT, END])
    assert not _failed(rec) and rec["status"] == "done"


@pytest.mark.parametrize("asked", [("status",), ("rev-parse",), ("diff", "--name-only")], ids=" ".join)
def test_a_git_that_answers_with_an_error_is_not_read_as_no_change(turn, monkeypatch, asked):
    """git says it by its exit code, with nothing on stdout: the same nothing as no change."""
    real = rs._git

    def failing(ws, *args, **kw):
        if armed and args[:len(asked)] == asked:
            return subprocess.CompletedProcess(args, 128, "", "fatal: not readable")
        return real(ws, *args, **kw)
    armed: list[bool] = []
    monkeypatch.setattr(rs, "_git", failing)
    rec = turn([INIT, END], before=lambda ws: armed.append(True))      # the turn started well
    assert not _failed(rec) and rec["status"] == "done"


def test_a_repository_the_turn_left_broken_is_not_read_as_no_change(turn):
    rec = turn([INIT, {"write": ".git/index"}, END])
    assert not _failed(rec) and rec["status"] == "done"


def test_a_repository_without_the_turns_start_is_not_read_as_no_change(turn):
    def none(ws):       # neither the commit nor the ref a turn starts with
        real(ws, "update-ref", "-d", rs._COLLECTED_REF)
        real(ws, "update-ref", "-d", "HEAD")
    real = rs._git
    rec = turn([INIT, END], before=lambda ws: none(str(ws)))
    assert not _failed(rec) and rec["status"] == "done"


def test_a_shortened_conversation_is_done(turn):
    rec = turn([INIT, {"type": "system", "subtype": "compact_boundary", "session_id": "s1"}, END])
    assert not _failed(rec) and rec["status"] == "done"


def test_a_spoken_turn_without_text_is_done(turn):
    rec = turn([INIT, END], "realtime")
    assert not _failed(rec) and rec["status"] == "done"


def test_a_film_handed_over_without_a_word_is_done(turn):
    rec = turn([INIT, {"write": "film.mp4"}, END], "vimax")
    assert not _failed(rec) and rec["status"] == "done"
    assert _failed(turn([INIT, END], "vimax")), "and with no film it is not"


# what ended for a reason of its own keeps it
@pytest.mark.parametrize("end,status", [
    ({"subtype": "error_max_turns"}, "max_turns"),
    ({"subtype": "incomplete", "reason": "input_required", "input_request": {"questions": []}}, "incomplete"),
    ({"subtype": "error", "is_error": True, "result": "the model refused"}, "failed")], ids=["limit", "question", "failure"])
def test_an_end_with_its_own_reason_keeps_it(turn, end, status):
    rec = turn([INIT, {**END, **end}])
    assert rec["status"] == status and rec["reason"] == end.get("reason", "") and SAID not in str(rec["error"] if "error" in rec else "")


def test_a_cancelled_or_timed_out_turn_keeps_its_end(turn):
    assert turn([INIT, {"sleep": 20}, END], rec={"cancelled": True})["status"] == "cancelled"
    assert turn([INIT, {"sleep": 20}, END], timeout_seconds=1)["status"] == "timeout"


def test_a_program_that_exits_with_an_error_says_its_own(turn):
    rec = turn([INIT, {"say": "the disk is full"}], rc=3)
    assert rec["status"] == "failed" and rec["reason"] == "" and "the disk is full" in rec["error"]
