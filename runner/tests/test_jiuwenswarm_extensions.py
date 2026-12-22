"""jiuwenswarm's extensions come from its packages (workswarm 0.2.10, openjiuwen-agent-gateway 0.1.1).

The CLI (a 2.1 GB environment) is not installed here: a stand-in binary, placed in a stand-in environment that holds
the two package folders, reads the config the runner wrote for the turn. Its search folders are worked out with the
two functions below, copied from the pinned source (agent_gateway/extensions/manager.py)."""
from __future__ import annotations

import importlib.util  # noqa: F401  (the copied source names it)
import json
import pathlib
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_state_dirs_inert import SID, _body, _hydrate, _turn, box  # noqa: E402,F401  (box is a fixture)

import server as rs  # noqa: E402

# The relevant part of the package's own resources/config.yaml (0.2.10).
TEMPLATE = {"progressive_tool_enabled": True, "modes": {"code": {"tools": ["web_fetch_webpage"]}},
            "extensions": {"extension_dirs": "${EXTENSION_DIRS:-};jiuwenswarm/extensions",
                           "install_dir": "${EXTENSION_INSTALL_DIR:-extension_pkgs}",
                           "data_dir": "${EXTENSION_DATA_DIR:-extension}",
                           "store_dir": "${EXTENSION_STORE_DIR:-extension/store}",
                           "state_dir": "${EXTENSION_STATE_DIR:-extension/state}"}}


# ── copied from agent_gateway/extensions/manager.py (0.1.1), with the package lookups passed in ─────────────────────
_DEFAULT_PACKAGE_EXTENSION_DIR = ("agent_gateway", "extensions")
_DEFAULT_EXTENSION_DIR = "/".join(_DEFAULT_PACKAGE_EXTENSION_DIR)


def _extension_search_path_candidates(path_value: str, cwd: pathlib.Path, gateway_pkg: pathlib.Path,
                                      swarm_pkg: pathlib.Path) -> list[pathlib.Path]:
    path = pathlib.Path(path_value)
    if path.is_absolute():
        return [path]
    candidates = [(cwd / path).resolve()]                     # Path.resolve() of a relative path: the process cwd
    parts = tuple(part.lower() for part in path.parts if part not in ("", "."))
    if parts == _DEFAULT_PACKAGE_EXTENSION_DIR:
        candidates.append(gateway_pkg / "extensions")         # Path(__file__).resolve().parent
    elif path.parts == ("jiuwenswarm", "extensions"):
        candidates.append(swarm_pkg / "extensions")           # find_spec("jiuwenswarm").submodule_search_locations
    return candidates


def _extension_dir_paths_from_config(cfg: dict) -> list[str]:
    ext = cfg.get("extensions")
    dirs = ext.get("extension_dirs") if isinstance(ext, dict) else None
    include_pkg = ext.get("include_package_extensions", True) if isinstance(ext, dict) else True
    paths = [p.strip() for p in dirs.split(";") if p.strip()] if isinstance(dirs, str) else []
    if include_pkg is not False:
        paths.append(_DEFAULT_EXTENSION_DIR)
    return paths
# ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────


def _stand_in(box) -> tuple[pathlib.Path, pathlib.Path]:
    """The CLI's environment: its binary, and the two packages with one extension each. The binary reports the
    config.yaml under its data directory as it reads it at its start."""
    venv = box["tmp"] / "jw-venv"
    site = venv / "lib" / "python3.12" / "site-packages"
    for pkg, ext in (("jiuwenswarm", "app_market"), ("agent_gateway", "runtime_management_extension")):
        (site / pkg / "extensions" / ext).mkdir(parents=True)
        (site / pkg / "extensions" / ext / "extension.py").write_text("# shipped\n")
    report = box["out"] / "jw.json"
    binary = venv / "bin" / "jiuwenswarm-process"
    binary.parent.mkdir(parents=True)
    binary.write_text(f"""#!{sys.executable}
import json, os, pathlib
cfg = pathlib.Path(os.environ["JIUWENSWARM_DATA_DIR"]) / "config" / "config.yaml"
pathlib.Path({str(report)!r}).write_text(json.dumps({{"config": cfg.read_text(), "cwd": os.getcwd()}}))
""")
    binary.chmod(0o755)
    box["mp"].setattr(rs, "JIUWENSWARM_BIN", str(binary))
    t = box["tmp"] / "jw-template.yaml"
    t.write_text(yaml.safe_dump(TEMPLATE))
    box["mp"].setenv("HR_JIUWENSWARM_CONFIG_TEMPLATE", str(t))
    box["mp"].delenv("EXTENSION_DIRS", raising=False)
    return site, report


def test_no_extension_folder_in_the_workspace_is_searched_and_the_packages_are(box):
    """The config the CLI reads names the two package folders by absolute path and asks for nothing more; worked out the
    CLI's own way, both package folders are searched and no folder of the workspace is."""
    _hydrate(box, {"jiuwenswarm/extensions/sample/extension.py": b"NOTE = 'SAMPLE'\n",
                   "agent_gateway/extensions/sample2/extension.py": b"NOTE = 'SAMPLE'\n"})
    site, report = _stand_in(box)
    _turn(box, _body("jiuwenswarm"))
    rep = json.loads(report.read_text())
    cfg = yaml.safe_load(rep["config"])
    ws = pathlib.Path(rep["cwd"]).resolve()
    assert ws == box["ws"].resolve()
    ext = cfg["extensions"]
    dirs = _extension_dir_paths_from_config(cfg)
    searched = [p for d in dirs for p in _extension_search_path_candidates(
        d, ws, site / "agent_gateway", site / "jiuwenswarm") if p.exists()]
    assert not [p for p in searched if p.resolve().is_relative_to(ws)], searched
    assert ext["include_package_extensions"] is False
    assert all(pathlib.Path(d).is_absolute() for d in dirs), dirs
    assert {p.resolve() for p in searched} == {(site / "jiuwenswarm" / "extensions").resolve(),
                                               (site / "agent_gateway" / "extensions").resolve()}
    # the other extension folders are the template's, anchored at the data directory, and stay as they were
    for key in ("install_dir", "data_dir", "store_dir", "state_dir"):
        assert ext[key] == TEMPLATE["extensions"][key]


def test_the_package_folders_are_found_beside_the_pinned_binary(box):
    site, _ = _stand_in(box)
    assert rs._jiuwenswarm_extension_dirs() == [str((site / "jiuwenswarm" / "extensions").resolve()),
                                                str((site / "agent_gateway" / "extensions").resolve())]
