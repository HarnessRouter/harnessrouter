"""A chat is told a picture of the answer in words (pictures.py)."""
import time

import pytest
from harness_tag import pictures


@pytest.mark.parametrize("answer, said", [
    ("Here:\n\n![Sales by month](charts/sales.png)\n\nUp 4%.", "Here:\n\nSales by month (sales.png)\n\nUp 4%."),
    ("![](chart.svg)", "chart.svg"),
    ("![chart.svg](./out/chart.svg)", "chart.svg"),
    ('![A plan](<out/my plan.png> "title")', "A plan (my plan.png)"),
    ("![A plan](out/my%20plan.png)", "A plan (my plan.png)"),
    ("![Logo](https://example.org/a.png)", "[Logo](https://example.org/a.png)"),
    ("![Dot](data:image/png;base64,AAAA)", "Dot"),
    ("Write `![x](y.png)` like this:\n```md\n![x](y.png)\n```", "Write `![x](y.png)` like this:\n```md\n![x](y.png)\n```"),
    ("[a link](report.pdf) and wow![1]", "[a link](report.pdf) and wow![1]"),
    ("", "")])
def test_a_picture_is_said_in_words(answer, said):
    assert pictures.as_words(answer) == said


@pytest.mark.parametrize("piece", ["![a](", "![", "`", "![a](<", '![a](b "'])
def test_a_long_answer_of_half_pictures_is_read_fast(piece):
    answer = piece * (60_000 // len(piece))
    began = time.perf_counter()
    assert pictures.as_words(answer) == answer
    assert time.perf_counter() - began < 1
