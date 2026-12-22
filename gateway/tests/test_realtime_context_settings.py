"""What a setup on the realtime base says of its model's context (Realtime Harness 0.4.8 and 0.4.9), and the voice wire
of those releases.

  when_context_is_full: exactly "end_call" (the harness's default: nothing is dropped, and a call whose context is full
      ends with reason context_full) or "drop_oldest" (the harness drops the oldest of the conversation and goes on)
  context_window_tokens (0 or more, 0 is none), context_reserve_percent and context_target_percent (1 to 99, the target
      at most 100 minus the reserve, each read as the harness's default, 20 and 60, when the setup gives none)

Each is taken on a harness write in snake_case or camelCase, stored on the setup, shown on its read in camelCase (on the
realtime base only), kept when a write leaves it out and removed by null; anything else, or any value on another base,
is refused 422 naming the field. A call's set-up sends each in its harness block only when the setup gives it, and a
typed turn on the setup is handed the same (the runner's turn body, `realtime_context`), so a setup that gives none is
placed and run exactly as before.

And the wire: a call that ended because its context was full says so (rt_end_reason context_full), what a drop_oldest
call dropped is handed on whole (realtime.context.dropped), and a session the harness answers 410 session_expired for is
one it no longer holds, as for 404.
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402
import test_realtime_routes as routes  # noqa: E402
from test_realtime_routes import ORG, T0, _typed_session, w  # noqa: E402,F401

rp = gw.realtime_plane
H = {"x-harness-internal": "test-internal-key", "x-harness-org": "org.context", "x-harness-member": "t@example.com"}
FULL, WINDOW = "when_context_is_full", "context_window_tokens"
RESERVE, TARGET = "context_reserve_percent", "context_target_percent"
SHOWN = {FULL: "whenContextIsFull", WINDOW: "contextWindowTokens", RESERVE: "contextReservePercent",
         TARGET: "contextTargetPercent"}


@pytest.fixture(scope="module")
def client():
    with TestClient(gw.app) as c:
        yield c


def _setup(client, base="realtime", **fields) -> str:
    r = client.post("/v1/harnesses", json={"name": "Ava", "base": base, **fields}, headers=H)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def _read(client, hid) -> dict:
    return client.get(f"/v1/harnesses/{hid}", headers=H).json()


def _put(client, hid, **fields):
    return client.put(f"/v1/harnesses/{hid}", json={"name": "Ava", "base": "realtime", **fields}, headers=H)


def _post(client, base="realtime", **fields):
    return client.post("/v1/harnesses", json={"name": "A", "base": base, **fields}, headers=H)


def _settings(read: dict) -> dict:
    return {f: read.get(shown) for f, shown in SHOWN.items()}


# ── the setup: taken, stored, shown, kept, removed ───────────────────────────────────────────────
def test_a_setup_that_gives_none_reads_none_and_another_base_shows_none_of_them(client):
    read = _read(client, _setup(client))
    assert set(SHOWN.values()) <= set(read) and _settings(read) == dict.fromkeys(SHOWN)
    other = _read(client, _setup(client, base="claude-code"))
    assert not set(SHOWN.values()) & set(other)


def test_all_four_are_stored_and_shown_in_either_spelling(client):
    hid = _setup(client, when_context_is_full="drop_oldest", contextWindowTokens=128_000, context_reserve_percent=25,
                 contextTargetPercent=50)
    assert _settings(_read(client, hid)) == {FULL: "drop_oldest", WINDOW: 128_000, RESERVE: 25, TARGET: 50}
    assert isinstance(_read(client, hid)["contextWindowTokens"], int)


def test_when_context_is_full_is_changed_kept_and_removed(client):
    hid = _setup(client, when_context_is_full="end_call")
    assert _put(client, hid, whenContextIsFull="drop_oldest").status_code == 200
    assert _read(client, hid)["whenContextIsFull"] == "drop_oldest"
    assert _put(client, hid, system_prompt="You are Ava, still.").status_code == 200
    assert _read(client, hid)["whenContextIsFull"] == "drop_oldest"                      # kept
    assert _put(client, hid, when_context_is_full=None).status_code == 200
    assert _read(client, hid)["whenContextIsFull"] is None                               # removed


@pytest.mark.parametrize("value", ["End_Call", "END_CALL", "drop", "truncate", "", 1, True, ["end_call"],
                                   {"v": "end_call"}])
def test_when_context_is_full_is_exactly_one_of_the_two(client, value):
    r = _post(client, when_context_is_full=value)
    assert r.status_code == 422 and r.json()["error"]["param"] == FULL, (value, r.text)
    said = r.json()["error"]["message"]
    assert said == rp.CONTEXT_FULL_SAID and "end_call" in said and "drop_oldest" in said


def test_a_size_is_changed_kept_and_removed_and_zero_is_none(client):
    hid = _setup(client, context_window_tokens=128_000)
    assert _put(client, hid, contextWindowTokens=32_000).status_code == 200
    assert _read(client, hid)["contextWindowTokens"] == 32_000
    assert _put(client, hid, system_prompt="still").status_code == 200
    assert _read(client, hid)["contextWindowTokens"] == 32_000                           # kept
    assert _put(client, hid, context_window_tokens=0).status_code == 200
    assert _read(client, hid)["contextWindowTokens"] is None                             # 0: none
    assert _put(client, hid, context_window_tokens=8_192).status_code == 200
    assert _put(client, hid, context_window_tokens=None).status_code == 200
    assert _read(client, hid)["contextWindowTokens"] is None                             # removed


@pytest.mark.parametrize("value", [-1, -128_000, 1.5, 128_000.0, "128000", "", True, False, [8_192], {"tokens": 1}])
def test_a_window_is_a_whole_number_of_zero_or_more(client, value):
    r = _post(client, context_window_tokens=value)
    assert r.status_code == 422 and r.json()["error"]["param"] == WINDOW, (value, r.text)
    assert r.json()["error"]["message"] == rp.context_size_said(WINDOW)


@pytest.mark.parametrize("field", [RESERVE, TARGET])
@pytest.mark.parametrize("value", [0, -1, 100, 150, 20.0, 2.5, "20", "", True, False, [20], {"p": 20}])
def test_a_percent_is_a_whole_number_from_1_to_99(client, field, value):
    r = _post(client, **{field: value})
    assert r.status_code == 422 and r.json()["error"]["param"] == field, (value, r.text)
    assert r.json()["error"]["message"] == rp.context_size_said(field) == f"{field} is a whole number from 1 to 99."


@pytest.mark.parametrize("fields, ok", [
    ({RESERVE: 40, TARGET: 60}, True), ({RESERVE: 41, TARGET: 60}, False), ({RESERVE: 1, TARGET: 99}, True),
    ({RESERVE: 99, TARGET: 1}, True), ({RESERVE: 50, TARGET: 51}, False),
    ({TARGET: 80}, True), ({TARGET: 81}, False),               # the reserve unset: its default, 20
    ({RESERVE: 40}, True), ({RESERVE: 41}, False),             # the target unset: its default, 60
    ({RESERVE: None, TARGET: 80}, True), ({RESERVE: 30, TARGET: None}, True)])
def test_the_target_is_at_most_100_minus_the_reserve_each_its_default_when_unset(client, fields, ok):
    r = _post(client, **fields)
    if ok:
        assert r.status_code in (200, 201), (fields, r.text)
        return
    err = r.json()["error"]
    assert r.status_code == 422 and err["param"] == (TARGET if TARGET in fields else RESERVE), (fields, r.text)
    reserve = fields.get(RESERVE) or 20
    assert err["message"] == rp.CONTEXT_PAIR_SAID.format(reserve=reserve, most=100 - reserve)


def test_an_update_is_checked_against_what_the_setup_keeps_and_a_refused_one_changes_nothing(client):
    hid = _setup(client, context_reserve_percent=40)                       # with the target's default, 60: 100
    r = _put(client, hid, context_target_percent=61)                       # 40 + 61: refused, the reserve kept is 40
    assert r.status_code == 422 and r.json()["error"]["param"] == TARGET
    assert _read(client, hid)["contextTargetPercent"] is None
    assert _put(client, hid, context_target_percent=50).status_code == 200
    r = _put(client, hid, context_reserve_percent=51)                      # 51 + the kept 50: refused, naming the reserve
    assert r.status_code == 422 and r.json()["error"]["param"] == RESERVE
    assert _put(client, hid, context_reserve_percent=10, context_target_percent=90).status_code == 200
    r = _put(client, hid, context_reserve_percent=None)                    # removed: the default 20 with the kept 90
    assert r.status_code == 422 and r.json()["error"]["param"] == RESERVE
    assert _settings(_read(client, hid))[RESERVE] == 10
    r = _put(client, hid, when_context_is_full="sometimes", context_window_tokens=64_000)
    assert r.status_code == 422 and _settings(_read(client, hid))[WINDOW] is None       # nothing of it written
    assert _put(client, hid, context_reserve_percent=None, context_target_percent=None).status_code == 200
    assert (_settings(_read(client, hid))[RESERVE], _settings(_read(client, hid))[TARGET]) == (None, None)


@pytest.mark.parametrize("field, value", [(FULL, "end_call"), (WINDOW, 128_000), (RESERVE, 30), (TARGET, 30)])
def test_only_the_realtime_base_takes_one_and_null_is_refused_nowhere(client, field, value):
    said = rp.CONTEXT_FULL_NOT_HERE if field == FULL else rp.CONTEXT_SIZES_NOT_HERE.format(field=field)
    r = _post(client, base="claude-code", **{field: value})
    assert r.status_code == 422 and r.json()["error"]["param"] == field and r.json()["error"]["message"] == said
    r = _post(client, base="claude-code", **{field: None})
    assert r.status_code in (200, 201) and SHOWN[field] not in r.json(), r.text


def test_every_one_is_versioned_and_a_kept_value_reads_as_itself_or_none():
    for field in SHOWN:
        assert field in gw._HARNESS_VERSIONED
    assert rp.context_full_of({}) == "" and rp.context_full_of({FULL: "end_call"}) == "end_call"
    assert rp.context_full_of({FULL: "garbage"}) == ""
    assert rp.context_sizes_of({RESERVE: "20", TARGET: "60", WINDOW: "128000"}) == {RESERVE: 20, TARGET: 60,
                                                                                     WINDOW: 128_000}
    for bad in ("", "0", "100", "-5", "1.5", "x", None):
        assert rp.context_sizes_of({RESERVE: bad, TARGET: bad}) == {}
    assert rp.context_sizes_of({WINDOW: "0"}) == {}
    spec = rp.CallSpec("i", [], "marin", 5)
    assert spec.when_context_is_full == "" and spec.context_sizes == ()


# ── a call's set-up ──────────────────────────────────────────────────────────────────────────────
KEPT = {FULL: "drop_oldest", WINDOW: "32000", RESERVE: "25", TARGET: "50"}         # as the record keeps them
SENT = {FULL: "drop_oldest", WINDOW: 32_000, RESERVE: 25, TARGET: 50}


def test_a_call_is_placed_with_what_the_setup_gives_and_nothing_else_of_its_set_up_changes(w):
    w.create()
    plain = w.rth.body()
    assert not set(SHOWN) & set(plain["harness"]) and "max_call_minutes" in plain["harness"]     # none: none sent
    w.graph["chrn_a"].update(KEPT)
    w.create()
    given = w.rth.body()
    assert {k: given["harness"].pop(k) for k in SHOWN} == SENT
    for body in (plain, given):
        body.pop("upstream", None)
        for s in body["harness"]["mcp_servers"]:          # each call's own credential for its tools
            s.pop("headers", None), s.pop("url", None)
    assert given == plain
    w.graph["chrn_a"].update({WINDOW: "", RESERVE: "", TARGET: "", FULL: "end_call"})
    w.create()
    assert {k: v for k, v in w.rth.body()["harness"].items() if k in SHOWN} == {FULL: "end_call"}


# ── a typed turn on the setup ────────────────────────────────────────────────────────────────────
def _typed_turn_body(w, monkeypatch, backend="realtime", hid="chrn_a") -> dict:
    """Run `_resp_execute` for a typed turn on `hid` with the world's edges stubbed, and return the body it handed the
    runner's /turn (test_realtime_routes' typed-turn test, the same path)."""
    sid = _typed_session(w, hid=hid)
    sent: dict = {}

    async def runner(path, sid, method="POST", body=None, **kw):
        if path == "/turn":
            sent.setdefault("body", body)
            return {"turn_id": "t1", "status": "running"}
        if path.startswith("/turn/"):
            return {"done": True, "status": "done", "n_total": 1,
                    "events": [{"type": "result", "subtype": "success", "result": "Done."}]}
        return {}

    async def nothing(*a, **kw):
        return None

    async def none_of_them(*a, **kw):
        return []

    async def no(*a, **kw):
        return False

    async def yes(*a, **kw):
        return True

    async def plugins(*a, **kw):
        return ([], [], [], [], [])

    async def env(*a, **kw):
        return ({}, [])

    async def memory(*a, **kw):
        return ("", {}, 0)

    async def mapped(backend_, model):
        return {"name": "Azure OpenAI", "provider": "azure-foundry", "backend": backend_,
                "base_url": "https://voice-res.openai.azure.com/openai/v1", "api_key": routes.AZURE_KEY}
    for name, fn in (("_sandbox_json", runner), ("_hydrate", nothing), ("_harness_plugins", plugins),
                     ("_harness_env", env), ("_harness_plug_types", none_of_them), ("_memories_turn_start", memory),
                     ("_memories_person_begin", nothing), ("_image_auth", nothing), ("_mapped_integration_conn", mapped),
                     ("_auth_from_conn", lambda *a, **kw: {"token": "t", "base_url": "https://voice-res.openai.azure.com"}),
                     ("_turn_cancelled", no), ("_collect_produced", none_of_them), ("_checkpoint", nothing),
                     ("_trace_finalize", nothing), ("_browser_close", nothing), ("_recover_trace_cursor", nothing),
                     ("_trace_flush", yes), ("_memories_observe", nothing), ("_memories_note_kept", nothing),
                     ("_write_running_card", nothing)):
        monkeypatch.setattr(gw, name, fn)
    monkeypatch.setattr(gw, "RESP_POLL_S", 0)
    tr = gw._RespTranslator("resp_" + "8" * 32, "gpt-realtime-2.1", None, True, T0)

    async def go():
        return await gw._resp_execute(tr, org=ORG, member="ana@example.com", sid=sid, backend=backend, chain=[],
                                      prompt="Sum it up.", files_in=[], resume=None, model_req="gpt-realtime-2.1",
                                      harness_id=hid, hv=w.graph[hid], emit=lambda ev: asyncio.sleep(0),
                                      user_text="Sum it up.")
    status, _, rec = asyncio.run(go())
    assert status == "completed", rec.get("tried")
    return sent["body"]


def test_a_typed_turn_on_the_setup_is_handed_what_its_calls_are_placed_with(w, monkeypatch):
    w.graph["chrn_a"].update(KEPT)
    assert _typed_turn_body(w, monkeypatch)["realtime_context"] == SENT


def test_a_typed_turn_is_handed_only_what_the_setup_gives(w, monkeypatch):
    w.graph["chrn_a"].update({FULL: "end_call", RESERVE: "30"})
    assert _typed_turn_body(w, monkeypatch)["realtime_context"] == {FULL: "end_call", RESERVE: 30}


def test_a_typed_turn_on_a_setup_that_gives_none_and_a_turn_on_another_base_are_handed_none(w, monkeypatch):
    assert _typed_turn_body(w, monkeypatch)["realtime_context"] is None
    w.graph["chrn_code"].update(KEPT)            # a record that holds them on another base hands none on
    assert _typed_turn_body(w, monkeypatch, backend="claude", hid="chrn_code")["realtime_context"] is None


# ── the wire (Realtime Harness 0.4.8 and 0.4.9) ─────────────────────────────────────────────────
def test_a_call_whose_context_was_full_ends_with_that_reason(w):
    """0.4.8: under end_call (its default), a call whose context is full ends; the session's end reason says so, not the
    `ended` this gateway says for a reason it does not know."""
    out = w.create()
    w.harness_call(out)["events"] = [
        {"type": "realtime.session.live", "sequence_number": 0, "voice": "marin"},
        {"type": "error", "sequence_number": 1, "error": {"type": "invalid_request_error", "code": "context_full",
                                                          "message": "The conversation no longer fits the model."}},
        {"type": "realtime.session.ended", "sequence_number": 2, "reason": "context_full"}]
    w.harness_call(out)["status"] = "ended"
    asyncio.run(gw.REALTIME.follow(out["call_id"]))
    assert w.graph[out["call_id"]]["rt_end_reason"] == "context_full"
    assert rp.HARNESS_END_REASON["context_full"] == "context_full"


def test_what_a_call_dropped_is_handed_on_whole():
    # as the Realtime Harness 0.4.9 says it: numbers only, never what was dropped
    dropped = {"type": "realtime.context.dropped", "sequence_number": 41, "session_id": "hsess_rth",
               "context": "conversation", "trigger": "window", "items": 6, "freed_tokens_est": 9_412,
               "window_tokens": 128_000, "window_from": "harness", "read_tokens": 104_000, "estimate_tokens": 76_000,
               "placed_items": 2}
    cs = rp.CallStream("hsess_s", "hrrt_c", rp.MODEL)
    (out,) = cs.feed(dropped)
    assert out["type"] == "realtime.context.dropped" and out["session_id"] == "hsess_s"
    assert {k: v for k, v in out.items() if k not in ("sequence_number", "session_id")} == \
           {k: v for k, v in dropped.items() if k not in ("sequence_number", "session_id")}


def test_a_session_the_harness_no_longer_holds_is_gone_whether_it_says_410_or_404(monkeypatch):
    """0.4.8: a finished session past its retention is answered 410 session_expired. Read as 404 (gone, never asked
    again), not as a harness that could not be reached; and its record, unreadable, bills by the clock."""
    for status in (410, 404):
        def handle(r: httpx.Request) -> httpx.Response:
            return httpx.Response(status, json={"error": {"code": "session_expired" if status == 410
                                                          else "session_not_found"}})
        monkeypatch.setattr(rp, "transport", httpx.MockTransport(handle))
        h = rp.HarnessRealtime(None, key=lambda: "k", upstream=lambda _s: ("", ""), base="https://rth.internal",
                               public="https://p")

        async def read():
            async for _ev in h.events({"session": "hsess_1"}):
                pass
        with pytest.raises(rp.ProviderError) as e:
            asyncio.run(read())
        assert e.value.status == 404, status
        assert asyncio.run(h._session({"session": "hsess_1"})) is None
