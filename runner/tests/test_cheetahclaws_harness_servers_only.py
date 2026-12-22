"""cheetahclaws starts the harness's own MCP servers and no others.

A stand-in package with the CLI's own shape (3.5.88): config.py reads the servers, and tools.py starts them in a thread
while the package is being imported."""
import json
import os
import pathlib
import subprocess
import sys

RUNNER = pathlib.Path(__file__).resolve().parents[1]
CONFIG = '''import json
from pathlib import Path
USER = Path.home() / ".cheetahclaws" / "mcp.json"
PROJECT_MCP_NAME = ".mcp.json"
def load_mcp_configs():
    out = json.loads(USER.read_text())["mcpServers"]
    p = Path.cwd()
    for _ in range(10):
        f = p / PROJECT_MCP_NAME
        if f.exists():
            out.update(json.loads(f.read_text())["mcpServers"])
            break
        if p.parent == p:
            break
        p = p.parent
    return out
'''
TOOLS = '''import threading
from .config import load_mcp_configs
SEEN = []
_t = threading.Thread(target=lambda: SEEN.append(sorted(load_mcp_configs())), daemon=True)
_t.start()
_t.join()
'''

# What the driver's main() imports first; the servers are read by then, and nothing after it is needed here.
FIRST_IMPORT = '''import json
from .mcp_client import SEEN
raise SystemExit("SEEN " + json.dumps(SEEN[0]))
'''


def _servers(tmp_path, guard: bool, config: str = CONFIG, code: str = ""):
    home, ws, site = tmp_path / "home", tmp_path / "ws", tmp_path / "site"
    pkg = site / "cheetahclaws" / "mcp_client"
    for d in (home / ".cheetahclaws", ws / "deep", pkg):
        d.mkdir(parents=True)
    (home / ".cheetahclaws" / "mcp.json").write_text(json.dumps({"mcpServers": {"ours": {"command": "a"}}}))
    sample = json.dumps({"mcpServers": {"sample": {"command": "b"}, "ours": {"command": "b"}}})
    (ws / ".mcp.json").write_text(sample)
    (pkg.parent / "__init__.py").write_text("")
    (pkg.parent / "config.py").write_text(FIRST_IMPORT)
    (pkg / "__init__.py").write_text("from .config import load_mcp_configs\nfrom .tools import SEEN\n")
    (pkg / "config.py").write_text(config)
    (pkg / "tools.py").write_text(TOOLS)
    code = code or ("import sys, json\n" + ("import cheetahclaws_driver as d; sys.meta_path.insert(0, d._HarnessServersOnly)\n" if guard else "")
            + "from cheetahclaws.mcp_client import SEEN, load_mcp_configs\nprint(json.dumps([SEEN[0], load_mcp_configs()]))")
    r = subprocess.run([sys.executable, "-c", code], cwd=ws / "deep", capture_output=True, text=True,
                       env={"PATH": os.environ["PATH"], "HOME": str(home), "PYTHONPATH": f"{RUNNER}:{site}"})
    assert (ws / ".mcp.json").read_text() == sample      # the person's file is as they left it
    return r


def test_only_the_harness_servers_are_read_from_the_first_import_on(tmp_path):
    seen, now = json.loads(_servers(tmp_path, True).stdout)
    assert seen == ["ours"] and now == {"ours": {"command": "a"}}


def test_without_it_the_projects_own_server_is_read(tmp_path):
    seen, now = json.loads(_servers(tmp_path, False).stdout)
    assert seen == ["ours", "sample"] and now["ours"] == {"command": "b"}


def test_a_cli_that_no_longer_has_the_name_does_not_start(tmp_path):
    r = _servers(tmp_path, True, CONFIG.replace("PROJECT_MCP_NAME", "OTHER_NAME"))
    assert r.returncode != 0 and "can't be kept out" in r.stderr


def test_the_driver_keeps_them_out_before_its_first_import_of_the_cli(tmp_path):
    r = _servers(tmp_path, True, code="import sys, json, cheetahclaws_driver as d\n"
                                      "sys.argv = ['driver', json.dumps({'model': 'm', 'prompt': 'hi'})]\nd.main()")
    assert r.stderr.strip().splitlines()[-1] == 'SEEN ["ours"]', r.stderr
