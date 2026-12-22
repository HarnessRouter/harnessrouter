"""The `ask_user` tool's own rules, with forms (UEP #944, contract §3) and the turn's nonce (§5).

One question (`kind`, `prompt` or its alias `question`, `options`, …) or a `title` with up to eight `questions`, each
checked the same way. A question with options and no kind is a choice, one with neither is free text; options may be
strings or {label, description}, and each gets a distinct id made from its label. A choice lets the person answer in
their own words unless the model said not, and the request says so explicitly (`allow_other: true`): the item a client
reads had no own words before forms, so a missing field means none there. A form of one question is that question.
Started with a nonce, the server's answer is {"status": "input_required", "turn": <nonce>, "request": {...}}, also
written to its record; started without one, it answers as it did before."""
import json
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import ask_user_mcp  # noqa: E402
from ask_user_mcp import check_reported, validate_request  # noqa: E402

SERVER = str(pathlib.Path(ask_user_mcp.__file__))
YES_NO = [{"id": "yes", "label": "Yes"}, {"id": "no", "label": "No"}]


def ok(inp, **kw):
    req, why = validate_request(inp, **kw)
    assert req is not None, why
    assert check_reported(req) == req, "a reported request reads back as itself"
    return req


def refused(inp) -> str:
    req, why = validate_request(inp)
    assert req is None and why, inp
    return why


# ── every kind ───────────────────────────────────────────────────────────────────────────────────

def test_a_question_with_options_and_no_kind_is_a_choice_with_own_words_allowed():
    req = ok({"prompt": "Which audience?", "options": ["Engineers", "Executives"]})
    assert req == {"kind": "choice", "prompt": "Which audience?",
                   "options": [{"id": "engineers", "label": "Engineers"}, {"id": "executives", "label": "Executives"}],
                   "allow_other": True}


def test_a_choice_that_closes_own_words_leaves_the_field_out():
    req = ok({"kind": "choice", "prompt": "Which?", "options": ["a", "b"], "allow_other": False})
    assert "allow_other" not in req


def test_multiple_is_written_only_when_it_is_true():
    assert ok({"prompt": "Which?", "options": ["a", "b"], "multiple": True})["multiple"] is True
    assert "multiple" not in ok({"prompt": "Which?", "options": ["a", "b"], "multiple": False})
    assert "multiple" not in ok({"prompt": "Which?", "options": ["a", "b"]})


def test_a_question_with_neither_options_nor_kind_is_free_text():
    assert ok({"prompt": "What should the report be called?", "placeholder": "Q3 review"}) == {
        "kind": "free_text", "prompt": "What should the report be called?", "placeholder": "Q3 review"}


def test_a_confirm_gets_yes_and_no_or_keeps_its_two_answers():
    assert ok({"kind": "confirm", "prompt": "Delete it?"})["options"] == YES_NO
    assert [o["id"] for o in ok({"kind": "confirm", "prompt": "Ship?", "options": ["Ship", "Hold"]})["options"]] == \
        ["ship", "hold"]
    assert "allow_other" not in ok({"kind": "confirm", "prompt": "Delete it?"}), "a confirm is not a choice"


def test_a_secret_takes_a_placeholder_and_no_options():
    assert ok({"kind": "secret", "prompt": "The deploy token?", "placeholder": "ghp_…"}) == {
        "kind": "secret", "prompt": "The deploy token?", "placeholder": "ghp_…"}
    assert "no options" in refused({"kind": "secret", "prompt": "x", "options": ["a", "b"]})


def test_a_number_takes_min_max_and_step():
    assert ok({"kind": "number", "prompt": "How many slides?", "min": 1, "max": 40, "step": 1}) == {
        "kind": "number", "prompt": "How many slides?", "min": 1, "max": 40, "step": 1}
    assert ok({"kind": "number", "prompt": "Budget?", "min": 0.5}) == {"kind": "number", "prompt": "Budget?",
                                                                       "min": 0.5}
    # what does not belong to the kind is not carried
    assert "min" not in ok({"kind": "free_text", "prompt": "x", "min": 1})


@pytest.mark.parametrize("inp,word", [
    ({"kind": "number", "prompt": "x", "min": 5, "max": 1}, "min must not be above max"),
    ({"kind": "number", "prompt": "x", "step": 0}, "step must be above zero"),
    ({"kind": "number", "prompt": "x", "min": True}, "min must be a number"),
    ({"kind": "number", "prompt": "x", "max": "ten"}, "max must be a number"),
    ({"kind": "number", "prompt": "x", "max": float("nan")}, "max must be a number"),
    ({"kind": "number", "prompt": "x", "options": ["1", "2"]}, "no options"),
])
def test_a_number_that_cannot_be_asked_is_refused(inp, word):
    assert word in refused(inp)


# ── aliases and option ids ───────────────────────────────────────────────────────────────────────

def test_question_and_multiselect_are_the_same_fields():
    req = ok({"question": "Which formats?", "options": ["PDF", "Slides"], "multiSelect": True})
    assert req["prompt"] == "Which formats?" and req["multiple"] is True and req["kind"] == "choice"


def test_options_as_objects_keep_their_descriptions():
    req = ok({"prompt": "Which tone?", "options": [{"label": "Formal", "description": "for the board"},
                                                   {"label": "Casual"}]})
    assert req["options"] == [{"id": "formal", "label": "Formal", "description": "for the board"},
                              {"id": "casual", "label": "Casual"}]


def test_ids_made_from_labels_are_distinct_and_never_empty():
    req = ok({"prompt": "Which?", "options": ["Q3 Review", "Q3-review!", "中文", "日本語"]})
    assert [o["id"] for o in req["options"]] == ["q3-review", "q3-review-2", "option-3", "option-4"]
    # an id the model gave is kept, and one made from a label steps around it
    req = ok({"prompt": "Which?", "options": [{"label": "Alpha"}, {"id": "alpha", "label": "First"}]})
    assert [o["id"] for o in req["options"]] == ["alpha-2", "alpha"]


def test_options_that_ask_nothing_are_refused():
    assert "distinct" in refused({"prompt": "x", "options": ["Same", "same"]})
    assert "distinct" in refused({"prompt": "x", "options": [{"id": "a", "label": "A"}, {"id": "a", "label": "B"}]})
    assert "label" in refused({"prompt": "x", "options": [{"id": "a"}, {"id": "b", "label": "B"}]})
    assert "two options" in refused({"prompt": "x", "options": ["only"]})
    assert "two options" in refused({"kind": "choice", "prompt": "x"})


# ── limits ───────────────────────────────────────────────────────────────────────────────────────

def test_the_limits_hold():
    assert "at most 32" in refused({"prompt": "x", "options": [f"o{i}" for i in range(33)]})
    assert "1 to 8" in refused({"title": "t", "questions": [{"prompt": f"q{i}"} for i in range(9)]})
    assert "expires_in_seconds" in refused({"prompt": "x", "expires_in_seconds": -1})
    assert ok({"prompt": "x", "expires_in_seconds": 60}, now=1000)["expires_at"] == 1060


# ── forms ────────────────────────────────────────────────────────────────────────────────────────

FORM = {"title": "Before I write the report",
        "questions": [{"question": "Who reads it?", "header": "Audience", "options": ["Engineers", "Executives"]},
                      {"question": "How many pages at most?", "kind": "number", "min": 1, "max": 20},
                      {"question": "Anything to leave out?"}]}


def test_a_title_with_questions_is_one_form_with_ids_in_order():
    req = ok(FORM)
    assert req["kind"] == "form" and req["prompt"] == "Before I write the report"
    assert req["title"] == "Before I write the report"
    assert [q["id"] for q in req["questions"]] == ["q1", "q2", "q3"]
    assert req["questions"][0] == {"id": "q1", "kind": "choice", "prompt": "Who reads it?", "header": "Audience",
                                   "options": [{"id": "engineers", "label": "Engineers"},
                                               {"id": "executives", "label": "Executives"}],
                                   "allow_other": True}
    assert req["questions"][1] == {"id": "q2", "kind": "number", "prompt": "How many pages at most?",
                                   "min": 1, "max": 20}
    assert req["questions"][2] == {"id": "q3", "kind": "free_text", "prompt": "Anything to leave out?"}


def test_a_form_without_a_title_reads_as_its_questions():
    req = ok({"questions": [{"question": "Who reads it?", "header": "Audience"}, {"question": "Deadline?"}]})
    assert req["prompt"] == "Audience; Deadline?" and "title" not in req


def test_a_form_of_one_question_is_that_question():
    req = ok({"title": "One thing", "questions": [{"question": "Which?", "options": ["a", "b"], "allow_other": False}]})
    assert req == {"kind": "choice", "prompt": "Which?", "options": [{"id": "a", "label": "a"},
                                                                     {"id": "b", "label": "b"}],
                   "title": "One thing"}


def test_a_form_that_cannot_be_asked_is_refused_by_the_question_at_fault():
    assert "1 to 8" in refused({"title": "t", "questions": []})
    assert "1 to 8" in refused({"title": "t", "questions": [{"question": f"q{i}"} for i in range(9)]})
    assert "1 to 8" in refused({"kind": "form", "prompt": "t"})
    assert refused({"questions": [{"question": "a"}, {"question": "b", "options": ["x"]}]}).startswith("question 2:")
    assert "cannot be a form" in refused({"questions": [{"question": "a", "questions": [{"question": "b"}]}]})
    assert "question 1 must be an object" in refused({"questions": ["Who?"]})


def test_a_reported_choice_without_own_words_stays_without_them():
    """check_reported reads a request the way a client reads the item: no allow_other, no own words."""
    closed = {"kind": "choice", "prompt": "Which?", "options": [{"id": "a", "label": "a"}, {"id": "b", "label": "b"}]}
    assert check_reported(closed) == closed
    form = ok({"questions": [{"question": "A?", "options": ["x", "y"], "allow_other": False},
                             {"question": "B?", "options": ["x", "y"]}]})
    assert "allow_other" not in form["questions"][0] and form["questions"][1]["allow_other"] is True
    assert check_reported({**closed, "expires_at": 1060}) == {**closed, "expires_at": 1060}
    assert check_reported({"kind": "poll", "prompt": "x"}) is None and check_reported("x") is None


def test_the_schema_offers_both_shapes_and_says_when_to_ask():
    props = ask_user_mcp.INPUT_SCHEMA["properties"]
    assert "required" not in ask_user_mcp.INPUT_SCHEMA, "one question or a form: neither field is always there"
    assert "number" in props["kind"]["enum"] and "form" not in props["kind"]["enum"]
    assert props["questions"]["items"]["required"] == ["prompt"]
    for name in ("title", "header", "description", "multiple", "allow_other", "placeholder", "min", "max", "step"):
        assert name in props, name
    text = ask_user_mcp.DESCRIPTION
    assert "BEFORE you start" in text and "ONE call" in text and "turn ends" in text
    json.dumps(ask_user_mcp.INPUT_SCHEMA)


# ── the server, with the turn's nonce ────────────────────────────────────────────────────────────

def _serve(args: list[str], calls: list[dict]) -> dict:
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}]
    msgs += [{"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call", "params": {"name": "ask_user", "arguments": a}}
             for i, a in enumerate(calls)]
    out = subprocess.run([sys.executable, SERVER, *args], input="\n".join(json.dumps(m) for m in msgs) + "\n",
                         capture_output=True, text=True, timeout=20)
    return {r["id"]: r for r in (json.loads(ln) for ln in out.stdout.splitlines() if ln.strip())}


def test_with_a_nonce_the_answer_carries_the_turn_and_the_question_and_is_recorded(tmp_path):
    record = tmp_path / ".harness" / "ask" / "n1.json"
    replies = _serve(["--turn", "n1", "--record", str(record)], [FORM])
    body = json.loads(replies[10]["result"]["content"][0]["text"])
    assert replies[10]["result"]["isError"] is False
    assert body == {"status": "input_required", "turn": "n1", "request": validate_request(FORM)[0]}
    assert list(body)[:2] == ["status", "turn"]
    assert json.loads(record.read_text()) == body
    assert (record.stat().st_mode & 0o777) == 0o600


def test_a_refused_call_is_the_tools_error_and_records_nothing(tmp_path):
    record = tmp_path / "ask" / "n2.json"
    replies = _serve(["--turn", "n2", "--record", str(record)], [{"prompt": "x", "options": ["only"]}])
    assert replies[10]["result"]["isError"] is True and "two options" in replies[10]["result"]["content"][0]["text"]
    assert not record.exists()


def test_without_a_nonce_the_answer_is_as_before():
    replies = _serve([], [{"prompt": "Which?", "options": ["a", "b"]}])
    assert json.loads(replies[10]["result"]["content"][0]["text"]) == {"status": "input_required"}


def test_the_command_line_is_read_in_any_order():
    assert ask_user_mcp._args(["--record", "/r", "--turn", "abc"]) == ("abc", "/r", "")
    assert ask_user_mcp._args(["--name", "ask_person", "--turn", "abc"]) == ("abc", "", "ask_person")
    assert ask_user_mcp._args([]) == ("", "", "")
    assert ask_user_mcp._args(["--turn"]) == ("", "", "")


def test_every_text_of_a_question_and_a_form_is_whole():
    """A question's prompt, header, description and placeholder, an option's label, id and description, a form's
    title and its summary prompt go to the person whole, however long."""
    long = {"prompt": "p" * 9000, "header": "h" * 300, "description": "d" * 5000,
            "options": [{"label": "a" * 900, "id": "i" * 400, "description": "o" * 2000}, "b" * 700]}
    req = ok(long)
    assert req["prompt"] == "p" * 9000 and req["header"] == "h" * 300 and req["description"] == "d" * 5000
    assert req["options"][0] == {"id": "i" * 400, "label": "a" * 900, "description": "o" * 2000}
    assert req["options"][1]["label"] == "b" * 700
    assert ok({"kind": "free_text", "prompt": "x", "placeholder": "e" * 600})["placeholder"] == "e" * 600
    form = ok({"title": "T" * 800, "questions": [{"prompt": "x", "header": "H" * 3000}, {"prompt": "y" * 6000}]})
    assert form["title"] == "T" * 800 and form["prompt"] == "T" * 800 and form["questions"][1]["prompt"] == "y" * 6000
    untitled = ok({"questions": [{"prompt": "x", "header": "H" * 3000}, {"prompt": "y" * 6000}]})
    assert untitled["prompt"] == "H" * 3000 + "; " + "y" * 6000
