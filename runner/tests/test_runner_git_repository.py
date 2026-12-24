"""The runner's git reads a repository only where it expects one: in the workspace's .git.

A workspace can hold files named as a repository's own (HEAD, config, objects/, refs/). They are the task's files: git
does not take their folder for the repository, and a checkpoint holds every one of them."""
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402

SID = "s1"
RULE = ("-c", "safe.bareRepository=explicit")
FILES = {"note.txt": "the person's own words\n", "HEAD": "ref: refs/heads/main\n",
         "config": "[core]\n\trepositoryformatversion = 0\n\tbare = true\n", "objects/a.txt": "a\n", "refs/b.txt": "b\n"}


@pytest.fixture
def box(tmp_path, monkeypatch):
    for d in ("home", "root", "spool", "markers"):
        (tmp_path / d).mkdir()
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(k)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for k, v in (("WORKSPACE_ROOT", str(tmp_path / "root")), ("_WS_MARKER_DIR", str(tmp_path / "markers")),
                 ("SPOOL_DIR", str(tmp_path / "spool")), ("_SANDBOX_PER_SESSION", False), ("_SESSION_UIDS", False),
                 ("_INTERNAL_KEY", "")):
        monkeypatch.setattr(server, k, v)
    run = subprocess.run

    def any_tar(args, **kw):
        if args[:1] == ["tar"] and not sys.platform.startswith("linux"):       # GNU tar's own options
            args = ["tar", "-z", *(a for a in args[1:] if a not in ("--ignore-failed-read", "-I", "gzip -1"))]
        return run(args, **kw)
    monkeypatch.setattr(server.subprocess, "run", any_tar)
    client = TestClient(server.app)
    assert client.post(f"/hydrate?identifier={SID}", content=b"").status_code == 200
    ws = pathlib.Path(server._ws(SID))
    for name, text in FILES.items():
        (ws / name).parent.mkdir(exist_ok=True)
        (ws / name).write_text(text)
    return client, ws


def _saved(client) -> dict[str, str]:
    r = client.get(f"/checkpoint?identifier={SID}")
    assert r.status_code == 200, r.text
    with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as tf:
        return {n: tf.extractfile(f"./{n}").read().decode() for n in FILES}


def test_files_named_as_a_repositorys_own_are_not_one(box, monkeypatch):
    client, ws = box
    shutil.rmtree(ws / ".git")
    (ws / ".git").mkdir()                               # a .git that holds no repository
    r = server._git(str(ws), "rev-parse", "--git-dir")
    assert r.returncode != 0 and "safe.bareRepository" in r.stderr, (r.stdout, r.stderr)
    assert _saved(client) == FILES
    assert client.get(f"/produced?identifier={SID}").status_code == 200
    safe = server._GIT_SAFE
    i = safe.index(RULE[1])
    monkeypatch.setattr(server, "_GIT_SAFE", safe[:i - 1] + safe[i + 1:])
    assert server._git(str(ws), "rev-parse", "--git-dir").stdout.strip() == "."       # without the rule they are


def test_beside_an_ordinary_repository_they_are_committed_and_saved(box):
    client, ws = box
    assert _saved(client) == FILES
    assert server._git(str(ws), "log", "-1", "--format=%s").stdout.startswith("checkpoint ")
    assert set(FILES) <= set(server._git(str(ws), "ls-tree", "-r", "--name-only", "HEAD").stdout.split())
