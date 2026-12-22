"""Skills and `run_command` on the vimax base: the Realtime base's two modules, in ViMax's registry.

ViMax reads no skills and its own shell tool (`run_shell`) is withheld on every turn: it runs a
command with the network, with the turn's whole environment, and as often as the model asks. What a
harness's skills and environment need is already built and reviewed for the Realtime base, whose
model has no file tool and no shell either:

  realtime_skills.py   the names and descriptions ride in the instructions; `load_skill` returns one
                       skill's instructions and `read_skill_resource` one of its reference files
  realtime_shell.py    `run_command`: one command, in the task's sandbox, as the session, off the
                       network, with no credential in its environment, bounded in time, in output
                       and in number

Nothing of either is written again here. This module wraps them as that base's driver does
(SkillTools inside ShellTools) and registers what they offer as tools of ViMax's registry, with the
JSON schema each already gives.

WHEN A TOOL IS NOT OFFERED, as on the Realtime base, and said on the turn in the same events:
  - `run_command` only on the runner's word (the job's `shell`) that this turn runs in a sandbox
    whose commands can be kept off the network; never on the host. Not when the harness disables it.
  - a skill that carries scripts only where the turn has `run_command`; a skill whose SKILL.md is
    missing or empty, never.
  - a name an MCP server's tool or one of ViMax's own already has stays that tool's.

AN ENVIRONMENT is files and packages for a shell, and this base's shell is `run_command`: the runner
puts the layer's variables in the driver's environment (environments.apply_env), which a command
inherits, scrubbed like the rest.

WHAT A COMMAND CANNOT REACH. The driver holds what a command must not: the model relay's placeholder
and the media server's route. A command's environment is the driver's less every name of a
credential's shape (realtime_shell.scrub; VIMAX_LLM_API_KEY is one) and the job (HR_DRIVER_JOB, which
that module never hands on); the driver is made
undumpable before the first command, since a command runs as the same user; and no command has a
socket to send anything with.

Standard library, realtime_skills and realtime_shell only: the driver imports this in ViMax's own
environment, and the runner's tests in theirs.
"""
from __future__ import annotations

import os
import pathlib
import sys

import realtime_shell
import realtime_skills

LOAD, READ, RUN = realtime_skills.LOAD, realtime_skills.READ, realtime_shell.TOOL


class _Taken:
    """What SkillTools and ShellTools wrap on this base: no tool of its own, and the names ViMax's
    registry already holds, which keep their tools."""

    def __init__(self, names):
        self.tools = {str(n): None for n in names}

    def functions(self) -> list[dict]:
        return []

    async def call(self, name: str, arguments, call_id: str | None = None) -> dict:
        return {"error": "refused", "detail": f"no tool named {name}"}


def undumpable() -> None:
    """This process, not dumpable (Linux), as the Realtime driver does before it offers a command: a
    command runs as the same user, and a dumpable process of that user can be read through
    /proc/<pid>/mem and /proc/<pid>/environ. Best effort elsewhere."""
    if not sys.platform.startswith("linux"):
        return
    try:
        import ctypes
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)          # PR_SET_DUMPABLE, 0
    except (OSError, AttributeError):
        pass


def _handler(executor, name: str, result_type):
    async def run(arguments, runtime=None):
        del runtime
        got = await executor.call(name, arguments if isinstance(arguments, dict) else {})
        if not isinstance(got, dict) or "error" in got:
            got = got if isinstance(got, dict) else {}
            return result_type(name, False, str(got.get("detail") or got.get("error") or "the tool gave no answer"),
                               {"error_type": str(got.get("error") or "tool_error")})
        return result_type(name, True, str(got.get("output") if got.get("output") is not None else ""))
    return run


def connect(registry, job: dict, cwd, spec_type, result_type, *, env: dict | None = None, left=None,
            guard=undumpable) -> dict:
    """Register the turn's skill tools and `run_command` in ViMax's registry.

    -> {"instructions": the harness's instructions with the list of skills after them,
        "skills": the names offered, "skills_unavailable": [{"name", "reason"}],
        "tools_unavailable": [{"name", "reason"}], "shell": whether run_command is offered}

    Called before the harness's disabled tools are taken out of the registry, like every tool this
    base adds; the two modules also read the disabled list themselves, since a disabled `load_skill`
    or `run_command` changes which skills are offered. `left()` answers the seconds the turn still
    has, or None."""
    cwd = pathlib.Path(cwd)
    disabled = [str(t) for t in job.get("tools_disabled") or []]
    shell = job.get("shell") if isinstance(job.get("shell"), dict) else None
    shell_on = bool(shell and shell.get("on"))
    can_run = shell_on and RUN not in disabled
    skills, left_out = realtime_skills.read(cwd, job.get("skills"), scripts=can_run)
    inner = _Taken(registry._specs)
    skill_tools = realtime_skills.SkillTools(inner, skills, disabled, shell=can_run)
    skill_tools.settle()
    command = realtime_shell.ShellTools(
        skill_tools, cwd=str(cwd), env=dict(os.environ if env is None else env), offered=shell_on,
        why=(str(shell.get("why") or "") or realtime_shell.NO_SANDBOX) if shell else "", disabled=disabled, left=left,
        withhold=[str(n) for n in (shell or {}).get("withhold") or []])
    command.settle()
    if can_run and not command.offered:
        skill_tools.without_shell()            # an MCP server's tool has the name: the scripted skills go too
    for fn in skill_tools.own_functions():
        registry.register(spec_type(fn["name"], fn["description"], _handler(command, fn["name"], result_type),
                                    json_schema=fn["parameters"]))
    if command.offered:
        guard()
        fn = realtime_shell.function(max(1, int(command.ceiling())))
        registry.register(spec_type(RUN, fn["description"], _handler(command, RUN, result_type),
                                    json_schema=fn["parameters"]))
    offered = skill_tools.skills
    return {"instructions": realtime_skills.with_catalog(str(job.get("agent_doc") or ""), offered),
            "skills": [s.name for s in offered],
            "skills_unavailable": [*left_out, *skill_tools.not_offered],
            "tools_unavailable": list(command.unavailable),
            "shell": bool(command.offered)}
