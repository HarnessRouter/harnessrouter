"""Skills on a base whose model reads no files: a list in the instructions, and a tool that loads one.

A skill is a folder with a SKILL.md: a name and a description up front, instructions below, and
sometimes reference files and scripts beside it (agentskills.io). An agent with a file tool reads
the folder itself. A realtime model has none, so this is the route the format's own client guide
gives for that case: the names and descriptions go into the session's instructions, and a function
tool returns a skill's instructions when the model asks for them. A second tool returns a
reference file of a skill, where a skill has any.

The runner has already written the turn's skills into the workspace (server.py _write_skills,
`.harness/skills/<name>/`) and hands this base their names, descriptions and entry files. Nothing
here trusts a path from the model: a resource is read only when its path is one this module
listed, and only from inside the skill's own folder.

SCRIPTS RUN WITH `run_command` (realtime_shell.py), in the task's sandbox, where the turn has it. A
skill that carries scripts is then offered like any other: its scripts are among the files
`read_skill_resource` reads, and `load_skill` names the skill's folder in the workspace, where the
runner wrote it, so the model can locate them. Where the turn has no `run_command` (the setup
disabled it, or the instance runs tasks without a sandbox) such a skill cannot do what its
instructions say, and is not offered.

WHAT IS LEFT OUT, AND SAID. A skill that carries scripts on a turn with no `run_command`, and one whose
SKILL.md is missing or empty. Each is named with its reason
(`left_out`), which the driver emits as `system/skills_unavailable`: a person is told, the model is
not offered half a skill.

No dependency beyond the standard library: the driver imports this in the Realtime Harness's own
environment, and the runner's tests import it in theirs.
"""
from __future__ import annotations

import dataclasses
import json
import pathlib
import re

LOAD, READ = "load_skill", "read_skill_resource"
# One tool answer, at most what the provider takes in one item: 256,000 characters (measured on gpt-realtime-2.1),
# less room for the part's own line; the same size as a call's parts (gateway/call_skills.py PART_CHARS). A longer
# skill or file is handed over in parts, each asked for by number and each saying how many there are, so every part
# is reachable and nothing is cut. Nothing else here has a length or count of ours: every skill is listed with its
# description and title whole, and every reference file is readable and named.
PART_CHARS = 250_000
# The list rides in the instructions of every turn. A realtime session's instructions and tools share one ceiling
# (16,384 tokens on gpt-realtime-2.1, as its API reports when exceeded): over it the provider drops the set-up whole
# and the model runs with none of it. A turn whose instructions are longer than its model takes is refused before
# anything is opened, naming both (instructions_refusal), never cut to fit.
INSTRUCTIONS_TOKENS = {"gpt-realtime-2.1": 16_384}
INSTRUCTIONS_TOO_LONG = ("This turn's instructions are longer than its model takes: about {asked} tokens, and the model "
                         "takes {most}: the agent's instructions and the list of its skills among them. Turn some skills "
                         "off, or shorten the agent's instructions.")
_FRONTMATTER = re.compile(r"^﻿?---[ \t]*\r?\n.*?\r?\n---[ \t]*(?:\r?\n|$)", re.S)
_SCRIPT_SUFFIXES = frozenset((".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl",
                              ".php", ".ps1", ".bat", ".cmd", ".exe", ".jar", ".go", ".rs"))

NO_ENTRY = "its SKILL.md could not be read"
NO_BODY = "its SKILL.md holds no instructions"
HAS_SCRIPTS = "it runs scripts, and no commands can be run on this reply"
NAME_TAKEN = "an MCP server has a tool named {name}"
SWITCHED_OFF = "the load_skill tool is switched off for this agent"

# The call's words (gateway/call_skills.py INTRO), held equal by its tests.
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
    root: pathlib.Path
    body: str
    resources: tuple[str, ...] = ()         # reference files the model may read, relative to the folder
    unreadable: tuple[str, ...] = ()        # files it holds that are not text
    folder: str = ""                        # the folder in the workspace, relative to it, where the runner wrote it
    scripted: bool = False                  # it carries scripts, which run with run_command
    title: str = ""                         # an image built-in's name as Settings shows it


def _inside(root: pathlib.Path, path: pathlib.Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def _is_script(rel: pathlib.PurePosixPath) -> bool:
    return "scripts" in rel.parts[:-1] or rel.suffix.lower() in _SCRIPT_SUFFIXES


def _read_text(path: pathlib.Path) -> str | None:
    """A file's text, whole, or None when it is not text (a long one is handed over in parts, _part_of)."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def read(cwd: str | pathlib.Path, metas: list | None, scripts: bool = False) -> tuple[list[Skill], list[dict]]:
    """The skills this base can offer, and [{"name", "reason"}] for each it cannot.

    `metas` is what the runner wrote: [{"name", "desc", "entry"}], `entry` the SKILL.md's path
    relative to the workspace. `scripts`: the turn has run_command, so a skill that carries scripts
    is offered, its scripts among the files it reads."""
    cwd = pathlib.Path(cwd)
    skills: list[Skill] = []
    left_out: list[dict] = []
    seen: set[str] = set()
    for m in metas or []:
        if not isinstance(m, dict):
            continue
        name = str(m.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        entry = cwd / str(m.get("entry") or "")
        root = entry.parent
        text = _read_text(entry) if entry.name.lower() == "skill.md" and _inside(cwd, entry) else None
        if text is None:
            left_out.append({"name": name, "reason": NO_ENTRY})
            continue
        body = _FRONTMATTER.sub("", text, count=1).strip()
        if not body:
            left_out.append({"name": name, "reason": NO_BODY})
            continue
        resources, unreadable, scripted = [], [], False
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            rel = pathlib.PurePosixPath(path.relative_to(root).as_posix())
            if path == entry:
                continue
            if _is_script(rel):
                scripted = True
                if not scripts:
                    break
            if _inside(root, path) and _read_text(path) is not None:
                resources.append(str(rel))
            else:
                unreadable.append(str(rel))
        if scripted and not scripts:
            left_out.append({"name": name, "reason": HAS_SCRIPTS})
            continue
        description = " ".join(str(m.get("desc") or "").split())
        title = " ".join(str(m.get("title") or "").split())
        skills.append(Skill(name=name, description=description, root=root, body=body,
                            resources=tuple(resources), unreadable=tuple(unreadable),
                            folder=str(pathlib.PurePosixPath(str(m.get("entry") or "")).parent), scripted=scripted,
                            title=title))
    return skills, left_out


def _line(name: str, description: str, title: str = "") -> str:
    label = f"{name} ({title})" if title and title.lower() != name.lower() else name
    return f"- {label}: {description}\n" if description else f"- {label}\n"


def catalog(skills: list[Skill]) -> str:
    """The list that goes into the instructions; "" with no skills, so a harness without any is
    told nothing about them."""
    if not skills:
        return ""
    return INTRO + "\n" + "".join(_line(s.name, s.description, s.title) for s in skills)


def with_catalog(instructions: str, skills: list[Skill]) -> str:
    block = catalog(skills)
    if not block:
        return instructions
    return (instructions.rstrip() + "\n\n" + block) if instructions.strip() else block


_TOKEN_PIECES = re.compile(r"[A-Za-z]+|[0-9]{1,3}|[\u0400-\u052f]+|[\u0370-\u03ff\u0530-\u1fff]+|[\u3040-\u30ff]+|[\uac00-\ud7ff]+"
                           r"|[\u2e80-\u9fff\uf900-\ufaff]+|[^\sA-Za-z0-9]|\n+|[ \t]{2,}")


def tokens_about(text: str) -> int:
    """About how many tokens a text is to the model, and not fewer (gateway/realtime_plane.py tokens_about, the same
    rule): against the provider's own tokenizer on prose, code, JSON, ids, names and many languages, 1.01 to 1.7 times
    the real count."""
    n = 0.0
    for piece in _TOKEN_PIECES.findall(text):
        c, size = piece[0], len(piece)
        if c.isascii():
            n += 1 + (size - 1) // 6 if c.isalpha() else 1
        elif "\u0400" <= c <= "\u052f":
            n += max(1.0, size * 0.28)
        elif "\u0370" <= c <= "\u1fff":
            n += max(1.0, size * 0.45)
        elif "\u3040" <= c <= "\u30ff":
            n += size * 0.8
        elif "\uac00" <= c <= "\ud7ff":
            n += size * 0.65
        elif "\u2e80" <= c <= "\u9fff" or "\uf900" <= c <= "\ufaff":
            n += size * 0.9
        else:
            n += 3 if c > "\uffff" else 1.2
    return int(n * 1.12) + 1


def instructions_refusal(instructions: str, model: str) -> str:
    """"" when a turn's instructions fit what its model takes of them (INSTRUCTIONS_TOKENS), else the sentence that
    refuses the turn, naming both. A model not named there has no such check here. A token is a byte or more, so
    instructions within that many bytes fit without counting."""
    key = str(model or "").strip().lower()
    most = INSTRUCTIONS_TOKENS.get(key) or INSTRUCTIONS_TOKENS.get(key.replace("gpt-realtime-2-1", "gpt-realtime-2.1"))
    if most is None or len(instructions.encode()) <= most:
        return ""
    asked = tokens_about(instructions)
    return INSTRUCTIONS_TOO_LONG.format(asked=f"{asked:,}", most=f"{most:,}") if asked > most else ""


def _parts(text: str) -> list[str]:
    return [text[i:i + PART_CHARS] for i in range(0, len(text), PART_CHARS)] or [""]


def _part_of(text: str, arguments: dict, what: str) -> dict:
    parts = _parts(text)
    try:
        n = int(arguments.get("part") or 1)
    except (TypeError, ValueError):
        return {"error": "refused", "detail": "part is a number, starting at 1"}
    if not 1 <= n <= len(parts):
        return {"error": "refused", "detail": f"{what} has {len(parts)} part{'' if len(parts) == 1 else 's'}"}
    out = parts[n - 1]
    if len(parts) > 1:
        more = f" Call again with part {n + 1} for the next." if n < len(parts) else " This is the last."
        out = f"[part {n} of {len(parts)}.{more}]\n" + out
    return {"status": "done", "output": out}


def folder_line(folder: str) -> str:
    """What load_skill says of where a skill is, on a turn that runs commands: the folder the runner wrote it to."""
    return (f"\n\nThis skill's files are in the folder `{folder}` of the workspace. "
            "Use `run_command` and follow the skill's working directory instructions. "
            "For workspace outputs, run the script by its workspace-relative path without changing directory.")


class SkillTools:
    """The tool executor a turn runs on, with the skill tools beside the MCP servers' tools.

    Wraps the Realtime Harness's ToolExecutor: `functions()` and `call()` are what a turn uses,
    and everything else (open, close, tools, left_out) is the wrapped executor's own."""

    def __init__(self, inner, skills: list[Skill], disabled: list[str] | None = None, shell: bool = False):
        self._inner = inner
        self._skills = {s.name: s for s in skills}
        self._disabled = {str(t) for t in disabled or []}
        self.not_offered: list[dict] = []       # skills withdrawn here, with the reason
        self.shell = shell                      # the turn has run_command: load_skill names a skill's folder

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    def settle(self) -> None:
        """After the wrapped executor has listed its tools: withdraw the skills when their tool is
        disabled on the harness, or when an MCP server already has a tool of that name (the
        server's tool is the one the harness was configured with, so it keeps the name)."""
        why = ""
        if LOAD in self._disabled:
            why = SWITCHED_OFF
        elif LOAD in getattr(self._inner, "tools", {}):
            why = NAME_TAKEN.format(name=LOAD)
        if why and self._skills:
            self.not_offered = [{"name": n, "reason": why} for n in self._skills]
            self._skills = {}

    def without_shell(self) -> None:
        """The turn turned out to have no run_command after all (an MCP server's tool has the name): the skills that
        carry scripts are withdrawn, for the reason a turn without a shell leaves them out."""
        self.shell = False
        for name in [n for n, s in self._skills.items() if s.scripted]:
            del self._skills[name]
            self.not_offered.append({"name": name, "reason": HAS_SCRIPTS})

    @property
    def skills(self) -> list[Skill]:
        return list(self._skills.values())

    def _reads_resources(self) -> bool:
        return (any(s.resources for s in self._skills.values()) and READ not in self._disabled
                and READ not in getattr(self._inner, "tools", {}))

    def own_functions(self) -> list[dict]:
        if not self._skills:
            return []
        names = sorted(self._skills)
        out = [{"type": "function", "name": LOAD,
                "description": LOAD_DESCRIPTION,
                "parameters": {"type": "object", "additionalProperties": False, "required": ["name"],
                               "properties": {"name": {"type": "string", "enum": names},
                                              "part": {"type": "integer", "minimum": 1,
                                                       "description": "For a skill that says it has more than one part."}}}}]
        if self._reads_resources():
            out.append({"type": "function", "name": READ,
                        "description": "Read a reference file of a skill, by the path the skill's instructions list.",
                        "parameters": {"type": "object", "additionalProperties": False, "required": ["name", "path"],
                                       "properties": {"name": {"type": "string",
                                                               "enum": sorted(n for n, s in self._skills.items() if s.resources)},
                                                      "path": {"type": "string"},
                                                      "part": {"type": "integer", "minimum": 1}}}})
        return out

    def functions(self) -> list[dict]:
        return self._inner.functions() + self.own_functions()

    def owns(self, name: str) -> bool:
        return bool(self._skills) and (name == LOAD or (name == READ and self._reads_resources()))

    async def call(self, name: str, arguments: str | dict, call_id: str | None = None) -> dict:
        if not self.owns(name):
            return await self._inner.call(name, arguments, call_id)
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments or "{}")
            except ValueError:
                return {"error": "refused", "detail": "the arguments are not JSON"}
        if not isinstance(arguments, dict):
            return {"error": "refused", "detail": "the arguments are not a JSON object"}
        skill = self._skills.get(str(arguments.get("name") or ""))
        if skill is None:
            return {"error": "refused", "detail": "no skill of that name; the skills are " + ", ".join(sorted(self._skills))}
        return self._load(skill, arguments) if name == LOAD else self._read(skill, arguments)

    def _load(self, skill: Skill, arguments: dict) -> dict:
        text = f'<skill_content name="{skill.name}">\n{skill.body}\n</skill_content>'
        if self.shell and skill.folder:
            text += folder_line(skill.folder)
        if skill.resources:
            text += (f"\n\nReference files of this skill, read with `{READ}`:\n"
                     + "".join(f"- {r}\n" for r in skill.resources))
        if skill.unreadable:
            text += ("\n\nFiles of this skill that cannot be read here (not text): "
                     + ", ".join(skill.unreadable) + "\n")
        return _part_of(text, arguments, "this skill")

    @staticmethod
    def _read(skill: Skill, arguments: dict) -> dict:
        rel = str(arguments.get("path") or "").strip().replace("\\", "/").removeprefix("./")
        if rel not in skill.resources:
            return {"error": "refused", "detail": (f"the skill {skill.name} has no file at that path; its files are "
                                                   + (", ".join(skill.resources) or "none"))}
        path = skill.root / rel
        text = _read_text(path) if _inside(skill.root, path) else None
        if text is None:
            return {"error": "tool_error", "detail": "the file can no longer be read"}
        return _part_of(text, arguments, "this file")
