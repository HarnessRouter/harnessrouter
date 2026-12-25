"""The runner's own read-only cache: what a CLI unpacks or fetches on first use, filled once by the runner and read by
every session (omp's native addon, a plugin's MCP server pinned to an exact version and started with npx).

The cache is used only with one uid per session under a root runner; these tests stand in for that (_cache_on), run
the filling steps as whoever runs the suite, and check what the runner can check off root: the modes, the links, what
a turn is handed. Real omp and real npm runs are skipped unless HR_TEST_OMP_BIN or HR_TEST_NPX=1 is given."""
from __future__ import annotations

import json
import os
import pathlib
import stat
import subprocess
import sys
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402


@pytest.fixture
def cache(tmp_path, monkeypatch):
    root = tmp_path / "runner-cache"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    if os.geteuid() == 0:        # as root the filling step really is another user's: it must be able to walk to the folder
        for d in [tmp_path, *tmp_path.parents]:
            if os.stat(d).st_uid == 0 and d.name.startswith(("pytest-", "popen-", tmp_path.name)):
                d.chmod(d.stat().st_mode | 0o011)
    monkeypatch.setattr(rs, "RUNNER_CACHE", str(root))
    monkeypatch.setattr(rs, "_cache_on", lambda: True)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    return {"root": root, "bin": bindir, "tmp": tmp_path}


def _settled(key: str, timeout: float = 120) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with rs._CACHE_LOCK:
            busy = key in rs._CACHE_FILLING
        if not busy:
            return rs._cache_entry(key) or ""
        time.sleep(0.05)
    raise AssertionError(f"{key} still filling")


def _script(path: pathlib.Path, body: str) -> None:
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(0o755)


def _writable_by_others(p: str) -> list[str]:
    out = []
    for d, dirs, files in os.walk(p):
        for n in [d] + [os.path.join(d, f) for f in files]:
            st = os.lstat(n)
            if not stat.S_ISLNK(st.st_mode) and st.st_mode & 0o7022:
                out.append(n)
    return out


# ── off the one shape it is for ───────────────────────────────────────────────────────────────────────────────────

def test_the_cache_is_used_only_with_one_uid_per_session_under_a_root_runner(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "RUNNER_CACHE", str(tmp_path / "c"))
    monkeypatch.setattr(rs.os, "geteuid", lambda: 0)
    monkeypatch.setattr(rs, "_SETPRIV", sys.executable)
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    assert not rs._cache_on()
    monkeypatch.setattr(rs, "_SESSION_UIDS", True)
    assert rs._cache_on()                                   # not made yet: the first fill makes it
    (tmp_path / "c").mkdir()
    os.chmod(tmp_path / "c", 0o775)
    assert not rs._cache_on()                               # not root's alone (here: not root's at all)


# ── what a filled tree is made ────────────────────────────────────────────────────────────────────────────────────

def test_a_filled_tree_is_read_only_and_keeps_no_link_that_leads_out(tmp_path):
    t = tmp_path / "t"
    (t / "pkg" / "bin").mkdir(parents=True)
    (t / "pkg" / "bin" / "run.js").write_text("x")
    os.chmod(t / "pkg" / "bin" / "run.js", 0o4775)
    (t / "pkg" / "data.txt").write_text("x")
    os.chmod(t / "pkg" / "data.txt", 0o666)
    os.chmod(t / "pkg", 0o777)
    (t / ".bin").mkdir()
    os.symlink("../pkg/bin/run.js", t / ".bin" / "run")
    os.symlink("/etc/hosts", t / ".bin" / "abs")
    os.symlink("../../outside", t / ".bin" / "out")
    os.link(t / "pkg" / "data.txt", t / "pkg" / "second-name.txt")
    rs._cache_read_only(str(t))
    assert _writable_by_others(str(t)) == []
    assert stat.S_IMODE(os.stat(t / "pkg" / "bin" / "run.js").st_mode) == 0o755
    assert stat.S_IMODE(os.stat(t / "pkg").st_mode) == 0o755
    assert os.readlink(t / ".bin" / "run") == "../pkg/bin/run.js"
    assert not os.path.lexists(t / ".bin" / "abs") and not os.path.lexists(t / ".bin" / "out")
    left = [n for n in ("data.txt", "second-name.txt") if os.path.lexists(t / "pkg" / n)]
    assert len(left) == 1 and os.stat(t / "pkg" / left[0]).st_nlink == 1     # no file keeps a second name
    assert stat.S_IMODE(os.stat(t / "pkg" / left[0]).st_mode) == 0o644


# ── omp's native addon ────────────────────────────────────────────────────────────────────────────────────────────

def _fake_omp(cache) -> None:
    _script(cache["bin"] / "omp", """import os, pathlib, sys
d = pathlib.Path(os.environ["HOME"]) / ".omp" / "natives" / "9.9.9"
d.mkdir(parents=True, exist_ok=True)
f = d / "pi_natives.test.node"
if not f.exists():
    f.write_text("addon")
print("No models available.")
""")


def test_omps_native_addon_is_read_from_the_runners_copy_once_it_is_filled(cache):
    _fake_omp(cache)
    home = cache["tmp"] / "home"
    env = {"PATH": os.environ["PATH"]}
    rs._omp_natives_link(home, env)                         # the first turn: nothing yet, the fill starts
    assert not os.path.lexists(home / ".omp" / "natives")
    real = os.path.realpath(cache["bin"] / "omp")
    st = os.stat(real)
    key = "omp/" + rs.hashlib.sha256(f"{real}:{st.st_size}:{st.st_mtime_ns}".encode()).hexdigest()[:24]
    entry = _settled(key)
    assert entry and (pathlib.Path(entry) / "9.9.9" / "pi_natives.test.node").read_text() == "addon"
    assert _writable_by_others(entry) == []
    rs._omp_natives_link(home, env)                         # the next turn: HOME's natives are the runner's copy
    assert os.readlink(home / ".omp" / "natives") == entry
    assert not list((cache["root"] / ".fill").iterdir())


def test_a_changed_omp_binary_is_filled_again_rather_than_handed_the_old_addon(cache):
    _fake_omp(cache)
    home = cache["tmp"] / "home"
    env = {"PATH": os.environ["PATH"]}
    rs._omp_natives_link(home, env)
    time.sleep(0.05)
    for t in list(rs.threading.enumerate()):
        if t.name.startswith("cache-fill-"):
            t.join(30)
    rs._omp_natives_link(home, env)
    first = os.readlink(home / ".omp" / "natives")
    _fake_omp(cache)
    os.utime(cache["bin"] / "omp", ns=(1, 1))               # a new binary: its own entry
    rs._omp_natives_link(home, env)
    assert not os.path.lexists(home / ".omp" / "natives")   # removed, and omp unpacks into HOME as before
    for t in list(rs.threading.enumerate()):
        if t.name.startswith("cache-fill-"):
            t.join(30)
    rs._omp_natives_link(home, env)
    assert os.readlink(home / ".omp" / "natives") != first


# ── a plugin's MCP server started with npx ───────────────────────────────────────────────────────────────────────

def _fake_npm(cache) -> None:
    """An `npm install --prefix <p> ... <name>@<version>` that lays out what npm would: the package and its bin link."""
    _script(cache["bin"] / "npm", """import json, os, sys
a = sys.argv[1:]
prefix = a[a.index("--prefix") + 1]
spec = a[-1]
name = spec.rsplit("@", 1)[0]
pkg = os.path.join(prefix, "node_modules", name)
os.makedirs(os.path.join(pkg, "bin"), exist_ok=True)
open(os.path.join(pkg, "bin", "cli.js"), "w").write("#!/bin/sh\\necho served \\"$@\\"\\n")
os.chmod(os.path.join(pkg, "bin", "cli.js"), 0o755)
json.dump({"name": name, "bin": {"mcp-thing": "bin/cli.js"}}, open(os.path.join(pkg, "package.json"), "w"))
os.makedirs(os.path.join(prefix, "node_modules", ".bin"), exist_ok=True)
os.symlink(os.path.join("..", name, "bin", "cli.js"), os.path.join(prefix, "node_modules", ".bin", "mcp-thing"))
os.makedirs(os.path.join(os.environ["npm_config_cache"], "_cacache"), exist_ok=True)
""")


def test_a_pinned_npx_server_runs_from_the_runners_install_once_it_is_filled(cache):
    _fake_npm(cache)
    args = ["-y", "@acme/mcp-thing@1.2.3", "--root", "/x"]
    assert rs._npx_from_cache(args) is None                 # the first turn: through npx, the fill starts
    entry = _settled("npx/" + rs.hashlib.sha256(b"@acme/mcp-thing@1.2.3").hexdigest()[:24])
    assert entry and not os.path.exists(os.path.join(entry, ".npm"))
    assert _writable_by_others(entry) == []
    prog, rest = rs._npx_from_cache(args)
    assert prog == os.path.join(entry, "node_modules", ".bin", "mcp-thing") and rest == ["--root", "/x"]
    assert subprocess.run([prog, *rest], capture_output=True, text=True).stdout.strip() == "served --root /x"


@pytest.mark.parametrize("spec", ["@acme/mcp-thing", "@acme/mcp-thing@^1.2.3", "@acme/mcp-thing@latest",
                                  "mcp-thing@1.2", "--package=mcp-thing@1.2.3"])
def test_an_npx_server_not_pinned_to_an_exact_version_runs_through_npx_as_before(cache, spec):
    _fake_npm(cache)
    assert rs._npx_from_cache(["-y", spec]) is None
    assert not rs._CACHE_FILLING and not (cache["root"] / "npx").exists()


def _npm_that_fails(cache, code: int, errors: str) -> None:
    _script(cache["bin"] / "npm", f"import sys\nsys.stderr.write({errors!r})\nsys.exit({code})\n")


def _not_filled(cache, capsys, name: str) -> str:
    assert rs._npx_from_cache(["-y", f"{name}@1.2.3"]) is None
    assert _settled("npx/" + rs.hashlib.sha256(f"{name}@1.2.3".encode()).hexdigest()[:24]) == ""
    return capsys.readouterr().out.strip()


@pytest.mark.parametrize("line,said", [
    ("npm error code E404", "npm exit 1, E404"), ("npm ERR! code ENOTFOUND", "npm exit 1, ENOTFOUND"),
    ("npm error code EINTEGRITY", "npm exit 1, EINTEGRITY"), ("npm error code ETIMEDOUT", "npm exit 1, ETIMEDOUT"),
    ("npm error code SOMEBODYS_OWN_WORD", "npm exit 1, no known error code"), ("", "npm exit 1, no known error code")])
def test_a_package_npm_could_not_fetch_is_said_with_npms_exit_and_error_code(cache, capsys, line, said):
    _npm_that_fails(cache, 1, f"npm warn something\n{line}\nnpm error more\n")
    out = _not_filled(cache, capsys, "some-server")
    assert out.endswith(f"not filled: RuntimeError: the filling step left nothing usable ({said})"), out


def test_nothing_npm_writes_reaches_the_log(cache, capsys):
    """An address with sign-in details, in every place npm has for text, and where its code would be."""
    secret = "https://ana:s3cret-word@registry.example.com/some-server"
    _npm_that_fails(cache, 7, f"npm error code {secret}\nnpm error code E401 {secret}\nnpm error 401 Unauthorized - GET {secret}\n"
                              f"npm error code TOKENs3cret\nnpm error code TOKENABCDEF123\n{secret}\n")
    out = _not_filled(cache, capsys, "some-server")
    assert out.endswith("(npm exit 7, no known error code)"), out
    for word in ("ana", "s3cret", "registry.example.com", "Unauthorized", "TOKEN"):
        assert word not in out


def test_an_npm_that_does_not_end_is_said_as_that(cache, capsys, monkeypatch):
    monkeypatch.setattr(rs, "_CACHE_FILL_TIMEOUT", 0.5)
    _script(cache["bin"] / "npm", "import time\ntime.sleep(30)\n")
    assert _not_filled(cache, capsys, "some-server").endswith("(npm stopped after 0.5 s)")


def test_the_plugin_launcher_runs_the_runners_install(cache, tmp_path):
    _fake_npm(cache)
    ws = tmp_path / "ws"
    (ws / ".harness" / "plugins" / "p").mkdir(parents=True)
    servers = [{"name": "s", "plugin": "p", "command": "npx", "args": ["-y", "mcp-thing@2.0.0", "--flag"]}]
    out = rs._plugin_launchers(str(ws), servers)
    first = pathlib.Path(out[0]["command"]).read_text()
    assert "exec npx " in first
    _settled("npx/" + rs.hashlib.sha256(b"mcp-thing@2.0.0").hexdigest()[:24])
    out = rs._plugin_launchers(str(ws), servers)
    launcher = pathlib.Path(out[0]["command"]).read_text()
    assert "node_modules/.bin/mcp-thing" in launcher and out[0]["args"] == ["--flag"]


# ── real binaries (skipped unless named) ──────────────────────────────────────────────────────────────────────────

def _start_time(argv: list[str], home: pathlib.Path, env_extra: dict | None = None) -> float:
    t0 = time.monotonic()
    subprocess.run(argv, env={"PATH": os.environ["PATH"], "HOME": str(home), **(env_extra or {})},
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
    return time.monotonic() - t0


@pytest.mark.skipif(not os.environ.get("HR_TEST_OMP_BIN"), reason="HR_TEST_OMP_BIN names a real omp binary")
def test_real_omp_starts_from_the_runners_copy_of_its_addon(cache, capsys):
    os.symlink(os.environ["HR_TEST_OMP_BIN"], cache["bin"] / "omp")
    env = {"PATH": os.environ["PATH"]}
    rs._omp_natives_link(cache["tmp"] / "h0", env)
    for t in list(rs.threading.enumerate()):
        if t.name.startswith("cache-fill-"):
            t.join(300)
    before, after = [], []
    for i in range(3):
        before.append(_start_time([os.environ["HR_TEST_OMP_BIN"], "-p", "hi"], cache["tmp"] / f"fresh{i}"))
        home = cache["tmp"] / f"linked{i}"
        rs._omp_natives_link(home, env)
        assert os.path.islink(home / ".omp" / "natives")
        after.append(_start_time([os.environ["HR_TEST_OMP_BIN"], "-p", "hi"], home))
        assert os.path.islink(home / ".omp" / "natives")      # read through the link, nothing unpacked into HOME
    with capsys.disabled():
        print(f"\nomp start, fresh HOME: {[round(x, 2) for x in before]} s; "
              f"with the runner's addon: {[round(x, 2) for x in after]} s")
    assert sum(after) < sum(before)


@pytest.mark.skipif(os.environ.get("HR_TEST_NPX") != "1", reason="HR_TEST_NPX=1 fetches a package from npm")
def test_real_npx_server_starts_from_the_runners_install(cache, capsys):
    spec = "@modelcontextprotocol/server-filesystem@2025.8.21"
    assert rs._npx_from_cache(["-y", spec]) is None
    _settled("npx/" + rs.hashlib.sha256(spec.encode()).hexdigest()[:24], timeout=300)
    prog, _ = rs._npx_from_cache(["-y", spec])
    before = [_start_time(["npx", "-y", spec, "/tmp"], cache["tmp"] / f"fresh{i}",
                          {"npm_config_update_notifier": "false"}) for i in range(2)]
    after = [_start_time([prog, "/tmp"], cache["tmp"] / f"cached{i}") for i in range(2)]
    with capsys.disabled():
        print(f"\nnpx MCP server start, empty npm cache: {[round(x, 2) for x in before]} s; "
              f"from the runner's install: {[round(x, 2) for x in after]} s")
    assert sum(after) < sum(before)
