"""A skill fetched from a git source (#23, #861): the runner clones one ref through the environment
import's hardened path (_fetch_repo), reads one folder as {path, content | content_b64}, and returns
the commit the ref resolved to. A committed link is never followed, the folder cannot leave the
repository, and the size caps hold."""
import base64
import os
import pathlib
import subprocess
import sys

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import environments as E  # noqa: E402


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"})


def _fake_clone(build):
    """A _fetch_repo stand-in: makes a real one-commit repository at the clone's target directory
    with the tree `build` writes, so rev-parse reads a real commit."""
    seen = {}

    def fake(cmd, **kw):
        seen["cmd"], seen["env"] = cmd, kw.get("env") or {}
        repo = pathlib.Path(cmd[-1])
        repo.mkdir(parents=True)
        _git(repo, "init", "-q")
        build(repo)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "c")
    return fake, seen


def test_a_skill_folder_comes_back_as_its_files_with_the_commit(tmp_path, monkeypatch):
    outside = tmp_path / "outside.txt"
    outside.write_text("not for the skill")

    def build(repo):
        (repo / "skills" / "tone" / "refs").mkdir(parents=True)
        (repo / "skills" / "tone" / "SKILL.md").write_text("---\nname: tone\ndescription: d\n---\nBody\n")
        (repo / "skills" / "tone" / "refs" / "guide.md").write_text("guide\n")
        (repo / "skills" / "tone" / "logo.bin").write_bytes(b"\x00\xff\xfe")
        os.symlink(outside, repo / "skills" / "tone" / "leak.txt")
        (repo / "other.md").write_text("outside the folder\n")
    fake, seen = _fake_clone(build)
    monkeypatch.setattr(E, "_fetch_repo", fake)
    out = E.fetch_git_skill("https://example.com/skills.git", "main", path="skills/tone")
    paths = {f["path"]: f for f in out["files"]}
    assert set(paths) == {"SKILL.md", "refs/guide.md", "logo.bin"}
    assert paths["refs/guide.md"]["content"] == "guide\n"
    assert base64.b64decode(paths["logo.bin"]["content_b64"]) == b"\x00\xff\xfe"
    assert len(out["commit"]) == 40
    assert "--branch" in seen["cmd"] and seen["cmd"][seen["cmd"].index("--branch") + 1] == "main"
    assert "--no-checkout" in seen["cmd"] and "core.hooksPath=/dev/null" in seen["cmd"]
    assert all("not for the skill" not in (f.get("content") or "") for f in out["files"])


def test_the_folder_cannot_leave_the_repository(tmp_path, monkeypatch):
    def build(repo):
        (repo / "SKILL.md").write_text("---\nname: x\ndescription: d\n---\n")
        os.symlink(tmp_path, repo / "away")
    fake, _ = _fake_clone(build)
    monkeypatch.setattr(E, "_fetch_repo", fake)
    for path in ("../", "away"):
        with pytest.raises(HTTPException) as e:
            E.fetch_git_skill("https://example.com/r.git", path=path)
        assert e.value.status_code == 400


def test_a_folder_without_skill_md_is_refused(monkeypatch):
    fake, _ = _fake_clone(lambda repo: (repo / "README.md").write_text("no skill here\n"))
    monkeypatch.setattr(E, "_fetch_repo", fake)
    with pytest.raises(HTTPException) as e:
        E.fetch_git_skill("https://example.com/r.git")
    assert e.value.status_code == 400 and "SKILL.md" in str(e.value.detail)


def test_the_file_and_total_caps_hold(monkeypatch):
    def build(repo):
        (repo / "SKILL.md").write_text("---\nname: x\ndescription: d\n---\n")
        (repo / "a.txt").write_text("a" * 64)
        (repo / "b.txt").write_text("b" * 64)
    fake, _ = _fake_clone(build)
    monkeypatch.setattr(E, "_fetch_repo", fake)
    monkeypatch.setattr(E, "SKILL_FETCH_FILE_MAX", 32)
    with pytest.raises(HTTPException) as e:
        E.fetch_git_skill("https://example.com/r.git")
    assert e.value.status_code == 413
    monkeypatch.setattr(E, "SKILL_FETCH_FILE_MAX", 1024)
    monkeypatch.setattr(E, "SKILL_FETCH_TOTAL_MAX", 100)
    with pytest.raises(HTTPException) as e:
        E.fetch_git_skill("https://example.com/r.git")
    assert e.value.status_code == 413


@pytest.mark.parametrize("url", ["git@github.com:a/b.git", "ssh://github.com/a/b", "file:///etc", "/srv/repo"])
def test_only_http_sources_are_cloned(url, monkeypatch):
    monkeypatch.setattr(E, "_fetch_repo", lambda *a, **k: pytest.fail("cloned a refused source"))
    with pytest.raises(HTTPException) as e:
        E.fetch_git_skill(url)
    assert e.value.status_code == 400
