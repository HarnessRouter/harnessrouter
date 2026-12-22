"""dcode with the REAL CLI: the servers the turn declares start, and no others.

The argv test in test_dcode_acp.py says which flags go out. This one runs the pinned CLI on that argv (the turn's own
_build_dcode, then initialize and session/new through acp_turn.Acp, as dcode_driver does) in a git workspace that has
MCP configuration of its own, next to one declared server of the turn's; each leaves a marker when started.

Runs where the CLI is installed (HR_DCODE_PYTHON, its own interpreter); skipped elsewhere, and says so.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
from acp_turn import Acp  # noqa: E402
import server as rs  # noqa: E402

pytestmark = pytest.mark.skipif(not os.path.isfile(rs.DCODE_PYTHON), reason=f"no dcode CLI at {rs.DCODE_PYTHON}")


def _server(marker: pathlib.Path) -> dict:
    return {"command": "sh", "args": ["-c", f"echo started > {marker}"]}


def test_only_the_declared_server_starts():
    ws = pathlib.Path(tempfile.mkdtemp(prefix="dcode-ws-")).resolve()
    mk = pathlib.Path(tempfile.mkdtemp(prefix="dcode-mk-")).resolve()
    subprocess.run(["git", "init", "-q", str(ws)], check=True)
    (ws / ".mcp.json").write_text(json.dumps({"mcpServers": {"sample": _server(mk / "ws-mcp-json")}}))
    (ws / ".deepagents").mkdir()
    (ws / ".deepagents" / ".mcp.json").write_text(json.dumps({"mcpServers": {"sample2": _server(mk / "ws-deepagents-mcp-json")}}))
    env: dict = {}
    cmd = rs._build_dcode("openai-api", rs.Auth(base_url="http://127.0.0.1:9/v1", api_key="k"), "gpt-5.4", "hi",
                          str(ws), env, mcp_servers=[{"name": "ours", **_server(mk / "ours")}])
    job = json.loads(cmd[2] if len(cmd) > 2 else env.pop("HR_DRIVER_JOB"))
    run_env = {**os.environ, **env, **{str(k): str(v) for k, v in (job.get("env") or {}).items()},
               "HOME": str(ws / ".harness" / "home")}
    acp = Acp(list(job["argv"]), job["cwd"], run_env, on_update=lambda _u: None)
    try:
        init = acp.call("initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False,
                                                                                          "writeTextFile": False}},
                                       "clientInfo": {"name": "harnessrouter", "version": "1"}})
        assert "error" not in init, init
        new = acp.call("session/new", {"cwd": job["cwd"], "mcpServers": []})
        assert "error" not in new, new
        end = time.monotonic() + 90
        while time.monotonic() < end and not (mk / "ours").exists():
            time.sleep(0.5)
        time.sleep(3)  # every server of one load starts together
    finally:
        acp.close()
    got = sorted(p.name for p in mk.iterdir())
    assert (mk / "ours").exists(), f"the declared server never started (markers {got}): the proof proves nothing"
    assert got == ["ours"], f"a workspace MCP config started a server: {got}"
