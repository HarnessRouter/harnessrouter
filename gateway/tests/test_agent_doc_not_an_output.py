"""The instruction file the runner writes for an agent is never handed back as the person's file.

The runner writes each base's own context file into the workspace root (AGENTS.md, CLAUDE.md, QWEN.md,
GEMINI.md, JIUWENSWARM.md: _agent_doc_path), and the gateway hides those names from a turn's produced
files and from the workspace view. The gateway's set was hand-written and a new base had to remember to
add its name: JiuwenSwarm did not, and on 0.44.0-rc.3 every one of its turns showed JIUWENSWARM.md as a
file card beside the person's own. This holds the set to the runner's function for every base.
"""
import asyncio
import io
import os
import pathlib
import sys
import tarfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "runner"))
os.environ.setdefault("HR_BACKING", "local")
import app as A  # noqa: E402
from server import _OUTRANKING_DOCS, _agent_doc_path, _doc_record_path  # noqa: E402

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
    for backend, name in names.items():
        assert A._is_internal_output(name), (backend, name)
        assert name in A._WS_HIDE_NAMES, (backend, name)


def _tar(*names: str) -> tarfile.TarFile:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for n in names:
            info = tarfile.TarInfo(f"./{n}")
            info.size = 1
            t.addfile(info, io.BytesIO(b"x"))
    buf.seek(0)
    return tarfile.open(fileobj=buf)


def test_a_project_s_own_file_is_hidden_only_where_the_instructions_were_written_into_it(monkeypatch):
    assert A._OUTRANKING_DOC_NAMES == {n for names in _OUTRANKING_DOCS.values() for n in names}
    for name in ("AGENT.md", "HERMES.md", "AGENTS.override.md"):
        assert not A._is_internal_output(name)
        for held in (False, True):
            files = [name, "report.md", *([str(_doc_record_path("", name))] if held else [])]
            sub, pats = A._ws_rules(_tar(*files))
            assert A._ws_view("report.md", sub, pats) == "report.md"
            assert A._ws_view(name, sub, pats) == (None if held else name)

            async def tar(_sid, files=files):
                return _tar(*files)

            async def none(_sid):
                return None
            monkeypatch.setattr(A, "_workspace_tar", tar)
            monkeypatch.setattr(A, "_ws_files", none)
            assert bool(asyncio.run(A._container_file_bytes("s", A._wf_id(name)))) is not held


def test_a_file_the_person_made_with_a_similar_name_is_still_theirs():
    assert not A._is_internal_output("notes.md")
    assert not A._is_internal_output("docs/AGENTS-guide.md")
