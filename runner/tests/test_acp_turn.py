"""The streamed ACP turn the drivers share (acp_turn), and fast-agent's driver on it (2026-10-26).

Until 0.37.1 deepagents-code's driver held every update until session/prompt returned and fast-agent
ran as `go --quiet` with its record read from a file at the end, so both showed "Thinking" for the
whole turn and then every step at once. These pin the streamed shape, the terminal fast-agent's
shell runs through, and the fast-agent driver against a fake agent."""
import json
import os
import pathlib
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import acp_turn as A  # noqa: E402
import fast_agent_driver as F  # noqa: E402

AGENT = pathlib.Path(__file__).resolve().parent / "fixtures" / "batch4" / "fake_acp_agent.py"



def _alive(pid: int) -> bool:
    """Whether `pid` is still a running process. A zombie (exited, not yet reaped) is not: in a container whose
    first process reaps nothing (the offline audit runs one with no init), a killed child stays a zombie that
    os.kill(pid, 0) still finds, though nothing of it runs."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    if not os.path.isdir("/proc/self"):          # no procfs (macOS): os.kill's answer is all there is
        return True
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError, IndexError):
        return False

def _blocks(evs, kind):
    return [c for e in evs for c in (e.get("message") or {}).get("content") or [] if c.get("type") == kind]


# ── the translator ─────────────────────────────────────────────────────────────────────────────
def test_a_call_is_shown_once_its_input_is_known_and_closed_by_its_result():
    """fast-agent's shape: the call first with no arguments, the command on its first progress update."""
    evs, answer = A.translate([
        {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "execute", "kind": "execute",
         "status": "pending", "content": []},
        {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "in_progress",
         "rawInput": {"command": "echo hi"}},
        {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed",
         "content": [{"type": "content", "content": {"type": "text", "text": "hi\n[Exit code: 0]"}}]},
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "done"}},
    ], F._tool_name)
    calls, results = _blocks(evs, "tool_use"), _blocks(evs, "tool_result")
    assert [(c["name"], c["input"]) for c in calls] == [("bash", {"command": "echo hi"})]
    assert results[0]["tool_use_id"] == "t1" and "hi" in results[0]["content"]
    assert [e["type"] for e in evs] == ["assistant", "user", "assistant"] and answer == "done"


def test_a_call_that_never_reports_input_or_completion_is_still_closed():
    evs, _ = A.translate([{"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "execute",
                           "kind": "execute", "status": "pending"}], F._tool_name)
    assert _blocks(evs, "tool_use")[0]["input"] == {}
    assert "no completion" in _blocks(evs, "tool_result")[0]["content"]


def test_the_answer_is_its_text_runs_and_never_its_thinking():
    evs, answer = A.translate([
        {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "hmm"}},
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "one "}},
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "two"}},
        {"sessionUpdate": "tool_call", "toolCallId": "c", "title": "read_text_file", "kind": "read",
         "rawInput": {"path": "a"}},
        {"sessionUpdate": "tool_call_update", "toolCallId": "c", "status": "completed", "content": []},
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "three"}},
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": ""}},
    ], F._tool_name)
    assert answer == "one two\nthree"
    assert _blocks(evs, "thinking")[0]["thinking"] == "hmm"


def test_fast_agents_names_come_back_as_the_harness_knows_them():
    assert F._tool_name("execute", "execute") == "bash"
    assert F._tool_name("write_text_file", "edit") == "write_text_file"
    assert F._tool_name("environment/write_text_file", "edit") == "write_text_file"
    assert F._tool_name("deepwiki__read_wiki_structure", "other") == "deepwiki__read_wiki_structure"
    assert F._tool_name("", "") == "tool"


# ── the terminal ───────────────────────────────────────────────────────────────────────────────
def test_the_terminal_keeps_the_end_of_a_long_output_and_says_it_was_cut(tmp_path):
    t = A._Terminal(["/bin/sh", "-c", "seq 1 5000; echo THE-END"], str(tmp_path), dict(os.environ), 2048)
    t.done.wait(10)
    out = t.output()
    assert out.rstrip().endswith("THE-END") and len(out.encode()) <= 2048 and t.truncated
    assert t.status() == {"exitCode": 0, "signal": None}


def test_the_terminal_runs_in_the_session_and_can_be_killed(tmp_path):
    t = A._Terminal(["/bin/sh", "-c", "pwd; sleep 30"], str(tmp_path), dict(os.environ), 16000)
    time.sleep(0.5)
    t.kill()
    assert t.done.wait(10)
    assert str(tmp_path.resolve()) in t.output() or str(tmp_path) in t.output()
    assert t.status()["signal"] == "SIGKILL"


def _client(tmp_path):
    """An Acp with the shell on, whose replies are kept instead of written to the agent."""
    acp = A.Acp([sys.executable, "-c", "import sys; sys.stdin.read()"], str(tmp_path), dict(os.environ),
                terminal=True)
    replies = {}
    acp._send = lambda m: replies.__setitem__(m["id"], m)
    return acp, replies


_SLEEP = {"command": "/bin/sh", "args": ["-c", "sleep 30"]}


def test_a_released_terminal_never_hands_its_id_to_a_new_one_over_a_live_one(tmp_path):
    """create, create, release the first, create: the third used to be given the second's id, the
    second dropped from the table while it ran, and close() never killed it."""
    acp, replies = _client(tmp_path)
    made = []
    try:
        for i in (1, 2):
            acp._terminal({"id": i}, "terminal/create", _SLEEP)
        first, second = (replies[i]["result"]["terminalId"] for i in (1, 2))
        made = [acp._terms[first], acp._terms[second]]
        acp._terminal({"id": 3}, "terminal/release", {"terminalId": first})
        acp._terminal({"id": 4}, "terminal/create", _SLEEP)
        third = replies[4]["result"]["terminalId"]
        made.append(acp._terms[third])
        assert len({first, second, third}) == 3
        assert acp._terms[second] is made[1] and made[1].proc.poll() is None
        acp._terminal({"id": 5}, "terminal/output", {"terminalId": first})
        assert replies[5]["error"]["message"] == "no such terminal"
        acp.close()
        assert all(t.done.wait(10) for t in made)
    finally:
        for t in made:
            t.kill()
        acp.close()


def test_terminals_created_at_once_each_get_their_own_id(tmp_path):
    """Each request is answered on its own thread. An id read from the table's size let two creates
    both read it before either was added and take the same id, the second over the first. The table
    here holds each create at that read until the other has reached it too."""
    import threading
    acp, replies = _client(tmp_path)
    both = threading.Barrier(2, timeout=5)

    class Table(dict):
        def __len__(self):
            n = super().__len__()
            if threading.current_thread() is not threading.main_thread():
                both.wait()             # each has read the size; neither has added its terminal
            return n
    acp._terms = Table()
    try:
        ts = [threading.Thread(target=acp._terminal, args=({"id": i}, "terminal/create", _SLEEP)) for i in (1, 2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        ids = {replies[i]["result"]["terminalId"] for i in (1, 2)}
        assert len(ids) == 2 and set(acp._terms) == ids
        running = list(acp._terms.values())
        acp.close()
        assert all(t.done.wait(10) for t in running)
    finally:
        acp.close()


def test_a_terminal_created_while_the_client_closes_is_killed_and_refused(tmp_path, monkeypatch):
    """close() between a command starting and its id being taken: the command must not outlive the turn."""
    acp, replies = _client(tmp_path)
    real, made = A._Terminal, []

    def closed_meanwhile(*a, **k):
        t = real(*a, **k)
        made.append(t)
        acp.close()
        return t
    monkeypatch.setattr(A, "_Terminal", closed_meanwhile)
    try:
        acp._terminal({"id": 1}, "terminal/create", _SLEEP)
        assert replies[1]["error"]["message"] == "the client is closing"
        assert made[0].done.wait(10) and made[0].status()["signal"] == "SIGKILL"
        assert acp._terms == {}
        acp._terminal({"id": 2}, "terminal/create", _SLEEP)     # after close: nothing starts
        assert replies[2]["error"]["message"] == "the client is closing" and len(made) == 1
    finally:
        for t in made:
            t.kill()
        acp.close()


def test_a_call_after_the_agent_exited_is_answered_at_once(tmp_path):
    # only the calls waiting when the stream closed were woken: one made after it waited out its whole timeout,
    # two hours for a prompt
    acp = A.Acp([sys.executable, "-c", ""], str(tmp_path), dict(os.environ))
    try:
        acp.proc.wait(timeout=30)
        for _ in range(500):
            if acp._ended:
                break
            time.sleep(0.01)
        started = time.monotonic()
        got = acp.call("session/prompt", {}, timeout=5)
        assert A.error_text(got["error"]) == "the agent closed its stream" and time.monotonic() - started < 2
    finally:
        acp.close()


# ── fast-agent's driver, against the fake agent ────────────────────────────────────────────────
def _drive(tmp_path, mode, terminal=True):
    log = tmp_path / "asked.ndjson"
    job = {"argv": [sys.executable, str(AGENT)], "cwd": str(tmp_path), "prompt": "do it",
           "model": "gpt-5.4", "resume": "", "resume_known": False, "terminal": terminal, "timeout": 60}
    proc = subprocess.run([sys.executable, str(pathlib.Path(F.__file__)), json.dumps(job)], cwd=str(tmp_path),
                          text=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                          env={**os.environ, "FAKE_ACP_MODE": mode, "FAKE_ACP_LOG": str(log)})
    evs = [json.loads(line) for line in proc.stdout.splitlines() if line.strip().startswith("{")]
    asked = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    return evs, asked


def test_a_shell_call_runs_in_the_clients_terminal_and_streams_its_command_and_output(tmp_path):
    evs, asked = _drive(tmp_path, "terminal")
    calls, results = _blocks(evs, "tool_use"), _blocks(evs, "tool_result")
    assert [(c["name"], c["input"].get("command")) for c in calls] == [("bash", "echo T > t.txt; echo TERMINAL-OUT")]
    assert "TERMINAL-OUT" in results[0]["content"] and results[0]["is_error"] is False
    assert (tmp_path / "t.txt").read_text().strip() == "T"                 # run in the session directory
    init = next(a for a in asked if a.get("method") == "initialize")
    assert init["params"]["clientCapabilities"]["terminal"] is True
    made = next(a for a in asked if a.get("asked_client") == "terminal/create")
    assert made["reply"]["result"]["terminalId"]
    assert evs[-1]["type"] == "result" and evs[-1]["result"] == "THE NEW ANSWER"


def test_with_the_shell_off_the_terminal_is_not_offered_and_the_turn_still_ends(tmp_path):
    evs, asked = _drive(tmp_path, "terminal", terminal=False)
    init = next(a for a in asked if a.get("method") == "initialize")
    assert init["params"]["clientCapabilities"]["terminal"] is False
    refused = next(a for a in asked if a.get("asked_client") == "terminal/create")
    assert "error" in refused["reply"]
    assert not (tmp_path / "t.txt").exists()
    assert evs[-1]["type"] == "result"


def test_fast_agents_updates_stream_while_its_prompt_is_still_running(tmp_path):
    log = tmp_path / "asked.ndjson"
    job = {"argv": [sys.executable, str(AGENT)], "cwd": str(tmp_path), "prompt": "do it", "model": "m",
           "resume": "", "terminal": True, "timeout": 60}
    proc = subprocess.Popen([sys.executable, str(pathlib.Path(F.__file__)), json.dumps(job)], cwd=str(tmp_path),
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                            env={**os.environ, "FAKE_ACP_MODE": "slow_prompt", "FAKE_ACP_LOG": str(log)})
    t0, seen = time.time(), []
    for line in proc.stdout:
        if line.strip().startswith("{"):
            seen.append((time.time() - t0, json.loads(line)))
    proc.wait(timeout=30)
    first = next(t for t, e in seen if e["type"] == "assistant" and e["message"]["content"][0].get("text") == "FIRST ")
    done = next(t for t, e in seen if e["type"] == "result")
    assert done - first >= 1.5, (first, done)


def test_a_conversation_the_store_has_but_will_not_load_fails_rather_than_starting_over(tmp_path):
    log = tmp_path / "asked.ndjson"
    job = {"argv": [sys.executable, str(AGENT)], "cwd": str(tmp_path), "prompt": "do it", "model": "m",
           "resume": "s-old", "resume_known": True, "terminal": True, "timeout": 60}
    proc = subprocess.run([sys.executable, str(pathlib.Path(F.__file__)), json.dumps(job)], cwd=str(tmp_path),
                          text=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=60,
                          env={**os.environ, "FAKE_ACP_MODE": "load_fails", "FAKE_ACP_LOG": str(log)})
    res = [json.loads(line) for line in proc.stdout.splitlines() if line.strip().startswith("{")][-1]
    assert res["is_error"] and "could not be continued" in res["result"]
    asked = [json.loads(line)["method"] for line in log.read_text().splitlines() if line.strip() and "method" in line]
    assert "session/new" not in asked


def test_close_kills_what_a_terminal_left_running_after_its_own_command_exited(tmp_path):
    """`sh -c "sleep 300 & echo started"` exits at once and leaves the sleep in its process group. kill() used
    to signal the group only while the leader ran, so the sleep outlived close() and the turn."""
    acp, replies = _client(tmp_path)
    pidfile = tmp_path / "child.pid"
    try:
        acp._terminal({"id": 1}, "terminal/create",
                      {"command": "/bin/sh", "args": ["-c", f"sleep 300 >/dev/null 2>&1 & echo $! > {pidfile}; echo started"]})
        tid = replies[1]["result"]["terminalId"]
        term = acp._terms[tid]
        assert term.done.wait(10)                       # the leader is gone; its child is not
        child = int(pidfile.read_text().strip())
        assert _alive(child)                            # alive
        acp.close()
        for _ in range(50):
            if not _alive(child):
                break
            time.sleep(0.1)
        else:
            raise AssertionError("the terminal's background child outlived close()")
    finally:
        acp.close()
