"""The trace card keeps a turn's served model, or the reason it has none (#910, review of #930).

`_trace_finalize` writes the card from the turn's record and reads `served_model` and `served_model_reason` off it,
so the settle step in `_resp_execute` and `_adopt_orphan_turn` has to put both there, outside the `if` on usage:
a turn with no usage is exactly the one with a reason. These tests run the real settle path against a fake runner
and read the record `_trace_finalize` is handed and the card it then writes."""
import asyncio
import os
import pathlib
import sys
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402

ORG = "org_trace"
USAGE = {"input_tokens": 12, "output_tokens": 7, "total_tokens": 19}


def _result(model=None, usage=USAGE, text="done", error=False):
    # the runner puts a failed CLI's reason in `error`, not `result`: a reason in `result` would be drawn as an answer
    ev = {"type": "result", "subtype": "error" if error else "success", "is_error": error,
          "result": "" if error else text, **({"error": text} if error else {})}
    if usage:
        ev["usage"] = usage
    if model is not None:
        ev["model"] = model
    return ev


def _turn(events, status="done"):
    return {"done": True, "status": status, "events": events, "n_total": len(events)}


def _stubs(monkeypatch, poll, finalized):
    async def nothing(*a, **kw):
        return None

    async def sandbox_json(path, sid, method="POST", body=None, **kw):
        if path == "/turn":
            return {"turn_id": "t1", "status": "running"}
        return poll if path.startswith("/turn/") else {}

    async def get_connection(org, name):
        return ({"provider": "anthropic", "base_url": "https://proxy.example/v1"}, "tenant-1")

    async def harness_plugins(*a, **kw):
        return ([], [], [], [], [])

    async def harness_env(*a, **kw):
        return ({}, [])

    async def false(*a, **kw):
        return False

    async def empty(*a, **kw):
        return []

    async def trace_finalize(sid, rec):
        finalized.append(dict(rec))

    for name, fn in (("_sandbox_json", sandbox_json), ("_vertex_get", nothing), ("_vertex_upsert", nothing),
                     ("_hydrate", nothing), ("_harness_plugins", harness_plugins), ("_harness_env", harness_env),
                     ("_image_auth", nothing), ("_get_connection", get_connection),
                     ("_auth_from_conn", lambda *a, **kw: {"token": "t", "base_url": "https://proxy.example/v1"}),
                     ("_turn_cancelled", false), ("_collect_produced", empty), ("_blob_put", nothing),
                     ("_checkpoint", nothing), ("_trace_finalize", trace_finalize), ("_browser_close", nothing),
                     ("_recover_trace_cursor", nothing), ("_trace_flush", lambda tr, s: _true())):
        monkeypatch.setattr(gw, name, fn)
    monkeypatch.setattr(gw, "RESP_POLL_S", 0)
    monkeypatch.setattr(gw.control_store, "enabled", lambda: False)


async def _true():
    return True


def _drive(monkeypatch, events, status="done"):
    """Run _resp_execute against a runner that answers `events`; returns (status, the record _trace_finalize got)."""
    finalized: list[dict] = []
    _stubs(monkeypatch, _turn(events, status), finalized)
    tr = gw._RespTranslator("resp_t", "gpt-5.4", None, True, time.time())
    got, _produced, _rec = asyncio.run(gw._resp_execute(
        tr, org=ORG, member="me@local", sid="sess_t", backend="claude", chain=["anthropic"],
        prompt="hi", files_in=[], resume=None, emit=lambda ev: asyncio.sleep(0)))
    assert len(finalized) == 1
    return got, finalized[0], tr


# (what the runner's result says, the model it names, usage, status) -> what the record must hold
def test_a_named_model_is_on_the_record_qualified_with_no_reason(monkeypatch):
    got, rec, tr = _drive(monkeypatch, [_result(model="gpt-5.4")])
    assert got == "completed" and rec["served_model"] == "openai/gpt-5.4" and rec["served_model_reason"] is None
    assert rec["served_model"] == tr._response_obj("completed")["served_model"]


def test_a_list_of_models_is_on_the_record_each_qualified(monkeypatch):
    _, rec, _ = _drive(monkeypatch, [_result(model="gpt-5.4-mini,openai/gpt-5.4")])
    assert rec["served_model"] == "openai/gpt-5.4-mini,openai/gpt-5.4" and rec["served_model_reason"] is None


def test_a_turn_that_used_a_model_and_named_none_is_not_reported(monkeypatch):
    _, rec, _ = _drive(monkeypatch, [_result(model=None)])
    assert rec["served_model"] is None and rec["served_model_reason"] == "not_reported"


def test_a_turn_with_no_usage_still_gets_its_reason_outside_the_usage_branch(monkeypatch):
    """Output a model produced, no usage count: the record has no `usage`, and still says not_reported."""
    events = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "an answer"}]}},
              _result(model=None, usage=None, text="an answer")]
    _, rec, _ = _drive(monkeypatch, events)
    assert "usage" not in rec
    assert rec["served_model"] is None and rec["served_model_reason"] == "not_reported"


def test_a_dispatched_turn_that_failed_with_no_usage_and_no_output_is_unconfirmed(monkeypatch):
    got, rec, _ = _drive(monkeypatch, [_result(model=None, usage=None, text="boom", error=True)], status="failed")
    assert got == "failed" and "usage" not in rec
    assert rec["served_model"] is None and rec["served_model_reason"] == "unconfirmed"


def test_a_failed_turn_that_named_a_model_keeps_it(monkeypatch):
    _, rec, _ = _drive(monkeypatch, [_result(model="gpt-5.4", usage=None, text="boom", error=True)], status="failed")
    assert rec["served_model"] == "openai/gpt-5.4" and rec["served_model_reason"] is None


@pytest.mark.parametrize("events,status", [
    ([{"type": "assistant", "message": {"content": [{"type": "text", "text": "an answer"}]}}, _result(usage=None)], "completed"),
    ([_result(usage=None, text="boom", error=True)], "failed"),
    ([_result(usage=USAGE)], "completed"),
    ([{"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "hmm"}]}}], "incomplete"),
])
def test_the_reason_before_the_turn_is_closed_is_the_one_the_stored_response_carries(events, status):
    """The last message is still open (not in `output`) when the card is stamped; complete() closes it afterwards."""
    tr = gw._RespTranslator("resp_c", "gpt-5.4", None, True, 0.0)
    for ev in events:
        tr.feed(ev)
    before = tr.served_model_reason(status)
    tr.complete(status, [])
    assert before == tr._response_obj(status)["served_model_reason"]


# ── a turn adopted from a replica that died settles through its own path ──────────────────────────────────────

class _Store:
    """The control store an adopted turn takes its lease from: always admitted, nothing persisted."""
    def enabled(self):
        return True

    async def lease_admit(self, *a, **k):
        return {"fence": 7}

    async def resp_get_cursor(self, *a, **k):
        return 0

    async def resp_set_cursor(self, *a, **k):
        return None

    async def lease_renew(self, *a, **k):
        return {"held": True, "owner": "resp_adopt"}

    async def lease_still_held(self, *a, **k):
        return True

    async def lease_release(self, *a, **k):
        return None


def _adopt(monkeypatch, events, status="done", session=None, stored=None):
    polls = iter([{"done": False, "events": [], "n_total": 0},                  # the probe: still running
                  {"done": True, "status": status, "events": events, "n_total": len(events)}])
    finalized: list[dict] = []

    async def sandbox_json(path, sid, method="POST", body=None, params=None, **k):
        return next(polls)

    async def nothing(*a, **k):
        return None

    async def false(*a, **k):
        return False

    async def resp_get(rid):
        return {"created_at": 100.0}

    async def empty(*a, **k):
        return []

    async def trace_flush(tr, s):
        return True

    async def resp_put(_rid, rec, *a, **k):
        (stored if stored is not None else []).append(rec)

    async def trace_finalize(sid, rec):
        finalized.append(dict(rec))

    monkeypatch.setattr(gw, "POOL_ENDPOINT", "http://runner")
    monkeypatch.setattr(gw, "control_store", _Store())
    monkeypatch.setattr(gw, "RESP_POLL_S", 0)
    monkeypatch.setattr(gw, "_prefix_from_vertex", lambda sid, v: "traces/hsessT")
    for name, fn in (("_sandbox_json", sandbox_json), ("_turn_cancelled", false), ("_resp_get", resp_get),
                     ("_vertex_upsert", nothing), ("_browser_close", nothing), ("_collect_produced", empty),
                     ("_checkpoint", nothing), ("_replay_output_from_trace", empty), ("_resp_put", resp_put),
                     ("_trace_flush", trace_flush), ("_trace_finalize", trace_finalize)):
        monkeypatch.setattr(gw, name, fn)
    monkeypatch.setattr(gw, "_bus_publish", lambda *a: None)
    v = {"runner_turn_id": "rt1", "running_response_id": "resp_adopt", "member_id": "m", "harness_id": "h", **(session or {})}
    assert asyncio.run(gw._adopt_orphan_turn("hsessT", "org.a", v)) is True
    assert len(finalized) == 1
    return finalized[0]


def test_an_adopted_turn_stamps_its_served_model_on_the_record(monkeypatch):
    rec = _adopt(monkeypatch, [_result(model="gpt-5.4-mini,openai/gpt-5.4")])
    assert rec["served_model"] == "openai/gpt-5.4-mini,openai/gpt-5.4" and rec["served_model_reason"] is None


def test_an_adopted_turn_with_usage_and_no_model_is_not_reported(monkeypatch):
    rec = _adopt(monkeypatch, [_result(model=None)])
    assert rec["served_model"] is None and rec["served_model_reason"] == "not_reported"


def test_an_adopted_turn_with_no_usage_still_gets_a_reason(monkeypatch):
    """The usage branch above the stamp is skipped here; the reason is set all the same."""
    rec = _adopt(monkeypatch, [_result(model=None, usage=None, text="boom", error=True)], status="failed")
    assert "usage" not in rec
    assert rec["served_model"] is None and rec["served_model_reason"] == "unconfirmed"


def test_an_adopted_turn_names_the_provider_of_the_key_it_was_started_on(monkeypatch):
    async def keys():
        return [{"name": "one", "provider": "vercel"}, {"name": "two", "provider": "openrouter"}]

    async def down():
        raise RuntimeError("the store is down")
    for read, name, want in ((keys, "integration:two", {"provider": "openrouter"}), (keys, "integration:gone", None),
                             (keys, "", None), (down, "integration:two", None)):         # not known: not said, and the turn still settles
        stored: list = []
        monkeypatch.setattr(gw, "_integrations_doc", read)
        _adopt(monkeypatch, [_result(model="m")], session={"last_connection": name}, stored=stored)
        assert stored and stored[-1].get("ran_on") == want, name


# ── what is stored: the card `_trace_finalize` writes from that record ────────────────────────────────────────

@pytest.mark.parametrize("served,reason", [("openai/gpt-5.4,openai/gpt-5.4-mini", None), (None, "not_reported"),
                                           (None, "unconfirmed"), (None, "no_model_call")])
def test_the_card_the_trace_finalize_writes_holds_both_values(served, reason):
    sid = "hsess_card"
    gw._session_trace[sid] = {"prefix": f"traces/{sid}", "org": ORG, "billing_org": ORG, "member": "me@local",
                              "harness_id": "h", "harness_name": "h", "workspace": "", "since": 0, "seq": 0,
                              "count": 0, "last_ms": 0}
    rec = {"user_text": "hi", "status": "done", "backend": "claude", "model": "gpt-5.4",
           "served_model": served, "served_model_reason": reason}
    asyncio.run(gw._trace_finalize(sid, rec))
    card = asyncio.run(gw._prior_manifest(gw._session_trace[sid]["prefix"]))
    assert card["served_model"] == served and card["served_model_reason"] == reason
