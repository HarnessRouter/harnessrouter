"""A hermes turn stopped by its step budget is incomplete at the budget, not completed.

hermes takes the step budget as agent.max_turns in its config (_hermes_prepare_env) and counts one
for every model call. When the calls run out it does not stop: it asks the model once more, with
the tools taken away, to sum up what it did, and exits 0 with that summary as its answer
(hermes-agent 0.19.0, agent/turn_finalizer.py and handle_max_iterations). By exit code and answer
alone the turn looked finished, and the runner reported it `done`, which the gateway turns into
`completed`. The protocol says a server MUST report `incomplete` for work a budget truncated and
MUST NOT report `completed` for it, with the reason `max_steps`: the runner's word for that is the
status `max_turns` and a result of subtype `error_max_turns`, the same as every other base's.
"""
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server as rn  # noqa: E402

_SUMMARY_ASK = ("You've reached the maximum number of tool-calling iterations allowed. Please provide a "
                "final response summarizing what you've found and accomplished so far, without calling "
                "any more tools.")


def _fake_popen_spawning(real_cmd: list[str]):
    """Run `real_cmd` in place of the hermes command line, with the kwargs the driver relies on."""
    real_popen = subprocess.Popen
    keep = ("cwd", "env", "text", "bufsize", "stdout", "stderr", "start_new_session")

    def fake(cmd, **kw):
        return real_popen(real_cmd, **{k: v for k, v in kw.items() if k in keep})
    return fake


def _tool_round(i: int) -> list[dict]:
    """One model call that asked for a tool, and the tool's answer, as hermes stores them."""
    call = {"id": f"call_{i}", "type": "function",
            "function": {"name": "terminal", "arguments": json.dumps({"command": f"ls {i}"})}}
    return [{"role": "assistant", "content": "", "tool_calls": [call]},
            {"role": "tool", "content": "ok", "tool_call_id": f"call_{i}"}]


def _state_db(path: Path, rows: list[dict]) -> str:
    """A state.db shaped the way hermes writes one: a session that started now, and its messages."""
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, started_at REAL)")
    db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, "
               "role TEXT, content TEXT, tool_calls TEXT, tool_call_id TEXT)")
    db.execute("INSERT INTO sessions VALUES ('sess-1', ?)", (time.time(),))
    for r in rows:
        db.execute("INSERT INTO messages (session_id, role, content, tool_calls, tool_call_id) "
                   "VALUES ('sess-1', ?, ?, ?, ?)",
                   (r["role"], r.get("content"), json.dumps(r["tool_calls"]) if r.get("tool_calls") else None,
                    r.get("tool_call_id")))
    db.commit()
    db.close()
    return str(path)


def _ro_opener(db_file: str):
    def open_ro(_path):
        db = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        return db
    return open_ro


def _run(monkeypatch, tmp_path, turn_id: str, rows: list[dict] | None, cli: list[str], **kwargs) -> dict:
    if rows is None:
        monkeypatch.setattr(rn, "_hermes_db_ro", lambda db_path: None)
    else:
        monkeypatch.setattr(rn, "_hermes_db_ro", _ro_opener(_state_db(tmp_path / f"{turn_id}.db", rows)))
    monkeypatch.setattr(rn, "_HERMES_STARTUP_TIMEOUT_S", 30.0)   # never what ends these turns
    monkeypatch.setattr(rn, "_HERMES_POLL_S", 0.02)
    monkeypatch.setattr(rn.subprocess, "Popen", _fake_popen_spawning(cli))
    rn._turns[turn_id] = {"events": [], "done": False}
    env = {**os.environ, "HERMES_HOME": str(tmp_path), "TMPDIR": str(tmp_path)}
    rn._run_hermes_bg(turn_id, str(tmp_path), env, "gpt-5.4", "openai-api", "list the files", None, None,
                      **kwargs)
    return rn._turns[turn_id]


def _result(rec: dict) -> dict:
    return [e for e in rec["events"] if e.get("type") == "result"][-1]


def test_a_hermes_turn_that_spends_its_step_budget_is_incomplete_at_the_budget(monkeypatch, tmp_path):
    # chat -q (a turn with MCP servers, or a continued one) writes no usage report; the turn's own
    # calls are the record. Three calls that asked for tools spent a budget of three, and the answer
    # after them is the summary hermes asked for once they ran out.
    rows = [{"role": "user", "content": "list the files"},
            *_tool_round(0), *_tool_round(1), *_tool_round(2),
            {"role": "user", "content": _SUMMARY_ASK},
            {"role": "assistant", "content": "I listed three folders before I ran out of steps."}]
    rec = _run(monkeypatch, tmp_path, "budget-chat", rows, ["sh", "-c", "exit 0"],
               mcp_toolsets=["mcp-docs"], max_turns=3)

    assert rec["status"] == "max_turns", f"a turn its budget stopped was reported {rec['status']!r}"
    ev = _result(rec)
    assert ev["subtype"] == "error_max_turns" and ev["is_error"] is False, ev
    assert rn._status_from_result(ev, 0) == "max_turns"
    # incomplete keeps what the turn produced: the summary is its partial output, not an error
    assert ev["result"] == rec["result"] == "I listed three folders before I ran out of steps."
    assert not rec.get("error")


def test_a_hermes_turn_that_answers_within_its_budget_is_done(monkeypatch, tmp_path):
    rows = [{"role": "user", "content": "list the files"},
            *_tool_round(0), *_tool_round(1),
            {"role": "assistant", "content": "There are two folders."}]
    rec = _run(monkeypatch, tmp_path, "within-budget", rows, ["sh", "-c", "exit 0"],
               mcp_toolsets=["mcp-docs"], max_turns=3)

    assert rec["status"] == "done"
    assert _result(rec)["subtype"] == "success"


def test_a_one_shot_turn_is_incomplete_when_hermes_says_its_budget_ran_out(monkeypatch, tmp_path):
    # `hermes -z` says so itself: its usage report marks the run not completed and not failed, which
    # in 0.19.0 only a spent budget does, while it still prints the summary and exits 0.
    usage = {"input_tokens": 120, "output_tokens": 30, "api_calls": 4, "session_id": "sess-1",
             "completed": False, "failed": False}
    script = (f"import json\n"
              f"open({str(tmp_path / 'hermes-usage-budget-oneshot.json')!r}, 'w').write(json.dumps({usage!r}))\n"
              f"print('I listed three folders before I ran out of steps.')\n")
    # No budget is handed in: the report alone decides.
    rec = _run(monkeypatch, tmp_path, "budget-oneshot", None, [sys.executable, "-c", script])

    assert rec["status"] == "max_turns", f"a turn its budget stopped was reported {rec['status']!r}"
    ev = _result(rec)
    assert ev["subtype"] == "error_max_turns" and ev["is_error"] is False, ev
    assert ev["result"] == "I listed three folders before I ran out of steps."


def test_a_one_shot_turn_hermes_calls_completed_is_done(monkeypatch, tmp_path):
    usage = {"input_tokens": 120, "output_tokens": 30, "api_calls": 2, "session_id": "sess-1",
             "completed": True, "failed": False}
    script = (f"import json\n"
              f"open({str(tmp_path / 'hermes-usage-done-oneshot.json')!r}, 'w').write(json.dumps({usage!r}))\n"
              f"print('There are two folders.')\n")
    rec = _run(monkeypatch, tmp_path, "done-oneshot", None, [sys.executable, "-c", script])

    assert rec["status"] == "done"
    assert _result(rec)["subtype"] == "success"


def test_the_turn_hands_the_hermes_run_its_step_budget(monkeypatch, tmp_path):
    launched = []
    started = threading.Event()

    def _fake(*args, **kwargs):
        launched.append(kwargs)
        started.set()
    monkeypatch.setattr(rn, "_run_hermes_bg", _fake)
    cwd = tmp_path / "w"
    cwd.mkdir()
    rn.turn(rn.TurnReq(backend="hermes", provider="anthropic", model="claude-haiku-4.5", prompt="hi",
                       max_turns=7, auth=rn.Auth(api_key="sk-test", base_url="https://proxy.example/v1"),
                       cwd=str(cwd)))
    assert started.wait(10), "the hermes turn was never launched"
    assert launched[-1].get("max_turns") == 7, launched[-1]
