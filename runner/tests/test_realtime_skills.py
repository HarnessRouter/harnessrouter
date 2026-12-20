"""Skills on the realtime base: which are offered, what the model is told, and what the tools return.

realtime_skills.py needs nothing but the standard library, so this runs wherever the runner's tests
do. The wrapped executor here is a stand-in with the Realtime Harness's ToolExecutor's shape; the
driver's own tests (test_realtime_driver.py) run the same thing on the real one, through a turn.
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import realtime_skills as rs  # noqa: E402

REVIEW = "---\nname: review\ndescription: How to review a pull request.\n---\n\n# Review\n\nRead the diff first.\n"


def put(cwd: pathlib.Path, name: str, files: dict[str, str | bytes], desc: str = "") -> dict:
    """A skill as the runner writes it, and the entry it hands the driver."""
    root = cwd / ".harness" / "skills" / name
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return {"name": name, "desc": desc, "entry": f".harness/skills/{name}/SKILL.md"}


class Inner:
    """The wrapped executor: one MCP tool, and a record of what it was asked to run."""

    def __init__(self, *names: str):
        self.tools = {n: object() for n in names or ("search",)}
        self.left_out = {"server:down": "unreachable"}
        self.ran: list[tuple] = []
        self.opened = False

    async def open(self):
        self.opened = True

    def functions(self):
        return [{"type": "function", "name": n, "description": "", "parameters": {}} for n in self.tools]

    async def call(self, name, arguments, call_id=None):
        self.ran.append((name, arguments))
        return {"status": "done", "output": "from the server"}


def tools(cwd, metas, *, inner=None, disabled=None) -> tuple[rs.SkillTools, list[dict]]:
    skills, left = rs.read(cwd, metas)
    t = rs.SkillTools(inner or Inner(), skills, disabled)
    t.settle()
    return t, left + t.not_offered


def call(t: rs.SkillTools, name: str, arguments) -> dict:
    return asyncio.run(t.call(name, arguments))


# ── which skills are offered ────────────────────────────────────────────────────────────────────
def test_a_skill_of_instructions_is_offered_with_its_description_and_its_body_without_the_frontmatter(tmp_path):
    skills, left = rs.read(tmp_path, [put(tmp_path, "review", {"SKILL.md": REVIEW}, "How to review a pull request.")])
    assert left == []
    assert [(s.name, s.description, s.body) for s in skills] == [
        ("review", "How to review a pull request.", "# Review\n\nRead the diff first.")]


@pytest.mark.parametrize("files", [
    {"SKILL.md": REVIEW, "scripts/run.py": "print(1)"},
    {"SKILL.md": REVIEW, "scripts/README.txt": "how to run"},       # anything under scripts/ is for a shell
    {"SKILL.md": REVIEW, "tool.sh": "#!/bin/sh"},
    {"SKILL.md": REVIEW, "lib/convert.JS": "x"},
])
def test_a_skill_that_carries_scripts_is_left_out_and_named(tmp_path, files):
    skills, left = rs.read(tmp_path, [put(tmp_path, "pdf", files)])
    assert skills == [] and left == [{"name": "pdf", "reason": rs.HAS_SCRIPTS}]


def test_a_skill_with_no_instructions_or_no_file_is_left_out_and_named(tmp_path):
    empty = put(tmp_path, "empty", {"SKILL.md": "---\nname: empty\ndescription: d\n---\n\n   \n"})
    gone = {"name": "gone", "desc": "", "entry": ".harness/skills/gone/SKILL.md"}
    binary = put(tmp_path, "binary", {"SKILL.md": b"\xff\xfe\x00\x01"})
    skills, left = rs.read(tmp_path, [empty, gone, binary])
    assert skills == []
    assert left == [{"name": "empty", "reason": rs.NO_BODY}, {"name": "gone", "reason": rs.NO_ENTRY},
                    {"name": "binary", "reason": rs.NO_ENTRY}]


@pytest.mark.parametrize("entry", ["../outside/SKILL.md", ".harness/skills/x/notes.md", ""])
def test_an_entry_that_is_not_a_skill_file_in_the_workspace_is_not_read(tmp_path, entry):
    (tmp_path.parent / "outside").mkdir(exist_ok=True)
    (tmp_path.parent / "outside" / "SKILL.md").write_text("# Outside\n\nNot this workspace's.\n")
    put(tmp_path, "x", {"notes.md": "notes"})
    skills, left = rs.read(tmp_path, [{"name": "x", "desc": "", "entry": entry}])
    assert skills == [] and left == [{"name": "x", "reason": rs.NO_ENTRY}]


def test_a_name_given_twice_is_one_skill_and_what_is_not_a_skill_is_passed_over(tmp_path):
    m = put(tmp_path, "review", {"SKILL.md": REVIEW})
    skills, left = rs.read(tmp_path, [m, dict(m), "review", None, {"name": ""}])
    assert [s.name for s in skills] == ["review"] and left == []


def test_every_skill_is_listed_with_its_description_and_title_whole(tmp_path):
    metas = [put(tmp_path, f"s{i:02}", {"SKILL.md": REVIEW}, f"desc {i} " + "d" * 3000) for i in range(40)]
    metas[0]["title"] = "T" * 500
    skills, left = rs.read(tmp_path, metas)
    assert left == [] and [s.name for s in skills] == [f"s{i:02}" for i in range(40)]
    listed = rs.catalog(skills)
    for i in range(40):
        assert f"- s{i:02}" in listed and f"desc {i} " + "d" * 3000 in listed
    assert "T" * 500 in listed
    assert not hasattr(rs, "NO_ROOM") and not hasattr(rs, "CATALOG_CHARS")


def test_a_description_is_one_line_and_whole(tmp_path):
    skills, _ = rs.read(tmp_path, [put(tmp_path, "review", {"SKILL.md": REVIEW}, "two\n  lines " + "x" * 2000)])
    assert skills[0].description == "two lines " + "x" * 2000


def test_a_turn_whose_instructions_are_longer_than_its_model_takes_is_refused_naming_both(tmp_path):
    skills, _ = rs.read(tmp_path, [put(tmp_path, f"s{i}", {"SKILL.md": REVIEW}, "word " * 2000) for i in range(10)])
    told = rs.with_catalog("You answer for the store.", skills)
    why = rs.instructions_refusal(told, "gpt-realtime-2.1")
    assert why.startswith("This turn's instructions are longer than its model takes: about ")
    assert "the model takes 16,384" in why and "Turn some skills off" in why
    assert rs.instructions_refusal(told, "gpt-realtime-2-1") == why        # the deployment's spelling
    assert rs.instructions_refusal(rs.with_catalog("Short.", skills[:1]), "gpt-realtime-2.1") == ""
    assert rs.instructions_refusal(told, "a-model-with-no-known-ceiling") == ""


# ── what the model is told ──────────────────────────────────────────────────────────────────────
def test_the_instructions_gain_the_list_after_the_harnesss_own(tmp_path):
    skills, _ = rs.read(tmp_path, [put(tmp_path, "review", {"SKILL.md": REVIEW}, "How to review."),
                                   put(tmp_path, "plain", {"SKILL.md": "# Plain\n\nBe plain.\n"})])
    text = rs.with_catalog("You answer for the store.\n", skills)
    assert text.startswith("You answer for the store.\n\n## Skills\n")
    assert "`load_skill`" in text and text.endswith("- review: How to review.\n- plain\n")
    assert rs.with_catalog("", skills).startswith("## Skills")


def test_a_harness_with_no_skills_is_told_nothing_about_them_and_gets_no_tool(tmp_path):
    t, left = tools(tmp_path, [])
    assert rs.with_catalog("You answer for the store.", t.skills) == "You answer for the store."
    assert [f["name"] for f in t.functions()] == ["search"] and left == []
    # and a call by that name goes to the servers, which refuse it in their own words
    call(t, "load_skill", {"name": "review"})
    assert t.ran == [("load_skill", {"name": "review"})]


def test_the_tools_sit_beside_the_servers_tools_and_name_the_skills(tmp_path):
    t, _ = tools(tmp_path, [put(tmp_path, "review", {"SKILL.md": REVIEW}),
                            put(tmp_path, "style", {"SKILL.md": REVIEW, "references/tone.md": "Warm."})])
    fns = {f["name"]: f for f in t.functions()}
    assert list(fns) == ["search", "load_skill", "read_skill_resource"]
    assert fns["load_skill"]["parameters"]["properties"]["name"]["enum"] == ["review", "style"]
    assert fns["read_skill_resource"]["parameters"]["properties"]["name"]["enum"] == ["style"]
    json.dumps(t.functions())                                   # what goes on the wire


def test_the_resource_tool_is_offered_only_when_a_skill_has_a_file_to_read(tmp_path):
    t, _ = tools(tmp_path, [put(tmp_path, "review", {"SKILL.md": REVIEW})])
    assert [f["name"] for f in t.functions()] == ["search", "load_skill"]
    assert not t.owns("read_skill_resource")


def test_everything_else_is_the_wrapped_executors_own(tmp_path):
    inner = Inner()
    t, _ = tools(tmp_path, [put(tmp_path, "review", {"SKILL.md": REVIEW})], inner=inner)
    asyncio.run(t.open())
    assert inner.opened and t.tools is inner.tools and t.left_out is inner.left_out
    assert call(t, "search", '{"q": "x"}') == {"status": "done", "output": "from the server"}
    assert inner.ran == [("search", '{"q": "x"}')]


# ── what the tools return ───────────────────────────────────────────────────────────────────────
def test_loading_a_skill_returns_its_instructions_and_lists_its_files(tmp_path):
    t, _ = tools(tmp_path, [put(tmp_path, "style", {"SKILL.md": REVIEW, "references/tone.md": "Warm.",
                                                    "assets/logo.png": b"\x89PNG\x00\x00"})])
    out = call(t, "load_skill", '{"name": "style"}')
    assert out["status"] == "done"
    assert out["output"].startswith('<skill_content name="style">\n# Review\n\nRead the diff first.\n</skill_content>')
    assert "description:" not in out["output"]                    # the frontmatter is not the instructions
    assert "read with `read_skill_resource`:\n- references/tone.md\n" in out["output"]
    assert "cannot be read here (not text): assets/logo.png" in out["output"]
    assert t.ran == []                                           # no server was asked


def test_a_part_is_as_large_as_a_calls(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "gw_call_skills", pathlib.Path(__file__).resolve().parents[2] / "gateway" / "call_skills.py")
    if spec is None or not pathlib.Path(spec.origin).exists():
        pytest.skip("the gateway is not beside the runner here")
    gw = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = gw            # its dataclasses look their module up by name
    try:
        spec.loader.exec_module(gw)
    finally:
        sys.modules.pop(spec.name, None)
    assert rs.PART_CHARS == gw.PART_CHARS == 250_000


def test_a_long_skill_comes_in_parts_and_none_of_it_is_cut(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "PART_CHARS", 100)
    body = "# Long\n\n" + "".join(f"Line {i}.\n" for i in range(60))
    t, _ = tools(tmp_path, [put(tmp_path, "long", {"SKILL.md": body})])
    first = call(t, "load_skill", {"name": "long"})["output"]
    assert first.startswith("[part 1 of ") and "Call again with part 2" in first
    n = int(first.split(" of ")[1].split(".")[0])
    whole = ""
    for i in range(1, n + 1):
        part = call(t, "load_skill", {"name": "long", "part": i})["output"]
        assert ("This is the last." in part) == (i == n)
        whole += part.split("]\n", 1)[1]
    assert whole == f'<skill_content name="long">\n{body.strip()}\n</skill_content>'
    assert call(t, "load_skill", {"name": "long", "part": n + 1}) == {
        "error": "refused", "detail": f"this skill has {n} parts"}
    assert call(t, "load_skill", {"name": "long", "part": "two"})["error"] == "refused"


def test_a_skill_that_is_not_one_and_arguments_that_are_not_are_refused_in_words(tmp_path):
    t, _ = tools(tmp_path, [put(tmp_path, "review", {"SKILL.md": REVIEW})])
    assert call(t, "load_skill", {"name": "nope"}) == {
        "error": "refused", "detail": "no skill of that name; the skills are review"}
    assert call(t, "load_skill", "{not json")["detail"] == "the arguments are not JSON"
    assert call(t, "load_skill", "[1]")["detail"] == "the arguments are not a JSON object"


def test_a_resource_is_read_by_a_path_the_skill_listed_and_by_no_other(tmp_path):
    (tmp_path / "secret.txt").write_text("the workspace's own file")
    t, _ = tools(tmp_path, [put(tmp_path, "style", {"SKILL.md": REVIEW, "references/tone.md": "Warm."}),
                            put(tmp_path, "other", {"SKILL.md": REVIEW, "notes.md": "Other's notes."})])
    assert call(t, "read_skill_resource", {"name": "style", "path": "references/tone.md"}) == {
        "status": "done", "output": "Warm."}
    assert call(t, "read_skill_resource", {"name": "style", "path": "./references\\tone.md"})["output"] == "Warm."
    for path in ("../../../secret.txt", "../other/notes.md", "SKILL.md", str(tmp_path / "secret.txt"), "", "references"):
        out = call(t, "read_skill_resource", {"name": "style", "path": path})
        assert out["error"] == "refused" and "its files are references/tone.md" in out["detail"], path


@pytest.mark.skipif(not hasattr(os, "symlink") or sys.platform == "win32", reason="needs symbolic links")
def test_a_link_out_of_the_skills_folder_is_not_a_file_of_the_skill(tmp_path):
    (tmp_path / "secret.txt").write_text("the workspace's own file")
    meta = put(tmp_path, "style", {"SKILL.md": REVIEW})
    os.symlink(tmp_path / "secret.txt", tmp_path / ".harness" / "skills" / "style" / "leak.md")
    skills, _ = rs.read(tmp_path, [meta])
    assert skills[0].resources == () and skills[0].unreadable == ("leak.md",)


def test_a_file_that_is_not_text_is_named_and_not_readable(tmp_path):
    t, _ = tools(tmp_path, [put(tmp_path, "style", {"SKILL.md": "# S\n", "ok.md": "fine", "data.bin": b"\x00\x01"})])
    s = t.skills[0]
    assert s.resources == ("ok.md",) and s.unreadable == ("data.bin",)
    assert call(t, "read_skill_resource", {"name": "style", "path": "data.bin"})["error"] == "refused"


def test_a_large_file_is_readable_whole_in_parts_each_saying_how_many(tmp_path):
    big = "".join(f"row {i} " + "z" * 90 + "\n" for i in range(6000))        # about 600,000 characters
    t, _ = tools(tmp_path, [put(tmp_path, "data", {"SKILL.md": "# D\n", "big.md": big})])
    assert t.skills[0].resources == ("big.md",) and t.skills[0].unreadable == ()
    first = call(t, "read_skill_resource", {"name": "data", "path": "big.md"})["output"]
    n = int(first.split(" of ")[1].split(".")[0])
    assert first.startswith(f"[part 1 of {n}.") and n == -(-len(big) // rs.PART_CHARS)
    whole = first.split("]\n", 1)[1]
    for i in range(2, n + 1):
        whole += call(t, "read_skill_resource", {"name": "data", "path": "big.md", "part": i})["output"].split("]\n", 1)[1]
    assert whole == big


def test_a_skill_with_many_files_names_every_one(tmp_path):
    files = {"SKILL.md": "# Many\n", **{f"references/f{i:03}.md": f"file {i}" for i in range(120)}}
    t, _ = tools(tmp_path, [put(tmp_path, "many", files)])
    out = call(t, "load_skill", {"name": "many"})["output"]
    assert all(f"- references/f{i:03}.md\n" in out for i in range(120)) and " more\n" not in out
    refused = call(t, "read_skill_resource", {"name": "many", "path": "nope.md"})["detail"]
    assert all(f"references/f{i:03}.md" in refused for i in range(120))


# ── when the skills are withdrawn ───────────────────────────────────────────────────────────────
def test_a_harness_that_disables_load_skill_is_offered_no_skills_and_it_is_said(tmp_path):
    t, left = tools(tmp_path, [put(tmp_path, "review", {"SKILL.md": REVIEW})], disabled=["load_skill"])
    assert [f["name"] for f in t.functions()] == ["search"] and t.skills == []
    assert left == [{"name": "review", "reason": rs.SWITCHED_OFF}]
    assert rs.with_catalog("Base.", t.skills) == "Base."


def test_a_servers_tool_of_the_same_name_keeps_the_name_and_the_skills_are_withdrawn(tmp_path):
    inner = Inner("load_skill")
    t, left = tools(tmp_path, [put(tmp_path, "review", {"SKILL.md": REVIEW})], inner=inner)
    assert [f["name"] for f in t.functions()] == ["load_skill"]              # the server's, once
    assert left == [{"name": "review", "reason": "an MCP server has a tool named load_skill"}]
    call(t, "load_skill", {"name": "review"})
    assert inner.ran == [("load_skill", {"name": "review"})]


def test_disabling_only_the_resource_tool_keeps_the_skills(tmp_path):
    t, left = tools(tmp_path, [put(tmp_path, "style", {"SKILL.md": REVIEW, "tone.md": "Warm."})],
                    disabled=["read_skill_resource"])
    assert [f["name"] for f in t.functions()] == ["search", "load_skill"] and left == []


# ── on a turn with run_command (realtime_shell.py) ──────────────────────────────────────────────
def test_with_run_command_a_skill_that_carries_scripts_is_offered_its_scripts_readable_and_its_folder_named(tmp_path):
    meta = put(tmp_path, "pdf", {"SKILL.md": REVIEW, "scripts/fill.py": "print(1)", "logo.bin": b"\x00\x01"})
    skills, left = rs.read(tmp_path, [meta], scripts=True)
    assert left == [] and [(s.name, s.scripted, s.folder) for s in skills] == [("pdf", True, ".harness/skills/pdf")]
    assert skills[0].resources == ("scripts/fill.py",) and skills[0].unreadable == ("logo.bin",)
    t = rs.SkillTools(Inner(), skills, shell=True)
    t.settle()
    loaded = call(t, "load_skill", {"name": "pdf"})["output"]
    assert "This skill's files are in the folder `.harness/skills/pdf` of the workspace" in loaded
    assert "`run_command`" in loaded and "- scripts/fill.py" in loaded
    assert call(t, "read_skill_resource", {"name": "pdf", "path": "scripts/fill.py"}) == {"status": "done", "output": "print(1)"}


def test_a_turn_whose_shell_steps_aside_withdraws_the_skills_that_needed_it(tmp_path):
    metas = [put(tmp_path, "pdf", {"SKILL.md": REVIEW, "scripts/fill.py": "print(1)"}),
             put(tmp_path, "review", {"SKILL.md": REVIEW})]
    skills, _ = rs.read(tmp_path, metas, scripts=True)
    t = rs.SkillTools(Inner(), skills, shell=True)
    t.settle()
    t.without_shell()
    assert [s.name for s in t.skills] == ["review"] and t.not_offered == [{"name": "pdf", "reason": rs.HAS_SCRIPTS}]
    assert "folder" not in call(t, "load_skill", {"name": "review"})["output"]       # no shell: no folder to run from


def test_a_built_in_is_listed_by_the_name_a_person_switched_on(tmp_path):
    """The call's rule (gateway/call_skills.py): "officecli" is "Word, Excel and PowerPoint" to the person, and the
    list names it both ways, so a typed turn on the base reads what a call reads."""
    meta = put(tmp_path, "officecli", {"SKILL.md": "---\nname: officecli\n---\n# officecli\n\nRun officecli.\n"},
               desc="Create and modify Office documents (.docx, .xlsx, .pptx).")
    skills, _ = rs.read(tmp_path, [{**meta, "title": "Word, Excel and PowerPoint"}])
    assert ("- officecli (Word, Excel and PowerPoint): Create and modify Office documents (.docx, .xlsx, .pptx).\n"
            in rs.catalog(skills))
    (load,) = rs.SkillTools(Inner(), skills).own_functions()
    assert "whether or how" in load["description"] and "cannot" in load["description"]
