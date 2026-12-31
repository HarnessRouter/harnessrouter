from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as gw  # noqa: E402


SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}},
          "required": ["ok"], "additionalProperties": False}


def _translator(*items):
    tr = gw._RespTranslator("resp_schema", "model", None, False, 1)
    tr.output = list(items)
    return tr


def _message(text: str) -> dict:
    return {"type": "message", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}]}


def test_absent_text_format_keeps_existing_behavior():
    assert gw._response_schema(SimpleNamespace(text=None)) is None
    assert gw._response_schema(SimpleNamespace(text={})) is None


def test_invalid_json_schema_is_refused_as_invalid_input():
    body = SimpleNamespace(text={"format": {"type": "json_schema", "name": "answer",
                                             "schema": {"type": "not-a-type"}}})
    with pytest.raises(HTTPException) as exc:
        gw._response_schema(body)
    assert exc.value.status_code == 400
    assert exc.value.detail["code"] == "invalid_input"
    assert exc.value.detail["param"] == "text.format.schema"


def test_final_json_is_validated_after_tool_output():
    tool = {"type": "function_call_output", "call_id": "call_1", "output": "tool result"}
    tr = _translator(tool, _message('{"ok":true}'))
    assert gw._final_answer_schema_error(tr, SCHEMA) is None


def test_schema_mismatch_reports_only_the_first_validator_error():
    tr = _translator(_message('{"ok":"yes","extra":1}'))
    error = gw._final_answer_schema_error(tr, SCHEMA)
    assert error is not None
    assert error["path"] == "ok"
    assert "not of type 'boolean'" in error["message"]


def test_input_request_turn_is_not_a_final_answer():
    tr = _translator(_message("Please confirm?"))
    tr.input_request = {"id": "inreq_1", "kind": "confirm", "prompt": "Continue?"}
    assert not gw._should_validate_final_schema("incomplete", tr, SCHEMA)
    assert gw._should_validate_final_schema("completed", _translator(_message('{"ok":true}')), SCHEMA)


@pytest.mark.asyncio
async def test_one_repair_continues_the_session_and_keeps_the_valid_final_message():
    tr = _translator()
    calls = []

    async def run_once(retry_note, resume):
        calls.append((retry_note, resume))
        tr.output.append(_message('{"ok":"wrong"}' if len(calls) == 1 else '{"ok":true}'))
        return "completed", [], {"cli_session_id": "session-1"}

    status, _, _ = await gw._run_schema_repair(tr, SCHEMA, "answer", run_once)
    assert status == "completed"
    assert len(calls) == 2 and "repair attempt" in calls[1][0]
    assert calls[1][1] == "session-1"
    assert tr.output[-1]["metadata"]["harnessrouter_schema_validation"] == {"valid": True, "attempt": 2}


@pytest.mark.asyncio
async def test_second_schema_mismatch_fails_with_the_protocol_error():
    tr = _translator()
    calls = 0

    async def run_once(_retry_note, _resume):
        nonlocal calls
        calls += 1
        tr.output.append(_message('{"ok":"wrong"}'))
        return "completed", [], {"cli_session_id": "session-1"}

    status, _, rec = await gw._run_schema_repair(tr, SCHEMA, "answer", run_once)
    assert status == "failed" and calls == 2
    assert rec["error"]["code"] == "final_answer_schema_mismatch"
    assert rec["error"]["detail"]["first_error"]["path"] == "ok"


@pytest.mark.asyncio
async def test_input_required_turn_skips_schema_repair():
    tr = _translator()
    calls = 0

    async def run_once(_retry_note, _resume):
        nonlocal calls
        calls += 1
        tr.output.append(_message("What should I do?"))
        tr.input_request = {"id": "inreq_1", "kind": "free_text", "prompt": "Answer?"}
        return "incomplete", [], {"cli_session_id": "session-1"}

    status, _, _ = await gw._run_schema_repair(tr, SCHEMA, "answer", run_once)
    assert status == "incomplete" and calls == 1
