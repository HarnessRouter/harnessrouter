"""A task's steps always run with that task's own rights.

With the write-wall on, a folder without a session's uid starts nothing (_in_session). The steps outside a turn
(/checkpoint, /produced, /produced/ack) first give an existing folder its uid, as a turn's start does, and make no folder.
Without the wall everything is as it was. The first half plays ownership with one table and runs as any user; the second
half uses real users and needs Linux and the runner's own rights there."""
import ast
import asyncio
import collections
import contextlib
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402

IDENT = "s1"
SENTENCE = "This task's folder isn't there or isn't ready, so nothing was started in it."
ROUTES = [("get", "/checkpoint"), ("get", "/produced"), ("post", "/produced/ack")]
GONE = {"/checkpoint": (404, {"detail": "This task has no folder here."}), "/produced": (200, {"files": [], "count": 0}),
        "/produced/ack": (200, {"ok": True, "collected": ""})}
REAL = sys.platform.startswith("linux") and os.geteuid() == 0
if os.environ.get("HR_REQUIRE_ROOT_TESTS") == "1" and not REAL:
    raise RuntimeError("the second half needs Linux and the runner's own rights")
real_users = pytest.mark.skipif(not REAL, reason="needs real users")


def _places(monkeypatch, root, tmp):
    for k in ("markers", "spool"):
        (tmp / k).mkdir()
    for k, v in (("WORKSPACE_ROOT", str(root)), ("_WS_MARKER_DIR", str(tmp / "markers")), ("SPOOL_DIR", str(tmp / "spool")),
                 ("_SANDBOX_PER_SESSION", False), ("_SESSION_UIDS", True), ("_INTERNAL_KEY", "")):
        monkeypatch.setattr(server, k, v)
    monkeypatch.setattr(server, "_WS_CHANGE_LOCKS", {})


@pytest.fixture
def box(tmp_path, monkeypatch):
    """`owner` says which folders have a session's uid; isolating one adds it."""
    root = tmp_path / "root"
    root.mkdir()
    _places(monkeypatch, root, tmp_path)
    owner: dict[str, int] = {}
    isolated: list[tuple[str, bool]] = []       # the folder, and whether its lock was held
    started: list[tuple[list[str], int | None]] = []

    def isolate(ws):
        os.stat(ws)
        isolated.append((ws, server._ws_change_lock(IDENT).locked()))
        owner[ws] = 20001
    monkeypatch.setattr(server, "_session_uid",
                        lambda ws: owner.get(str(ws)) if server._SESSION_UIDS and os.path.isdir(ws) else None)
    monkeypatch.setattr(server, "_isolate_session", isolate)
    monkeypatch.setattr(server, "_fs_as", lambda uid: contextlib.nullcontext())
    real = server._in_session

    def in_session(argv, ws, env=None):
        got = real(argv, ws, env)
        uid = next((int(a.split("=")[1]) for a in got if a.startswith("--reuid=")), None)
        started.append((list(argv), uid))
        if argv[0] == "tar" and not sys.platform.startswith("linux"):   # GNU tar's own options
            argv = ["tar", "-z", *(a for a in argv[1:] if a not in ("--ignore-failed-read", "-I", "gzip -1"))]
        return ["env", f"PLAYED_UID={uid}", *argv]
    monkeypatch.setattr(server, "_in_session", in_session)
    monkeypatch.setattr(server, "_SETPRIV", sys.executable)

    class Box:
        client = TestClient(server.app, raise_server_exceptions=False)
        ws = root / IDENT
    Box.owner, Box.isolated, Box.started = owner, isolated, started
    return Box


def _call(box, how, path):
    return getattr(box.client, how)(path, params={"identifier": IDENT})


def _turn(ws, mark, launch_cwd=None):
    """One turn's program, which would write whose it is into `mark`."""
    server._turns["t-nouser"] = rec = {"events": [], "status": "running", "done": False}
    script = f"import os; open({str(mark)!r}, 'w').write(os.environ.get('PLAYED_UID') or str(os.getuid()))"
    try:
        server._run_turn_proc("t-nouser", [sys.executable, "-c", script], dict(os.environ), str(ws),
                              lambda ev, state: [], "m", launch_cwd=launch_cwd)
    finally:
        server._turns.pop("t-nouser", None)
    return rec


def _refused(rec):
    return (rec["status"], rec["error"], rec["done"]) == ("failed", SENTENCE, True)


# ── a program's start ───────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("folder", ["gone", "without a uid"])
@pytest.mark.parametrize("start", ["the workspace", "the runner's own folder", "a folder of the workspace"])
def test_a_folder_without_a_session_uid_starts_no_agent(box, tmp_path, folder, start):
    if folder != "gone":
        box.ws.mkdir()
    (tmp_path / "start").mkdir()
    launch = {"the workspace": None, "the runner's own folder": str(tmp_path / "start"),
              "a folder of the workspace": str(box.ws / ".harness" / "opensquilla")}[start]
    rec = _turn(box.ws, tmp_path / "ran", launch)
    assert _refused(rec) and box.started == [] and not (tmp_path / "ran").exists()
    assert not (box.ws / ".harness").exists() and box.ws.exists() is (folder != "gone")


def test_a_folder_with_its_uid_starts_the_agent_as_that_user(box, tmp_path):
    box.ws.mkdir()
    box.owner[str(box.ws)] = 20001
    (tmp_path / "start").mkdir()
    _turn(box.ws, tmp_path / "ran", str(tmp_path / "start"))
    assert (tmp_path / "ran").read_text() == "20001"


def test_without_the_wall_a_turn_starts_as_before(box, tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    box.ws.mkdir()
    _turn(box.ws, tmp_path / "ran")
    assert (tmp_path / "ran").read_text() == "None"


@pytest.mark.parametrize("run", ["codex", "hermes"])
def test_the_other_two_starts_say_the_same(box, monkeypatch, run):
    monkeypatch.setattr(server.subprocess, "Popen", lambda *a, **k: pytest.fail("started"))
    server._turns["t-nouser"] = rec = {"events": [], "status": "running", "done": False}
    try:
        if run == "codex":
            server._run_codex_appserver_bg("t-nouser", str(box.ws), dict(os.environ), "m", "hi", None, None, None)
        else:
            server._run_hermes_proc("t-nouser", str(box.ws), {**os.environ, "HERMES_HOME": str(box.ws)}, "m", "p",
                                    "prompt", None, None)
    finally:
        server._turns.pop("t-nouser", None)
    assert _refused(rec)


def test_mimos_tool_list_is_empty_when_the_folder_has_no_uid(box):
    assert server._mimo_mcp_tool_ids({"s": {"command": "x"}}, str(box.ws), dict(os.environ)) == []
    assert box.started == []


def test_a_remote_backends_purge_gives_the_folder_its_uid_first(box, monkeypatch):
    state = box.ws / server.QODER_STATE_REL
    state.parent.mkdir(parents=True)
    state.write_text("{}")
    monkeypatch.setattr(server, "_driver_cmd", lambda *a: [sys.executable, "-c", ""])
    out = server._remote_purge(str(box.ws), server.Auth(api_key="k"))
    assert out["purged"] is True and [u for _, u in box.started] == [20001]


# ── the steps outside a turn ────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("how,path", ROUTES)
def test_a_folder_without_a_uid_gets_it_first_and_the_step_works(box, how, path):
    box.ws.mkdir()
    (box.ws / "report.md").write_text("work\n")
    r = _call(box, how, path)
    assert r.status_code == 200, r.text
    assert box.isolated == [(str(box.ws), True)]
    assert box.started and {u for _, u in box.started} == {20001}
    if path == "/checkpoint":
        with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as tf:
            assert "./report.md" in tf.getnames()
    if path == "/produced":
        assert [f["path"] for f in r.json()["files"]] == ["report.md"]


@pytest.mark.parametrize("how,path", ROUTES)
def test_a_folder_that_has_its_uid_is_not_walked_again(box, how, path):
    box.ws.mkdir()
    box.owner[str(box.ws)] = 20001
    assert _call(box, how, path).status_code == 200
    assert box.isolated == []


@pytest.mark.parametrize("how,path", ROUTES)
@pytest.mark.parametrize("error", [PermissionError(1, "no"), HTTPException(503, "no free session uid"), None])
def test_without_a_uid_after_all_nothing_is_done_in_the_folder(box, monkeypatch, how, path, error):
    box.ws.mkdir()

    def isolate(ws):
        if error:
            raise error
    monkeypatch.setattr(server, "_isolate_session", isolate)
    assert _call(box, how, path).status_code >= 500
    assert box.started == [] and list(box.ws.iterdir()) == []


@pytest.mark.parametrize("how,path", ROUTES)
def test_two_steps_at_once_give_the_uid_once(box, how, path):
    box.ws.mkdir()
    got = asyncio.run(_ask((how.upper(), path, IDENT), ("GET", "/produced", IDENT)))
    assert got[1].status_code == 200 and len(box.isolated) == 1


@pytest.mark.parametrize("how,path", ROUTES)
def test_a_folder_that_is_gone_is_not_made(box, how, path):
    """/checkpoint answers no archive: the gateway keeps its last good one on any answer that isn't a success."""
    r = _call(box, how, path)
    assert r.status_code == GONE[path][0], r.text
    assert r.json() == GONE[path][1]
    assert box.isolated == box.started == [] and not os.path.lexists(box.ws)


@pytest.mark.parametrize("how,path", ROUTES)
def test_no_step_outside_a_turn_makes_the_folder(box, monkeypatch, how, path):
    box.ws.mkdir()
    monkeypatch.setattr(server, "_folder_gone", lambda ws: shutil.rmtree(ws) or False)
    assert _call(box, how, path).status_code == 500
    assert box.started == [] and not os.path.lexists(box.ws)


@pytest.mark.parametrize("how,path", ROUTES)
def test_without_the_wall_the_routes_are_as_before(box, monkeypatch, how, path):
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    assert _call(box, how, path).status_code == 200      # a folder that isn't there yet is made
    assert box.isolated == [] and box.ws.is_dir() and {u for _, u in box.started} == {None}


def test_a_file_with_a_second_name_elsewhere_is_not_given_away(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "own.txt").write_text("own")
    (tmp_path / "elsewhere.txt").write_text("other")
    os.link(tmp_path / "elsewhere.txt", ws / "linked.txt")
    given = []
    monkeypatch.setattr(server.os, "chown", lambda name, *a, **k: given.append(name))
    server._own_tree(str(ws), 20001, server._tree_owners(str(ws)))
    assert given == ["own.txt"]


# ── file work by uid ────────────────────────────────────────────────────────────────────────────────────────────────

FS_AS = {
    "_agent_subdir": 1, "_ask_record_discard": 1, "_ask_record_question": 1, "_ask_records_clear": 1, "_cache_fill.run": 1,
    "_exec_env": 2, "_exec_run": 1, "_git_ensure": 1, "_git_shed_cli_home_history": 1, "_held_as": 1,
    "_holds_our_doc": 1, "_hydrate_branch": 2, "_jcode_anthropic_listed": 1, "_kimi_mcp_unavailable": 1,
    "_omp_outranked": 1, "_opensquilla_transcript": 1, "_outranking_doc": 1, "_project_skills": 1, "_prompt_discard": 1,
    "_prompt_folder_drop": 1, "_prompt_handover": 3, "_prompt_watch.run": 1, "_rebuild_home": 1,
    "_rebuild_state_dirs": 1, "_rebuild_vibe_home": 1, "_remote_purge": 1, "_remove_turn_tmux_dir": 1,
    "_resume_lost": 1, "_run_codex_appserver_bg": 2, "_run_hermes_proc": 5, "_run_hermes_proc._sweep": 1,
    "_run_turn_proc": 2, "_sanitize_workspace_git": 1, "_start_turn": 4, "_vibe_export": 1,
    "_workspace_agents_section": 1, "_write_agent_doc": 1, "get_file": 1,
}


def test_who_works_on_files_by_uid():
    """Each of these works in a folder that has its uid by then. For a new one, give the folder its uid first
    (_isolate_session, _own_folder) or refuse without one (_held_as), then add it here."""
    tree = ast.parse((pathlib.Path(server.__file__)).read_text())
    found = collections.Counter()

    def walk(node, name):
        for child in ast.iter_child_nodes(node):
            inner = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id == "_fs_as":
                found[name] += 1
            walk(child, f"{name}.{child.name}".lstrip(".") if inner else name)
    walk(tree, "")
    assert dict(found) == FS_AS


# ── with real users ─────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def real(monkeypatch):
    top = pathlib.Path(tempfile.mkdtemp(prefix="hrnouser-", dir="/tmp"))
    os.chmod(top, 0o755)
    root = top / "root"
    root.mkdir(mode=0o751)
    _places(monkeypatch, root, top)
    (top / "marks").mkdir()
    os.chmod(top / "marks", 0o777)
    yield top
    shutil.rmtree(top, ignore_errors=True)


def _owners(ws):
    return {p.lstat().st_uid for p in (ws, *ws.rglob("*"))}


def _contents(root):
    return {str(p.relative_to(root)): (p.stat().st_mode & 0o777, p.read_bytes()) for p in root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(root).parts and p.name != ".gitignore"}


def _old_folder(ws, text):
    """A folder as one made before the wall or restored by hand: more than one owner, private files, a repository."""
    (ws / "sub" / "deep").mkdir(parents=True)
    for name, uid, mode in (("report.md", 0, 0o644), ("private.txt", 0, 0o600), ("sub/theirs.txt", 1000, 0o600),
                            ("sub/deep/run.sh", 20555, 0o700)):
        (ws / name).write_text(f"{text} {name}\n")
        os.chmod(ws / name, mode)
        os.chown(ws / name, uid, uid)
    os.chown(ws / "sub", 1000, 1000)
    os.chmod(ws / "sub", 0o700)
    git = ["git", "-C", str(ws), "-c", "user.name=p", "-c", "user.email=p@example.com", "-c", "safe.directory=*"]
    subprocess.run(["git", "init", "-q", str(ws)], check=True)
    subprocess.run([*git, "add", "report.md"], check=True)
    subprocess.run([*git, "commit", "-qm", "the person's"], check=True)
    os.chmod(ws, 0o755)


async def _ask(*calls):
    """The calls at once, on one event loop. An error the runner doesn't catch is a 500, as a client sees it."""
    transport = httpx.ASGITransport(app=server.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://runner") as c:
        return await asyncio.gather(*(c.request(how, path, params={"identifier": sid}) for how, path, sid in calls))


def _unpacked(top, r, name):
    assert r.status_code == 200, r.text
    dest = top / f"out-{name}"
    dest.mkdir()
    with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as tf:
        tf.extractall(dest, filter="fully_trusted")
    return dest


@real_users
@pytest.mark.parametrize("then", ["gone", "made again"])
@pytest.mark.parametrize("start", ["the workspace", "the runner's own folder", "a folder of the workspace"])
def test_real_without_its_folder_a_task_starts_nothing(real, then, start):
    ws = real / "root" / IDENT
    ws.mkdir()
    server._isolate_session(str(ws))
    (real / "start").mkdir()
    launch = {"the workspace": None, "the runner's own folder": str(real / "start"),
              "a folder of the workspace": str(ws / ".harness" / "opensquilla")}[start]
    mark = real / "marks" / "ran"
    _turn(ws, mark, launch)
    assert mark.read_text() == str(ws.stat().st_uid) != "0"      # with its folder it does start
    mark.unlink()
    shutil.rmtree(ws)
    if then == "made again":
        ws.mkdir()
    assert _refused(_turn(ws, mark, launch))
    assert not mark.exists() and ws.exists() is (then != "gone")


@real_users
def test_real_an_old_folders_checkpoint_is_complete_and_its_files_are_the_sessions(real):
    ws = real / "root" / IDENT
    _old_folder(ws, "old")
    before = _contents(ws)
    r, = asyncio.run(_ask(("GET", "/checkpoint", IDENT)))
    out = _unpacked(real, r, "one")
    assert len(before) == 4 and _contents(out) == _contents(ws) == before
    uid = server._session_uid(str(ws))
    assert uid is not None and _owners(ws) == {uid}
    log = server._git(str(ws), "log", "--format=%s").stdout.splitlines()
    assert log[-1] == "the person's" and log[0].startswith("checkpoint ")
    produced, ack = asyncio.run(_ask(("GET", "/produced", IDENT))), asyncio.run(_ask(("POST", "/produced/ack", IDENT)))
    assert produced[0].status_code == ack[0].status_code == 200 and _owners(ws) == {uid}


@real_users
def test_real_a_file_with_a_second_name_elsewhere_keeps_its_owner(real, capsys):
    """Such a file is not the folder's alone. One the session can't read is left out of the checkpoint and named."""
    ws = real / "root" / IDENT
    _old_folder(ws, "old")
    for name, mode in (("closed.txt", 0o600), ("open.txt", 0o644)):
        (real / name).write_text(f"{name}\n")
        os.chmod(real / name, mode)
        os.chown(real / name, 1000, 1000)
        os.link(real / name, ws / name)
    before = _contents(ws)
    r, = asyncio.run(_ask(("GET", "/checkpoint", IDENT)))
    del before["closed.txt"]
    assert _contents(_unpacked(real, r, "linked")) == before and "open.txt" in before
    said = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[checkpoint] WARNING")]
    assert len(said) == 1 and "1 path(s)" in said[0] and said[0].endswith(": ./closed.txt"), said
    uid = server._session_uid(str(ws))
    for name in ("closed.txt", "open.txt"):
        assert (real / name).stat().st_uid == (ws / name).stat().st_uid == 1000
        (ws / name).unlink()
    assert _owners(ws) == {uid}


@real_users
def test_real_two_sessions_at_once_get_a_uid_each(real):
    for sid in ("a", "b"):
        _old_folder(real / "root" / sid, sid)
    got = asyncio.run(_ask(("GET", "/checkpoint", "a"), ("GET", "/checkpoint", "b"),
                           ("GET", "/produced", "a"), ("GET", "/produced", "b")))
    assert [r.status_code for r in got[:2]] == [200, 200]
    uids = [server._session_uid(str(real / "root" / sid)) for sid in ("a", "b")]
    assert None not in uids and uids[0] != uids[1]
    for sid, uid, r in zip(("a", "b"), uids, got):
        ws = real / "root" / sid
        assert _owners(ws) == {uid} and ws.stat().st_mode & 0o777 == 0o700
        assert _contents(_unpacked(real, r, sid)) == _contents(ws)
        assert {t.split()[0] for t in ((ws / n).read_text() for n in ("report.md", "private.txt"))} == {sid}


@real_users
@pytest.mark.parametrize("how,path", ROUTES)
def test_real_a_folder_that_is_gone_is_not_made(real, how, path):
    r, = asyncio.run(_ask((how.upper(), path, IDENT)))
    assert r.status_code == GONE[path][0], r.text
    assert r.json() == GONE[path][1] and list((real / "root").iterdir()) == []
