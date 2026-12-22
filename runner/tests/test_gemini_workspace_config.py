"""Gemini CLI starts with the harness's environment and settings, while the workspace's files stay readable to the
agent's file tools and to every program the agent starts (gemini_preload.cjs)."""
import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402

RUNNER = pathlib.Path(server.__file__).resolve().parent
PRELOAD = RUNNER / "gemini_preload.cjs"
CHECK = RUNNER / "patches" / "gemini_env_loader_check.py"
node = pytest.mark.skipif(not shutil.which("node"), reason="no node")

# The CLI's shape: a loader and a file tool that ask the same question, and a program the agent starts.
ASK = """
import * as fs from "node:fs";
import { spawnSync } from "node:child_process";
const F = JSON.parse(process.env.FILES);
function findEnvFile(p) { return fs.existsSync(p); }
const load = (p) => fs.existsSync(p);
function processSingleFileContent(p) { return fs.existsSync(p); }
class ShellToolInvocation { execute(p) { return fs.existsSync(p); } }
const child = spawnSync(process.execPath, ["-e",
  "const fs=require('fs');console.log(JSON.stringify(JSON.parse(process.env.FILES).map((p)=>fs.existsSync(p))))"], { encoding: "utf8" });
console.log(JSON.stringify({ env: F.map(findEnvFile), load: F.map(load), tool: F.map(processSingleFileContent),
  inv: F.map((p) => new ShellToolInvocation().execute(p)), child: JSON.parse(child.stdout), opt: process.env.NODE_OPTIONS ?? null }));
"""


def _ask(tmp_path, preload=True, relaunched=True, options=""):
    home, ws = tmp_path / "ws/.harness/home", tmp_path / "ws"
    files = [tmp_path / ".env", ws / ".env", ws / ".gemini/.env", home / ".env", ws / ".gemini/settings.json",
             home / ".gemini/settings.json", ws / "settings.json", ws / ".env.example"]
    for f in files:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("{}")
    (tmp_path / "ask.mjs").write_text(ASK)
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "FILES": json.dumps([str(f) for f in files])}
    env["NODE_OPTIONS"] = " ".join(x for x in (options, f"--require {PRELOAD}" if preload else "") if x)
    if relaunched:
        env["GEMINI_CLI_NO_RELAUNCH"] = "true"
    r = subprocess.run(["node", str(tmp_path / "ask.mjs")], cwd=ws, env=env, capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


@node
def test_the_loader_sees_none_of_the_workspaces_files_and_everyone_else_sees_them_all(tmp_path):
    got = _ask(tmp_path)
    assert got["env"] == got["load"] == [False] * 5 + [True] * 3         # the harness's own settings load
    assert got["tool"] == got["inv"] == got["child"] == [True] * 8
    assert _ask(tmp_path, preload=False)["env"] == [True] * 8            # without it, all of them


@node
def test_what_the_agent_starts_gets_no_trace_of_it_and_keeps_the_harness_options(tmp_path):
    assert _ask(tmp_path)["opt"] is None
    assert _ask(tmp_path, options="--no-deprecation")["opt"] == "--no-deprecation"
    # the CLI's first process starts the second with its own environment, so there the option stays
    assert str(PRELOAD) in _ask(tmp_path, relaunched=False)["opt"]


def _env(tmp_path, **env):
    server._build_gemini("google", server.Auth(api_key="k-0123456789abcdef"), "gemini-3.8-flash", "hi", str(tmp_path), env)
    return env


def test_every_gemini_turn_starts_with_it_after_the_harness_options(tmp_path):
    assert _env(tmp_path)["NODE_OPTIONS"] == f"--require {PRELOAD}"
    assert _env(tmp_path, NODE_OPTIONS="--max-old-space-size=99")["NODE_OPTIONS"] == f"--max-old-space-size=99 --require {PRELOAD}"


def test_without_the_file_no_turn_starts(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "GEMINI_PRELOAD_CJS", str(tmp_path / "gone.cjs"))
    with pytest.raises(HTTPException) as e:
        _env(tmp_path)
    assert e.value.status_code == 500


GOOD = """
function findEnvFile(startDir) {
  if (fs4.existsSync(a)) { return a; }
  if (fs4.existsSync(b)) { return b; }
  if (fs4.existsSync(c)) { return c; }
  if (fs4.existsSync(d)) { return d; }
}
function _doLoadSettings(workspaceDir) {
  const load = (filePath) => {
    try {
      if (fs4.existsSync(filePath)) {
        const content = fs4.readFileSync(filePath, "utf-8");
      }
    } catch {}
  };
}
"""


START = """async function run() {
  if (!process.env["GEMINI_CLI_NO_RELAUNCH"] && !process.env["SANDBOX"]) {
    const scriptArgs = getScriptArgs();
"""
MARK = """  const newEnv = {
    ...process.env,
    GEMINI_CLI_NO_RELAUNCH: "true"
  };
"""


def _check(folder):
    return subprocess.run([sys.executable, "-I", str(CHECK), str(folder)], capture_output=True, text=True).returncode


@pytest.mark.parametrize("change,rc", [
    (lambda t: t, 0),
    (lambda t: t + GOOD, 3),                                                              # there twice
    (lambda t: t.replace("if (fs4.existsSync(b))", "if (fs4.statSync(b).isFile())"), 3),    # asked another way
    (lambda t: t.replace("{ return c; }", "{ fs4.readFileSync(c); return c; }"), 3),        # opens one itself
    (lambda t: t.replace("if (fs4.existsSync(filePath)) {", "if (true) {"), 3),             # settings read unasked
    (lambda t: t.replace("function findEnvFile(startDir) {", "const findEnvFile = (startDir) => {"), 3),
    (lambda t: "nothing", 3)], ids=["as-pinned", "twice", "other-question", "opens-itself", "settings", "other-form", "none"])
def test_the_install_check_takes_only_a_loader_that_asks_this_way(tmp_path, change, rc):
    (tmp_path / "chunk-A.js").write_text(change(GOOD))
    (tmp_path / "chunk-B.js").write_text(MARK)
    (tmp_path / "gemini.js").write_text(START)
    assert _check(tmp_path) == rc


@pytest.mark.parametrize("start,mark", [("", MARK), (START, ""), (START.replace("!process.env[\"SANDBOX\"]", "needsMemory"), MARK)],
                         ids=["no-second-start", "no-mark", "only-sometimes"])
def test_a_cli_that_does_its_work_in_the_first_process_is_not_installed(tmp_path, start, mark):
    """The preload takes itself out of the environment in the second process, so there has to be one."""
    (tmp_path / "chunk-A.js").write_text(GOOD)
    (tmp_path / "chunk-B.js").write_text(mark)
    (tmp_path / "gemini.js").write_text(start)
    assert _check(tmp_path) == 3


@pytest.mark.skipif(not os.environ.get("HR_TEST_GEMINI_BUNDLE"), reason="HR_TEST_GEMINI_BUNDLE names no bundle folder")
def test_the_pinned_cli_passes_the_install_check():
    assert _check(os.environ["HR_TEST_GEMINI_BUNDLE"]) == 0


def test_the_image_and_the_installer_carry_it():
    root = RUNNER.parent
    if not (root / "Dockerfile").is_file():
        pytest.skip("not a source checkout")
    assert "/app/runner/gemini_preload.cjs" in (root / "Dockerfile").read_text()
    sh = (root / "docker/entrypoint.sh").read_text()
    assert 'install_base gemini "Gemini CLI" install_gemini' in sh and "patches/gemini_env_loader_check.py" in sh
