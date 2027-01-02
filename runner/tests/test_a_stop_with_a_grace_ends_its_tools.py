"""A stopped agent that ends by itself in its grace takes the tools it started with it.

One test per base whose stop has a grace (server.BACKENDS: `stop_grace` or `remote`) and per cut (Stop, the time limit).
The agent is a real process that takes a moment to end after SIGTERM, as a driver does when it saves its conversation.
Its tools write the time into a file as long as they live: an ordinary one, one that ignores SIGTERM, one left in the
background by its shell, and, where /proc can be read, one in a session of its own. The sweep by the turn's marker finds
nothing here, as on a host that does not let the runner read another user's environment."""
import os
import pathlib
import subprocess
import sys
import threading
import time
import uuid

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402

PROC = os.path.isdir("/proc")
BASES = sorted(b for b, s in rs.BACKENDS.items() if s.get("stop_grace") or s.get("remote"))
TOOLS = ("plain", "deaf", "background", *(("apart",) if PROC else ()))
TOOL = ("import os,signal,sys,time\n"
        "if 'deaf' in sys.argv[1]: signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "if 'apart' in sys.argv[1]: os.setsid()\n"
        "end = time.time() + 30\n"
        "while time.time() < end:\n"
        "    open(sys.argv[1] + '.new', 'w').write(str(time.time())); os.replace(sys.argv[1] + '.new', sys.argv[1]); time.sleep(0.02)\n")
AGENT = r'''
import signal, subprocess, sys, time
tool, names = sys.argv[1], sys.argv[2].split(",")
def bye(*_):
    time.sleep(0.6); sys.exit(0)
signal.signal(signal.SIGTERM, bye)
for n in names:
    if n == "background": subprocess.call(["sh", "-c", '"$0" -c "$1" "$2" >/dev/null 2>&1 &', sys.executable, tool, n])
    else: subprocess.Popen([sys.executable, "-c", tool, n])
time.sleep(60)
'''


def _beats(d):
    return {n: float((d / n).read_text()) for n in TOOLS if (d / n).exists()}


@pytest.mark.parametrize("how", ["stopped", "its time limit"])
@pytest.mark.parametrize("backend", BASES)
def test_nothing_it_started_runs_once_the_turn_is_over(tmp_path, monkeypatch, backend, how):
    monkeypatch.setattr(rs, "MAX_TURN_SECONDS", 2 if how == "its time limit" else 60)
    monkeypatch.setattr(rs, "_sweep_turn_processes", lambda turn_id: 0)
    tid = "grace-" + uuid.uuid4().hex
    rec = {"status": "running", "events": [], "result": "", "done": False, "started": time.time(), "identifier": "",
           "backend": backend, "model": "m", "turn_id": tid}
    monkeypatch.setitem(rs._turns, tid, rec)
    cmd = [sys.executable, "-c", AGENT, TOOL, ",".join(TOOLS)]
    rec["thread"] = th = threading.Thread(
        target=rs._run_turn_bg, daemon=True,
        args=(tid, cmd, {"PATH": os.environ["PATH"], "HOME": str(tmp_path)}, str(tmp_path), lambda o, s: [], "m", 60))
    th.start()
    ready = time.time() + 15
    while len(_beats(tmp_path)) < len(TOOLS):
        assert time.time() < ready and not rec["done"], ("the tools did not start", sorted(_beats(tmp_path)), rec.get("error"))
        time.sleep(0.02)
    if how == "stopped":
        assert rs.cancel_turn(tid)["cancelled"] is True
    cut = time.time()
    while not rec["done"] and time.time() < cut + 2 + rs._REMOTE_STOP_GRACE_S + 5:
        time.sleep(0.02)
    over = time.time()
    time.sleep(0.4)
    alive = sorted(n for n, at in _beats(tmp_path).items() if at > over + 0.05)
    assert rec["done"] and alive == [], f"over={rec['done']} after {over - cut:.1f} s, still at work: {alive}"
    assert rec["status"] == ("cancelled" if how == "stopped" else "timeout")
    th.join(10)


@pytest.mark.skipif(not PROC, reason="reads /proc, Linux only")
def test_a_pid_given_out_again_is_left_alone():
    """What the driver started is known by its pid and its beginning: another process that has the pid now is not touched."""
    gone = subprocess.Popen(["true"], start_new_session=True)
    gone.wait()
    other = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        rs._kill_proc_tree(gone, "", {other.pid: "1"})
        assert other.poll() is None
        rs._kill_proc_tree(gone, "", {other.pid: rs._proc_began(other.pid)})
        assert other.wait(5) == -9
    finally:
        other.kill()
