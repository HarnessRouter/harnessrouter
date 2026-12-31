"""The step budget a claude turn is built with.

The runner's max_turns is the harness's step budget, the protocol's max_step: the tool-call rounds a
turn may make (UHP Tasks §1.1). Claude Code's --max-turns counts its own turns, and a turn is one
model response, the final text-only one included: "count each turn with tool calls, plus one for the
final text-only response. Without that extra turn, the run ends with a ResultMessage of subtype
error_max_turns and no final response" (Agent SDK docs, "How the agent loop works"). Handed the budget
as it is, a turn that used every round it was allowed was stopped before it could answer, and
reported incomplete, where a base the runner counts for (#471) answers after the same rounds.
"""
import pathlib
import json
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402


def _max_turns(cmd: list[str]) -> str:
    return cmd[cmd.index("--max-turns") + 1]


def test_the_budget_leaves_claude_a_turn_for_its_answer(tmp_path):
    env = {"HOME": str(tmp_path / "home")}
    for budget in (1, 3, 400):
        cmd = rs._build_claude("anthropic", rs.Auth(), "claude-sonnet-4.6", "go", budget, str(tmp_path), env)
        assert _max_turns(cmd) == str(budget + 1), (budget, cmd)


def test_no_budget_stays_no_budget(tmp_path):
    # 0 is what the runner's other bases read as unbounded, and it is passed on as it always was;
    # adding one would make it a budget of one turn.
    env = {"HOME": str(tmp_path / "home")}
    cmd = rs._build_claude("anthropic", rs.Auth(), "claude-sonnet-4.6", "go", 0, str(tmp_path), env)
    assert _max_turns(cmd) == "0"


def test_requested_json_schema_reaches_the_pinned_claude_cli(tmp_path):
    env = {"HOME": str(tmp_path / "home")}
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    cmd = rs._build_claude("anthropic", rs.Auth(), "claude-sonnet-4.6", "go", 1,
                           str(tmp_path), env, output_schema=schema)
    assert cmd[cmd.index("--json-schema") + 1] == json.dumps(schema, separators=(",", ":"))


def test_requested_json_schema_stays_on_a_resumed_claude_session(tmp_path):
    env = {"HOME": str(tmp_path / "home")}
    session = "session-1"
    transcript = tmp_path / "home" / ".claude" / "projects" / "work" / f"{session}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}\n")
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    cmd = rs._build_claude("anthropic", rs.Auth(), "claude-sonnet-4.6", "continue", 1,
                           str(tmp_path), env, resume_session_id=session, output_schema=schema)
    assert cmd[cmd.index("--resume") + 1] == session
    assert cmd[cmd.index("--json-schema") + 1] == json.dumps(schema, separators=(",", ":"))
