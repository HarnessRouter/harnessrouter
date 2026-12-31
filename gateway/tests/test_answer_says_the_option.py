"""An answered choice reaches the harness as the option's words: its label, and what the label stands for when the asker
wrote that apart. A quiz with the options "A" and "B" came back as "A" and could not be graded."""
import app as gw

QUIZ = {"kind": "form", "title": "Quiz", "questions": [
    {"id": "q1", "kind": "choice", "prompt": "It is December.", "options": [
        {"id": "a", "label": "A", "description": "UK: winter,\nAustralia: summer"},
        {"id": "b", "label": "B", "description": "UK: summer, Australia: winter"}]},
    {"id": "q2", "kind": "choice", "multiple": True, "prompt": "Which change?", "options": [
        {"id": "day", "label": "Day length"}, {"id": "sun", "label": "B", "description": "The Sun's height"}]}]}


def test_a_forms_answers_carry_what_each_option_stands_for():
    answers = gw._answer_check("inreq_1", QUIZ, {"answers": {"q1": "a", "q2": ["day", "sun"]}})
    line = gw._answer_prompt({"kind": "form", "title": "Quiz", "answers": answers}, None)
    assert '1. "It is December.": A: UK: winter, Australia: summer' in line.splitlines()
    assert '2. "Which change?": Day length, B: The Sun\'s height' in line.splitlines()


def test_a_single_choice_carries_it_too():
    q = QUIZ["questions"][0]
    answers = gw._answer_check("inreq_1", q, {"answer": "b"})
    line = gw._answer_prompt({"kind": "choice", "prompt": q["prompt"], "answer": "b", "answers": answers}, None)
    assert line == 'Answer to your question "It is December.": "b" ("B: UK: summer, Australia: winter")'


def test_the_question_as_text_shows_the_options_words():
    text = gw._input_request_text(QUIZ)
    assert "- A: UK: winter, Australia: summer (a)" in text and "- Day length (day)" in text
