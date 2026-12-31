"""A question for the person is whole from the model to the person: the runner's tool takes every text of it
whole (runner/ask_user_mcp.py validate_request, and check_reported when the runner reads it back), and the
gateway keeps every text whole as the item a client reads and as the turn's last message (_ir_clean,
_input_request_text). Only the counts stay, said to the model when it asks for more: 8 questions, 32 options.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runner"))
import app as gw  # noqa: E402  (environment: conftest.py)
import ask_user_mcp  # noqa: E402


def _through_both(asked: dict) -> dict:
    req, why = ask_user_mcp.validate_request(asked, now=1000)
    assert req is not None, why
    reported = ask_user_mcp.check_reported(req)
    assert reported is not None
    return gw._ir_clean(reported)


def test_one_question_with_long_texts_reaches_the_person_whole():
    asked = {"prompt": "P" * 9000, "header": "H" * 300, "description": "D" * 5000,
             "options": [{"label": "A" * 900, "id": "i" * 400, "description": "O" * 2000}, {"label": "B" * 700}]}
    item = _through_both(asked)
    assert item["prompt"] == "P" * 9000 and item["header"] == "H" * 300 and item["description"] == "D" * 5000
    assert item["options"][0] == {"id": "i" * 400, "label": "A" * 900, "description": "O" * 2000}
    assert item["options"][1]["label"] == "B" * 700
    prose = gw._input_request_text(item)
    assert "P" * 9000 in prose and "D" * 5000 in prose and f"- {'A' * 900}: {'O' * 2000} ({'i' * 400})" in prose


def test_a_form_with_long_texts_reaches_the_person_whole():
    asked = {"title": "T" * 800, "questions": [
        {"prompt": "Q" * 6000, "kind": "free_text", "placeholder": "E" * 600},
        {"prompt": "Which?", "options": [{"label": "L" * 1200, "description": "S" * 3000}, "M" * 500]}]}
    item = _through_both(asked)
    assert item["kind"] == "form" and item["title"] == "T" * 800 and item["prompt"] == "T" * 800
    first, second = item["questions"]
    assert first["prompt"] == "Q" * 6000 and first["placeholder"] == "E" * 600
    assert second["options"][0]["label"] == "L" * 1200 and second["options"][0]["description"] == "S" * 3000
    assert second["options"][1]["label"] == "M" * 500
    prose = gw._input_request_text(item)
    assert "T" * 800 in prose and "1. " + "Q" * 6000 in prose


def test_the_counts_are_said_to_the_model_never_cut():
    _req, why = ask_user_mcp.validate_request({"prompt": "x", "options": [f"o{i}" for i in range(33)]})
    assert _req is None and "at most 32" in why
    _req, why = ask_user_mcp.validate_request({"title": "t", "questions": [{"prompt": f"q{i}"} for i in range(9)]})
    assert _req is None and "1 to 8" in why
