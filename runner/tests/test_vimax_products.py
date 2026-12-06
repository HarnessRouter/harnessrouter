"""What a ViMax film leaves for the person (runner/vimax_products.py).

No ViMax and no media server: the tree under `.working_dir/` is written here as ViMax 1.2.0 wrote it
for the one measured film (two shots, one scene: the 33 files its run listed), and what is copied out of it is read back.

  the film, its clips, its pictures and what was written on the way are copied; ViMax's own records stay
  the layout under films/<session>/ is ViMax's own
  a scene's cut of a one-scene film, and a scene's copy of the characters, are not handed over twice
  the film is the newest of what a turn copies
  a second turn that rendered nothing copies nothing; a file ViMax wrote again is copied again
  links, dot folders and unknown names are never followed or copied
"""
import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import vimax_backend  # noqa: E402
import vimax_products as vp  # noqa: E402

SESSION = "20261202-122019-a-red-paper-boat-drifts-along-a"
# the measured film's tree, as hr-verify run 2026-12-02-vimax-film-3 listed it
MEASURED = [
    *[f"idea2video/character_portraits/{c}/{v}.png" for c in ("0_The Red Paper Boat", "1_The Yellow Leaf", "2_The Rainwater Stream")
      for v in ("back", "front", "side")],
    "idea2video/character_portraits_registry.json", "idea2video/characters.json", "idea2video/final_video.mp4",
    "idea2video/scene_0/camera_tree.json", "idea2video/scene_0/characters.json", "idea2video/scene_0/final_video.mp4",
    *[f"idea2video/scene_0/shots/{i}/{n}" for i in (0, 1) for n in (
        "first_frame.png", "first_frame_candidates/candidate_0.png", "first_frame_candidates/candidate_1.png",
        "first_frame_candidates/selection.json", "first_frame_selector_output.json", "shot_description.json", "video.mp4")],
    "idea2video/scene_0/storyboard.json", "idea2video/script.json", "idea2video/story.txt", "render_status.json",
]
OWN = {"character_portraits_registry.json", "camera_tree.json", "selection.json", "first_frame_selector_output.json",
       "render_status.json"}


def tree(cwd: pathlib.Path, names=MEASURED, session=SESSION) -> pathlib.Path:
    root = cwd / vp.WORKING / session
    for i, name in enumerate(names):
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        # every file its own bytes, but for the two lists of characters, which ViMax writes alike
        p.write_bytes(b"the characters" if p.name == "characters.json" else f"{i}:{name}".encode())
        os.utime(p, (1_700_000_000 + i, 1_700_000_000 + i))
    return root


def under(cwd: pathlib.Path) -> set[str]:
    out = cwd / vp.OUT
    return {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()} if out.is_dir() else set()


def test_of_the_measured_films_33_files_what_is_copied_is_what_a_person_would_look_at(tmp_path):
    assert len(MEASURED) == 33
    tree(tmp_path)
    got = vp.publish(tmp_path)
    there = under(tmp_path)
    assert there == {f"{SESSION}/{n}" for n in MEASURED} - {f"{SESSION}/{n}" for n in MEASURED if n.rsplit("/", 1)[-1] in OWN} \
        - {f"{SESSION}/idea2video/scene_0/final_video.mp4", f"{SESSION}/idea2video/scene_0/characters.json"}
    assert len(there) == 24 and sorted(got["copied"]) == sorted(f"{vp.OUT}/{n}" for n in there)
    assert got["films"] == [f"{vp.OUT}/{SESSION}/idea2video/final_video.mp4"]
    kinds = {pathlib.PurePosixPath(n).suffix for n in there}
    assert kinds == {".png", ".mp4", ".json", ".txt"}
    assert sum(n.endswith(".png") for n in there) == 15 and sum(n.endswith("video.mp4") for n in there) == 3


def test_a_copy_is_the_file_byte_for_byte_under_vimaxs_own_layout(tmp_path):
    root = tree(tmp_path)
    vp.publish(tmp_path)
    for name in ("idea2video/final_video.mp4", "idea2video/scene_0/shots/1/video.mp4", "idea2video/story.txt",
                 "idea2video/character_portraits/0_The Red Paper Boat/front.png"):
        assert (tmp_path / vp.OUT / SESSION / name).read_bytes() == (root / name).read_bytes()
    assert not list((tmp_path / vp.OUT).rglob("*.part"))


def test_vimaxs_own_tree_is_left_exactly_as_it_was(tmp_path):
    root = tree(tmp_path)
    before = {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}
    vp.publish(tmp_path)
    after = {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}
    assert before == after and len(after) == 33


def test_the_film_is_the_newest_of_what_a_turn_copies(tmp_path):
    """A turn hands back a limited number of files, the newest first (the gateway's RESP_MAX_FILES)."""
    root = tree(tmp_path)
    os.utime(root / "idea2video/final_video.mp4", (1_600_000_000, 1_600_000_000))      # ViMax's oldest, for the test
    vp.publish(tmp_path, now=lambda: 1_800_000_000.0)
    out = tmp_path / vp.OUT
    newest = max((p for p in out.rglob("*") if p.is_file()), key=lambda p: p.stat().st_mtime)
    assert newest == out / SESSION / "idea2video" / "final_video.mp4" and newest.stat().st_mtime == 1_800_000_000.0
    assert (out / SESSION / "idea2video/story.txt").stat().st_mtime_ns == (root / "idea2video/story.txt").stat().st_mtime_ns


def test_a_turn_that_rendered_nothing_copies_nothing(tmp_path):
    tree(tmp_path)
    assert len(vp.publish(tmp_path)["copied"]) == 24
    film = tmp_path / vp.OUT / SESSION / "idea2video" / "final_video.mp4"
    at = film.stat().st_mtime_ns
    assert vp.publish(tmp_path) == {"copied": [], "films": []}
    assert film.stat().st_mtime_ns == at                    # and the film is not made new again


def test_what_vimax_wrote_again_is_copied_again_and_nothing_else(tmp_path):
    root = tree(tmp_path)
    vp.publish(tmp_path)
    for name in ("idea2video/scene_0/shots/1/video.mp4", "idea2video/final_video.mp4"):
        (root / name).write_bytes(b"rendered again")
    got = vp.publish(tmp_path)
    assert sorted(got["copied"]) == [f"{vp.OUT}/{SESSION}/idea2video/final_video.mp4",
                                     f"{vp.OUT}/{SESSION}/idea2video/scene_0/shots/1/video.mp4"]
    assert (tmp_path / vp.OUT / SESSION / "idea2video/final_video.mp4").read_bytes() == b"rendered again"
    assert vp.publish(tmp_path)["copied"] == []


def test_what_a_person_was_given_stays_when_vimax_removes_its_own(tmp_path):
    root = tree(tmp_path)
    vp.publish(tmp_path)
    (root / "idea2video/scene_0/shots/0/video.mp4").unlink()
    assert vp.publish(tmp_path)["copied"] == []
    assert (tmp_path / vp.OUT / SESSION / "idea2video/scene_0/shots/0/video.mp4").is_file()


def test_a_film_of_several_scenes_keeps_every_scenes_cut(tmp_path):
    names = ["idea2video/final_video.mp4", "idea2video/characters.json",
             *[f"idea2video/scene_{s}/{n}" for s in (0, 1) for n in ("final_video.mp4", "characters.json", "shots/0/video.mp4")]]
    root = tree(tmp_path, names)
    (root / "idea2video/scene_1/characters.json").write_bytes(b"this scene's own characters")
    got = vp.publish(tmp_path)
    there = under(tmp_path)
    assert {f"{SESSION}/idea2video/scene_0/final_video.mp4", f"{SESSION}/idea2video/scene_1/final_video.mp4"} <= there
    assert f"{SESSION}/idea2video/scene_1/characters.json" in there         # it says something of its own
    assert f"{SESSION}/idea2video/scene_0/characters.json" not in there     # the film's list again
    assert sorted(got["films"]) == sorted(f"{vp.OUT}/{SESSION}/idea2video/{n}"
                                          for n in ("final_video.mp4", "scene_0/final_video.mp4", "scene_1/final_video.mp4"))


def test_a_scenes_cut_with_no_film_above_it_is_the_film_there_is(tmp_path):
    """A render that stopped before the last cut: the scene's own cut is all there is to watch."""
    tree(tmp_path, ["idea2video/scene_0/final_video.mp4", "idea2video/scene_0/shots/0/video.mp4"])
    assert vp.publish(tmp_path)["films"] == [f"{vp.OUT}/{SESSION}/idea2video/scene_0/final_video.mp4"]
    assert f"{SESSION}/idea2video/scene_0/final_video.mp4" in under(tmp_path)


def test_every_session_under_the_working_tree_has_its_own_folder(tmp_path):
    tree(tmp_path, ["script2video/final_video.mp4"], session="20261203-first")
    tree(tmp_path, ["idea2video/final_video.mp4", "idea2video/story.txt"], session="20261204-second")
    vp.publish(tmp_path)
    assert under(tmp_path) == {"20261203-first/script2video/final_video.mp4", "20261204-second/idea2video/final_video.mp4",
                               "20261204-second/idea2video/story.txt"}


@pytest.mark.parametrize("name,copied", [
    ("idea2video/scene_0/shots/1/transition_video_from_shot_0.mp4", True),      # paid for, and a person may look
    ("idea2video/scene_0/shots/1/new_camera_1.png", True),
    ("idea2video/scene_0/shots/0/last_frame.png", True),
    ("idea2video/scene_0/shots/0/SHOT.PNG", True),
    ("idea2video/notes.json", False),                       # a name this does not know
    ("idea2video/scene_0/shots/0/first_frame_candidates/selection.json.tmp", False),
    ("idea2video/.cache/frame.png", False),
    (".hidden.png", False),
    ("session.json", False),
    ("idea2video/run.log", False),
])
def test_what_is_copied_is_media_and_the_plan_by_name(tmp_path, name, copied):
    tree(tmp_path, [name])
    vp.publish(tmp_path)
    assert (f"{SESSION}/{name}" in under(tmp_path)) is copied


def test_with_no_working_tree_there_is_nothing_to_do_and_no_folder_is_made(tmp_path):
    assert vp.publish(tmp_path) == {"copied": [], "films": []}
    assert not (tmp_path / vp.OUT).exists()
    (tmp_path / vp.WORKING).write_text("not a folder")
    assert vp.publish(tmp_path) == {"copied": [], "films": []}


def test_a_link_is_never_followed_out_of_the_workspace(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.png").write_bytes(b"not the session's")
    cwd = tmp_path / "ws"
    root = tree(cwd, ["idea2video/final_video.mp4"])
    try:
        os.symlink(outside / "secret.png", root / "idea2video" / "linked.png")
        os.symlink(outside, root / "idea2video" / "linked_dir", target_is_directory=True)
        os.symlink(outside, cwd / vp.WORKING / "linked-session", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("links cannot be made here")
    vp.publish(cwd)
    assert under(cwd) == {f"{SESSION}/idea2video/final_video.mp4"}


def test_a_file_that_cannot_be_copied_is_skipped_and_the_rest_are_copied(tmp_path, monkeypatch):
    tree(tmp_path, ["idea2video/final_video.mp4", "idea2video/story.txt"])
    real = vp.shutil.copy2

    def copy2(src, dst, **kw):
        if str(src).endswith("story.txt"):
            raise OSError("no room")
        return real(src, dst, **kw)

    monkeypatch.setattr(vp.shutil, "copy2", copy2)
    assert vp.publish(tmp_path)["copied"] == [f"{vp.OUT}/{SESSION}/idea2video/final_video.mp4"]


def test_the_runner_is_told_to_keep_vimaxs_own_trees_off_what_a_turn_produced():
    assert set(vimax_backend.OWN_FILES) == {f"{vp.WORKING}/", ".vimax/"}
    assert not any(p.startswith(vp.OUT) for p in vimax_backend.OWN_FILES)


# ── a picture's name says what it is ───────────────────────────────────────────────────────────
JPEG = bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"jfif" * 20
PNG = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]) + b"png" * 20


def test_a_picture_is_copied_under_the_extension_of_what_it_is(tmp_path):
    """Measured 2026-12-06: the front portraits a provider returned were JPEG, in ViMax's front.png."""
    session = tmp_path / vp.WORKING / "s1" / "idea2video"
    (session / "portraits").mkdir(parents=True)
    (session / "portraits" / "front.png").write_bytes(JPEG)
    (session / "portraits" / "side.png").write_bytes(PNG)
    (session / "portraits" / "odd.png").write_bytes(b"neither of them")
    (session / "portraits" / "back.jpeg").write_bytes(JPEG)
    (session / "story.txt").write_bytes(JPEG)                 # not a picture by its name: left alone
    out = vp.publish(tmp_path)
    base = "films/s1/idea2video/"
    assert sorted(out["copied"]) == sorted([base + "portraits/front.jpg", base + "portraits/side.png",
                                            base + "portraits/odd.png", base + "portraits/back.jpeg",
                                            base + "story.txt"])
    assert (tmp_path / base / "portraits" / "front.jpg").read_bytes() == JPEG
    assert not (tmp_path / base / "portraits" / "front.png").exists()
    assert vp.publish(tmp_path)["copied"] == []               # and it is known as copied the next time
