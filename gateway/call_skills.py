"""A setup's skills in a voice call: a list in the call's instructions, and a tool that loads one.

A typed turn on the Realtime base offers the setup's skills the way the skill format's client guide gives for
a model that reads no files (runner/realtime_skills.py): the names and descriptions go into the session's
instructions, `load_skill` returns one skill's instructions when the model asks, and `read_skill_resource`
returns a reference file of a skill. A call is carried by the Realtime Harness, which runs a call's tools on
the MCP servers this gateway hands it and knows nothing of skills. So the gateway serves the two tools itself,
as an MCP server of the call's (app.py, POST /v1/mcp/call-skills), and puts the list in the call's
instructions. The rules are the typed turn's, so a skill is offered or left out alike on both:

- a skill that carries scripts (a file under `scripts/`, or one with a script's extension) is offered when the call
  has `run_command` (call_shell.py): its scripts are among the files read_skill_resource reads, load_skill names the
  folder the runner writes it to in the task's workspace (the folder a typed turn's skills are in), and the scripts
  run there; without the tool it is not offered, since nothing could run them;
- nor is one whose SKILL.md is missing or holds no instructions, nor one the list has no room for;
- disabling `load_skill` on the setup withdraws every skill.

Each skill left out is named with the reason (`left_out`), and the call says so in its thread (`note`), as a
typed reply does. Pure functions over the skills the gateway resolved for the setup (app.py
_harness_plugins): each {name, files: [{path, content | content_b64}]} or {name, content} (its SKILL.md).
Nothing here reads a path from the model: a resource is answered only when its path is one this module listed.
"""
from __future__ import annotations

import base64
import binascii
import dataclasses
import json
import posixpath
import re

LOAD, READ = "load_skill", "read_skill_resource"
# One tool answer. The Realtime Harness cuts a tool's output at 16,000 characters; a longer skill is handed over in
# parts, each asked for by number, so nothing is cut in silence.
PART_CHARS = 12000
DESCRIPTION_MAX = 1024          # the format's own ceiling on a description
TITLE_MAX = 80
# The list rides in the call's instructions. A realtime session's instructions and tools share one ceiling
# (16,384 tokens on gpt-realtime-2.1), which the setup's own instructions and its MCP tools also draw on.
CATALOG_CHARS = 6000
RESOURCE_BYTES = 256 * 1024     # a reference file larger than this is listed as too large to read
RESOURCES_LISTED = 40
_FRONTMATTER = re.compile(r"^﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", re.S)
_SCRIPT_SUFFIXES = frozenset((".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl",
                              ".php", ".ps1", ".bat", ".cmd", ".exe", ".jar", ".go", ".rs"))

# the typed turn's words for each reason (runner/realtime_skills.py), so a skill reads the same left out of either
NO_ENTRY = "its SKILL.md could not be read"
NO_BODY = "its SKILL.md holds no instructions"
HAS_SCRIPTS = "it runs scripts, and this base has no shell"
NO_ROOM = "the list of skills this base can carry is full"
SWITCHED_OFF = "the load_skill tool is disabled on this harness"
# Where the runner writes a Realtime setup's skills in the task's workspace (runner/server.py _write_skills, the base's
# root), each in a folder named by its rule (_skill_dir_name): what the author called it, less anything that could leave
# the folder.
SKILLS_ROOT = ".harness/skills"
_DIR_NAME_RE = re.compile(r"[^A-Za-z0-9_-]+")

# What the list opens with: a skill is something the model can do, so a question of whether or how it could do a
# task is answered from the skill, and never with "I have no tool for that" before the skill is loaded (a call with
# the Office skill on told a caller it could not make a PowerPoint, gemini-3.8-live, 2026-12-02).
INTRO = ("## Skills\n\n"
         "Each skill below is a kind of task you can do. When the caller asks for a task one of them may cover, or "
         f"asks whether or how you could do one, call `{LOAD}` with its name first and follow what it returns. "
         "Never say you cannot do something before you have loaded the skill that may cover it.\n")
LOAD_DESCRIPTION = ("Load a skill's instructions: each skill listed under Skills is a kind of task you can do. Call it "
                    "before such a task, when asked whether or how you could do one, and before saying you cannot.")


@dataclasses.dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    resources: tuple[tuple[str, str], ...] = ()   # (path, text) of each reference file the model may read
    unreadable: tuple[str, ...] = ()              # files it holds that are not text, or are too large
    folder: str = ""                              # where the runner writes it in the task's workspace
    scripted: bool = False                        # it carries scripts, which run with run_command
    title: str = ""                               # an image built-in's name as Settings shows it ("Word, Excel and PowerPoint")


def folder_of(name: str) -> str:
    """The folder a skill of this name is written to in the task's workspace (runner/server.py _skill_dir_name)."""
    return f"{SKILLS_ROOT}/{_DIR_NAME_RE.sub('-', (name or '').strip()).strip('-_') or 'skill'}"


def folder_line(folder: str) -> str:
    """What load_skill says of where a skill is, on a call that runs commands (the typed turn's words)."""
    return (f"\n\nThis skill's files are in the folder `{folder}` of the workspace. Run its scripts with "
            f"`run_command`, from that folder: `cd {folder} && ...`.")


def _files_of(sk: dict) -> list[dict]:
    files = sk.get("files")
    if not files and sk.get("content"):
        files = [{"path": "SKILL.md", "content": sk["content"]}]
    return [f for f in files or [] if isinstance(f, dict)]


def _clean(path) -> str:
    """A skill file's path as the folder holds it ("" for one that would leave the folder)."""
    p = str(path or "").replace("\\", "/").strip()
    if not p or p.startswith("/"):
        return ""
    p = posixpath.normpath(p)
    return "" if p in (".", "") or p == ".." or p.startswith("../") else p


def _text(f: dict) -> str | None:
    """A file's text, or None when it is not text or is too large to hand to the model."""
    if f.get("content_b64") is not None:
        try:
            raw = base64.b64decode(str(f["content_b64"]), validate=False)
        except (binascii.Error, ValueError):
            return None
    elif isinstance(f.get("content"), str):
        raw = f["content"].encode("utf-8", "surrogatepass")
    else:
        return None
    if len(raw) > RESOURCE_BYTES or b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _is_script(rel: str) -> bool:
    parts = rel.split("/")
    return "scripts" in parts[:-1] or posixpath.splitext(rel)[1].lower() in _SCRIPT_SUFFIXES


def _plain_frontmatter(text: str) -> dict:
    """The top-level `key: value` lines of a frontmatter, for a caller that brings no YAML reader of its own."""
    m = _FRONTMATTER.match(text)
    out = {}
    for line in (m.group(1).splitlines() if m else []):
        k, sep, v = line.partition(":")
        if sep and not line.startswith((" ", "\t")):
            out[k.strip()] = v.strip().strip("\"'")
    return out


def _description(text: str, body: str, frontmatter) -> str:
    """What the skill says it is for: its frontmatter's description, else the first line of prose of its body."""
    d = " ".join(str((frontmatter or _plain_frontmatter)(text).get("description") or "").split())
    if d:
        return d[:DESCRIPTION_MAX]
    for line in body.splitlines():
        s = line.strip().lstrip("#").strip()
        if s:
            return s[:200]
    return ""


def _title(raw) -> str:
    return " ".join(str(raw or "").split())[:TITLE_MAX]


def _line(name: str, description: str, title: str = "") -> str:
    """One skill on the list: its name, and a built-in's title beside it where the title says something the name does
    not (officecli is "Word, Excel and PowerPoint" to the person, and "PPT" to a caller)."""
    label = f"{name} ({title})" if title and title.lower() != name.lower() else name
    return f"- {label}: {description}\n" if description else f"- {label}\n"


def read(skills: list | None, disabled: list | None = None, frontmatter=None,
         scripts: bool = False) -> tuple[list[Skill], list[dict]]:
    """The skills a call can offer, and [{"name", "reason"}] for each it cannot, in the order given. `frontmatter`
    reads a SKILL.md's frontmatter into its fields (the gateway's own reader, which every SKILL.md it reads goes
    through); without one, its plain `key: value` lines. `scripts`: the call has run_command, so a skill that carries
    scripts is offered."""
    out: list[Skill] = []
    left_out: list[dict] = []
    room = CATALOG_CHARS - len(INTRO)
    seen: set[str] = set()
    for sk in skills or []:
        if not isinstance(sk, dict):
            continue
        name = str(sk.get("name") or sk.get("id") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        files = {}
        for f in _files_of(sk):
            rel = _clean(f.get("path"))
            if rel and rel not in files:
                files[rel] = f
        entry = next((r for r in files if r.lower() == "skill.md"), "")
        text = _text(files[entry]) if entry else None
        if text is None:
            left_out.append({"name": name, "reason": NO_ENTRY})
            continue
        m = _FRONTMATTER.match(text)
        body = (text[m.end():] if m else text).strip()
        if not body:
            left_out.append({"name": name, "reason": NO_BODY})
            continue
        rels = sorted(r for r in files if r != entry)
        scripted = any(_is_script(r) for r in rels)
        if scripted and not scripts:
            left_out.append({"name": name, "reason": HAS_SCRIPTS})
            continue
        resources, unreadable = [], []
        for r in rels:
            t = _text(files[r])
            if t is None:
                unreadable.append(r)
            else:
                resources.append((r, t))
        description = _description(text, body, frontmatter)
        title = _title(sk.get("title"))
        cost = len(_line(name, description, title))
        if cost > room:
            left_out.append({"name": name, "reason": NO_ROOM})
            continue
        room -= cost
        out.append(Skill(name=name, description=description, body=body, resources=tuple(resources),
                         unreadable=tuple(unreadable), folder=folder_of(name), scripted=scripted, title=title))
    if out and LOAD in {str(t) for t in disabled or []}:
        left_out += [{"name": s.name, "reason": SWITCHED_OFF} for s in out]
        out = []
    return out, left_out


def catalog(skills: list[Skill]) -> str:
    """The list that goes into the call's instructions; "" with no skills, so a setup without any is told nothing."""
    if not skills:
        return ""
    return INTRO + "\n" + "".join(_line(s.name, s.description, s.title) for s in skills)


def with_catalog(instructions: str, skills: list[Skill]) -> str:
    block = catalog(skills)
    if not block:
        return instructions
    return (instructions.rstrip() + "\n\n" + block) if instructions.strip() else block


def note(left_out: list[dict]) -> str:
    """The sentence the call's thread says about the skills it left out, in a typed reply's words; "" for none."""
    left = [(str(s.get("name") or ""), str(s.get("reason") or "")) for s in left_out or []
            if isinstance(s, dict) and s.get("name")]
    if not left:
        return ""
    said = "; ".join(f'"{n}" ({why[:120]})' if why else f'"{n}"' for n, why in left[:12])
    more = f", and {len(left) - 12} more" if len(left) > 12 else ""
    word = "skill was" if len(left) == 1 else "skills were"
    return f"_Note: the {word} not offered on this call: {said}{more}._"


def tools(skills: list[Skill]) -> list[dict]:
    """The MCP tools the call's skills server lists: load_skill, and read_skill_resource where a skill has a
    reference file. None for no skills."""
    if not skills:
        return []
    names = sorted(s.name for s in skills)
    out = [{"name": LOAD, "description": LOAD_DESCRIPTION,
            "inputSchema": {"type": "object", "additionalProperties": False, "required": ["name"],
                            "properties": {"name": {"type": "string", "enum": names},
                                           "part": {"type": "integer", "minimum": 1,
                                                    "description": "For a skill that says it has more than one part."}}}}]
    with_files = sorted(s.name for s in skills if s.resources)
    if with_files:
        out.append({"name": READ, "description": "Read a reference file of a skill, by the path the skill's instructions list.",
                    "inputSchema": {"type": "object", "additionalProperties": False, "required": ["name", "path"],
                                    "properties": {"name": {"type": "string", "enum": with_files},
                                                   "path": {"type": "string"},
                                                   "part": {"type": "integer", "minimum": 1}}}})
    return out


def _parts(text: str) -> list[str]:
    return [text[i:i + PART_CHARS] for i in range(0, len(text), PART_CHARS)] or [""]


def _part_of(text: str, arguments: dict, what: str) -> tuple[str, bool]:
    parts = _parts(text)
    try:
        n = int(arguments.get("part") or 1)
    except (TypeError, ValueError):
        return "part is a number, starting at 1", True
    if not 1 <= n <= len(parts):
        return f"{what} has {len(parts)} part{'' if len(parts) == 1 else 's'}", True
    out = parts[n - 1]
    if len(parts) > 1:
        more = f" Call again with part {n + 1} for the next." if n < len(parts) else " This is the last."
        out = f"[part {n} of {len(parts)}.{more}]\n" + out
    return out, False


def run(skills: list[Skill], name: str, arguments, shell: bool = False) -> tuple[str, bool]:
    """One call of a skill tool: (the text the model reads, whether it is an error). `shell`: the call has
    run_command, and load_skill says where the skill's files are in the workspace."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError:
            return "the arguments are not JSON", True
    if not isinstance(arguments, dict):
        return "the arguments are not a JSON object", True
    by = {s.name: s for s in skills}
    if name not in (LOAD, READ) or not by or (name == READ and not any(s.resources for s in skills)):
        return f"No tool named {name!r} on this server.", True
    skill = by.get(str(arguments.get("name") or ""))
    if skill is None:
        return "no skill of that name; the skills are " + ", ".join(sorted(by)), True
    if name == LOAD:
        text = f'<skill_content name="{skill.name}">\n{skill.body}\n</skill_content>'
        if shell and skill.folder:
            text += folder_line(skill.folder)
        if skill.resources:
            listed = [p for p, _ in skill.resources[:RESOURCES_LISTED]]
            text += f"\n\nReference files of this skill, read with `{READ}`:\n" + "".join(f"- {p}\n" for p in listed)
            if len(skill.resources) > len(listed):
                text += f"- and {len(skill.resources) - len(listed)} more\n"
        if skill.unreadable:
            text += ("\n\nFiles of this skill that cannot be read here (not text, or too large): "
                     + ", ".join(skill.unreadable[:RESOURCES_LISTED]) + "\n")
        return _part_of(text, arguments, "this skill")
    rel = _clean(str(arguments.get("path") or "").strip().removeprefix("./"))
    found = next((t for p, t in skill.resources if p == rel), None)
    if found is None:
        return (f"the skill {skill.name} has no file at that path; its files are "
                + (", ".join(p for p, _ in skill.resources[:RESOURCES_LISTED]) or "none")), True
    return _part_of(found, arguments, "this file")
