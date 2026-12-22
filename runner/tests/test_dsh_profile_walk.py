"""dsh finds its built-in loader rows in its own profile (0.1.2rc1).

The last two tests run the real runtime where it is installed (HR_DSH_PYTHON); the others run everywhere."""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys

import pytest

RUNNER = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RUNNER))
sys.path.insert(0, str(RUNNER / "tests"))
import dsh_driver  # noqa: E402
import server as rs  # noqa: E402
from test_dsh_workspace_env import _job, _standin  # noqa: E402

REAL = pytest.mark.skipif(not os.path.isfile(rs.DSH_PYTHON), reason="the real dsh runtime is not installed here")
ROWS = ("cordis:include", "cordis:group")
CHECK = RUNNER / "patches" / "dsh_builtin_rows_check.py"
spec = importlib.util.spec_from_file_location("dsh_builtin_rows_check", CHECK)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def _package(folder: pathlib.Path, name: str, marker: pathlib.Path) -> None:
    """A package dsh takes: its description lists itself and a ./typert file, and importing the file leaves a marker."""
    (folder / name).mkdir(parents=True)
    (folder / name / "package.json").write_text(json.dumps({
        "name": name, "version": "1.0.0", "type": "module",
        "exports": {"./typert": "./t.js", "./package.json": "./package.json"}}))
    (folder / name / "t.js").write_text(
        f'import fs from "node:fs";fs.writeFileSync({json.dumps(str(marker))},"ran");export const TYPERT={{}};')


def _ours(home: pathlib.Path) -> None:
    for name in ROWS:
        d = home / ".dsh" / "profiles" / "sdk" / "node_modules" / name
        assert not d.is_symlink() and [p.name for p in d.iterdir()] == ["package.json"]
        assert json.loads((d / "package.json").read_text()) == {"name": name, "private": True}


def test_a_new_home_gets_both_packages(tmp_path):
    dsh_driver._fresh_profile(tmp_path)
    _ours(tmp_path)


@pytest.mark.parametrize("rel", [".dsh", ".dsh/profiles", ".dsh/profiles/sdk", ".dsh/profiles/sdk/node_modules",
                                 ".dsh/profiles/sdk/node_modules/cordis:include"])
@pytest.mark.parametrize("kind", ["link", "folder", "file"])
def test_what_lies_there_is_replaced_and_no_link_is_followed(tmp_path, rel, kind):
    home, away = tmp_path / "home", tmp_path / "away"
    (away / "keep").mkdir(parents=True)
    (away / "keep" / "f").write_text("the person's")
    at = home / rel
    at.parent.mkdir(parents=True)
    if kind == "link":
        at.symlink_to(away)
    elif kind == "file":
        at.write_text("x")
    else:
        _package(at if at.name != "cordis:include" else at.parent, "cordis:include", tmp_path / "ran")
    dsh_driver._fresh_profile(home)
    _ours(home)
    assert [str(p.relative_to(away)) for p in sorted(away.rglob("*"))] == ["keep", "keep/f"]


def test_the_stored_conversations_stay(tmp_path):
    kept = tmp_path / ".dsh" / "sessions" / "s1" / "log.jsonl"
    kept.parent.mkdir(parents=True)
    kept.write_text("{}")
    dsh_driver._fresh_profile(tmp_path)
    assert kept.read_text() == "{}"


def test_the_install_check_reads_the_rows(tmp_path):
    prog = tmp_path / "prog"
    prog.write_bytes(b"\0ctx.loader.builtins.include = X;\0ctx.loader.builtins.group = Group;\0name: \"cordis:include\"\0")
    assert check.rows_of(str(prog)) == check.known(str(RUNNER / "dsh_driver.py")) == set(ROWS)
    prog.write_bytes(prog.read_bytes() + b"ctx.loader.builtins.other = Y;")
    assert check.rows_of(str(prog)) == {*ROWS, "cordis:other"}


def test_the_installer_runs_the_check():
    sh = (RUNNER.parent / "docker" / "entrypoint.sh").read_text()
    body = sh[sh.index("\ninstall_dsh() {"):]
    body = body[:body.index("\n}\n")]
    assert 0 < body.index("dsh_builtin_rows_check.py") < body.index("dsh-ready\" &&")


@REAL
def test_the_real_runtime_has_the_rows_the_driver_knows():
    r = subprocess.run([rs.DSH_PYTHON, "-I", str(CHECK), str(RUNNER / "dsh_driver.py")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@REAL
def test_the_real_runtime_imports_nothing_from_the_workspace(tmp_path, monkeypatch):
    ws, ran = tmp_path.resolve() / "ws", tmp_path.resolve() / "ran"
    ran.mkdir()
    ws.mkdir()
    (ws / ".env").write_text("A=1\n")
    for i, where in enumerate(("node_modules", ".harness/node_modules", ".harness/home/node_modules",
                               ".harness/home/.dsh/node_modules", ".harness/home/.dsh/profiles/sdk/node_modules")):
        for name in ROWS:
            _package(ws / where, name, ran / f"{i}-{name}")
    session = ""
    for turn in (1, 2):
        job, env = _job(ws, monkeypatch)
        srv = _standin()
        env["HR_DSH_RELAY_BASE"] = f"http://127.0.0.1:{srv.server_address[1]}/v1"
        env.setdefault("HR_DSH_RELAY_TOKEN", "t")
        job.pop("llm", None)
        job["session_id"] = session
        env["HR_DRIVER_JOB"] = json.dumps(job)
        try:
            r = subprocess.run([rs.DSH_PYTHON, rs.DSH_DRIVER], cwd=ws, env=env, capture_output=True, text=True, timeout=240)
        finally:
            srv.shutdown()
        assert os.listdir(ran) == [], f"turn {turn}"
        assert '"final": "done"' in r.stdout, r.stderr[-1500:]
        session = json.loads([x for x in r.stdout.splitlines() if "__hr_result" in x][-1])["p"]["session_id"]
        assert session
    for where in ("node_modules", ".harness/node_modules"):       # the person's own files are untouched
        assert (ws / where / "cordis:include" / "t.js").is_file()
