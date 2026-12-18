"""An opencode turn is labelled with what the relay saw the provider serve.

opencode's stream has no model on any event and no terminal event; _opencode_eof writes the result
at exit. The runner stamps the relay's record on a result the CLI left unlabelled, so the gateway
(matrix rule 2, docs/harness-verification.md) reads the served model off the turn instead of null.
The child below stands in for `opencode run --format json`, in the shape _opencode_to_claude reads.
"""
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402

REQUESTED = "gpt-5.4"


def _child(lines: list[dict], rc: int = 0) -> list[str]:
    src = ("import json, sys\n"
           f"for l in json.loads({json.dumps(json.dumps(lines))}):\n"
           "    print(json.dumps(l), flush=True)\n"
           f"sys.exit({rc})\n")
    return [sys.executable, "-c", src]


_TURN = [
    {"type": "step_start", "sessionID": "ses_1", "part": {}},
    {"type": "text", "sessionID": "ses_1", "part": {"text": "done", "time": {"end": 1}}},
    {"type": "step_finish", "sessionID": "ses_1",
     "part": {"tokens": {"input": 10, "output": 5, "reasoning": 0, "cache": {"read": 0, "write": 0}}}},
]


def _run(monkeypatch, tmp_path, turn_id: str, env: dict, lines=_TURN, rc: int = 0) -> dict:
    rec = {"status": "running", "events": [], "result": "", "done": False, "started": time.time(),
           "backend": "opencode", "model": REQUESTED}
    monkeypatch.setitem(rs._turns, turn_id, rec)
    rs._run_turn_bg(turn_id, _child(lines, rc), env, str(tmp_path), rs._opencode_to_claude, REQUESTED, 30)
    res = [e for e in rec["events"] if e.get("type") == "result"]
    assert rec["done"] and res
    return res[-1]


def _route() -> str:
    """A route registered the way _build_opencode registers one, nothing answered yet."""
    _base, tok = rs._hermes_relay_route("https://api.example/v1", "real-key")
    return tok


def test_an_opencode_turn_takes_its_served_model_from_the_relays_record(monkeypatch, tmp_path):
    tok = _route()
    try:
        rs._HERMES_RELAY["routes"][tok][2]["served_model"] = "gpt-5.4-2026-08-01"
        ev = _run(monkeypatch, tmp_path, "oc_served", {rs._OPENCODE_KEY_ENV: tok})
        assert "model" not in rs._opencode_eof({"final": "x"}, 0)[0], "the CLI labels nothing itself"
        assert ev["model"] == "gpt-5.4-2026-08-01"
    finally:
        rs._HERMES_RELAY["routes"].pop(tok, None)


def test_the_relays_record_is_not_replaced_by_the_requested_model_when_nothing_answered(monkeypatch, tmp_path):
    tok = _route()
    try:
        ev = _run(monkeypatch, tmp_path, "oc_silent", {rs._OPENCODE_KEY_ENV: tok})
        assert not ev.get("model"), "no served model, and the requested one is not put in its place"
    finally:
        rs._HERMES_RELAY["routes"].pop(tok, None)


def test_an_opencode_turn_off_the_relay_stays_unlabelled(monkeypatch, tmp_path):
    ev = _run(monkeypatch, tmp_path, "oc_direct", {rs._OPENCODE_KEY_ENV: "sk-direct"})
    assert not ev.get("model")


def test_a_failed_opencode_turn_still_carries_the_model_the_relay_saw(monkeypatch, tmp_path):
    tok = _route()
    try:
        rs._HERMES_RELAY["routes"][tok][2]["served_model"] = "openai/gpt-5.4"
        ev = _run(monkeypatch, tmp_path, "oc_failed", {rs._OPENCODE_KEY_ENV: tok},
                  lines=[{"type": "error", "sessionID": "ses_1",
                          "error": {"name": "APIError", "data": {"message": "boom", "statusCode": 500}}}], rc=1)
        assert ev["is_error"] and ev["model"] == "openai/gpt-5.4"
    finally:
        rs._HERMES_RELAY["routes"].pop(tok, None)
