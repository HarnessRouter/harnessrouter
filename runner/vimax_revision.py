"""A revised film is rendered again: the half of ViMax's revision that ViMax leaves undone.

ViMax revises one file of a film's plan (`vimax_narrative_planning` with a `revision_target`) and
writes down which kinds of artifact that makes stale (session_index.mark_stale: shot_descriptions,
camera_tree, frames, clips, final_video, and storyboard when the script changed). Nothing reads what
it wrote down. Its pipelines skip every step whose file is there, the joined film included, and the
`force` argument of `vimax_render_video` is declared and never used. So a render after a revision
answers `render_completed: true` with the film that was there before, and the model tells the person
the film was changed (measured 2026-12-09: no picture or clip was asked for, every mp4 kept its digest).

This module is put around ViMax's render tool (`connect`) and does what the marks say:

  the files of each stale kind are MOVED out of ViMax's sight, into `.superseded/<n>/` of the
      session's own folder with the same relative paths. Moved, not deleted: a film that comes out
      worse, or not at all, has not cost the one before it.
  only inside the unit that was revised when every revision named one (a scene's folder in idea
      mode), and the joined film above it; the whole film when a revision named a file above the units.
  only the shot's own pictures and clip when every revision inside a unit named a file of a shot
      (`shots/<n>/shot_description.json`): the other shots are kept, and not paid for again. Moved by the
      unit, a film of three shots asked for with only its last shot changed came back with all three
      new, the two the person had asked to keep among them (measured 2026-12-17). A kept shot that was
      first drawn from the revised one's picture is named in the answer, so it can be revised too.
  the plan's own stale files (shot descriptions, camera tree, a storyboard) are made again by
      ViMax's planning tool, called for the same session: it writes what is missing and keeps the rest.
  then ViMax's render runs. When it succeeds the marks are cleared and its answer says what was made
      again and where the film before it is kept. When it fails the marks stay, and the next render
      goes on from what is there: what was already moved for these revisions is not moved a second
      time, so a picture the failed render had made again is kept and not paid for twice.
  the film that was superseded is copied to `films/<session>/earlier-<n>/`, so the person has both.

What decides WHAT is made again is ViMax's own table (which revision makes which kinds stale) and the
file the model chose to revise. Nothing here chooses, with one addition to the table: a revised STORY
makes the script stale too. ViMax's table leaves the script as it was, and the storyboard is written
from the script, so the film came out again without the change (measured 2026-12-09: the story
revised to night, the new film in daylight). The pipeline writes the script from the story
(write_script_based_on_story), which is the dependency followed here. And when the story, the script
or the characters were revised, every scene's folder is moved whole: the script decides how many
scenes there are. `force` on its own, with nothing stale, renders
nothing and is answered with the reason: a render that changes nothing in the plan would be paid for
to get another take of the same thing, and a revision of the shot's description says what the take
should change (our call, 2026-12-09).

Not covered: a revision of characters.json does not make the portraits stale in ViMax's table, so the
portraits that are there are kept. A character the revision gave another name has none under that name,
and ViMax draws them (measured 2026-12-12: "The Red Paper Boat" became "The Blue Paper Boat", three new
portraits, the old three left beside them). The superseded files are never removed.

Nothing here needs ViMax installed: the registry, the session index and the result type are handed in.
"""
from __future__ import annotations

import dataclasses
import inspect
import json
import pathlib
import shutil

RENDER = "vimax_render_video"
PLAN = "vimax_narrative_planning"
KEPT = ".superseded"                    # in the session's folder; a dot name, so never handed to the person
FILM = "final_video.mp4"
OUT = "films"                           # vimax_products.OUT
MODES = ("idea2video", "script2video")
# The kinds ViMax's planning writes (its render refuses to start without them) and the kinds its render writes.
PLANNED = ("script", "storyboard", "shot_descriptions", "camera_tree")
BEFORE_RENDERING = (
    "session_user_requirement and session_style are what this session was first planned with. They were not "
    "changed by this revision, and everything that is written or drawn again is made with both of them as "
    "well as with the revised file. If the change the person asked for contradicts either one, call "
    "vimax_narrative_planning once more before rendering, with this session_id and the corrected "
    "user_requirement and style in full (no idea, no revision_target): that stores them and makes nothing."
)
# The files of an idea's film that every scene is derived from (Idea2VideoPipeline: the story, the
# characters taken from it, the script written from it).
ABOVE_THE_SCENES = ("story.txt", "script.json", "characters.json")
RENDERED = ("frames", "clips", "final_video")
NOTHING_CHANGED = ("Nothing in this film's plan was changed since it was rendered, so there is nothing to render "
                   "again and nothing was paid for. To change the film, revise the part of its plan that should "
                   "change with vimax_narrative_planning (revision_target and revision_instruction), then render.")


def units(working_dir: pathlib.Path) -> list[pathlib.Path]:
    """The folders of a session that each hold one storyboard and its shots: every scene of an idea's
    film, and the script's own folder."""
    out = []
    idea = working_dir / "idea2video"
    if idea.is_dir():
        out += sorted(p for p in idea.glob("scene_*") if p.is_dir() and not p.is_symlink())
    script = working_dir / "script2video"
    if (script / "storyboard.json").is_file() or (script / "shots").is_dir():
        out.append(script)
    return out


def files_of(unit: pathlib.Path, kind: str) -> list[pathlib.Path]:
    """The files and folders of one stale kind inside a unit, by the names ViMax's pipelines write."""
    shots = [p for p in sorted((unit / "shots").glob("*")) if p.is_dir() and not p.is_symlink()] if (unit / "shots").is_dir() else []
    if kind == "storyboard":
        found = [unit / "storyboard.json"]
    elif kind == "camera_tree":
        found = [unit / "camera_tree.json"]
    elif kind == "final_video":
        found = [unit / FILM]
    elif kind == "shot_descriptions":
        found = [s / "shot_description.json" for s in shots]
    elif kind == "clips":
        found = [s / "video.mp4" for s in shots]
    elif kind == "frames":
        # everything a shot's folder holds but its description and its clip: the frames, the candidates
        # they were chosen among, the selector's outputs, the camera pictures and the transition videos
        found = [p for s in shots for p in sorted(s.iterdir()) if p.name not in ("shot_description.json", "video.mp4")]
    else:
        found = []
    return [p for p in found if p.exists() or p.is_symlink()]


def scope(working_dir: pathlib.Path, targets: list[str]) -> list[pathlib.Path]:
    """The units a set of revised files reaches: the ones the files are in, or every unit when one of
    them is above the units (the story, the script, the characters) or none is known."""
    every = units(working_dir)
    if not targets:
        return every
    picked = []
    for target in targets:
        path = working_dir / pathlib.PurePosixPath(target)
        unit = next((u for u in every if u == path.parent or u in path.parents), None)
        if unit is None:
            return every
        if unit not in picked:
            picked.append(unit)
    return picked


def shots_revised(working_dir: pathlib.Path, unit: pathlib.Path, targets: list[str]) -> list[pathlib.Path]:
    """The folders of the shots a unit's revisions named, or [] when the unit is to be taken whole: a revision
    named another of its files (its storyboard), or a file outside every unit, or none is known."""
    every, picked = units(working_dir), []
    for target in targets:
        path = working_dir / pathlib.PurePosixPath(target)
        home = next((u for u in every if u in path.parents), None)
        if home is None:
            return []
        if home != unit:
            continue
        rel = path.relative_to(unit).parts
        shot = unit / "shots" / rel[1] if len(rel) > 2 and rel[0] == "shots" else None
        if shot is None or not shot.is_dir() or shot.is_symlink():
            return []
        if shot not in picked:
            picked.append(shot)
    return picked


def drawn_from(unit: pathlib.Path, shots: list[pathlib.Path]) -> list[str]:
    """The numbers of the unit's other shots whose first picture was drawn from one of these: by ViMax's camera
    tree, a camera's first shot from its parent shot, and a camera's later shots from its first."""
    named, out = {s.name for s in shots}, []
    for cam in _json_list(unit / "camera_tree.json") or []:
        own = [str(i) for i in (cam.get("active_shot_idxs") or [])] if isinstance(cam, dict) else []
        if not own:
            continue
        out += own[:1] if str(cam.get("parent_shot_idx")) in named else []
        out += own[1:] if own[0] in named else []
    return sorted({i for i in out if i not in named}, key=lambda i: (len(i), i))


def _handled_path(working_dir: pathlib.Path) -> pathlib.Path:
    return working_dir / KEPT / "handled.json"


def pending_targets(index, session_id: str, working_dir: pathlib.Path) -> tuple[list[str], int]:
    """The files revised in this session since the last render that took a revision in -> (their
    paths from the session's folder, how many revisions the session's log holds). ViMax's own log of
    revisions is read (`.vimax/logs/revisions.jsonl`); a line that cannot be read is skipped."""
    rows = []
    try:
        for line in (pathlib.Path(index.logs_dir) / "revisions.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            payload = row.get("payload") if isinstance(row, dict) and isinstance(row.get("payload"), dict) else row
            if isinstance(payload, dict) and str(payload.get("session_id") or "") == session_id:
                rows.append(str(payload.get("target") or ""))
    except (OSError, AttributeError, TypeError):
        return [], 0
    try:
        done = int(_state(working_dir).get("revisions") or 0)
    except (ValueError, TypeError):
        done = 0
    return [t for t in rows[done:] if t], len(rows)


def _state(working_dir: pathlib.Path) -> dict:
    """What this module wrote down for a session: {"revisions": how many of the session's revisions a
    finished render took in, "started": the render under way for later ones, or nothing}."""
    try:
        doc = json.loads(_handled_path(working_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _write_state(working_dir: pathlib.Path, doc: dict) -> None:
    try:
        _handled_path(working_dir).parent.mkdir(parents=True, exist_ok=True)
        _handled_path(working_dir).write_text(json.dumps(doc) + chr(10), encoding="utf-8")
    except OSError:
        pass


def supersede(cwd: pathlib.Path, working_dir: pathlib.Path, stale: list[str], targets: list[str]) -> dict:
    """Move the stale files out of ViMax's sight and keep the film for the person.

    -> {"kept_in": the folder they went to (from the workspace) or "", "moved": {kind: how many},
        "earlier_film": the copy of the superseded film under films/ or "", "units": [their names],
        "shots": [the shots taken alone], "drawn_from_them": [kept shots first drawn from one of those]}"""
    cwd, working_dir = pathlib.Path(cwd), pathlib.Path(working_dir)
    reached = scope(working_dir, targets)
    kept_root = working_dir / KEPT
    n = 1 + sum(1 for p in kept_root.glob("*") if p.is_dir()) if kept_root.is_dir() else 1
    kept = kept_root / str(n)
    moved: dict[str, int] = {}
    earlier = ""
    alone = {unit: shots_revised(working_dir, unit, targets) for unit in reached}
    # A unit taken by its shots keeps its plan whatever another unit's revision made stale: the plan's one file that
    # changed there is the description the model revised, and moving it would lose the revision.
    picked: list[tuple[str, pathlib.Path]] = [
        (kind, p) for unit in reached for kind in stale for p in files_of(unit, kind)
        if not alone[unit] or (kind in RENDERED and (p.parent == unit or any(s in p.parents for s in alone[unit])))]
    idea = working_dir / "idea2video"
    if "storyboard" in stale and any(pathlib.PurePosixPath(t).name in ABOVE_THE_SCENES for t in targets):
        # The script is what the scenes are cut from. A revised story leaves ViMax's script as it was
        # (its table marks the storyboard stale and not the script, and the storyboard is written
        # from the script), so the script is made again from the story. And a script made again, or
        # revised, can have another number of scenes: every scene's folder goes whole, since a folder
        # left from a scene that is no longer in the script stops ViMax's render at its check.
        if any(pathlib.PurePosixPath(t).name == "story.txt" for t in targets) and (idea / "script.json").is_file():
            picked.append(("script", idea / "script.json"))
        scenes = [u for u in reached if u.parent == idea]
        picked = [(kind, p) for kind, p in picked if not any(s in p.parents for s in scenes)]
        # a scene's folder is one move that takes every stale kind it holds
        picked += [("+".join(k for k in stale if files_of(s, k)) or "storyboard", s) for s in scenes]
    if "final_video" in stale:
        # the film joined from the units: an idea's film is above its scenes, a script's is its unit's own
        picked += [("final_video", working_dir / mode / FILM) for mode in MODES
                   if (working_dir / mode / FILM).exists() and not any(p == working_dir / mode / FILM for _k, p in picked)]
        film = next((working_dir / mode / FILM for mode in MODES if (working_dir / mode / FILM).is_file()), None)
        if film is not None:
            at = pathlib.PurePosixPath(OUT) / working_dir.name / f"earlier-{n}" / FILM
            try:
                (cwd / at).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(film, cwd / at)
                earlier = at.as_posix()
            except OSError:
                earlier = ""
    for kind, path in picked:
        dst = kept / path.relative_to(working_dir)
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(dst))
        except OSError:
            continue
        for k in kind.split("+"):
            moved[k] = moved.get(k, 0) + 1
    return {"kept_in": kept.relative_to(cwd).as_posix() if moved else "", "moved": moved, "earlier_film": earlier,
            "units": [u.relative_to(working_dir).as_posix() for u in reached],
            "shots": [s.relative_to(working_dir).as_posix() for u in reached for s in alone[u]],
            "drawn_from_them": [f"{u.relative_to(working_dir).as_posix()}/shots/{i}" for u in reached for i in drawn_from(u, alone[u])]}


def _stale_of(session: dict) -> list[str]:
    marks = session.get("stale") if isinstance(session, dict) else None
    return [k for k, v in marks.items() if v] if isinstance(marks, dict) else []


def _clear(index, session_id: str, working_dir: pathlib.Path, revisions: int) -> None:
    data = index.load()
    record = (data.get("sessions") or {}).get(session_id)
    if isinstance(record, dict) and isinstance(record.get("stale"), dict):
        record["stale"] = {k: False for k in record["stale"]}
        index.save(data)
    _write_state(working_dir, {"revisions": revisions})


def _json_list(path: pathlib.Path):
    """A plan file's list, or None when it is not there or is not a JSON list (then ViMax's own loader decides)."""
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return got if isinstance(got, list) else None


def plan_disagreement(working_dir: pathlib.Path) -> str:
    """How a unit's plan files disagree with each other, in words, or "" when they agree (or cannot be read).

    ViMax reads a unit's shot descriptions by position, in storyboard order, and its camera tree by the shot
    numbers it names, so a storyboard whose shots are not numbered 0..n-1, or a camera tree that names a shot
    the storyboard does not have, fails the render with "list index out of range" before anything is asked
    of the media server. That is what a plan edited by hand looks like: measured 2026-12-15 (0.46.0 matrix,
    gemini-3.5-flash-lite), the model cut a storyboard to one shot with run_command after the budget check
    refused its three clips, and the camera tree still named shots 1 and 2."""
    for mode in MODES:
        top = working_dir / mode
        units = [top] if mode == "script2video" else sorted(p for p in top.glob("scene_*") if p.is_dir())
        for unit in units:
            board, tree = _json_list(unit / "storyboard.json"), _json_list(unit / "camera_tree.json")
            if board is None:
                continue
            rel = unit.relative_to(working_dir).as_posix()
            shots = [s.get("idx") for s in board if isinstance(s, dict)]
            if shots != list(range(len(shots))):
                return f"{rel}/storyboard.json numbers its shots {shots}, where ViMax reads them by position as 0 to {len(shots) - 1}"
            if tree is None:
                continue
            for cam in tree:
                if not isinstance(cam, dict):
                    continue
                named = [*(cam.get("active_shot_idxs") or []),
                         *([cam["parent_shot_idx"]] if cam.get("parent_shot_idx") is not None else [])]
                gone = [i for i in named if i not in shots]
                if gone:
                    return (f"{rel}/camera_tree.json names shot{'s' if len(gone) > 1 else ''} {gone}, which "
                            f"{rel}/storyboard.json does not have (its shots are {shots})")
    return ""


def _disagreement_result(result_type, session_id: str, working_dir: pathlib.Path, why: str):
    boards = sorted(p.relative_to(working_dir).as_posix() for mode in MODES for p in (working_dir / mode).rglob("storyboard.json"))
    return result_type(RENDER, False,
                       f"The film's plan does not hold together, so nothing was rendered: {why}. A plan file changed "
                       f"outside {PLAN} is not one ViMax can render. Change the plan with {PLAN} and a revision_target "
                       f"(this session's storyboards: {', '.join(boards) or 'none'}) and a revision_instruction, "
                       "or plan the film again in a new session.",
                       {"error_type": "plan_files_disagree", "session_id": session_id, "why": why})


async def _call(handler, args: dict, runtime):
    params = inspect.signature(handler).parameters
    got = handler(args, runtime) if len(params) >= 2 else handler(args)
    return await got if inspect.isawaitable(got) else got


def connect(registry, index, result_type, cwd) -> bool:
    """Put this module around ViMax's render tool in its registry -> whether the tool was there.

    Done before the harness's disabled tools are taken out, so a disabled render stays disabled. The
    planning tool's handler is kept from here: a harness with Plan a Story off can still have a
    revised film's plan completed, which is part of rendering it, not a plan the model asked for."""
    spec = registry._specs.get(RENDER)
    if spec is None:
        return False
    render = spec.handler
    plan_spec = registry._specs.get(PLAN)
    plan = plan_spec.handler if plan_spec is not None else None
    cwd = pathlib.Path(cwd)

    async def run(args, runtime=None):
        args = args if isinstance(args, dict) else {}
        session_id = str(args.get("session_id") or "").strip()
        session = index.get(session_id) if session_id else index.active()
        if not isinstance(session, dict):
            return await _call(render, args, runtime)
        session_id = str(session.get("session_id") or "")
        stale = _stale_of(session)
        working_dir = pathlib.Path(index.working_dir(session_id))
        if not stale:
            if args.get("force") and any((working_dir / mode / FILM).is_file() for mode in MODES):
                return result_type(RENDER, False, NOTHING_CHANGED, {"error_type": "nothing_to_render_again", "session_id": session_id})
            why = plan_disagreement(working_dir)
            if why:
                return _disagreement_result(result_type, session_id, working_dir, why)
            return await _call(render, args, runtime)
        targets, revisions = pending_targets(index, session_id, working_dir)
        state = _state(working_dir)
        started = state.get("started") if isinstance(state.get("started"), dict) else {}
        if started.get("revisions") == revisions and sorted(started.get("stale") or []) == sorted(stale) \
                and isinstance(started.get("done"), dict):
            done = started["done"]                  # a render for these revisions failed: go on from it
        else:
            done = supersede(cwd, working_dir, stale, targets)
            started = {"revisions": revisions, "stale": stale, "done": done, "planned": False}
            _write_state(working_dir, {**state, "started": started})
        if any(k in done["moved"] for k in PLANNED) and not started.get("planned"):
            if plan is None:
                return result_type(RENDER, False, "The revised plan could not be completed: this ViMax has no planning tool.",
                                   {"error_type": "revision_plan_unavailable", "session_id": session_id, **done})
            again = {"session_id": session_id}
            if not (working_dir / "idea2video" / "story.txt").is_file() and (working_dir / "script2video" / "script.txt").is_file():
                again["script"] = str(session.get("idea") or "") or (working_dir / "script2video" / "script.txt").read_text(encoding="utf-8")
            planned = await _call(plan, again, runtime)
            if not getattr(planned, "ok", False):
                return result_type(RENDER, False, "The revised plan could not be completed, so nothing was rendered: "
                                   + str(getattr(planned, "content", ""))[:600],
                                   {"error_type": "revision_plan_failed", "session_id": session_id, **done})
            started["planned"] = True
            _write_state(working_dir, {**state, "started": started})
        why = plan_disagreement(working_dir)
        if why:
            return _disagreement_result(result_type, session_id, working_dir, why)
        result = await _call(render, args, runtime)
        if not getattr(result, "ok", False):
            return result
        _clear(index, session_id, working_dir, revisions)
        payload = dict(getattr(result, "metadata", None) or {})
        payload["made_again"] = [k for k in (*PLANNED, *RENDERED) if k in done["moved"]]
        payload["revised_units"] = done["units"]
        payload["kept_from_before"] = "everything of the film that made_again does not name; a character's portraits are kept, and drawn only for a character the revision gave a new name"
        if done.get("shots"):
            payload["revised_shots"] = done["shots"]
            payload["kept_from_before"] = ("every other shot of the revised shots' scenes, with its pictures and clip, and " +
                                           payload["kept_from_before"])
        if done.get("drawn_from_them"):
            payload["kept_though_drawn_from_a_revised_shot"] = done["drawn_from_them"]
            payload["to_carry_the_change_into_them"] = ("These shots were first drawn from a revised shot's picture and were kept as "
                                                        "they are. If the person wants the change there too, revise each one's "
                                                        "shot_description.json the same way and render again.")
        if done["earlier_film"]:
            payload["earlier_film"] = done["earlier_film"]
        return result_type(RENDER, True, json.dumps(payload, ensure_ascii=False, indent=2), payload)

    async def told(args, runtime=None):
        """ViMax's planning, and after a revision what the session still says was asked for.

        ViMax keeps the requirement and the style of the first plan in the session and gives both to
        the model again for everything it writes or draws later; a revision changes one file and
        neither of them. Measured 2026-12-09: the story revised to night, the script written again
        from it, the film in daylight, since the requirement said "Daylight." Whether a change
        contradicts them is the model's to judge, so it is shown both and told how ViMax takes new
        ones (its planning tool stores a user_requirement and a style given with a session_id).
        A call that names a revision_target AND an idea or a script is taken by ViMax as a plan of that idea and
        its revision_target is dropped unread: answered ok, "generated": [], nothing revised (0.46.0 matrix,
        2026-12-15, a target that did not even exist). So the idea and the script go, and ViMax's own revision
        path runs: it revises the file, or says the target does not exist."""
        args = args if isinstance(args, dict) else {}
        if str(args.get("revision_target") or "").strip() and (args.get("idea") or args.get("script")):
            args = {k: v for k, v in args.items() if k not in ("idea", "script")}
        result = await _call(plan, args, runtime)
        if not getattr(result, "ok", False) or not str(args.get("revision_target") or "").strip():
            return result
        payload = dict(getattr(result, "metadata", None) or {})
        session = index.get(str(payload.get("session_id") or args.get("session_id") or "")) or {}
        payload["session_user_requirement"] = str(session.get("user_requirement") or "")
        payload["session_style"] = str(session.get("style") or "")
        payload["before_rendering"] = BEFORE_RENDERING
        return result_type(PLAN, True, json.dumps(payload, ensure_ascii=False, indent=2), payload)

    registry._specs[RENDER] = dataclasses.replace(spec, handler=run)
    if plan_spec is not None:
        registry._specs[PLAN] = dataclasses.replace(plan_spec, handler=told)
    return True
