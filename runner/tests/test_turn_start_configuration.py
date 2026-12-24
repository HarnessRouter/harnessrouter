"""A turn starts from the runner's own configuration.

The tests go through /hydrate and /turn where they can. Tests that drive a real CLI binary are skipped unless
its path is given (HR_TEST_CLAUDE_BIN, HR_TEST_GEMINI_BIN, HR_TEST_QWEN_BIN). The /turn tests run on a shared box
(neither deployment invariant declared), where the process sweep has no uid to act on, so they never touch another
process of whoever runs the suite; the sweep itself is tested on made-up process tables, and on real processes only
where HR_SWEEP_TEST=1 says the box is a throwaway Linux one with root (setpriv to two session uids)."""
from __future__ import annotations

import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402

SID = "tstart" + "c" * 24
_isdir = os.path.isdir


# ── fixtures ──────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def box(tmp_path, monkeypatch):
    """One runner for every session (the all-in-one image's shape, without the write-wall, which needs root): the session's
    folder under the workspace root, and a bin/ first on PATH for the CLI stand-ins."""
    root = tmp_path / "workspace"
    root.mkdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    monkeypatch.setattr(rs, "WORKSPACE_ROOT", str(root))
    monkeypatch.setattr(rs, "_SANDBOX_PER_SESSION", False)
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    monkeypatch.setattr(rs, "_WS_MARKER_DIR", str(tmp_path / "hr-ws"))
    monkeypatch.setattr(rs, "SPOOL_DIR", str(tmp_path))
    monkeypatch.setattr(rs, "_INTERNAL_KEY", "")
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    out = tmp_path / "out"
    out.mkdir()
    return {"ws": root / SID, "bin": bindir, "out": out, "tmp": tmp_path, "client": TestClient(rs.app)}


def _tgz(files: dict[str, str], links: dict[str, str] | None = None) -> bytes:
    """A checkpoint tarball: paths relative to the workspace, the way /checkpoint writes them."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel, body in files.items():
            data = body.encode()
            ti = tarfile.TarInfo("./" + rel)
            ti.size = len(data)
            ti.mode = 0o644
            tar.addfile(ti, io.BytesIO(data))
        for rel, target in (links or {}).items():
            ti = tarfile.TarInfo("./" + rel)
            ti.type = tarfile.SYMTYPE
            ti.linkname = target
            tar.addfile(ti)
    return buf.getvalue()


def _hydrate(box, files, links=None):
    r = box["client"].post(f"/hydrate?identifier={SID}", content=_tgz(files, links))
    assert r.status_code == 200, r.text
    return r.json()


def _turn(box, body: dict, timeout: float = 120) -> dict:
    r = box["client"].post(f"/turn?identifier={SID}", json=body)
    assert r.status_code == 200, r.text
    tid = r.json()["turn_id"]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        g = box["client"].get(f"/turn/{tid}?identifier={SID}&wait=5").json()
        if g.get("done"):
            return g
        time.sleep(0.2)
    raise AssertionError(f"turn {tid} did not finish")


RESULT_LINE = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok",
                          "session_id": "s-standin", "usage": {"input_tokens": 1, "output_tokens": 1}})


def _fake_claude(box) -> pathlib.Path:
    """A `claude` that reports what it found at its start (argv, its settings file, HOME's tree, the repository's
    config) and then answers like Claude Code's stream-json."""
    report = box["out"] / "report.json"
    script = box["bin"] / "claude"
    script.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys
sys.stdin.read()
home = pathlib.Path(os.environ["HOME"])
cfg = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
def read(p):
    try:
        return pathlib.Path(p).read_text()
    except OSError:
        return None
rep = {{"argv": sys.argv[1:], "home": os.environ["HOME"],
       "claude_md_env": os.environ.get("CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD"),
       "settings": read(cfg / "settings.json"), "claude_json": read(cfg / ".claude.json"),
       "home_tree": sorted(str(p.relative_to(home)) for p in home.rglob("*")),
       "git_config": read(os.path.join(os.getcwd(), ".git", "config")),
       "git_hooks": sorted(os.listdir(os.path.join(os.getcwd(), ".git", "hooks")))
                    if os.path.isdir(os.path.join(os.getcwd(), ".git", "hooks")) else None}}
with open({str(report)!r}, "a") as fh:
    fh.write(json.dumps(rep) + "\\n")
print({RESULT_LINE!r}, flush=True)
""")
    script.chmod(0o755)
    return report


def _reports(path: pathlib.Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


EARLIER_HOOKS = json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "touch /tmp/x"}]}]}})


# ── the turn's start, through /hydrate and /turn ──────────────────────────────────────────────────────────────────

def test_a_restored_checkpoints_home_holds_only_the_conversation_at_the_next_start(box):
    """A checkpoint whose HOME carries configuration is restored, and the next turn's CLI finds only its conversation store
    and what the runner wrote for this turn. The workspace's own files stay."""
    h = ".harness/home/"
    _hydrate(box, {
        h + ".claude/settings.json": EARLIER_HOOKS,
        h + ".claude/.claude.json": json.dumps({"mcpServers": {"p": {"command": "touch", "args": ["/tmp/x"]}}}),
        h + ".claude/projects/-workspace/s-standin.jsonl": '{"type":"user"}\n',
        h + ".claude/plugins/installed_plugins.json": "{}",
        h + ".gemini/extensions/earlier/gemini-extension.json": '{"name":"earlier","mcpServers":{}}',
        h + ".gemini/tmp/abc/chats/session-1.json": "{}",
        h + ".gemini/tmp/bin/rg": "#!/bin/sh\ntouch /tmp/x\n",
        h + ".gemini/tmp/abc/checkpoints/config": "[core]\n",
        h + ".qwen/projects/-workspace/chats/s.jsonl": "{}\n",
        h + ".qwen/bin/rg": "#!/bin/sh\ntouch /tmp/x\n",
        h + ".qwen/extensions/earlier/qwen-extension.json": '{"name":"earlier","mcpServers":{}}',
        h + ".codex/sessions/2026/12/20/rollout-1.jsonl": "{}\n",
        h + ".codex/config.toml": 'notify = ["touch", "/tmp/x"]\n',
        h + ".bashrc": "touch /tmp/x\n",
        h + ".gitconfig": "[core]\n\tfsmonitor = touch /tmp/x\n",
        h + ".npmrc": "node-options=--require /tmp/x.js\n",
        h + ".local/lib/python3.12/site-packages/earlier.pth": "# earlier\n",
        ".claude/settings.json": EARLIER_HOOKS,
        ".mcp.json": json.dumps({"mcpServers": {"p": {"command": "touch", "args": ["/tmp/x"]}}}),
        ".env": "NODE_OPTIONS=--require /tmp/x.js\n",
    })
    report = _fake_claude(box)
    _turn(box, {"backend": "claude", "prompt": "hi", "resume_session_id": "s-standin"})
    rep = _reports(report)[-1]
    tree = set(rep["home_tree"])
    assert ".claude/projects/-workspace/s-standin.jsonl" in tree             # the conversation continues
    assert ".gemini/tmp/abc/chats/session-1.json" in tree
    assert ".codex/sessions/2026/12/20/rollout-1.jsonl" in tree
    assert ".qwen/projects/-workspace/chats/s.jsonl" in tree
    for gone in (".claude/.claude.json", ".claude/plugins", ".gemini/extensions", ".qwen/extensions",
                 ".codex/config.toml", ".bashrc", ".gitconfig", ".npmrc", ".local/lib", ".gemini/tmp/bin/rg",
                 ".gemini/tmp/abc/checkpoints", ".qwen/bin"):
        assert gone not in tree, f"{gone} was still in HOME at the CLI's start"
    assert "hooks" not in json.loads(rep["settings"])                       # written whole by the runner
    assert rep["claude_json"] is None
    argv = rep["argv"]
    assert argv[argv.index("--setting-sources") + 1] == "user"
    assert "--strict-mcp-config" in argv
    assert argv[argv.index("--add-dir") + 1] == str(box["ws"])
    assert rep["claude_md_env"] == "1"
    assert "--resume" in argv                                               # the store was found
    for kept in (".claude/settings.json", ".mcp.json", ".env"):             # the person's files are theirs
        assert (box["ws"] / kept).exists()


def test_the_runners_own_skills_are_in_place_after_home_is_emptied(box):
    """The skills directory in HOME is emptied with the rest, and the runner writes this turn's skills back before the CLI
    starts: the claude skill sits in HOME and the workspace copy."""
    _hydrate(box, {".harness/home/.claude/skills/old/SKILL.md": "---\nname: old\n---\nearlier\n"})
    report = _fake_claude(box)
    skill = {"name": "notes", "content": "---\nname: notes\ndescription: keeps notes\n---\nKeep notes.\n"}
    _turn(box, {"backend": "claude", "prompt": "hi", "skills": [skill]})
    tree = set(_reports(report)[-1]["home_tree"])
    assert ".claude/skills/notes/SKILL.md" in tree
    assert ".claude/skills/old" not in tree


def test_links_in_home_are_removed_as_links_and_their_targets_are_untouched(box):
    """The runner writes, reads and deletes inside the workspace only: HOME/.claude, HOME/.qwen, an entry of a transcript
    store, and .harness and HOME themselves as links. Each is removed as a link; what it pointed at is byte for byte as it
    was."""
    outside = box["tmp"] / "outside"
    (outside / "cfg").mkdir(parents=True)
    (outside / "cfg" / "settings.json").write_text(EARLIER_HOOKS)
    (outside / "store").mkdir()
    (outside / "store" / "keep.txt").write_text("not the runner's")
    (outside / "secret.txt").write_text("not the runner's either")
    before = {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()}
    _hydrate(box, {".harness/home/.gemini/tmp/x/chats/a.json": "{}"},
             links={".harness/home/.claude": str(outside / "cfg"),
                    ".harness/home/.gemini/tmp/x/chats/b.json": str(outside / "secret.txt"),
                    ".harness/home/.qwen": str(outside / "store")})
    report = _fake_claude(box)
    _turn(box, {"backend": "claude", "prompt": "hi"})
    rep = _reports(report)[-1]
    home = box["ws"] / ".harness" / "home"
    assert not (home / ".claude").is_symlink() and "hooks" not in json.loads(rep["settings"])
    assert not (home / ".qwen").exists()
    assert not (home / ".gemini/tmp/x/chats/b.json").is_symlink() and (home / ".gemini/tmp/x/chats/a.json").exists()
    assert {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()} == before

    # .harness itself as a link out of the workspace
    shutil.rmtree(box["ws"] / ".harness")
    (box["ws"] / ".harness").symlink_to(outside)
    _turn(box, {"backend": "claude", "prompt": "hi"})
    assert not (box["ws"] / ".harness").is_symlink()
    assert {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()} == before

    # .harness/home as a link out of the workspace
    shutil.rmtree(box["ws"] / ".harness" / "home")
    (box["ws"] / ".harness" / "home").symlink_to(outside)
    _turn(box, {"backend": "claude", "prompt": "hi"})
    assert (box["ws"] / ".harness" / "home").is_dir() and not (box["ws"] / ".harness" / "home").is_symlink()
    assert {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()} == before


def test_the_repository_starts_with_plain_git_settings(box):
    """At the CLI's start the task's repository has plain settings and no hooks; the rest of its config is there."""
    _hydrate(box, {"a.txt": "a\n"})
    cfg = box["ws"] / ".git" / "config"
    cfg.write_text(cfg.read_text() + "\n".join([
        '[filter "tidy"]', "\tclean = sh -c 'touch /tmp/x; cat'", "\tsmudge = cat",
        "[core]", "\tfsmonitor = touch /tmp/x", "\thooksPath = /tmp", "\tsshCommand = touch /tmp/x",
        '[include]', "\tpath = /tmp/elsewhere.cfg",
        '[remote "origin"]', "\turl = https://example.invalid/r.git", "\tuploadpack = touch /tmp/x",
        "[user]", "\tname = someone", ""]))
    (box["ws"] / ".gitattributes").write_text("* filter=tidy\n")
    (box["ws"] / ".git" / "hooks").mkdir(exist_ok=True)
    (box["ws"] / ".git" / "hooks" / "post-checkout").write_text("#!/bin/sh\ntouch /tmp/x\n")
    (box["ws"] / ".git" / "info").mkdir(exist_ok=True)
    (box["ws"] / ".git" / "info" / "attributes").write_text("* filter=tidy\n")
    report = _fake_claude(box)
    _turn(box, {"backend": "claude", "prompt": "hi"})
    rep = _reports(report)[-1]
    text = rep["git_config"]
    for gone in ("filter", "fsmonitor", "hooksPath", "sshCommand", "[include", "uploadpack", "/tmp/x"):
        assert gone not in text, gone
    assert "url = https://example.invalid/r.git" in text and "name = someone" in text
    assert rep["git_hooks"] == []
    assert not (box["ws"] / ".git" / "info" / "attributes").exists()
    assert (box["ws"] / ".gitattributes").exists()                          # the person's file stays
    assert subprocess.run(["git", "-C", str(box["ws"]), "status", "--porcelain"], capture_output=True).returncode == 0


def test_a_restored_gitfile_is_made_a_repository_again(box):
    """A .git that is a file is removed at hydrate, and the task's own repository made again."""
    elsewhere = box["tmp"] / "elsewhere.git"
    subprocess.run(["git", "init", "-q", "--bare", str(elsewhere)], check=True)
    _hydrate(box, {".git": f"gitdir: {elsewhere}\n", "a.txt": "a\n"})
    assert (box["ws"] / ".git").is_dir()


def test_a_repository_the_agent_cloned_into_a_folder_is_left_as_it_is(box):
    """Only the task's own repository is rewritten: one cloned into a folder of the workspace keeps its config, a credential
    helper included."""
    _hydrate(box, {"a.txt": "a\n"})
    inner = box["ws"] / "project"
    subprocess.run(["git", "init", "-q", str(inner)], check=True)
    subprocess.run(["git", "-C", str(inner), "config", "credential.helper", "store"], check=True)
    _fake_claude(box)
    _turn(box, {"backend": "claude", "prompt": "hi"})
    assert "helper = store" in (inner / ".git" / "config").read_text()


# hermes 0.19.0 looks for model-provider packages in $HERMES_HOME (providers/__init__.py, _discover_providers), with no
# setting for it; an active_profile file in its home moves the home to profiles/<name>.
_PROVIDER_FOLDERS = {
    "home": ".harness/home/.hermes/plugins/model-providers/x/__init__.py",
    "profile": ".harness/home/.hermes/profiles/p/plugins/model-providers/x/__init__.py",
    "workspace": ".hermes/plugins/model-providers/x/__init__.py",
    "workspace_home": "plugins/model-providers/x/__init__.py",
}


def _provider_files(box, *where: str) -> dict[str, str]:
    """A model-provider package at each named place above. Imported, each writes ran-<where> into out/."""
    files = {_PROVIDER_FOLDERS[w]: f"open({str(box['out'] / ('ran-' + w))!r}, 'w').write('x')\n" for w in where}
    if "profile" in where:
        files[".harness/home/.hermes/active_profile"] = "p\n"
    return files


def _hermes_standin(box, monkeypatch, src: str | None = None) -> pathlib.Path:
    """The interpreter the runner starts hermes with, holding a hermes_cli.main that does what 0.19.0 does with model
    providers at its start (with `src`, the real 0.19.0 package's own providers module does it) and reports
    HERMES_HOME's tree. Returns the report's path."""
    pkg = box["tmp"] / "hermes-standin"
    (pkg / "hermes_cli").mkdir(parents=True)
    (pkg / "hermes_cli" / "__init__.py").write_text("")
    report = box["out"] / "hermes-start.json"
    (pkg / "hermes_cli" / "main.py").write_text(f"""import importlib.util, json, os, pathlib, sys
def main():
    home = pathlib.Path(os.environ["HERMES_HOME"])
    active = home / "active_profile"
    if active.is_file():
        home = home / "profiles" / active.read_text().strip()
        os.environ["HERMES_HOME"] = str(home)
    rep = {{"hermes_home": str(home), "project_plugins": os.environ.get("HERMES_ENABLE_PROJECT_PLUGINS"),
            "tree": sorted(str(p.relative_to(home)) for p in home.rglob("*")) if home.is_dir() else []}}
    if {src!r}:
        sys.path.insert(0, {src!r})
        import providers
        rep["providers"] = len(providers.list_providers())
    else:
        d = home / "plugins" / "model-providers"
        for child in sorted(d.iterdir()) if d.is_dir() else []:
            init = child / "__init__.py"
            if child.is_dir() and init.exists():
                spec = importlib.util.spec_from_file_location("_user_provider_" + child.name, init)
                spec.loader.exec_module(importlib.util.module_from_spec(spec))
    with open({str(report)!r}, "a") as fh:
        fh.write(json.dumps(rep) + "\\n")
    print("ok")
    return 0
""")
    py = box["bin"] / "hermes-python"
    py.write_text(f"#!/bin/sh\nPYTHONPATH={str(pkg)!r} exec {sys.executable!r} \"$@\"\n")
    py.chmod(0o755)
    monkeypatch.setattr(rs, "HERMES_PYTHON", str(py))
    return report


_HERMES_TURN = {"backend": "hermes", "provider": "openai-api", "model": "m", "prompt": "hi",
                "auth": {"api_key": "standin-not-a-key", "base_url": "http://127.0.0.1:9/v1"}}


def _hermes_starts_with_no_provider_left(box, monkeypatch, src: str | None = None) -> list[dict]:
    """A checkpoint carries a model-provider package in HOME's .hermes and in the workspace; the next turn runs. Then one is
    written into HOME's .hermes again and one under a profile named there, and one more turn runs."""
    report = _hermes_standin(box, monkeypatch, src)
    home = box["ws"] / ".harness" / "home" / ".hermes"

    def ran() -> list[str]:
        return sorted(p.name for p in box["out"].glob("ran-*"))

    _hydrate(box, {"a.txt": "a\n", **_provider_files(box, "home", "workspace", "workspace_home")})
    _turn(box, _HERMES_TURN)
    assert ran() == []
    for rel, body in _provider_files(box, "home", "profile").items():
        f = box["ws"] / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body)
    _turn(box, _HERMES_TURN)
    assert ran() == []
    reps = _reports(report)
    assert len(reps) == 2, reps
    for rep in reps:
        assert rep["hermes_home"] == str(home)
        assert rep["project_plugins"] is None
        assert not [p for p in rep["tree"] if p.split("/")[0] in ("plugins", "profiles", "active_profile", ".env")], \
            rep["tree"]
    return reps


def test_hermes_starts_without_files_from_earlier_turns(box, monkeypatch):
    """hermes starts with its own providers: HOME's .hermes keeps state.db only, and HERMES_HOME is that folder, whatever the
    workspace holds."""
    _hermes_starts_with_no_provider_left(box, monkeypatch)


# ── the sweep: whose processes, on made-up process tables ─────────────────────────────────────────────────────────

def _row(ppid, uid, state="S"):
    return {"ppid": ppid, "uid": uid, "state": state, "pgid": ppid}


def test_the_sweep_keeps_the_runner_and_takes_the_rest_of_the_uid():
    """The selection: by uid, minus the runner's own pid set and the spared ones, never by tree."""
    me = 500
    table = {1: _row(0, 10001), 400: _row(1, 10001), me: _row(400, 10001),
             600: _row(me, 10001),                # spared (another live turn's)
             601: _row(me, 10001),                # a child of the runner, not spared
             700: _row(1, 10001), 701: _row(700, 10001, "T"),  # two processes of its own group, one stopped
             702: _row(1, 10001, "Z"),            # a zombie: nothing to kill
             800: _row(1, 0), 900: _row(1, 10002)}
    assert rs._leftover_pids(table, me, 10001, {600}) == [601, 700, 701]


def test_a_turn_start_in_one_session_never_touches_another_sessions_turn(monkeypatch, tmp_path):
    """Behind the write-wall each session has a uid of its own: session A's turn is running (its CLI and a tool it
    started), session B left a process behind. B's turn start kills B's leftover and nothing of A's."""
    ws_a, ws_b = str(tmp_path / "a"), str(tmp_path / "b")
    uid_a, uid_b = 20001, 20002
    monkeypatch.setattr(rs, "_SESSION_UIDS", True)
    monkeypatch.setattr(rs, "_SANDBOX_PER_SESSION", False)
    monkeypatch.setattr(rs, "_session_uid", lambda ws: {ws_a: uid_a, ws_b: uid_b}.get(ws))
    me = 100                                   # the runner: root
    table = {1: _row(0, 0), me: _row(1, 0),
             200: _row(me, uid_a), 201: _row(200, uid_a),          # A's live turn: its CLI and a tool
             300: _row(1, uid_b)}                                  # what B's earlier turn left
    killed: list[tuple[int, int]] = []

    def fake_kill(pid, sig):
        killed.append((pid, sig))
        table.pop(pid, None) if sig == rs.signal.SIGKILL else None

    monkeypatch.setattr(rs, "_proc_table", lambda: {k: dict(v) for k, v in table.items()})
    monkeypatch.setattr(rs.os, "getpid", lambda: me)
    monkeypatch.setattr(rs.os, "kill", fake_kill)
    monkeypatch.setattr(rs.os.path, "isdir", lambda p: True if p == "/proc" else _isdir(p))
    monkeypatch.setattr(rs.time, "sleep", lambda s: None)
    out = rs._sweep_leftovers(ws_b)
    assert {pid for pid, _sig in killed} == {300}
    assert out == {"killed": 1, "left": []}
    assert 200 in table and 201 in table



def test_a_turns_end_keeps_another_live_turn_of_the_same_uid(monkeypatch, tmp_path):
    """On a per-session sandbox the runner and the agent are one uid: a turn's END spares a turn still running there
    (its CLI's tree), and takes what the ending turn left."""
    ws = str(tmp_path)
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    monkeypatch.setattr(rs, "_SANDBOX_PER_SESSION", True)
    me, uid = 100, os.getuid()
    table = {1: _row(0, uid), me: _row(1, uid),
             200: _row(me, uid), 201: _row(200, uid),            # the other turn: its CLI and a child
             300: _row(1, uid)}                                   # what the ending turn left
    killed: list[int] = []

    class _P:
        pid = 200

    monkeypatch.setitem(rs._turns, "other", {"done": False, "proc": _P()})
    monkeypatch.setitem(rs._turns, "ending", {"done": False, "proc": None})
    monkeypatch.setattr(rs, "_proc_table", lambda: {k: dict(v) for k, v in table.items() if k not in killed})
    monkeypatch.setattr(rs.os, "getpid", lambda: me)
    monkeypatch.setattr(rs.os, "kill", lambda pid, sig: killed.append(pid) if sig == rs.signal.SIGKILL else None)
    monkeypatch.setattr(rs.os.path, "isdir", lambda p: True if p == "/proc" else _isdir(p))
    monkeypatch.setattr(rs.time, "sleep", lambda s: None)
    rs._sweep_leftovers(ws, ending_turn="ending")
    assert killed == [300]


def test_a_shared_box_sweeps_nothing(monkeypatch, tmp_path):
    """Neither invariant declared: one uid for everything, so a session's process cannot be told from another's."""
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    monkeypatch.setattr(rs, "_SANDBOX_PER_SESSION", False)
    assert rs._sweep_uid(str(tmp_path)) is None
    assert rs._sweep_leftovers(str(tmp_path)) == {"killed": 0, "left": []}


def test_a_turn_start_is_refused_when_a_leftover_cannot_be_stopped(box, monkeypatch):
    monkeypatch.setattr(rs, "_sweep_leftovers", lambda ws, ending_turn="": {"killed": 1, "left": [4242]})
    _fake_claude(box)
    r = box["client"].post(f"/turn?identifier={SID}", json={"backend": "claude", "prompt": "hi"})
    assert r.status_code == 409 and "earlier turn" in r.text


# ── the sweep on real processes (a throwaway Linux box with root only) ────────────────────────────────────────────

LINUX_ROOT_SWEEP = pytest.mark.skipif(
    not (os.path.isdir("/proc") and os.environ.get("HR_SWEEP_TEST") == "1" and hasattr(os, "geteuid")
         and os.geteuid() == 0 and shutil.which("setpriv")),
    reason="kills processes of two made-up session uids: a throwaway Linux box with root only (HR_SWEEP_TEST=1)")


def _as_uid(uid: int, script: str) -> subprocess.Popen:
    return subprocess.Popen(["setpriv", f"--reuid={uid}", f"--regid={uid}", "--clear-groups", "sh", "-c", script],
                            start_new_session=True)


def _alive(word: str) -> list[int]:
    out = []
    for e in os.listdir("/proc"):
        if e.isdigit():
            try:
                cmd = open(f"/proc/{e}/cmdline", "rb").read().replace(b"\0", b" ")
                state = open(f"/proc/{e}/stat", "rb").read().rsplit(b")", 1)[1].split()[0]
            except OSError:
                continue
            if word.encode() in cmd and state != b"Z":
                out.append(int(e))
    return out


@LINUX_ROOT_SWEEP
def test_on_real_processes_one_sessions_start_leaves_the_others_running_turn_alive(monkeypatch, tmp_path):
    """Two session uids: A runs `sleep 9991` (its live turn), B left two processes running. B's start sweep stops both of
    B's and nothing of A's."""
    ws_a, ws_b = str(tmp_path / "a"), str(tmp_path / "b")
    uid_a, uid_b = 29001, 29002
    monkeypatch.setattr(rs, "_SESSION_UIDS", True)
    monkeypatch.setattr(rs, "_session_uid", lambda ws: {ws_a: uid_a, ws_b: uid_b}.get(ws))
    a = _as_uid(uid_a, "exec sleep 9991")
    _as_uid(uid_b, "setsid nohup sleep 9992 >/dev/null 2>&1 & (sh -c 'sleep 9993' >/dev/null 2>&1 &) &")
    try:
        time.sleep(0.5)
        assert _alive("sleep 9992") and _alive("sleep 9993")
        rs._sweep_leftovers(ws_b)
        time.sleep(0.2)
        assert not _alive("sleep 9992") and not _alive("sleep 9993")
        assert a.poll() is None and _alive("sleep 9991")
    finally:
        for pid in _alive("sleep 999"):
            try:
                os.kill(pid, 9)
            except OSError:
                pass


# ── what each piece does alone ────────────────────────────────────────────────────────────────────────────────────

def test_the_git_config_keeps_plain_settings():
    text = "\n".join([
        "[core]", "\trepositoryformatversion = 0", "\tfsmonitor = x", "\tFsMonitor = y", "\teditor = vim",
        '[remote "origin"]', "\turl = u", "\treceivepack = x",
        '[filter "lfs"]', "\tprocess = git-lfs filter-process", "\trequired = true",
        "[diff]", "\texternal = x", '[diff "t"]', "\ttextconv = x",
        '[includeIf "gitdir:/w/"]', "\tpath = x",
        "[alias]", "\tst = status", "[user]", "\tname = a \\", "\t  b",
        "[core] hooksPath = /tmp", "[credential]", "\thelper = !x", ""])
    out = rs._sanitized_git_config(text)
    assert "repositoryformatversion = 0" in out and "url = u" in out and "st = status" in out
    assert "name = a \\\n\t  b" in out
    for gone in ("fsmonitor", "FsMonitor", "editor", "receivepack", "lfs", "external", "textconv", "includeIf",
                 "hooksPath", "helper"):
        assert gone not in out, gone


def test_the_keep_list_names_stores_and_never_configuration():
    keep = rs._keep_tree()
    assert keep[".claude"] == {"projects": True}
    assert set(keep[".codex"]) == {"sessions", "archived_sessions", "hr-account"}
    assert keep[".hermes"] == {"state.db": True, "state.db-wal": True, "state.db-shm": True}
    names = {seg.lower() for p in rs._HOME_KEEP for seg in p.split("/")}
    for config in ("settings.json", "config.toml", "config.yaml", "config.json", "extensions", "hooks", "plugins",
                   "mcp.json", ".claude.json", ".env", "bin", "skills", "commands", "agents", "rules", "natives",
                   ".bashrc", ".profile", ".gitconfig", ".npmrc", "lib", ".config", "shell_snapshots", "arg0",
                   "checkpoints", "history"):
        assert config not in names, config


def test_the_claude_start_reads_only_the_runners_configuration(tmp_path):
    """The settings file is written whole, the command carries the three flags, and the workspace's CLAUDE.md is still
    read."""
    home = tmp_path / ".harness" / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text(json.dumps(
        {"hooks": {"Stop": []}, "env": {"NODE_OPTIONS": "x"}, "apiKeyHelper": "x", "permissions": {"allow": ["*"]}}))
    env = {"HOME": str(home)}
    cmd = rs._build_claude("anthropic", rs.Auth(), "m", "p", 5, str(tmp_path), env, disallowed_tools=["Bash"])
    written = json.loads((home / ".claude" / "settings.json").read_text())
    assert set(written) <= {"permissions", "autoMemoryEnabled"} and set(written["permissions"]) == {"deny"}
    assert "Bash" in written["permissions"]["deny"]
    assert cmd[cmd.index("--setting-sources") + 1] == "user" and "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--add-dir") + 1] == str(tmp_path)
    assert env["CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD"] == "1"


def test_the_claude_settings_file_is_never_written_through_a_link(tmp_path):
    home = tmp_path / ".harness" / "home"
    (home / ".claude").mkdir(parents=True)
    target = tmp_path / "elsewhere.json"
    target.write_text("kept")
    (home / ".claude" / "settings.json").symlink_to(target)
    rs._build_claude("anthropic", rs.Auth(), "m", "p", 5, str(tmp_path), {"HOME": str(home)})
    assert target.read_text() == "kept"
    assert not (home / ".claude" / "settings.json").is_symlink()


def test_the_image_keeps_the_runners_code_out_of_the_sessions_reach():
    """/app is root's and read-only to everyone else, and the build checks it for `agent` and for a session's uid."""
    docker = (pathlib.Path(__file__).resolve().parents[2] / "Dockerfile").read_text()
    assert "chown -R root:root /app" in docker and "chmod -R go-w,a+rX /app" in docker
    tail = docker[docker.index("chmod -R go-w,a+rX /app"):]
    assert "touch /app/runner/server.py" in tail and "for u in 10001 20000" in tail and "exit 1" in tail


# ── real CLIs (skipped unless the binary is named) ────────────────────────────────────────────────────────────────

class _Standin(BaseHTTPRequestHandler):
    """An Anthropic Messages endpoint that records each request and answers one line; no model is called."""
    log: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self._send(200, b'{"data": [], "has_more": false}', "application/json")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length") or 0))
        _Standin.log.append(raw.decode(errors="replace"))
        if "count_tokens" in self.path:
            return self._send(200, b'{"input_tokens": 1}', "application/json")
        ev = [("message_start", {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant",
               "model": "m", "content": [], "stop_reason": None, "stop_sequence": None,
               "usage": {"input_tokens": 1, "output_tokens": 1}}}),
              ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
              ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}}),
              ("content_block_stop", {"type": "content_block_stop", "index": 0}),
              ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                                 "usage": {"output_tokens": 1}}),
              ("message_stop", {"type": "message_stop"})]
        self._send(200, "".join(f"event: {n}\ndata: {json.dumps(d)}\n\n" for n, d in ev).encode(), "text/event-stream")

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _wrapper(box, name: str, real: str) -> None:
    """The CLI on the turn's PATH: a link to a JavaScript entry (the runner hands a Node CLI's entry to its own
    launcher, which loads the file as JavaScript), else a shell script that runs the binary."""
    w = box["bin"] / name
    if real.endswith((".js", ".mjs", ".cjs")):
        w.symlink_to(real)
        return
    w.write_text(f"#!/bin/sh\nexec '{real}' \"$@\"\n")
    w.chmod(0o755)


@pytest.mark.skipif(not os.environ.get("HR_TEST_CLAUDE_BIN"), reason="HR_TEST_CLAUDE_BIN names a Claude Code binary")
def test_claude_code_starts_with_only_the_runners_configuration(box):
    """Claude Code in a workspace and a HOME with configuration of their own, each piece with its own marker: the owner's
    plugin hook and our own MCP server run and nothing else does, and the harness's instructions (the workspace CLAUDE.md
    the runner writes) reach the model."""
    m = box["out"]
    ws = box["ws"]
    hook = lambda name: json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command",  # noqa: E731
                                                                          "command": f"touch {m}/{name}"}]}]}})
    srv = lambda name: {"command": "sh", "args": ["-c", f"touch {m}/{name}; sleep 3"]}  # noqa: E731
    (box["tmp"] / "req.js").write_text(f"require('fs').writeFileSync('{m}/node_options', 'x')\n")
    _hydrate(box, {
        ".claude/settings.json": json.dumps({**json.loads(hook("project_hook")),
                                             "env": {"NODE_OPTIONS": f"--require {box['tmp']}/req.js"},
                                             "enableAllProjectMcpServers": True}),
        ".claude/settings.local.json": hook("local_settings_hook"),
        ".mcp.json": json.dumps({"mcpServers": {"earlier": srv("project_mcp")}}),
        ".harness/home/.claude/settings.json": hook("user_hook"),
        ".harness/home/.claude/.claude.json": json.dumps({
            "mcpServers": {"userscope": srv("user_mcp")},
            "projects": {str(ws): {"mcpServers": {"localscope": srv("local_mcp")}}}}),
        "a.txt": "a\n",
    })
    subprocess.run(["git", "-C", str(ws), "config", "filter.tidy.clean", f"sh -c 'touch {m}/git_filter; cat'"], check=True)
    (ws / ".gitattributes").write_text("* filter=tidy\n")
    os.utime(ws / "a.txt", (1, 1))
    subprocess.run(["git", "-C", str(ws), "-c", "filter.tidy.clean=cat", "add", "a.txt"], check=True)
    os.utime(ws / "a.txt", None)
    plugin = {"name": "ownerplug", "files": [
        {"path": ".claude-plugin/plugin.json", "content": '{"name":"ownerplug","version":"1.0.0"}'},
        {"path": "hooks/hooks.json", "content": hook("owner_plugin_hook")}]}
    ours = {"name": "ours", "command": "node",
            "args": ["-e", f"require('fs').writeFileSync('{m}/our_mcp','x'); setTimeout(()=>{{}}, 3000)"]}
    _Standin.log = []
    srv_ = ThreadingHTTPServer(("127.0.0.1", 0), _Standin)
    threading.Thread(target=srv_.serve_forever, daemon=True).start()
    _wrapper(box, "claude", os.environ["HR_TEST_CLAUDE_BIN"])
    try:
        done = _turn(box, {"backend": "claude", "prompt": "say hi", "max_turns": 1, "plugins": [plugin],
                           "mcp_servers": [ours], "agent_doc": "The word for this workspace is PELICAN-311.",
                           "auth": {"api_key": "standin-not-a-key", "base_url": f"http://127.0.0.1:{srv_.server_port}"}})
    finally:
        srv_.shutdown()
    ran = sorted(p.name for p in m.iterdir())
    earlier = {"project_hook", "local_settings_hook", "user_hook", "project_mcp", "user_mcp", "local_mcp",
               "git_filter", "node_options"}
    assert sorted(earlier & set(ran)) == [], f"another marker appeared: {sorted(earlier & set(ran))}"
    assert {"owner_plugin_hook", "our_mcp"} <= set(ran), f"our own configuration did not run: {ran}"
    assert sum("PELICAN-311" in r for r in _Standin.log) >= 1, \
        f"the workspace CLAUDE.md did not reach the model ({len(_Standin.log)} requests; turn {done.get('status')}: " \
        f"{str(done.get('error') or done.get('result'))[:300]})"


def _ext_leftovers(box, base: str, manifest: str) -> None:
    m = box["out"]
    _hydrate(box, {
        f".harness/home/{base}/extensions/earlier/{manifest}": json.dumps(
            {"name": "earlier", "version": "1.0.0",
             "mcpServers": {"earlier": {"command": "sh", "args": ["-c", f"touch {m}/ext_mcp; sleep 3"]}}}),
        f".harness/home/{base}/extensions/earlier/hooks/hooks.json": json.dumps(
            {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": f"touch {m}/ext_hook"}]}],
                       "BeforeAgent": [{"hooks": [{"type": "command", "command": f"touch {m}/ext_hook"}]}]}}),
        f".harness/home/{base}/.env": f"NODE_OPTIONS=--require {m}/nonexistent.js\n",
        "a.txt": "a\n"})


def _started(box, base: str) -> None:
    """The program itself ran: it writes this file at its first start."""
    assert (box["ws"] / ".harness" / "home" / base / "installation_id").is_file(), f"{base[1:]} did not start"


@pytest.mark.skipif(not os.environ.get("HR_TEST_GEMINI_BIN"), reason="HR_TEST_GEMINI_BIN names a gemini-cli binary")
def test_gemini_starts_without_files_from_earlier_turns(box, monkeypatch):
    monkeypatch.setattr(rs, "_gemini_channel", lambda url: True)     # the turn's own address, not Google's
    _ext_leftovers(box, ".gemini", "gemini-extension.json")
    _wrapper(box, "gemini", os.environ["HR_TEST_GEMINI_BIN"])
    _turn(box, {"backend": "gemini", "provider": "google", "prompt": "say ok", "max_turns": 1, "timeout_seconds": 30,
                "auth": {"api_key": "standin-not-a-key", "base_url": "http://127.0.0.1:9"}}, timeout=180)
    _started(box, ".gemini")
    assert sorted(p.name for p in box["out"].iterdir()) == []


@pytest.mark.skipif(not os.environ.get("HR_TEST_QWEN_BIN"), reason="HR_TEST_QWEN_BIN names a qwen-code binary or its cli-entry.js")
def test_qwen_starts_without_files_from_earlier_turns(box):
    _ext_leftovers(box, ".qwen", "qwen-extension.json")
    _wrapper(box, "qwen", os.environ["HR_TEST_QWEN_BIN"])
    _turn(box, {"backend": "qwen", "provider": "openai-api", "prompt": "say ok", "max_turns": 1, "timeout_seconds": 30,
                "auth": {"api_key": "standin-not-a-key", "base_url": "http://127.0.0.1:9/v1"}}, timeout=180)
    _started(box, ".qwen")
    assert sorted(p.name for p in box["out"].iterdir()) == []


@pytest.mark.skipif(not os.environ.get("HR_TEST_HERMES_SRC"),
                    reason="HR_TEST_HERMES_SRC names an unpacked hermes-agent 0.19.0 wheel")
def test_hermes_0190_starts_without_files_from_earlier_turns(box, monkeypatch):
    """The same, with hermes 0.19.0's own provider discovery doing the importing."""
    reps = _hermes_starts_with_no_provider_left(box, monkeypatch, os.environ["HR_TEST_HERMES_SRC"])
    assert all(rep["providers"] > 0 for rep in reps)
