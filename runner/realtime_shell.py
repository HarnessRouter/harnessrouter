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
  - its output whole, both streams as they came, up to what one answer carries (ANSWER_CHARS, the provider's item
    size less room for the rest of the answer). A command that prints more runs to its end all the same, and the
    answer says how many bytes of each stream it does not carry and how to read them all (send the output to a file
    in the workspace and read it in pieces), so nothing is left out in silence and a command that prints without end
    costs the memory of one answer and no more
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
# What one answer carries of a command's two streams together, in characters as the answer writes them (JSON, where a
# newline is two and a control character six): the provider takes at most 256,000 characters in one item (measured on
# gpt-realtime-2.1; gateway/call_skills.py PART_CHARS), less room for the answer's other fields. Past it nothing is
# kept, and the answer says how many bytes of each stream it does not carry and how to read them (NOT_CARRIED); it is
# never a cut in silence.
ANSWER_CHARS = 240_000
NOT_CARRIED = ("the command printed {n:,} bytes more than one answer carries ({most:,} characters of output in all), "
               "on {where}; they are not here. To read all of it, run the command again with its output sent to a "
               "file in the workspace (`... > out.txt 2>&1`) and read the file in pieces (`sed -n '1,2000p' out.txt`).")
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


def _written(data: bytes) -> int:
    """How many characters `data` takes in the answer's JSON."""
    return len(json.dumps(data.decode("utf-8", "replace"), ensure_ascii=False)) - 2


class _Room:
    """What one answer still carries of a command's output, shared by its two streams in the order they print."""

    def __init__(self, most: int = 0):
        self.left = most or ANSWER_CHARS


class _Kept:
    """One stream as it came, whole, while the answer has room for it (`room`), and how many bytes came in all."""

    def __init__(self, room: _Room):
        self.room = room
        self.kept = bytearray()
        self.total = 0

    def add(self, data: bytes) -> None:
        self.total += len(data)
        if self.room.left <= 0 or not data:
            return
        size = _written(data)
        if size > self.room.left:      # the part of it that fits, whole characters only
            n = len(data) * self.room.left // size
            while n > 0 and (_written(data[:n]) > self.room.left or (data[n] & 0xC0) == 0x80):
                n -= 1 if (data[n] & 0xC0) == 0x80 else max(1, n // 20)
            data = data[:max(n, 0)]
            self.room.left = 0
        else:
            self.room.left -= size
        self.kept += data

    def text(self) -> tuple[str, int]:
        """(what is kept, as text; how many bytes of the stream the answer does not carry)."""
        return bytes(self.kept).decode("utf-8", "replace"), self.total - len(self.kept)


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
        wrap=None) -> dict:
    """Run one command and say how it went: {exit_code, duration_ms, stdout, stderr, timed_out, stopped, cut}, where
    `cut` names, per stream, the bytes past what one answer carries (ANSWER_CHARS), which `text` says how to read.

    `wrap(argv) -> argv` makes the command line the caller's process runs as the session (the runner's _in_session),
    never a shell of its own. `stop` ends the command early (the turn was stopped). Raises OSError when the command
    could not be started at all."""
    started = time.monotonic()
    argv = confine([shell(), "-c", command])
    if wrap is not None:
        argv = wrap(argv)
    proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True, close_fds=True)
    room = _Room()
    out, err = _Kept(room), _Kept(room)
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
    stdout, cut_out = out.text()
    stderr, cut_err = err.text()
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
        cut = {k: int(v) for k, v in result["cut"].items() if v}
        doc["bytes_not_carried"] = cut
        doc["output_note"] = NOT_CARRIED.format(n=sum(cut.values()), most=ANSWER_CHARS,
                                                where=" and ".join(f"{k} {v:,}" for k, v in cut.items()))
    return json.dumps(doc, ensure_ascii=False)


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
                 left=None, pace: Pace | None = None, withhold=()):
        self._inner = inner
        self.cwd, self.env = cwd, env_for(env, withhold)
        self.disabled = TOOL in {str(t) for t in disabled or []}
        self.offered = bool(offered) and not self.disabled
        # said on the turn: the runner's reason when it is not offered for one; nothing when the setup disabled it,
        # nor when the job carried no word on it (`why` empty)
        self.unavailable: list[dict] = [] if offered or self.disabled or not why else [{"name": TOOL, "reason": why}]
        self._left = left
        self.pace = pace or Pace()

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
        try:
            result = await asyncio.to_thread(run, command, cwd=self.cwd, env=self.env, timeout_s=seconds, stop=stop)
        except asyncio.CancelledError:
            stop.set()                         # the turn was stopped: the command's group is ended by its own thread
            raise
        except OSError as e:
            return {"error": "tool_error", "detail": f"the command could not be started ({type(e).__name__})"}
        return {"status": "done", "output": text(result, seconds)}
