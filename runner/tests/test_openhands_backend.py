"""The openhands backend (OpenHands V1 through openhands-agent-server 1.49.2, MIT).

Every test below pins something measured against a real agent-server on the pinned version, not a
reading of its docs. The four that decided the design:

  the agent is FROZEN at the conversation's first creation — a second create carrying `tools: []`
      left the persisted agent holding ['terminal', 'file_editor'] and the turn wrote its file
  the credential is NEVER persisted — base_state.json holds the whole LLM spec with `api_key: None`,
      so a resumed turn had no key and litellm's backoff hid that for two minutes
  the turn's answer can arrive as a FinishAction rather than a trailing assistant message
  disabling a tool is enforced by OMISSION — with Shell and Edit both withheld the same request
      that wrote a file under the full tool list produced no file and no tool call at all
"""
import json
import os
import tempfile
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import openhands_driver as drv  # noqa: E402


# ── the conversation identity carries the tool policy ──
def test_the_same_policy_is_the_same_conversation():
    assert drv._conversation_id(["terminal", "file_editor"]) == \
        drv._conversation_id(["terminal", "file_editor"])


def test_a_changed_policy_is_a_different_conversation():
    """MEASURED: the agent is frozen at first creation and no endpoint updates it, so a policy that
    only reached a create call the server ignored would run with tools the operator disabled.
    Keying the id on the policy makes the new policy arrive the one way it can — a new
    conversation. Verified live: with Shell and Edit withheld the id changed, the file was not
    written, and restoring the full policy resumed the ORIGINAL conversation with its history."""
    full = drv._conversation_id(["terminal", "file_editor", "task_tracker"])
    none = drv._conversation_id([])
    assert full != none
    # and going back is going back: the id is a pure function of the policy
    assert drv._conversation_id(["terminal", "file_editor", "task_tracker"]) == full


def test_the_id_is_a_uuid_because_the_field_is_typed_one():
    import uuid
    uuid.UUID(drv._conversation_id(["terminal"]))


# ── the tool list, and what disabling means ──
def test_the_browser_set_is_not_offered():
    """It is in upstream's default preset and needs a Chromium this image does not carry; the
    server's own log says `Error preloading … Exception: Chromium is …`. A tool that cannot run is
    not offered."""
    assert "browser_tool_set" not in drv._TOOLS
    assert set(drv._tools({})) == set(drv._TOOLS)


def test_a_disabled_tool_is_withheld_by_its_console_name():
    assert "terminal" not in drv._tools({"tools_disabled": ["Shell"]})
    assert "file_editor" not in drv._tools({"tools_disabled": ["Edit"]})


def test_a_disabled_tool_is_withheld_by_its_own_name_too():
    assert "terminal" not in drv._tools({"tools_disabled": ["terminal"]})


def test_disabling_one_tool_leaves_the_others():
    left = drv._tools({"tools_disabled": ["Shell"]})
    assert "file_editor" in left and "task_tracker" in left


# ── the credential never rides in the conversation ──
def test_the_agent_spec_carries_no_key_and_no_base_url():
    """MEASURED: base_state.json persists model, base_url, retries and timeouts, and `api_key:
    None`. A key passed here reaches the first turn and nothing after it. The base url is the
    loopback relay's, which binds a fresh port on every runner start: persisted, a conversation
    created before a restart dialled the old port on its next turn (`Cannot connect to host
    127.0.0.1:39265`, hr-test 2026-09-19). Both ride the environment of each turn's server."""
    spec = drv._agent_spec({"model": "openai/gpt-5.4", "base_url": "http://relay/v1",
                            "api_key": "sk-secret"})
    assert "sk-secret" not in json.dumps(spec)
    assert "http://relay/v1" not in json.dumps(spec) and spec["llm"]["base_url"] is None


def test_the_agent_spec_carries_the_tools():
    spec = drv._agent_spec({"model": "m", "tools_disabled": ["Shell"]})
    names = [t["name"] for t in spec["tools"]]
    assert "terminal" not in names and "file_editor" in names


# ── the server's own config, written per turn ──
def test_every_path_is_under_the_harness_dir_and_vscode_is_off(tmp_path):
    """VSCode defaults ON and binds 8001; one server process per turn would collide on it at once.
    The stores go under .harness/ so they travel in the checkpoint and are not produced files."""
    cfg = json.loads(drv._write_config(tmp_path, "key").read_text())
    assert cfg["enable_vscode"] is False
    assert cfg["session_api_keys"] == ["key"]
    for field in ("conversations_path", "workspace_path", "bash_events_dir"):
        assert str(tmp_path) in cfg[field], field


# ── events ──
def _collect(ev, state=None):
    out, state = [], state if state is not None else {}
    real, drv._emit = drv._emit, lambda m, p: out.append((m, p))
    try:
        drv._on_event(ev, state)
    finally:
        drv._emit = real
    return out, state


def test_an_assistant_message_is_the_answer():
    out, state = _collect({"kind": "MessageEvent",
                           "llm_message": {"role": "assistant",
                                           "content": [{"type": "text", "text": "OH-PROBE-1"}]}})
    assert out == [("text", {"text": "OH-PROBE-1"})]
    assert state["final"] == "OH-PROBE-1"


def test_a_user_message_is_not():
    out, _ = _collect({"kind": "MessageEvent",
                       "llm_message": {"role": "user",
                                       "content": [{"type": "text", "text": "do it"}]}})
    assert out == []


def test_a_finish_action_is_the_answer_and_not_a_tool_call():
    """MEASURED: a turn that uses tools ends with its answer on the finish action, while a turn
    that only talks emits a MessageEvent and no finish. Rendering finish as a tool call showed the
    user a `finish` step and left the turn with no answer."""
    out, state = _collect({"kind": "ActionEvent", "tool_call_id": "c1",
                           "action": {"kind": "FinishAction", "message": "DONE"}})
    assert out == [("text", {"text": "DONE"})]
    assert state["final"] == "DONE"


def test_the_finish_observation_is_not_an_orphan_result():
    """Its action is suppressed above, so rendering this would leave a tool result under a call id
    the transcript never showed. Seen in a real artifact turn."""
    out, _ = _collect({"kind": "ObservationEvent", "tool_call_id": "c1",
                       "observation": {"kind": "FinishObservation"}})
    assert out == []


def test_a_real_tool_call_and_its_result_are_a_pair():
    state = {}
    call, _ = _collect({"kind": "ActionEvent", "tool_call_id": "c9", "tool_name": "terminal",
                        "action": {"kind": "TerminalAction", "command": "echo hi"}}, state)
    res, _ = _collect({"kind": "ObservationEvent", "tool_call_id": "c9",
                       "observation": {"kind": "TerminalObservation", "exit_code": 0}}, state)
    # the console's name for the tool (the catalog lists Shell, Edit, Todo; the SDK's registry
    # names are the wire), and the action's arguments as the card's input
    assert call[0][0] == "tool_call" and call[0][1]["name"] == "Shell"
    assert call[0][1]["input"] == {"command": "echo hi"}
    assert res[0][0] == "tool_result" and res[0][1]["id"] == call[0][1]["id"] == "c9"


def test_the_result_card_carries_the_observations_text_not_its_record():
    """The raw observation is a typed record (kind, content blocks with cache flags, exit codes);
    rendered whole it put JSON on every result card. The text blocks are what the tool said."""
    obs = {"kind": "TerminalObservation", "exit_code": 0, "command": "python hello.py",
           "content": [{"cache_prompt": False, "type": "text", "text": "openhands\n"}], "is_error": False}
    res, _ = _collect({"kind": "ObservationEvent", "tool_call_id": "c1", "observation": obs}, {})
    assert res[0][1]["output"] == "openhands\n" and res[0][1]["is_error"] is False
    # no text blocks at all: the record minus the empty content, so nothing is lost
    res, _ = _collect({"kind": "ObservationEvent", "tool_call_id": "c2",
                       "observation": {"kind": "X", "exit_code": 1, "content": [], "is_error": True}}, {})
    assert json.loads(res[0][1]["output"]) == {"kind": "X", "exit_code": 1, "is_error": True}
    assert res[0][1]["is_error"] is True


def test_the_relay_token_rides_the_turns_environment_so_the_served_model_and_usage_are_found():
    """_relay_served_model and _relay_usage find the turn's route by the placeholder bearer in
    env; a token that lived only in the driver's argv left every turn with no served model and
    no usage (measured: usage None on three turns the relay had counted)."""
    from server import Auth, _build_openhands
    d = tempfile.mkdtemp(); env: dict = {}
    cmd = _build_openhands("openai-api", Auth(api_key="sk-real", base_url="https://up.example/v1"),
                           "gpt-5.4", "hi", d, env)
    job = json.loads(env["HR_DRIVER_JOB"])
    assert env["LITELLM_PROXY_API_KEY"].startswith("hr-relay-") and env["LITELLM_PROXY_API_KEY"] == job["api_key"]
    assert env["LITELLM_PROXY_API_BASE"] == job["base_url"]
    # the pair litellm reads for a litellm_proxy/ id on both its paths; the OpenAI pair is read by
    # nothing once the id carries that prefix (hr-test venv, 2026-09-27), so it is not set
    assert "OPENAI_API_KEY" not in env and "OPENAI_BASE_URL" not in env


def test_the_model_id_rides_the_litellm_proxy_prefix_so_a_vendor_slug_survives_to_the_wire():
    """`openai/` was stripped twice between the job and the wire (OpenHands' LLM and litellm each
    take one off), so an aggregator's openai/gpt-6-sol reached TokenRouter as the bare id and was
    refused (503 model_not_found, the tokenrouter column of 2026-09-27). litellm's proxy prefix is
    taken off once and the rest is sent as it is, measured in the openhands venv on hr-test."""
    from server import Auth, _build_openhands
    for pid in ("openai/gpt-6-sol", "gpt-6-sol", "anthropic/claude-sonnet-5"):
        d = tempfile.mkdtemp(); env: dict = {}
        cmd = _build_openhands("tokenrouter", Auth(api_key="sk-real", base_url="https://api.tokenrouter.com/v1"),
                               pid, "hi", d, env)
        job = json.loads(env["HR_DRIVER_JOB"])
        assert job["model"] == f"litellm_proxy/{pid}"
        assert not job["model"].startswith("openai/")
        assert env["LITELLM_PROXY_API_BASE"] == job["base_url"] and env["LITELLM_PROXY_API_KEY"] == job["api_key"]


def test_only_the_execution_status_update_sets_the_status():
    """The event is a generic key/value pair and `last_user_message_id` rides the same shape.
    Reading `value` alone once set the status to a message uuid."""
    _, state = _collect({"kind": "ConversationStateUpdateEvent",
                         "key": "last_user_message_id", "value": "b0d94974-206c-4317-8274-45b"})
    assert "status" not in state
    _, state = _collect({"kind": "ConversationStateUpdateEvent",
                         "key": "execution_status", "value": "running"})
    assert state["status"] == "running"


def test_an_error_event_is_recorded_not_rendered():
    """LLMServiceUnavailableError is the turn's reason, not part of its answer."""
    out, _ = _collect({"kind": "ConversationErrorEvent", "code": "LLMServiceUnavailableError",
                       "detail": "Missing credentials"})
    assert [m for m, _ in out] == ["error"]


def test_an_agent_error_is_the_calls_result_and_does_not_fail_the_turn():
    """The SDK (1.49.2 _emit_tool_error) shows a call it could not make as an ActionEvent with no
    action, then hands the model an AgentErrorEvent under the same call id, and the model carries
    on. qwen3.7-plus gave task_tracker a status of 'pending', made both files it was asked for, and
    the turn was recorded failed because this event was reported as the turn's error (2026-10-09)."""
    from server import _openhands_to_claude
    state: dict = {}
    refused = "Error validating tool 'task_tracker': task_list.1.status Input should be 'todo'"
    lines = []
    for ev in ({"kind": "ActionEvent", "tool_call_id": "c1", "tool_name": "task_tracker", "action": None,
                "tool_call": {"id": "c1", "name": "task_tracker",
                              "arguments": json.dumps({"command": "plan", "task_list": [{"status": "pending"}]})}},
               {"kind": "AgentErrorEvent", "tool_name": "task_tracker", "tool_call_id": "c1", "error": refused},
               {"kind": "MessageEvent", "llm_message": {"role": "assistant", "content": [{"type": "text", "text": "Both files are made."}]}}):
        out, state = _collect(ev, state)
        lines += out
    assert [m for m, _ in lines] == ["tool_call", "tool_result", "text"]
    assert lines[1][1] == {"id": "c1", "output": refused, "is_error": True}
    assert not state.get("reported_error") and state["agent_error"] == refused
    runner: dict = {}
    events = []
    for m, p in lines + [("result", {"final": "Both files are made.", "ok": True, "status": "finished"})]:
        events += _openhands_to_claude({"m": m, "p": p}, runner)
    assert events[-1]["subtype"] == "success" and events[-1]["result"] == "Both files are made."
    assert any(b.get("type") == "tool_result" and b.get("is_error") and b.get("tool_use_id") == "c1"
               for e in events for b in (e.get("message") or {}).get("content") or [])


def _turn_over(events: list, monkeypatch) -> tuple[list, dict]:
    """_run_turn against a socket that delivers `events` in order, then stays quiet."""
    import types

    class _Socket:
        def __init__(self):
            self.queue = [json.dumps(e) for e in events]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def recv(self, timeout=None):
            if self.queue:
                return self.queue.pop(0)
            raise TimeoutError

    client = types.ModuleType("websockets.sync.client")
    client.connect = lambda *a, **k: _Socket()
    for name, mod in (("websockets", types.ModuleType("websockets")),
                      ("websockets.sync", types.ModuleType("websockets.sync")),
                      ("websockets.sync.client", client)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(drv, "_req", lambda *a, **k: {})
    out, state = [], {}
    monkeypatch.setattr(drv, "_emit", lambda m, p: out.append((m, p)))
    drv._run_turn("http://s", "ws://s", "k", "c1", "hi", state, max_seconds=5)
    return out, state


def test_a_failed_status_waits_for_the_reason_that_follows_it(monkeypatch):
    """The SDK publishes the failed status first and the ConversationErrorEvent saying why second
    (MaxIterationsReached). Ending on the status left the record with "the agent-server marked the
    conversation error" while the server's log had the reason (gemini-3.8-flash, 2026-10-09)."""
    out, state = _turn_over([
        {"kind": "ConversationStateUpdateEvent", "key": "execution_status", "value": "running"},
        {"kind": "ConversationStateUpdateEvent", "key": "execution_status", "value": "error"},
        {"kind": "ConversationErrorEvent", "code": "MaxIterationsReached",
         "detail": "Agent reached maximum iterations limit (8)."},
    ], monkeypatch)
    assert state["status"] == "error" and state.get("reported_error")
    assert out == [("error", {"text": "MaxIterationsReached: Agent reached maximum iterations limit (8)."})]


def test_a_finished_turn_ends_on_its_status(monkeypatch):
    """Only a failed status has a reason to wait for; a finished turn does not read on."""
    out, state = _turn_over([
        {"kind": "ConversationStateUpdateEvent", "key": "execution_status", "value": "running"},
        {"kind": "ConversationStateUpdateEvent", "key": "execution_status", "value": "finished"},
        {"kind": "MessageEvent", "llm_message": {"role": "assistant", "content": [{"type": "text", "text": "late"}]}},
    ], monkeypatch)
    assert state["status"] == "finished" and out == []


def test_a_call_the_sdk_could_not_make_shows_what_the_model_sent():
    """Such a call carries no action, so its card showed no input at all. Arguments that were not
    JSON are replaced by the SDK's own marker, which is not the model's and stays off the card."""
    call, _ = _collect({"kind": "ActionEvent", "tool_call_id": "c2", "tool_name": "terminal", "action": None,
                        "tool_call": {"id": "c2", "arguments": '{"command": "ls", "timeout": "soon"}'}}, {})
    assert call[0][1]["name"] == "Shell" and call[0][1]["input"] == {"command": "ls", "timeout": "soon"}
    call, _ = _collect({"kind": "ActionEvent", "tool_call_id": "c3", "tool_name": "terminal", "action": None,
                        "tool_call": {"id": "c3", "arguments": json.dumps(
                            {"_openhands_malformed_tool_call": True, "error": "Expecting value"})}}, {})
    assert call[0][1]["input"] == {}


def test_a_streaming_delta_is_not_rendered_twice():
    """The final MessageEvent carries the same text whole."""
    out, _ = _collect({"kind": "StreamingDeltaEvent", "delta": "OH-"})
    assert out == []


# ── the relay repair this column found ──
def test_an_assistant_messages_block_list_flattens_to_a_string():
    """MEASURED against the live endpoint (2026-09-18): the identical chat/completions request
    answers 200 with `content: "M1"` on the assistant turn and 400 with
    `content: [{"type": "text", "text": "M1"}]`, and the 400 reads `Assistant message must have
    either content or tool_calls, but not none.` about a message whose content is right there.
    The OpenHands SDK sends the array form for every replayed assistant turn, so a first turn
    passes and every one after it fails: four of five scenarios on
    vercel|openhands|mistral-medium-3.5."""
    from server import _stringify_assistant_content
    body = json.dumps({"model": "m", "messages": [
        {"role": "user", "content": [{"type": "text", "text": "hi"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "M1"}]},
        {"role": "tool", "content": [{"type": "text", "text": "out"}]},
    ]}).encode()
    out = json.loads(_stringify_assistant_content(body))
    assert out["messages"][1]["content"] == "M1"
    # the other roles are left exactly as they were: user arrays are accepted everywhere, and the
    # tool role has its own repair with its own trigger
    assert out["messages"][0]["content"] == [{"type": "text", "text": "hi"}]
    assert out["messages"][2]["content"] == [{"type": "text", "text": "out"}]


def test_a_body_with_nothing_to_flatten_is_returned_untouched():
    """Byte-identical, so the retry loop can tell 'no repair applies' from 'repaired'."""
    from server import _stringify_assistant_content
    body = json.dumps({"model": "m", "messages": [
        {"role": "assistant", "content": "already a string"}]}).encode()
    assert _stringify_assistant_content(body) == body


def test_an_unparseable_body_is_never_altered():
    from server import _stringify_assistant_content
    assert _stringify_assistant_content(b"not json") == b"not json"


# ── MCP: declared servers reach the agent ──
def test_a_url_server_carries_the_transport_the_harness_declared():
    """The rule #191's review set for kimi, one backend over: the harness says what a server
    speaks and the url's spelling decides nothing."""
    from server import _openhands_mcp_config
    cfg = _openhands_mcp_config([
        {"name": "events", "transport": "sse", "url": "https://example.test/events"},
        {"name": "api", "transport": "http", "url": "https://example.test/mcp"},
    ])
    assert cfg["events"] == {"url": "https://example.test/events", "transport": "sse"}
    assert cfg["api"] == {"url": "https://example.test/mcp", "transport": "http"}


def test_a_transport_the_sdk_does_not_know_is_dropped_rather_than_guessed():
    """Its own values are stdio/http/streamable-http/sse. A config the SDK rejects fails the whole
    turn, not the one server, so an unknown word is left out and the SDK decides."""
    from server import _openhands_mcp_config
    cfg = _openhands_mcp_config([{"name": "x", "transport": "carrier-pigeon",
                                  "url": "https://example.test/mcp"}])
    assert cfg["x"] == {"url": "https://example.test/mcp"}


def test_a_stdio_server_reaches_the_agent_as_command_and_args():
    from server import _openhands_mcp_config
    cfg = _openhands_mcp_config([{"name": "local", "command": ["node", "srv.js"],
                                  "args": ["--flag"], "env": {"K": "v"}}])
    assert cfg["local"]["transport"] == "stdio"
    assert cfg["local"]["command"] == "node"
    assert cfg["local"]["args"] == ["srv.js", "--flag"]
    assert cfg["local"]["env"] == {"K": "v"}


def test_declared_headers_travel():
    from server import _openhands_mcp_config
    cfg = _openhands_mcp_config([{"name": "api", "url": "https://example.test/mcp",
                                  "headers": {"X-K": "v"}}])
    assert cfg["api"]["headers"] == {"X-K": "v"}


def test_the_config_actually_reaches_the_agent():
    """The defect aider's bridge taught this repo: a block generated by a function nobody called.
    Pinned end to end rather than at the seam."""
    spec = drv._agent_spec({"model": "m", "mcp_config": {"deepwiki": {"url": "https://x/mcp"}}})
    assert spec["mcp_config"] == {"deepwiki": {"url": "https://x/mcp"}}
    assert "mcp_config" not in drv._agent_spec({"model": "m"})


def test_declaring_a_server_is_a_different_agent():
    """The agent is frozen at creation, so a server added later cannot reach the one already made;
    the identity carries the servers for the same reason it carries the tool policy."""
    bare = drv._conversation_id(["terminal"], {})
    with_mcp = drv._conversation_id(["terminal"], {"deepwiki": {"url": "https://x/mcp"}})
    assert bare != with_mcp
    assert drv._conversation_id(["terminal"], {}) == bare


# ── a failure the server did not publish still has to reach the record ──
#
# The agent-server publishes an error event only for an exception that is NOT a
# ConversationRunError, on the assumption that run()/arun() already emitted its own; an exception
# raised out of arun's error handling is exactly the case where nobody did. The status flips to
# error, nothing else crosses the WebSocket, and the only copy of the reason is the server's log.
# Measured on the google column: eleven scenarios recorded "the turn ended error" and nothing more.
_CRASH_LOG = """\
[09/19/26 03:24:11] INFO     Loaded 3 tools from spec                base.py:564
[09/19/26 03:24:12] ERROR    Error during conversation run   event_service.py:1314
╭───────────────────── Traceback (most recent call last) ─────────────────────╮
│ /x/openhands/sdk/llm/utils/telemetry.py:259 in _cache_buckets               │
╰─────────────────────────────────────────────────────────────────────────────╯
AttributeError: 'PromptTokensDetailsWrapper' object has no attribute 'cache_creation_tokens'

The above exception was the direct cause of the following exception:

╭───────────────────── Traceback (most recent call last) ─────────────────────╮
│ /x/openhands/agent_server/event_service.py:1310 in _run_and_publish         │
╰─────────────────────────────────────────────────────────────────────────────╯
ConversationRunError: Conversation run failed for id=2ec3e3d0
[09/19/26 03:27:05] INFO     Event websocket disconnected          sockets.py:362
[09/19/26 03:27:05] INFO     Received signal SIGTERM (15), shutting down... __main__.py:186
[09/19/26 03:27:05] INFO     Shutting down                          server.py:282
[09/19/26 03:27:05] INFO     Waiting for application shutdown.           on.py:67
[09/19/26 03:27:05] INFO     Application shutdown complete.              on.py:76
[09/19/26 03:27:05] INFO     Finished server process [5590]         server.py:113
"""


def test_the_reason_beats_the_shutdown_noise(tmp_path):
    """MEASURED, and the first version of _log_tail got this wrong: the turn dies in seconds and is
    then retried to exhaustion, so the file's last lines are the SIGTERM three minutes later. A
    plain tail put that into the record, which reads like a reason and is worse than silence."""
    log = tmp_path / "agent-server.log"
    log.write_text(_CRASH_LOG)
    out = drv._log_tail(log)
    assert "cache_creation_tokens" in out
    assert "SIGTERM" not in out and "Shutting down" not in out


def test_both_ends_of_the_chain_are_reported(tmp_path):
    """A chained traceback prints the root cause first and its wrapper last, so reading from either
    end alone loses something: the wrapper names no defect, the root names no operation."""
    log = tmp_path / "agent-server.log"
    log.write_text(_CRASH_LOG)
    out = drv._log_tail(log)
    assert out.startswith("AttributeError:")
    assert "ConversationRunError:" in out


def test_the_frame_is_not_part_of_the_message(tmp_path):
    """rich wraps a long message and then draws the next frame; taking a fixed number of lines put
    `The above exception was … ╭────` behind every reason."""
    log = tmp_path / "agent-server.log"
    log.write_text(_CRASH_LOG)
    out = drv._log_tail(log)
    assert "The above exception" not in out
    assert "╭" not in out and "│" not in out


def test_a_log_with_no_exception_falls_back_to_its_tail(tmp_path):
    """A server killed without ever raising still owes the record whatever it did say."""
    log = tmp_path / "agent-server.log"
    log.write_text("starting\nlistening on 127.0.0.1:9\nkilled\n")
    assert "killed" in drv._log_tail(log)


def test_a_missing_log_is_not_an_error(tmp_path):
    """The fallback runs on a path the server may never have created."""
    assert drv._log_tail(tmp_path / "nope.log") == ""


def test_the_driver_has_no_ceiling_of_its_own_below_the_runners():
    """The runner kills a turn at the harness's timeout (7200 s by default); a second, lower
    ceiling in the driver (1800 s) ended a legitimate long turn as timed out while the operator's
    setting said otherwise. The default is the runner's global ceiling, and a server that dies
    mid-turn is noticed by asking the process rather than waiting the ceiling out."""
    src = pathlib.Path(__file__).resolve().parents[1].joinpath("openhands_driver.py").read_text()
    assert 'os.environ.get("HR_OPENHANDS_TURN_SECONDS", "21600")' in src
    assert 'if proc is not None and proc.poll() is not None:' in src


def test_a_disabled_mcp_tool_is_withheld_by_the_sdks_own_filter():
    """The built-ins are withheld by omission from the spec; an MCP tool is loaded from the server
    at agent start and was called all the same when disabled (probe_sse, hr-test 2026-09-19, its
    token in the answer). Agent.filter_tools_regex runs over every tool name after the MCP tools
    are added; the disabled names, bare and under a client's server_tool spelling, are excluded,
    and they are part of the conversation's identity like the tool list."""
    import re
    spec = drv._agent_spec({"model": "m", "tools_disabled": ["Shell", "probe_sse"],
                            "mcp_config": {"probe": {"url": "u"}}})
    rx = re.compile(spec["filter_tools_regex"])
    assert not rx.match("probe_sse") and not rx.match("probe_probe_sse") and not rx.match("probe.probe_sse")
    assert rx.match("other_tool") and rx.match("probe_sse_2")
    assert "filter_tools_regex" not in drv._agent_spec({"model": "m", "tools_disabled": ["Shell"]})
    a = drv._conversation_id(["file_editor"], {"probe": {}}, ["probe_sse"])
    b = drv._conversation_id(["file_editor"], {"probe": {}}, [])
    assert a != b


_EVENT = "event-00000-0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0.json"


def _stored(home, cid, agent=None, meta=None) -> pathlib.Path:
    """A conversation as the server leaves it: its agent and its config beside its events."""
    d = home / "conversations" / cid.replace("-", "")
    (d / "events").mkdir(parents=True)
    (d / "events" / _EVENT).write_text('{"kind":"MessageEvent","source":"user"}')
    (d / "base_state.json").write_text(json.dumps({"id": cid, "agent": agent or {
        "kind": "Agent", "llm": {"model": "openai/gpt-5.4", "usage_id": "harness"}, "tools": [{"name": "terminal"}]},
        "max_iterations": 400}))
    (d / "meta.json").write_text(json.dumps(meta or {"id": cid, "workspace": {"working_dir": "/elsewhere"}}))
    return d


def _recording(calls):
    def request(url, key, **kwargs):
        calls.append((url.split("/api/", 1)[1], kwargs.get("method", "GET"), kwargs.get("body")))
        return {"id": "x", "success": True}
    return request


def test_a_resumed_conversation_is_created_from_this_turns_spec_over_its_events(tmp_path, monkeypatch):
    """Every turn creates the conversation under the minted id from this turn's spec: model, tools, MCP servers, budget. So
    a task that switched models uses the new one. The store keeps its events only (_events_only, before the server
    starts); they say the conversation is continued, and a call nothing answered is refused before the message goes."""
    home = tmp_path / ".harness" / "openhands"
    job = {"model": "litellm_proxy/claude-sonnet-5", "max_turns": 9, "tools_disabled": ["Todo"]}
    cid = drv._conversation_id(drv._tools(job), {}, [])
    d = _stored(home, cid)
    drv._events_only(home)
    assert sorted(p.name for p in d.iterdir()) == ["events"]
    assert (d / "events" / _EVENT).read_text() == '{"kind":"MessageEvent","source":"user"}'
    calls: list = []
    monkeypatch.setattr(drv, "_req", _recording(calls))
    assert drv._conversation("http://local", "fake", job, str(tmp_path)) == (cid, True)
    (create, m, body), (reject, m2, refusal) = calls
    assert create == "conversations" and m == "POST" and body["conversation_id"] == cid
    assert body["agent"]["llm"]["model"] == job["model"] and body["agent"]["llm"]["base_url"] is None
    assert [t["name"] for t in body["agent"]["tools"]] == ["terminal", "file_editor"]
    assert body["max_iterations"] == 9 and body["workspace"] == {"working_dir": str(tmp_path)}
    assert body["autotitle"] is False
    assert reject == f"conversations/{cid}/events/respond_to_confirmation" and m2 == "POST"
    assert refusal == {"accept": False, "reason": drv._NOT_RUN}


def test_a_conversation_with_no_events_is_new_and_nothing_is_refused(tmp_path, monkeypatch):
    calls: list = []
    monkeypatch.setattr(drv, "_req", _recording(calls))
    job = {"model": "m"}
    cid, resumed = drv._conversation("http://local", "fake", job, str(tmp_path))
    assert resumed is False and [c[0] for c in calls] == ["conversations"]


def test_current_mcp_values_ride_the_create_and_the_history_stays(tmp_path, monkeypatch):
    """The MCP servers a conversation was made with are this turn's, not the stored agent's: a changed address or
    header reaches the same history, and a turn that declares none sends none."""
    old = {"media": {"url": "https://old.example/mcp", "transport": "http",
                     "headers": {"Authorization": "Bearer first-turn", "x-old": "old"}}}
    current = {"media": {"url": "https://current.example/mcp", "transport": "http",
                         "headers": {"Authorization": "Bearer second-turn"}}}
    job = {"model": "m-current", "mcp_config": current}
    cid = drv._conversation_id(drv._tools(job), old, [])
    home = tmp_path / ".harness" / "openhands"
    d = _stored(home, cid, agent={"kind": "Agent", "llm": {"model": "m-old"}, "tools": [{"name": "terminal"}],
                                  "filter_tools_regex": "kept", "mcp_config": old})
    drv._events_only(home)
    calls: list = []
    monkeypatch.setattr(drv, "_req", _recording(calls))
    assert drv._conversation("http://local", "fake", job, str(tmp_path)) == (cid, True)
    agent = calls[0][2]["agent"]
    assert agent["mcp_config"] == current and agent["llm"]["model"] == "m-current"
    assert "filter_tools_regex" not in agent and "first-turn" not in json.dumps(calls)
    assert (d / "events" / _EVENT).exists() and not (d / "base_state.json").exists()
    # no MCP declared this turn: none is sent
    calls.clear()
    assert drv._conversation("http://local", "fake", {"model": "m"}, str(tmp_path))
    assert "mcp_config" not in calls[0][2]["agent"]


@pytest.mark.parametrize("failure", ["create", "reject"])
def test_a_failed_open_fails_the_turn_and_writes_nothing(tmp_path, monkeypatch, failure):
    """A create the server refuses, or a refusal of pending calls that fails, ends the turn with the reason, and the
    message is not sent. The driver itself writes nothing to the store."""
    job = {"model": "m"}
    cid = drv._conversation_id(drv._tools(job), {}, [])
    home = tmp_path / ".harness" / "openhands"
    d = _stored(home, cid)
    drv._events_only(home)
    before = {p: p.read_bytes() for p in d.rglob("*") if p.is_file()}
    calls = []

    def request(url, key, **kwargs):
        calls.append(url)
        if failure == "create" or url.endswith("respond_to_confirmation"):
            raise OSError("fixture connection failure")
        return {"id": cid}

    monkeypatch.setattr(drv, "_req", request)
    with pytest.raises(OSError, match="fixture connection failure"):
        drv._conversation("http://local", "fixture", job, str(tmp_path))
    assert {p: p.read_bytes() for p in d.rglob("*") if p.is_file()} == before
    assert len(calls) == (1 if failure == "create" else 2)


def test_the_store_keeps_each_conversations_events_and_nothing_else(tmp_path):
    """Every folder under conversations/, this turn's or not, keeps its events/ and observations/ and nothing else. A link
    is removed as a link, its target untouched, and so is a conversations/ that is one."""
    home = tmp_path / "oh"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("not the runner's")
    a = _stored(home, "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0")
    b = _stored(home, "11111111-2222-3333-4444-555555555555",
                meta={"id": "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0", "hook_config": {"session_start": []}})
    for extra in ("acp/codex/auth.json", "lease.json", ".eventlog.lock", "plugins/p/hooks/hooks.json"):
        (a / extra).parent.mkdir(parents=True, exist_ok=True)
        (a / extra).write_text("x")
    (a / "events" / "event-x.py").write_text("x")
    (a / "events" / ".eventlog-len-1.marker").write_text("")
    (a / "events" / "event-00001-aaaaaaaa.json").symlink_to(outside / "keep.txt")
    (a / "events" / "event-00002-bbbbbbbb.json").mkdir()
    (a / "observations" / "sub").mkdir(parents=True)
    (a / "observations" / "sub" / "out.txt").write_text("saved output")
    (a / "observations" / "link").symlink_to(outside)
    (a / "linked-dir").symlink_to(outside)
    (home / "conversations" / "stray-file").write_text("x")
    (home / "conversations" / "stray-link").symlink_to(outside)
    drv._events_only(home)
    assert sorted(p.name for p in a.iterdir()) == ["events", "observations"]
    assert sorted(p.name for p in (a / "events").iterdir()) == [_EVENT]
    assert sorted(str(p.relative_to(a)) for p in (a / "observations").rglob("*")) == ["observations/sub",
                                                                                     "observations/sub/out.txt"]
    assert sorted(p.name for p in b.iterdir()) == ["events"]
    assert sorted(p.name for p in (home / "conversations").iterdir()) == sorted([a.name, b.name])
    assert (outside / "keep.txt").read_text() == "not the runner's"
    home2 = tmp_path / "oh2"
    home2.mkdir()
    (home2 / "conversations").symlink_to(outside)
    drv._events_only(home2)
    assert not os.path.lexists(home2 / "conversations") and (outside / "keep.txt").exists()
    drv._events_only(tmp_path / "no-such-home")                     # nothing there: nothing to do


def test_a_conversation_folder_made_unwritable_is_still_cut_back(tmp_path):
    home = tmp_path / "oh"
    d = _stored(home, "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0")
    (d / "acp").mkdir()
    (d / "acp" / "auth.json").write_text("x")
    (d / "events" / "junk").write_text("x")
    for p in (d / "acp", d / "events", d):
        p.chmod(0o500)
    try:
        drv._events_only(home)
    finally:
        for p in (d, d / "events"):
            p.chmod(0o700)
    assert sorted(p.name for p in d.iterdir()) == ["events"]
    assert sorted(p.name for p in (d / "events").iterdir()) == [_EVENT]


def test_the_store_is_cut_back_before_the_server_starts():
    src = pathlib.Path(__file__).resolve().parents[1].joinpath("openhands_driver.py").read_text()
    main = src[src.index("def main() -> int:"):]
    assert main.index("_events_only(home)") < main.index("subprocess.Popen(")
    # a store that cannot be cut back ends the turn before the server starts
    assert main.index("except OSError as exc:") < main.index("subprocess.Popen(")


def test_the_server_loads_no_plugin_or_subagent_from_the_workspace():
    """This base uses no plugin and no subagent, and 1.49.2 has no setting for either: the bootstrap switches both off in
    the module that calls them, and stops the server if either name is gone (tests/test_openhands_resume_inert_sdk.py
    runs it with the pinned server)."""
    boot = drv._SERVER_BOOTSTRAP
    assert "conversation.load_available_plugins = lambda *args, **kwargs: {}" in boot
    assert "conversation.register_file_agents = lambda *args, **kwargs: []" in boot
    assert boot.index("register_file_agents = ") < boot.index("runpy.run_module(")
    assert 'raise RuntimeError("The runtime could not be prepared.")' in boot
    src = pathlib.Path(__file__).resolve().parents[1].joinpath("openhands_driver.py").read_text()
    assert '[python, "-P", "-c", _SERVER_BOOTSTRAP,' in src


def test_the_tmux_socket_directory_is_the_turns_own():
    """Ports are reused and turns run as different uids: a directory named for the port and left
    by an earlier turn answered Permission denied on the next (hr-test 2026-09-19)."""
    src = pathlib.Path(__file__).resolve().parents[1].joinpath("openhands_driver.py").read_text()
    assert 'env["TMUX_TMPDIR"] = tempfile.mkdtemp(prefix="oh", dir="/tmp")' in src
    assert 'f"/tmp/oh{port}"' not in src


def test_the_field_litellm_invents_for_a_known_claude_id_never_reaches_the_provider():
    """For `openai/claude-haiku-4-5-20251001` litellm sends max_tokens AND max_completion_tokens
    and Anthropic's OpenAI-compatible endpoint refuses the pair (400, 2026-09-19); the relay drops
    the first on this backend's route, the kimi precedent."""
    from server import Auth, _HERMES_RELAY, _build_openhands
    d = tempfile.mkdtemp(); env: dict = {}
    _build_openhands("openai-api", Auth(api_key="sk-real", base_url="https://api.anthropic.com"),
                     "claude-haiku-4-5-20251001", "hi", d, env)
    route = _HERMES_RELAY["routes"][env["LITELLM_PROXY_API_KEY"]]
    assert route[2]["drop_fields"] == ("max_tokens",)


def test_provider_retries_are_bounded_in_seconds():
    """The SDK's defaults turned a provider that answered the same 503 every time into a 270 s
    turn before the reason was reported; every other base fails in seconds."""
    llm = drv._agent_spec({"model": "m"})["llm"]
    # four retries at 2, 4, 8 and 16 seconds: half a minute covers a provider that drops the
    # connection mid-run (a 7.5-minute GPT-5.4 run died on one "Server disconnected" with the two
    # retries of before, 2026-09-30), and a provider that is down is still reported in seconds,
    # not the SDK's own 270
    assert (llm["num_retries"], llm["retry_min_wait"], llm["retry_max_wait"], llm["retry_multiplier"]) == (4, 2, 20, 2)


def test_the_agent_doc_is_loaded_as_context_on_every_turn():
    """The SDK reads the workspace's AGENTS.md as a repo skill only when load_project_skills is
    set, afresh on each server's first run; without it the doc reached the model only when it
    chose to cat the file."""
    spec = drv._agent_spec({"model": "m"})
    assert spec["agent_context"] == {"load_project_skills": True}


def test_the_servers_verdict_is_the_reason_and_the_log_is_read_before_the_stop():
    """A conversation the server marked stuck was recorded as "websocket disconnected … SIGTERM":
    the log was read after the driver stopped the server, so its last lines were the shutdown.
    The tail is read first, and a failed status is reported in the server's own word."""
    src = pathlib.Path(__file__).resolve().parents[1].joinpath("openhands_driver.py").read_text()
    fin = src.index("    finally:\n        # THE LOG IS READ BEFORE THE SERVER IS STOPPED")
    assert src.index("tail_before_stop = _log_tail(logf)", fin) < src.index("proc.send_signal(signal.SIGTERM)", fin)
    assert 'f"the agent-server marked the conversation {status}"' in src


def test_a_file_editor_view_is_a_read_card():
    """The console counts Edit cards as files edited: one file created and two looked at read
    "Edited 3 files". A view is a read."""
    call, _ = _collect({"kind": "ActionEvent", "tool_call_id": "v1", "tool_name": "file_editor",
                        "action": {"kind": "FileEditorAction", "command": "view", "path": "/w/a.md"}}, {})
    assert call[0][1]["name"] == "Read" and call[0][1]["input"] == {"command": "view", "path": "/w/a.md"}
    call, _ = _collect({"kind": "ActionEvent", "tool_call_id": "v2", "tool_name": "file_editor",
                        "action": {"kind": "FileEditorAction", "command": "create", "path": "/w/a.md", "file_text": "x"}}, {})
    assert call[0][1]["name"] == "Edit"




def test_an_mcp_tool_actions_arguments_are_the_cards_input():
    """An MCP tool action wraps the call's arguments in `data`; every other base's card shows the
    arguments themselves (a benchmark's trace reader found {"data": {...}} on this base alone)."""
    assert drv._action_input({"kind": "MCPToolAction", "name": "wm_find_documents", "data": {"query": "APL 26-018", "limit": 5},
                              "thought": "", "security_risk": "LOW"}) == {"query": "APL 26-018", "limit": 5}
    assert drv._action_input({"kind": "TerminalAction", "command": "ls", "is_input": False}) == {"command": "ls", "is_input": False}
