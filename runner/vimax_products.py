"""What a ViMax film leaves for the person: `films/<ViMax session>/` in the workspace.

ViMax writes everything it makes into `.working_dir/<session>/`, beside the files it keeps for itself
(what it rendered, which candidate it chose, where each portrait is). That tree is ViMax's own: it reads
it back to go on with a film in a later turn, and the runner keeps it off the list of what a turn
produced (vimax_backend.OWN_FILES). This module copies out of it what a person asked for or would
want to look at, after every turn, so it is in the workspace as files of theirs:

  the film, every clip and every picture it was cut from, the candidates a frame was chosen among
  and the transition videos included;
  what was written on the way there: the story, the script, the storyboard, the characters and each
  shot's description.

Left where they are: ViMax's records of its own run (render_status.json, selection.json, the
selector's output, the camera tree, the portraits' registry), and anything else it writes that this
does not know the name of.

The copies keep ViMax's own layout under the session's name, so a path ViMax names in its answer
(`.working_dir/<session>/idea2video/final_video.mp4`) is found by the same tail under `films/`. One
thing differs: a picture is given the extension of what it is (`named`), so ViMax's `front.png` that
holds a JPEG is `front.jpg` here.

A turn hands back a limited number of files, the newest first. The film is therefore made the newest
of what a turn copies: whatever else is left out of a long film's list, the film is not.

Nothing here calls ViMax or needs it installed.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import time

WORKING = ".working_dir"                # ViMax's own name for its tree (session_index.py: workspace_root / ".working_dir")
OUT = "films"
FILM = "final_video.mp4"                # ViMax's name for a film, and for a scene's cut of it
MEDIA = (".mp4", ".mov", ".webm", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".wav", ".mp3")
# What ViMax writes on the way to a film that a person can read as the film's plan. By name, so that a
# file it starts writing in a later version is not handed over before someone has looked at what it is.
WRITTEN = {"story.txt", "script.json", "storyboard.json", "characters.json", "shot_description.json"}


def wanted(rel: pathlib.PurePosixPath) -> bool:
    """Whether a file of ViMax's session tree, named from the session's folder, is one for the person."""
    if any(part.startswith(".") for part in rel.parts):
        return False
    return rel.suffix.lower() in MEDIA or rel.name in WRITTEN


_PICTURES = {".png": ".png", ".jpg": ".jpg", ".jpeg": ".jpg", ".webp": ".webp", ".gif": ".gif"}


def _kind(head: bytes) -> str:
    """The extension a picture's first bytes say it is, "" for anything else."""
    if head[:3] == bytes([0xFF, 0xD8, 0xFF]):
        return ".jpg"
    if head[:8] == bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]):
        return ".png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    return ""


def named(src: pathlib.Path, rel: pathlib.PurePosixPath) -> pathlib.PurePosixPath:
    """`rel` with the extension of what the picture is. ViMax names every picture `.png` whatever it was
    handed (a provider's JPEG, or the JPEG a large picture is kept as: vimax_media.fit_picture), and a
    person who opens or sends on the copy is told the truth by its name. Anything that is not a
    picture, or cannot be read, keeps its name."""
    was = _PICTURES.get(rel.suffix.lower())
    if not was:
        return rel
    try:
        with open(src, "rb") as f:
            kind = _kind(f.read(12))
    except OSError:
        return rel
    return rel.with_suffix(kind) if kind and kind != was else rel


def _files(root: pathlib.Path) -> list[pathlib.Path]:
    out = []
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not pathlib.Path(folder, d).is_symlink())
        for name in sorted(names):
            p = pathlib.Path(folder, name)
            if p.is_file() and not p.is_symlink():
                out.append(p)
    return out


def _mark(cwd: pathlib.Path, at: str) -> pathlib.Path:
    """Where it is written what a film's copy was made from. A film's copy is given a time of its own
    (the newest), so its source's size and time are kept here, in the harness's own folder."""
    return cwd / ".harness" / "vimax" / "films" / (at.replace("/", "__") + ".from")


def _same(cwd: pathlib.Path, src: pathlib.Path, at: str) -> bool:
    """Whether the copy at `at` is already what `src` is now."""
    try:
        ss, ds = src.stat(), (cwd / at).stat()
    except OSError:
        return False
    try:
        return _mark(cwd, at).read_text(encoding="utf-8").split() == [str(ss.st_size), str(ss.st_mtime_ns)]
    except OSError:
        return ss.st_size == ds.st_size and ss.st_mtime_ns == ds.st_mtime_ns


def _repeats(session: pathlib.Path, picked: list[pathlib.PurePosixPath]) -> set[pathlib.PurePosixPath]:
    """What says again what another file of the session says, and is left out for it:

    a scene's own cut of the film, when the film has that one scene (ViMax writes the scene's cut and
    then the film from it, and with one scene they show the same thing);
    a scene's copy of the characters, when it is the film's list byte for byte."""
    out: set[pathlib.PurePosixPath] = set()
    by_parent: dict[pathlib.PurePosixPath, list[pathlib.PurePosixPath]] = {}
    for rel in picked:
        if rel.name == FILM:
            by_parent.setdefault(rel.parent.parent, []).append(rel)
    for top, cuts in by_parent.items():
        scenes = [c for c in cuts if c.parent.name.startswith("scene_")]
        if len(scenes) == 1 and (top / FILM) in picked:
            out.add(scenes[0])
    for rel in picked:
        if rel.name == "characters.json" and rel.parent.name.startswith("scene_"):
            above = rel.parent.parent / rel.name
            if above in picked:
                try:
                    if (session / rel).read_bytes() == (session / above).read_bytes():
                        out.add(rel)
                except OSError:
                    pass
    return out


def publish(cwd, now=time.time) -> dict:
    """Copy what the sessions under `.working_dir/` have for the person into `films/`.

    -> {"copied": [workspace-relative paths written by this call], "films": [those of them that are a film]}

    A file already copied and not changed since is left alone, so a turn that rendered nothing writes
    nothing and hands nothing back a second time. A copy whose source is gone is left too: what a
    person was given is not taken away because ViMax tidied its tree. Never raises for a file it
    cannot read or write: that file is skipped."""
    cwd = pathlib.Path(cwd)
    root = cwd / WORKING
    copied: list[str] = []
    films: list[str] = []
    if not root.is_dir() or root.is_symlink():
        return {"copied": copied, "films": films}
    for session in sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink()):
        picked = [pathlib.PurePosixPath(p.relative_to(session).as_posix()) for p in _files(session)]
        picked = [rel for rel in picked if wanted(rel)]
        skip = _repeats(session, picked)
        for rel in picked:
            if rel in skip:
                continue
            src = session / rel
            at = (pathlib.PurePosixPath(OUT) / session.name / named(src, rel)).as_posix()
            dst = cwd / at
            if _same(cwd, src, at):
                continue
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_name(dst.name + ".part")
                shutil.copy2(src, tmp)                  # with its times: an unchanged file is known by them
                os.replace(tmp, dst)
            except OSError:
                continue
            copied.append(at)
            if rel.name == FILM:
                films.append(at)
    # The film newest: the list a turn hands back is cut from the newest end. What it was copied from
    # is written down first, so the copy is made again only when ViMax writes the film again.
    stamp = float(now())
    for at in films:
        try:
            st = (root / pathlib.PurePosixPath(at).relative_to(OUT)).stat()
            mark = _mark(cwd, at)
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text(f"{st.st_size} {st.st_mtime_ns}\n", encoding="utf-8")
            os.utime(cwd / at, (stamp, stamp))
        except (OSError, ValueError):
            pass
    return {"copied": copied, "films": films}
