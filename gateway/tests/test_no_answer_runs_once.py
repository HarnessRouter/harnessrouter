"""A turn whose agent ended without any answer, or whose answer broke off, runs once: not again on the next connection.

The runner names such an end with the reason `no_answer` or `answer_broke_off`. Every other failure still moves on, whatever reason it carries
or none, so a runner that does not say it, or says a word this gateway does not know, is read as before. What the model
calls used is on the turn's record either way."""
import asyncio
import pathlib
import sys
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

SAID = "The agent ended without an answer. Send the message again."
MODEL = "claude-opus-5.5"


def _turn(monkeypatch, sid: str, ends: list[dict], cancelled_after: bool = False, said: str = ""):
    """One turn over three connections; the nth run ends as `ends` says, the person cancelling as it does if asked. (status, record, runs, translator)"""
    runs: list[str] = []
    ended: list[bool] = []

    async def cancelled(*a, **kw):
        return bool(cancelled_after and ended)

    async def runner(path, sid_, method="POST", **kw):
        if path == "/turn":
            runs.append(path)
            return {"turn_id": f"rt{len(runs)}"}
        if method == "GET" and path.startswith("/turn/"):
            end = ends[len(runs) - 1]
            ended.append(True)
            ev = {"type": "result", "subtype": "error", "is_error": True, "result": end.get("error", ""),
                  "usage": {"input_tokens": 5, "output_tokens": 2}}
            if end["status"] == "done":
                ev.update(subtype="success", is_error=False, result="Hi.")
            since = int((kw.get("params") or {}).get("since") or 0)
            evs = [{"type": "assistant", "message": {"content": [{"type": "text", "text": said}]}}, ev] if said else [ev]
            return {"done": True, "events": evs[since:], "n_total": len(evs), **end}
        return {}

    def answers(value):
        async def fn(*a, **kw):
            return value
        return fn
    conn = {"name": "c", "provider": "anthropic", "base_url": "https://api.anthropic.example/v1", "api_key": "sk-own-0123456789abcdef"}
    for name, fn in (("_sandbox_json", runner), ("_vertex_get", answers(None)), ("_vertex_upsert", answers(None)),
                     ("_hydrate", answers(None)), ("_harness_plugins", answers(([], [], [], [], []))),
                     ("_harness_env", answers(({}, []))), ("_image_auth", answers(None)),
                     ("_get_connection", answers((conn, "tenant-1"))),
                     ("_auth_from_conn", lambda *a, **kw: {"token": "t", "base_url": "https://gw.test/v1/llm"}),
                     ("_turn_cancelled", cancelled), ("_collect_produced", answers([])), ("_blob_put", answers(None)),
                     ("_checkpoint", answers(None)), ("_trace_finalize", answers(None)), ("_browser_close", answers(None)),
                     ("_recover_trace_cursor", answers(None)), ("_trace_flush", answers(True)),
                     ("_mapped_integration_conn", answers(None))):
        monkeypatch.setattr(gw, name, fn)
    monkeypatch.setattr(gw, "RESP_POLL_S", 0)
    monkeypatch.setattr(gw.control_store, "enabled", lambda: False)
    tr = gw._RespTranslator("resp_" + sid, MODEL, None, True, time.time())
    status, _produced, rec = asyncio.run(gw._resp_execute(
        tr, org="org_empty", member="me@local", sid=sid, backend="claude", chain=["one", "two", "three"], prompt="hi",
        files_in=[], resume=None, emit=lambda ev: asyncio.sleep(0), model_req=MODEL))
    return status, rec, len(runs), tr


def test_an_empty_turn_runs_once_and_says_so(monkeypatch):
    status, rec, runs, tr = _turn(monkeypatch, "sess_na1", [{"status": "failed", "reason": "no_answer", "error": SAID}] * 3)
    assert (status, runs, rec["status"]) == ("failed", 1, "failed")
    gw._fail_events(tr, rec)
    assert tr.error["message"] == SAID
    assert (rec["usage"]["input_tokens"], rec["usage"]["output_tokens"]) == (5, 2), "what the calls used is counted"


def test_a_turn_whose_answer_broke_off_runs_once_and_keeps_what_was_said(monkeypatch):
    """On the next connection its words would follow the half answer as if they were one."""
    broke = "The model's answer broke off before its end. Send the message again."
    status, rec, runs, tr = _turn(monkeypatch, "sess_na6", [{"status": "failed", "reason": "answer_broke_off", "error": broke}] * 3,
                                  said="The report has three parts. First,")
    assert (status, runs, rec["usage"]["output_tokens"]) == ("failed", 1, 2)
    gw._fail_events(tr, rec)
    assert tr.error["message"] == broke
    assert [c["text"] for item in tr.output if item["type"] == "message" for c in item["content"]] == ["The report has three parts. First,"]


@pytest.mark.parametrize("mark", [{}, {"reason": ""}, {"reason": None}, {"reason": "a_word_of_a_later_runner"}])
def test_any_other_failure_goes_on_as_before(monkeypatch, mark):
    status, rec, runs, _tr = _turn(monkeypatch, "sess_na2", [{"status": "failed", "error": "it broke", **mark}] * 3)
    assert (status, runs) == ("failed", 3)
    assert gw._turn_failure_message(rec) == "The turn failed on every connection it tried. The last one said: it broke"
    assert rec["usage"]["input_tokens"] == 5


def test_a_failure_and_then_an_empty_turn_stops_there(monkeypatch):
    status, rec, runs, _tr = _turn(monkeypatch, "sess_na3", [{"status": "failed", "error": "it broke"},
                                                            {"status": "failed", "reason": "no_answer", "error": SAID},
                                                            {"status": "done"}])
    assert (status, runs, gw._turn_failure_message(rec)) == ("failed", 2, SAID)


def test_a_turn_the_person_cancelled_stays_cancelled(monkeypatch):
    status, _rec, runs, _tr = _turn(monkeypatch, "sess_na5", [{"status": "failed", "reason": "no_answer", "error": SAID}],
                                    cancelled_after=True)
    assert (status, runs) == ("cancelled", 1)


def test_the_mark_means_nothing_on_a_turn_that_is_done(monkeypatch):
    status, _rec, runs, _tr = _turn(monkeypatch, "sess_na4", [{"status": "done", "reason": "no_answer"}])
    assert (status, runs) == ("completed", 1)
