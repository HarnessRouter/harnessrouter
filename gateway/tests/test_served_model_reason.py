"""`served_model` is a model id or nothing. When nothing identifies the model it is null and
`served_model_reason` says why; the model a turn asked for is never put in its place (#910)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
import realtime_plane as rp  # noqa: E402

USAGE = {"input_tokens": 3, "output_tokens": 2}


def _turn(model_asked="gpt-5.4", **result):
    tr = gw._RespTranslator("resp_1", model_asked, None, True, 0.0)
    tr._handle("result", {"text": "ok", "usage": USAGE, "is_error": False, **result})
    return tr


def test_a_model_the_cli_or_relay_named_is_kept_and_has_no_reason():
    for reported in ("openai/gpt-5.4", "anthropic/claude-haiku-4.5", "acme-model-9"):
        obj = _turn(model=reported)._response_obj("completed")
        assert obj["served_model"] == reported and obj["served_model_reason"] is None


def test_a_turn_no_source_identified_has_a_null_model_and_never_the_requested_one():
    for unnamed in ("", None):
        obj = _turn("gpt-5.4", model=unnamed)._response_obj("completed")
        assert obj["model"] == "gpt-5.4"
        assert obj["served_model"] is None, "the requested model must not stand in for the served one"
        assert obj["served_model_reason"] == "not_reported"


def _live(connection=""):
    tr = gw._RespTranslator("resp_2", "gpt-5.4", None, True, 0.0)
    tr.live, tr.connection = True, connection
    return tr


def test_a_turn_known_to_have_ended_before_dispatch_says_no_model_call():
    obj = _live().fail("The harness did not start.")[-1]["response"]            # never reached a harness: no connection
    assert obj["status"] == "failed" and obj["served_model"] is None
    assert obj["served_model_reason"] == "no_model_call"
    assert _live()._response_obj("cancelled")["served_model_reason"] == "no_model_call"


def test_a_failure_or_cancel_after_dispatch_with_no_evidence_is_unconfirmed_not_a_missing_call():
    """After dispatch a turn can fail or be cancelled with no output and no usage and still have reached a model
    (a provider error, a timeout before the first token). Nothing shows whether a provider was reached, so it
    is `unconfirmed`: not `no_model_call` (we do not know none was made) and not `not_reported` (we do not know
    one was)."""
    for status in ("failed", "cancelled", "incomplete"):
        tr = _live(connection="integration:openai")                              # stamped when the sandbox is dispatched
        assert not tr.output and not tr.usage
        assert tr._response_obj(status)["served_model_reason"] == "unconfirmed", status
    rebuilt = gw._RespTranslator("resp_6", "gpt-5.4", None, True, 0.0)           # from a trace or record: no evidence either way
    assert rebuilt.live is False and rebuilt._response_obj("failed")["served_model_reason"] == "unconfirmed"


def test_a_failed_dispatched_turn_whose_usage_record_is_all_zeros_is_unconfirmed():
    """_RespTranslator writes output_tokens_details={"reasoning_tokens": 0} beside zero counts, a non-empty dict
    that must not read as a call (Codex's #930 finding)."""
    tr = _live(connection="integration:openai")
    tr._handle("result", {"text": "", "usage": {"input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0},
                          "is_error": True})
    assert tr.usage["output_tokens_details"] == {"reasoning_tokens": 0} and not tr.output
    assert tr._response_obj("failed")["served_model_reason"] == "unconfirmed"
    ran = _live(connection="integration:openai")
    ran._handle("result", {"text": "", "usage": {"input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 9},
                           "is_error": True})
    assert ran._response_obj("failed")["served_model_reason"] == "not_reported"


def test_the_evidence_that_a_call_was_made_is_usage_or_something_a_model_produced():
    msg, fcall, tool_out = ({"type": "message"}, {"type": "function_call"}, {"type": "function_call_output"})
    assert rp.call_evidence({"input_tokens": 1}, []) is True
    assert rp.call_evidence(None, [msg]) is True and rp.call_evidence(None, [{"type": "reasoning"}]) is True
    assert rp.call_evidence(None, [fcall]) is True
    assert rp.call_evidence(None, [tool_out]) is None                              # a tool's own output is not a model's
    assert rp.call_evidence({"input_tokens": 0, "output_tokens": 0}, []) is None   # a zero count shows no call
    zeros = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "output_tokens_details": {"reasoning_tokens": 0}}
    assert rp.call_evidence(zeros, []) is None                                     # the gateway's own all-zero record
    assert rp.call_evidence({**zeros, "output_tokens_details": {"reasoning_tokens": 7}}, []) is True   # nested, positive
    assert rp.call_evidence({**zeros, "cache_read_tokens": 3}, []) is True
    assert rp.call_evidence({**zeros, "total_tokens": 5}, []) is True
    assert rp.call_evidence(None, []) is None and rp.call_evidence(None, None) is None


def test_a_turn_that_failed_after_the_model_answered_is_not_reported():
    tr = _live(connection="integration:openai")
    tr._handle("text", "partial answer")
    end = tr.fail("The harness stopped.")[-1]["response"]                        # closes the open message, as a failure does
    assert end["status"] == "failed" and end["output"] and end["served_model_reason"] == "not_reported"
    # output or usage is evidence of a call even when nothing says it was dispatched
    assert _turn(model="")._response_obj("failed")["served_model_reason"] == "not_reported"


def test_a_running_turn_has_no_reason_yet_and_a_named_model_never_has_one():
    tr = gw._RespTranslator("resp_5", "gpt-5.4", None, True, 0.0)
    assert tr._response_obj("in_progress")["served_model_reason"] is None
    assert gw._served_model_reason("openai/gpt-5.4", "failed", None) is None
    assert gw._served_model_reason("", "completed", True) == "not_reported"      # a call is known, the model unnamed
    assert gw._served_model_reason(None, "incomplete", False) == "no_model_call"  # known not to have been made
    assert gw._served_model_reason(None, "incomplete", None) == "unconfirmed"     # dispatched, no way to tell
    assert gw._served_model_reason(None, "in_progress", None) is None             # still running


def test_the_imported_earlier_turns_of_a_task_never_ran_a_model():
    src = Path(gw.__file__).read_text()
    assert '"served_model": None, "served_model_reason": SERVED_MODEL_NO_CALL' in src


def test_a_realtime_calls_stream_does_not_name_the_call_model_as_the_one_that_ran():
    cs = rp.CallStream("hsess_s", "hrrt_c", "gpt-realtime-2.1")
    msg = {"id": "m1", "type": "message", "role": "assistant", "status": "completed",
           "content": [{"type": "output_text", "text": "Two are open."}]}
    unnamed = {"id": "r1", "status": "completed", "output": [msg], "usage": USAGE}
    out = []
    for ev in ({"type": "response.created", "response": {"id": "r1", "input": []}},
               {"type": "response.completed", "response": unnamed}):
        out += cs.feed(ev)
    created, end = out[0]["response"], out[-1]["response"]
    assert created["served_model"] is None and created["served_model_reason"] is None     # still running
    assert end["model"] == "gpt-realtime-2.1"
    assert end["served_model"] is None and end["served_model_reason"] == "not_reported"
    named = {**unnamed, "id": "r2", "model": "gpt-realtime-2.1-2026-11-03"}
    out = []
    for ev in ({"type": "response.created", "response": {"id": "r2", "input": []}},
               {"type": "response.completed", "response": named}):
        out += cs.feed(ev)
    assert out[-1]["response"]["served_model"] == "gpt-realtime-2.1-2026-11-03"
    assert out[-1]["response"]["served_model_reason"] is None
