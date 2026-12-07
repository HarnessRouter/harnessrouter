"""run_command in a voice call, as the gateway serves it (call_shell.py): the same tool a typed turn on the Realtime base
has (runner/realtime_shell.py), in the same words, under the same limits but a shorter time, which the harness's tool
timeout covers; and a call's skills that carry scripts, offered where the call has the tool, with the folder their
files are in (the runner's own rule for it)."""
from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import call_shell as cs  # noqa: E402
import call_skills  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "runner"))
import realtime_shell  # noqa: E402


def test_the_tool_is_the_typed_turns_in_its_name_its_words_and_its_limits():
    assert cs.TOOL == realtime_shell.TOOL == "run_command"
    assert cs.DESCRIPTION == realtime_shell.DESCRIPTION
    assert cs.NO_SANDBOX == realtime_shell.NO_SANDBOX and cs.NO_CONFINEMENT == realtime_shell.NO_CONFINEMENT
    assert cs.COMMAND_CHARS == realtime_shell.COMMAND_CHARS and cs.PER_MINUTE == realtime_shell.PER_MINUTE
    assert cs.parameters(cs.MAX_TIMEOUT_S) == realtime_shell.parameters(cs.MAX_TIMEOUT_S)
    assert cs.tool() == {"name": "run_command", "description": cs.DESCRIPTION, "inputSchema": cs.parameters()}
    # a call's command ends, and says so, before the harness stops waiting for it
    assert cs.DEFAULT_TIMEOUT_S <= cs.MAX_TIMEOUT_S < cs.TOOL_TIMEOUT_S


@pytest.mark.parametrize("args", ["not json", "[1]", {}, {"command": ""}, {"command": "x" * (cs.COMMAND_CHARS + 1)},
                                  {"command": "ls\x00"}, {"command": "ls", "timeout_seconds": "soon"},
                                  {"command": "ls", "timeout_seconds": 0}])
def test_arguments_are_read_by_the_typed_turns_rule(args):
    assert cs.parse(args) == realtime_shell.parse(args, ceiling=cs.MAX_TIMEOUT_S)
    assert isinstance(cs.parse(args), str)


def test_a_calls_command_is_held_to_the_calls_ceiling_and_what_is_left_of_the_call():
    assert cs.parse({"command": "ls"}) == ("ls", float(cs.DEFAULT_TIMEOUT_S))
    assert cs.parse({"command": "ls", "timeout_seconds": 300}) == ("ls", float(cs.MAX_TIMEOUT_S))
    assert cs.parse({"command": "ls", "timeout_seconds": 300}, ceiling=7.5) == ("ls", 7.5)
    assert cs.parse({"command": "ls"}, ceiling=0.5) == "the call has no time left to run a command"


def test_a_setup_disables_it_by_its_own_name_and_the_note_says_why_it_is_not_offered():
    assert cs.disabled(["run_command"]) and cs.disabled([" run_command "]) and not cs.disabled(["mcp__x__run", None])
    assert cs.note(cs.NO_CONFINEMENT) == ("_Note: the run_command tool was not offered on this call: this instance "
                                          "cannot keep a command off the network, so it runs no commands._")
    assert cs.note("") == ""


def test_a_calls_commands_are_paced():
    now = [0.0]
    pace = cs.Pace(per_minute=2, per_call=3, clock=lambda: now[0])
    assert [pace.take(), pace.take(), pace.take()] == ["", "", "at most 2 commands a minute; wait a moment"]
    now[0] = 60
    assert [pace.take(), pace.take()] == ["", "this call has run its 3 commands"]


# ── a call's skills that carry scripts ──────────────────────────────────────────────────────────
DICE = {"name": "dice roller!", "files": [
    {"path": "SKILL.md", "content": "---\ndescription: Rolls dice.\n---\nRun scripts/roll.py."},
    {"path": "scripts/roll.py", "content": "print(4)\n"}, {"path": "logo.png", "content_b64": "AAEC"}]}


def test_with_run_command_a_skill_that_carries_scripts_is_offered_and_its_scripts_are_readable():
    offered, left = call_skills.read([DICE], scripts=True)
    assert left == [] and [s.name for s in offered] == ["dice roller!"]
    s = offered[0]
    assert s.scripted is True and [p for p, _ in s.resources] == ["scripts/roll.py"] and s.unreadable == ("logo.png",)
    # the folder the runner writes it to (server.py _skill_dir_name), the one a typed turn's is in
    assert s.folder == ".harness/skills/dice-roller"
    text, failed = call_skills.run(offered, "load_skill", {"name": "dice roller!"}, shell=True)
    assert not failed and "This skill's files are in the folder `.harness/skills/dice-roller` of the workspace" in text
    assert "`run_command`" in text and "- scripts/roll.py" in text
    assert call_skills.run(offered, "read_skill_resource", {"name": "dice roller!", "path": "scripts/roll.py"}) == (
        "print(4)\n", False)
    # without run_command the same skill is left out, in the typed turn's words
    assert call_skills.read([DICE]) == ([], [{"name": "dice roller!", "reason": call_skills.HAS_SCRIPTS}])
    # and a call without the tool says nothing of a folder
    plain, _ = call_skills.read([{"name": "codeword", "content": "Say MARIGOLD."}])
    assert "folder" not in call_skills.run(plain, "load_skill", {"name": "codeword"})[0]


def test_the_folder_is_the_runners_own_rule_for_a_skills_name():
    import server as rs
    for name in ("dice roller!", "a/b", "../up", "kebab-case_ok", "", "  "):
        assert call_skills.folder_of(name) == ".harness/skills/" + rs._skill_dir_name(name), name
    assert call_skills.folder_line(".harness/skills/x") == __import__("realtime_skills").folder_line(".harness/skills/x")


# ── the setup's environment ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("entry", ["", "python3 render.py --episode <id>"])
def test_a_calls_instructions_say_the_environment_in_a_typed_turns_words(entry):
    """A typed turn's instructions on the base carry the section every base's instruction file does
    (runner/environments.py doc_section); a call's say it in the same words, from the gateway."""
    import environments
    applied = {"id": "henv_x", "slug": "content-studio", "path": "/env/content-studio", "version": 2, "entry": entry}
    assert cs.environment_section(applied) == "\n".join(environments.doc_section(applied)).strip()
    assert ("How the project is run" in cs.environment_section(applied)) is bool(entry)
    assert cs.environment_section(None) == "" == "\n".join(environments.doc_section(None))


def test_a_command_refused_for_its_environment_says_why_by_the_code_a_typed_turn_is_refused_with():
    assert cs.environment_refusal("environment_not_ready") == f"The command was not run: {cs.ENV_NOT_READY}."
    assert cs.environment_refusal("environment_not_found") == f"The command was not run: {cs.ENV_GONE}."
    assert cs.environment_refusal("") == cs.environment_refusal("environment_unavailable") == \
        f"The command was not run: {cs.ENV_UNREAD}."
