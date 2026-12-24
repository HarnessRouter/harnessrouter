"""A nanobot turn works where the person's files and their repository are; a session whose files are already inside
nanobot's own folder goes on there."""
import json
import pathlib
import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402


def git(d, *a):
    r = subprocess.run(["git", "-C", str(d), "-c", "user.name=P", "-c", "user.email=p@example.com", *a],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "src").mkdir()
    (tmp_path / "app.py").write_text("one\n")
    (tmp_path / "src/x.py").write_text("x\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "theirs")
    rs._git_ensure(str(tmp_path))
    return tmp_path


def start(ws):
    """A turn is built; the folder its agent works in."""
    env = {}
    rs._build_nanobot("openai-api", rs.Auth(api_key="k", base_url="https://api.example/v1"), "m", "hi", str(ws), env)
    return pathlib.Path(json.loads(env["HR_DRIVER_JOB"])["project"])


def nest(ws):
    (ws / "workspace").mkdir(exist_ok=True)
    rs._agent_subdir_set(str(ws), "workspace")


@pytest.mark.parametrize("nests", [False, True])
def test_the_agents_commit_has_its_own_change_and_nothing_else(ws, nests):
    if nests:
        nest(ws)
    at = start(ws)
    assert (ws / "app.py").exists() and git(ws, "status", "--porcelain", "--untracked-files=no") == ""
    (ws / "app.py").write_text("two\n")
    git(at, "commit", "-qam", "the agent's")
    assert git(ws, "show", "--name-status", "--format=", "HEAD") == "M\tapp.py"


def test_the_agent_works_at_the_root_and_the_files_are_found_there(ws):
    (ws / "put.csv").write_text("1\n")
    for _turn in range(2):
        assert start(ws) == ws and rs._visible_root(str(ws)) == str(ws)
        assert (ws / "put.csv").exists() and not (ws / "workspace/put.csv").exists()
        assert not (ws / "workspace").exists()                 # nanobot's own folder is under .harness
    assert rs._agent_doc_path(str(ws), "nanobot") == ws / "AGENTS.md"


def test_a_session_with_its_files_in_nanobots_folder_goes_on_there(ws):
    nest(ws)
    (ws / "workspace/report.md").write_text("r")
    (ws / "new.csv").write_text("1\n")
    (ws / "src/new.py").write_text("n\n")
    assert start(ws) == ws / "workspace" and rs._visible_root(str(ws)) == str(ws / "workspace")
    assert (ws / "workspace/report.md").exists() and (ws / "workspace/new.csv").exists() and not (ws / "new.csv").exists()
    assert (ws / "src/new.py").exists()                        # a folder the repository has stays whole
    assert rs._agent_doc_path(str(ws), "nanobot") == ws / "workspace/AGENTS.md"
    rs._write_skills(str(ws), [{"name": "given", "content": "# given"}], "nanobot")
    assert (ws / "workspace/skills/given/SKILL.md").exists() and not (ws / ".harness/nanobot/home").exists()


def test_a_name_git_reads_as_a_pattern_is_that_name(ws):
    nest(ws)
    (ws / "*.py").write_text("theirs, new\n")
    (ws / ":(top)").write_text("theirs, new\n")
    start(ws)
    assert (ws / "workspace/*.py").exists() and (ws / "workspace/:(top)").exists() and (ws / "app.py").exists()


def test_when_git_cannot_say_nothing_is_moved(ws):
    nest(ws)
    (ws / "new.csv").write_text("1\n")
    (ws / ".git/index").write_text("not an index")
    start(ws)
    assert (ws / "new.csv").exists() and (ws / "app.py").exists()


# ── whole turns, over /turn, with a stand-in for each base's program ──

SID = "hsess" + "e" * 32
THEIRS = {"app.py": "one\n", "workspace/notes.txt": "theirs\n", "workspace/AGENTS.md": "their rules\n",
          "workspace/.nanobot/workspace-id": "0" * 32 + "\n", "workspace/memory/MEMORY.md": "their notes\n",
          "workspace/skills/given/SKILL.md": "their skill, with the same name\n", "workspace/skills/own/SKILL.md": "own\n"}


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A session whose project has a folder `workspace/` of its own, with everything nanobot would keep in one."""
    root, bindir = tmp_path / "workspace", tmp_path / "bin"
    ws = root / SID
    ws.mkdir(parents=True)
    bindir.mkdir()
    for k, v in {"WORKSPACE_ROOT": str(root), "_SANDBOX_PER_SESSION": False, "_SESSION_UIDS": False, "_INTERNAL_KEY": "",
                 "_WS_MARKER_DIR": str(tmp_path / "hr-ws"), "SPOOL_DIR": str(tmp_path), "_turns": {}, "_turn_by_key": {},
                 "NANOBOT_PYTHON": str(bindir / "nanobot-python")}.items():
        monkeypatch.setattr(rs, k, v)
    monkeypatch.setenv("PATH", f"{bindir}:{rs.os.environ['PATH']}")
    for name in ("goose", "nanobot-python"):                   # the agent: a line in one file, committed
        (bindir / name).write_text(f"""#!/bin/sh
cd {ws} || exit 1
rm -rf {bindir}/saw; cp -R .harness {bindir}/saw
grep -rl sk-made-up-key . > {bindir}/key-in
echo {name} >> app.py
[ -e new.txt ] || echo new > new.txt
git -c user.name=A -c user.email=a@example.com commit -qam "by {name}"
echo '{{"type": "result", "subtype": "success", "is_error": false, "result": "ok"}}'
""")
        (bindir / name).chmod(0o755)
    git(ws, "init", "-q", "-b", "main")
    for rel, text in THEIRS.items():
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(text)
    rs._write_gitignore(ws / ".gitignore")
    git(ws, "add", "-f", "-A")
    git(ws, "commit", "-qm", "theirs")
    (ws / "workspace/skills/draft").mkdir()
    (ws / "workspace/skills/draft/SKILL.md").write_text("not in git yet\n")
    return ws


def run(base):
    with TestClient(rs.app) as c:
        r = c.post(f"/turn?identifier={SID}", json={
            "backend": base, "provider": "openai-api", "prompt": "go", "model": "m", "system_prompt": "be brief",
            "auth": {"base_url": "http://127.0.0.1:9/v1", "api_key": "sk-made-up-key"},
            "skills": [{"name": "given", "content": "# ours"}]})
        assert r.status_code == 200, r.text
        rec, until = rs._turns[r.json()["turn_id"]], time.time() + 30
        while not rec.get("done") and time.time() < until:
            time.sleep(0.05)
        assert rec["status"] == "done", rec.get("error")
        return {p["path"] if isinstance(p, dict) else p for p in rs._produced_list(str(rs._ws(SID)))}


@pytest.mark.parametrize("bases", [["nanobot", "nanobot"], ["goose", "nanobot", "goose"]])
def test_a_projects_own_folder_of_that_name_stays_as_it_is(project, bases):
    ws = project
    for base in bases:
        seen = run(base)
        name = "nanobot-python" if base == "nanobot" else base
        assert git(ws, "log", "-1", "--format=%s") == f"by {name}"
        assert git(ws, "show", "--name-status", "--format=", "HEAD") == "M\tapp.py"       # the agent's change, alone
        # nothing the repository has is changed, and nothing new is there but the agent's file, the draft and the runner's
        left = [x for x in git(ws, "status", "--porcelain", "-uall").splitlines()
                if not x.startswith("?? .harness/") and x != "?? AGENTS.md"]
        assert sorted(left) == ["?? new.txt", "?? workspace/skills/draft/SKILL.md"]
        for rel, text in THEIRS.items():
            assert rel == "app.py" or (ws / rel).read_text() == text, rel
        assert {p.name for p in (ws / "workspace/skills").iterdir()} == {"given", "own", "draft"}
        assert not [p for p in seen if ".harness" in p]
        if base == "nanobot":
            assert (ws.parents[1] / "bin/saw/nanobot/home/skills/given/SKILL.md").read_text() == "# ours"
    # git was told to look away from nothing of the project's
    exclude = ws / ".git/info/exclude"
    assert "workspace/" not in (exclude.read_text() if exclude.exists() else "")


def test_what_nanobot_noted_and_its_id_are_there_the_next_turn(project):
    ws = project
    run("nanobot")
    home = ws / ".harness/nanobot/home"
    for rel in ("memory/MEMORY.md", ".nanobot/workspace-id", "plugins/p.py"):
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text("kept")
    run("goose")
    run("nanobot")
    assert (home / "memory/MEMORY.md").read_text() == (home / ".nanobot/workspace-id").read_text() == "kept"
    assert not (home / "plugins").exists()


def test_its_configuration_names_the_key_and_does_not_hold_it(project):
    run("nanobot")
    bindir = project.parents[1] / "bin"                        # what was there while it ran
    cfg = json.loads((bindir / "saw/nanobot/config.json").read_text())
    assert cfg["providers"]["custom"]["apiKey"] == "${HR_NANOBOT_RELAY_KEY}"
    assert (bindir / "key-in").read_text() == ""
