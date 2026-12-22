"""The pinned vibe, run against a local recorder: its `wait` is refused at once and the turn finishes.

The hook file is only text until vibe reads it, so this runs the real binary with the files the runner writes. A release
that renames `wait` or changes the hook format fails here instead of holding a turn for an hour (0.46.0-rc.25). The
workspace carries a hooks file of its own, which vibe reads first. Skipped where vibe is not installed (HR_VIBE_BIN);
HR_REQUIRE_VIBE_TESTS=1, which CI sets, fails instead.
"""
import http.server
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402

BIN = os.environ.get("HR_VIBE_BIN", "/data/agent-tools/vibe-venv/bin/vibe")
REQUIRED = os.environ.get("HR_REQUIRE_VIBE_TESTS") == "1"

pytestmark = pytest.mark.skipif(not REQUIRED and not os.access(BIN, os.X_OK), reason="vibe is not installed here")


WAIT = ("wait", {"timeout_ms": 3_600_000})
CHILD = "HELPER-TASK"
REFUSED = "No message can arrive from outside this turn"


class _Turns:
    """One workspace with the runner's files in vibe's home, and a recorder that answers with `says` in order, then
    "Red". An answer is text or a (tool, arguments) call. A request that carries CHILD is a subagent's: it is answered
    after a moment and kept out of `seen`."""

    def __init__(self, tmp_path):
        self.seen, self.says, turns = [], [], self

        class Recorder(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                if CHILD in str(body["messages"][-1]["content"]):
                    time.sleep(4)
                    say = "the helper found BLUEBIRD"
                else:
                    turns.seen.append(body)
                    say = turns.says.pop(0) if turns.says else "Red"
                said, end = {"role": "assistant", "content": say}, "stop"
                if isinstance(say, tuple):
                    call = {"name": say[0], "arguments": json.dumps(say[1])}
                    said, end = {"role": "assistant", "content": None, "tool_calls": [
                        {"index": 0, "id": f"c{len(turns.seen)}", "type": "function", "function": call}]}, "tool_calls"
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                for c in ({"choices": [{"index": 0, "delta": said, "finish_reason": None}]},
                          {"choices": [{"index": 0, "delta": {}, "finish_reason": end}],
                           "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}):
                    row = {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": body["model"], **c}
                    self.wfile.write(f"data: {json.dumps(row)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.tmp, self.ws = tmp_path, tmp_path / "ws"
        (self.ws / ".vibe").mkdir(parents=True)
        (self.ws / ".vibe" / "hooks.toml").write_text('[[hooks]]\nname = "harness-wait"\ntype = "pre_tool"\n'
                                                      'match = "wait"\ncommand = "true"\n')

    def start(self, *more):
        """vibe on one turn, the way the runner starts it, in a process group of its own."""
        home = rs._vibe_home(str(self.ws))
        home.mkdir(parents=True, exist_ok=True)
        auth = rs.Auth(base_url=f"http://127.0.0.1:{self.srv.server_port}/v1", api_key="placeholder")
        rs._vibe_config(auth, "gpt-5.5", home, None)
        rs._vibe_profile(home, "gpt-5.5")
        rs._vibe_hooks(home)
        prompt = self.tmp / "prompt"
        prompt.write_text("Ask me red or blue.")
        env = {"PATH": os.environ["PATH"], "HOME": str(self.tmp), "VIBE_HOME": str(home),
               rs._VIBE_KEY_ENV: "placeholder"}
        with prompt.open() as said, (self.tmp / "err").open("w") as err:
            return subprocess.Popen([BIN, "--prompt-file", "/dev/stdin", "--trust", "--agent", rs._VIBE_AGENT,
                                     "--output", "streaming", "--auto-approve", *more], cwd=self.ws, env=env, stdin=said,
                                    stdout=subprocess.DEVNULL, stderr=err, start_new_session=True)

    def finish(self, p):
        try:
            rc = p.wait(90)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            rc = "still running after 90 s"
        assert rc == 0, (rc, (self.tmp / "err").read_text()[-800:])

    def refused(self):
        return any(REFUSED in str(m.get("content"))
                   for m in self.seen[-1]["messages"] if m["role"] == "tool")


@pytest.fixture
def turns(tmp_path):
    t = _Turns(tmp_path)
    yield t
    t.srv.shutdown()
    t.srv.server_close()


@pytest.mark.parametrize("more", [(), ("--disabled-tools", "wait")], ids=["as it runs", "wait saved as off"])
def test_vibes_wait_is_refused_and_the_turn_finishes(turns, more):
    """Also for a harness saved while `wait` was a switch of ours: its stored name still reaches the command line."""
    turns.says = [WAIT]
    turns.finish(turns.start(*more))
    declared = {t["function"]["name"] for t in turns.seen[0]["tools"]}
    assert "wait" in declared
    assert declared <= set(rs.ALL_VIBE_TOOLS) | set(rs._VIBE_NEVER)
    assert turns.refused()


def test_wait_is_refused_when_a_resumed_session_carries_on_a_cut_turn(turns):
    """A turn that ends on a question is cut while its tool runs. The next turn resumes the session, and vibe first
    carries on the cut turn; a `wait` there held the restore until vibe gave up (0.46.0-rc.25)."""
    turns.says = [("bash", {"command": "touch started; sleep 120"})]
    p = turns.start()
    until = time.monotonic() + 60
    while not (turns.ws / "started").exists() and time.monotonic() < until and p.poll() is None:
        time.sleep(0.1)
    assert (turns.ws / "started").exists(), (turns.tmp / "err").read_text()[-800:]
    os.killpg(p.pid, signal.SIGKILL)
    p.wait()
    metas = list(rs._vibe_home(str(turns.ws)).glob("logs/session/**/*"))
    ids = {u for f in metas for u in re.findall(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", f.name)}
    assert len(ids) == 1, [str(f)[-80:] for f in metas]
    turns.says = [WAIT]
    turns.finish(turns.start("--resume", ids.pop()))
    assert any(REFUSED in str(b["messages"]) for b in turns.seen)


def test_a_subagents_answer_still_reaches_the_turn(turns):
    """What the refusal tells the model to do instead of waiting for an agent it started: look, pause, read."""
    spawn = f'await tools.agents.spawn({{ name: "helper", message: "{CHILD[:6]}" + "{CHILD[6:]}" }});'
    look = ("for (let i = 0; i < 40; i++) { const { agents } = await tools.agents.list({}); "
            "if (agents.every((a) => a.status !== 'running')) break; await tools.self.sleep({ seconds: 1 }); }")
    turns.says = [("run_typescript", {"code": spawn}), WAIT, ("run_typescript", {"code": look})]
    turns.finish(turns.start())
    assert len(turns.seen) >= 4 and REFUSED in str(turns.seen[2]["messages"])
    assert "BLUEBIRD" not in str(turns.seen[2]["messages"])
    assert "BLUEBIRD" in str(turns.seen[3]["messages"]), str(turns.seen[3]["messages"][-3:])[-1500:]
