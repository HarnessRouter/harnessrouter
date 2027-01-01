"""Question sets and richer questions, and a harness that never asks (UHP Tasks §3.2, #944).

A question may be a form of several; a question may take several options, a number, the person's own
words beside its options, an explanation under an option, and may be skipped. What an answer is checked
against is kept with the response; the harness reads every question, every answer by its label, and which
ones were skipped. A harness whose owner set `askUser: false` is autonomous: the runner is told so, and
serves it no question tool.
"""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402  (environment: conftest.py)

ORG = "org.forms"
FORM = {"kind": "form", "title": "A quick tour of every question type", "questions": [
    {"id": "q1", "kind": "choice", "prompt": "Which kind of project next?", "header": "Project",
     "options": [{"id": "writing", "label": "Writing", "description": "Docs, emails, essays"},
                 {"id": "design", "label": "Design", "description": "Mockups, posters, slides"}],
     "allow_other": True},
    {"id": "q2", "kind": "choice", "prompt": "Which formats do you use?", "multiple": True, "allow_other": True,
     "options": [{"id": "docs", "label": "Documents"}, {"id": "decks", "label": "Slide decks"},
                 {"id": "sheets", "label": "Spreadsheets"}]},
    {"id": "q3", "kind": "free_text", "prompt": "One task you wish took less time?",
     "placeholder": "e.g. summarizing long email threads every Monday"},
    {"id": "q4", "kind": "number", "prompt": "How detailed, from 1 to 10?", "min": 1, "max": 10, "step": 1},
]}


def _tr() -> gw._RespTranslator:
    return gw._RespTranslator("resp_f", "m", "resp_prev", True, 0.0, sid="hsessf")


def _asked(req: dict) -> tuple[dict, dict]:
    """The item a client reads and the record an answer is checked against, for a question the runner reported."""
    tr = _tr()
    tr.incomplete_reason = "input_required"
    tr.set_input_request(req)
    tr.complete("incomplete")
    return tr._response_obj("incomplete")["output"][-1], tr.pending_input()


def _prev(pend: dict) -> dict:
    return {"id": "resp_q", "status": "incomplete", "_org": ORG, "_session_id": "hsessf", "_pending_input": pend}


@pytest.fixture(autouse=True)
def _own_control_store(monkeypatch, tmp_path):
    import control_sqlite
    monkeypatch.setattr(gw.control_store, "_cont", control_sqlite.SqliteContainer(str(tmp_path / "control.db")))
    monkeypatch.setattr(gw.control_store, "enabled", lambda: True)


def _accept(pend: dict, stored: bool = True, **answer) -> dict:
    async def go():
        if stored:                       # as the question was read from it; a refused answer writes nothing
            assert await gw._resp_write("resp_q", _prev(pend))
        return await gw._input_response_accept(ORG, "resp_q", _prev(pend), {
            "type": "input_response", "input_request_id": pend["id"], **answer})
    return asyncio.run(go())


def _refused(pend: dict, **answer) -> HTTPException:
    with pytest.raises(HTTPException) as e:
        _accept(pend, stored=False, **answer)
    assert e.value.status_code == 422 and e.value.detail["code"] == "input_response_invalid", e.value.detail
    assert pend["state"] == "pending"          # the request stands for a better answer
    return e.value


# ── the question a client reads ──────────────────────────────────────────────────────────────────

def test_a_form_reads_as_one_item_with_every_question_and_its_fields():
    item, pend = _asked(FORM)
    assert item["type"] == "input_request" and item["kind"] == "form" and item["id"].startswith("inreq_")
    assert item["title"] == FORM["title"] and item["prompt"] == FORM["title"]
    assert [q["id"] for q in item["questions"]] == ["q1", "q2", "q3", "q4"]
    q1, q2, q3, q4 = item["questions"]
    assert q1["header"] == "Project" and q1["allow_other"] is True
    assert q1["options"][0] == {"id": "writing", "label": "Writing", "description": "Docs, emails, essays"}
    assert q2["multiple"] is True and q3["placeholder"].startswith("e.g.")
    assert (q4["kind"], q4["min"], q4["max"], q4["step"]) == ("number", 1, 10, 1)
    assert pend["spec"] == {k: v for k, v in item.items() if k not in ("id", "type", "status")}


def test_what_the_runner_reports_is_kept_to_the_fields_and_types_a_client_reads():
    item, _ = _asked({"kind": "choice", "prompt": "P", "multiple": "yes", "allow_other": 1, "min": 3,
                      "secret_sauce": "x", "header": "h" * 99,
                      "options": [{"id": "a", "label": "A", "description": 5}, {"label": "no id"}, "b"]})
    assert "multiple" not in item and "allow_other" not in item and "min" not in item and "secret_sauce" not in item
    assert item["header"] == "h" * 99 and item["options"] == [{"id": "a", "label": "A"}]     # whole
    one, _ = _asked({"kind": "form", "title": "T", "questions": [{"kind": "free_text", "prompt": "Only one?"},
                                                                  {"kind": "form", "prompt": "nested"}]})
    assert one["kind"] == "free_text" and one["prompt"] == "Only one?" and one["title"] == "T"   # a form of one is that one


def test_the_last_message_lists_every_question_for_a_client_that_reads_only_messages():
    text = gw._input_request_text(gw._ir_clean(FORM))
    assert text.splitlines()[0] == FORM["title"]
    assert "1. Which kind of project next?" in text and "- Design: Mockups, posters, slides (design)" in text and "4. How detailed" in text


# ── the answers, checked ─────────────────────────────────────────────────────────────────────────

def test_a_form_answered_with_labels_own_words_skips_and_a_number():
    _, pend = _asked(FORM)
    acc = _accept(pend, answers={"q1": "design", "q2": ["decks", "sheets", "Charts for the board"], "q4": "7"})
    by = {a["qid"]: a for a in acc["answers"]}
    assert by["q1"]["shown"] == "Design: Mockups, posters, slides" and by["q3"]["skipped"] is True and by["q4"]["value"] == 7
    assert by["q2"]["value"] == ["decks", "sheets", "Charts for the board"] and by["q2"]["own"] is True
    line = gw._answer_prompt(acc, None)
    assert line.splitlines()[0] == f'The person answered your questions "{FORM["title"]}":'
    assert '1. "Which kind of project next?": Design: Mockups, posters, slides' in line
    assert '2. "Which formats do you use?": Slide decks, Spreadsheets, (in their own words) "Charts for the board"' in line
    assert '3. "One task you wish took less time?": skipped' in line and '4. "How detailed, from 1 to 10?": 7' in line


def test_every_question_skipped_and_the_whole_set_answered_in_the_person_s_own_words():
    _, pend = _asked(FORM)
    acc = _accept(pend, answers={})
    assert all(a["skipped"] for a in acc["answers"]) and len(acc["answers"]) == 4
    _, pend = _asked(FORM)
    acc = _accept(pend, answer="Just make it short and about design.")
    assert "in their own words, not one by one: Just make it short" in gw._answer_prompt(acc, None)


@pytest.mark.parametrize("answers, field", [
    ({"q9": "x"}, "input.answers"),                         # no such question
    ({"q1": "nope", "q2": ["docs"]}, None),                 # not an option, but q1 allows own words: accepted below
    ({"q2": []}, "input.answers.q2"),                       # a multiple choice with nothing picked
    ({"q2": ["docs", "mine", "and mine"]}, "input.answers.q2"),   # two answers in own words
    ({"q4": 11}, "input.answers.q4"),                       # out of range
    ({"q4": "lots"}, "input.answers.q4"),                   # not a number
    ({"q3": "   "}, "input.answers.q3"),                    # empty text
])
def test_an_answer_that_fits_no_question_is_refused_and_the_form_stands(answers, field):
    _, pend = _asked(FORM)
    if field is None:
        assert _accept(pend, answers=answers)["answers"][0]["own"] is True
        return
    e = _refused(pend, answers=answers)
    assert e.detail["param"] == field


def test_a_form_needs_answers_or_the_person_s_words():
    _, pend = _asked(FORM)
    _refused(pend, answers="design")
    _refused(pend)


def test_a_single_question_skipped_with_null_and_one_without_an_answer_refused():
    _, pend = _asked({"kind": "choice", "prompt": "Which?", "options": [{"id": "a", "label": "A"},
                                                                          {"id": "b", "label": "B"}]})
    _refused(pend)                                  # no `answer` at all is malformed
    _refused(pend, answer="c")                      # no own words on this one
    acc = _accept(pend, answer=None)
    assert gw._answer_prompt(acc, None) == 'The person skipped your question "Which?", and left it to you.'


def test_a_single_multiple_choice_and_a_number_and_a_confirm_without_options():
    _, pend = _asked({"kind": "choice", "prompt": "Which?", "multiple": True,
                      "options": [{"id": "a", "label": "Apple"}, {"id": "b", "label": "Banana"}]})
    acc = _accept(pend, answer=["b", "a"])
    assert gw._answer_prompt(acc, None) == 'Answer to your question "Which?": Banana, Apple'
    _, pend = _asked({"kind": "number", "prompt": "How many?", "min": 0})
    _refused(pend, answer=-1)
    assert gw._answer_prompt(_accept(pend, answer=2.5), None) == 'Answer to your question "How many?": 2.5'
    _, pend = _asked({"kind": "confirm", "prompt": "Delete it?"})
    assert _accept(pend, answer="no")["answers"][0]["shown"] == "No"


# ── over the API: a secret inside a form stays out of everything a client reads ─────────────────

@pytest.fixture()
def api(monkeypatch):
    async def who(request):
        return {"org": ORG, "member": "me@local"}
    monkeypatch.setattr(gw, "_principal", who)

    async def chain(org, backend, _):
        return ["c1"]
    monkeypatch.setattr(gw, "_resolve_chain", chain)
    return TestClient(gw.app)


def _harness(api, **extra) -> str:
    r = api.post("/v1/harnesses", json={"name": f"form-{uuid.uuid4().hex[:6]}", "base": "claude-code", **extra})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_a_form_with_a_secret_reaches_the_harness_and_nothing_a_client_reads(api, monkeypatch):
    calls: list[dict] = []

    async def runner(translator, **kw):
        calls.append(kw)
        if len(calls) == 1:
            translator.incomplete_reason = "input_required"
            translator.set_input_request({"kind": "form", "title": "Connect", "questions": [
                {"id": "q1", "kind": "free_text", "prompt": "Which account?"},
                {"id": "q2", "kind": "secret", "prompt": "Its token?"}]})
            return "incomplete", [], {"status": "incomplete"}
        translator.feed({"type": "assistant", "message": {"content": [{"type": "text", "text": "DONE"}]}})
        return "completed", [], {"status": "done"}
    monkeypatch.setattr(gw, "_resp_execute", runner)
    hid = _harness(api)
    first = api.post("/v1/responses", json={"input": "connect it", "metadata": {"harness_id": hid}}).json()
    item = first["output"][-1]
    assert item["kind"] == "form" and [q["kind"] for q in item["questions"]] == ["free_text", "secret"]
    nonce = "tok-" + uuid.uuid4().hex
    r = api.post("/v1/responses", json={"previous_response_id": first["id"], "input": [
        {"type": "input_response", "input_request_id": item["id"], "answers": {"q1": "ops", "q2": nonce}}]})
    assert r.status_code == 200, r.text
    second = r.json()
    env = calls[1]["extra_env"] if "extra_env" in calls[1] else {}
    var = "HR_INPUT_" + (item["id"] + "_q2").upper()
    assert env.get(var) == nonce, sorted(env)
    assert nonce not in calls[1]["prompt"] and var in calls[1]["prompt"] and '1. "Which account?": ops' in calls[1]["prompt"]
    for read in (second, api.get(f"/v1/responses/{second['id']}").json(),
                 api.get(f"/v1/responses/{second['id']}/input_items").json()):
        assert nonce not in json.dumps(read)


SECRET_FORM = {"kind": "form", "title": "Connect", "questions": [
    {"id": "q1", "kind": "free_text", "prompt": "Which account?"}, {"id": "q2", "kind": "secret", "prompt": "Its token?"}]}


@pytest.mark.parametrize("given", [{"answer": "ops, and it is tok-canary"}, {"answer": ["tok-canary"]},
                                   {"answer": "tok-canary", "answers": {"q1": "ops"}}])
def test_a_form_with_a_secret_is_not_answered_as_a_whole_and_stays_open(api, monkeypatch, capsys, given):
    calls: list[dict] = []

    async def runner(translator, **kw):
        calls.append(kw)
        if len(calls) == 1:
            translator.incomplete_reason = "input_required"
            translator.set_input_request(SECRET_FORM)
            return "incomplete", [], {"status": "incomplete"}
        return "completed", [], {"status": "done"}
    monkeypatch.setattr(gw, "_resp_execute", runner)
    first = api.post("/v1/responses", json={"input": "connect it", "metadata": {"harness_id": _harness(api)}}).json()
    writes: list = []
    put = gw._blob_put

    async def kept(key, data, **kw):
        writes.append(data)
        return await put(key, data, **kw)
    monkeypatch.setattr(gw, "_blob_put", kept)

    def answer(**body):
        return api.post("/v1/responses", json={"previous_response_id": first["id"], "input": [
            {"type": "input_response", "input_request_id": first["output"][-1]["id"], **body}]})
    r = answer(**given)
    error = r.json()["error"]
    assert (r.status_code, error["code"], error["param"]) == (422, "input_response_invalid", "input.answer"), r.text
    assert "one by one" in error["message"] and len(calls) == 1
    out = capsys.readouterr()
    assert "tok-canary" not in r.text + out.out + out.err and not any(b"tok-canary" in w for w in writes)
    assert "own words" not in answer().json()["error"]["message"]       # and nothing offers it
    assert answer(answers={"q1": "ops"}).status_code == 200              # the question stood
    assert len(calls) == 2


# ── a harness that never asks (askUser) ──────────────────────────────────────────────────────────

def test_ask_user_is_kept_when_a_write_leaves_it_out_and_reads_true_when_never_set(api):
    hid = _harness(api)
    assert api.get(f"/v1/harnesses/{hid}").json()["askUser"] is True
    hid = _harness(api, askUser=False)
    h = api.get(f"/v1/harnesses/{hid}").json()
    assert h["askUser"] is False
    r = api.put(f"/v1/harnesses/{hid}", json={"name": h["name"], "base": "claude-code"})   # a caller that never heard of it
    assert r.status_code == 200, r.text
    assert api.get(f"/v1/harnesses/{hid}").json()["askUser"] is False
    r = api.put(f"/v1/harnesses/{hid}", json={"name": h["name"], "base": "claude-code", "ask_user": True})
    assert r.status_code == 200 and api.get(f"/v1/harnesses/{hid}").json()["askUser"] is True


def test_the_capability_and_the_bases_that_can_ask_are_said_where_clients_read_them(api):
    assert api.get("/v1/uhp").json()["capabilities"]["input_request_forms"] is True
    bases = api.get("/v1/bases").json()
    assert bases["capabilities"]["input_request_forms"] is True
    asks = {b["backend"] for b in bases["bases"] if b["takesInputRequests"]}
    assert gw._INPUT_REQUEST_BASES <= asks and not asks & gw._CANNOT_ASK


def test_harness_asks_reads_only_false_as_off():
    assert gw._harness_asks(None) and gw._harness_asks({}) and gw._harness_asks({"ask_user": "true"})
    assert not gw._harness_asks({"ask_user": "false"}) and not gw._harness_asks({"ask_user": "FALSE"})


_REAL_EXECUTE = gw._resp_execute


@pytest.mark.parametrize("ask_user, asks, autonomous", [(None, True, False), ("true", True, False),
                                                        ("false", False, True)])
def test_the_runner_is_told_whether_the_agent_may_ask(monkeypatch, ask_user, asks, autonomous):
    """The real execution, up to the runner's /turn: a harness that may ask is served the question tool on a base
    that can ask; one its owner made autonomous is not, and the runner is told to withhold every question tool."""
    seen: list[dict] = []

    async def sandbox_json(path, sid, method="POST", body=None, **_kw):
        if path == "/turn":
            seen.append(body)
            return {"turn_id": "t1", "status": "running"}
        if path.startswith("/turn/"):
            return {"done": True, "status": "done", "events": [], "n_total": 0}
        return {}

    async def nothing(*_a, **_kw):
        return None

    async def get_connection(_org, name):
        return ({"name": name, "backend": "claude", "provider": "anthropic", "model": "m", "_model_resolved": True,
                 "api_key": "k", "base_url": "https://proxy.example/v1"}, "tenant-1")

    async def harness_plugins(*_a, **_kw):
        return ([], [], [], [], [])

    async def harness_env(*_a, **_kw):
        return ({}, [])

    async def auth_from_conn(*_a, **_kw):
        return {"token": "t", "base_url": "https://proxy.example/v1"}

    async def no(*_a, **_kw):
        return False

    async def empty(*_a, **_kw):
        return []
    for name, fn in (("_sandbox_json", sandbox_json), ("_vertex_get", nothing), ("_vertex_upsert", nothing),
                     ("_hydrate", nothing), ("_harness_plugins", harness_plugins), ("_harness_env", harness_env),
                     ("_image_auth", nothing), ("_get_connection", get_connection),
                     ("_mapped_integration_conn", nothing), ("_auth_from_conn", auth_from_conn),
                     ("_turn_cancelled", no), ("_collect_produced", empty), ("_blob_put", nothing),
                     ("_checkpoint", nothing), ("_trace_finalize", nothing), ("_write_running_card", nothing),
                     ("_browser_close", nothing), ("_recover_trace_cursor", nothing)):
        monkeypatch.setattr(gw, name, fn)
    monkeypatch.setattr(gw, "_conn_serves", lambda *a, **k: True)
    monkeypatch.setattr(gw, "RESP_POLL_S", 0)
    sid = f"hsessask{ask_user}"
    tr = gw._RespTranslator(f"resp_ask{ask_user}", "m", None, True, 0.0, sid=sid)
    hv = {"id": "chrn_x", "base": "claude-code", **({"ask_user": ask_user} if ask_user is not None else {})}
    asyncio.run(_REAL_EXECUTE(tr, org=ORG, member="m", sid=sid, backend="claude", chain=["c1"], prompt="go",
                              files_in=[], resume=None, emit=lambda ev: asyncio.sleep(0), user_text="go", hv=hv))
    assert len(seen) == 1
    assert seen[0]["input_requests"] is asks and seen[0]["autonomous"] is autonomous
    gw._session_trace.pop(sid, None)
