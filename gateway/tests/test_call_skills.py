"""A setup's skills in a voice call, as the gateway offers them (call_skills.py): which are offered and which are
left out (the typed turn's rules, runner/realtime_skills.py), the list the call's instructions carry, what
load_skill and read_skill_resource answer, and the note a call's thread opens with."""
from __future__ import annotations

import base64
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import call_skills as cs  # noqa: E402

CODE = ("---\nname: codeword\ndescription: The desk's code word. Load it when someone asks for it.\n---\n"
        "# Code word\n\nThe code word is MARIGOLD.\n")


def skill(name, **files):
    return {"name": name, "files": [{"path": p.replace("__", "/"), "content": c} for p, c in files.items()]}


def test_an_instruction_skill_is_offered_and_listed_with_what_it_is_for():
    offered, left = cs.read([{"name": "codeword", "content": CODE}])
    assert [s.name for s in offered] == ["codeword"] and left == []
    assert offered[0].description == "The desk's code word. Load it when someone asks for it."
    assert offered[0].body == "# Code word\n\nThe code word is MARIGOLD."
    block = cs.catalog(offered)
    assert block.startswith(cs.INTRO) and "- codeword: The desk's code word. Load it when someone asks for it.\n" in block
    assert cs.with_catalog("You answer calls.", offered) == "You answer calls.\n\n" + block
    assert cs.with_catalog("You answer calls.", []) == "You answer calls." and cs.catalog([]) == ""


def test_a_skill_that_runs_scripts_is_left_out_with_the_typed_turns_reason():
    dice = skill("dice-roller", **{"SKILL.md": "---\ndescription: Rolls dice.\n---\nRun scripts/roll.py.",
                                   "scripts__roll.py": "print(4)"})
    tool = skill("helper", **{"SKILL.md": "Use the helper.", "bin__go.sh": "echo"})      # a script's extension
    offered, left = cs.read([dice, tool, {"name": "codeword", "content": CODE}])
    assert [s.name for s in offered] == ["codeword"]
    assert left == [{"name": "dice-roller", "reason": cs.HAS_SCRIPTS}, {"name": "helper", "reason": cs.HAS_SCRIPTS}]
    assert cs.HAS_SCRIPTS == "it runs scripts, and no commands can be run on this reply"


def test_a_skill_with_no_instructions_or_none_that_can_be_read_is_left_out():
    offered, left = cs.read([skill("empty", **{"SKILL.md": "---\nname: empty\ndescription: x\n---\n\n"}),
                             skill("nameless", **{"notes.md": "hello"}),
                             {"name": "binary", "files": [{"path": "SKILL.md", "content_b64": base64.b64encode(b"\x00\x01").decode()}]},
                             {"name": "outside", "files": [{"path": "../SKILL.md", "content": "Escape."}]}])
    assert offered == []
    assert left == [{"name": "empty", "reason": cs.NO_BODY}, {"name": "nameless", "reason": cs.NO_ENTRY},
                    {"name": "binary", "reason": cs.NO_ENTRY}, {"name": "outside", "reason": cs.NO_ENTRY}]


def test_disabling_load_skill_withdraws_every_skill_and_says_so():
    offered, left = cs.read([{"name": "codeword", "content": CODE}], disabled=["load_skill"])
    assert offered == [] and left == [{"name": "codeword", "reason": cs.SWITCHED_OFF}]
    assert cs.read([{"name": "codeword", "content": CODE}], disabled=["mcp__fixture__uhp_time"])[1] == []


def test_every_skill_is_listed_with_its_description_whole():
    # no ceiling of ours on the list: a call whose instructions its model can't take is refused (realtime_plane)
    many = [{"name": f"s{i:03d}", "content": f"---\ndescription: {'x' * 1500}\n---\nBody {i}."} for i in range(20)]
    offered, left = cs.read(many)
    assert len(offered) == 20 and left == []
    assert all(s.description == "x" * 1500 for s in offered)
    assert cs.catalog(offered).count("x" * 1500) == 20
    titled, _ = cs.read([{"name": "t", "title": "T " * 100, "content": "Body."}])
    assert titled[0].title == ("T " * 100).strip()


def _all_parts(offered, tool, args):
    got, n = "", 1
    while True:
        text, err = cs.run(offered, tool, {**args, "part": n})
        assert not err
        head, _, rest = text.partition("]\n") if text.startswith("[part ") else ("", "", text)
        got += rest
        if "This is the last." in head or not head:
            return got, n
        n += 1


def test_a_long_skill_and_a_long_reference_file_are_read_whole_in_parts():
    body = "word " * 120_000                                   # 600,000 characters: three parts
    ref = "line\n" * 80_000                                   # a 400 KB reference file, once too large to read
    many = [f"ref{i:02d}.md" for i in range(45)]               # more files than the 40 once listed
    sk = {"name": "big", "files": [{"path": "SKILL.md", "content": f"---\ndescription: big\n---\n{body}"},
                                   {"path": "ref.md", "content": ref}] + [{"path": p, "content": "x"} for p in many]}
    offered, _ = cs.read([sk])
    assert ("ref.md", ref) in offered[0].resources and not offered[0].unreadable
    got, n = _all_parts(offered, cs.LOAD, {"name": "big"})
    assert body.strip() in got and n >= 3
    assert all(f"- {p}\n" in got for p in many) and "more\n" not in got.rsplit("</skill_content>", 1)[-1]
    got, _ = _all_parts(offered, cs.READ, {"name": "big", "path": "ref.md"})
    assert got == ref


def test_the_description_falls_back_to_the_first_line_of_prose_and_a_reader_of_the_callers_is_used():
    offered, _ = cs.read([{"name": "plain", "content": "# Greeting\n\nSay hello."}])
    assert offered[0].description == "Greeting"
    seen = []

    def reader(text):
        seen.append(text)
        return {"description": "Folded, as YAML reads it."}
    offered, _ = cs.read([{"name": "codeword", "content": CODE}], frontmatter=reader)
    assert offered[0].description == "Folded, as YAML reads it." and seen == [CODE]


def test_load_skill_answers_the_skills_instructions_and_lists_its_reference_files():
    sk = skill("menu", **{"SKILL.md": "---\ndescription: The menu.\n---\nRead prices.md for the prices.",
                          "prices.md": "Tea 3", "logo.png": "\x00png"})
    offered, left = cs.read([sk])
    assert left == [] and offered[0].resources == (("prices.md", "Tea 3"),) and offered[0].unreadable == ("logo.png",)
    names = [t["name"] for t in cs.tools(offered)]
    assert names == [cs.LOAD, cs.READ]
    text, failed = cs.run(offered, cs.LOAD, {"name": "menu"})
    assert not failed and text.startswith('<skill_content name="menu">\nRead prices.md for the prices.\n</skill_content>')
    assert "- prices.md\n" in text and "logo.png" in text
    assert cs.run(offered, cs.READ, '{"name": "menu", "path": "./prices.md"}') == ("Tea 3", False)


def test_a_reference_file_is_read_only_by_a_path_the_skill_listed():
    offered, _ = cs.read([skill("menu", **{"SKILL.md": "Prices are in prices.md.", "prices.md": "Tea 3"})])
    for path in ("../prices.md", "/etc/passwd", "SKILL.md", "other.md", ""):
        text, failed = cs.run(offered, cs.READ, {"name": "menu", "path": path})
        assert failed and "has no file at that path" in text and "Tea" not in text


def test_a_skill_with_no_reference_file_offers_load_skill_alone():
    offered, _ = cs.read([{"name": "codeword", "content": CODE}])
    tools = cs.tools(offered)
    assert [t["name"] for t in tools] == [cs.LOAD] and tools[0]["inputSchema"]["properties"]["name"]["enum"] == ["codeword"]
    assert cs.run(offered, cs.READ, {"name": "codeword", "path": "x"})[1] is True
    assert cs.tools([]) == []


def test_a_long_skill_comes_in_numbered_parts_and_nothing_is_cut():
    body = "".join(f"line {i:06d}\n" for i in range(50_000))         # 600,000 characters: three parts of PART_CHARS
    offered, _ = cs.read([{"name": "long", "content": body}])
    got, n = "", 1
    while True:
        text, failed = cs.run(offered, cs.LOAD, {"name": "long", "part": n})
        assert not failed
        head, _, rest = text.partition("\n")
        assert head.startswith(f"[part {n} of 3.")
        got += rest
        if "This is the last." in head:
            break
        n += 1
    assert body.strip() in got
    assert cs.run(offered, cs.LOAD, {"name": "long", "part": 4}) == ("this skill has 3 parts", True)


def test_a_call_for_no_such_skill_or_with_arguments_that_are_not_an_object_is_refused():
    offered, _ = cs.read([{"name": "codeword", "content": CODE}])
    assert cs.run(offered, cs.LOAD, {"name": "other"}) == ("no skill of that name; the skills are codeword", True)
    assert cs.run(offered, cs.LOAD, "not json")[1] is True and cs.run(offered, cs.LOAD, "[1]")[1] is True
    assert cs.run(offered, "uhp_echo", {})[1] is True
    assert cs.run([], cs.LOAD, {"name": "codeword"})[1] is True


def test_the_note_names_each_skill_left_out_with_its_reason_as_a_typed_reply_does():
    assert cs.note([]) == ""
    assert cs.note([{"name": "dice-roller", "reason": cs.HAS_SCRIPTS}]) == (
        '_Note: the skill was not offered on this call: "dice-roller" (it runs scripts, and no commands can be run on this reply)._')
    many = [{"name": f"s{i}", "reason": "r"} for i in range(14)]
    said = cs.note(many)                       # every one named, with its reason whole
    assert said.startswith("_Note: the skills were not offered on this call: ") and said.endswith('"s13" (r)._')
    assert all(f'"s{i}" (r)' in said for i in range(14))
    long_why = "w" * 500
    assert f'"s" ({long_why})' in cs.note([{"name": "s", "reason": long_why}])


OFFICE = ("---\nname: officecli\ndescription: Create, analyze, proofread, and modify Office documents (.docx, .xlsx, "
          ".pptx) using the officecli CLI tool.\n---\n# officecli\n\nRun `officecli help`.\n")


def test_a_built_in_is_listed_by_the_name_a_person_switched_on_beside_its_own():
    """A built-in's id is its folder's name, not what a person sees or says: "officecli" is "Word, Excel and
    PowerPoint" in Settings, and a caller asks for "a PPT". Listed by its id alone, a call with the skill on told the
    caller it had no way to turn a PDF into a PowerPoint (gemini-3.8-live, 2026-12-02)."""
    office = {"name": "officecli", "title": "Word, Excel and PowerPoint", "content": OFFICE}
    offered, _ = cs.read([office, {"name": "codeword", "content": CODE}])
    block = cs.catalog(offered)
    assert ("- officecli (Word, Excel and PowerPoint): Create, analyze, proofread, and modify Office documents "
            "(.docx, .xlsx, .pptx) using the officecli CLI tool.\n") in block
    assert "- codeword: The desk's code word. Load it when someone asks for it.\n" in block      # no title: as before
    assert "- officecli: Create" in cs.catalog(cs.read([{**office, "title": "officecli"}])[0])   # one that repeats it


def test_the_list_and_load_skill_say_to_load_a_skill_before_telling_the_caller_it_cannot():
    """The same call answered "I don't have a specific tool" to a question of HOW to do what a skill covers: the list
    said to load a skill before DOING such a task, and load_skill's description, what a model reads when it looks over
    its tools, said no more. Both now say: asked whether or how, load it first; never say you cannot before that."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "runner"))
    import realtime_skills
    (load, *_) = cs.tools(cs.read([{"name": "codeword", "content": CODE}])[0])
    for text in (cs.INTRO, load["description"]):
        assert "whether or how" in text and "cannot" in text
    assert cs.INTRO == realtime_skills.INTRO                         # a typed turn on the base is told the same


def test_invalid_content_b64_is_treated_as_unreadable_while_multiline_base64_still_works():
    for name, bad in (("urlsafe", "____aGVsbG8="),
                      ("ellipsis", "aGVsbG8gd29y..."),
                      ("data-url", "data:text/plain;base64,aGVsbG8=")):
        offered, left = cs.read([{"name": name, "files": [{"path": "SKILL.md", "content_b64": bad}]}])
        assert offered == [] and left == [{"name": name, "reason": cs.NO_ENTRY}], name
        sk = {"name": "with-ref", "files": [{"path": "SKILL.md", "content": CODE},
                                            {"path": "ref.md", "content_b64": bad}]}
        offered, left = cs.read([sk])
        assert left == [] and offered[0].resources == () and offered[0].unreadable == ("ref.md",), name
    # valid base64 wrapped across lines (as `base64.encodebytes` outputs) is accepted
    multiline = base64.encodebytes(CODE.encode("utf-8")).decode("ascii")
    assert "\n" in multiline
    offered, left = cs.read([{"name": "codeword", "files": [{"path": "SKILL.md", "content_b64": multiline}]}])
    assert [s.name for s in offered] == ["codeword"] and left == []
    assert offered[0].body == "# Code word\n\nThe code word is MARIGOLD."
