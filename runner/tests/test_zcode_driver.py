"""runner/zcode_driver.py (Z Code, zai-org/ZCode, Apache-2.0; the CLI inside the pinned 4.1.2
desktop package, which reports itself as 0.18.3).

The CLI is not installed in the test environment (install_zcode puts it on the data volume), so a
FAKE `zcode` stands in for it: a script that replays fixtures/zcode/tool-turn.jsonl, RECORDED from
the real 0.18.3 bundle on 2026-12-04 against a local server standing in for the relay, which drove
one Bash tool call and then answered. Only the two model_request_* header dumps were trimmed.

What each test pins is one thing that would otherwise be wrong SILENTLY:
  * a tool call or its output missing from the turn record, because the CLI carries them on two
    different events (`model.streaming` kind tool_call, and `tool.updated` kind result) and repeats
    the arguments on a third
  * the session id not reported, so the gateway has nothing to resume with and every follow-up turn
    starts a new conversation
  * `--resume` left off a follow-up turn, which the CLI answers by starting a new session
  * a provider config that the CLI would discard in silence — its only answer to one is "Select a
    model before sending a message", with no file named and nothing in its logs
  * the CLI's own usage numbers reported as the product's, instead of the relay's taps
"""
import json
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import zcode_driver as drv  # noqa: E402

DRIVER = pathlib.Path(__file__).resolve().parents[1] / "zcode_driver.py"
FIX = pathlib.Path(__file__).resolve().parent / "fixtures" / "zcode"

# The fake `zcode`: prints the recorded stream and records its own argv, so a test can read the
# flags the driver chose. It ignores the prompt, as a replay must.
_FAKE = r'''#!/usr/bin/env python3
import json, pathlib, sys
argv_log = pathlib.Path(__file__).with_suffix(".argv")
argv_log.write_text(json.dumps(sys.argv[1:]))
sys.stdout.write(pathlib.Path(__file__).with_suffix(".stream").read_text())
'''


def _fake_zcode(tmp_path, stream: str) -> pathlib.Path:
    exe = tmp_path / "fake_zcode.py"
    exe.write_text(_FAKE)
    exe.chmod(0o755)
    exe.with_suffix(".stream").write_text(stream)
    return exe


def _home(tmp_path, *, selection=True, text=None) -> pathlib.Path:
    """A HOME shaped the way server.py leaves one: <home>/.zcode/v2/provider_config.json."""
    home = tmp_path / "home"
    d = home / ".zcode"
    (d / "v2").mkdir(parents=True)
    body = {"schemaVersion": 1, "config": {
        "providerOrder": ["relay"],
        "providerConfigRules": {"providerRules": [
            {"providerId": "relay", "providerName": "Relay", "config": {
                "group": "standard-personal",
                "access": {"type": "api-key", "apiKey": "hr-placeholder"},
                "api": {"type": "anthropic-messages", "baseUrl": "http://127.0.0.1:1/anthropic"},
                "personalModelIds": ["m"], "modelOrder": ["m"]}}]},
        "modelConfigRules": {"providerModelRules": [], "manualProviderModelRules": []},
    }}
    if selection:
        body["config"]["defaultModelSelection"] = {"providerId": "relay", "modelId": "m"}
    (d / "v2" / "provider_config.json").write_text(text if text is not None else json.dumps(body))
    return home


def _run(tmp_path, stream: str, **job) -> tuple[int, list[dict], pathlib.Path]:
    exe = _fake_zcode(tmp_path, stream)
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    full = {"zcode": sys.executable, "cwd": str(ws),
            "model": "served/model", "prompt": "go", "resume_session_id": ""}
    full.update(job)
    # Only write a home when the test did not bring one of its own: the tests that pass a
    # deliberately unusable config must be the ones that created it.
    if "home" not in full:
        full["home"] = str(_home(tmp_path))
    # The driver runs job["zcode"] directly, so the fake is handed to it as the interpreter's script.
    full["zcode"] = str(exe)
    p = subprocess.run([sys.executable, str(DRIVER), json.dumps(full)],
                       capture_output=True, text=True, timeout=60)
    events = [json.loads(line) for line in p.stdout.splitlines() if line.strip()]
    return p.returncode, events, exe


def _blocks(events, etype, btype):
    out = []
    for e in events:
        if e.get("type") != etype:
            continue
        for b in (e.get("message") or {}).get("content") or []:
            if b.get("type") == btype:
                out.append(b)
    return out


@pytest.fixture(scope="module")
def recorded() -> str:
    return (FIX / "tool-turn.jsonl").read_text()


def test_the_recorded_turn_becomes_claude_stream_json(tmp_path, recorded):
    rc, events, _ = _run(tmp_path, recorded)
    assert rc == 0, events
    init = [e for e in events if e.get("type") == "system" and e.get("subtype") == "init"]
    assert len(init) == 1, "exactly one init event, and it is the first thing a turn reports"
    assert init[0]["session_id"].startswith("sess_"), init[0]
    assert events[0] is init[0], "the init event comes before any transcript"
    assert init[0]["model"] == "served/model", "the model is the one the turn was asked for"

    texts = [b["text"] for b in _blocks(events, "assistant", "text")]
    assert texts == ["Running the marker.", "DONE"], texts

    calls = _blocks(events, "assistant", "tool_use")
    assert len(calls) == 1, "the arguments arrive twice (tool_input_delta, then tool_call); the call is reported once"
    assert calls[0]["name"] == "Bash" and calls[0]["id"] == "toolu_fake_1"
    assert calls[0]["input"] == {"command": "echo FAKE-TOOL-OK", "description": "Print a marker"}

    results = _blocks(events, "user", "tool_result")
    assert len(results) == 1, "tool.updated arrives four times per call; only the result one is output"
    assert results[0]["tool_use_id"] == "toolu_fake_1"
    assert results[0]["is_error"] is False
    assert results[0]["content"] == "FAKE-TOOL-OK"

    last = events[-1]
    assert last == {"type": "result", "subtype": "success", "is_error": False,
                    "result": "DONE", "usage": {}}, last


def test_usage_is_left_to_the_relay(tmp_path, recorded):
    """The recorded result line carries the CLI's own token counts. They are NOT the product's."""
    recorded_usage = [json.loads(l) for l in recorded.splitlines() if l.strip()][-1]["usage"]
    assert recorded_usage["totalTokens"] > 0, "the fixture really does carry the CLI's own numbers"
    _, events, _ = _run(tmp_path, recorded)
    assert events[-1]["usage"] == {}, "server.py fills usage from the relay's taps (rule 2)"


def test_a_follow_up_turn_asks_to_resume(tmp_path, recorded):
    _, _, exe = _run(tmp_path, recorded, resume_session_id="sess_keep_this_one")
    argv = json.loads(exe.with_suffix(".argv").read_text())
    assert "--resume" in argv, argv
    assert argv[argv.index("--resume") + 1] == "sess_keep_this_one", argv


def test_a_first_turn_does_not(tmp_path, recorded):
    _, _, exe = _run(tmp_path, recorded)
    argv = json.loads(exe.with_suffix(".argv").read_text())
    assert "--resume" not in argv, argv


def test_the_flags_a_runner_turn_needs(tmp_path, recorded):
    _, _, exe = _run(tmp_path, recorded, tools_disabled=["Bash", "WebFetch"])
    argv = json.loads(exe.with_suffix(".argv").read_text())
    assert argv[:2] == ["-p", "go"], argv
    assert argv[argv.index("--output-format") + 1] == "stream-json", argv
    # There is no --model flag on this CLI: the model rides the provider config, which is why
    # _preflight insists on defaultModelSelection.
    assert "--model" not in argv, argv
    # yolo is the CLI's own default for --prompt, passed explicitly so a settings file in a
    # workspace cannot put a runner turn back behind permission prompts.
    assert argv[argv.index("--mode") + 1] == "yolo", argv
    assert argv[argv.index("--disallowed-tools") + 1] == "Bash,WebFetch", argv


def test_a_stream_with_no_result_line_fails_the_turn(tmp_path, recorded):
    head = "\n".join(l for l in recorded.splitlines() if '"type": "result"' not in l) + "\n"
    rc, events, _ = _run(tmp_path, head)
    assert rc == 1
    assert events[-1]["subtype"] == "error" and events[-1]["is_error"] is True


def test_the_clis_own_error_line_is_the_reason_without_its_trace_id(tmp_path):
    """CLI 0.18.4 prints its own failures as prose on the event stream and ends each with the
    vendor's trace id (measured 2026-12-07); the sentence is the reason, the id is not."""
    rc, events, _ = _run(tmp_path, "Error: Session not found: sess_nope (traceId: 0fafdc75-35b8-4813-828d-799f162a959b)\n")
    assert rc == 1
    assert events[-1]["is_error"] is True
    assert events[-1]["result"] == "Error: Session not found: sess_nope"


def test_a_missing_provider_config_names_the_file(tmp_path):
    bad = tmp_path / "nowhere"
    rc, events, _ = _run(tmp_path, "", home=str(bad))
    assert rc == 1
    reason = events[-1]["result"]
    assert "provider_config.json" in reason, reason
    assert "no model" in reason, reason


@pytest.mark.parametrize("body,why", [
    ("{not json", "could not be read"),
    (json.dumps({"schemaVersion": 1, "config": {}}), "defaultModelSelection"),
])
def test_an_unusable_provider_config_says_which_file_and_why(tmp_path, body, why):
    """The CLI's own answer to any of these is one line — "Select a model before sending a message"
    — on stderr, with no file named and nothing in its JSONL log. Measured 2026-12-04 on 0.18.3 for
    an unsupported schemaVersion, one unrecognised key, and a file that is not JSON."""
    home = tmp_path / "home"
    d = home / ".zcode"
    (d / "v2").mkdir(parents=True)
    (d / "v2" / "provider_config.json").write_text(body)
    rc, events, _ = _run(tmp_path, "", home=str(home))
    assert rc == 1
    assert why in events[-1]["result"], events[-1]
    assert str(d / "v2" / "provider_config.json") in events[-1]["result"], events[-1]


def test_preflight_passes_on_the_file_server_py_writes(tmp_path):
    assert drv._preflight(str(_home(tmp_path))) == ""
