"""A skill in the person's own project reaches kimi and vibe (project_skills.py).

The turns go through /turn with a stand-in for the CLI, which writes down what it was started with and what the named
folders hold at that moment; both real programs keep the first of two skills with one name, and so does `told`. The rest
calls the module itself. No agent program is started."""
from __future__ import annotations

import json
import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_turn_start_configuration import _hydrate, _turn, box  # noqa: E402,F401  (box is a fixture)
import vibe_store_fixture  # noqa: E402

import project_skills as ps  # noqa: E402
import server as rs  # noqa: E402

BASES = ("kimi", "vibe")
OWN = {"kimi": ".kimi-code/skills", "vibe": ".vibe/skills"}
KIMI_SID = "session_ce4ef4a0-1606-430e-89fd-f228abfda9e7"
VIBE_SID = "0199aaaa-bbbb-7ccc-8ddd-eeeeffff0001"


def _skill(name: str, word: str) -> str:
    return f"---\nname: {name}\ndescription: {word}\n---\nDo it.\n"


def _put(root: pathlib.Path, files: dict) -> None:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body if isinstance(body, bytes) else body.encode())


def _stand_in(box, monkeypatch, base: str) -> pathlib.Path:
    report = box["out"] / f"{base}.jsonl"
    script = box["bin"] / base
    script.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys, tomllib
argv = sys.argv[1:]
if {base!r} == "kimi":
    dirs, conf = [argv[i + 1] for i, x in enumerate(argv) if x == "--skills-dir"], {{}}
else:
    conf = tomllib.loads((pathlib.Path(os.environ["VIBE_HOME"]) / "config.toml").read_text())
    dirs = conf.get("skill_paths") or [str(pathlib.Path(os.environ["VIBE_HOME"]) / "skills")]
held = [{{str(p.relative_to(d)): p.read_bytes().decode("latin-1")[:400] for p in sorted(pathlib.Path(d).rglob("*")) if p.is_file()}}
        for d in dirs]
with open({str(report)!r}, "a") as fh:
    fh.write(json.dumps({{"argv": argv, "dirs": dirs, "held": held, "named": "skill_paths" in conf, "uid": os.getuid(),
                         "owners": sorted({{p.lstat().st_uid for d in dirs for p in pathlib.Path(d).rglob("*")}})}}) + "\\n")
""")
    script.chmod(0o755)
    if base == "vibe":
        monkeypatch.setattr(rs, "VIBE_BIN", str(script))
    return report


def _start(box, monkeypatch, base: str, skills=(), resumed=False) -> dict:
    """One turn; what the CLI was started with."""
    report = _stand_in(box, monkeypatch, base)
    body = {"backend": base, "provider": "openai-api", "prompt": "hi",
            "skills": [{"name": n, "content": _skill(n, w)} for n, w in skills],
            "auth": {"api_key": "k", "base_url": "http://127.0.0.1:9/v1"}}
    if resumed:
        body["resume_session_id"] = KIMI_SID if base == "kimi" else VIBE_SID
    _turn(box, body)
    got = [json.loads(x) for x in report.read_text().splitlines()][-1]
    assert (("-r" if base == "kimi" else "--resume") in got["argv"]) is resumed
    return got


def _session(box, base: str) -> None:
    """A folder with a conversation in it that the CLI can go on with."""
    if base == "kimi":
        _hydrate(box, {"a.txt": "a\n", f".harness/home/.kimi-code/sessions/wd_x/{KIMI_SID}/state.json": "{}"})
    else:
        _hydrate(box, {"a.txt": "a\n", **{".harness/vibe/home/" + k: v.decode("latin-1")
                                          for k, v in vibe_store_fixture.at_rest(VIBE_SID).items()}})


def told(got: dict) -> dict[str, str]:
    """skill name -> its description, the first of two with one name, folder by folder in the order they are named."""
    out: dict[str, str] = {}
    for held in got["held"]:
        for rel, text in held.items():
            if rel.endswith(".md") and text.startswith("---\n"):
                head = dict(x.split(": ", 1) for x in text.split("---\n")[1].splitlines())
                out.setdefault(head["name"], head["description"])
    return out


def _tree(d) -> set[str]:
    return {str(p.relative_to(d)) for p in pathlib.Path(d).rglob("*") if not p.is_dir()}


# ── through a turn ────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("resumed", (False, True), ids=("new", "resumed"))
@pytest.mark.parametrize("given", (False, True), ids=("alone", "beside-the-harness's"))
@pytest.mark.parametrize("base", BASES)
def test_a_skill_of_the_project_reaches_the_call(box, monkeypatch, base, given, resumed):
    _session(box, base)
    _put(box["ws"], {f"{OWN[base]}/own/SKILL.md": _skill("own", "FROM-OWN"),
                     ".agents/skills/note/SKILL.md": _skill("note", "FROM-AGENTS")})
    got = _start(box, monkeypatch, base, [("stamp", "FROM-HARNESS")] if given else [], resumed)
    want = {"own": "FROM-OWN", "note": "FROM-AGENTS"} | ({"stamp": "FROM-HARNESS"} if given else {})
    assert told(got) == want
    project = {os.path.realpath(box["ws"] / x) for x in (OWN[base], ".agents/skills")}
    assert not project & {os.path.realpath(d) for d in got["dirs"]}, "the project's folder itself was named"


@pytest.mark.parametrize("base", BASES)
def test_the_harness_s_skill_comes_before_the_project_s_of_the_same_name(box, monkeypatch, base):
    _session(box, base)
    _put(box["ws"], {f"{OWN[base]}/stamp/SKILL.md": _skill("stamp", "FROM-OWN"), f"{OWN[base]}/two/SKILL.md": _skill("two", "FROM-OWN"),
                     ".agents/skills/stamp/SKILL.md": _skill("stamp", "FROM-AGENTS"), ".agents/skills/two/SKILL.md": _skill("two", "FROM-AGENTS")})
    got = _start(box, monkeypatch, base, [("stamp", "FROM-HARNESS")])
    assert told(got) == {"stamp": "FROM-HARNESS", "two": "FROM-OWN"}


@pytest.mark.parametrize("base", BASES)
def test_a_project_without_skills_changes_nothing_in_the_call(box, monkeypatch, base):
    _session(box, base)
    got = _start(box, monkeypatch, base)
    assert "--skills-dir" not in got["argv"] and not got["named"] and told(got) == {}
    got = _start(box, monkeypatch, base, [("stamp", "FROM-HARNESS")])
    assert got["argv"].count("--skills-dir") == (1 if base == "kimi" else 0) and not got["named"] and told(got) == {"stamp": "FROM-HARNESS"}


@pytest.mark.parametrize("base", BASES)
def test_a_skill_taken_out_of_the_project_is_not_in_the_next_turn(box, monkeypatch, base):
    _session(box, base)
    _put(box["ws"], {".agents/skills/note/SKILL.md": _skill("note", "ONE"), ".agents/skills/old/SKILL.md": _skill("old", "TWO")})
    first = _start(box, monkeypatch, base)
    assert set(told(first)) == {"note", "old"}
    (box["ws"] / ".agents/skills/old/SKILL.md").unlink()
    second = _start(box, monkeypatch, base)
    assert told(second) == {"note": "ONE"} and second["dirs"] == first["dirs"]


@pytest.mark.parametrize("base", BASES)
def test_only_skills_are_handed_over_and_the_unfit_are_left_out_whole(box, monkeypatch, base, capfd):
    _session(box, base)
    ws, away = box["ws"], box["tmp"] / "away"
    _put(away, {"folder/SKILL.md": _skill("linked", "ELSEWHERE"), "file.md": "ELSEWHERE\n", "SKILL.md": _skill("head", "ELSEWHERE")})
    _put(ws, {
        ".agents/skills/note/SKILL.md": _skill("note", "GOOD"), ".agents/skills/note/scripts/run.sh": "#!/bin/sh\n",
        ".agents/skills/note/.env": "SETTINGS=1\n",
        # beside the skills, and beside the skills folder
        ".agents/skills/config.toml": "SETTINGS=1\n", ".agents/skills/hooks.toml": "HOOKS\n", ".agents/skills/tools/t.py": "TOOLS\n",
        OWN[base].split("/")[0] + "/config.toml": "SETTINGS=1\n", OWN[base].split("/")[0] + "/hooks.toml": "HOOKS\n",
        OWN[base].split("/")[0] + "/tools/t.py": "TOOLS\n", OWN[base].split("/")[0] + "/mcp.json": "{}",
        ".agents/skills/inner/SKILL.md": _skill("inner", "BAD"), ".agents/skills/head/a.md": "a\n",
        ".agents/skills/second/SKILL.md": _skill("second", "BAD"),
        ".agents/skills/large/SKILL.md": _skill("large", "BAD"), ".agents/skills/large/data.bin": b"\0" * (ps.MAX_FILE + 1)})
    (ws / ".agents/skills/note/scripts/run.sh").chmod(0o755)
    os.symlink(away / "folder", ws / ".agents/skills/linked")
    os.symlink(away / "file.md", ws / ".agents/skills/inner/more.md")
    os.symlink(away / "SKILL.md", ws / ".agents/skills/head/SKILL.md")
    os.link(away / "file.md", ws / ".agents/skills/second/more.md")
    got = _start(box, monkeypatch, base)
    held = {rel: text for one in got["held"] for rel, text in one.items()}
    assert set(held) == {"note/SKILL.md", "note/scripts/run.sh"}
    assert not [w for w in ("ELSEWHERE", "SETTINGS", "HOOKS", "TOOLS", "BAD") if w in json.dumps(got["held"])]
    said = [x for x in capfd.readouterr().out.splitlines() if x.startswith("[project-skills]")]
    # the two skills with a linked file and the one with a second name; the large one; the folder that lies elsewhere
    assert said == ["[project-skills] .agents/skills: left out: a skill, whole: not a plain file (3 times)",
                    "[project-skills] .agents/skills: left out: a skill, whole: a file too large",
                    "[project-skills] .agents/skills: left out: a skill, whole: not in the project"]


# ── the module ────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def ws(tmp_path):
    (tmp_path / "ws/.harness/home").mkdir(parents=True)
    return tmp_path / "ws"


def test_the_copy_is_made_new_each_time(ws):
    _put(ws, {".agents/skills/note/SKILL.md": _skill("note", "x"), f"{ps.COPIES}/agents/left/SKILL.md": "old", f"{ps.COPIES}/other": "old"})
    [d] = ps.copy(str(ws), "vibe")
    assert d == str(ws / ps.COPIES / "agents") and _tree(ws / ps.COPIES) == {"agents/note/SKILL.md"}


def test_what_stands_at_the_copies_name_is_replaced_and_never_written_through(ws, tmp_path):
    _put(ws, {".agents/skills/note/SKILL.md": _skill("note", "x")})
    _put(tmp_path / "away", {"agents/keep": "k"})
    os.symlink(tmp_path / "away", ws / ps.COPIES)
    ps.copy(str(ws), "kimi")
    assert _tree(tmp_path / "away") == {"agents/keep"} and not (ws / ps.COPIES).is_symlink()
    assert _tree(ws / ps.COPIES) == {"agents/note/SKILL.md"}


def test_a_skills_folder_that_is_not_a_plain_folder_is_not_read_and_an_empty_one_is_named(ws, tmp_path, capfd):
    _put(tmp_path / "away", {"skills/note/SKILL.md": _skill("note", "x")})
    os.symlink(tmp_path / "away", ws / ".agents")
    for base in BASES:
        [d] = ps.copy(str(ws), base)
        assert os.path.isdir(d) and _tree(d) == set()
    assert capfd.readouterr().out.count("the whole folder: not in the project") == 2


def test_where_no_copy_can_be_made_a_folder_that_is_not_there_is_named(ws, capfd):
    _put(ws, {".agents/skills/note/SKILL.md": _skill("note", "x")})
    (ws / ".harness/home").rmdir()
    (ws / ".harness/home").write_text("a file")
    for base in BASES:
        [d] = ps.copy(str(ws), base)
        assert not os.path.exists(d)
    assert capfd.readouterr().out.count("none this turn") == 2


def test_a_copy_can_be_read_and_keeps_what_can_be_run(ws):
    _put(ws, {".agents/skills/note/SKILL.md": _skill("note", "x"), ".agents/skills/note/run.sh": "#!/bin/sh\n"})
    (ws / ".agents/skills/note/run.sh").chmod(0o700)
    (ws / ".agents/skills/note/SKILL.md").chmod(0o666)
    before = os.umask(0o077)
    try:
        [d] = ps.copy(str(ws), "kimi")
    finally:
        os.umask(before)
    mode = lambda p: (pathlib.Path(d) / p).stat().st_mode & 0o777   # noqa: E731
    assert (mode("note"), mode("note/run.sh"), mode("note/SKILL.md")) == (0o755, 0o755, 0o644)


def test_single_files_and_groups_are_kimi_s_alone(ws):
    _put(ws, {".agents/skills/short.md": _skill("short", "x"), ".agents/skills/group/a/SKILL.md": _skill("a", "x"),
              ".agents/skills/group/readme.md": "r", ".agents/skills/note/SKILL.md": _skill("note", "x")})
    [d] = ps.copy(str(ws), "vibe")
    assert _tree(d) == {"note/SKILL.md"}
    [d] = ps.copy(str(ws), "kimi")
    assert _tree(d) == {"note/SKILL.md", "short.md", "group/a/SKILL.md"}


@pytest.mark.parametrize("limit, value, kept", (("MAX_SKILLS", 1, {"a"}), ("MAX_ALL", 150, {"a"}), ("MAX_LOOKED_AT", 5, {"a"}),
                                                ("MAX_FILES", 2, {"a"}), ("MAX_SKILL", 100, {"a"}), ("MAX_DEPTH", 1, {"a"})))
def test_the_limits_hold(ws, monkeypatch, limit, value, kept):
    _put(ws, {".agents/skills/a/SKILL.md": "a" * 60, ".agents/skills/b/SKILL.md": "b" * 60, ".agents/skills/b/deep/more.md": "b" * 60})
    [d] = ps.copy(str(ws), "vibe")
    assert {x.split("/")[0] for x in _tree(d)} == {"a", "b"}
    monkeypatch.setattr(ps, limit, value)
    [d] = ps.copy(str(ws), "vibe")
    assert {x.split("/")[0] for x in _tree(d)} == kept


@pytest.mark.parametrize("name", ("link", "second"))
def test_a_file_is_judged_when_it_is_open(tmp_path, name):
    """A name can stand for something else by the time it is opened: the open file is what counts."""
    (tmp_path / "real").write_text("x")
    os.symlink(tmp_path / "real", tmp_path / "link")
    (tmp_path / "one").write_text("y")
    os.link(tmp_path / "one", tmp_path / "second")
    fd = os.open(tmp_path, os.O_RDONLY)
    try:
        assert ps._read(fd, "real")[0] == b"x"
        with pytest.raises(ps._Unfit, match="not a plain file"):
            ps._read(fd, name)
    finally:
        os.close(fd)


def test_a_folder_is_judged_when_it_is_open(tmp_path):
    (tmp_path / "real").mkdir()
    os.symlink(tmp_path / "real", tmp_path / "link")
    fd = os.open(tmp_path, os.O_RDONLY)
    try:
        os.close(ps._open_dir(fd, "real"))
        with pytest.raises(ps._Unfit, match="not a plain folder"):
            ps._open_dir(fd, "link")
    finally:
        os.close(fd)


# ── links that stay in the project ────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("base", BASES)
def test_a_skill_linked_from_inside_the_project_reaches_the_call(box, monkeypatch, base):
    """The two ways repositories do it: every skill a link, or the whole folder one."""
    _session(box, base)
    _put(box["ws"], {"shared/note/SKILL.md": _skill("note", "ONE-PLACE"), "shared/note/more/a.md": "a\n",
                     ".claude/skills/own/SKILL.md": _skill("own", "OTHER-PLACE")})
    (box["ws"] / ".agents/skills").mkdir(parents=True)
    os.symlink("../../shared/note", box["ws"] / ".agents/skills/note")
    (box["ws"] / OWN[base]).parent.mkdir()
    os.symlink("../.claude/skills", box["ws"] / OWN[base])
    got = _start(box, monkeypatch, base)
    assert told(got) == {"own": "OTHER-PLACE", "note": "ONE-PLACE"}
    assert not [p for d in got["dirs"] for p in pathlib.Path(d).rglob("*") if p.is_symlink()]


def _linked(ws, tmp_path, text) -> tuple[set[str], pathlib.Path]:
    _put(tmp_path / "away", {"s/SKILL.md": _skill("away", "ELSEWHERE")})
    _put(ws, {"real/s/SKILL.md": _skill("real", "HERE"), ".harness/home/s/SKILL.md": _skill("ours", "RUNNER"), ".git/s/SKILL.md": _skill("git", "GIT")})
    (ws / ".agents/skills").mkdir(parents=True)
    os.symlink(text.format(ws=ws, away=tmp_path / "away"), ws / ".agents/skills/s")
    [d] = ps.copy(str(ws), "vibe")
    return _tree(d), pathlib.Path(d)


@pytest.mark.parametrize("text", ("../../real/s", "../../real/../real/./s/", "../../hop/s", "../../up/.agents/../real/s", "../../far3/s"))
def test_a_link_inside_is_read_from_where_it_leads(ws, tmp_path, text):
    os.symlink("real", ws / "hop")
    for i in range(3, 9):                              # with the skill's own, eight links
        os.symlink(f"far{i + 1}", ws / f"far{i}")
    os.symlink("real", ws / "far9")
    os.symlink(".", ws / "up")
    tree, d = _linked(ws, tmp_path, text)
    assert tree == {"s/SKILL.md"} and "HERE" in (d / "s/SKILL.md").read_text()


@pytest.mark.parametrize("text", ("{away}/s", "{ws}/real/s", "../../../away/s", "../../out/s", "../../../ws/real/s", "../../../real/s", "../../.harness/home/s",
                                  "../../.git/s", "../../round", "../../chain/s", "../../real2/s", "../../far2/s", "../../nothing", "../../real/s/SKILL.md"))
def test_a_link_that_leaves_the_project_or_leads_nowhere_is_left_out(ws, tmp_path, text, capfd):
    os.symlink("../away", ws / "out")
    os.symlink("round", ws / "round")
    _put(ws, {"real2/other/a.md": "a\n"})
    os.symlink("../../away/s", ws / "real2/s")          # a folder of the project in which the name is a link out
    os.symlink("chain2", ws / "chain")                 # a link to a link to a folder outside
    os.symlink("../away", ws / "chain2")
    for i in range(2, 9):                              # with the skill's own, nine links
        os.symlink(f"far{i + 1}", ws / f"far{i}")
    os.symlink("real", ws / "far9")
    tree, _ = _linked(ws, tmp_path, text)
    assert tree == set() and capfd.readouterr().out.count("left out: a skill, whole: ") == 1


def test_a_linked_folder_of_skills_is_no_skill(ws):
    _put(ws, {"real/s/SKILL.md": _skill("real", "HERE")})
    (ws / ".agents/skills").mkdir(parents=True)
    os.symlink("../..", ws / ".agents/skills/all")
    for base in BASES:
        [d] = ps.copy(str(ws), base)
        assert _tree(d) == set()


def test_the_files_of_a_linked_skill_are_held_to_the_same(ws, tmp_path, monkeypatch):
    """A second name of a file, in the skill or elsewhere in the project, a link among its files, a file too large; and
    the limits of a turn count a skill for each of its names."""
    _put(ws, {f"real/{n}/SKILL.md": _skill(n, "x") for n in ("good", "twice", "other", "inner", "large")})
    (ws / ".agents/skills").mkdir(parents=True)
    os.link(ws / "real/twice/SKILL.md", ws / "real/twice/again.md")
    os.link(ws / "real/other/SKILL.md", ws / "notes.md")
    os.symlink("SKILL.md", ws / "real/inner/more.md")
    _put(ws, {"real/large/data.bin": b"\0" * (ps.MAX_FILE + 1)})
    for n in ("good", "twice", "other", "inner", "large"):
        os.symlink(f"../../real/{n}", ws / ".agents/skills" / n)
    os.symlink("../../real/good", ws / ".agents/skills/good2")
    [d] = ps.copy(str(ws), "kimi")
    assert _tree(d) == {"good/SKILL.md", "good2/SKILL.md"}
    monkeypatch.setattr(ps, "MAX_SKILLS", 1)
    [d] = ps.copy(str(ws), "kimi")
    assert _tree(d) == {"good/SKILL.md"}


def test_the_place_is_asked_of_the_open_folder(ws, tmp_path, monkeypatch):
    """The folder is moved out of the project after its name was opened: it is no longer in the project."""
    real, moved = ps._place_of, []

    def after_a_move(root, fd):
        if (ws / "real/s").exists() and os.path.samestat(os.fstat(fd), os.stat(ws / "real/s")):
            (ws / "real/s").rename(tmp_path / "moved")
            moved.append(1)
        return real(root, fd)

    monkeypatch.setattr(ps, "_place_of", after_a_move)
    tree, _ = _linked(ws, tmp_path, "../../real/s")
    assert moved and tree == set()


@pytest.mark.parametrize("when", ("the link", "its target", "a folder on the way"))
def test_a_link_changed_while_it_is_read_leads_nowhere_else(ws, tmp_path, monkeypatch, when):
    """The names change between the look at the link and the opening: what is opened is still opened name by name."""
    real, done = os.readlink, []

    def then_changed(name, **kw):
        text = real(name, **kw)
        if not done:
            done.append(name)
            what = {"the link": ws / ".agents/skills/s", "its target": ws / "real/s", "a folder on the way": ws / "real"}[when]
            what.rename(tmp_path / "moved")
            os.symlink(tmp_path / "away" / ("" if when == "a folder on the way" else "s"), what)
        return text

    monkeypatch.setattr(ps.os, "readlink", then_changed)
    tree, d = _linked(ws, tmp_path, "../../real/s")
    assert done and "ELSEWHERE" not in "".join((d / x).read_text() for x in tree)
    assert tree == ({"s/SKILL.md"} if when == "the link" else set())      # the text already read still leads inside


@pytest.mark.parametrize("folder", (".harness/home", ".git"))
def test_a_link_to_a_link_to_the_runner_s_or_the_repository_s_folder_is_left_out(ws, tmp_path, folder):
    os.symlink(folder, ws / "kept")
    os.symlink("kept/s", ws / "again")
    tree, _ = _linked(ws, tmp_path, "../../again")
    assert (ws / ".agents/skills/s/SKILL.md").exists() and tree == set()


def test_the_folder_above_after_a_link_is_the_one_above_where_the_link_leads(ws, tmp_path):
    """`..` behind a link: from the place the link leads to, as the system reads it, and not from where the link stands."""
    _put(ws, {"deep/er/x/a.md": "a\n", "deep/er/s/SKILL.md": _skill("below", "HERE-BELOW"), "s/SKILL.md": _skill("top", "AT-THE-TOP")})
    os.symlink("deep/er/x", ws / "jump")
    tree, d = _linked(ws, tmp_path, "../../jump/../s")
    assert tree == {"s/SKILL.md"} and "HERE-BELOW" in (d / "s/SKILL.md").read_text()


def test_the_folder_above_after_a_link_can_leave_the_project_no_more_than_any(ws, tmp_path):
    (ws / "one").mkdir()
    os.symlink("one", ws / "jump")
    tree, _ = _linked(ws, tmp_path, "../../jump/../../away/s")
    assert (ws / ".agents/skills/s/SKILL.md").exists() and tree == set()


def test_a_folder_swapped_for_a_link_between_the_look_and_the_opening_leads_nowhere_else(ws, tmp_path, monkeypatch):
    """A skill's folder is a plain folder when it is looked at, and a link to a folder outside when it is opened."""
    _put(tmp_path / "away", {"s/SKILL.md": _skill("away", "ELSEWHERE")})
    _put(ws, {".agents/skills/s/SKILL.md": _skill("s", "HERE")})
    real, done = ps._kind, []

    def then_swapped(dfd, name):
        kind = real(dfd, name)
        if name == "s" and not done:
            done.append(kind)
            (ws / ".agents/skills/s").rename(tmp_path / "moved")
            os.symlink(tmp_path / "away/s", ws / ".agents/skills/s")
        return kind

    monkeypatch.setattr(ps, "_kind", then_swapped)
    [d] = ps.copy(str(ws), "vibe")
    assert done == ["dir"] and _tree(d) == set()


def test_the_links_of_a_turn_are_limited(ws, monkeypatch, capfd):
    _put(ws, {"real/s/SKILL.md": _skill("s", "x"), ".agents/skills/z/SKILL.md": _skill("z", "x")})
    for n in "abc":
        os.symlink("../../real/s", ws / ".agents/skills" / n)
    assert ps.MAX_LINKS_ALL == 200
    monkeypatch.setattr(ps, "MAX_LINKS_ALL", 3)
    [d] = ps.copy(str(ws), "vibe")
    assert _tree(d) == {f"{n}/SKILL.md" for n in "abcz"} and "links" not in capfd.readouterr().out
    monkeypatch.setattr(ps, "MAX_LINKS_ALL", 2)
    [d] = ps.copy(str(ws), "vibe")
    assert _tree(d) == {"a/SKILL.md", "b/SKILL.md"} and "every further skill: more than 2 links" in capfd.readouterr().out


def test_a_skills_folder_that_is_one_link_too_many_ends_no_turn(ws, monkeypatch, capfd):
    (ws / "shared").mkdir()
    (ws / ".agents").mkdir()
    os.symlink("../shared", ws / ".agents/skills")
    monkeypatch.setattr(ps, "MAX_LINKS_ALL", 0)
    [d] = ps.copy(str(ws), "kimi")
    assert os.path.isdir(d) and _tree(d) == set() and "the whole folder: more than 0 links" in capfd.readouterr().out
