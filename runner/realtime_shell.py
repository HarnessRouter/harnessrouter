"""`run_command` on the Realtime base: one shell command, run in the task's sandbox.

Every other base runs its agent's commands with the agent's own shell, as a child of the agent's process, which the
runner started AS THE SESSION (server.py _in_session: the session's own uid behind the self-hosted write-wall, or the
session's own container on a per-session sandbox), in the session's workspace, with the environment the runner gave
the turn (_child_env: none of the runner's own secrets). A command here runs the same way, from one of two places:

  a typed turn   the driver (realtime_driver.py) is that process already: it runs the command as its own child, in
                 the workspace, with its own environment less the turn's relay placeholder and its job
  a voice call   the Realtime Harness that carries the call runs beside the gateway, outside every sandbox, so it never
                 runs a command itself: it calls the gateway's shell server (gateway/app.py, POST /v1/mcp/call-shell)
                 with a credential for that one call, and the gateway asks the runner (server.py, POST /exec), which
                 runs the command as the session, in the session's workspace, as it starts a turn

Either way a command runs with the setup's environment when it names one, as every base's shell does: on a typed turn
the runner put the layer's variables in the driver's environment (environments.apply_env), which a command inherits;
on a call the gateway names the environment on each command and /exec applies the same layer. The layer is files and
packages, never a way out: the filter and the scrub below hold for it as for everything else.

Never anywhere else. On an instance with no sandbox (neither HR_SESSION_UIDS nor HR_SANDBOX_PER_SESSION) the tool is not
offered and the reason is said; nothing falls back to the runner's or the gateway's own host.

NO NETWORK. What the model reads can be written by anyone (a calendar event, a page a tool fetched), and its command is
untrusted input, so a command must not be a way to send anything anywhere. Every command starts through no_network.py,
which installs a seccomp filter and then becomes the command: no socket but AF_UNIX (no TCP or UDP, outside or on this
box's loopback, so no DNS), no io_uring, no ptrace or borrowing another process's connection; the filter is inherited
by everything the command starts and cannot be removed. The platform has no egress allowlist of its own to give it, so it
has none. Where the filter cannot be installed (confinement() says why) the tool is not offered, and a command that
reaches the launcher anyway is not run.

NO CREDENTIAL. A command's environment is the turn's (the runner's own less everything secret-shaped, _child_env), and
then less every name of a credential's shape again (scrub: a relay placeholder, a platform token) and the setup's
variables whose values came from a secret reference (`withhold`): with no network, a command has no use for one, and
the model could otherwise read one and hand it to another tool.

What a command is given and what bounds it:
  - one command, run as `bash -c` (sh where there is no bash), at most COMMAND_CHARS characters, nothing on stdin
  - a process group of its own: when the command ends, what it left running in that group ends with it, and a command
    past its time is sent SIGTERM, then SIGKILL TERM_GRACE_S later
  - the time it asks for, at most the caller's ceiling: MAX_TIMEOUT_S and what is left of a typed turn; on a call, the
    gateway's ceiling, under the harness's own tool timeout
  - its output whole, both streams as they came, up to what one answer carries (ANSWER_CHARS, and no more than a call
    says its conversation has left). Of a longer output the
    answer carries the beginning and a larger part of the end, and between them, where the gap is, how many bytes are not
    there and how to read them (NOT_HERE), so nothing is left out in silence. The command runs to its end all the same,
    and one that prints without end costs a fixed amount of memory and no more
  - PER_MINUTE commands a minute and PER_TASK in all, per turn or per call (Pace)

Standard library only: the driver imports this in the Realtime Harness's own environment, the runner in its own.
"""
from __future__ import annotations

import collections
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import threading
import time

TOOL = "run_command"
DEFAULT_TIMEOUT_S = 60
MAX_TIMEOUT_S = 300
COMMAND_CHARS = 8000
# What one answer carries of a command's two streams together, in characters as the conversation has them: the answer is
# JSON, and goes into it as a string of JSON once more (a newline is three, a quote four). The answer goes into the call's conversation, and a conversation that no
# longer fits the model's window ends the call: 240,000 characters were 62,000 tokens of English or code, 135,000 of
# Chinese and 164,000 of base64 (o200k_base). This many are a tenth of that.
ANSWER_CHARS = 24_000
# A stream that is not carried whole: the share of its room that goes to its beginning; the rest goes to its end, where
# errors and results stand.
HEAD_SHARE = 1 / 3
STREAM_BYTES = 4 * ANSWER_CHARS      # kept of a stream's beginning and of its end: a character is at most four bytes
# Of a call that says how much its conversation has left (`answer_tokens`, from the voice service by way of the
# gateway), the answer also takes no more than that. For a tokenizer that builds on bytes a token stands for at least
# one, so the answer's bytes are never fewer than its tokens; for any other, the reserve of the window is the margin.
# LEAST_TOKENS is there always, for the exit code and the last error. A number no window has is no number.
LEAST_TOKENS = 2000
MOST_TOKENS = 1_050_000
PIECE = 5 / 6               # of the room, what the sentence below tells the model to read at a time
NOT_HERE = ("\n[... {n:,} bytes of the output are not here: this answer carries no more. To read them, run the command "
            "again with its output sent to a file in the workspace (`... > out.txt 2>&1`) and read the file in pieces "
            "(`tail -c +1 out.txt | head -c {piece}`, then from +{after}, and so on) ...]\n")
HIDDEN = "[redacted]"        # what stands for a value the answer may not show
TERM_GRACE_S = 2.0          # SIGTERM, then this long, then SIGKILL
DRAIN_S = 0.5               # after the command ends, how long its output is still read (a process outside its group may hold it)
PER_MINUTE = 30
PER_TASK = 200
# what a typed turn's command does not inherit from the driver: the relay placeholder the turn mints its one session
# with, and the job (which the driver also takes out of its own environment at its start)
NOT_INHERITED = ("HR_REALTIME_KEY", "HR_DRIVER_JOB")

DESCRIPTION = ("Run one shell command in this task's workspace, a sandbox, and get back its exit code, its output and "
               "how long it took. The workspace is the current directory, and the files a command writes there are "
               "the task's files. Each command starts a new shell, so a `cd` or a variable does not carry over; join "
               "steps with `&&`. Nothing waits for input, and anything the command leaves running ends with it.")
NAME_TAKEN = "an MCP server has a tool named " + TOOL
NO_SANDBOX = "commands are not run here, because tasks here have no sandbox"
NO_CONFINEMENT = "commands are not run here, because they could not be kept off the network"
LAUNCHER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no_network.py")
# A credential's shape, the runner's own rule for what an agent process never inherits (server.py _SECRET_ENV and
# _URL_CREDENTIAL; test_realtime_shell holds the two the same), applied again to a command's environment.
SECRET_NAME = re.compile(r"^(HARNESS_INTERNAL_KEY|HR_AUTH_.*|HR_SECRET_KEY|HR_SESSION_KEY|HR_POOL_.*)$"
                         r"|_API_KEY$|_SECRET(_|$)|_TOKEN$|PASSWORD"
                         r"|^AWS_BEARER_TOKEN_|^GOOGLE_APPLICATION_CREDENTIALS$"
                         r"|_KEY$|_PASS(WORD)?$|_PWD$|_CREDENTIALS?$|_DSN$", re.I)
URL_CREDENTIAL = re.compile(r"://[^/@\s:]*:[^/@\s]*@")


def parameters(max_timeout: float = MAX_TIMEOUT_S) -> dict:
    top = int(max_timeout)
    return {"type": "object", "additionalProperties": False, "required": ["command"],
            "properties": {"command": {"type": "string", "description": "The command, as you would type it in bash."},
                           "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": top,
                                               "description": f"How long it may run, at most {top} seconds."}}}


def function(max_timeout: float = MAX_TIMEOUT_S) -> dict:
    """The tool as a realtime session takes a function."""
    return {"type": "function", "name": TOOL, "description": DESCRIPTION, "parameters": parameters(max_timeout)}


def mcp_tool(max_timeout: float = MAX_TIMEOUT_S) -> dict:
    """The tool as an MCP server lists it."""
    return {"name": TOOL, "description": DESCRIPTION, "inputSchema": parameters(max_timeout)}


def parse(arguments, *, ceiling: float, default: float = DEFAULT_TIMEOUT_S) -> tuple[str, float] | str:
    """The model's arguments -> (command, seconds), or the reason they are refused. Seconds are within 1 and
    `ceiling`: a larger ask is read as the ceiling, as a typed turn reads max_minutes."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError:
            return "the arguments are not JSON"
    if not isinstance(arguments, dict):
        return "the arguments are not a JSON object"
    command = arguments.get("command")
    if not isinstance(command, str) or not command.strip():
        return "command is the shell command to run, as text"
    if len(command) > COMMAND_CHARS:
        return f"the command is longer than {COMMAND_CHARS} characters"
    if "\x00" in command:
        return "the command holds a NUL character"
    asked = arguments.get("timeout_seconds")
    if asked is None:
        seconds = float(default)
    else:
        try:
            seconds = float(asked)
        except (TypeError, ValueError):
            return "timeout_seconds is a number of seconds"
        if seconds != seconds or seconds < 1:          # NaN, or under a second
            return "timeout_seconds is at least 1"
    return command, max(1.0, min(seconds, float(ceiling)))


# The windows of the models that read a command's answer, in tokens of input, as their makers' pages give them (OpenAI,
# Google, Azure; read 2026-12-30). gateway/call_shell.py has the same. A model that is not here has no number.
WINDOWS = {"gpt-realtime-2.1": 128_000, "gemini-3.8-live": 131_072, "gpt-6.1-sol": 922_000}


def answer_tokens(v) -> int | None:
    """The room a call says its conversation has left, or None for anything but a whole number a window can have."""
    return v if type(v) is int and 0 <= v <= MOST_TOKENS else None


class _Room:
    """What one answer carries: ANSWER_CHARS characters, and no more bytes than `tokens` when the call says its room. One
    measure holds both: a character counts as one, or as its bytes' share of the tokens where that is more."""

    def __init__(self, tokens: int | None = None):
        self.per_byte = 0.0 if tokens is None else ANSWER_CHARS / max(tokens, LEAST_TOKENS)
        self._sizes: dict[str, float] = {}
        piece = ANSWER_CHARS if tokens is None else min(ANSWER_CHARS, max(tokens, LEAST_TOKENS))
        self.piece = int(piece * PIECE)

    def size(self, c: str) -> float:
        """How much of the room `c` takes, as the conversation has it (a byte that is no character is U+FFFD)."""
        n = self._sizes.get(c)
        if n is None:
            said = c.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
            for _ in range(2):
                said = json.dumps(said, ensure_ascii=False)[1:-1]
            n = self._sizes[c] = max(len(said), len(said.encode("utf-8")) * self.per_byte)
        return n


def _units(text: str, hide, size) -> list[tuple[str, float, int]]:
    """`text` as (what is shown, how much of the answer's room that takes, how many bytes it was): a character each, and each value of `hide`, whole, as one HIDDEN, so that no cut ever leaves a part of one."""
    out, at = [], 0
    found = re.finditer("|".join(re.escape(v) for v in hide), text) if hide else ()
    for m in found:
        out += [(c, size(c), len(c.encode("utf-8", "surrogateescape"))) for c in text[at:m.start()]]
        out.append((HIDDEN, size(HIDDEN), len(m.group().encode("utf-8", "surrogateescape"))))
        at = m.end()
    return out + [(c, size(c), len(c.encode("utf-8", "surrogateescape"))) for c in text[at:]]


def _taken(units, room: float, most: int) -> tuple[list[str], int]:
    """(what is shown of `units`, from the first on, while `room` of the answer and `most` bytes of the stream
    hold it; the bytes it was)."""
    shown, was = [], 0
    for text, size, n in units:
        room -= size
        if room < 0 or was + n > most:
            break
        shown.append(text)
        was += n
    return shown, was


def _said(shown) -> str:
    """The text of these parts, a byte that is no character as U+FFFD."""
    return "".join(shown).encode("utf-8", "surrogateescape").decode("utf-8", "replace")


class _Kept:
    """One stream while the command prints: its first STREAM_BYTES bytes, its last, and how many came in all."""

    def __init__(self, hide=(), room: _Room | None = None):
        self.room = room or _Room()
        # longest first, so a value that contains another is hidden whole
        self.hide = sorted({str(v) for v in hide if v}, key=len, reverse=True)
        self.head = bytearray()
        self.tail = bytearray()
        self.total = 0

    def add(self, data: bytes) -> None:
        self.total += len(data)
        self.head += data[:max(STREAM_BYTES - len(self.head), 0)]
        self.tail += data
        if len(self.tail) > 2 * STREAM_BYTES:
            del self.tail[:-STREAM_BYTES]

    def _parts(self) -> tuple[list, list]:
        """The stream's beginning and its end as _units. A byte that is no character stands for itself (surrogateescape),
        so every part counts its own bytes."""
        first = _units(bytes(self.head).decode("utf-8", "surrogateescape"), self.hide, self.room.size)
        if self.total <= len(self.head):
            return first, first
        return first, _units(bytes(self.tail).decode("utf-8", "surrogateescape"), self.hide, self.room.size)

    def size(self) -> float:
        """How much of the room the whole stream takes; ANSWER_CHARS + 1 for one no answer carries whole."""
        return ANSWER_CHARS + 1 if self.total > len(self.head) else sum(u[1] for u in self._parts()[0])

    def text(self, room: float) -> tuple[str, int]:
        """(the stream as `room` of the answer carries it, how many of its bytes are not there): whole where it
        fits, else its beginning, the sentence that says what is missing, and its end, whole characters only."""
        first, last = self._parts()
        if self.total <= len(self.head) and sum(u[1] for u in first) <= room:
            return _said(u[0] for u in first), 0
        # A value of `hide` may lie across the kept bytes' own edge, where only a part of it is seen: that far from the
        # edge nothing is taken. Hidden values are shorter than they were, so a cut can come near it.
        edge = max((len(v.encode("utf-8", "surrogatepass")) for v in self.hide), default=0)
        whole = self.total <= len(self.head)
        begin, b = _taken(first, int(room * HEAD_SHARE), self.total if whole else len(self.head) - edge)
        end, e = _taken(reversed(last), room - int(room * HEAD_SHARE),
                        self.total - b if whole else min(len(self.tail) - edge, self.total - b))
        gone = self.total - b - e
        return _said(begin) + NOT_HERE.format(n=gone, piece=self.room.piece, after=self.room.piece + 1) + _said(reversed(end)), gone


def _shares(out: float, err: float) -> tuple[float, float]:
    """The answer's room for stdout and stderr, which take `out` and `err` of it whole: half each, and what one does
    not need goes to the other, so a long stdout never pushes the errors out."""
    half = ANSWER_CHARS // 2
    return max(half, ANSWER_CHARS - err), max(half, ANSWER_CHARS - out)


def shell() -> str:
    return shutil.which("bash", path="/usr/local/bin:/usr/bin:/bin") or "/bin/sh"


def confine(argv: list[str]) -> list[str]:
    """The command line that runs `argv` with no network: through no_network.py, on this process's own interpreter."""
    return [sys.executable, "-I", LAUNCHER, "--", *argv]


_CONFINED: list[bool] = []


def confinement() -> str:
    """"" when a command can be kept off the network on this box, else the reason it cannot: the launcher installs
    its filter and proves it (no_network.py --check), once per process."""
    if not _CONFINED:
        try:
            ok = subprocess.run([sys.executable, "-I", LAUNCHER, "--check"], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=20).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        _CONFINED.append(ok)
    return "" if _CONFINED[0] else NO_CONFINEMENT


def scrub(env: dict, withhold=()) -> dict:
    """A command's environment: `env` less every name of a credential's shape, every value that carries a password in
    a URL, the names in `withhold` and NOT_INHERITED."""
    off = {str(n) for n in withhold or ()} | set(NOT_INHERITED)
    return {k: v for k, v in env.items()
            if k not in off and not SECRET_NAME.search(k) and not URL_CREDENTIAL.search(str(v or ""))}


def _leader_gone(proc: subprocess.Popen) -> bool:
    """Whether the command's own process has exited, WITHOUT reaping it (Linux, where the runner runs): while it is a
    zombie its pid, which is also its group's id, cannot be given to another process, so the group is still killed by
    that id safely. Where there is no waitid (macOS, for development) it is reaped here, and the group is killed at
    once after."""
    if hasattr(os, "waitid"):
        try:
            return os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
        except ChildProcessError:
            return True
    return proc.poll() is not None


def _signal_group(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _kill_group(pgid: int) -> None:
    """SIGKILL the whole process group, again while /proc shows a member still running, for at most DRAIN_S. Once where
    there is no /proc (macOS, for development)."""
    deadline = time.monotonic() + DRAIN_S
    while True:
        _signal_group(pgid, signal.SIGKILL)
        if not os.path.isdir("/proc"):
            return
        running = False
        try:
            members = os.listdir("/proc")
        except OSError:
            members = ()
        for member in members:
            if not member.isdigit():
                continue
            try:
                with open(f"/proc/{member}/stat", "rb") as f:     # bytes: a process's name need not be UTF-8
                    fields = f.read().rsplit(b")", 1)[1].split()
                if fields[0] != b"Z" and int(fields[2]) == pgid:
                    running = True
                    break
            except (OSError, IndexError, ValueError):             # gone since the listing, or not readable
                pass
        if not running or time.monotonic() >= deadline:
            return
        time.sleep(0.02)


def run(command: str, *, cwd: str, env: dict, timeout_s: float, stop: threading.Event | None = None,
        wrap=None, hide=(), tokens: int | None = None) -> dict:
    """Run one command and say how it went: {exit_code, duration_ms, stdout, stderr, timed_out, stopped, cut}, where
    `cut` names, per stream, the bytes the answer does not carry (ANSWER_CHARS), said in the stream where they are missing.

    `wrap(argv) -> argv` makes the command line the caller's process runs as the session (the runner's _in_session),
    never a shell of its own. `stop` ends the command early (the turn was stopped). `hide`: the values the streams never
    show, not in part either: they are taken out before a long stream is shortened. `tokens`: what the
    conversation has left for the answer (answer_tokens), None when nobody said. Raises OSError when the command
    could not be started at all."""
    started = time.monotonic()
    argv = confine([shell(), "-c", command])
    if wrap is not None:
        argv = wrap(argv)
    proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True, close_fds=True)
    room = _Room(tokens)
    out, err = _Kept(hide, room), _Kept(hide, room)
    streams = {proc.stdout.fileno(): out, proc.stderr.fileno(): err}
    open_fds = set(streams)
    deadline = started + max(float(timeout_s), 0.0)
    timed_out = stopped = False
    termed_at: float | None = None
    ended_at: float | None = None
    try:
        while True:
            now = time.monotonic()
            if ended_at is None and termed_at is None:
                if now >= deadline:
                    timed_out = True
                elif stop is not None and stop.is_set():
                    stopped = True
                if timed_out or stopped:
                    _signal_group(proc.pid, signal.SIGTERM)
                    termed_at = now
            if ended_at is None and termed_at is not None and now - termed_at >= TERM_GRACE_S:
                _signal_group(proc.pid, signal.SIGKILL)
            if open_fds:
                ready, _w, _x = select.select(list(open_fds), [], [], 0.05)
                for fd in ready:
                    try:
                        data = os.read(fd, 65536)
                    except OSError:
                        data = b""
                    if data:
                        streams[fd].add(data)
                    else:
                        open_fds.discard(fd)
            else:
                time.sleep(0.02)
            if ended_at is None and _leader_gone(proc):
                # what the command left running in its group ends with it: killed while its leader still holds the id
                _kill_group(proc.pid)
                ended_at = time.monotonic()
            if ended_at is not None and (not open_fds or time.monotonic() - ended_at >= DRAIN_S):
                break
    finally:
        if ended_at is None:                   # an exception on the way: nothing is left running
            _kill_group(proc.pid)
        code = proc.wait()
        for f in (proc.stdout, proc.stderr):
            try:
                f.close()
            except OSError:
                pass
    for_out, for_err = _shares(out.size(), err.size())
    stdout, cut_out = out.text(for_out)
    stderr, cut_err = err.text(for_err)
    return {"exit_code": code if code >= 0 else 128 - code, "duration_ms": int((time.monotonic() - started) * 1000),
            "stdout": stdout, "stderr": stderr, "timed_out": timed_out, "stopped": stopped,
            "cut": {k: v for k, v in (("stdout", cut_out), ("stderr", cut_err)) if v}}


def text(result: dict, timeout_s: float | None = None) -> str:
    """What the model reads of a command: its exit code, its time, its two streams, and why it ended when that was
    not by itself."""
    doc = {"exit_code": result.get("exit_code"), "duration_ms": result.get("duration_ms"),
           "stdout": result.get("stdout") or "", "stderr": result.get("stderr") or ""}
    if result.get("timed_out"):
        doc["timed_out"] = True
        doc["note"] = (f"the command passed its {timeout_s:g} seconds and was stopped" if timeout_s
                       else "the command passed its time and was stopped")
    if result.get("stopped"):
        doc["stopped"] = True
    if result.get("cut"):
        doc["bytes_not_carried"] = {k: int(v) for k, v in result["cut"].items() if v}
    return json.dumps(doc, ensure_ascii=False)


def values_of(env: dict, names) -> list[str]:
    """The values of `names` in a turn's environment, each also as JSON writes it inside a string: what a command's output
    never shows, wherever the command found it. One under 8 characters is left, except an answer to a secret question
    (the rule of the runner's _turn_secrets)."""
    out: set[str] = set()
    for n in names or ():
        v = str(env.get(n) or "")
        if len(v) >= 8 or (v and str(n).startswith("HR_INPUT_")):
            out |= {v, json.dumps(v)[1:-1], json.dumps(v, ensure_ascii=False)[1:-1]}
    return sorted(out, key=len, reverse=True)


def env_for(env: dict, withhold=()) -> dict:
    """A typed turn's command's environment: the driver's own (the one the runner gave the turn), scrubbed: no relay
    placeholder, no platform token, no job, none of the setup's secret variables."""
    return scrub(env, withhold)


class Pace:
    """PER_MINUTE commands in any minute and PER_TASK in all, for one typed turn (a call's are the gateway's)."""

    def __init__(self, per_minute: int = PER_MINUTE, per_task: int = PER_TASK, clock=time.monotonic):
        self.per_minute, self.per_task, self.clock = per_minute, per_task, clock
        self.recent: collections.deque = collections.deque()
        self.count = 0

    def take(self) -> str:
        """"" when a command may run now (and it is counted), else the reason it may not."""
        now = self.clock()
        while self.recent and now - self.recent[0] >= 60:
            self.recent.popleft()
        if self.count >= self.per_task:
            return f"this reply has run its {self.per_task} commands"
        if len(self.recent) >= self.per_minute:
            return f"at most {self.per_minute} commands a minute; wait a moment"
        self.recent.append(now)
        self.count += 1
        return ""


class ShellTools:
    """A typed turn's tool executor, with `run_command` beside the tools it wraps (realtime_skills.SkillTools, around
    the Realtime Harness's ToolExecutor). The command runs as this process's child: the driver is already the session,
    in its sandbox (see the module's docstring).

    `offered` is the runner's word that the turn runs in a sandbox, `why` its reason when it does not. `left()` answers
    the seconds the turn has before it ends itself, or None: a command never outlives its turn."""

    def __init__(self, inner, *, cwd: str, env: dict, offered: bool, why: str = "", disabled: list | None = None,
                 left=None, pace: Pace | None = None, withhold=(), window: int = 0):
        self._inner = inner
        self.cwd, self.env = cwd, env_for(env, withhold)
        self.hide = values_of(env, withhold)
        self.disabled = TOOL in {str(t) for t in disabled or []}
        self.offered = bool(offered) and not self.disabled
        # said on the turn: the runner's reason when it is not offered for one; nothing when the setup disabled it,
        # nor when the job carried no word on it (`why` empty)
        self.unavailable: list[dict] = [] if offered or self.disabled or not why else [{"name": TOOL, "reason": why}]
        self._left = left
        self.pace = pace or Pace()
        self.window = window            # of the model that reads the answers; 0 when it is not known

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    def settle(self) -> None:
        """After the wrapped executor listed its tools: an MCP server's own `run_command` keeps the name (it is the
        tool the setup was configured with), and the shell is not offered."""
        if self.offered and TOOL in getattr(self._inner, "tools", {}):
            self.offered = False
            self.unavailable = [{"name": TOOL, "reason": NAME_TAKEN}]

    def ceiling(self) -> float:
        left = self._left() if self._left is not None else None
        return MAX_TIMEOUT_S if left is None else min(MAX_TIMEOUT_S, left)

    def functions(self) -> list[dict]:
        own = [function(max(1, int(self.ceiling())))] if self.offered else []
        return self._inner.functions() + own

    def owns(self, name: str) -> bool:
        return self.offered and name == TOOL

    async def call(self, name: str, arguments, call_id: str | None = None) -> dict:
        if not self.owns(name):
            return await self._inner.call(name, arguments, call_id)
        import asyncio
        ceiling = self.ceiling()
        if ceiling < 1:
            return {"error": "refused", "detail": "the turn has no time left to run a command"}
        got = parse(arguments, ceiling=ceiling)
        if isinstance(got, str):
            return {"error": "refused", "detail": got}
        why = self.pace.take()
        if why:
            return {"error": "refused", "detail": why}
        command, seconds = got
        stop = threading.Event()
        # the voice service's count of what the conversation has left; one without it (before 0.4.25) has no such thing
        room = getattr(self._inner, "room", None)
        share, tokens = room.take(self.window) if room is not None else (None, None)
        try:
            result = await asyncio.to_thread(run, command, cwd=self.cwd, env=self.env, timeout_s=seconds, stop=stop,
                                             hide=self.hide, tokens=answer_tokens(tokens))
        except asyncio.CancelledError:
            stop.set()                         # the turn was stopped: the command's group is ended by its own thread
            raise
        except OSError as e:
            return {"error": "tool_error", "detail": f"the command could not be started ({type(e).__name__})"}
        finally:
            if room is not None:
                room.give_back(share)
        return {"status": "done", "output": text(result, seconds)}
