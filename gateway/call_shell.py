"""`run_command` in a voice call: one shell command, run in the sandbox of the call's task.

A typed turn on the Realtime base runs its commands in its driver, which the runner started as the session in the
session's sandbox (runner/realtime_shell.py). A call is carried by the Realtime Harness, which runs beside this
gateway and outside every sandbox, and runs a call's tools on the MCP servers the gateway hands it. So the harness never
runs a command: the gateway serves `run_command` as one more MCP server of the call's (app.py, POST /v1/mcp/call-shell),
with a credential that names the setup and the call and opens nothing once the call has ended, and hands each command
to the runner (POST /exec), which runs it as the session, in the task's workspace, as it starts a turn, with no network
(runner/no_network.py: no socket but a local one, so no connection out, none to this box's own services, no DNS) and no
credential in its environment (the setup's secret variables are never sent; the runner drops every credential-shaped
name). An instance that cannot keep a command off the network does not offer the tool, and the call says why.

The tool is offered when the instance runs tasks in a sandbox and the setup does not disable it; with no sandbox, the
call's thread says why (`note`), as a typed reply does. Its words, and its limits but the time, are the typed turn's
(runner/realtime_shell.py; gateway/tests/test_call_shell.py holds the two to the same text). Its time is shorter:
the harness waits for a call's tool at most its tool timeout, which a call that offers the tool is given as
TOOL_TIMEOUT_S, so a command ends, and says so, before the harness stops waiting for it.
"""
from __future__ import annotations

import collections
import json
import time

TOOL = "run_command"
DEFAULT_TIMEOUT_S = 20
MAX_TIMEOUT_S = 25
TOOL_TIMEOUT_S = MAX_TIMEOUT_S + 5      # the harness's tool timeout on a call that offers the tool
COMMAND_CHARS = 8000
PER_MINUTE = 30
PER_CALL = 200

DESCRIPTION = ("Run one shell command in this task's workspace, a sandbox, and get back its exit code, its output and "
               "how long it took. The workspace is the current directory, and the files a command writes there are "
               "the task's files. Each command starts a new shell, so a `cd` or a variable does not carry over; join "
               "steps with `&&`. Nothing waits for input, and anything the command leaves running ends with it.")
NO_SANDBOX = "this instance runs tasks without a sandbox, so it runs no commands"
NO_CONFINEMENT = "this instance cannot keep a command off the network, so it runs no commands"
UNREACHABLE = "the task's sandbox could not be asked whether it runs commands"
NOT_LIVE = "The call is not live, so no command runs."
RESTORE_FAILED = "This task's files could not be restored just now, so the command did not run. Try again in a moment."


def parameters(max_timeout: float = MAX_TIMEOUT_S) -> dict:
    top = int(max_timeout)
    return {"type": "object", "additionalProperties": False, "required": ["command"],
            "properties": {"command": {"type": "string", "description": "The command, as you would type it in bash."},
                           "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": top,
                                               "description": f"How long it may run, at most {top} seconds."}}}


def tool() -> dict:
    """The tool as the call's shell server lists it."""
    return {"name": TOOL, "description": DESCRIPTION, "inputSchema": parameters()}


def parse(arguments, ceiling: float = MAX_TIMEOUT_S) -> tuple[str, float] | str:
    """The model's arguments -> (command, seconds), or the reason they are refused (the typed turn's rule)."""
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
        seconds = float(DEFAULT_TIMEOUT_S)
    else:
        try:
            seconds = float(asked)
        except (TypeError, ValueError):
            return "timeout_seconds is a number of seconds"
        if seconds != seconds or seconds < 1:
            return "timeout_seconds is at least 1"
    if ceiling < 1:
        return "the call has no time left to run a command"
    return command, max(1.0, min(seconds, float(ceiling), float(MAX_TIMEOUT_S)))


def disabled(names: list | None) -> bool:
    """Whether the setup disables the tool: by its own name, the one the setup's tool list shows."""
    return TOOL in {str(t).strip() for t in names or []}


def note(reason: str) -> str:
    """The sentence the call's thread opens with when the tool is not offered for a reason; "" for none."""
    return f"_Note: the {TOOL} tool was not offered on this call: {reason[:200]}._" if reason else ""


class Pace:
    """PER_MINUTE commands in any minute and PER_CALL in all, for one call (on the replica that runs them)."""

    def __init__(self, per_minute: int = PER_MINUTE, per_call: int = PER_CALL, clock=time.monotonic):
        self.per_minute, self.per_call, self.clock = per_minute, per_call, clock
        self.recent: collections.deque = collections.deque()
        self.count = 0

    def take(self) -> str:
        now = self.clock()
        while self.recent and now - self.recent[0] >= 60:
            self.recent.popleft()
        if self.count >= self.per_call:
            return f"this call has run its {self.per_call} commands"
        if len(self.recent) >= self.per_minute:
            return f"at most {self.per_minute} commands a minute; wait a moment"
        self.recent.append(now)
        self.count += 1
        return ""
