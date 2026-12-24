"""The instruction file the runner writes for an agent is never handed back as the person's file.

The runner writes each base's own context file into the workspace root (AGENTS.md, CLAUDE.md, QWEN.md,
GEMINI.md, JIUWENSWARM.md: _agent_doc_path), and the gateway hides those names from a turn's produced
files and from the workspace view. The gateway's set was hand-written and a new base had to remember to
add its name: JiuwenSwarm did not, and on 0.44.0-rc.3 every one of its turns showed JIUWENSWARM.md as a
file card beside the person's own. This holds the set to the runner's function for every base.
"""
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "runner"))
os.environ.setdefault("HR_BACKING", "local")
import app as A  # noqa: E402
from server import _OUTRANKING_DOCS, _agent_doc_path  # noqa: E402

# Bases whose instructions travel in the job rather than as a workspace file (see
# test_instruction_file_label.py): nothing is written for them to hide.
NO_FILE = {"systemone", "qoder", "realtime"}


def test_every_base_s_instruction_file_is_hidden_from_outputs_and_the_workspace_view(tmp_path):
    names = {}
    for base, entry in A._BASE_CATALOG.items():
        backend = entry.get("backend") or base
        if backend in NO_FILE:
            continue
        names[backend] = _agent_doc_path(str(tmp_path), backend).name
    assert "jiuwenswarm" in names and names["jiuwenswarm"] == "JIUWENSWARM.md"
    pairs = [*names.items(), *((b, n) for b, more in _OUTRANKING_DOCS.items() for n in more)]
    for backend, name in pairs:
        assert A._is_internal_output(name), (backend, name)
        assert name in A._WS_HIDE_NAMES, (backend, name)


def test_a_file_the_person_made_with_a_similar_name_is_still_theirs():
    assert not A._is_internal_output("notes.md")
    assert not A._is_internal_output("docs/AGENTS-guide.md")
