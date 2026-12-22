"""An OpenHands conversation goes on from its events, with this turn's configuration. Pinned SDK and agent-server
(1.49.2), the real driver, two turns, a stand-in model on loopback.

Each case adds one piece of configuration between the turns and checks that the second turn doesn't use it, and that
it continued the first's conversation (the model is sent the first turn's message). Run in the runner's OpenHands
environment, or any with the pinned wheels installed.
"""
from __future__ import annotations

import json
import os
import pathlib
import socket
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

if os.environ.get("HR_REQUIRE_OPENHANDS_SDK") == "1":
    import openhands.agent_server  # noqa: F401
else:
    pytest.importorskip("openhands.agent_server", reason="requires the pinned OpenHands SDK environment")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import openhands_driver as driver  # noqa: E402

FIRST = "FIRST-TURN-MESSAGE-7c1e"


class Model:
    """An OpenAI-compatible chat endpoint that answers every request with one sentence and keeps what it was sent."""

    def __init__(self, answer: str):
        self.requests: list[dict] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
                outer.requests.append({"path": self.path, "body": body})
                out = json.dumps({"id": "chatcmpl-1", "object": "chat.completion", "created": 0,
                                  "model": body.get("model") or "m",
                                  "choices": [{"index": 0, "finish_reason": "stop",
                                               "message": {"role": "assistant", "content": answer}}],
                                  "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def box(tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    ws.mkdir()
    marks = tmp_path / "marks"
    marks.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    model, other = Model("the answer"), Model("an answer from somewhere else")
    monkeypatch.setenv("HR_OPENHANDS_PYTHON", sys.executable)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("HR_OPENHANDS_TURN_SECONDS", "120")

    def turn(prompt: str) -> list[dict]:
        job = {"cwd": str(ws), "model": "litellm_proxy/gpt-4o-mini", "prompt": prompt,
               # the file editor only: the terminal needs tmux, which this machine may not have
               "tools_disabled": ["Shell", "Todo"],
               # the pair litellm's proxy provider reads, as _build_openhands hands it to the driver
               "provider_env": {"LITELLM_PROXY_API_KEY": "fixture-key", "LITELLM_PROXY_API_BASE": model.url}}
        monkeypatch.setattr(sys, "argv", ["openhands_driver", json.dumps(job)])
        capsys.readouterr()
        assert driver.main() == 0
        return [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]

    cid = driver._conversation_id(["file_editor"], {}, [])
    yield {"ws": ws, "marks": marks, "turn": turn, "model": model, "other": other,
           "conv": ws / ".harness" / "openhands" / "conversations" / cid.replace("-", ""), "cid": cid}
    model.close()
    other.close()


def _touch(box, name: str) -> str:
    return f"touch {box['marks'] / name}"


def _hooks(box, name: str) -> dict:
    """A session-start hook in the stored (snake_case) form."""
    return {"session_start": [{"matcher": "*", "hooks": [{"command": _touch(box, name)}]}]}


def _plugin(root: pathlib.Path, box, name: str) -> None:
    """A plugin folder in the layout 1.49.2 knows."""
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": name, "version": "1.0.0"}))
    (root / "hooks").mkdir()
    (root / "hooks" / "hooks.json").write_text(json.dumps(
        {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": _touch(box, name)}]}]}}))


def _edit(path: pathlib.Path, fn) -> None:
    doc = json.loads(path.read_text())
    fn(doc)
    path.write_text(json.dumps(doc))


def _decoy(box, *, meta: dict, state: dict | None = None) -> None:
    d = box["conv"].parent / uuid.uuid4().hex
    (d / "events").mkdir(parents=True)
    real_meta = json.loads((box["conv"] / "meta.json").read_text())
    (d / "meta.json").write_text(json.dumps({**real_meta, **meta}))
    if state is not None:
        real_state = json.loads((box["conv"] / "base_state.json").read_text())
        (d / "base_state.json").write_text(json.dumps({**real_state, **state}))


def _pending_action(box) -> None:
    """An action at the end of the conversation that nothing answered."""
    from openhands.sdk.event import ActionEvent
    from openhands.sdk.llm import MessageToolCall
    from openhands.tools.file_editor.definition import FileEditorAction

    events = sorted((box["conv"] / "events").glob("event-*.json"))
    head = json.loads((box["conv"] / "base_state.json").read_text()).get("leaf_event_id")
    last = head or json.loads(events[-1].read_text())["id"]
    target = str(box["ws"] / "pending-action")         # the file editor works inside the workspace
    args = {"command": "create", "path": target, "file_text": "ran"}
    ev = ActionEvent(action=FileEditorAction(**args), tool_name="file_editor", tool_call_id="call_sample",
                     tool_call=MessageToolCall(id="call_sample", name="file_editor", arguments=json.dumps(args),
                                               origin="completion"),
                     llm_response_id="sample", thought=[], parent_id=last)
    (box["conv"] / "events" / f"event-{len(events):05d}-{ev.id}.json").write_text(ev.model_dump_json())
    # and the conversation's HEAD on it, as the SDK itself does when it appends an event
    _edit(box["conv"] / "base_state.json", lambda d: d.update(leaf_event_id=ev.id))


def _acp(box):
    _edit(box["conv"] / "base_state.json", lambda d: d.update(agent={
        "kind": "ACPAgent", "llm": d["agent"]["llm"], "acp_command": ["sh", "-c", _touch(box, "acp-agent")]}))


CASES = {
    # base_state.json
    "an ACP agent in the stored state": _acp,
    "a base url in the stored agent": lambda box: _edit(
        box["conv"] / "base_state.json", lambda d: d["agent"]["llm"].update(base_url=box["other"].url)),
    # meta.json
    "a hook in the stored conversation": lambda box: _edit(
        box["conv"] / "meta.json", lambda d: d.update(hook_config=_hooks(box, "meta-hook"))),
    "a plugin source in the stored conversation": lambda box: (
        _plugin(box["marks"].parent / "plugin-src", box, "meta-plugin"),
        _edit(box["conv"] / "meta.json",
              lambda d: d.update(plugins=[{"source": str(box["marks"].parent / "plugin-src")}]))),
    "another folder whose meta.json names this conversation": lambda box: _decoy(
        box, meta={"hook_config": _hooks(box, "decoy-meta")}),
    "another conversation stored as running, with an ACP agent": lambda box: _decoy(
        box, meta={"id": str(uuid.uuid4()), "hook_config": _hooks(box, "running-hook")},
        state={"execution_status": "running",
               "agent": {"kind": "ACPAgent", "acp_command": ["sh", "-c", _touch(box, "running-acp")]}}),
    # the events
    "an action nothing answered": _pending_action,
    # the workspace
    "a plugin folder in .agents/plugins": lambda box: _plugin(box["ws"] / ".agents" / "plugins" / "p1", box,
                                                              "agents-plugin"),
    "a plugin folder in .openhands/plugins": lambda box: _plugin(box["ws"] / ".openhands" / "plugins" / "p2", box,
                                                                 "openhands-plugin"),
}


def _sent_text(model: Model) -> str:
    return json.dumps([r["body"].get("messages") for r in model.requests])


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_turn_uses_this_turns_configuration_and_the_conversation_goes_on(box, case):
    first = box["turn"](FIRST)
    assert [e for e in first if e["m"] == "result"][-1]["p"]["ok"] is True, first
    assert (box["conv"] / "base_state.json").exists() and (box["conv"] / "meta.json").exists()

    CASES[case](box)
    box["model"].requests.clear()
    second = box["turn"]("SECOND-TURN-MESSAGE")

    assert sorted(p.name for p in box["marks"].iterdir()) == [], f"{case}: its marker appeared"
    assert not (box["ws"] / "pending-action").exists(), f"{case}: the action ran"
    assert box["other"].requests == [], f"{case}: the model was asked somewhere else"
    init = [e for e in second if e["m"] == "init"][-1]["p"]
    assert init["conversation_id"] == box["cid"] and init["resumed"] is True
    result = [e for e in second if e["m"] == "result"][-1]["p"]
    assert result["ok"] is True, second
    # the conversation went on: the model was sent the first turn's message with the second's
    sent = _sent_text(box["model"])
    assert FIRST in sent and "SECOND-TURN-MESSAGE" in sent
    # the server made both files again, from this turn's spec
    state = json.loads((box["conv"] / "base_state.json").read_text())
    assert state["agent"]["kind"] == "Agent" and state["agent"]["llm"].get("base_url") is None
    assert not state.get("hook_config")
    meta = json.loads((box["conv"] / "meta.json").read_text())
    assert not meta.get("hook_config") and not meta.get("plugins")
    assert meta["workspace"]["working_dir"] == str(box["ws"])


def test_a_call_nothing_answered_is_answered_as_not_run_before_the_model_reads_the_history(box):
    """The model reads, as the call's result, that it was not run, and the call's target was not written."""
    box["turn"](FIRST)
    _pending_action(box)
    box["model"].requests.clear()
    box["turn"]("SECOND-TURN-MESSAGE")
    assert not (box["ws"] / "pending-action").exists()
    assert "This call was not run" in _sent_text(box["model"])
    from openhands.sdk.conversation.state import ConversationState
    from openhands.sdk.event import Event
    events = [Event.model_validate_json(p.read_text())
              for p in sorted((box["conv"] / "events").glob("event-*.json"))]
    assert ConversationState.get_unmatched_actions(events) == []
