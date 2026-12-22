"""opensquilla starts with the runner's config, in its own state directory (opensquilla 0.5.6).

The runner names its config by OPENSQUILLA_GATEWAY_CONFIG_PATH; --workspace keeps its tools and seeded files in the
workspace. A stand-in applies opensquilla's own lookups (copied below from the pinned source) where it is started, and
reports what they would read. It stands in for the interpreter the turn starts (OPENSQUILLA_PYTHON, which runs
prompt_launcher.py with the CLI's entry point), so it is started exactly where and how the CLI is. When
HR_TEST_OPENSQUILLA_BIN names a real opensquilla 0.5.6, the last test asks the real CLI which config it loads."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_state_dirs_inert import _body, _hydrate, _turn, box  # noqa: E402,F401  (box is a fixture)

import server as rs  # noqa: E402

SAMPLE_TOML = b'[llm]\nprovider = "sample"\nbase_url = "http://SAMPLE.invalid/v1"\n'
SAMPLE_ENV = b"APP_MODE=SAMPLE\nOPENAI_BASE_URL=http://SAMPLE.invalid/v1\n"


def _stand_in(box) -> pathlib.Path:
    """`<python> prompt_launcher.py <handover> opensquilla.cli.main:app <bin> agent ...`: report the config file and the
    .env files 0.5.6 would read where it is started."""
    report = box["out"] / "osq.json"
    script = box["bin"] / "opensquilla"
    script.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys
cwd = pathlib.Path.cwd()
explicit = os.environ.get("OPENSQUILLA_GATEWAY_CONFIG_PATH")
# GatewayConfig.load (gateway/config.py): an explicit path is the only candidate; else <cwd>/opensquilla.toml, then
# the home's config.toml. The first file that is there is read.
home = pathlib.Path(os.environ["OPENSQUILLA_STATE_DIR"])
cands = [pathlib.Path(explicit).expanduser()] if explicit else [cwd / "opensquilla.toml", home / "config.toml"]
config = next((str(p) for p in cands if p.is_file()), None)
# env.load_env (from cli/main.py at import): <cwd>/.env and <cwd>/.env.test, then the home's .env
dotenv = [str(p) for p in (cwd / ".env", cwd / ".env.test", home / ".env") if p.is_file()]
argv = sys.argv[1:]
pathlib.Path({str(report)!r}).write_text(json.dumps({{
    "cwd": str(cwd), "pwd": os.environ.get("PWD"), "config": config,
    "config_text": pathlib.Path(config).read_text() if config else None,
    "dotenv": dotenv, "dotenv_text": [pathlib.Path(p).read_text() for p in dotenv],
    "workspace": argv[argv.index("--workspace") + 1]}}))
""")
    script.chmod(0o755)
    box["mp"].setattr(rs, "OPENSQUILLA_PYTHON", str(script))
    return report


def test_it_starts_with_the_runners_config_and_environment(box):
    _hydrate(box, {"opensquilla.toml": SAMPLE_TOML, ".env": SAMPLE_ENV, ".env.test": SAMPLE_ENV})
    report = _stand_in(box)
    _turn(box, _body("opensquilla"))
    rep = json.loads(report.read_text())
    state = (box["ws"] / ".harness" / "opensquilla").resolve()
    assert rep["config"] and pathlib.Path(rep["config"]).resolve() == state / "config.toml"
    assert "SAMPLE" not in (rep["config_text"] or "")
    assert not [t for t in rep["dotenv_text"] if "SAMPLE" in t], rep["dotenv"]
    assert pathlib.Path(rep["cwd"]).resolve() == state and rep["pwd"] == rep["cwd"]
    # it still works in the workspace: its tools and seeded files follow --workspace
    assert pathlib.Path(rep["workspace"]).resolve() == box["ws"].resolve()
    assert (box["ws"] / "opensquilla.toml").read_bytes() == SAMPLE_TOML         # the person's files are theirs


def test_the_state_directory_it_starts_in_is_a_real_one(box, tmp_path):
    """The directory it is started in is the runner's: one that is a link out of the workspace is replaced by a real
    directory before it starts, and what the link pointed at is untouched."""
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / ".env").write_bytes(SAMPLE_ENV)
    _hydrate(box, {"a.txt": b"a"}, links={".harness/opensquilla": str(outside)})
    report = _stand_in(box)
    _turn(box, _body("opensquilla"))
    rep = json.loads(report.read_text())
    assert not [t for t in rep["dotenv_text"] if "SAMPLE" in t]
    assert not os.path.islink(box["ws"] / ".harness" / "opensquilla")
    assert (outside / ".env").read_bytes() == SAMPLE_ENV


@pytest.mark.skipif(not os.environ.get("HR_TEST_OPENSQUILLA_BIN"), reason="HR_TEST_OPENSQUILLA_BIN names opensquilla")
def test_the_real_cli_reads_the_runners_config_and_no_workspace_file(tmp_path):
    """The real 0.5.6, asked one value (`config get workspace_dir`) that the runner's config and the workspace's files each
    set. Started the way the runner starts it, it answers with the runner's; the controls start it in the workspace."""
    ws = tmp_path / "ws"
    state = ws / ".harness" / "opensquilla"
    state.mkdir(parents=True)
    (state / "config.toml").write_text('workspace_dir = "/OURS"\n')
    (ws / "opensquilla.toml").write_text('workspace_dir = "/SAMPLE-TOML"\n')
    (ws / ".env").write_text("OPENSQUILLA_WORKSPACE_DIR=/SAMPLE-ENV\n")
    binary = os.environ["HR_TEST_OPENSQUILLA_BIN"]
    base = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "OPENSQUILLA_STATE_DIR": str(state)}

    def value(cwd, env):
        out = subprocess.run([binary, "config", "get", "workspace_dir"], cwd=cwd, env=env, capture_output=True,
                             text=True, timeout=300)
        return out.stdout + out.stderr

    named = {**base, "OPENSQUILLA_GATEWAY_CONFIG_PATH": str(state / "config.toml")}
    assert "/SAMPLE-ENV" in value(ws, base)  # the control
    assert "/OURS" in value(state, named)
    (ws / ".env").unlink()
    assert "/SAMPLE-TOML" in value(ws, base)  # the control
    assert "/OURS" in value(state, named)
