"""A provider's refusal of the instance's own key is read where it happens, at the door the agent's model calls
pass through, and the turn stops on it and says it at the top.

A hosted customer's scheduled runs failed for a week on a TokenRouter key that answered 403 to every call. Each task's
error was the runner's reading of what the agent printed ("The model provider refused the request (403: Forbidden.)"),
named the provider by its wiring's id ("Your tokenrouter key"), and said nothing of what to do. An agent that retried,
stopped quietly or answered in its own words left less. What these pin:
  the door reads the provider's own error body and classifies it from the status and the provider's code, not a CLI's
  line: a refused key, an account with no credit, a refused model; a rate limit is not final and is not recorded;
  the refusal is recorded for the task without the connection's key, in this process and in the control store;
  a turn takes only a refusal on its own connection, of its own model, made after it started;
  the turn stops on it at once (the runner told to cancel) and fails with the refusal as its reason and detail, and the
  stream's error event carries that detail;
  an agent that ended before the loop saw it (failed in its own words, or "completed" with nothing from the model) still
  fails with it; one that answered, or a refusal of another model, is left as it was;
  the agent gets the provider's answer exactly as it came;
  the runner's line is read better too: 402, an empty account's sentence and a credit body under the first line.
"""
import asyncio
import json
import os
import pathlib
import sys
import time

import httpx
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402

KEY = "sk-own-0123456789abcdefghijklmnop"
ORG = "org_refused"
MODEL = "claude-opus-5.5"


# ── the provider's own words ───────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("body,said", [
    (b'{"error":{"message":"Forbidden. (request id: 2026112813)","type":"new_api_error"}}',
     "new_api_error: Forbidden. (request id: 2026112813)"),
    (b'{"error":{"message":"You exceeded your current quota","type":"insufficient_quota","code":"insufficient_quota"}}',
     "insufficient_quota: You exceeded your current quota"),
    (b'{"type":"error","error":{"type":"invalid_request_error","message":"Your credit balance is too low to access the API."}}',
     "invalid_request_error: Your credit balance is too low to access the API."),
    (b'[{"error":{"code":403,"message":"Permission denied","status":"PERMISSION_DENIED"}}]', "403: Permission denied"),
    (b'{"message":"Insufficient credits"}', "Insufficient credits"),
    (b"Forbidden", "Forbidden"),
    (b"", ""),
])
def test_the_providers_words_are_read_from_its_own_body(body, said):
    assert gw._provider_error_said(body) == said


# ── what no retry can change ──────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("status,said,kind", [
    (403, "new_api_error: Forbidden. (request id: 1)", "refused"),
    (401, "invalid_api_key: Incorrect API key provided", "refused"),
    (402, "Insufficient credits", "quota"),
    (403, "insufficient_user_quota: Your account quota is running low ($0.00)", "quota"),   # TokenRouter's member cap
    (429, "insufficient_quota: You exceeded your current quota", "quota"),
    (400, "invalid_request_error: Your credit balance is too low to access the API.", "quota"),
    (404, "model_not_found: The model `gpt-9` does not exist", "model"),
    (403, "your key is not allowed to use model claude-opus-5", "model"),
    (429, "rate_limit_exceeded: Rate limit reached, try again in 20s", ""),   # passes on its own: not recorded
    (403, "rate limit exceeded for this key", ""),
    (400, "Unknown name \"store\": Cannot find field.", ""),
    (500, "upstream exploded", ""),
])
def test_a_final_refusal_is_read_from_the_status_and_the_providers_code(status, said, kind):
    assert gw._relay_refusal_kind(status, said) == kind


def _note(sid, status, body, monkeypatch, store):
    async def put(s, rec):
        if store is None:
            raise RuntimeError("store down")
        store[s] = rec
    monkeypatch.setattr(gw.control_store, "enabled", lambda: True)
    monkeypatch.setattr(gw.control_store, "refusal_put", put)
    return asyncio.run(gw._note_relay_refusal(sid, {"api_key": KEY}, "integration:TR", "tokenrouter", MODEL, status, body))


def test_a_refusal_is_recorded_for_the_task_without_the_key_here_and_in_the_control_store(monkeypatch):
    store: dict = {}
    body = json.dumps({"error": {"message": f"Incorrect API key provided: {KEY}", "code": "invalid_api_key"}}).encode()
    rec = _note("sess_rr1", 401, body, monkeypatch, store)
    assert rec["kind"] == "refused" and rec["status"] == 401 and rec["conn"] == "integration:TR" and rec["model"] == MODEL
    assert KEY not in rec["said"] and KEY[:12] not in rec["said"] and rec["said"].startswith("401: invalid_api_key")
    assert gw._relay_refusals["sess_rr1"] is rec and store["sess_rr1"] == rec


def test_a_rate_limit_is_not_recorded_and_a_store_that_fails_never_fails_the_call(monkeypatch):
    assert _note("sess_rr2", 429, b'{"error":{"message":"Rate limit reached, try again in 2s"}}', monkeypatch, {}) is None
    assert "sess_rr2" not in gw._relay_refusals
    before = gw._relay_refusal_counts.counts["unshared"]
    rec = _note("sess_rr3", 403, b"Forbidden", monkeypatch, None)
    assert rec["kind"] == "refused" and gw._relay_refusal_counts.counts["unshared"] == before + 1


def test_the_control_store_keeps_the_refusal_for_another_process(monkeypatch, tmp_path):
    monkeypatch.setenv("HR_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(gw.control_store, "_cont", None)
    rec = {"at": 1.0, "kind": "quota", "status": 402, "provider": "tokenrouter", "conn": "c", "model": MODEL, "said": "402: x"}
    asyncio.run(gw.control_store.refusal_put("sess_rr_store", rec))
    assert asyncio.run(gw.control_store.refusal_get("sess_rr_store")) == rec
    assert asyncio.run(gw.control_store.refusal_get("sess_rr_none")) is None
    monkeypatch.setattr(gw.control_store, "_cont", None)


# ── which refusal is a turn's ─────────────────────────────────────────────────────────────────────────────────────────
def test_a_turn_takes_only_its_own_connection_and_model_since_it_started(monkeypatch):
    monkeypatch.setattr(gw.control_store, "enabled", lambda: False)
    since = time.time()
    gw._relay_refusals["sess_rr4"] = {"at": since + 1, "kind": "refused", "status": 403, "conn": "anthropic",
                                      "model": "anthropic/claude-opus-5.5", "said": "403: Forbidden."}

    def take(conn="anthropic", models=(MODEL,), at=since):
        return asyncio.run(gw._turn_relay_refusal("sess_rr4", conn, models, at))
    assert take()["status"] == 403                                # an aggregator's vendor prefix is the same model
    assert take(conn="other") is None                             # another connection's
    assert take(models=("claude-haiku-4.5",)) is None             # a side call to another model is not the turn's
    assert take(at=since + 5) is None                             # an earlier turn's (a key fixed since)


# ── the turn stops on it and says it ─────────────────────────────────────────────────────────────────────────────────
class _Refused:
    """A runner whose agent's model call the provider refuses: the door records the refusal as the turn starts (or as
    the agent ends, `when="end"`), and the agent goes on working (retrying) unless told to cancel."""

    def __init__(self, *, refusal=True, model=MODEL, end="running", answer="", when="start"):
        self.refusal, self.model, self.end, self.answer, self.when = refusal, model, end, answer, when
        self.cancels, self.polls = 0, 0

    def _recorded(self, sid):
        gw._relay_refusals[sid] = {"at": time.time(), "kind": "refused", "status": 403, "conn": "anthropic",
                                   "provider": "anthropic", "model": self.model,
                                   "said": "403: new_api_error: Forbidden. (request id: 1)"}

    async def __call__(self, path, sid, method="POST", body=None, **kw):
        if path == "/turn":
            if self.refusal and self.when == "start":
                self._recorded(sid)
            return {"turn_id": "t1", "status": "running"}
        if path.endswith("/cancel"):
            self.cancels += 1
            return {}
        if path.startswith("/turn/"):
            self.polls += 1
            if self.refusal and self.when == "end":
                self._recorded(sid)
            if self.end == "running" and self.polls < 50:
                return {"done": False, "status": "running", "events": [], "n_total": 0}
            if self.end == "completed":
                evs = ([{"type": "assistant", "message": {"content": [{"type": "text", "text": self.answer}]}}]
                       if self.answer else [])
                return {"done": True, "status": "done", "events": evs, "n_total": len(evs)}
            return {"done": True, "status": "failed", "error": "The model provider refused the request (403)",
                    "events": [], "n_total": 0}
        return {}


def _turn(monkeypatch, sid, runner):
    async def _nothing(*a, **kw):
        return None

    async def _get_connection(org, name):
        return ({"name": "anthropic", "provider": "anthropic", "base_url": "https://api.anthropic.example/v1",
                 "api_key": KEY}, "tenant-1")

    async def _plugins(*a, **kw):
        return ([], [], [], [], [])

    async def _env(*a, **kw):
        return ({}, [])

    async def _false(*a, **kw):
        return False

    async def _empty(*a, **kw):
        return []

    async def _flushed(tr, s):
        return True
    for name, fn in (("_sandbox_json", runner), ("_vertex_get", _nothing), ("_vertex_upsert", _nothing),
                     ("_hydrate", _nothing), ("_harness_plugins", _plugins), ("_harness_env", _env),
                     ("_image_auth", _nothing), ("_get_connection", _get_connection),
                     ("_auth_from_conn", lambda *a, **kw: {"token": "t", "base_url": "https://gw.test/v1/llm"}),
                     ("_turn_cancelled", _false), ("_collect_produced", _empty), ("_blob_put", _nothing),
                     ("_checkpoint", _nothing), ("_trace_finalize", _nothing), ("_browser_close", _nothing),
                     ("_recover_trace_cursor", _nothing), ("_trace_flush", _flushed),
                     # the turn runs on the chain's connection: no model mapping another test left behind stands first
                     ("_mapped_integration_conn", _nothing)):
        monkeypatch.setattr(gw, name, fn)
    monkeypatch.setattr(gw, "RESP_POLL_S", 0)
    monkeypatch.setattr(gw.control_store, "enabled", lambda: False)
    gw._relay_refusals.pop(sid, None)
    tr = gw._RespTranslator("resp_" + sid, MODEL, None, True, time.time())
    status, _produced, rec = asyncio.run(gw._resp_execute(
        tr, org=ORG, member="me@local", sid=sid, backend="claude", chain=["anthropic"], prompt="hi", files_in=[],
        resume=None, emit=lambda ev: asyncio.sleep(0), model_req=MODEL))
    return status, rec, tr


def test_the_turn_stops_on_the_refusal_and_says_it_at_the_top(monkeypatch):
    runner = _Refused()
    status, rec, tr = _turn(monkeypatch, "sess_rr6", runner)
    assert status == "failed" and runner.cancels == 1 and runner.polls <= 1, "stopped at once, not after the agent's retries"
    assert rec["error_message"] == ("Your Anthropic key was refused: 403: new_api_error: Forbidden. (request id: 1). "
                                    "Check this key with Anthropic, or replace or remove it under Bring Your Own Key.")
    assert rec["provider_failure"] == {"reason": "provider_key_refused", "retryable": False, "provider": "Anthropic",
                                       "connection": "anthropic", "status": 403, "model": MODEL}
    evs = gw._fail_events(tr, rec)
    err = next(e for e in evs if e["type"] == "error")
    assert err["code"] == "turn_failed" and err["detail"]["reason"] == "provider_key_refused", "the stream says why too"
    assert tr.error["detail"]["status"] == 403 and tr.error["message"] == rec["error_message"]


def test_an_agent_that_ended_before_the_loop_saw_the_refusal_still_fails_with_it(monkeypatch):
    runner = _Refused(end="completed", when="end")
    status, rec, _tr = _turn(monkeypatch, "sess_rr7", runner)
    assert runner.cancels == 0, "the agent had ended: nothing to stop"
    assert status == "failed" and rec["provider_failure"]["reason"] == "provider_key_refused"
    assert rec["error_message"].startswith("Your Anthropic key was refused: 403: new_api_error: Forbidden.")
    status, rec, _tr = _turn(monkeypatch, "sess_rr7b", _Refused(end="failed", when="end"))
    assert status == "failed" and "new_api_error: Forbidden." in rec["error_message"]
    assert rec["provider_failure"]["status"] == 403


def test_an_answer_or_another_models_refusal_is_left_as_it_was(monkeypatch):
    status, _rec, _tr = _turn(monkeypatch, "sess_rr8", _Refused(end="completed", answer="done", when="end"))
    assert status == "completed", "the model answered after all: the agent's account stands"
    runner = _Refused(model="claude-haiku-4.5", end="completed", answer="done")
    status, _rec, _tr = _turn(monkeypatch, "sess_rr8b", runner)
    assert status == "completed" and runner.cancels == 0, "a side call's refusal is not the turn's"
    status, rec, _tr = _turn(monkeypatch, "sess_rr9", _Refused(refusal=False, end="failed"))
    assert status == "failed" and "relay_refusal" not in rec
    assert rec["error_message"].startswith("Your Anthropic key was refused: The model provider refused the request (403)")


# ── through the door itself ───────────────────────────────────────────────────────────────────────────────────────────
def _brokered_403(monkeypatch, path="/v1/llm/v1/chat/completions"):
    body = json.dumps({"error": {"message": f"Forbidden. key {KEY} (request id: 9)", "type": "new_api_error"}}).encode()
    conn = {"name": "integration:TR", "provider": "tokenrouter", "api_key": KEY, "base_url": "https://up.test/v1"}

    async def resolve(name, org):
        return gw._with_provider_base(dict(conn))

    async def vertex_get(sid):
        return {}

    def handler(req):
        return httpx.Response(403, stream=httpx.ByteStream(body), headers={"content-type": "application/json"})
    monkeypatch.setattr(gw, "INTERNAL_KEY", "k-test-internal-key")
    monkeypatch.setattr(gw, "_broker_resolve", resolve)
    monkeypatch.setattr(gw, "_vertex_get", vertex_get)
    monkeypatch.setattr(gw, "_relay_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(gw.control_store, "enabled", lambda: False)
    cred = gw._mint_turn_cred("sess-door", "integration:TR", "")
    gw._relay_refusals.pop("sess-door", None)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gw.app), base_url="http://gw.test") as c:
            return await c.post(path, headers={"authorization": f"Bearer {cred}"},
                                json={"model": "deepseek/deepseek-v4.1-flash",
                                      "messages": [{"role": "user", "content": "hi"}]})
    return asyncio.run(run()), body


def test_the_door_hands_the_agent_the_providers_answer_and_records_it_for_the_task(monkeypatch):
    r, body = _brokered_403(monkeypatch)
    assert r.status_code == 403 and r.content == body, "the agent gets the provider's answer as it came"
    rec = gw._relay_refusals["sess-door"]
    assert (rec["kind"], rec["status"], rec["conn"], rec["model"]) == ("refused", 403, "integration:TR",
                                                                       "deepseek/deepseek-v4.1-flash")
    assert rec["said"].startswith("403: new_api_error: Forbidden.") and KEY not in rec["said"] and KEY[:10] not in rec["said"]


# ── the runner's line, read better (BC-001) ───────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("err,kind", [
    ("402: Insufficient credits", "quota"),
    ("Request failed with status code 402", "quota"),
    ("400: Your credit balance is too low to access the Anthropic API.", "quota"),
    ("Credit balance is too low", "quota"),
    ('Error code: 429\n{"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}}', "quota"),
    ('403 Forbidden\n{"error": {"code": "insufficient_user_quota"}}', "quota"),
    ("Error code: 429 - rate limit, try again in 20s", "rate_limit"),
    ("403: Forbidden.", "refused"),
    ("codex: compaction failed\n429 insufficient_quota further down", ""),   # a diagnostic below never makes a refusal
])
def test_the_runners_line_covers_402_an_empty_accounts_sentence_and_a_body_under_it(err, kind):
    assert gw._provider_failure_kind(err) == kind


def test_a_provider_is_said_by_the_name_a_person_knows_it_by():
    assert gw._provider_brand("tokenrouter") == "TokenRouter" and gw._provider_brand("openai-api") == "OpenAI"
    assert gw._provider_brand("azure-foundry") == "Azure OpenAI"                 # as ui/src/lib/providers.ts names it
    assert gw._provider_brand("My DeepSeek") == "My DeepSeek" and gw._provider_brand("") == "your provider"


def test_the_key_never_reaches_the_message_when_the_provider_echoes_it():
    said = gw._refusal_message({"provider": "openai"}, gw._without_key(f"401 Incorrect API key provided: {KEY}", KEY))
    assert "key was refused" in said and KEY[:8] not in said and KEY[-8:] not in said
    assert gw._without_key("nothing of it here, sk-own", KEY) == "nothing of it here, sk-own"
    assert gw._without_key("x", "") == "x" and gw._without_key("", KEY) == ""
