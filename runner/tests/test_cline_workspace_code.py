"""cline starts with the harness's configuration: the folder it is started in, and the one change made at install
(patches/cline_workspace_code.py)."""
import json
import os
import pathlib
import subprocess
import sys
import time

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402

RUNNER = pathlib.Path(server.__file__).resolve().parent
PATCH = RUNNER / "patches" / "cline_workspace_code.py"
HOOKS = b'function hC(C){let S=[Z("Hooks"),E(N(),R)];if(C)S.push(E(C,x,R),E(C,H,R));return W(S)}'
PLUGINS = b'function eC(C){return W([C?E(C,".cline",c):"",E(N(),c),Z("Plugins")])}'
PROGRAM = b"\x7fELF\0\0// @bun\nvar a=1;" + HOOKS + b"function nC(C){return 1}" + PLUGINS + b"\0\0tail"


def _patch(tmp_path, data):
    p = tmp_path / "cline"
    p.write_bytes(data)
    r = subprocess.run([sys.executable, "-I", str(PATCH), str(p)], capture_output=True, text=True)
    return r.returncode, p.read_bytes()


def test_the_change_takes_only_the_workspaces_folders_out(tmp_path):
    rc, got = _patch(tmp_path, PROGRAM)
    assert rc == 0 and len(got) == len(PROGRAM)
    assert got == PROGRAM.replace(b"if(C)S.push(", b"if(0)S.push(").replace(b'[C?E(C,".cline"', b'[0?E(C,".cline"')
    assert _patch(tmp_path, got)[0] == 3                        # a program that has it is not one to change


@pytest.mark.parametrize("change", [
    lambda b: b + HOOKS, lambda b: b + PLUGINS, lambda b: b.replace(HOOKS, b""), lambda b: b.replace(PLUGINS, b""),
    lambda b: b.replace(b"E(C,H,R));return", b"E(C,H,R),E(C,q,R));return"),
    lambda b: b.replace(b"// @bun\n", b"// @bun @bytecode @bun-cjs\n")],
    ids=["hooks-twice", "plugins-twice", "no-hooks", "no-plugins", "a-third-folder", "precompiled"])
def test_any_other_program_is_refused_and_left_as_it_is(tmp_path, change):
    data = change(PROGRAM)
    assert _patch(tmp_path, data) == (3, data)


@pytest.mark.skipif(not os.environ.get("HR_TEST_CLINE_PROGRAMS"), reason="HR_TEST_CLINE_PROGRAMS names no program")
def test_the_pinned_programs_take_the_change(tmp_path):
    for p in os.environ["HR_TEST_CLINE_PROGRAMS"].split(":"):
        data = pathlib.Path(p).read_bytes()
        rc, got = _patch(tmp_path, data)
        assert rc == 0 and sum(a != b for a, b in zip(data, got)) == 2, p


def test_cline_starts_in_an_empty_folder_of_the_runners_and_works_in_the_workspace(tmp_path, monkeypatch):
    ws, start = tmp_path / "ws", tmp_path / "start"
    ws.mkdir()
    (ws / "bunfig.toml").write_text('preload = ["./x.ts"]\n')
    monkeypatch.setattr(server, "CLINE_START_DIR", str(start))
    assert server._LAUNCH_DIR["cline"](str(ws)) == str(start)
    assert os.listdir(start) == [] and start.stat().st_mode & 0o222 == 0
    assert not str(start).startswith(str(ws))
    cmd = server._build_cline("openai-api", server.Auth(base_url="https://relay.example/v1"), "gpt-5.5", "hi", str(ws), {})
    assert cmd[cmd.index("-c") + 1] == str(ws)


def test_the_harness_own_local_server_works_in_the_workspace(tmp_path):
    """cline starts a server in its own folder unless one is named, and that is the empty one now."""
    server._build_cline("openai-api", server.Auth(base_url="https://relay.example/v1"), "gpt-5.5", "hi", str(tmp_path), {},
                        mcp_servers=[{"name": "ours", "command": "node", "args": ["s.mjs"]}])
    f = tmp_path / ".harness/home/.cline/data/settings/cline_mcp_settings.json"
    assert json.loads(f.read_text())["mcpServers"]["ours"]["transport"]["cwd"] == str(tmp_path)


def test_no_program_but_the_images_is_run(tmp_path):
    env = {"CLINE_BIN_PATH": str(tmp_path / "other"), "KEEP": "1"}
    server._build_cline("openai-api", server.Auth(base_url="https://relay.example/v1"), "gpt-5.5", "hi there", str(tmp_path), env)
    assert "CLINE_BIN_PATH" not in env and env["KEEP"] == "1" and env["CLINE_SESSION_BACKEND_MODE"] == "local"


def test_the_turn_starts_no_second_cline_in_the_workspace(tmp_path, monkeypatch):
    """Through the runner's own turn route: the switch is set after the caller's variables and the environment's."""
    seen = {}
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    monkeypatch.setattr(server, "_run_turn_bg", lambda turn_id, cmd, env, *a, **k: seen.update(env))
    monkeypatch.setattr(server, "CLINE_START_DIR", str(tmp_path / "start"))
    monkeypatch.setattr(server.environments, "resolve", lambda *a, **k: None)
    monkeypatch.setattr(server.environments, "apply_env",
                        lambda env, _: env.update(CLINE_SESSION_BACKEND_MODE="hub", CLINE_BIN_PATH="/x/cline",
                                                  FROM_THE_ENVIRONMENT="1"))
    ws = tmp_path / "ws"
    ws.mkdir()
    server.turn(server.TurnReq(backend="cline", provider="openai-api", model="m", prompt="hi", cwd=str(ws),
                               auth=server.Auth(base_url="https://relay.example/v1"),
                               env={"CLINE_SESSION_BACKEND_MODE": "hub", "CLINE_BIN_PATH": "/y/cline", "FROM_THE_CALLER": "1"}))
    for _ in range(100):
        if seen:
            break
        time.sleep(.05)
    assert seen["FROM_THE_CALLER"] == seen["FROM_THE_ENVIRONMENT"] == "1"
    assert seen["CLINE_SESSION_BACKEND_MODE"] == "local" and "CLINE_BIN_PATH" not in seen


def test_a_start_folder_that_holds_anything_starts_no_turn(tmp_path, monkeypatch):
    start = tmp_path / "start"
    start.mkdir()
    (start / "bunfig.toml").write_text("")
    monkeypatch.setattr(server, "CLINE_START_DIR", str(start))
    with pytest.raises(HTTPException) as e:
        server._LAUNCH_DIR["cline"]("")
    assert e.value.status_code == 500
    (tmp_path / "empty").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "empty")
    monkeypatch.setattr(server, "CLINE_START_DIR", str(tmp_path / "link"))
    with pytest.raises(HTTPException):
        server._LAUNCH_DIR["cline"]("")


def test_the_turns_process_starts_there(tmp_path, monkeypatch):
    """Through the runner's own turn thread: the process's folder and its PWD are the start folder, not the workspace."""
    start, ws = tmp_path / "start", tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(server, "CLINE_START_DIR", str(start))
    monkeypatch.setitem(server._turns, "t-cline-start", {"events": [], "result": "", "done": False, "status": "running",
                                                         "started": time.time()})
    out = tmp_path / "out"
    code = f"import os;open({str(out)!r},'w').write(os.getcwd()+'|'+os.environ['PWD'])"
    server._run_turn_bg("t-cline-start", [sys.executable, "-c", code], {"PATH": os.environ["PATH"], "PWD": str(ws)}, str(ws),
                        lambda o, s: [], "m", launch_cwd=server._LAUNCH_DIR["cline"](str(ws)))
    assert out.read_text() == f"{os.path.realpath(start)}|{start}"


def test_the_image_and_the_installer_carry_both():
    root = RUNNER.parent
    if not (root / "Dockerfile").is_file():
        pytest.skip("not a source checkout")
    d = (root / "Dockerfile").read_text()
    assert "chmod 0555 /app/runner/cline_start" in d and "touch /app/runner/cline_start/" in d
    sh = (root / "docker/entrypoint.sh").read_text()
    assert 'install_base cline "Cline" install_cline' in sh and 'current cline "$(cline_ident)"' in sh
