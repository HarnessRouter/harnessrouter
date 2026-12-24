"""What ViMax's turn says to the person, or to the model that passes it on: in the person's words. No sentence names a
part of ours or a setting. Read off the source, so that a new sentence is held to it the day it is written."""
import ast
import pathlib
import re

import pytest

HERE = pathlib.Path(__file__).resolve().parents[1]
FILES = ["vimax_driver.py", "vimax_media.py", "vimax_tools.py", "vimax_skills.py", "vimax_revision.py", "vimax_products.py",
         "vimax_backend.py", "vimax_join.py", "realtime_skills.py", "realtime_shell.py"]
OURS = re.compile(r"(?i:media[ -]server|\binstance\b|\bbridge\b|\b(this|the) base\b|\brunner\b|(?<!\.)\bharness\b|\bgateway\b|\brelay\b)"
                  r"|HR_[A-Z]|VIMAX_[A-Z]")
# not said in a turn: the command line's own help
ELSEWHERE = ("usage: vimax_driver.py",)


def sentences(source: str) -> list[str]:
    """Every string in the code that has a space before a word, docstrings left out, an f-string by its fixed parts."""
    tree = ast.parse(source)
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body
            and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in docs and re.search(r" [A-Za-z(]", n.value)]


@pytest.mark.parametrize("name", FILES)
def test_no_sentence_names_a_part_of_ours_or_a_setting(name):
    said = sentences((HERE / name).read_text(encoding="utf-8"))
    assert [s for s in said if OURS.search(s) and not s.startswith(ELSEWHERE)] == []


def test_the_check_would_see_one():
    code = 'def f(n):\n    """the runner\'s own"""\n    raise E(f"This instance lets {n} go", f"one {n} (HR_X_Y)")\nk = "HR_NAME"\n'
    assert [s for s in sentences(code) if OURS.search(s)] == ["This instance lets ", " (HR_X_Y)"]
