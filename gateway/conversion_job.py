"""One conversion, inside the helper's folder and as its user (conversion_helper.py starts this, nothing else does).

`python3 -I conversion_job.py <folder>`: reads job.json there, builds the command with the gateway's own code (media_plane,
office_pdf), runs it, and leaves the result and said.json. What the converters are given is what the gateway gave them.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import media_plane  # noqa: E402
import office_pdf  # noqa: E402


def run(job: str, files: list[str], params: dict, folder: str) -> dict:
    paths = [os.path.join(folder, f) for f in files]
    if job == "measure":
        return media_plane.probe_file(paths[0])
    if job == "office_pdf":
        if not office_pdf.convert(paths[0], folder):
            raise media_plane.MediaError("")
        return {}
    if job == "frame":
        data = media_plane.grab_frame(paths[0], params.get("seconds"))
        pathlib.Path(folder, "frame.jpg").write_bytes(data)
        return {}
    if job == "film":
        def of(rows: list[dict]) -> list[dict]:
            return [{**r, **({"path": paths[r["file"]]} if "file" in r else {})} for r in rows]
        return media_plane.assemble(of(params["shots"]), of(params["audio"]), fps=params["fps"], resolution=params["resolution"],
                                    out_path=os.path.join(folder, "film.mp4"), overlays=of(params["overlays"]))
    raise ValueError("no such job")


def main(folder: str) -> int:
    os.chdir(folder)
    media_plane.IN_A_JOB = True
    with open("job.json", encoding="utf-8") as f:
        asked = json.load(f)
    try:
        said = {"info": run(asked["job"], asked["files"], asked["params"], folder)}
    except media_plane.FilmTooLarge:
        said = {"why": "too_large"}
    except media_plane.MediaError as e:
        said = {"why": "failed", "words": str(e)}
    except subprocess.TimeoutExpired:
        said = {"why": "failed", "words": "That took too long, so it was stopped. Nothing was made."}
    with open("said.json", "w", encoding="utf-8") as f:
        json.dump(said, f)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
