"""A revised film is rendered again (runner/vimax_revision.py).

  the files of each stale kind are the ones ViMax's pipelines write, and a shot's frames are everything
      in its folder but its description and its clip
  a revision inside one scene reaches that scene and the joined film; one above the scenes reaches all
  a render with nothing stale is ViMax's own, untouched; `force` on its own renders nothing and says why
  a render after a revision: the stale files are moved, not deleted, the plan is completed by ViMax's
      planning for the same session, the render runs, the marks are cleared, the answer says what was
      made again, and the film before it is under films/<session>/earlier-<n>/
  a second revision is kept beside the first, and only its own targets set the scope
  a render that fails leaves the marks; a plan that cannot be completed renders nothing
  a script's film is planned again from the script, not as an idea
  through the driver: the tool ViMax's loop is given is the wrapped one

The module's own tests use a stand-in for ViMax's registry and pipelines; the ones marked `vimax` run
on ViMax's own session index and loop (HR_VIMAX_SRC).
"""
import asyncio
import dataclasses
import json
import os
import pathlib
import sys
import types

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import vimax_revision as vr  # noqa: E402
import vimax_driver as drv  # noqa: E402

SRC = os.environ.get("HR_VIMAX_SRC", "") or drv.source_dir()
vimax = pytest.mark.skipif(not SRC or not (pathlib.Path(SRC) / "agent_runtime" / "loop.py").is_file(),
                           reason="ViMax is not here: it is installed in a venv of its own (or name a tree in HR_VIMAX_SRC)")
SESSION = "20261209-a-film"


@dataclasses.dataclass
class Result:
    name: str
    ok: bool
    content: str
    metadata: dict = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class Spec:
    name: str
    description: str
    handler: object


class Registry:
    def __init__(self, **handlers):
        self._specs = {name: Spec(name, name, h) for name, h in handlers.items()}


class Index:
    """What vimax_revision reads of ViMax's SessionIndex, with ViMax's own file layout."""

    def __init__(self, cwd):
        self.cwd = pathlib.Path(cwd)
        self.logs_dir = self.cwd / ".vimax" / "logs"
        self.logs_dir.mkdir(parents=True)
        self.data = {"active_session_id": SESSION, "sessions": {SESSION: {
            "session_id": SESSION, "idea": "a red paper boat", "working_dir": f".working_dir/{SESSION}",
            "stale": {k: False for k in ("story", "characters", "script", "storyboard", "shot_descriptions",
                                          "camera_tree", "frames", "clips", "final_video")}}}}

    def load(self):
        return json.loads(json.dumps(self.data))

    def save(self, data):
        self.data = data

    def get(self, sid):
        return self.load()["sessions"].get(sid)

    def active(self):
        return self.get(self.data["active_session_id"])

    def working_dir(self, sid):
        return self.cwd / ".working_dir" / sid

    def revise(self, target, stale):
        for k in stale:
            self.data["sessions"][SESSION]["stale"][k] = True
        with (self.logs_dir / "revisions.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"timestamp": "t", "session_id": SESSION, "target": target, "stale": stale}) + "\n")


STORYBOARD = ["shot_descriptions", "camera_tree", "frames", "clips", "final_video"]


def film(cwd, scenes=2, mode="idea2video"):
    """A rendered film on disk, as ViMax leaves one: every file's text says which take it is."""
    wd = pathlib.Path(cwd) / ".working_dir" / SESSION
    top = wd / mode
    top.mkdir(parents=True)
    unit_dirs = [top / f"scene_{i}" for i in range(scenes)] if mode == "idea2video" else [top]
    if mode == "idea2video":
        for name in ("story.txt", "characters.json", "script.json"):
            (top / name).write_text("take 1", encoding="utf-8")
        (top / "character_portraits" / "0_Boat").mkdir(parents=True)
        (top / "character_portraits" / "0_Boat" / "front.png").write_text("take 1", encoding="utf-8")
        (top / vr.FILM).write_text("film take 1", encoding="utf-8")
    else:
        (top / "script.txt").write_text("INT. KERB", encoding="utf-8")
        (top / "characters.json").write_text("take 1", encoding="utf-8")
    for unit in unit_dirs:
        shot = unit / "shots" / "0"
        (shot / "first_frame_candidates").mkdir(parents=True)
        for rel in ("storyboard.json", "camera_tree.json", vr.FILM, "shots/0/shot_description.json", "shots/0/video.mp4",
                    "shots/0/first_frame.png", "shots/0/first_frame_selector_output.json", "shots/0/new_camera_0.png",
                    "shots/0/transition_video_from_shot_1.mp4", "shots/0/first_frame_candidates/candidate_0.png"):
            (unit / rel).write_text("take 1", encoding="utf-8")
    return wd


def tools(cwd, index, log, render_ok=True, plan_ok=True):
    """Stand-ins for ViMax's two tools that behave as its pipelines do: a file that is there is kept,
    one that is missing is written, and the render refuses to start without the plan's files."""
    wd = index.working_dir(SESSION)
    known = vr.units(wd)                    # a scene whose folder was moved whole is planned again under its name

    def write_missing(names, take):
        made = []
        for unit in known:
            for rel in names:
                if not (unit / rel).exists():
                    (unit / rel).parent.mkdir(parents=True, exist_ok=True)
                    (unit / rel).write_text(take, encoding="utf-8")
                    made.append((unit / rel).relative_to(wd).as_posix())
        return made

    async def plan(args, runtime=None):
        log.append(("plan", dict(args)))
        if not plan_ok:
            return Result(vr.PLAN, False, "Narrative planning failed: the model timed out")
        made = write_missing(["storyboard.json", "camera_tree.json", "shots/0/shot_description.json"], "take 2")
        if (wd / "idea2video" / "story.txt").is_file() and not (wd / "idea2video" / "script.json").exists():
            (wd / "idea2video" / "script.json").write_text("take 2", encoding="utf-8")
            made.append("idea2video/script.json")
        return Result(vr.PLAN, True, json.dumps({"generated": made}), {"generated": made})

    async def render(args, runtime=None):
        log.append(("render", dict(args)))
        missing = [u.name for u in known if not (u / "shots" / "0" / "shot_description.json").exists()
                   or not (u / "camera_tree.json").exists()]
        if missing:
            return Result(vr.RENDER, False, "Dependency missing: " + ", ".join(missing), {"error_type": "dependency_missing"})
        if not render_ok:
            return Result(vr.RENDER, False, "Render failed: the provider refused", {"error_type": "render_failed"})
        made = write_missing(["shots/0/first_frame.png", "shots/0/video.mp4", vr.FILM], "take 2")
        top = next(wd / m / vr.FILM for m in vr.MODES if (wd / m).is_dir() and any((wd / m).iterdir()))
        if not top.exists():
            top.write_text("film take 2", encoding="utf-8")
            made.append(top.relative_to(wd).as_posix())
        payload = {"session_id": SESSION, "render_started": True, "render_completed": True,
                   "final_video_path": top.relative_to(cwd).as_posix(), "made_here": made}
        return Result(vr.RENDER, True, json.dumps(payload), payload)

    registry = Registry(**{vr.RENDER: render, vr.PLAN: plan})
    assert vr.connect(registry, index, Result, cwd) is True
    return registry._specs[vr.RENDER].handler


def call(handler, **args):
    return asyncio.run(handler(args, None))


def text(path):
    return pathlib.Path(path).read_text(encoding="utf-8")


# ── the files of a kind, and the units a revision reaches ─────────────────────────────────────
def test_the_files_of_each_kind_are_the_ones_the_pipelines_write(tmp_path):
    wd = film(tmp_path, scenes=1)
    unit = wd / "idea2video" / "scene_0"
    names = lambda kind: sorted(p.relative_to(unit).as_posix() for p in vr.files_of(unit, kind))   # noqa: E731
    assert names("storyboard") == ["storyboard.json"] and names("camera_tree") == ["camera_tree.json"]
    assert names("final_video") == ["final_video.mp4"]
    assert names("shot_descriptions") == ["shots/0/shot_description.json"]
    assert names("clips") == ["shots/0/video.mp4"]
    assert names("frames") == ["shots/0/first_frame.png", "shots/0/first_frame_candidates",
                               "shots/0/first_frame_selector_output.json", "shots/0/new_camera_0.png",
                               "shots/0/transition_video_from_shot_1.mp4"]
    assert names("characters") == [] and names("story") == []          # no kind of ViMax's reaches the portraits
    (unit / "shots" / "0" / "video.mp4").unlink()
    assert names("clips") == []                                        # a file that is not there is not named


def test_a_revision_reaches_its_own_scene_and_one_above_the_scenes_reaches_all(tmp_path):
    wd = film(tmp_path, scenes=3)
    rel = lambda found: [u.relative_to(wd).as_posix() for u in found]   # noqa: E731
    every = ["idea2video/scene_0", "idea2video/scene_1", "idea2video/scene_2"]
    assert rel(vr.units(wd)) == every
    assert rel(vr.scope(wd, ["idea2video/scene_1/storyboard.json"])) == ["idea2video/scene_1"]
    assert rel(vr.scope(wd, ["idea2video/scene_2/shots/0/shot_description.json", "idea2video/scene_0/camera_tree.json"])) \
        == ["idea2video/scene_2", "idea2video/scene_0"]
    assert rel(vr.scope(wd, ["idea2video/scene_1/storyboard.json", "idea2video/script.json"])) == every
    assert rel(vr.scope(wd, ["idea2video/characters.json"])) == every
    assert rel(vr.scope(wd, [])) == every                               # marks with no revision on record


# ── nothing stale ─────────────────────────────────────────────────────────────────────────────
def test_with_nothing_stale_the_render_is_vimaxs_own_and_force_alone_renders_nothing(tmp_path):
    index, log = Index(tmp_path), []
    wd = film(tmp_path)
    render = tools(tmp_path, index, log)
    got = call(render, session_id=SESSION)
    assert got.ok and log == [("render", {"session_id": SESSION})] and "made_again" not in got.metadata
    assert not (wd / vr.KEPT).exists() and text(wd / "idea2video" / vr.FILM) == "film take 1"
    log.clear()
    got = call(render, session_id=SESSION, force=True)
    assert got.ok is False and got.content == vr.NOTHING_CHANGED and got.metadata["error_type"] == "nothing_to_render_again"
    assert log == [] and not (wd / vr.KEPT).exists()                    # ViMax's render was not called, nothing moved
    assert "revision_target" in vr.NOTHING_CHANGED and "nothing was paid for" in vr.NOTHING_CHANGED


def test_force_on_a_film_that_was_never_rendered_is_a_first_render(tmp_path):
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=1)
    (wd / "idea2video" / vr.FILM).unlink()
    assert call(tools(tmp_path, index, log), session_id=SESSION, force=True).ok
    assert log == [("render", {"session_id": SESSION, "force": True})]


def test_the_active_session_is_the_one_when_none_is_named_and_no_session_is_vimaxs_to_answer(tmp_path):
    index, log = Index(tmp_path), []
    film(tmp_path)
    render = tools(tmp_path, index, log)
    index.revise("idea2video/scene_0/shots/0/shot_description.json", ["frames", "clips", "final_video"])
    got = call(render)
    assert got.ok and got.metadata["made_again"] == ["frames", "clips", "final_video"]
    index.data["active_session_id"] = ""
    index.active = lambda: None
    log.clear()
    call(render)
    assert log == [("render", {})]


# ── a render after a revision ─────────────────────────────────────────────────────────────────
def test_a_revised_scene_is_rendered_again_and_the_rest_of_the_film_is_kept(tmp_path):
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=2)
    render = tools(tmp_path, index, log)
    (wd / "idea2video" / "scene_1" / "storyboard.json").write_text("revised", encoding="utf-8")
    index.revise("idea2video/scene_1/storyboard.json", STORYBOARD)

    got = call(render, session_id=SESSION, force=True)

    assert got.ok is True
    # the plan was completed by ViMax's planning, for the same session and with nothing else, then the render ran
    assert log == [("plan", {"session_id": SESSION}), ("render", {"session_id": SESSION, "force": True})]
    one, two = wd / "idea2video" / "scene_0", wd / "idea2video" / "scene_1"
    # the scene that was not revised: every file as it was
    assert all(text(p) == "take 1" for p in one.rglob("*") if p.is_file())
    # the revised one: its storyboard is the revision, what follows from it is new
    assert text(two / "storyboard.json") == "revised"
    for rel in ("camera_tree.json", "shots/0/shot_description.json", "shots/0/first_frame.png", "shots/0/video.mp4", vr.FILM):
        assert text(two / rel) == "take 2", rel
    assert text(wd / "idea2video" / vr.FILM) == "film take 2"
    # above the scenes nothing was touched: the story, the script, the characters and their portraits
    for rel in ("story.txt", "script.json", "characters.json", "character_portraits/0_Boat/front.png"):
        assert text(wd / "idea2video" / rel) == "take 1", rel
    # moved, not deleted: every superseded file is in .superseded/1 under the same path
    kept = wd / vr.KEPT / "1"
    for rel in ("idea2video/final_video.mp4", "idea2video/scene_1/final_video.mp4", "idea2video/scene_1/camera_tree.json",
                "idea2video/scene_1/shots/0/shot_description.json", "idea2video/scene_1/shots/0/video.mp4",
                "idea2video/scene_1/shots/0/first_frame.png", "idea2video/scene_1/shots/0/first_frame_candidates/candidate_0.png",
                "idea2video/scene_1/shots/0/transition_video_from_shot_1.mp4"):
        assert (kept / rel).is_file(), rel
    assert text(kept / "idea2video" / vr.FILM) == "film take 1"
    assert not (kept / "idea2video" / "scene_0").exists() and not (kept / "idea2video" / "scene_1" / "storyboard.json").exists()
    # the film before it is the person's too
    assert text(tmp_path / "films" / SESSION / "earlier-1" / vr.FILM) == "film take 1"
    # the answer says what happened, and it is the tool's content the model reads
    said = json.loads(got.content)
    assert said == got.metadata and said["render_completed"] is True
    assert said["made_again"] == ["shot_descriptions", "camera_tree", "frames", "clips", "final_video"]
    assert said["revised_units"] == ["idea2video/scene_1"] and said["earlier_film"] == f"films/{SESSION}/earlier-1/final_video.mp4"
    assert "portraits" in said["kept_from_before"] and "made_again" in said["kept_from_before"]
    # the marks are cleared, so the next render is ViMax's own again
    assert not any(index.get(SESSION)["stale"].values())
    log.clear()
    assert call(render, session_id=SESSION).ok and log == [("render", {"session_id": SESSION})]
    assert [p.name for p in (wd / vr.KEPT).iterdir() if p.is_dir()] == ["1"]


def test_a_revised_shot_description_needs_no_planning(tmp_path):
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=1)
    index.revise("idea2video/scene_0/shots/0/shot_description.json", ["frames", "clips", "final_video"])
    got = call(tools(tmp_path, index, log), session_id=SESSION)
    assert got.ok and [name for name, _ in log] == ["render"]
    assert got.metadata["made_again"] == ["frames", "clips", "final_video"]
    assert text(wd / "idea2video" / "scene_0" / "shots" / "0" / "shot_description.json") == "take 1"   # the revision itself stays
    assert text(wd / "idea2video" / "scene_0" / "camera_tree.json") == "take 1"


SHOT = ["frames", "clips", "final_video"]           # what ViMax marks stale for a revised shot description


def _shots(wd, scene, n, cameras):
    """The scene's film with n shots, all take 1, and its camera tree as ViMax writes one."""
    unit = wd / "idea2video" / scene
    for i in range(n):
        (unit / "shots" / str(i) / "first_frame_candidates").mkdir(parents=True, exist_ok=True)
        for name in ("shot_description.json", "video.mp4", "first_frame.png", "first_frame_candidates/candidate_0.png"):
            (unit / "shots" / str(i) / name).write_text("take 1", encoding="utf-8")
    (unit / "camera_tree.json").write_text(json.dumps(cameras), encoding="utf-8")
    return unit


def _render_missing(tmp_path, index, log):
    """The render of a scene of several shots: what is there is kept, what is missing is made."""
    wd = index.working_dir(SESSION)
    places = [s for u in vr.units(wd) for s in sorted((u / "shots").iterdir())]

    async def render(args, runtime=None):
        made = [f for s in places for f in (s / "first_frame.png", s / "video.mp4") if not f.exists()]
        log.append(sorted(f.relative_to(wd / "idea2video").as_posix() for f in made))
        for f in made:
            f.write_text("take 2", encoding="utf-8")
        for film_at in [*(u / vr.FILM for u in vr.units(wd)), wd / "idea2video" / vr.FILM]:
            if not film_at.exists():
                film_at.write_text("film take 2", encoding="utf-8")
        return Result(vr.RENDER, True, "{}", {})

    async def plan(args, runtime=None):
        log.append("plan")
        for u in vr.units(wd):
            for f in [u / "storyboard.json", u / "camera_tree.json", *(s / "shot_description.json" for s in places if u in s.parents)]:
                if not f.exists():
                    f.write_text("[]" if f.name == "camera_tree.json" else "take 2", encoding="utf-8")
        return Result(vr.PLAN, True, "{}", {})
    registry = Registry(**{vr.RENDER: render, vr.PLAN: plan})
    assert vr.connect(registry, index, Result, tmp_path) is True
    return registry._specs[vr.RENDER].handler


CAMERAS = [{"idx": 0, "active_shot_idxs": [0], "parent_shot_idx": None}, {"idx": 1, "active_shot_idxs": [1, 3], "parent_shot_idx": 0},
           {"idx": 2, "active_shot_idxs": [2], "parent_shot_idx": 0}]


def test_one_revised_shot_is_made_again_and_the_other_shots_are_kept_and_not_paid_for(tmp_path):
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=2)
    unit = _shots(wd, "scene_0", 4, CAMERAS)
    (unit / "shots" / "2" / "shot_description.json").write_text("revised", encoding="utf-8")
    index.revise("idea2video/scene_0/shots/2/shot_description.json", SHOT)
    got = call(_render_missing(tmp_path, index, log), session_id=SESSION)
    assert got.ok and log == [["scene_0/shots/2/first_frame.png", "scene_0/shots/2/video.mp4"]]
    assert [text(unit / "shots" / str(i) / "video.mp4") for i in range(4)] == ["take 1", "take 1", "take 2", "take 1"]
    assert text(unit / "shots" / "2" / "shot_description.json") == "revised"
    assert text(wd / "idea2video" / vr.FILM) == "film take 2" and text(unit / vr.FILM) == "film take 2"
    kept = wd / vr.KEPT / "1" / "idea2video" / "scene_0" / "shots"
    assert [p.name for p in kept.iterdir()] == ["2"] and (kept / "2" / "first_frame_candidates" / "candidate_0.png").is_file()
    assert got.metadata["revised_shots"] == ["idea2video/scene_0/shots/2"]
    assert got.metadata["kept_from_before"].startswith("every other shot of the revised shots' scenes")
    assert "kept_though_drawn_from_a_revised_shot" not in got.metadata          # no shot was drawn from shot 2


def test_kept_shots_that_were_drawn_from_the_revised_one_are_named(tmp_path):
    index, log = Index(tmp_path), []
    _shots(film(tmp_path, scenes=1), "scene_0", 4, CAMERAS)
    index.revise("idea2video/scene_0/shots/0/shot_description.json", SHOT)
    got = call(_render_missing(tmp_path, index, log), session_id=SESSION)
    assert log == [["scene_0/shots/0/first_frame.png", "scene_0/shots/0/video.mp4"]]
    # shots 1 and 2 start cameras whose parent is shot 0; shot 3 was drawn from shot 1, which did not change
    assert got.metadata["kept_though_drawn_from_a_revised_shot"] == ["idea2video/scene_0/shots/1", "idea2video/scene_0/shots/2"]
    index.revise("idea2video/scene_0/shots/1/shot_description.json", SHOT)
    got = call(_render_missing(tmp_path, index, log), session_id=SESSION)
    assert got.metadata["revised_shots"] == ["idea2video/scene_0/shots/1"]
    assert got.metadata["kept_though_drawn_from_a_revised_shot"] == ["idea2video/scene_0/shots/3"]


def test_a_revised_shot_beside_another_scenes_storyboard_keeps_its_revision(tmp_path):
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=2)
    unit = _shots(wd, "scene_1", 3, CAMERAS[:1])
    (unit / "shots" / "1" / "shot_description.json").write_text("revised", encoding="utf-8")
    index.revise("idea2video/scene_0/storyboard.json", STORYBOARD)
    index.revise("idea2video/scene_1/shots/1/shot_description.json", SHOT)
    assert call(_render_missing(tmp_path, index, log), session_id=SESSION).ok
    assert log == ["plan", ["scene_0/shots/0/first_frame.png", "scene_0/shots/0/video.mp4",
                            "scene_1/shots/1/first_frame.png", "scene_1/shots/1/video.mp4"]]
    assert text(unit / "shots" / "1" / "shot_description.json") == "revised"
    assert text(unit / "shots" / "0" / "shot_description.json") == "take 1"


@pytest.mark.parametrize("other,marks", [("idea2video/scene_0/storyboard.json", STORYBOARD), ("idea2video/script.json", ["storyboard", *STORYBOARD]),
                                         ("idea2video/scene_0/shots/9/shot_description.json", SHOT)])
def test_a_shot_is_not_taken_alone_when_more_than_shots_was_revised(tmp_path, other, marks):
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=1)
    unit = _shots(wd, "scene_0", 3, CAMERAS[:1])
    for target, stale in (("idea2video/scene_0/shots/2/shot_description.json", SHOT), (other, marks)):
        index.revise(target, stale)
    targets, _ = vr.pending_targets(index, SESSION, wd)
    assert vr.shots_revised(wd, unit, targets) == []
    assert vr.shots_revised(wd, unit, targets[:1]) == [unit / "shots" / "2"] and vr.shots_revised(wd, unit, []) == []


def test_a_second_revision_is_kept_beside_the_first_and_sets_its_own_scope(tmp_path):
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=2)
    render = tools(tmp_path, index, log)
    index.revise("idea2video/scene_0/storyboard.json", STORYBOARD)
    assert call(render, session_id=SESSION).metadata["revised_units"] == ["idea2video/scene_0"]
    index.revise("idea2video/scene_1/shots/0/shot_description.json", ["frames", "clips", "final_video"])
    got = call(render, session_id=SESSION)
    assert got.metadata["revised_units"] == ["idea2video/scene_1"]      # not scene_0 again: that revision was taken in
    assert got.metadata["earlier_film"] == f"films/{SESSION}/earlier-2/final_video.mp4"
    assert text(tmp_path / "films" / SESSION / "earlier-1" / vr.FILM) == "film take 1"
    assert text(tmp_path / "films" / SESSION / "earlier-2" / vr.FILM) == "film take 2"
    assert sorted(p.name for p in (wd / vr.KEPT).iterdir() if p.is_dir()) == ["1", "2"]
    assert not (wd / vr.KEPT / "2" / "idea2video" / "scene_0").exists()


def test_a_revision_above_the_scenes_reaches_every_scene(tmp_path):
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=2)
    index.revise("idea2video/script.json", ["storyboard", *STORYBOARD])
    got = call(tools(tmp_path, index, log), session_id=SESSION)
    assert got.ok and got.metadata["revised_units"] == ["idea2video/scene_0", "idea2video/scene_1"]
    assert got.metadata["made_again"] == ["storyboard", "shot_descriptions", "camera_tree", "frames", "clips", "final_video"]
    for scene in ("scene_0", "scene_1"):
        assert text(wd / "idea2video" / scene / "storyboard.json") == "take 2"
        assert text(wd / vr.KEPT / "1" / "idea2video" / scene / "storyboard.json") == "take 1"
    assert text(wd / "idea2video" / "script.json") == "take 1"          # the revised file itself is ViMax's to have written
    # every scene's folder went whole: nothing of the old scenes is left where ViMax's check would count it
    assert not (wd / "idea2video" / "scene_0" / "shots" / "0" / "new_camera_0.png").exists()
    assert (wd / vr.KEPT / "1" / "idea2video" / "scene_0" / "shots" / "0" / "new_camera_0.png").is_file()


def test_a_revised_story_has_the_script_made_again_or_the_change_never_reaches_the_film(tmp_path):
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=2)
    (wd / "idea2video" / "scene_1" / "characters.json").write_text("take 1", encoding="utf-8")
    (wd / "idea2video" / "story.txt").write_text("the same, at night", encoding="utf-8")
    # ViMax's own marks for a revised story: the storyboard and what follows, and not the script
    index.revise("idea2video/story.txt", ["storyboard", *STORYBOARD])
    got = call(tools(tmp_path, index, log), session_id=SESSION, force=True)
    assert got.ok and [name for name, _ in log] == ["plan", "render"]
    assert got.metadata["made_again"] == ["script", "storyboard", "shot_descriptions", "camera_tree", "frames", "clips", "final_video"]
    assert text(wd / "idea2video" / "script.json") == "take 2" and text(wd / vr.KEPT / "1" / "idea2video" / "script.json") == "take 1"
    assert text(wd / "idea2video" / "story.txt") == "the same, at night"
    for rel in ("characters.json", "character_portraits/0_Boat/front.png"):
        assert text(wd / "idea2video" / rel) == "take 1", rel
    assert (wd / vr.KEPT / "1" / "idea2video" / "scene_1" / "characters.json").is_file()      # the folder, whole
    assert text(wd / "idea2video" / "scene_1" / "storyboard.json") == "take 2"
    assert text(wd / "idea2video" / vr.FILM) == "film take 2"
    assert text(tmp_path / "films" / SESSION / "earlier-1" / vr.FILM) == "film take 1"


def test_a_revised_script_is_not_made_again_from_the_story(tmp_path):
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=1)
    (wd / "idea2video" / "script.json").write_text("revised", encoding="utf-8")
    index.revise("idea2video/script.json", ["storyboard", *STORYBOARD])
    got = call(tools(tmp_path, index, log), session_id=SESSION)
    assert got.ok and "script" not in got.metadata["made_again"] and text(wd / "idea2video" / "script.json") == "revised"


# ── what goes wrong ───────────────────────────────────────────────────────────────────────────
def test_a_render_that_fails_leaves_the_marks_and_the_next_one_goes_on(tmp_path):
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=1)
    index.revise("idea2video/scene_0/storyboard.json", STORYBOARD)
    got = call(tools(tmp_path, index, log, render_ok=False), session_id=SESSION)
    assert got.ok is False and got.content == "Render failed: the provider refused"      # ViMax's own answer, as it gave it
    assert index.get(SESSION)["stale"]["clips"] is True
    assert (wd / vr.KEPT / "1" / "idea2video" / vr.FILM).is_file() and not (wd / "idea2video" / vr.FILM).exists()
    assert text(tmp_path / "films" / SESSION / "earlier-1" / vr.FILM) == "film take 1"
    # a frame the failed render had already made again
    (wd / "idea2video" / "scene_0" / "shots" / "0" / "first_frame.png").write_text("paid for once", encoding="utf-8")
    # the next render: nothing is moved a second time, the plan is not made again, the film is made, the marks go
    log.clear()
    got = call(tools(tmp_path, index, log), session_id=SESSION)
    assert got.ok and [name for name, _ in log] == ["render"] and text(wd / "idea2video" / vr.FILM) == "film take 2"
    assert text(wd / "idea2video" / "scene_0" / "shots" / "0" / "first_frame.png") == "paid for once"
    assert not any(index.get(SESSION)["stale"].values())
    assert sorted(p.name for p in (wd / vr.KEPT).iterdir() if p.is_dir()) == ["1"]
    assert got.metadata["made_again"] == ["shot_descriptions", "camera_tree", "frames", "clips", "final_video"]
    assert got.metadata["earlier_film"] == f"films/{SESSION}/earlier-1/final_video.mp4"
    # and a revision made after that is a new one: it is moved for
    index.revise("idea2video/scene_0/shots/0/shot_description.json", ["frames", "clips", "final_video"])
    assert call(tools(tmp_path, index, log), session_id=SESSION).ok
    assert sorted(p.name for p in (wd / vr.KEPT).iterdir() if p.is_dir()) == ["1", "2"]


def test_a_plan_that_cannot_be_completed_renders_nothing(tmp_path):
    index, log = Index(tmp_path), []
    film(tmp_path, scenes=1)
    index.revise("idea2video/scene_0/storyboard.json", STORYBOARD)
    got = call(tools(tmp_path, index, log, plan_ok=False), session_id=SESSION)
    assert got.ok is False and got.metadata["error_type"] == "revision_plan_failed"
    assert "nothing was rendered" in got.content and "the model timed out" in got.content
    assert [name for name, _ in log] == ["plan"] and index.get(SESSION)["stale"]["frames"] is True
    # the next render completes the plan first: it was moved for, and not yet made again
    log.clear()
    got = call(tools(tmp_path, index, log), session_id=SESSION)
    assert got.ok and [name for name, _ in log] == ["plan", "render"]


def test_a_vimax_without_the_render_tool_is_left_alone_and_one_without_planning_says_so(tmp_path):
    assert vr.connect(Registry(), Index(tmp_path), Result, tmp_path) is False
    index = Index(tmp_path / "b")
    film(tmp_path / "b", scenes=1)

    async def render(args, runtime=None):
        raise AssertionError("not reached")

    registry = Registry(**{vr.RENDER: render})
    assert vr.connect(registry, index, Result, tmp_path / "b") is True
    index.revise("idea2video/scene_0/storyboard.json", STORYBOARD)
    got = call(registry._specs[vr.RENDER].handler, session_id=SESSION)
    assert got.ok is False and got.metadata["error_type"] == "revision_plan_unavailable"


# ── what the session still says was asked for ────────────────────────────────────────────────
def test_after_a_revision_the_model_is_shown_the_requirement_and_style_the_session_still_holds(tmp_path):
    index, log = Index(tmp_path), []
    film(tmp_path, scenes=1)
    index.data["sessions"][SESSION].update(user_requirement="One shot. Daylight.", style="naturalistic, daylight")
    tools(tmp_path, index, log)
    before = json.dumps(index.data, sort_keys=True)

    async def vimaxs(args, runtime=None):
        payload = {"session_id": SESSION, "revised": [args.get("revision_target")]} if args.get("revision_target") else {"session_id": SESSION, "generated": []}
        return Result(vr.PLAN, bool(args.get("ok", True)), json.dumps(payload) if args.get("ok", True) else "Revision target does not exist", payload)

    registry = Registry(**{vr.RENDER: vimaxs, vr.PLAN: vimaxs})
    vr.connect(registry, index, Result, tmp_path)
    plan = registry._specs[vr.PLAN].handler
    got = call(plan, session_id=SESSION, revision_target="idea2video/story.txt", revision_instruction="at night")
    said = json.loads(got.content)
    assert got.ok and said == got.metadata and said["revised"] == ["idea2video/story.txt"]
    assert said["session_user_requirement"] == "One shot. Daylight." and said["session_style"] == "naturalistic, daylight"
    assert said["before_rendering"] == vr.BEFORE_RENDERING
    for word in ("vimax_narrative_planning", "session_id", "user_requirement", "style", "contradicts"):
        assert word in vr.BEFORE_RENDERING, word
    assert json.dumps(index.data, sort_keys=True) == before              # shown, and nothing written
    # a plan that is not a revision, and a revision that failed, are ViMax's own answers
    got = call(plan, session_id=SESSION)
    assert "session_style" not in got.metadata and json.loads(got.content) == {"session_id": SESSION, "generated": []}
    got = call(plan, session_id=SESSION, revision_target="idea2video/nothing.txt", ok=False)
    assert got.ok is False and got.content == "Revision target does not exist" and "before_rendering" not in got.metadata


@vimax
def test_vimaxs_planning_stores_a_requirement_and_style_given_with_a_session(tmp_path):
    """What BEFORE_RENDERING tells the model to do is ViMax's own: _resolve_session, which every planning
    call goes through before anything else, stores a user_requirement and a style given with a session_id."""
    sys.path.insert(0, SRC)
    from agent_runtime.session_index import SessionIndex
    from agent_runtime.vimax_adapters import ViMaxAdapters
    index = SessionIndex(tmp_path)
    sid = index.create(idea="a red paper boat", user_requirement="Daylight.", style="daylight")["session_id"]
    adapters = ViMaxAdapters.__new__(ViMaxAdapters)
    adapters.session_index = index
    got = adapters._resolve_session(sid, idea="", script="", user_requirement="At night, one street lamp.", style="night")
    assert got["session_id"] == sid and got["user_requirement"] == "At night, one street lamp." and got["style"] == "night"
    assert index.get(sid)["idea"] == "a red paper boat"


# ── a script's film ───────────────────────────────────────────────────────────────────────────
def test_a_scripts_film_is_planned_again_from_the_script(tmp_path):
    index, log = Index(tmp_path), []
    index.data["sessions"][SESSION]["idea"] = "INT. KERB"                # ViMax keeps a script in the session's idea
    wd = film(tmp_path, mode="script2video")
    index.revise("script2video/storyboard.json", STORYBOARD)
    got = call(tools(tmp_path, index, log), session_id=SESSION)
    assert got.ok and log[0] == ("plan", {"session_id": SESSION, "script": "INT. KERB"})
    assert got.metadata["revised_units"] == ["script2video"]
    assert text(wd / "script2video" / vr.FILM) == "take 2" and text(wd / vr.KEPT / "1" / "script2video" / vr.FILM) == "take 1"
    assert text(tmp_path / "films" / SESSION / "earlier-1" / vr.FILM) == "take 1"
    assert text(wd / "script2video" / "storyboard.json") == "take 1" and text(wd / "script2video" / "script.txt") == "INT. KERB"


# ── on ViMax's own session index and loop ─────────────────────────────────────────────────────
@vimax
def test_vimaxs_own_marks_and_log_are_what_this_reads(tmp_path):
    sys.path.insert(0, SRC)
    from agent_runtime.session_index import SessionIndex, STALE_KEYS
    from agent_runtime.vimax_adapters import _stale_keys_for_revision
    assert set(vr.PLANNED) | set(vr.RENDERED) <= set(STALE_KEYS)
    # every kind ViMax's table can mark is one this module has files for, or one above the units
    marked = {k for t in ("a/storyboard.json", "a/shots/0/shot_description.json", "a/camera_tree.json", "script.json",
                          "story.txt", "characters.json", "anything") for k in _stale_keys_for_revision(t)}
    # "script" is this module's own addition for a revised story: ViMax's table never marks it
    assert marked == (set(vr.PLANNED) | set(vr.RENDERED)) - {"script"}
    assert "script" not in _stale_keys_for_revision("idea2video/story.txt")
    index = SessionIndex(tmp_path)
    session = index.create(idea="a red paper boat")
    sid = session["session_id"]
    wd = index.working_dir(sid)
    assert vr.pending_targets(index, sid, wd) == ([], 0) and vr._stale_of(index.get(sid)) == []
    index.mark_stale(sid, ["frames", "clips"])
    index.append_log("revisions", {"session_id": sid, "target": "idea2video/scene_0/storyboard.json", "stale": ["frames"]})
    index.append_log("revisions", {"session_id": "another", "target": "idea2video/scene_3/storyboard.json", "stale": []})
    assert vr._stale_of(index.get(sid)) == ["frames", "clips"]
    assert vr.pending_targets(index, sid, wd) == (["idea2video/scene_0/storyboard.json"], 1)
    vr._clear(index, sid, wd, 1)
    assert vr._stale_of(index.get(sid)) == [] and vr.pending_targets(index, sid, wd) == ([], 1)
    assert (wd / vr.KEPT / "handled.json").is_file()


@vimax
def test_the_render_tool_vimaxs_loop_is_given_is_the_wrapped_one_and_a_disable_still_removes_it(tmp_path):
    loop, gone, _added = drv.runtime_for({"cwd": str(tmp_path), "src": SRC}, tmp_path, llm=types.SimpleNamespace(complete=None))
    assert loop.tool_registry._specs[vr.PLAN].handler.__module__ == "vimax_revision"
    spec = loop.tool_registry._specs[vr.RENDER]
    assert spec.handler.__module__ == "vimax_revision" and vr.RENDER not in gone
    assert "force" in (spec.schema or {})                                # ViMax's own arguments, unchanged
    loop, gone, _added = drv.runtime_for({"cwd": str(tmp_path), "src": SRC, "tools_disabled": [vr.RENDER]}, tmp_path, llm=types.SimpleNamespace(complete=None))
    assert vr.RENDER in gone and vr.RENDER not in loop.tool_registry._specs


# ── a plan changed outside the planning tool (0.46.0 matrix, 2026-12-15) ─────────────────────
def _scene_plan(wd, scene, shots, cameras):
    unit = wd / "idea2video" / f"scene_{scene}"
    (unit / "storyboard.json").write_text(json.dumps([{"idx": i, "cam_idx": 0, "visual_desc": f"shot {i}"} for i in shots]),
                                          encoding="utf-8")
    (unit / "camera_tree.json").write_text(json.dumps(cameras), encoding="utf-8")


def test_a_plan_edited_by_hand_is_refused_before_vimax_renders(tmp_path):
    """gemini-3.5-flash-lite, refused by the budget check, cut a storyboard to one shot with run_command; the camera
    tree still named shots 1 and 2, and ViMax's render failed "list index out of range" in 7 ms. Now the render is
    answered in words, nothing is asked of ViMax, and the answer names the plan tool and the session's storyboards."""
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=1)
    _scene_plan(wd, 0, [0], [{"idx": 0, "active_shot_idxs": [0, 1, 2], "parent_cam_idx": None, "parent_shot_idx": None}])
    render = tools(tmp_path, index, log)
    got = call(render, session_id=SESSION)
    assert got.ok is False and got.metadata["error_type"] == "plan_files_disagree" and log == []
    assert "idea2video/scene_0/camera_tree.json names shots [1, 2]" in got.content
    assert vr.PLAN in got.content and "idea2video/scene_0/storyboard.json" in got.content
    # a storyboard numbered from 1 is the same failure in ViMax (it reads shots by position)
    _scene_plan(wd, 0, [1], [{"idx": 0, "active_shot_idxs": [1], "parent_cam_idx": None, "parent_shot_idx": None}])
    got = call(render, session_id=SESSION)
    assert got.ok is False and "numbers its shots [1]" in got.content and log == []


def test_a_plan_whose_files_agree_renders_and_one_that_cannot_be_read_is_vimaxs_to_judge(tmp_path):
    index, log = Index(tmp_path), []
    wd = film(tmp_path, scenes=1)
    _scene_plan(wd, 0, [0, 1], [{"idx": 0, "active_shot_idxs": [0], "parent_shot_idx": None},
                                {"idx": 1, "active_shot_idxs": [1], "parent_cam_idx": 0, "parent_shot_idx": 0}])
    render = tools(tmp_path, index, log)
    assert vr.plan_disagreement(wd) == ""
    got = call(render, session_id=SESSION)
    assert got.ok and log == [("render", {"session_id": SESSION})]
    # plan files that are not JSON lists (the stand-in film's "take 1") are not this module's to refuse
    assert vr.plan_disagreement(film(tmp_path / "other", scenes=1)) == ""


def test_a_revision_named_beside_an_idea_reaches_vimaxs_revision_path(tmp_path):
    """ViMax plans the idea and drops a revision_target sent with one, unread ("generated": [], nothing revised;
    0.46.0 matrix, a target that did not exist). The idea and script go, so ViMax revises or says the target is not there."""
    index, log = Index(tmp_path), []
    film(tmp_path, scenes=1)
    tools(tmp_path, index, log)
    seen = []

    async def vimaxs(args, runtime=None):
        seen.append(dict(args))
        return Result(vr.PLAN, False, "Revision target does not exist", {})

    registry = Registry(**{vr.RENDER: vimaxs, vr.PLAN: vimaxs})
    vr.connect(registry, index, Result, tmp_path)
    plan = registry._specs[vr.PLAN].handler
    call(plan, session_id=SESSION, idea="a red paper boat", style="cinematic", revision_target="idea2video/scene_001/storyboard.json",
         revision_instruction="one shot")
    assert seen == [{"session_id": SESSION, "style": "cinematic", "revision_target": "idea2video/scene_001/storyboard.json",
                     "revision_instruction": "one shot"}]
    call(plan, session_id=SESSION, idea="a red paper boat")             # a plan with no revision keeps its idea
    assert seen[-1] == {"session_id": SESSION, "idea": "a red paper boat"}
