"""run_command on the Realtime base: one shell command in the task's sandbox (runner/realtime_shell.py).

What these pin:

  a command has NO NETWORK: its socket(2) is refused for every family but AF_UNIX (so no connection out, none to this
      box's own loopback, no DNS), and io_uring, ptrace and borrowing another process's descriptors are refused; a
      foreign ABI is killed; the launcher runs nothing where it cannot install its filter, and the runner offers the
      tool only where the filter proves itself (Linux: these run in CI; elsewhere the filter's program is still checked
      by evaluating it, and the launcher's refusal is checked)
  a command has NO CREDENTIAL in its environment: every name of a credential's shape (the runner's own rule, held the
      same here) and every secret variable of the setup are left out, on a typed turn and a call alike
  a command runs in the workspace with the environment it is given, and says its exit code, its two streams and
      its time; one past its time is stopped (SIGTERM, then SIGKILL), and what it left running ends with it
  its output is kept as the head and the tail of each stream, with how much was cut said, whatever it prints
  the arguments are the model's and are read as such: text, bounded, a time within 1 second and the ceiling
  at most PER_MINUTE commands a minute and PER_TASK in all
  a typed turn offers the tool only on the runner's word that it runs in a sandbox, says why when it is not offered
      for a reason, says nothing when the setup disabled it, and leaves the name to an MCP server's own run_command;
      its command never outlives the turn, does not inherit the turn's relay placeholder, and ends when the turn is
      stopped
  the runner's word: on only behind the write-wall or on a sandbox per session, and the turn's job carries it
  a call's command (POST /exec): refused with no sandbox, while a turn of the task runs, and with no task; run in the
      task's workspace with the setup's variables and none of the runner's secrets, a secret's value redacted from
      what it printed, after the setup's skills are written where a typed turn's are
  the setup's environment: a call's command names it and runs with its layer (its interpreter, its own modules,
      PROJECT_ROOT), still with no credential and, on Linux, no network; one with nothing built is refused and runs
      nothing; a typed turn's commands run with the layer the runner gave the turn, and its instructions say where it is

The driver's own turn with the tool, on the Realtime Harness, is in test_realtime_driver.py.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import pathlib
import signal
import sys
import threading
import time
import types

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import no_network as nn  # noqa: E402
import realtime_shell as sh  # noqa: E402

CONFINE = sh.confine            # the real one, before a fixture stands it aside where there is no seccomp

LINUX = sys.platform.startswith("linux") and nn._arch() in nn.ARCHES
linux_only = pytest.mark.skipif(not LINUX, reason="the filter is Linux's seccomp (x86_64, aarch64); CI runs these")


@pytest.fixture(autouse=True)
def _mechanics(monkeypatch):
    """Where there is no seccomp (a Mac, for development), the tests of how a command is run, timed and read run it
    unconfined, said here; on Linux every command in this file goes through the real filter."""
    if not LINUX:
        monkeypatch.setattr(sh, "confine", lambda argv: list(argv))
        monkeypatch.setattr(sh, "confinement", lambda: "")


def run(command: str, cwd, timeout_s: float = 10, **kw) -> dict:
    return sh.run(command, cwd=str(cwd), env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **kw.pop("env", {})},
                  timeout_s=timeout_s, **kw)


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


# ── one command ─────────────────────────────────────────────────────────────────────────────────
def test_a_command_runs_in_the_workspace_and_says_its_exit_code_its_streams_and_its_time(tmp_path):
    r = run("pwd; echo out; echo err >&2; printf made > made.txt; exit 3", tmp_path)
    assert r["exit_code"] == 3 and r["timed_out"] is False and r["stopped"] is False and r["cut"] == {}
    assert r["stdout"].splitlines() == [os.path.realpath(tmp_path), "out"] and r["stderr"] == "err\n"
    assert (tmp_path / "made.txt").read_text() == "made"                       # the file is the workspace's
    assert isinstance(r["duration_ms"], int) and r["duration_ms"] >= 0
    doc = json.loads(sh.text(r))
    assert doc == {"exit_code": 3, "duration_ms": r["duration_ms"], "stdout": r["stdout"], "stderr": "err\n"}


def test_a_command_sees_the_environment_it_is_given_and_nothing_else_and_reads_no_input(tmp_path):
    r = run('echo "${HR_SHELL_TEST:-unset} ${HOME:-nohome}"; cat; echo end', tmp_path, env={"HR_SHELL_TEST": "given"})
    assert r["stdout"] == "given nohome\nend\n" and r["exit_code"] == 0         # stdin is closed: cat ends at once


def test_a_command_past_its_time_is_stopped_and_says_so(tmp_path):
    started = time.monotonic()
    r = run("echo before; sleep 30", tmp_path, timeout_s=1)
    assert time.monotonic() - started < 6
    assert r["timed_out"] is True and r["stdout"] == "before\n" and r["exit_code"] == 128 + 15   # SIGTERM
    assert json.loads(sh.text(r, 1))["note"] == "the command passed its 1 seconds and was stopped"


def test_a_command_that_ignores_sigterm_is_killed_after_the_grace(tmp_path):
    started = time.monotonic()
    r = run("trap '' TERM; sleep 30", tmp_path, timeout_s=1)
    took = time.monotonic() - started
    assert r["timed_out"] is True and r["exit_code"] == 128 + 9 and sh.TERM_GRACE_S <= took < 8


def test_what_a_command_leaves_running_ends_with_it(tmp_path):
    r = run("sleep 30 & echo $! > bg.pid; echo started", tmp_path, timeout_s=10)
    assert r["stdout"] == "started\n" and r["exit_code"] == 0 and r["duration_ms"] < 5000
    pid = int((tmp_path / "bg.pid").read_text())
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and _alive(pid):
        time.sleep(0.05)
    assert not _alive(pid)


def test_a_stop_ends_the_command_at_once(tmp_path):
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    started = time.monotonic()
    r = run("sleep 30", tmp_path, timeout_s=60, stop=stop)
    assert r["stopped"] is True and r["timed_out"] is False and time.monotonic() - started < 5


def _numbers(last: int, word: str = "") -> str:
    return "".join(f"{word}{i}\n" for i in range(1, last + 1))


def _once(text: str) -> str:
    """The answer (itself JSON) as the call's JSON has it."""
    return json.dumps(text, ensure_ascii=False)[1:-1]


def _wrapped(text: str) -> str:
    """`text` as the conversation has it: in the answer's JSON, which is a string of the call's JSON."""
    return _once(_once(text))


def _parts(stream: str, gone: int, piece: int = 20000) -> tuple[str, str]:
    """What stands before and after the one sentence that says `gone` bytes are missing."""
    said = sh.NOT_HERE.format(n=gone, piece=piece, after=piece + 1)
    assert stream.count(said) == 1 and stream.count("bytes of the output are not here") == 1
    begin, end = stream.split(said)
    return begin, end


def test_output_one_answer_carries_is_whole(tmp_path):
    r = run("seq 1 2000; printf 'warn %s\\n' $(seq 1 500) >&2; printf 'tab\\there \\303\\244 \\377'", tmp_path)
    assert r["stdout"] == _numbers(2000) + "tab\there \u00e4 \ufffd" and r["stderr"] == _numbers(500, "warn ")
    assert r["cut"] == {}
    doc = json.loads(sh.text(r))
    assert doc["stdout"] == r["stdout"] and doc["stderr"] == r["stderr"] and "bytes_not_carried" not in doc


def test_a_long_output_is_its_beginning_and_a_larger_end_with_what_is_missing_said_between(tmp_path):
    r = run("seq 1 200000; echo 'Error: the last line'", tmp_path)
    whole = _numbers(200000) + "Error: the last line\n"
    begin, end = _parts(r["stdout"], r["cut"]["stdout"])
    assert len(whole) > 1_000_000 and whole.startswith(begin) and whole.endswith(end) and end.endswith("Error: the last line\n")
    assert len(begin) + r["cut"]["stdout"] + len(end) == len(whole)          # the count is exact
    assert len(end) > 1.9 * len(begin) > 0
    answer = sh.text(r)
    assert sh.ANSWER_CHARS - 10 < len(_once(answer)) < sh.ANSWER_CHARS + 700        # full, with the sentence and the other fields
    assert json.loads(answer)["bytes_not_carried"] == r["cut"]
    assert "out.txt" in r["stdout"] and "head -c" in r["stdout"]


@pytest.mark.parametrize("first", ["stdout", "stderr"])
def test_one_long_stream_never_pushes_the_other_out(tmp_path, first):
    a, b = (">&1", ">&2") if first == "stdout" else (">&2", ">&1")
    other = {"stdout": "stderr", "stderr": "stdout"}[first]
    r = run(f"seq 1 200000 {a}; seq 1 1000 {b}", tmp_path)
    assert r[other] == _numbers(1000) and list(r["cut"]) == [first]
    begin, end = _parts(r[first], r["cut"][first])
    assert sh.ANSWER_CHARS - 4 <= len(_wrapped(begin + end + r[other])) <= sh.ANSWER_CHARS     # the room one does not need is the other's
    r = run("seq 1 200000; seq 1 200000 >&2; echo 'Error: it broke' >&2", tmp_path)       # both long: half each
    for k in ("stdout", "stderr"):
        assert sh.ANSWER_CHARS // 2 - 6 <= len(_wrapped("".join(_parts(r[k], r["cut"][k])))) <= sh.ANSWER_CHARS // 2
    assert r["stderr"].endswith("200000\nError: it broke\n")


@pytest.mark.parametrize("piece", ["\u00e4", "\u4e2d\u6587", "\U0001f600", "a\u4e2d\U0001f600\"\\\n\x01"],
                         ids=["two-bytes", "chinese", "four-bytes", "mixed"])
@pytest.mark.parametrize("step", [7, 4096, 65536])
def test_no_character_is_split(piece, step):
    data = ("x" + piece * 60_000).encode()
    kept = sh._Kept()
    for i in range(0, len(data), step):
        kept.add(data[i:i + step])
    out, gone = kept.text(sh.ANSWER_CHARS)
    begin, end = _parts(out, gone)
    assert "\ufffd" not in out and data.startswith(begin.encode()) and data.endswith(end.encode())
    assert len(begin.encode()) + gone + len(end.encode()) == len(data)
    size = len(_wrapped(begin + end))
    assert sh.ANSWER_CHARS - 14 <= size <= sh.ANSWER_CHARS


@pytest.mark.parametrize("more", [0, 1])
def test_the_last_character_that_fits_and_the_first_that_does_not(more):
    kept = sh._Kept()
    kept.add(b"x" * (sh.ANSWER_CHARS + more))
    out, gone = kept.text(sh.ANSWER_CHARS)
    assert gone == more and (("not here" in out) == bool(more))


def test_bytes_that_are_no_characters_are_counted_as_they_are():
    kept = sh._Kept()
    kept.add(b"\xff" * 100_000)
    out, gone = kept.text(sh.ANSWER_CHARS)
    begin, end = _parts(out, gone)
    assert gone == 100_000 - sh.ANSWER_CHARS and set(begin + end) == {"\ufffd"}


def test_a_command_that_prints_without_end_costs_a_fixed_amount(tmp_path):
    r = run("yes", tmp_path, timeout_s=1)
    assert r["timed_out"] and len(_once(sh.text(r))) < sh.ANSWER_CHARS + 700 and r["cut"]["stdout"] > 0
    kept = sh._Kept()
    for _ in range(400):
        kept.add(b"y\n" * 32768)
        assert len(kept.head) <= sh.STREAM_BYTES and len(kept.tail) <= 2 * sh.STREAM_BYTES
    assert kept.total == 400 * 65536


# ── what the call has left ──

@pytest.mark.parametrize("piece", ["x", "\n", "\"", "\x00", "\u4e2d", "\U0001f600", "a\u4e2d\U0001f600\"\\\n\x01"],
                         ids=["ascii", "lines", "quotes", "control", "chinese", "four-bytes", "mixed"])
@pytest.mark.parametrize("tokens", [None, 60_000, 9_000, 2_000, 0])
def test_an_answer_is_never_more_than_the_call_has_left_as_the_conversation_has_it(piece, tokens):
    """In bytes of the final text, of which a token is at least one, and in characters never more than one answer carries."""
    kept = sh._Kept(room=sh._Room(tokens))
    kept.add((piece * 40_000).encode())
    out, gone = kept.text(sh.ANSWER_CHARS)
    left = sh.ANSWER_CHARS * 4 if tokens is None else max(tokens, sh.LEAST_TOKENS)
    begin, end = _parts(out, gone, int(min(sh.ANSWER_CHARS, left) * sh.PIECE))
    text = _wrapped(begin + end)
    assert gone > 0 and end and len(text) <= sh.ANSWER_CHARS and len(text.encode()) <= left
    if len(piece) == 1:         # and no less than it could be (a mix is measured by the scarcer of the two, for each)
        assert len(text) > sh.ANSWER_CHARS - 40 or len(text.encode()) > left - 40


def test_with_room_enough_an_answer_is_what_it_is_when_nobody_says(tmp_path):
    for command in ("seq 1 3000", "seq 1 200000"):
        assert run(command, tmp_path, tokens=64_000)["stdout"] == run(command, tmp_path)["stdout"]


def test_a_nearly_full_call_still_has_the_exit_code_and_the_last_error(tmp_path):
    r = run("seq 1 200000; echo 'Error: it broke' >&2; exit 3", tmp_path, tokens=0)
    assert r["exit_code"] == 3 and r["stderr"] == "Error: it broke\n" and r["stdout"].endswith("200000\n")
    assert len(_once(sh.text(r)).encode()) < sh.LEAST_TOKENS + 700


@pytest.mark.parametrize("given", [-1, True, False, "5000", 1.0, None, [], 10 ** 9])
def test_anything_but_a_whole_number_a_window_can_have_is_as_if_it_were_not_said(given):
    assert sh.answer_tokens(given) is None


def test_zero_and_a_whole_window_are_numbers():
    assert sh.answer_tokens(0) == 0 and sh.answer_tokens(922_000) == 922_000


def test_the_gateway_has_the_same_windows():
    src = pathlib.Path(__file__).parents[2].joinpath("gateway", "call_shell.py").read_text()
    line = next(ln for ln in src.splitlines() if ln.startswith("WINDOWS = "))
    assert eval(line.split("=", 1)[1]) == sh.WINDOWS      # noqa: S307  # our own source


@pytest.mark.parametrize("ends", ["well", "stopped"])
def test_a_typed_turns_command_takes_its_share_of_the_room_and_gives_it_back(tmp_path, ends):
    class Room:
        took, back = [], []

        def take(self, window):
            self.took.append(window)
            return 7, 3000

        def give_back(self, key):
            self.back.append(key)
    inner = Inner()
    inner.room = Room()
    t = shell(tmp_path, inner, window=128_000)

    async def go():
        if ends == "well":
            return await t.call("run_command", {"command": "seq 1 200000"})
        task = asyncio.create_task(t.call("run_command", {"command": "sleep 30"}))
        await asyncio.sleep(0.3)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    out = asyncio.run(go())
    assert inner.room.took[-1] == 128_000 and inner.room.back[-1] == 7 and len(inner.room.back) == len(inner.room.took)
    if ends == "well":
        assert len(_once(out["output"]).encode()) < 3000 + 700


SECRET = "Zq7-kR2v\u4e2d9xLw\"Tn4"


def _no_part_of(secret: str, shown: str, least: int = 4) -> bool:
    return not any(secret[i:i + least] in shown for i in range(len(secret) - least + 1))


@pytest.mark.parametrize("shift", range(0, 24, 3))
@pytest.mark.parametrize("edge", ["beginning", "end"])
def test_a_hidden_value_across_the_edge_of_the_gap_leaves_no_part_of_itself(edge, shift):
    head = int(sh.ANSWER_CHARS * sh.HEAD_SHARE)
    at = head - shift if edge == "beginning" else 200_000 - (sh.ANSWER_CHARS - head) - len(SECRET) + shift
    text = "." * at + SECRET + "." * (200_000 - at - len(SECRET))
    kept = sh._Kept([SECRET])
    kept.add(text.encode())
    out, gone = kept.text(sh.ANSWER_CHARS)
    begin, end = _parts(out, gone)
    assert _no_part_of(SECRET, out) and set((begin + end).replace(sh.HIDDEN, "")) == {"."}
    assert len(json.dumps(begin + end)) - 2 <= sh.ANSWER_CHARS
    shown = begin.count(".") + end.count(".") + (begin + end).count(sh.HIDDEN) * len(SECRET.encode())
    assert shown + gone == len(text.encode())                 # what is missing is counted as it was printed


@pytest.mark.parametrize("pad", range(0, 21, 4))
def test_hidden_values_that_bring_the_cut_to_the_kept_bytes_own_edge_leave_no_part_either(pad):
    """Long values shown as one short word each: the answer reaches as far as what is kept, where one is seen only in part."""
    secret = SECRET + "k7Q" * 300
    kept = sh._Kept([secret])
    kept.add(("." * pad + secret * 400 + "." * pad).encode())
    out, gone = kept.text(sh.ANSWER_CHARS)
    begin, end = _parts(out, gone)
    assert _no_part_of(secret, begin + end) and begin.count(sh.HIDDEN) > 50 and end.count(sh.HIDDEN) > 50
    assert gone == 2 * pad + 400 * len(secret.encode()) - (begin + end).count(".") - (
        begin + end).count(sh.HIDDEN) * len(secret.encode())


def test_a_short_output_with_a_hidden_value_is_whole_but_for_it(tmp_path):
    r = run("printf 'a abcdefgh-1 b abcdefgh c\\n'", tmp_path, hide=["abcdefgh", "abcdefgh-1"])
    assert r["stdout"] == "a [redacted] b [redacted] c\n" and r["cut"] == {}


def test_a_typed_turns_command_shows_no_withheld_value(tmp_path):
    env = {"PATH": os.environ["PATH"], "THE_REF": "ref-value-123", "SHORT": "yes", "HR_INPUT_CODE": "482913"}
    (tmp_path / "f").write_text("ref-value-123 yes 482913")
    tools = sh.ShellTools(types.SimpleNamespace(tools={}), cwd=str(tmp_path), env=env, offered=True,
                          withhold=["THE_REF", "SHORT", "HR_INPUT_CODE"])
    got = asyncio.run(tools.call(sh.TOOL, {"command": "cat f"}))
    assert json.loads(got["output"])["stdout"] == "[redacted] yes [redacted]"


def test_a_command_the_session_cannot_start_raises_for_the_caller_to_say(tmp_path):
    with pytest.raises(OSError):
        run("true", tmp_path / "missing")


# ── what is left of a command's group ───────────────────────────────────────────────────────────
GROUP = 500


def _stat(pid: int, name: bytes = b"sleep", state: bytes = b"S", pgid: int = GROUP) -> bytes:
    return b"%d (%s) %s 1 %d 500 0 -1" % (pid, name, state, pgid)


def _opened(said: bytes, mode: str = "r"):
    return io.BytesIO(said) if "b" in mode else io.TextIOWrapper(io.BytesIO(said), encoding="utf-8")


@pytest.fixture
def box(monkeypatch):
    """The box as _kill_group sees it, on any platform: `procs`, what each /proc/<pid>/stat reads as (or raises), or None
    where there is no /proc; `killed`, the groups sent SIGKILL; `now`, a clock that moves only while the helper sleeps;
    and `after_kill`, called after each signal. No real process is read or signalled."""
    b = types.SimpleNamespace(procs={}, killed=[], now=0.0, after_kill=lambda: None)

    def listdir(path):
        if isinstance(b.procs, Exception):
            raise b.procs
        return ["self", "meminfo", *map(str, b.procs)]

    def read(path, mode="r"):
        said = b.procs[int(path.split("/")[2])]
        if isinstance(said, Exception):
            raise said
        return _opened(said, mode)

    def signalled(pgid, sig):
        assert sig == signal.SIGKILL
        b.killed.append(pgid)
        b.after_kill()

    def sleep(seconds):
        b.now += seconds
    monkeypatch.setattr(sh, "os", types.SimpleNamespace(
        path=types.SimpleNamespace(isdir=lambda path: b.procs is not None), listdir=listdir))
    monkeypatch.setattr(sh, "open", read, raising=False)
    monkeypatch.setattr(sh, "time", types.SimpleNamespace(monotonic=lambda: b.now, sleep=sleep))
    monkeypatch.setattr(sh, "_signal_group", signalled)
    return b


@pytest.mark.parametrize("name", [b"sleep", b"a) Z 1 1 (b", b"\xff\xfe"], ids=["plain", "like-a-stat", "not-utf-8"])
def test_a_member_still_running_is_killed_until_it_is_gone(box, name):
    """The command chooses its processes' names, so no name may hide one."""
    box.procs = {7: ProcessLookupError(), 8: b"", 9: _stat(9, name)}      # after one that went and one that says nothing

    def third_time():
        if len(box.killed) == 3:
            del box.procs[9]
    box.after_kill = third_time
    sh._kill_group(GROUP)
    assert box.killed == [GROUP] * 3 and 0 < box.now < sh.DRAIN_S


@pytest.mark.parametrize("procs", [
    None, OSError(), {}, {9: _stat(9, state=b"Z")}, {9: _stat(9, pgid=501), 10: _stat(10, pgid=5000)},
    {9: FileNotFoundError()}, {9: ProcessLookupError()}, {9: PermissionError()}, {9: b"9 (sleep"}, {9: b"9 (sleep) S 1 x"},
], ids=["no-proc", "unreadable-proc", "empty", "zombie", "other-groups", "gone", "went-while-read", "denied", "cut", "no-number"])
def test_a_group_with_nothing_seen_running_is_killed_once_with_no_wait(box, procs):
    box.procs = procs
    sh._kill_group(GROUP)
    assert box.killed == [GROUP] and box.now == 0


def test_a_member_that_never_goes_is_given_up_on_in_time(box):
    box.procs = {9: _stat(9)}
    sh._kill_group(GROUP)
    assert len(box.killed) > 1 and sh.DRAIN_S <= box.now < sh.DRAIN_S + 0.1


class _OS:
    """`os` for the shell module alone, with a /proc of the test's own: none, or one that lists `pids()`."""

    def __init__(self, pids=None):
        self.path = types.SimpleNamespace(isdir=lambda path: pids is not None)
        self.listdir = lambda path: [str(p) for p in pids()]

    def __getattr__(self, name):
        return getattr(os, name)


@pytest.fixture
def left(tmp_path):
    """Reads the id of the process a command left in bg.pid, and ends that process after the test, whatever it found."""
    def pid() -> int:
        return int((tmp_path / "bg.pid").read_text() or 0)
    yield pid
    if (tmp_path / "bg.pid").exists() and pid() and _alive(pid()):
        os.kill(pid(), signal.SIGKILL)


@pytest.mark.parametrize("procfs", ["simulated", pytest.param("real", marks=pytest.mark.skipif(
    not os.path.isdir("/proc/self"), reason="reads the box's own /proc; CI runs this"))])
def test_what_outlives_the_first_kill_is_killed_again(tmp_path, monkeypatch, left, procfs):
    real, kills = sh._signal_group, []

    def first_kill_lost(pgid, sig):
        if sig == signal.SIGKILL:
            kills.append(pgid)
            if len(kills) == 1:
                return
        real(pgid, sig)
    monkeypatch.setattr(sh, "_signal_group", first_kill_lost)
    if procfs == "simulated":
        monkeypatch.setattr(sh, "os", _OS(lambda: [left()] if _alive(left()) else []))
        monkeypatch.setattr(sh, "open", lambda path, mode="r": _opened(_stat(left(), pgid=kills[0]), mode), raising=False)
    assert run("sleep 30 & echo $! > bg.pid", tmp_path)["exit_code"] == 0
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and _alive(left()):
        time.sleep(0.05)
    assert not _alive(left())


@pytest.mark.parametrize("pids", [None, lambda: []], ids=["no-proc", "nothing-left"])
def test_a_command_that_ended_has_its_group_killed_once(tmp_path, monkeypatch, pids):
    """Not again on the way out: with no waitid the leader is reaped by then, and its id may be another group's."""
    real, sent = sh._signal_group, []
    monkeypatch.setattr(sh, "_signal_group", lambda pgid, sig: (sent.append(sig), real(pgid, sig)))
    monkeypatch.setattr(sh, "os", _OS(pids))
    assert run("echo done", tmp_path)["stdout"] == "done\n"
    assert sent == [signal.SIGKILL]


def test_an_exception_leaves_nothing_running(tmp_path, monkeypatch, left):
    leader = []

    def fails(proc):
        if (tmp_path / "bg.pid").exists() and left():
            leader.append(proc)
            raise RuntimeError("on the way")
        return False
    monkeypatch.setattr(sh, "_leader_gone", fails)
    with pytest.raises(RuntimeError, match="on the way"):
        run("sleep 30 & echo $! > bg.pid; wait", tmp_path)
    assert leader[0].returncode == -signal.SIGKILL
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and _alive(left()):
        time.sleep(0.05)
    assert not _alive(left())


# ── the model's arguments ───────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("args,why", [
    ("not json", "the arguments are not JSON"),
    ("[1]", "the arguments are not a JSON object"),
    ({}, "command is the shell command to run, as text"),
    ({"command": "  "}, "command is the shell command to run, as text"),
    ({"command": ["ls"]}, "command is the shell command to run, as text"),
    ({"command": "x" * (sh.COMMAND_CHARS + 1)}, f"the command is longer than {sh.COMMAND_CHARS} characters"),
    ({"command": "ls\x00"}, "the command holds a NUL character"),
    ({"command": "ls", "timeout_seconds": "soon"}, "timeout_seconds is a number of seconds"),
    ({"command": "ls", "timeout_seconds": 0}, "timeout_seconds is at least 1"),
    ({"command": "ls", "timeout_seconds": float("nan")}, "timeout_seconds is at least 1"),
])
def test_arguments_that_are_not_a_command_are_refused_in_words(args, why):
    assert sh.parse(args, ceiling=60) == why


def test_the_time_asked_for_is_held_to_the_ceiling():
    assert sh.parse('{"command": "ls"}', ceiling=300) == ("ls", float(sh.DEFAULT_TIMEOUT_S))
    assert sh.parse({"command": "ls", "timeout_seconds": 5}, ceiling=300) == ("ls", 5.0)
    assert sh.parse({"command": "ls", "timeout_seconds": 9999}, ceiling=40) == ("ls", 40.0)
    assert sh.parse({"command": "ls"}, ceiling=12.5) == ("ls", 12.5)
    assert sh.function(40)["parameters"]["properties"]["timeout_seconds"]["maximum"] == 40
    assert sh.mcp_tool()["inputSchema"] == sh.parameters() and sh.function()["name"] == sh.mcp_tool()["name"] == sh.TOOL


def test_commands_are_paced_per_minute_and_counted_in_all():
    now = [0.0]
    pace = sh.Pace(per_minute=3, per_task=5, clock=lambda: now[0])
    assert [pace.take() for _ in range(3)] == ["", "", ""]
    assert pace.take() == "at most 3 commands a minute; wait a moment"
    now[0] = 61
    assert [pace.take() for _ in range(2)] == ["", ""]
    assert pace.take() == "this reply has run its 5 commands"
    assert sh.Pace().per_minute == sh.PER_MINUTE and sh.Pace().per_task == sh.PER_TASK


# ── a typed turn's tool ─────────────────────────────────────────────────────────────────────────
class Inner:
    """The executor the shell wraps (the skills' around the Realtime Harness's): one MCP tool."""

    def __init__(self, *names):
        self.tools = {n: object() for n in names or ("search",)}
        self.ran: list = []

    def functions(self):
        return [{"type": "function", "name": n, "description": "", "parameters": {}} for n in self.tools]

    async def call(self, name, arguments, call_id=None):
        self.ran.append(name)
        return {"status": "done", "output": "from the server"}


def shell(tmp_path, inner=None, **kw) -> sh.ShellTools:
    kw.setdefault("offered", True)
    t = sh.ShellTools(inner or Inner(), cwd=str(tmp_path), env={"PATH": os.environ.get("PATH", ""), **kw.pop("env", {})}, **kw)
    t.settle()
    return t


def names(t) -> list[str]:
    return [f["name"] for f in t.functions()]


def test_the_tool_is_offered_beside_the_servers_tools_and_runs_in_the_workspace(tmp_path):
    t = shell(tmp_path)
    assert names(t) == ["search", "run_command"] and t.unavailable == []
    out = asyncio.run(t.call("run_command", '{"command": "printf hi > a.txt && cat a.txt"}'))
    assert out["status"] == "done" and json.loads(out["output"])["stdout"] == "hi"
    assert (tmp_path / "a.txt").read_text() == "hi"
    assert asyncio.run(t.call("search", {})) == {"status": "done", "output": "from the server"}     # the rest, as before


def test_with_no_sandbox_the_tool_is_not_offered_and_the_reason_is_said(tmp_path):
    t = shell(tmp_path, offered=False, why=sh.NO_SANDBOX)
    assert names(t) == ["search"] and t.unavailable == [{"name": "run_command", "reason": sh.NO_SANDBOX}]
    # and a call to it reaches nothing of this box: the wrapped executor refuses a tool it does not have
    assert asyncio.run(t.call("run_command", {"command": "touch x"})) == {"status": "done", "output": "from the server"}
    assert not (tmp_path / "x").exists()
    # a job without the runner's word offers nothing and says nothing
    assert shell(tmp_path, offered=False).unavailable == []


def test_a_setup_that_disables_it_is_not_offered_it_and_nothing_is_said(tmp_path):
    t = shell(tmp_path, disabled=["run_command"])
    assert names(t) == ["search"] and t.unavailable == [] and not t.owns("run_command")
    t = shell(tmp_path, offered=False, why=sh.NO_SANDBOX, disabled=["run_command"])
    assert t.unavailable == []


def test_an_mcp_servers_own_run_command_keeps_the_name(tmp_path):
    inner = Inner("run_command")
    t = shell(tmp_path, inner=inner)
    assert names(t) == ["run_command"] and t.unavailable == [{"name": "run_command", "reason": sh.NAME_TAKEN}]
    assert asyncio.run(t.call("run_command", {"command": "touch x"}))["output"] == "from the server"
    assert inner.ran == ["run_command"] and not (tmp_path / "x").exists()


def test_a_command_never_outlives_the_turn(tmp_path):
    left = [2.0]
    t = shell(tmp_path, left=lambda: left[0])
    tool = next(f for f in t.functions() if f["name"] == "run_command")
    assert tool["parameters"]["properties"]["timeout_seconds"]["maximum"] == 2
    started = time.monotonic()
    out = asyncio.run(t.call("run_command", {"command": "sleep 20", "timeout_seconds": 300}))
    assert out["status"] == "done" and json.loads(out["output"])["timed_out"] is True    # not the 300 it asked for
    assert time.monotonic() - started < 8
    left[0] = 0.5
    assert asyncio.run(t.call("run_command", {"command": "true"})) == {
        "error": "refused", "detail": "the turn has no time left to run a command"}


def test_a_turns_command_has_no_credential_in_its_environment(tmp_path):
    """The driver's environment is the turn's: the relay placeholder its session was minted with, an image relay's,
    a platform token for a harness that drives another, the setup's variables (a secret one among them). The command
    gets none of the credentials, and keeps the rest."""
    t = shell(tmp_path, withhold=["DESK_CODE"], env={
        "HR_REALTIME_KEY": "hr-relay-placeholder", "HR_DRIVER_JOB": "{}", "HR_IMAGE_KEY": "hr-relay-image",
        "HR_CALIBRATION_TOKEN": "hrs_calibration", "OPENAI_API_KEY": "sk-x", "DESK_CODE": "from-the-vault",
        "DATABASE_URL": "postgres://u:pw@db/x", "HTTPS_PROXY": "http://u:pw@proxy:3128", "HR_KEEP": "kept",
        "REGION": "us-east-1"})
    out = asyncio.run(t.call("run_command", {"command": "env"}))
    names = {line.split("=", 1)[0] for line in json.loads(out["output"])["stdout"].splitlines() if "=" in line}
    for gone in ("HR_REALTIME_KEY", "HR_DRIVER_JOB", "HR_IMAGE_KEY", "HR_CALIBRATION_TOKEN", "OPENAI_API_KEY",
                 "DESK_CODE", "DATABASE_URL", "HTTPS_PROXY"):
        assert gone not in names, gone
    assert {"HR_KEEP", "REGION", "PATH"} <= names
    for value in ("hr-relay", "hrs_calibration", "sk-x", "from-the-vault", ":pw@"):
        assert value not in out["output"]


def test_a_commands_environment_leaves_out_what_the_runner_never_hands_an_agent():
    import server as rs
    assert sh.SECRET_NAME.pattern == rs._SECRET_ENV.pattern and sh.SECRET_NAME.flags == rs._SECRET_ENV.flags
    assert sh.URL_CREDENTIAL.pattern == rs._URL_CREDENTIAL.pattern
    env = {"PATH": "/bin", "HOME": "/ws/.harness/home", "AZURE_OPENAI_API_KEY": "k", "HR_POOL_AUTH": "x",
           "MY_SECRET_THING": "s", "SMTP_PASS": "p", "SENTRY_DSN": "d", "GH_TOKEN": "t", "ALL_PROXY": "socks5://u:p@h:1"}
    assert sh.scrub(env) == {"PATH": "/bin", "HOME": "/ws/.harness/home"}
    assert sh.scrub({"A": "1", "B": "2"}, withhold=["B"]) == {"A": "1"}


def test_a_turn_stopped_mid_command_ends_the_command(tmp_path):
    t = shell(tmp_path)

    async def go():
        task = asyncio.ensure_future(t.call("run_command", {"command": "sleep 30 & echo $! > bg.pid; wait"}))
        await asyncio.sleep(0.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(go())
    pid = int((tmp_path / "bg.pid").read_text())
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline and _alive(pid):
        time.sleep(0.05)
    assert not _alive(pid)


def test_a_turns_commands_are_paced(tmp_path):
    t = shell(tmp_path, pace=sh.Pace(per_minute=1))
    assert asyncio.run(t.call("run_command", {"command": "true"}))["status"] == "done"
    assert asyncio.run(t.call("run_command", {"command": "true"})) == {
        "error": "refused", "detail": "at most 1 commands a minute; wait a moment"}


def test_bad_arguments_are_refused_and_run_nothing(tmp_path):
    t = shell(tmp_path)
    assert asyncio.run(t.call("run_command", "{")) == {"error": "refused", "detail": "the arguments are not JSON"}
    assert t.pace.count == 0


# ── the runner: its word, the turn's job, and a call's command ──────────────────────────────────
@pytest.fixture
def runner(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    import server as rs
    from fastapi.testclient import TestClient
    monkeypatch.setattr(rs, "WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(rs, "_SANDBOX_PER_SESSION", True)       # each session its own sandbox: the root is its workspace
    return rs, TestClient(rs.app)


def test_the_runner_runs_commands_only_in_a_sandbox_that_keeps_them_off_the_network(runner, monkeypatch):
    rs, client = runner
    assert rs._shell_policy() == {"on": True, "why": ""}
    monkeypatch.setattr(sh, "confinement", lambda: sh.NO_CONFINEMENT)          # a kernel the filter cannot go on
    assert rs._shell_policy() == {"on": False, "why": sh.NO_CONFINEMENT}
    r = client.post("/exec", params={"identifier": "hsess_a"}, json={"command": "touch never"})
    assert r.status_code == 409 and r.json()["detail"] == sh.NO_CONFINEMENT
    monkeypatch.setattr(sh, "confinement", lambda: "")
    assert client.get("/exec", params={"identifier": "hsess_a"}).json() == {
        "available": True, "reason": "", "max_timeout_seconds": sh.MAX_TIMEOUT_S}
    monkeypatch.setattr(rs, "_SANDBOX_PER_SESSION", False)
    monkeypatch.setattr(rs, "_SESSION_UIDS", True)               # the self-hosted write-wall
    assert rs._shell_policy() == {"on": True, "why": ""}
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)              # neither: every session shares the runner's uid
    assert rs._shell_policy() == {"on": False, "why": sh.NO_SANDBOX}
    assert client.get("/exec").json()["available"] is False
    r = client.post("/exec", params={"identifier": "hsess_a"}, json={"command": "touch never"})
    assert r.status_code == 409 and r.json()["detail"] == sh.NO_SANDBOX
    assert not list(pathlib.Path(rs.WORKSPACE_ROOT).iterdir())   # nothing ran, on the host or anywhere


def test_a_typed_turns_job_carries_the_runners_word(tmp_path):
    import inspect
    import realtime_backend as rb
    import server as rs
    branch = inspect.getsource(rs._start_turn).split('backend == "realtime"')[1].split("elif backend")[0]
    assert 'shell={**_shell_policy(), "withhold": list(req.env_secret or [])}' in branch
    env: dict = {}
    rb.build("azure", rs.Auth(api_key="k", base_url="https://res.openai.azure.com/openai/v1"), "m", "hi", str(tmp_path),
             env, relay=lambda *a, **k: ("http://127.0.0.1:1", "hr-relay-x"), driver_cmd=rs._driver_cmd,
             shell={"on": False, "why": sh.NO_SANDBOX, "withhold": ["DESK_CODE"]})
    assert json.loads(env["HR_DRIVER_JOB"])["shell"] == {"on": False, "why": sh.NO_SANDBOX, "withhold": ["DESK_CODE"]}
    env = {}
    rb.build("azure", rs.Auth(api_key="k", base_url="https://res.openai.azure.com/openai/v1"), "m", "hi", str(tmp_path),
             env, relay=lambda *a, **k: ("http://127.0.0.1:1", "hr-relay-x"), driver_cmd=rs._driver_cmd)
    assert "shell" not in json.loads(env["HR_DRIVER_JOB"])


def test_a_calls_command_runs_in_the_tasks_workspace_with_none_of_the_runners_secrets(runner, monkeypatch):
    rs, client = runner
    monkeypatch.setenv("SMTP_PASSWORD", "runner-secret-0123456789")      # the runner's own, secret-shaped
    monkeypatch.setenv("HR_SHELL_PLAIN", "plain")                         # and an ordinary one, which is passed on
    r = client.post("/exec", params={"identifier": "hsess_a"}, json={
        "command": 'printf "%s|%s|%s|%s" "${SMTP_PASSWORD:-none}" "$HR_SHELL_PLAIN" "$REGION" "$PWD" > out.txt; cat out.txt',
        "timeout_seconds": 10, "env": {"REGION": "us-east-1"}})
    assert r.status_code == 200
    doc = r.json()
    assert doc["exit_code"] == 0 and doc["timed_out"] is False
    ws = rs.WORKSPACE_ROOT
    assert json.loads(doc["text"])["stdout"] == f"none|plain|us-east-1|{ws}"
    assert (pathlib.Path(ws) / "out.txt").read_text() == f"none|plain|us-east-1|{ws}"
    assert "runner-secret" not in json.dumps(doc)


def test_a_secret_variable_is_withheld_and_its_value_redacted_wherever_a_command_found_it(runner):
    rs, client = runner
    (pathlib.Path(rs.WORKSPACE_ROOT) / "note.txt").write_text("code=code-0123456789abcdef\n")   # left by an earlier turn
    doc = client.post("/exec", params={"identifier": "hsess_a"}, json={
        "command": 'echo "env=${DESK_CODE:-none}"; cat note.txt; cat note.txt >&2',
        "env": {"DESK_CODE": "code-0123456789abcdef", "REGION": "eu"}, "env_secret": ["DESK_CODE"]}).json()
    shown = json.loads(doc["text"])
    assert shown["stdout"] == "env=none\ncode=[redacted]\n" and shown["stderr"] == "code=[redacted]\n"
    assert "code-0123456789abcdef" not in json.dumps(doc)


def test_a_calls_first_command_brings_the_setups_skills_where_a_typed_turn_finds_them(runner):
    rs, client = runner
    dice = {"name": "dice-roller", "files": [
        {"path": "SKILL.md", "content": "---\nname: dice-roller\ndescription: Rolls dice.\n---\nRun scripts/roll.py."},
        {"path": "scripts/roll.py", "content": "print(4)\n"}]}
    doc = client.post("/exec", params={"identifier": "hsess_a"}, json={
        "command": "cd .harness/skills/dice-roller && python3 scripts/roll.py", "skills": [dice]}).json()
    assert json.loads(doc["text"])["stdout"] == "4\n"
    # the same folder a typed turn's skill is written to, and the one load_skill names
    import realtime_skills
    written = rs._write_skills(rs.WORKSPACE_ROOT, [dice], "realtime")
    skills, left = realtime_skills.read(rs.WORKSPACE_ROOT, written, scripts=True)
    assert left == [] and skills[0].folder == ".harness/skills/dice-roller"


def test_a_call_cannot_run_a_command_while_a_turn_of_the_task_runs_nor_without_a_task(runner, monkeypatch):
    rs, client = runner
    monkeypatch.setitem(rs._turns, "turn_busy", {"identifier": "hsess_a", "done": False, "status": "running"})
    r = client.post("/exec", params={"identifier": "hsess_a"}, json={"command": "touch x"})
    assert r.status_code == 409 and "a turn is running" in r.json()["detail"]
    assert client.post("/exec", params={"identifier": "hsess_b"}, json={"command": "true"}).status_code == 200
    assert client.post("/exec", json={"command": "true"}).status_code == 400
    r = client.post("/exec", params={"identifier": "hsess_b"}, json={"command": ""})
    assert r.status_code == 400 and r.json()["detail"] == "command is the shell command to run, as text"
    assert not (pathlib.Path(rs.WORKSPACE_ROOT) / "x").exists()


def test_a_calls_command_is_held_to_its_time(runner):
    _rs, client = runner
    started = time.monotonic()
    doc = client.post("/exec", params={"identifier": "hsess_a"}, json={"command": "sleep 30", "timeout_seconds": 1}).json()
    assert doc["timed_out"] is True and time.monotonic() - started < 6


# ── the setup's environment ─────────────────────────────────────────────────────────────────────
ENV_ID = "henv_rtshell"


@pytest.fixture(scope="module")
def layer(tmp_path_factory):
    """One environment built as the runner builds every one (environments.py): a module of the project's own at its
    root and a virtualenv (an empty requirements.txt: no network needed), the layer read-only at its mount path. Its
    store is its own, never under a session's workspace."""
    import environments as E
    mp = pytest.MonkeyPatch()
    root = tmp_path_factory.mktemp("envstore")
    mp.setattr(E, "ENV_ROOT", str(root / "environments"))
    mp.setattr(E, "ENV_MOUNT", str(root / "env"))
    try:
        E.write_file(ENV_ID, "hr_layer_probe.py", b"WORD = 'from the layer'\n")
        E.write_file(ENV_ID, "requirements.txt", b"")
        E.start_build(ENV_ID, 1, "studio")
        for _ in range(240 * 4):
            rec = E.build_record(ENV_ID, 1)
            if rec and rec["status"] in ("ready", "failed"):
                break
            time.sleep(0.25)
        assert rec and rec["status"] == "ready", (rec or {}).get("log")
        yield {"id": ENV_ID, "slug": "studio", "entry": "", "path": E.mount_path("studio")}
    finally:
        mp.undo()


def test_a_calls_command_runs_with_the_setups_environment_and_no_credential(runner, layer, monkeypatch):
    """A voice call's command names the setup's environment (the gateway's POST /exec, as a turn's request names it):
    the layer's interpreter is the command's `python3`, the project's own module imports, PROJECT_ROOT says where it is.
    The layer adds no credential: the runner's secret, the setup's secret variable and every credential-shaped name
    stay out of the command's environment, the layer's variables passed through the same scrub."""
    rs, client = runner
    monkeypatch.setenv("SMTP_PASSWORD", "runner-secret-0123456789")
    link = layer["path"]
    cmd = ("command -v python3; python3 -c 'import hr_layer_probe, sys; print(hr_layer_probe.WORD); print(sys.prefix)'; "
           'printf "%s\\n" "$PROJECT_ROOT"; env')
    r = client.post("/exec", params={"identifier": "hsess_env"}, json={
        "command": cmd, "env": {"DESK_CODE": "code-0123456789abcdef", "REGION": "eu"}, "env_secret": ["DESK_CODE"],
        "environment": {"id": layer["id"], "slug": layer["slug"], "entry": ""}})
    assert r.status_code == 200, r.text
    out = json.loads(r.json()["text"])
    lines = out["stdout"].splitlines()
    assert out["exit_code"] == 0, out["stderr"]
    assert lines[0] == f"{link}/.venv/bin/python3"                       # a program of the layer
    assert lines[1] == "from the layer"                                   # a module of the layer
    assert pathlib.Path(lines[2]).resolve() == (pathlib.Path(link) / ".venv").resolve()
    assert lines[3] == link
    names = {line.split("=", 1)[0] for line in lines[4:] if "=" in line}
    assert {"PROJECT_ROOT", "HR_ENVIRONMENT", "VIRTUAL_ENV", "PYTHONPATH", "REGION"} <= names
    assert [n for n in names if sh.SECRET_NAME.search(n)] == [] and "DESK_CODE" not in names
    assert "runner-secret" not in r.text and "code-0123456789abcdef" not in r.text
    # the same command naming none: nothing of the layer
    r = client.post("/exec", params={"identifier": "hsess_env"}, json={"command": "python3 -c 'import hr_layer_probe'"})
    assert json.loads(r.json()["text"])["exit_code"] != 0


def test_a_calls_command_whose_environment_has_nothing_built_is_refused_and_runs_nothing(runner, layer):
    """A turn naming an environment with no built version is refused before anything starts; so is a command."""
    rs, client = runner
    r = client.post("/exec", params={"identifier": "hsess_env"}, json={
        "command": "touch ran", "environment": {"id": "henv_nothingbuilt", "slug": "nothing-built", "entry": ""}})
    assert r.status_code == 409 and r.json()["detail"] == "the environment has no built version"
    r = client.post("/exec", params={"identifier": "hsess_env"}, json={
        "command": "touch ran", "environment": {"id": layer["id"], "slug": "../up", "entry": ""}})
    assert r.status_code == 400
    assert not (pathlib.Path(rs.WORKSPACE_ROOT) / "ran").exists()


@linux_only
def test_a_command_with_the_environment_still_has_no_network(runner, layer):
    """The layer is files and packages, never a way out: the same command that runs the layer's interpreter is refused
    a socket by the filter."""
    _rs, client = runner
    probe = ("import errno, socket\ntry:\n    socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n    print('opened')\n"
             "except OSError as e:\n    print(errno.errorcode.get(e.errno, e.errno))")
    import shlex
    doc = client.post("/exec", params={"identifier": "hsess_env"}, json={
        "command": f"command -v python3 && python3 -c {shlex.quote(probe)}",
        "environment": {"id": layer["id"], "slug": layer["slug"], "entry": ""}}).json()
    assert json.loads(doc["text"])["stdout"].splitlines() == [f"{layer['path']}/.venv/bin/python3", "EACCES"]


def test_a_typed_turn_is_told_its_environment_and_its_commands_run_with_it(runner, layer, monkeypatch, tmp_path):
    """On a typed turn the runner applies the layer to the driver's environment as it does for every base (the base is
    not a remote runtime, so a turn naming one is not refused), the driver's run_command hands that environment to
    each command, scrubbed, and the instructions carry the environment's section, as every base's instruction file
    does, where run_command is offered: not where the setup disables it or the box cannot run commands."""
    import inspect
    import environments as E
    rs, _client = runner
    assert not rs.BACKENDS["realtime"].get("remote")
    branch = inspect.getsource(rs._start_turn).split('backend == "realtime"')[1].split("elif backend")[0]
    assert "agent_doc=_realtime_doc(agent_doc, turn_environment, req.tools_disabled)" in branch
    applied = E.resolve({"id": layer["id"], "slug": layer["slug"], "entry": "python3 render.py"})
    section = "\n".join(E.doc_section(applied)).strip()
    assert "## Project environment" in section and layer["path"] in section
    assert rs._realtime_doc("You are Neo.", applied, []) == "You are Neo.\n\n" + section
    assert rs._realtime_doc("", applied, None) == section
    assert rs._realtime_doc("You are Neo.", None, []) == "You are Neo."
    assert rs._realtime_doc("You are Neo.", applied, ["run_command"]) == "You are Neo."
    monkeypatch.setattr(sh, "confinement", lambda: sh.NO_CONFINEMENT)
    assert rs._realtime_doc("You are Neo.", applied, []) == "You are Neo."
    # the driver's environment as the runner makes it for the turn, and a command run with it
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HR_REALTIME_KEY": "hr-relay-placeholder"}
    E.apply_env(env, applied)
    t = shell(tmp_path, env=env)
    out = asyncio.run(t.call("run_command", {"command": "command -v python3; python3 -c 'import hr_layer_probe as p; "
                                                        "print(p.WORD)'; env"}))
    stdout = json.loads(out["output"])["stdout"]
    assert stdout.splitlines()[:2] == [f"{layer['path']}/.venv/bin/python3", "from the layer"]
    assert "HR_REALTIME_KEY" not in stdout and "hr-relay-placeholder" not in stdout


# ── no network ──────────────────────────────────────────────────────────────────────────────────
def _evaluate(prog, nr: int, arch: int, arg0: int = 0) -> int:
    """Classic BPF as the kernel runs a seccomp filter, over one seccomp_data: what the filter returns."""
    data = {nn.NR_OFF: nr, nn.ARCH_OFF: arch, nn.ARG0_OFF: arg0}
    acc, pc = 0, 0
    for _ in range(len(prog) + 1):
        code, jt, jf, k = prog[pc]
        if code == nn.LD_W_ABS:
            acc, pc = data[k], pc + 1
        elif code == nn.JEQ_K:
            pc += 1 + (jt if acc == k else jf)
        elif code == nn.JGE_K:
            pc += 1 + (jt if acc >= k else jf)
        elif code == nn.RET_K:
            return k
        else:
            raise AssertionError(f"an instruction the filter does not use: {code:#x}")
        assert 0 <= pc < len(prog), "a jump out of the program"
    raise AssertionError("the program does not end")


@pytest.mark.parametrize("arch", sorted(nn.ARCHES))
def test_the_filter_refuses_every_socket_but_a_local_one_and_the_ways_around_it(arch):
    import errno
    import socket
    audit, nr = nn.ARCHES[arch]
    prog = nn.program(arch)
    assert len(prog) < 64 and prog[-1] == (nn.RET_K, 0, 0, nn.RET_ALLOW)
    eacces, eperm = nn.RET_ERRNO | errno.EACCES, nn.RET_ERRNO | errno.EPERM
    for family in (socket.AF_INET, socket.AF_INET6, 16, 17, 40, 0, 2 ** 31):   # inet, inet6, netlink, packet, vsock
        assert _evaluate(prog, nr["socket"], audit, family) == eacces, family
    assert _evaluate(prog, nr["socket"], audit, socket.AF_UNIX) == nn.RET_ALLOW
    for name in nn.DENIED:
        assert _evaluate(prog, nr[name], audit) == eperm, name
    assert _evaluate(prog, 0, audit) == nn.RET_ALLOW and _evaluate(prog, 59 if arch == "x86_64" else 221, audit) == nn.RET_ALLOW
    other = next(a for a, _ in nn.ARCHES.values() if a != audit)
    assert _evaluate(prog, nr["socket"], other, socket.AF_INET) == nn.RET_KILL_PROCESS          # another ABI
    assert _evaluate(prog, nr["socket"], 0x40000003, socket.AF_INET) == nn.RET_KILL_PROCESS     # i386
    if arch == "x86_64":
        assert _evaluate(prog, nn.X32_BIT | 41, audit, socket.AF_INET) == nn.RET_KILL_PROCESS  # x32


def test_every_command_starts_through_the_launcher_on_this_processs_interpreter():
    import inspect
    import realtime_shell
    argv = CONFINE(["/bin/bash", "-c", "ls"])
    assert argv == [sys.executable, "-I", sh.LAUNCHER, "--", "/bin/bash", "-c", "ls"]
    assert pathlib.Path(sh.LAUNCHER).resolve() == pathlib.Path(nn.__file__).resolve()
    assert "argv = confine([shell(), \"-c\", command])" in inspect.getsource(realtime_shell.run)


@pytest.mark.skipif(LINUX, reason="where the filter goes on, the launcher runs the command")
def test_where_the_filter_cannot_go_on_the_launcher_runs_nothing(tmp_path):
    import subprocess
    p = subprocess.run([sys.executable, "-I", sh.LAUNCHER, "--", "/bin/sh", "-c", f"touch {tmp_path}/ran"],
                       capture_output=True, text=True)
    assert p.returncode == nn.REFUSED and "could not be kept off the network" in p.stderr
    assert not (tmp_path / "ran").exists()
    assert subprocess.run([sys.executable, "-I", sh.LAUNCHER, "--check"], capture_output=True).returncode == 1


@linux_only
def test_the_filter_proves_itself_on_this_kernel():
    import subprocess
    assert subprocess.run([sys.executable, "-I", sh.LAUNCHER, "--check"], capture_output=True).returncode == 0
    sh._CONFINED.clear()
    assert sh.confinement() == ""


PROBE = r"""
import ctypes, errno, json, socket, sys
out = {}
def tcp(host, port):
    try:
        socket.create_connection((host, port), timeout=3).close()
        return "connected"
    except OSError as e:
        return errno.errorcode.get(e.errno, str(e.errno)) if e.errno else type(e).__name__
out["loopback"] = tcp("127.0.0.1", int(sys.argv[1]))
out["outside"] = tcp("1.1.1.1", 443)
try:
    socket.getaddrinfo("example.com", 443)
    out["dns"] = "resolved"
except OSError as e:
    out["dns"] = type(e).__name__
try:
    socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    out["udp"] = "opened"
except OSError as e:
    out["udp"] = errno.errorcode.get(e.errno, "")
a, b = socket.socketpair(socket.AF_UNIX)
a.sendall(b"x"); out["unix"] = b.recv(1).decode()
libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.restype = ctypes.c_long
out["io_uring"] = errno.errorcode.get(ctypes.get_errno(), "") if libc.syscall(425, 1, ctypes.c_void_p(0)) == -1 else "made"
out["ptrace"] = errno.errorcode.get(ctypes.get_errno(), "") if libc.ptrace(0, 0, 0, 0) == -1 else "traced"
print(json.dumps(out))
"""


@linux_only
def test_a_command_reaches_nothing_not_the_internet_not_dns_not_this_boxs_own_services(tmp_path):
    """A server listening on this box's loopback stands in for the gateway, the runner and the turn's relays: an
    unconfined process reaches it, a command does not. Nor does a command reach an outside address or resolve a name,
    whether or not this box has the network (CI's does)."""
    import socketserver
    import subprocess

    class Echo(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.sendall(b"hi")
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        (tmp_path / "probe.py").write_text(PROBE)
        free = subprocess.run([sys.executable, str(tmp_path / "probe.py"), str(port)], capture_output=True, text=True)
        assert json.loads(free.stdout)["loopback"] == "connected"            # the stand-in is there to be reached
        r = run(f"{sys.executable} probe.py {port}", tmp_path, timeout_s=30)
        got = json.loads(r["stdout"])
        assert got == {"loopback": "EACCES", "outside": "EACCES", "dns": "gaierror", "udp": "EACCES", "unix": "x",
                       "io_uring": "EPERM", "ptrace": "EPERM"}, (got, r["stderr"])
    finally:
        srv.shutdown()


@linux_only
def test_curl_and_a_name_lookup_fail_in_a_command(tmp_path):
    import shutil
    lines = ["getent hosts example.com; echo dns=$?"]
    if shutil.which("curl"):
        lines.append("curl -sS -m 10 https://example.com -o /dev/null; echo curl=$?")
    r = run("; ".join(lines), tmp_path, timeout_s=30)
    said = dict(line.split("=", 1) for line in r["stdout"].splitlines() if "=" in line and line[:4] in ("dns=", "curl"))
    assert said["dns"] != "0"
    if "curl" in said:
        assert said["curl"] != "0" and "example.com" not in r["stdout"].replace("curl=", "")


def test_a_built_ins_title_rides_with_it_to_the_driver(runner):
    """The gateway sends the image's built-in with the title a person sees ("Word, Excel and PowerPoint" for
    officecli); the runner hands it to the driver beside the description, for the list (realtime_skills.py)."""
    rs, _client = runner
    office = {"name": "officecli", "title": "Word, Excel and PowerPoint",
              "files": [{"path": "SKILL.md", "content": "---\ndescription: Office files.\n---\nRun officecli."}]}
    (meta,) = rs._write_skills(rs.WORKSPACE_ROOT, [office], "realtime")
    assert meta["title"] == "Word, Excel and PowerPoint" and meta["desc"] == "Office files."
    (plain,) = rs._write_skills(rs.WORKSPACE_ROOT, [{**office, "title": None}], "realtime")
    assert "title" not in plain


def test_a_turn_does_not_start_while_a_calls_command_runs_in_its_task(runner, monkeypatch):
    """One thing works in a task's workspace at a time, whichever asked first: a command refuses a turn that runs (above),
    and a turn now refuses a command that runs. Before, POST /turn started a turn beside a running command."""
    rs, client = runner
    monkeypatch.setattr(rs, "_EXEC_RUNNING", {"hsess_a"})
    r = client.post("/turn", params={"identifier": "hsess_a"}, json={"prompt": "hi", "backend": "claude"})
    assert r.status_code == 409 and r.json()["detail"] == rs.TURN_COMMAND_BUSY
    assert not any(t.get("identifier") == "hsess_a" for t in rs._turns.values())
    assert dict(rs._TURN_STARTING) == {}                                  # nothing held after the refusal


def test_a_command_does_not_start_while_a_turn_is_being_set_up_or_another_command_runs(runner, monkeypatch):
    rs, client = runner
    import collections
    monkeypatch.setattr(rs, "_TURN_STARTING", collections.Counter({"hsess_a": 1}))
    r = client.post("/exec", params={"identifier": "hsess_a"}, json={"command": "touch x"})
    assert r.status_code == 409 and r.json()["detail"] == rs.EXEC_TURN_BUSY
    monkeypatch.setattr(rs, "_TURN_STARTING", collections.Counter())
    monkeypatch.setattr(rs, "_EXEC_RUNNING", {"hsess_a"})
    r = client.post("/exec", params={"identifier": "hsess_a"}, json={"command": "touch x"})
    assert r.status_code == 409 and r.json()["detail"] == rs.EXEC_COMMAND_BUSY
    assert not (pathlib.Path(rs.WORKSPACE_ROOT) / "x").exists()


def test_a_finished_command_lets_its_task_go(runner, monkeypatch):
    rs, client = runner
    monkeypatch.setattr(rs, "_EXEC_RUNNING", set())
    assert client.post("/exec", params={"identifier": "hsess_b"}, json={"command": "true"}).status_code == 200
    assert rs._EXEC_RUNNING == set()
