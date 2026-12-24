"""The question ends the turn on every base, read by the turn's nonce rather than the tool's name (#944, contract §5).

Each base names an MCP tool its own way and wraps its result its own way. The runner gives the question server a
fresh nonce per turn and ends the turn on the first successful tool result whose text holds the server's answer with
that nonce, whatever a normaliser made of it; where the stream cannot show it (cut short, or a base that streams a
call's outcome and never its output) it reads the record the server wrote. Each base's own stream shape is fed
through that base's own normaliser here.

Which inputs are recorded and which are synthetic:
  * fx: fixtures/fx/ask-user-mcp-auto.ndjson is RECORDED (fx 0.0.20 against a recording stand-in, 2026-12-21: auto
    mode, its own ask_user_question denied, mcp_harnessrouter_ask_user allowed, the question server recording the
    question); the `toolbox`-named call in the first fx test is synthetic, in the shape of fixtures/fx/mcp-call.ndjson.
  * dcode (ACP): synthetic session/update lines in the shape of fixtures/batch4/dcode-six-tools.ndjson (recorded).
  * claude, codex exec, codex app-server, opencode, hermes, goose, aider: synthetic, built from each normaliser's
    own documented input shape (_claude_passthrough, _codex_to_claude/_codex_tool_item, _run_codex_appserver_bg,
    _opencode_to_claude, _hermes_msg_events, _goose_to_claude, _aider_to_claude), since no recorded stream of a
    call to this server exists yet."""
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import time
import uuid

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import acp_turn  # noqa: E402
import ask_user_mcp  # noqa: E402
import server as rs  # noqa: E402
from server import _turns  # noqa: E402

NONCE = "5f0c1e8a9b2d4c6e8f0a1b2c3d4e5f60"
FORM_IN = {"title": "Before I start", "questions": [{"question": "Who reads it?", "options": ["Engineers", "Board"]},
                                                     {"question": "How long?", "kind": "number", "min": 1}]}
ASKED = ask_user_mcp.validate_request(FORM_IN)[0]
ANSWER = json.dumps(ask_user_mcp.answer(ASKED, NONCE))
FIX = pathlib.Path(__file__).resolve().parent / "fixtures"


def _rec(backend: str, nonce: str = NONCE) -> dict:
    return {"asks": True, "ask_nonce": nonce, "backend": backend}


def _watch(events: list[dict], rec: dict, cwd: str = "/nonexistent") -> dict | None:
    state: dict = {}
    for ev in events:
        q = rs._ask_watch(ev, rec, state, cwd)
        if q is not None:
            return q
    return None


def _mcp_result(text: str) -> dict:
    """MCP's CallToolResult, as a server's answer reaches a client."""
    return {"content": [{"type": "text", "text": text}], "isError": False}


# ── per base: its normaliser's shape of the server's answer ──────────────────────────────────────

def test_claude_reads_the_answer_from_its_tool_result_block():
    use = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "toolu_1", "name": "mcp__harnessrouter__ask_user", "input": FORM_IN}]}}
    res = {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": [{"type": "text", "text": ANSWER}]}]}}
    evs = [e for ev in (use, res) for e in rs._claude_passthrough(ev, {})]
    assert _watch(evs, _rec("claude")) == ASKED


def test_codex_exec_reads_the_answer_from_its_mcp_tool_call_item():
    line = {"type": "item.completed", "item": {
        "id": "item_4", "type": "mcp_tool_call", "server": "harnessrouter", "tool": "ask_user",
        "arguments": FORM_IN, "result": {"content": [{"type": "text", "text": ANSWER}], "structured_content": None},
        "status": "completed"}}
    evs = rs._codex_to_claude(line, {"final": ""})
    assert any(b.get("name") == "harnessrouter.ask_user" for e in evs for b in e["message"]["content"])
    assert _watch(evs, _rec("codex")) == ASKED


def test_opencode_reads_the_answer_from_its_completed_tool_part():
    line = {"type": "tool_use", "sessionID": "ses_1", "part": {
        "id": "prt_1", "tool": "harnessrouter_ask_user",
        "state": {"status": "completed", "input": FORM_IN, "output": ANSWER,
                  "time": {"start": 1_760_000_000_000, "end": 1_760_000_001_000}}}}
    evs = rs._opencode_to_claude(line, {})
    assert _watch(evs, _rec("opencode")) == ASKED


def test_goose_reads_the_answer_from_its_tool_response():
    line = {"type": "message", "message": {"id": "m1", "role": "user", "created": 0, "metadata": {}, "content": [
        {"type": "toolResponse", "id": "call_1", "toolResult": {"status": "success", "value": _mcp_result(ANSWER)}}]}}
    evs = rs._goose_to_claude(line, {})
    assert _watch(evs, _rec("goose")) == ASKED


def test_hermes_reads_the_answer_from_its_tool_row():
    row = {"role": "tool", "content": ANSWER, "tool_call_id": "call_1"}
    evs = rs._hermes_msg_events(row, {})
    assert _watch(evs, _rec("hermes")) == ASKED


def test_an_acp_base_reads_the_answer_from_its_tool_call_update():
    """dcode's shape (fixtures/batch4/dcode-six-tools.ndjson): a tool_call, then its completed update with the
    server's text as the content; dcode names the tool <server>__<tool>."""
    updates = [{"toolCallId": "toolu_9", "title": "harnessrouter__ask_user", "kind": "other", "status": "pending",
                "rawInput": FORM_IN, "sessionUpdate": "tool_call"},
               {"toolCallId": "toolu_9", "status": "completed",
                "content": [{"content": {"text": ANSWER, "type": "text"}, "type": "content"}],
                "sessionUpdate": "tool_call_update"}]
    evs, _answer = acp_turn.translate(updates, lambda title, kind: title)
    assert _watch(evs, _rec("dcode")) == ASKED


def test_aider_reads_the_answer_from_the_bridge_output_inside_its_shell_result():
    """aider calls MCP through the hr-mcp shell bridge, whose printed text arrives in a shell_result, with
    whatever the shell printed before it."""
    state: dict = {}
    evs = rs._aider_to_claude({"m": "shell_decision", "p": {"command": "hr-mcp call harnessrouter ask_user",
                                                             "approved": True}}, state)
    evs += rs._aider_to_claude({"m": "shell_result", "p": {"output": f"Running hr-mcp call…\n{ANSWER}\n"}}, state)
    assert _watch(evs, _rec("aider")) == ASKED


def test_fx_reads_the_question_from_the_record_since_its_stream_has_outcomes_only(tmp_path):
    record = pathlib.Path(rs._ask_record_path(str(tmp_path), NONCE))
    record.parent.mkdir(parents=True)
    record.write_text(ANSWER)
    state: dict = {}
    evs = rs._fx_to_claude({"type": "tool_start", "call_id": "c1", "name": "toolbox", "target": "harnessrouter"},
                           state)
    evs += rs._fx_to_claude({"type": "tool_end", "call_id": "c1", "name": "toolbox", "status": "completed"}, state)
    assert evs[-1]["message"]["content"][0]["content"] == "completed"
    assert _watch(evs, _rec("fx"), str(tmp_path)) == ASKED
    # the same stream on a base that does show its output is not read from the record
    assert _watch(evs, _rec("opencode"), str(tmp_path)) is None


# ── what is not a question ───────────────────────────────────────────────────────────────────────

def _result_ev(content, is_error=False) -> dict:
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t", "is_error": is_error, "content": content}]}}


def test_another_turns_answer_or_a_refused_call_is_not_this_turns_question():
    assert _watch([_result_ev(json.dumps(ask_user_mcp.answer(ASKED, "other-turn")))], _rec("claude")) is None
    assert _watch([_result_ev(ANSWER, is_error=True)], _rec("claude")) is None
    assert _watch([_result_ev("a file that mentions " + NONCE)], _rec("claude")) is None
    # a question that does not pass the tool's rules is not reported, whoever wrote it
    bad = json.dumps({"status": "input_required", "turn": NONCE, "request": {"kind": "poll", "prompt": "x"}})
    assert _watch([_result_ev(bad)], _rec("claude")) is None


def test_on_a_nonce_turn_the_name_alone_ends_nothing():
    use = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t", "name": "mcp__harnessrouter__ask_user", "input": FORM_IN}]}}
    assert _watch([use, _result_ev(json.dumps({"status": "input_required"}))], _rec("claude")) is None


def test_a_result_cut_short_is_read_from_the_record(tmp_path):
    record = pathlib.Path(rs._ask_record_path(str(tmp_path), NONCE))
    record.parent.mkdir(parents=True)
    record.write_text(ANSWER)
    cut = ANSWER[:ANSWER.index(NONCE) + len(NONCE) + 20]      # the nonce comes first, so a cut keeps it
    assert _watch([_result_ev(cut)], _rec("opencode"), str(tmp_path)) == ASKED
    # a record of another turn is not this one's
    record.write_text(json.dumps(ask_user_mcp.answer(ASKED, "other-turn")))
    assert _watch([_result_ev(cut)], _rec("opencode"), str(tmp_path)) == {}        # asked, and not to be read back
    # a result that only mentions the nonce is no answer, cut or not
    assert _watch([_result_ev("ask_user_mcp.py --turn " + NONCE)], _rec("opencode"), str(tmp_path)) is None


def test_a_record_that_is_a_link_is_not_followed(tmp_path):
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text(ANSWER)
    record = pathlib.Path(rs._ask_record_path(str(tmp_path), NONCE))
    record.parent.mkdir(parents=True)
    record.symlink_to(elsewhere)
    assert rs._ask_record_question(str(tmp_path), NONCE) is None


# ── the whole turn, through _run_turn_bg ─────────────────────────────────────────────────────────

def _script(events: list[dict], then: str = "hang", record: str = "", record_body: str = "") -> str:
    lines = ["import json,sys,time,os",
             "print(json.dumps({\"type\":\"system\",\"subtype\":\"init\",\"session_id\":\"s1\"}), flush=True)"]
    if record:
        lines.append(f"os.makedirs(os.path.dirname({record!r}), exist_ok=True)")
        lines.append(f"open({record!r}, 'w').write({record_body!r})")
    for ev in events:
        lines.append(f"print({json.dumps(json.dumps(ev))}, flush=True)")
        lines.append("time.sleep(0.05)")
    if then == "hang":
        lines.append("time.sleep(30)")
    else:
        done = {"type": "result", "subtype": "success", "is_error": False, "result": then}
        lines.append(f"print({json.dumps(json.dumps(done))}, flush=True)")
    return "\n".join(lines) + "\n"


def _run(tmp_path, script: str, normalize=rs._claude_passthrough, backend="claude") -> dict:
    turn_id = "nonce-" + uuid.uuid4().hex
    path = tmp_path / "stream.py"
    path.write_text(script)
    _turns[turn_id] = {"status": "running", "events": [], "result": "", "done": False, "started": time.time(),
                       "backend": backend, "model": "m", "asks": True, "ask_nonce": NONCE}
    try:
        rs._run_turn_bg(turn_id, [sys.executable, str(path)], os.environ.copy(), str(tmp_path), normalize, "m",
                        timeout_seconds=30)
        return _turns[turn_id]
    finally:
        _turns.pop(turn_id, None)


def test_a_claude_turn_ends_at_the_answer_with_the_form(tmp_path):
    t0 = time.time()
    use = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "mcp__harnessrouter__ask_user", "input": FORM_IN}]}}
    res = {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": ANSWER}]}]}}
    rec = _run(tmp_path, _script([use, res]))
    assert time.time() - t0 < 10, "the CLI was left to run on past the question"
    assert rec["status"] == "incomplete" and rec["reason"] == "input_required" and rec["input_request"] == ASKED
    final = [e for e in rec["events"] if e.get("type") == "result"][-1]
    assert final["subtype"] == "incomplete" and final["is_error"] is False and final["input_request"] == ASKED


def test_a_question_only_its_record_shows_ends_the_turn_when_the_process_does(tmp_path):
    """A base whose stream had no tool result for it (it ended first): the record, read at the end, is the
    turn's question, and its own success is not the verdict. The record is gone afterwards."""
    record = rs._ask_record_path(str(tmp_path), NONCE)
    rec = _run(tmp_path, _script([], then="I asked", record=record, record_body=ANSWER))
    assert rec["status"] == "incomplete" and rec["reason"] == "input_required" and rec["input_request"] == ASKED
    assert not os.path.exists(record)


def test_a_turn_without_a_question_is_untouched_and_leaves_no_record(tmp_path):
    rec = _run(tmp_path, _script([_result_ev("ok")], then="finished"))
    assert rec["status"] == "done" and rec["result"] == "finished" and rec["input_request"] is None


def test_an_fx_turn_through_the_runner_ends_on_ask_user_read_from_its_record(tmp_path):
    """fixtures/fx/ask-user-mcp-auto.ndjson (recorded): fx called mcp_harnessrouter_ask_user through its toolbox and
    its stream said only `completed`; the question is the one the server recorded for this turn's nonce."""
    lines = (FIX / "fx" / "ask-user-mcp-auto.ndjson").read_text()
    record = pathlib.Path(rs._ask_record_path(str(tmp_path), NONCE))
    record.parent.mkdir(parents=True)
    record.write_text(ANSWER)
    path = tmp_path / "fx.py"
    path.write_text(f"import sys\nsys.stdout.write({lines!r})\nsys.stdout.flush()\n")
    turn_id = "fx-ask-" + uuid.uuid4().hex
    _turns[turn_id] = {"status": "running", "events": [], "result": "", "done": False, "started": time.time(),
                       "backend": "fx", "model": "m", "asks": True, "ask_nonce": NONCE}
    try:
        rs._run_turn_bg(turn_id, [sys.executable, str(path)], os.environ.copy(), str(tmp_path), rs._fx_to_claude,
                        "m", timeout_seconds=30)
        rec = _turns[turn_id]
    finally:
        _turns.pop(turn_id, None)
    assert rec["status"] == "incomplete" and rec["reason"] == "input_required"
    assert rec["input_request"] == ASKED


def test_the_question_server_answers_the_client_s_own_protocol_version():
    """fx 0.0.20 refuses a server older than MCP 2025-03-26; a fixed 2024-11-05 kept ask_user off fx entirely."""
    import io
    import contextlib
    for asked, want in (("2025-06-18", "2025-06-18"), ("2025-03-26", "2025-03-26"), ("2024-11-05", "2024-11-05"),
                        (None, "2024-11-05")):
        params = {"capabilities": {}} | ({"protocolVersion": asked} if asked else {})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ask_user_mcp.serve(io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                                       "params": params}) + "\n"))
        assert json.loads(out.getvalue().splitlines()[0])["result"]["protocolVersion"] == want


# ── hermes, polling its database ─────────────────────────────────────────────────────────────────

def _said_so(rec: dict) -> None:
    """Done, with the sentence as the answer and in the transcript."""
    assert rec["status"] == "done" and not rec.get("reason") and not rec.get("input_request") and not rec.get("error")
    final = [e for e in rec["events"] if e.get("type") == "result"][-1]
    assert rec["result"] == final["result"] == rs._ASK_UNSHOWN and final["subtype"] == "success"
    said = [e for e in rec["events"] if e.get("type") == "assistant" and rs._ASK_UNSHOWN in json.dumps(e)]
    assert len(said) == 1


@pytest.mark.parametrize("answer", ["whole", "cut"])
def test_a_hermes_turn_ends_on_the_answer_in_its_database(monkeypatch, tmp_path, answer):
    db_file = tmp_path / "state.db"
    db = sqlite3.connect(db_file)
    db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, started_at REAL)")
    db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, "
               "content TEXT, tool_calls TEXT, tool_call_id TEXT)")
    db.execute("INSERT INTO sessions VALUES ('sess-1', ?)", (time.time(),))
    call = {"id": "call_1", "type": "function",
            "function": {"name": "mcp_harnessrouter_ask_user", "arguments": json.dumps(FORM_IN)}}
    for role, content, calls, cid in (("user", "write the report", None, None),
                                      ("assistant", "", json.dumps([call]), None),
                                      ("tool", ANSWER if answer == "whole" else ANSWER[:120], None, "call_1")):
        db.execute("INSERT INTO messages (session_id, role, content, tool_calls, tool_call_id) "
                   "VALUES ('sess-1', ?, ?, ?, ?)", (role, content, calls, cid))
    db.commit()
    db.close()

    def open_ro(_path):
        conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn
    monkeypatch.setattr(rs, "_hermes_db_ro", open_ro)
    monkeypatch.setattr(rs, "_HERMES_STARTUP_TIMEOUT_S", 30.0)
    monkeypatch.setattr(rs, "_HERMES_POLL_S", 0.02)
    real_popen = subprocess.Popen
    keep = ("cwd", "env", "text", "bufsize", "stdout", "stderr", "start_new_session")
    monkeypatch.setattr(rs.subprocess, "Popen",
                        lambda cmd, **kw: real_popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                                     **{k: v for k, v in kw.items() if k in keep}))
    turn_id = "hermes-ask-" + uuid.uuid4().hex
    _turns[turn_id] = {"events": [], "done": False, "backend": "hermes", "asks": True, "ask_nonce": NONCE}
    t0 = time.time()
    try:
        rs._run_hermes_bg(turn_id, str(tmp_path), {**os.environ, "HERMES_HOME": str(tmp_path),
                                                   "TMPDIR": str(tmp_path)},
                          "gpt-5.4", "openai-api", "write the report", None, None, mcp_toolsets=["harnessrouter"])
        rec = _turns[turn_id]
    finally:
        _turns.pop(turn_id, None)
    assert time.time() - t0 < 10, "hermes was left to run on past the question"
    if answer == "cut":
        return _said_so(rec)
    assert rec["status"] == "incomplete" and rec["reason"] == "input_required" and rec["input_request"] == ASKED
    final = [e for e in rec["events"] if e.get("type") == "result"][-1]
    assert final["subtype"] == "incomplete" and final["is_error"] is False and final["input_request"] == ASKED


# ── codex on the app-server: ask_user's result, and codex's own request_user_input ───────────────

_FAKE_APPSERVER = '''
import json, os, sys, time
def out(o):
    print(json.dumps(o), flush=True)
mode = os.environ["FAKE_MODE"]
for line in sys.stdin:
    m = json.loads(line)
    meth, mid = m.get("method"), m.get("id")
    if meth == "initialize":
        out({"id": mid, "result": {}})
    elif meth in ("thread/start", "thread/resume"):
        out({"id": mid, "result": {"thread": {"id": "th1"}}})
    elif meth == "turn/start":
        out({"id": mid, "result": {"turn": {"id": "tu1"}}})
        if mode == "mcp":
            out({"method": "item/completed", "params": {"item": {
                "type": "mcpToolCall", "id": "mcp1", "server": "harnessrouter", "tool": "ask_user",
                "arguments": {}, "result": {"content": [{"type": "text", "text": os.environ["FAKE_ANSWER"]}]},
                "status": "completed"}}})
        else:
            out({"id": 900, "method": "item/tool/requestUserInput", "params": {
                "threadId": "th1", "turnId": "tu1", "itemId": "i1", "isBlocking": True,
                "questions": [{"id": "lang", "header": "Language", "question": "Which language?", "isOther": True,
                               "isSecret": False, "options": [{"label": "English", "description": "default"},
                                                              {"label": "Chinese", "description": ""}]},
                              {"id": "tok", "header": "Token", "question": "The API token?", "isOther": False,
                               "isSecret": True, "options": None}]}})
        if mode == "mcp":
            time.sleep(30)
    elif mid == 900:
        out({"method": "item/agentMessage/delta", "params": {"delta": "went on without answers"}})
        out({"method": "turn/completed", "params": {"turn": {"status": "completed"}}})
'''

CODEX_ASKED = {"kind": "form", "prompt": "Language; Token", "questions": [
    {"id": "q1", "kind": "choice", "prompt": "Which language?", "header": "Language",
     "options": [{"id": "english", "label": "English", "description": "default"},
                 {"id": "chinese", "label": "Chinese"}], "allow_other": True},
    {"id": "q2", "kind": "secret", "prompt": "The API token?", "header": "Token"}]}


def _appserver(tmp_path, mode: str, asks: bool = True, answer: str = ANSWER) -> dict:
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    fake = bindir / "codex"
    fake.write_text(f"#!{sys.executable}\n" + _FAKE_APPSERVER)
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ.get('PATH', '')}", "FAKE_MODE": mode,
           "FAKE_ANSWER": answer, "CODEX_HOME": str(tmp_path / "codex-home")}
    turn_id = "appserver-ask-" + uuid.uuid4().hex
    _turns[turn_id] = {"status": "running", "events": [], "result": "", "done": False, "started": time.time(),
                       "backend": "codex", "model": "m", "asks": asks, "ask_nonce": NONCE if asks else ""}
    try:
        rs._run_codex_appserver_bg(turn_id, str(tmp_path), env, "m", "go", None, 30)
        return _turns[turn_id]
    finally:
        _turns.pop(turn_id, None)


def test_codex_on_the_app_server_says_so_when_the_answer_cannot_be_read_back(tmp_path):
    _said_so(_appserver(tmp_path, "mcp", answer=ANSWER[:120]))


def test_codex_on_the_app_server_ends_at_ask_users_answer(tmp_path):
    t0 = time.time()
    rec = _appserver(tmp_path, "mcp")
    assert time.time() - t0 < 10
    assert rec["status"] == "incomplete" and rec["reason"] == "input_required" and rec["input_request"] == ASKED


def test_codex_own_request_user_input_is_the_question_on_a_turn_that_asks(tmp_path):
    t0 = time.time()
    rec = _appserver(tmp_path, "own")
    assert time.time() - t0 < 10, "the request was left pending instead of ending the turn"
    assert rec["status"] == "incomplete" and rec["reason"] == "input_required"
    assert rec["input_request"] == CODEX_ASKED
    final = [e for e in rec["events"] if e.get("type") == "result"][-1]
    assert final["subtype"] == "incomplete" and final["input_request"] == CODEX_ASKED


def test_codex_own_request_user_input_gets_no_answers_on_a_turn_that_does_not_ask(tmp_path):
    rec = _appserver(tmp_path, "own", asks=False)
    assert rec["status"] == "done" and rec["result"] == "went on without answers"
    assert not rec.get("input_request")


@pytest.mark.parametrize("params,want", [
    ({"questions": [{"id": "a", "header": "Pick", "question": "Which?", "isOther": False,
                     "options": [{"label": "A", "description": ""}, {"label": "B", "description": "b"}]}]},
     {"kind": "choice", "prompt": "Which?", "header": "Pick",
      "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B", "description": "b"}]}),
    ({"questions": [{"id": "a", "header": "Name", "question": "Its name?", "options": None}]},
     {"kind": "free_text", "prompt": "Its name?", "header": "Name"}),
    ({"questions": [{"id": "a", "header": "One", "question": "Only this?", "options": [{"label": "Yes"}]}]},
     {"kind": "free_text", "prompt": "Only this?", "header": "One"}),
    ({"questions": []}, None),
    ({"questions": [{"id": "a", "question": ""}]}, None),
    ({}, None),
])
def test_codex_questions_map_onto_the_tools_own_rules(params, want):
    assert rs._codex_user_input_question(params) == want


def test_a_turn_stopped_at_its_question_never_shows_the_stop_as_the_answer(tmp_path):
    """The runner stops the CLI once the question is in, and a base whose stream has no terminal event (opencode,
    kilo, goose) then reports its own exit: "opencode exited -9 without reporting an error". That is the stop's
    account, not the agent's words, and it reached the person ahead of the question (0.46.0-rc.14, 2026-12-20)."""
    use = {"type": "text", "sessionID": "ses_1", "part": {"id": "prt_0", "type": "text", "text": "One thing first."}}
    line = {"type": "tool_use", "sessionID": "ses_1", "part": {
        "id": "prt_1", "tool": "harnessrouter_ask_user",
        "state": {"status": "completed", "input": FORM_IN, "output": ANSWER,
                  "time": {"start": 1_760_000_000_000, "end": 1_760_000_001_000}}}}
    script = "\n".join(["import json,sys,time", f"print({json.dumps(json.dumps(use))}, flush=True)",
                        f"print({json.dumps(json.dumps(line))}, flush=True)", "time.sleep(30)"]) + "\n"
    rec = _run(tmp_path, script, normalize=rs._opencode_to_claude, backend="opencode")
    assert rec["status"] == "incomplete" and rec["reason"] == "input_required" and rec["input_request"] == ASKED
    final = [e for e in rec["events"] if e.get("type") == "result"][-1]
    assert "exited" not in str(final.get("result")) and "exited" not in rec["result"]
    assert final["is_error"] is False and not rec.get("error")


def test_a_silent_turn_stopped_at_its_question_has_no_answer_text(tmp_path):
    script = "\n".join(["import json,sys,time", "print(json.dumps({'type':'tool_use','sessionID':'ses_1','part':"
                        f"{{'id':'prt_1','tool':'harnessrouter_ask_user','state':{{'status':'completed','input':{FORM_IN!r},"
                        f"'output':{ANSWER!r},'time':{{'start':1,'end':2}}}}}}}}), flush=True)", "time.sleep(30)"]) + "\n"
    rec = _run(tmp_path, script, normalize=rs._opencode_to_claude, backend="opencode")
    assert rec["status"] == "incomplete" and rec["input_request"] == ASKED
    assert rec["result"] == "" and [e for e in rec["events"] if e.get("type") == "result"][-1]["result"] == ""
