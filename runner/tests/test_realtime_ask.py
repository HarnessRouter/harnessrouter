"""`ask_user` on the realtime base's typed turns (UHP Tasks §3.2): the tool built into the driver.

A CLI base is given `ask_user` as a stdio MCP server (ask_user_mcp.py), which the realtime base cannot start, so its
driver offers the tool itself, beside run_command (realtime_driver.AskTool). What these pin, on the executor alone:

  it is offered only on the job's word, and not when the setup disables it by either of its names
  it is ask_user_mcp's tool: the same name, description and arguments, and the same validation
  a call that can be asked ends the turn once, with the question as the validation makes it, and is answered
      `input_required`; one that cannot goes back to the model as the tool's error and ends nothing
  one question per turn: a second call in the round that asked is refused
  an MCP server's own ask_user keeps the name and is theirs: this one is not offered, and the turn says why
  every other tool is the wrapped executor's
  the trace's name for the call is the one the runner ends a turn at

The whole turn, on a scripted provider, is in test_realtime_driver.py (it needs the Realtime Harness's venv).
"""
import asyncio
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import ask_user_mcp  # noqa: E402
import realtime_driver as drv  # noqa: E402
import server as rs  # noqa: E402

QUESTION = {"kind": "choice", "prompt": "Which colour?",
            "options": [{"id": "red", "label": "Red"}, {"id": "blue", "label": "Blue"}]}


class Inner:
    """The executor the ask tool wraps: its tools, and the calls it was handed."""

    def __init__(self, names=("weather",)):
        self.tools = {n: object() for n in names}
        self.calls: list[tuple] = []

    def functions(self):
        return [{"type": "function", "name": n, "parameters": {"type": "object"}} for n in self.tools]

    async def call(self, name, arguments, call_id=None):
        self.calls.append((name, arguments))
        self.call_ids = getattr(self, "call_ids", []) + [call_id]
        return {"status": "done", "output": f"ran {name}"}


def tool(offered=True, disabled=(), inner=None):
    asked: list[dict] = []
    t = drv.AskTool(inner or Inner(), offered=offered, ask=asked.append, disabled=disabled)
    t.settle()
    return t, asked


def call(t, name, arguments):
    return asyncio.run(t.call(name, arguments))


def test_it_is_offered_on_the_jobs_word_as_ask_user_mcps_own_tool():
    t, _ = tool()
    own = [f for f in t.functions() if f["name"] == "ask_user"]
    assert own == [{"type": "function", "name": ask_user_mcp.TOOL_NAME, "description": ask_user_mcp.DESCRIPTION,
                    "parameters": ask_user_mcp.INPUT_SCHEMA}]
    assert [f["name"] for f in t.functions()] == ["weather", "ask_user"] and t.owns("ask_user")
    for off in (tool(offered=False), tool(disabled=["ask_user"]), tool(disabled=[drv.ASK_SHOWN])):
        assert [f["name"] for f in off[0].functions()] == ["weather"] and not off[0].owns("ask_user")
        assert off[0].unavailable == []            # not offered by the setup's own choice: nothing to say


def test_a_question_that_can_be_asked_ends_the_turn_once_with_the_question():
    t, asked = tool()
    assert call(t, "ask_user", json.dumps(QUESTION)) == {"status": "input_required"}
    assert asked == [ask_user_mcp.validate_request(QUESTION)[0]] and t.question == asked[0]
    # a second question in the round that asked: refused, and the turn still ends on the first
    again = call(t, "ask_user", {"kind": "free_text", "prompt": "And your name?"})
    assert again["error"] == "refused" and "one question" in again["detail"]
    assert len(asked) == 1


def test_a_question_that_cannot_be_asked_goes_back_to_the_model_and_ends_nothing():
    t, asked = tool()
    for bad in ({"kind": "choice", "prompt": "x", "options": [{"id": "a", "label": "A"}]},
                {"kind": "poll", "prompt": "x"}, "{not json", ["kind", "secret"]):
        got = call(t, "ask_user", bad)
        assert got["error"] == "refused" and got["detail"].startswith("ask_user: ")
    assert asked == [] and t.question is None
    # and then a good one is asked
    assert call(t, "ask_user", {"kind": "secret", "prompt": "The deploy token?"}) == {"status": "input_required"}
    assert asked == [{"kind": "secret", "prompt": "The deploy token?"}]


def test_a_servers_own_ask_user_is_theirs_and_this_one_is_not_offered():
    inner = Inner(names=("ask_user", "weather"))
    t, asked = tool(inner=inner)
    assert not t.owns("ask_user") and [f["name"] for f in t.functions()] == ["ask_user", "weather"]
    assert t.unavailable == [{"name": "ask_user", "reason": "an MCP server has a tool named ask_user"}]
    assert call(t, "ask_user", QUESTION) == {"status": "done", "output": "ran ask_user"}
    assert asked == [] and inner.calls == [("ask_user", QUESTION)]


def test_every_other_tool_is_the_wrapped_executors():
    inner = Inner()
    t, asked = tool(inner=inner)
    assert call(t, "weather", "{}") == {"status": "done", "output": "ran weather"}
    assert inner.calls == [("weather", "{}")] and asked == []
    assert t.tools is inner.tools                  # what the driver reads through the wrappers (server_of)


def test_the_traces_name_for_the_call_is_the_one_the_runner_ends_a_turn_at():
    assert drv.ASK_SHOWN == "mcp__harnessrouter__ask_user" and rs._is_ask_tool(drv.ASK_SHOWN)
    assert "realtime" in rs._ASKING_BASES


def test_a_tool_call_reaches_the_tool_with_the_providers_call_id_through_every_wrapper():
    # The harness passes each call's provider id on (Realtime Harness 0.2.8 and later), and the tool gets it with the
    # call. Every executor the driver wraps around the setup's tools takes it and hands it on; one that did not failed
    # every tool call of a typed turn with a TypeError.
    inner = Inner()
    t, _ = tool(inner=inner)
    stoppable = drv.Stoppable(t, asyncio.Event())
    out = asyncio.run(stoppable.call("weather", {"city": "Paris"}, "call_7"))
    assert out == {"status": "done", "output": "ran weather"} and inner.call_ids == ["call_7"]
    asyncio.run(stoppable.call("weather", {"city": "Paris"}))          # a provider that gave no id
    assert inner.call_ids == ["call_7", None]
