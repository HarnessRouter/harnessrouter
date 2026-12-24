"""One turn of ViMax's agent loop, as a runner subprocess.

Spawned per turn by server.py with the job in its environment, the one-process-per-turn contract every
other backend keeps: the runner reads NDJSON off stdout, and a stop is a SIGTERM, then a kill after a
grace.

ViMax (github.com/HKUDS/ViMax, MIT) is imported and run as it is. Nothing of it is copied here and
none of its files is changed. What this driver does around it:

THE CONVERSATION IS A FILE IN THE WORKSPACE: `.harness/vimax/<session>/history.json`. ViMax keeps a
conversation in its loop object (`AgentLoop.history`, a list of the person's messages and its own
answers) and nowhere else, so a process that lives for one turn would start every turn knowing
nothing. The driver puts the list back before the turn and writes it after. ViMax's own state (its
session index, its plan, its artifacts) is already on disk, under `.vimax/` and `.working_dir/` in the
workspace, and is found again by ViMax itself.

The file is in the workspace, where ViMax's own tools can write, so it is read as a claim: only a
message with a role ViMax's history holds and text for its content is put back. Anything else is left
out and the turn says how many (system/notice).

EACH REQUEST IN IT CARRIES WHAT ITS REPLY RAN. ViMax keeps a turn as the request and the final sentence
only (its loop extends `history` with those two and drops the tool calls and results), so a few turns in,
the next model reads a conversation of requests answered by "Updated tour.pptx: …" with no work behind
them, and some models answer the next request the same way, with no tool called and nothing changed
(the 0.46.0 family tour: deepseek-v4-flash and kimi-k3 on rc.7, mistral-medium-3.5 and
nemotron-3.5-lightning on rc.6). So when a turn ends the driver adds a note to that turn's REQUEST in the
saved conversation: the tools its reply ran, with counts ("[System note: the reply to this message ran:
run_command ×3, load_skill ×1.]"), or that it ran none. Names only: no arguments, no results. A name that
is not a plain identifier (a harness's MCP server chooses its tools' names) is written "a tool", so no
server can put a sentence in the conversation. The note is on the person's side, not in the model's own
answers: models write in the style of their own earlier answers, and with the note there (rc.8) they
wrote one of their own, claude-sonnet-5 with a wrong count and gemini-3.5-flash a copy of the turn
before's. The person never sees the saved conversation. A stopped turn keeps its own line.

THE NOTE IS NEVER THE MODEL'S. Anything in the model's answer that looks like one, anywhere in it, is
taken out before the answer is shown or saved (strip_records), and the system prompt says never to write
one (ONLY_TOOLS_CHANGE).

THE EVENTS ARE CLAUDE CODE'S STREAM-JSON, so the runner's passthrough normaliser reads them: one
`tool_use` and one `tool_result` per tool call, the answer as assistant text, and a `result`.
ViMax asks its model without streaming, so the answer arrives whole: there are no text deltas.

USAGE IS THE RELAY'S. ViMax reports none, and the planning pipelines inside its tools call the model
too. Every one of those calls goes through the turn's relay route, which sums what the provider
reported; the result here carries an empty usage and the runner fills it (_fill_relay_usage).

IMAGES AND VIDEO COME FROM THE GATEWAY'S MEDIA SERVER (vimax_media.py). ViMax builds its image and
its video generator inside its render tool, from two functions of its adapter module. Its own reach
providers this instance has no connection for, with a key that falls back to the model's, which here
is the relay's placeholder. The driver replaces both functions: with generators that ask the media
server the harness has connected, or, on a harness without it, with one that raises, so a render
fails with a sentence the model can pass on and no request leaves this process.

NOVEL PLANNING IS NOT OFFERED. ViMax's novel tool needs an embedding model and a reranker on keys and
addresses of their own, which no connection of this instance serves and which would not be metered.
The tool is taken out of the registry like a disabled one. An idea and a script are not affected.

A DISABLED TOOL IS NOT OFFERED: it is taken out of ViMax's registry before the turn, so the model is
never told it exists. ViMax's shell tool is off on this base whatever the harness says (ViMax's own
switch for it is left unset).

THREE KINDS OF TOOL ARE ADDED TO VIMAX'S OWN, through its registry and with no change to it
(vimax_tools.py): the tools of the harness's MCP servers, `ask_user` when the gateway says the turn
takes a question, and `write_file`. A server the turn runs without is named in
`system/mcp_unavailable` with the reason. A turn ends at an accepted `ask_user`: its result is out,
the question is written into the conversation as ViMax's answer, and the turn is `incomplete` with the
reason `input_required`. The answer is the next turn's message.

SKILLS AND `run_command` ARE THE REALTIME BASE'S (vimax_skills.py). ViMax reads no skills and its
own shell tool is withheld, so a harness's skills are a list in the instructions and a `load_skill`
tool, and a command runs through `run_command`: in the task's sandbox, off the network, with no
credential, on the runner's word that the turn has a sandbox (the job's `shell`). A skill or a tool
the turn runs without is named with the reason (`system/skills_unavailable`, and a notice).

A TURN ENDS ITSELF BEFORE THE RUNNER'S CAP, and a SIGTERM ends it the same way: the history is saved
with a line that says the turn was stopped, and the result is out before the runner kills the
process. ViMax's pipelines run in the turn's own thread. While clips are joined there, nothing else of
the turn runs, so the join looks at the time and at the signal itself (vimax_join.py). A request to the
media server runs in a thread and cannot be stopped from here, so the process leaves without waiting for
it; a join would be ended first wherever it ran (vimax_join.stop).
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import re
import signal
import sys
import time
import unicodedata
import uuid

# The turn's clock. The runner's starts at the spawn, a moment before this line.
_STARTED = time.monotonic()

# The turn ends itself this long before the runner's cap, so its history is saved and its result is
# out before the runner stops the process.
STOP_MARGIN_S = 3.0
_SID_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")          # fullmatch: `$` would let a trailing newline through
# The roles ViMax's own history holds: the person, its answers, and the summary its compactor leaves.
_ROLES = ("user", "assistant", "system")
NOT_SAVED = ("This conversation could not be saved in the task's files, so the next message starts without it.")
STOPPED_NOTE = "[This turn was stopped before it finished.]"
# What a turn's reply ran, on its request in the saved conversation (see the top of this file).
RAN_PREFIX = "[System note: the reply to this message ran"
RAN_NONE = f"{RAN_PREFIX} no tool, so it changed nothing.]"
RAN_MAX_NAMES = 8
_PLAIN_TOOL_NAME = re.compile(r"[A-Za-z0-9_.:-]{1,64}")      # fullmatch; anything else is "a tool"
ONLY_TOOLS_CHANGE = ("A file, a plan or a film changes only when a tool changes it in this turn: never say a change "
                     "was made unless a tool made it in this turn. The system notes on each earlier request which "
                     "tools the reply to it ran; never write such a note yourself.")
# A note in a model's answer, whoever it copied: matched on an NFKC copy of each line (fullwidth brackets
# are brackets), in any case, anywhere on the line. A bracket opened round text that has "turn ran" (the
# older "[This turn ran …]") or that starts "System note" and has "ran", closed by "]" or by the line's end;
# or the same text from the line's start to a "]" whose "[" is missing. Emphasis or code marks round it go
# with it. A sentence with no bracket is never a note.
_NOTE_BODY = r"(?:[^\[\]\n]*?\bturn\s+ran\b|\s*system\s+note\b[^\[\]\n]*?\bran\b)[^\[\]\n]*?"
_NOTE = re.compile(r"[*_`]*\[" + _NOTE_BODY + r"(?:\]\.?|$)[*_`]*"
                   r"|^[ \t]*[*_`]*" + _NOTE_BODY + r"\]\.?[*_`]*", re.IGNORECASE)
# Off on this base whatever the harness says: the shell, and the tool whose models have no route here.
ALWAYS_WITHHELD = ("run_shell", "vimax_novel_planning")
NO_MEDIA = ("No media tools are connected to this agent, so no picture or clip was made. "
            "The plan and the script are kept.")


def _emit(ev: dict) -> None:
    print(json.dumps(ev, default=str), flush=True)


def _emitter(out):
    """An emit that writes to `out` whatever sys.stdout is when it is called. ViMax points sys.stdout
    at a sink for as long as a pipeline runs (vimax_adapters._suppress_pipeline_output), and that is
    when a film's pictures and clips are asked for: their rows, printed to sys.stdout, were never seen."""
    def emit(ev: dict) -> None:
        print(json.dumps(ev, default=str), file=out, flush=True)
    return emit


# ── the conversation, between turns ───────────────────────────────────────────────────────────
def history_path(cwd: pathlib.Path, sid: str) -> pathlib.Path:
    return cwd / ".harness" / "vimax" / sid / "history.json"


def writable(value):
    """`value` with every half of a surrogate pair in its texts as a question mark. JSON can carry one and no file or request
    can, so it ended the turn where ViMax or this driver next wrote it."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {writable(k): writable(v) for k, v in value.items()}
    return [writable(v) for v in value] if isinstance(value, list) else value


def writable_answers(llm) -> None:
    """The model's answers, their tool calls included, made `writable` as they come."""
    complete = llm.complete

    async def run(*args, **kwargs):
        said = await complete(*args, **kwargs)
        said.text = writable(said.text)
        for call in said.tool_calls:
            call.arguments = writable(call.arguments)
        return said
    llm.complete = run


def well_formed(raw) -> tuple[list[dict], int]:
    """(the messages that can be put back, how many entries were left out)."""
    if not isinstance(raw, list):
        return [], 0
    kept: list[dict] = []
    for it in raw:
        if (isinstance(it, dict) and it.get("role") in _ROLES and isinstance(it.get("content"), str)):
            kept.append({"role": it["role"], "content": writable(it["content"])})
    return kept, len(raw) - len(kept)


def load_history(cwd: pathlib.Path, sid: str) -> tuple[list[dict], int]:
    try:
        raw = json.loads(history_path(cwd, sid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], 0
    return well_formed(raw)


def save_history(cwd: pathlib.Path, sid: str, history: list) -> bool:
    """Written beside and renamed, so a turn killed while writing leaves the file it had -> whether it was."""
    kept, _ = well_formed(history)
    path = history_path(cwd, sid)
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def ran_record(ran: list) -> str:
    """The note of what a turn's reply ran: [(tool name, ok)] in the order they ran -> one line. Names that
    are not plain identifiers are counted as "a tool"; past RAN_MAX_NAMES different names the rest is "…"."""
    if not ran:
        return RAN_NONE
    counts: dict[str, list[int]] = {}
    for name, ok in ran:
        shown = name if isinstance(name, str) and _PLAIN_TOOL_NAME.fullmatch(name) else "a tool"
        c = counts.setdefault(shown, [0, 0])
        c[0] += 1
        c[1] += 0 if ok else 1
    parts = [f"{name} ×{n}" + (f" ({bad} failed)" if bad else "") for name, (n, bad) in counts.items()]
    if len(parts) > RAN_MAX_NAMES:
        parts = [*parts[:RAN_MAX_NAMES], "…"]
    return f"{RAN_PREFIX}: {', '.join(parts)}.]"


def _nfkc_with_map(line: str) -> tuple[str, list[int]]:
    """An NFKC copy of `line` and, for each of its characters, the index of the character it came from."""
    out: list[str] = []
    where: list[int] = []
    for i, ch in enumerate(line):
        for n in unicodedata.normalize("NFKC", ch):
            out.append(n)
            where.append(i)
    return "".join(out), where


def strip_records(text: str) -> str:
    """`text` without any note of what a turn ran (_NOTE), wherever it is; unchanged when it has none. A
    line left empty goes, and so do the spaces a note leaves behind."""
    lines = text.split("\n")
    out: list[str] = []
    changed = False
    for line in lines:
        norm, where = _nfkc_with_map(line)
        spans = [(where[m.start()], where[m.end() - 1] + 1) for m in _NOTE.finditer(norm) if m.end() > m.start()]
        if not spans:
            out.append(line)
            continue
        changed = True
        kept, at = [], 0
        for a, b in spans:
            kept.append(line[at:a])
            at = max(at, b)
        kept.append(line[at:])
        rest = re.sub(r"[ \t]{2,}", " ", "".join(kept)).strip()
        if rest:
            out.append(rest)
    if not changed:
        return text
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def annotate(history: list, request: str, record: str) -> bool:
    """Put `record`, the driver's own note, on the request of the turn that asked `request` (the last two
    entries, which ViMax appends when a turn ends), and take any note the model wrote out of its answer.
    Anything else is left as it is. Written again it is the same: one note, the true one -> whether it changed."""
    if len(history) < 2:
        return False
    asked, said = history[-2], history[-1]
    if not (isinstance(asked, dict) and asked.get("role") == "user" and isinstance(asked.get("content"), str)
            and isinstance(said, dict) and said.get("role") == "assistant" and isinstance(said.get("content"), str)):
        return False
    # A note-shaped text the person pasted into the request is taken out of the saved copy too, so the
    # history only ever holds the driver's own notes (CAT, 2026-12-15). The model saw the request as typed.
    kept = strip_records(request).strip()
    noted = f"{kept}\n\n{RAN_PREFIX}" if kept else RAN_PREFIX
    if asked["content"] != request and not asked["content"].startswith(noted):
        return False                    # not this turn's request
    new_asked = {**asked, "content": f"{kept}\n\n{record}" if kept else record}
    new_said = {**said, "content": strip_records(said["content"])}
    if new_asked == asked and new_said == said:
        return False
    history[-2], history[-1] = new_asked, new_said
    return True


# ── ViMax, as it is, with what a turn on this base needs ──────────────────────────────────────
# ViMax's workflow prompt names three workflows and has the model ask which one. The novel one needs an
# embedding model and a reranker this base does not have (its tool is in ALWAYS_WITHHELD), so a person
# who answered "novel2video" would be led to a tool that is not there (hr-verify run 2026-12-02-vimax-film:
# the first reply of a new harness offered all three).
NO_NOVEL = ("Two workflows are available in this installation: `idea2video` and `script2video`. `novel2video` "
            "is not available here: do not offer it, and if it is asked for, say it is not available here "
            "and offer the other two.")


# What a turn that may ask the person is told about asking (0.46.x, "ViMax use the ask user alignment"): one ask_user
# call that settles what is open before anything is spent on pictures, clips, voices or music. The model question of
# the brief this came with ("which video and image models to use, offering only models from your own catalog") is left
# out, as the brief says to do when the driver cannot fill it: nothing on this side has the media server's models when
# the prompt is built (they are asked of it only as a render starts, Film._capabilities), and a render cannot name a
# model anyway (generate_image takes none, and generate_video is sent none: the server's own chain chooses), so an
# answer to it could not be honoured.
ALIGN_FIRST = ("Before you start generating pictures, video, voices or music for a new piece, align with the person "
               "in ONE ask_user call that asks a set of questions. Ask only what their message leaves open, and skip "
               "the call when it settles everything. Choose from: what the piece is for and who will watch it; its "
               "length in seconds; the aspect ratio (16:9, 9:16 or 1:1); the visual style; and whether it needs a "
               "voice-over and music. Give 2 to 4 options per question, each with a short description, and let the "
               "person answer in their own words. Ask once per piece. For a revision, ask only when the change is "
               "unclear and expensive. Never ask about something you can decide cheaply and change later.")


def asks(job: dict) -> bool:
    """Whether the turn takes a question for the person: the job's word, and never on an autonomous turn."""
    return bool(job.get("input_requests")) and not job.get("autonomous")


def asked_words(req: dict) -> str:
    """A question as the history keeps it, so the next turn reads its answer against it: the prompt and the options,
    and for a form (several questions in one call) each question by its id with its own."""
    def one(q: dict, lead: str = "") -> str:
        said = lead + str(q.get("prompt") or "")
        if q.get("options"):
            said += "\n" + "\n".join(f"- {o.get('label')} ({o.get('id')})" for o in q["options"])
        return said
    if req.get("kind") == "form":
        return "\n".join([str(req.get("prompt") or "")] +
                         [one(q, f"{q.get('id')}. ") for q in req.get("questions") or [] if isinstance(q, dict)])
    return one(req)


class Instructions:
    """ViMax's own prompt builder, with the harness's instructions as one more part of the system
    prompt. Everything else is ViMax's: the loop calls `build_parts` and `trace`, and both are passed on.

    `align`: the turn offers ask_user, and is told to align with the person before it spends (ALIGN_FIRST).
    `autonomous`: the owner switched asking off, and the turn is told to choose for itself
    (ask_user_mcp.AUTONOMOUS_LINE, the line every base is told then)."""

    def __init__(self, inner, text: str, part_type, align: bool = False, autonomous: bool = False) -> None:
        self._inner, self._text, self._part = inner, text.strip(), part_type
        self._align, self._autonomous = bool(align), bool(autonomous)

    def build_parts(self, user_input: str) -> list:
        parts = list(self._inner.build_parts(user_input))
        # before the person's request, which ViMax keeps last and leaves out of the system prompt
        at = next((i for i, p in enumerate(parts) if getattr(p, "id", "") == "request.user"), len(parts))
        new = [self._part("harness.base", "This installation", f"{NO_NOVEL}\n\n{ONLY_TOOLS_CHANGE}", "stable",
                          "workflow", True)]
        if self._text:
            new.append(self._part("harness.instructions", "Instructions from the owner of this agent",
                                  self._text, "stable", "agent", True))
        if self._align:
            new.append(self._part("harness.ask", "Asking the person", ALIGN_FIRST, "stable", "agent", True))
        if self._autonomous:
            import ask_user_mcp
            new.append(self._part("harness.autonomous", "Working on your own", ask_user_mcp.AUTONOMOUS_LINE,
                                  "stable", "agent", True))
        parts[at:at] = new
        return parts

    def __getattr__(self, name):
        return getattr(self._inner, name)


def withhold(registry, names: list[str]) -> list[str]:
    """Take the named tools out of ViMax's registry; -> the ones that were there. The registry has no
    method for it, so its two tables are edited: a tool that is not in them is not listed to the model
    and cannot be run by name or by alias."""
    gone = []
    for name in names:
        canonical = registry.resolve_name(str(name))
        if registry._specs.pop(canonical, None) is not None:
            gone.append(canonical)
            for alias in [a for a, target in registry._aliases.items() if target == canonical]:
                registry._aliases.pop(alias, None)
    return gone


def refuse_media(adapters) -> None:
    """Replace the two functions ViMax's render tool builds its generators from (see the top of this file)."""
    def refused(*_a, **_k):
        raise RuntimeError(NO_MEDIA)
    for name in ("_build_image_generator", "_build_video_generator"):
        if not callable(getattr(adapters, name, None)):
            raise RuntimeError(f"ViMax's adapter module has no {name}: this driver was written for another version")
        setattr(adapters, name, refused)


def source_dir() -> str:
    """Where the installed ViMax keeps its code: `vimax_package/app` beside its `vimax_cli` module, the
    folder its own command runs its entry points from. "" when ViMax is not installed in this interpreter."""
    import importlib.util
    spec = importlib.util.find_spec("vimax_cli")
    if spec is None or not spec.origin:
        return ""
    app = pathlib.Path(spec.origin).resolve().parent / "vimax_package" / "app"
    return str(app) if (app / "agent_runtime").is_dir() else ""


def load_vimax(src: str = ""):
    """ViMax's modules. They are top-level names in its code folder (agent_runtime, pipelines, tools), as
    its own entry points import them, so that folder goes first on the path: `src` when the job names
    one (a source tree, for a test or an operator's override), the installed package's otherwise."""
    src = src or source_dir()
    if not src:
        raise RuntimeError("ViMax is not installed in this interpreter")
    if src not in sys.path:
        sys.path.insert(0, src)
    import agent_runtime
    from agent_runtime import prompts, vimax_adapters
    return agent_runtime, prompts, vimax_adapters


def check(src: str = "") -> str:
    """Everything this driver takes from ViMax, looked for by name: what an install runs before it calls
    the base installed, so a ViMax this driver was not written for fails there and not on a turn.
    -> the folder ViMax was loaded from."""
    import tempfile
    import vimax_join
    import vimax_media
    agent_runtime, prompts, adapters = load_vimax(src)
    refuse_media(adapters)
    pipeline = pathlib.Path(agent_runtime.__file__).resolve().parents[1] / "pipelines" / "script2video_pipeline.py"
    try:
        stages = pipeline.read_text(encoding="utf-8")
    except OSError:
        stages = ""
    joins = []
    for name, calls in ((vimax_join.SPLITS, ("split_video_ffmpeg(",)),
                        *((j, ("concatenate_videoclips(", "VideoFileClip(")) for j in vimax_join.JOINS)):
        try:
            text = pathlib.Path(agent_runtime.__file__).resolve().parents[1].joinpath(
                *name.split(".")).with_suffix(".py").read_text(encoding="utf-8")
            joins.append(all(c in text for c in calls))
        except OSError:
            joins.append(False)
    try:
        image_output, video_output = media_classes()
        outputs = (callable(getattr(image_output, "save_b64", None)) and callable(getattr(video_output, "save_bytes", None)))
    except Exception:  # noqa: BLE001 — whatever is wrong with them, they are not the classes this driver hands back
        outputs = False
    with tempfile.TemporaryDirectory() as tmp:
        if outputs:
            vimax_media.connect(adapters, vimax_media.Film(vimax_media.MediaServer("", {}), pathlib.Path(tmp) / "m.json"),
                                image_output, video_output)
            outputs = (callable(getattr(adapters._build_image_generator(), "generate_single_image", None))
                       and callable(getattr(adapters._build_video_generator(), "generate_single_video", None)))
            refuse_media(adapters)
        loop = agent_runtime.build_runtime(tmp, llm=object())
        missing = [what for what, there in (
            ("ImageOutput.save_b64 and VideoOutput.save_bytes", outputs),
            ("the render pipeline's video_clips_start and video_clip_exists stages",
             '"video_clips_start"' in stages and '"video_clip_exists"' in stages),
            # what vimax_join.connect puts its own in place of
            ("the places clips are joined and cut (moviepy's VideoFileClip and concatenate_videoclips, split_video_ffmpeg)",
             all(joins)),
            # what vimax_media.scope_of reads a call's scene and kind from
            ("the render pipeline's scoped progress (_scoped_progress, with a transition video's artifact)",
             "def _scoped_progress(progress, **scope):" in stages and "payload = dict(scope)" in stages
             and f'artifact="{vimax_media.TRANSITION}"' in stages),
            ("AgentLoop.history", isinstance(getattr(loop, "history", None), list)),
            ("AgentLoop.stream_events", callable(getattr(loop, "stream_events", None))),
            ("PromptBuilder.prompt_dir", hasattr(loop.prompt_builder, "prompt_dir")),
            ("PromptBuilder.build_parts", callable(getattr(loop.prompt_builder, "build_parts", None))),
            ("PromptPart", callable(getattr(prompts, "PromptPart", None))),
            ("ToolRegistry._specs", isinstance(getattr(loop.tool_registry, "_specs", None), dict)),
            ("ToolRegistry._aliases", isinstance(getattr(loop.tool_registry, "_aliases", None), dict)),
            ("ToolRegistry.resolve_name", callable(getattr(loop.tool_registry, "resolve_name", None))),
            ("the vimax_render_video tool", "vimax_render_video" in getattr(loop.tool_registry, "_specs", {})),
            # what vimax_revision.py reads and writes to render a revised film again
            ("the vimax_narrative_planning tool", "vimax_narrative_planning" in getattr(loop.tool_registry, "_specs", {})),
            ("SessionIndex.logs_dir", hasattr(loop.session_index, "logs_dir")),
            ("SessionIndex.mark_stale", callable(getattr(loop.session_index, "mark_stale", None))),
            ("SessionIndex.load and save", callable(getattr(loop.session_index, "load", None))
             and callable(getattr(loop.session_index, "save", None))),
            ("its prompts", (pathlib.Path(prompts.__file__).resolve().parents[1] / "prompts" / "agent.md").is_file()),
        ) if not there]
    if missing:
        raise RuntimeError("this driver was written for another ViMax: no " + ", ".join(missing))
    return str(pathlib.Path(agent_runtime.__file__).resolve().parents[1])


def media_classes():
    """ViMax's own result classes for a still and a clip (after load_vimax has put its folder on the path)."""
    from interfaces.image_output import ImageOutput
    from interfaces.video_output import VideoOutput
    return ImageOutput, VideoOutput


def film_for(job: dict, cwd: pathlib.Path, sid: str, emit, send=None):
    """This turn's dealings with the media server, or None on a harness that has not connected it."""
    import vimax_media
    media = job.get("media")
    if not (isinstance(media, dict) and media.get("url")):
        return None
    server = vimax_media.MediaServer(str(media["url"]), media.get("headers") or {}, *([send] if send else []))
    return vimax_media.Film(server, cwd / ".harness" / "vimax" / sid / "media.json", root=cwd,
                            notice=lambda text: emit({"type": "system", "subtype": "notice", "text": text}),
                            # every picture and clip asked of the media server, as a tool call of the turn
                            trace=emit)


def runtime_for(job: dict, cwd: pathlib.Path, llm=None, film=None, post=None, left=None):
    """ViMax's loop for this turn -> (loop, tools withheld, what was added). `llm` is injectable for
    tests, in place of ViMax's client and the address it reads from the environment. `film` is the
    turn's media server (film_for); without one a render is refused. `post` stands in for the wire to
    the harness's MCP servers in a test.

    What was added: {"mcp_unavailable": the servers the turn runs without, "asked": the list an accepted
    question lands in, or None on a turn that takes none, "skills_unavailable" and "tools_unavailable":
    the skills and tools the turn runs without, each with its reason}. `left()` answers the seconds the
    turn still has, for a command's time."""
    import vimax_tools
    agent_runtime, prompts, adapters = load_vimax(str(job.get("src") or ""))
    if film is None:
        refuse_media(adapters)
    else:
        import vimax_media
        vimax_media.connect(adapters, film, *media_classes())
    loop = agent_runtime.build_runtime(cwd, llm=llm)
    writable_answers(loop.llm)
    # ViMax reads its two prompt files from the workspace first and its own package second. The
    # workspace is the task's, where its tools write: the package's are the ones this base runs on.
    loop.prompt_builder.prompt_dir = pathlib.Path(prompts.__file__).resolve().parents[1] / "prompts"
    # Added before the harness's disabled tools are taken out, so a disable reaches these as it does ViMax's own.
    from agent_runtime import models, tools
    registry = loop.tool_registry
    # A render after a revision makes again what the revision made stale (vimax_revision.py): ViMax
    # marks it and its own render does not look.
    import vimax_revision
    vimax_revision.connect(registry, loop.session_index, models.ToolResult, cwd)
    registry.register(vimax_tools.write_spec(tools.ToolSpec, tools.ToolArgumentSchema, models.ToolResult, cwd))
    _added, unavailable = vimax_tools.connect_mcp(registry, job.get("mcp_servers"), tools.ToolSpec, models.ToolResult,
                                                  *([post] if post else []), cwd=cwd)
    asked = None
    if asks(job):
        spec, asked = vimax_tools.ask_spec(tools.ToolSpec, models.ToolResult)
        registry.register(spec)
    # The harness's skills and run_command, after every other tool is in: a name already taken stays that tool's.
    import vimax_skills
    extras = vimax_skills.connect(registry, job, cwd, tools.ToolSpec, models.ToolResult, left=left)
    off = [str(t) for t in job.get("tools_disabled") or []]
    if asked is not None and vimax_tools.ASK_SHOWN in off:      # a disable names it as the trace does
        off.append(vimax_tools.ASK)
    gone = withhold(registry, [*ALWAYS_WITHHELD, *off])
    if vimax_tools.ASK in gone:
        asked = None
    # told to align first only when ask_user is offered after the disables (a turn told to call a tool it does not
    # have would narrate the questions instead)
    loop.prompt_builder = Instructions(loop.prompt_builder, extras["instructions"], prompts.PromptPart,
                                       align=asked is not None, autonomous=bool(job.get("autonomous")))
    return loop, gone, {"mcp_unavailable": unavailable, "asked": asked,
                        "skills_unavailable": extras["skills_unavailable"],
                        "tools_unavailable": extras["tools_unavailable"]}


# ── one turn ──────────────────────────────────────────────────────────────────────────────────
def _cap(job: dict) -> float | None:
    try:
        cap = float(job.get("timeout_seconds") or 0)
    except (TypeError, ValueError):
        return None
    return cap if cap > 0 else None


def _result_text(result: dict) -> str:
    return str(result.get("content") if result.get("content") is not None else "")


async def _run(job: dict, emit, llm=None, started: float | None = None, send=None, post=None) -> dict:
    """The turn (_turn), with every MCP server it started as a command ended before its result goes out, and
    again however it ended: a server runs in a process group of its own, so the runner ending this process
    would not end it (vimax_tools.close_stdio)."""
    import vimax_tools

    def emit_last(ev) -> None:
        if isinstance(ev, dict) and ev.get("type") == "result":
            vimax_tools.close_stdio()
        emit(ev)

    try:
        return await _turn(job, emit_last, llm, started, send, post)
    finally:
        vimax_tools.close_stdio()


async def _turn(job: dict, emit, llm=None, started: float | None = None, send=None, post=None) -> dict:
    import vimax_tools
    cwd = pathlib.Path(str(job.get("cwd") or ".")).resolve()
    os.chdir(cwd)          # ViMax's configuration and its tools resolve paths against the current directory
    asked = str(job.get("resume_session_id") or "")
    sid = asked if _SID_RE.fullmatch(asked) else uuid.uuid4().hex
    model = str(job.get("model") or "")
    text = writable(str(job.get("prompt") or ""))
    emit({"type": "system", "subtype": "init", "session_id": sid, "model": model})

    started = _STARTED if started is None else started
    cap = _cap(job)
    margin = min(STOP_MARGIN_S, cap / 4) if cap else STOP_MARGIN_S

    def time_left() -> float | None:
        """What is left of the turn before it ends itself, less a second to say how a command went."""
        return (started + cap - margin - time.monotonic() - 1.0) if cap else None

    film = film_for(job, cwd, sid, emit, send)
    if film is not None and cap:
        film.time_left, film.turn_seconds = time_left, cap      # joining clips takes time, and holds up the timer below
    loop, _gone, added = runtime_for(job, cwd, llm, film, post, time_left)
    if added["mcp_unavailable"]:
        emit({"type": "system", "subtype": "mcp_unavailable", "servers": added["mcp_unavailable"]})
    for gone in added.get("tools_unavailable") or []:
        emit({"type": "system", "subtype": "notice", "tools_unavailable": [gone],
              "text": f"the {gone['name']} tool was not offered on this reply: {gone['reason']}."})
    if added.get("skills_unavailable"):
        emit({"type": "system", "subtype": "skills_unavailable", "skills": added["skills_unavailable"]})
    asked = added["asked"]
    history, left_out = load_history(cwd, sid)
    if left_out:
        emit({"type": "system", "subtype": "notice",
              "text": f"{left_out} entr{'y' if left_out == 1 else 'ies'} of the saved conversation could not "
                      "be read and were left out."})
    loop.history = history
    before, kept = loop.history, len(loop.history)      # to know that the turn's own two entries are there

    # Kept from the start: a turn the system ends says nothing and saves nothing, and the next one must know what was
    # asked. What is written here is replaced when the turn ends in any way of its own.
    save_history(cwd, sid, [*history, {"role": "user", "content": text}, {"role": "assistant", "content": STOPPED_NOTE}])

    stop = asyncio.Event()
    stopped: list[str] = []
    aio = asyncio.get_running_loop()

    def halt(why: str) -> None:
        if not stopped:
            stopped.append(why)
        stop.set()

    final: list[str] = []
    failed: list[str] = []

    async def body() -> None:
        async for ev in loop.stream_events(text):
            kind = ev.get("type")
            if kind == "tool_start":
                tool = ev.get("tool") or {}
                args = tool.get("arguments")
                name = str(tool.get("name") or "")
                if asked is not None and name == vimax_tools.ASK:
                    name = vimax_tools.ASK_SHOWN          # the name the runner ends a turn at
                emit({"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "id": str(tool.get("id") or ""), "name": name,
                     "input": args if isinstance(args, dict) else {"arguments": args}}]}})
                calls.append(str(tool.get("id") or ""))
                open_names.append(name)
            elif kind == "tool_result":
                res = ev.get("tool_result") or {}
                ran.append((open_names.pop(0) if open_names else str(res.get("name") or ""), bool(res.get("ok"))))
                emit({"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": calls.pop(0) if calls else "",
                     "is_error": not bool(res.get("ok")), "content": _result_text(res)}]}})
                if asked and res.get("name") == vimax_tools.ASK and res.get("ok"):
                    # The question's result is out: the turn ends here, as the runner ends it for a CLI
                    # base (server.py _stop == "input_required"). Nothing runs after it.
                    halt("input_required")
                    return
            elif kind == "token":
                # The whole answer (ViMax asks without streaming); a note of what ran is the driver's to write.
                said = strip_records(str(ev.get("delta") or ""))
                if said:
                    final.append(said)
                    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": said}]}})
            elif kind == "error":
                failed.append(str(ev.get("message") or "The turn failed."))
            elif kind == "tool_progress" and film is not None:
                # read for the film's size only (how many clips the storyboard has, which are on disk)
                progress = ev.get("progress") if isinstance(ev.get("progress"), dict) else {}
                meta = progress.get("metadata")
                film.progress(str(progress.get("stage") or ""), meta if isinstance(meta, dict) else {})
            # turn, status, tool_progress, terminal, prompt_trace, done, session: ViMax's own account of
            # its progress, which has no place in the stream the runner reads yet

    # ViMax runs a turn's tool calls one after another and reports each result after its start, so the
    # result that arrives belongs to the oldest call still open. Its result event carries no call id.
    calls: list[str] = []
    open_names: list[str] = []          # the names of the calls still open, oldest first, as `calls`
    ran: list[tuple[str, bool]] = []    # (name, ok) of every call that returned, in order
    timer = aio.call_later(max(started + cap - margin - time.monotonic(), 0.0), halt, "timeout") if cap else None
    try:
        aio.add_signal_handler(signal.SIGTERM, halt, "cancelled")
        on_term = True
    except (ValueError, RuntimeError, NotImplementedError):       # not the main thread, or no signals here
        on_term = False
    turn = asyncio.ensure_future(body())
    halted = asyncio.ensure_future(stop.wait())
    try:
        await asyncio.wait({turn, halted}, return_when=asyncio.FIRST_COMPLETED)
        halted.cancel()
        if not turn.done():
            turn.cancel()
            await asyncio.wait({turn}, timeout=0.5)
    finally:
        if timer is not None:
            timer.cancel()
        # The SIGTERM handler stays until the result is out: the runner stops the process at an accepted question, and
        # the default action would end it here, before the conversation is saved and the films are handed over.

    crashed = turn.exception() if turn.done() and not turn.cancelled() else None
    out = {"type": "result", "session_id": sid, "usage": {}}
    answer = "".join(final)
    if stopped and (not turn.done() or turn.cancelled() or stopped[0] == "input_required"):
        # ViMax writes a turn into its history only when the turn ends, so a stopped one would leave no
        # trace: the next turn would not know the person had asked. The request is kept, with a line in
        # place of the answer.
        if callable(getattr(film, "close_open", None)):
            film.close_open()           # the media requests still shown as open, before the call they are inside
        for call_id in calls:
            emit({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": call_id, "is_error": True, "content": "cancelled"}]}})
        said = STOPPED_NOTE
        if stopped[0] == "input_required" and asked:
            said = asked_words(asked[0])                   # the question, so the answer is read against it
            out["input_request"] = asked[0]
        loop.history.extend([{"role": "user", "content": text}, {"role": "assistant", "content": said}])
        out.update(subtype="incomplete", is_error=False, result=answer, reason=stopped[0])
    elif isinstance(crashed, MemoryError):
        import vimax_backend
        out.update(subtype="error", is_error=True, reason="out_of_memory", result=vimax_backend.OUT_OF_MEMORY)
        loop.history.extend([{"role": "user", "content": text}, {"role": "assistant", "content": STOPPED_NOTE}])
    elif crashed is not None:
        out.update(subtype="error", is_error=True, reason="harness_error",
                   result=f"The turn failed ({type(crashed).__name__}).")
    elif failed:
        # ViMax's own word that the turn failed: its model call was refused, or its tool loop ran out.
        # It has written the request and that sentence into its history itself.
        out.update(subtype="error", is_error=True, reason="provider_error", result=failed[-1])
        if ran and (loop.history is not before or len(loop.history) >= kept + 2):
            annotate(loop.history, text, ran_record(ran))
    else:
        out.update(subtype="success", is_error=False, result=answer)
        if loop.history is not before or len(loop.history) >= kept + 2:
            annotate(loop.history, text, ran_record(ran))
    if not save_history(cwd, sid, loop.history):
        emit({"type": "system", "subtype": "notice", "text": NOT_SAVED})
    account = film.account() if callable(getattr(film, "account", None)) else ""
    if account:
        emit({"type": "system", "subtype": "notice", "text": account})
    # However the turn ended: a film stopped half way has pictures and clips that were paid for.
    try:
        import vimax_products
        vimax_products.publish(cwd)
    except Exception:  # noqa: BLE001 — a copy that failed costs the person a file in a list, never the turn's result
        pass
    emit(out)
    if on_term:
        aio.remove_signal_handler(signal.SIGTERM)
    return out


def run_turn(job: dict, emit=_emit, llm=None, started: float | None = None, send=None, post=None) -> dict:
    """Run one turn and emit its events; returns the result event. `send` stands in for the media
    server's wire in a test, and `post` for the wire to the harness's MCP servers."""
    return asyncio.run(_run(job, emit, llm, started, send, post))


def _before_the_runner() -> None:
    """When memory runs out, the system stops this process before the runner that has to say so, and an encoder it
    started before this one (vimax_join). Best effort, and before the process is made undumpable: /proc is closed to it
    after that."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("500")
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--check"]:
        try:
            print(check(argv[1] if len(argv) > 1 else ""))
        except Exception as exc:  # noqa: BLE001 - the install reads the sentence
            print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        return 0
    raw = argv[0] if len(argv) == 1 else os.environ.pop("HR_DRIVER_JOB", "") if not argv else ""
    if not raw:
        print("usage: vimax_driver.py '<job json>' (or the job in HR_DRIVER_JOB), or --check", file=sys.stderr)
        return 2
    _before_the_runner()
    job = json.loads(raw)
    try:
        result = asyncio.run(_run_and_leave(job))
    except Exception as exc:  # noqa: BLE001 - a crash is a failed turn with its reason, never a silent exit
        _emit({"type": "result", "subtype": "error", "is_error": True,
               "result": f"The turn failed ({type(exc).__name__}).", "reason": "harness_error", "usage": {}})
        return 1
    return 0 if not result.get("is_error") else 1


async def _run_and_leave(job: dict) -> dict:
    """The turn, and then out: a request to the media server still running in a thread would hold the
    interpreter until it was answered, long after the result was written and the runner's grace had passed."""
    out = sys.stdout                    # the turn's own, taken before ViMax can point the name elsewhere
    result = await _run(job, _emitter(out), started=_STARTED)
    if result.get("subtype") == "incomplete":
        out.flush()
        if "vimax_join" in sys.modules:
            sys.modules["vimax_join"].stop()        # os._exit clears nothing up
        os._exit(0)
    return result


if __name__ == "__main__":
    sys.exit(main())
