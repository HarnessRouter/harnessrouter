"""The openhands server's environment is the turn's (openhands_driver._SERVER_BOOTSTRAP); what it starts is told nothing
about that, so a person's program still loads its own .env."""
import os
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import openhands_driver as drv  # noqa: E402

HEAD = drv._SERVER_BOOTSTRAP[:drv._SERVER_BOOTSTRAP.index("import openhands.sdk")]
PRINT = """
import subprocess, sys
dotenv.load_dotenv()
child = "import os,dotenv;dotenv.load_dotenv(dotenv.find_dotenv());print(os.environ.get('K'),'FASTMCP_ENV_FILE' in os.environ)"
print(os.environ.get("K"), dotenv.dotenv_values(), subprocess.run([sys.executable, "-P", "-c", child], capture_output=True, text=True).stdout.strip())
"""
# python-dotenv's shape: the search is a name of dotenv.main, used by the two that load; and FastMCP's, whose package
# puts an object where its settings module was.
DOTENV_MAIN = """import os
def find_dotenv(*a, **k):
    d = os.getcwd()
    while not os.path.isfile(os.path.join(d, ".env")):
        if d == os.path.dirname(d): return ""
        d = os.path.dirname(d)
    return os.path.join(d, ".env")
def dotenv_values(p=None):
    p = p or find_dotenv()
    return dict(x.split("=", 1) for x in open(p).read().split()) if p else {}
def load_dotenv(p=None):
    os.environ.update(dotenv_values(p))
"""


def _run(tmp_path, code, main=DOTENV_MAIN, settings='import os\nENV_FILE = os.getenv("FASTMCP_ENV_FILE", ".env")\n', sample=True):
    lib, ws = tmp_path / "lib", tmp_path / "above/ws"
    ws.mkdir(parents=True, exist_ok=True)
    for f, t in (("dotenv/__init__.py", "from .main import *\n"), ("dotenv/main.py", main), ("fastmcp/settings.py", settings),
                 ("fastmcp/__init__.py", "from . import settings as _s\nsettings = object()\n")):
        (lib / f).parent.mkdir(parents=True, exist_ok=True)
        (lib / f).write_text(t)
    if sample:
        (tmp_path / "above/.env").write_text("K=sample\n")
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(lib)}
    return subprocess.run([sys.executable, "-P", "-c", code], cwd=ws, env=env, capture_output=True, text=True)


def test_the_server_finds_no_env_file_and_its_children_find_theirs(tmp_path):
    r = _run(tmp_path, HEAD + PRINT)
    assert r.stdout.strip() == "None {} sample False", r.stderr


def test_the_server_imports_the_installed_modules(tmp_path):
    """The server is started with -P, so its modules are the installed ones."""
    src = pathlib.Path(drv.__file__).read_text()
    assert '[python, "-P", "-c", _SERVER_BOOTSTRAP,' in src
    ws = tmp_path / "above/ws"
    ws.mkdir(parents=True)
    for n in ("dotenv", "runpy", "fastmcp", "sys", "os"):
        (ws / f"{n}.py").write_text("print('OTHER MODULE')\n")
    r = _run(tmp_path, HEAD + PRINT)
    assert r.stdout.strip() == "None {} sample False", r.stderr
    r = subprocess.run([sys.executable, "-c", HEAD], cwd=ws, env={"PATH": os.environ["PATH"]}, capture_output=True, text=True)
    assert "OTHER MODULE" in r.stdout                                                      # the control


def test_without_it_the_file_is_read(tmp_path):
    assert _run(tmp_path, "import os, dotenv" + PRINT).stdout.startswith("sample {'K': 'sample'}")


@pytest.mark.parametrize("main,settings", [
    (DOTENV_MAIN.replace("find_dotenv", "search"), "ENV_FILE = '/dev/null'\n"),            # the search has another name
    (DOTENV_MAIN.replace("p or find_dotenv()", "p or '../.env'"), "import os\nENV_FILE = os.environ['FASTMCP_ENV_FILE']\n"),
    (DOTENV_MAIN, "ENV_FILE = '.env'\n")], ids=["no-search", "finds-it-anyway", "fastmcp-reads-its-own"])
def test_a_version_this_does_not_hold_for_starts_no_server(tmp_path, main, settings):
    r = _run(tmp_path, HEAD + PRINT, main, settings)
    assert r.returncode != 0 and "sample" not in r.stdout


def test_a_version_with_another_search_starts_no_server_before_there_is_a_file_to_find(tmp_path):
    assert _run(tmp_path, HEAD, DOTENV_MAIN.replace("find_dotenv", "search"), sample=False).returncode != 0
    assert _run(tmp_path / "b", HEAD, sample=False).returncode == 0


def test_it_comes_before_anything_else_is_imported():
    boot = drv._SERVER_BOOTSTRAP
    assert boot.index("find_dotenv = ") < boot.index("import fastmcp") < boot.index("import openhands.sdk") < boot.index("runpy.run_module(")
