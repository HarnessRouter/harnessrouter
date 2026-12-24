"""The session write-wall (HR_SESSION_UIDS): what it changes when declared, and that it changes
nothing when it is not. The uid switch itself needs root and is exercised live on a self-hosted
box; these pin the parts a test process can reach."""
import errno
import os
import pathlib
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server  # noqa: E402


def test_wall_off_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    ws = tmp_path / "s1"
    ws.mkdir()
    assert server._session_uid(str(ws)) is None
    assert server._in_session(["git", "status"], str(ws)) == ["git", "status"]
    server._isolate_session(str(ws))          # a no-op, not an error, on a non-root test process
    assert (ws.stat().st_mode & 0o777) == 0o755 or (ws.stat().st_mode & 0o777) == 0o775


def test_session_uid_reads_the_directory_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_SESSION_UIDS", True)
    ws = tmp_path / "s2"
    ws.mkdir()
    # Owned by the test user: outside the session range, so "not isolated yet".
    assert server._session_uid(str(ws)) is None
    with pytest.raises(server.NoSessionUser):
        server._in_session(["git", "status"], str(ws))
    fake = server._SESSION_UID_BASE + 7
    real_stat = os.stat

    class St:
        st_uid = fake

    monkeypatch.setattr(server.os, "stat", lambda p, *a, **k: St() if str(p) == str(ws) else real_stat(p, *a, **k))
    assert server._session_uid(str(ws)) == fake
    monkeypatch.setattr(server, "_SETPRIV", sys.executable)        # any executable stands in for setpriv here
    sp = server._SETPRIV
    path = {"PATH": os.environ.get("PATH", "")}
    assert server._in_session(["git", "status"], str(ws), path) == [sp, f"--reuid={fake}", f"--regid={fake}", "--clear-groups", "--inh-caps=-all", "--", "git", "status"]
    # a turn that names an environment joins that environment's group, and only then
    gid = server.environments.GID_BASE + 3
    monkeypatch.setattr(server.environments, "reader_gid", lambda m: gid if m == "/env/studio" else None)
    assert server._in_session(["git"], str(ws), {**path, "HR_ENVIRONMENT": "/env/studio"}) == [sp, f"--reuid={fake}", f"--regid={fake}", f"--groups={gid}", "--inh-caps=-all", "--", "git"]
    assert server._in_session(["git"], str(ws), path)[3] == "--clear-groups"
    # a CLI that is not installed fails the spawn as Popen did, naming it, before anything starts
    with pytest.raises(FileNotFoundError) as e:
        server._in_session(["no-such-cli-xyz"], str(ws), path)
    assert e.value.errno == errno.ENOENT and e.value.filename == "no-such-cli-xyz"
    # without setpriv a session process does not start at all: never as root instead
    monkeypatch.setattr(server, "_SETPRIV", str(tmp_path / "missing-setpriv"))
    with pytest.raises(RuntimeError, match="setpriv"):
        server._in_session(["git"], str(ws), path)


def test_no_spawn_changes_the_uid_before_its_exec():
    """Every session process, and every environment build step, starts through setpriv (_in_session,
    _as_identity); Popen's user=/group=/extra_groups= are never used for one."""
    import re
    runner = Path(__file__).resolve().parents[1]
    src = (runner / "server.py").read_text()
    assert not re.search(r"\b(user|group|extra_groups)\s*=\s*(uid|gid|fake|_session)", src)
    assert "_as_session(" not in src
    # environments.py's build steps: the same, through _as_identity
    env_src = (runner / "environments.py").read_text()
    assert not re.search(r"subprocess\.(run|Popen)\([^)]*\b(user|group|extra_groups)\s*=", env_src, re.S)
    assert "**run_as" not in env_src and "**(run_as" not in env_src
    assert not re.search(r"\b(user|group)\s*=\s*gid\b", env_src)


@pytest.mark.parametrize("name,stripped", [
    ("HARNESS_INTERNAL_KEY", True), ("HR_AUTH_PASSWORD", True), ("HR_AUTH_USER", True),
    ("HR_SECRET_KEY", True), ("HR_SESSION_KEY", True), ("OPENAI_API_KEY", True),
    ("AWS_SECRET_ACCESS_KEY", True), ("GITHUB_TOKEN", True), ("DB_PASSWORD", True),
    ("PATH", False), ("HOME", False), ("HR_DSH_PYTHON", False), ("HR_PI_MCP_EXT", False),
    ("NODE_PATH", False), ("HERMES_DISABLE_LAZY_INSTALLS", False), ("OFFICECLI_RESIDENT_FLUSH", False),
    ("HARNESS_WORKSPACE", False), ("HR_BACKENDS", False),
    ("FOO_KEY", True), ("DB_PASS", True), ("SMTP_PASSWORD", True), ("SMTP_PWD", True), ("SENTRY_DSN", True),
    ("SERVICE_CREDENTIALS", True), ("GPG_KEY", True),
    ("OLDPWD", False), ("HR_MEMORY_RELAY_KEYS", False), ("HR_INTERNAL_KEY_FILE", False), ("HR_AIDER_HISTORY_TOKENS", False),
])
def test_child_env_strips_secrets_and_keeps_the_runtime(monkeypatch, name, stripped):
    monkeypatch.setenv(name, "v")
    assert (name not in server._child_env()) is stripped


@pytest.mark.parametrize("name,value,stripped", [
    ("DATABASE_URL", "postgres://app:s3cret@db:5432/app", True),
    ("REDIS_URL", "redis://:s3cret@cache:6379/0", True),
    ("HTTPS_PROXY", "http://user:pw@proxy:3128", False),      # agents need their proxy to reach anything
    ("https_proxy", "http://user:pw@proxy:3128", False),
    ("HOMEPAGE_URL", "https://example.com/a@b", False),       # an @ that is not a credential
    ("MIRROR_URL", "https://mirror.example/pypi", False),
])
def test_child_env_strips_urls_that_carry_a_password(monkeypatch, name, value, stripped):
    monkeypatch.setenv(name, value)
    assert (name not in server._child_env()) is stripped


def test_own_tree_only_reowns_the_listed_owners_and_never_hard_links(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    (root / "sub").mkdir(parents=True)
    (root / "a.txt").write_text("a")
    (root / "sub" / "b.txt").write_text("b")
    (root / "sample").write_text("x")
    os.link(root / "sample", root / "link2")            # nlink == 2 on both names
    os.symlink("/etc/hostname", root / "sym")
    calls: list[tuple[str, int, int]] = []

    def chown(p, u, g, *, dir_fd=None, follow_symlinks=True):
        assert dir_fd is not None and follow_symlinks is False      # by directory descriptor, never through a link
        calls.append((os.path.basename(p), u, g))
    monkeypatch.setattr(server.os, "chown", chown)
    me = os.getuid()
    server._own_tree(str(root), 31337, {me})
    names = {c[0] for c in calls}
    assert {"sub", "a.txt", "b.txt", "sym"} <= names
    assert "sample" not in names and "link2" not in names
    assert all(u == 31337 and g == 31337 for _, u, g in calls)
    calls.clear()
    # a uid nothing here belongs to: nothing moves. (Not root — the suite may itself run as root.)
    server._own_tree(str(root), 31337, {424242})
    assert calls == []


def test_runner_api_requires_the_internal_key_behind_the_wall(monkeypatch):
    monkeypatch.setattr(server, "_SESSION_UIDS", True)
    monkeypatch.setattr(server, "_INTERNAL_KEY", "k-test")
    c = TestClient(server.app)
    assert c.get("/healthz").status_code == 200
    assert c.get("/backends").status_code == 401
    assert c.get("/backends", headers={"x-harness-internal": "wrong"}).status_code == 401
    assert c.get("/backends", headers={"x-harness-internal": "k-test"}).status_code == 200


def test_runner_api_is_open_when_the_wall_is_off(monkeypatch):
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    monkeypatch.setattr(server, "_INTERNAL_KEY", "k-test")
    assert TestClient(server.app).get("/backends").status_code == 200


def test_turn_refuses_a_caller_chosen_cwd_behind_the_wall(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_SESSION_UIDS", True)
    monkeypatch.setattr(server, "_INTERNAL_KEY", "")
    c = TestClient(server.app)
    r = c.post("/turn?identifier=sA", json={"prompt": "x", "backend": "claude", "cwd": str(tmp_path)})
    assert r.status_code == 400
    assert "identifier" in r.text


def test_hermes_vision_auth_is_its_own_route(tmp_path, monkeypatch):
    """The model hermes asks about images is the one the gateway resolved, never the writing
    model; the credential rides the loopback relay (OpenAI-compatible) and the environment, and
    is not written into config.yaml (which is checkpointed with the workspace)."""
    import yaml
    env = {"HOME": str(tmp_path)}
    monkeypatch.setattr(server, "_hermes_relay_route",
                        lambda base, key, **kw: ("http://127.0.0.1:1/v1", "hr-relay-placeholder"))
    server._hermes_prepare_env("openai-api", server.Auth(api_key="k-chat", base_url="https://x/v1"),
                               str(tmp_path), env, model="qwen/qwen3.8-max",
                               vision_auth={"provider": "openai-api", "model": "gpt-5.4-mini",
                                            "base_url": "https://vision.example/v1", "api_key": "k-vision"})
    cfg = yaml.safe_load((tmp_path / ".hermes" / "config.yaml").read_text())
    assert cfg["model"]["default"] == "qwen/qwen3.8-max"            # writing model untouched
    v = cfg["auxiliary"]["vision"]
    assert v["model"] == "gpt-5.4-mini" and v["provider"] == "openai-api"
    assert v["base_url"] == "http://127.0.0.1:1/v1"                 # relay, not the endpoint
    assert v["key_env"] == "HR_VISION_API_KEY" and "api_key" not in v
    assert env["HR_VISION_API_KEY"] == "hr-relay-placeholder"       # placeholder, never the key
    assert "k-vision" not in (tmp_path / ".hermes" / "config.yaml").read_text()


def test_hermes_without_vision_auth_keeps_its_default(tmp_path):
    import yaml
    env = {"HOME": str(tmp_path)}
    server._hermes_prepare_env("anthropic", server.Auth(api_key="k"), str(tmp_path), env,
                               model="claude-sonnet-5", vision_auth=None)
    cfg = yaml.safe_load((tmp_path / ".hermes" / "config.yaml").read_text())
    assert "auxiliary" not in cfg


def test_a_skill_keeps_the_name_its_author_gave_it(tmp_path):
    """Kebab-case is the skill format's convention and the frontmatter's own name. The directory
    must agree with it; only path separators and traversal are removed."""
    assert server._skill_dir_name("test-skill") == "test-skill"
    assert server._skill_dir_name("Deck Style") == "Deck-Style"
    assert server._skill_dir_name("../escape") == "escape"
    assert server._skill_dir_name("a/b") == "a-b"
    assert server._skill_dir_name("") == "skill"
    server._write_skills(str(tmp_path), [{"name": "test-skill",
                                          "files": [{"path": "SKILL.md", "content": "---\nname: test-skill\n---\nRun test.py"},
                                                    {"path": "test.py", "content": "print('hi')"}]}], "codex")
    d = tmp_path / ".harness" / "home" / ".codex" / "skills" / "test-skill"   # where codex itself looks
    assert (d / "SKILL.md").exists() and (d / "test.py").read_text() == "print('hi')"


def test_the_agent_doc_says_a_skill_s_files_sit_beside_its_skill_md(tmp_path):
    """The failure this prevents: 'Run test.py' in a SKILL.md, and the agent runs it in the
    workspace root, where nothing is."""
    installed = server._write_skills(str(tmp_path), [{"name": "test-skill", "files": [
        {"path": "SKILL.md", "content": "---\nname: test-skill\ndescription: d\n---\nRun test.py"},
        {"path": "test.py", "content": "print('hi')"}]}], "codex")
    server._write_agent_doc(str(tmp_path), "codex", "", installed)
    doc = server._agent_doc_path(str(tmp_path), "codex").read_text()
    assert "relative to THAT SKILL'S FOLDER" in doc
    # the folder is absolute and complete: a bare filename in the skill is one join from working
    assert f"files in `{tmp_path}/.harness/home/.codex/skills/test-skill/`" in doc


def test_each_cli_gets_skills_where_its_own_loader_looks(tmp_path):
    sk = [{"name": "s", "files": [{"path": "SKILL.md", "content": "---\nname: s\n---\nx"}]}]
    for backend, where in (("codex", ".harness/home/.codex/skills/s/SKILL.md"),
                           ("hermes", ".harness/home/.hermes/skills/s/SKILL.md"),
                           ("pi", ".harness/home/.pi/agent/skills/s/SKILL.md"),
                           ("claude", ".harness/home/.claude/skills/s/SKILL.md"),
                           ("dsh", ".harness/skills/s/SKILL.md")):
        d = tmp_path / backend
        server._write_skills(str(d), sk, backend)
        assert (d / where).exists(), backend


def _turn_meets(monkeypatch, tmp_path, make_error):
    """server.turn with _start_turn answering make_error(the session's directory)."""
    ws = str(tmp_path / "hsess1")
    monkeypatch.setattr(server, "_ws", lambda identifier="": ws)

    def start(req, identifier=""):
        raise make_error(ws)
    monkeypatch.setattr(server, "_start_turn", start)
    return server.turn(server.TurnReq(prompt="x"), "hsess1")


@pytest.mark.parametrize("make_error", [
    lambda ws: PermissionError(errno.EACCES, "denied", f"{ws}/.harness/mcp.json"),
    lambda ws: IsADirectoryError(errno.EISDIR, "a directory", f"{ws}/.harness/mcp.json"),
    lambda ws: NotADirectoryError(errno.ENOTDIR, "not a directory", f"{ws}/.harness/home/x"),
    lambda ws: FileExistsError(errno.EEXIST, "exists", f"{ws}/.harness"),
    lambda ws: FileNotFoundError(errno.ENOENT, "gone", f"{ws}/.harness/mcp.json"),
    lambda ws: OSError(errno.ELOOP, "too many links", f"{ws}/.harness/mcp.json"),
    lambda ws: PermissionError(errno.EACCES, "denied", pathlib.Path(ws) / ".harness" / "mcp.json"),
])
def test_what_a_session_did_to_its_own_tree_is_a_verdict(monkeypatch, tmp_path, make_error):
    """No wait changes it, so it is no 5xx for the gateway to retry over minutes, and the person is told why."""
    with pytest.raises(HTTPException) as e:
        _turn_meets(monkeypatch, tmp_path, make_error)
    assert e.value.status_code == 409 and "Start a new task" in e.value.detail
    assert str(tmp_path) not in e.value.detail


@pytest.mark.parametrize("make_error", [
    lambda ws: OSError(errno.ENOSPC, "no space", f"{ws}/.harness/mcp.json"),      # may pass
    lambda ws: OSError(errno.EMFILE, "too many open files", f"{ws}/.harness/mcp.json"),
    lambda ws: PermissionError(errno.EACCES, "denied", "/app/runner/x"),          # not the session's to have done
    lambda ws: PermissionError(errno.EACCES, "denied", ws + "-another/x"),
    lambda ws: PermissionError(errno.EACCES, "denied"),
    lambda ws: PermissionError(errno.EACCES, "denied", 7),                        # a descriptor, no name
])
def test_anything_else_stays_the_failure_it_was(monkeypatch, tmp_path, make_error):
    with pytest.raises(OSError):
        _turn_meets(monkeypatch, tmp_path, make_error)


def test_the_runner_reads_its_key_from_the_file_and_fails_closed(tmp_path):
    """The entrypoint starts the runner with no secret in its environment and the key in a root-only file;
    a named file that is missing or empty stops the runner instead of leaving its routes keyless."""
    import subprocess
    key = tmp_path / "internal-key"
    key.write_text("k" * 64)
    os.chmod(key, 0o600)
    code = "import server; print(len(server._INTERNAL_KEY))"
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "/tmp"),
           "PYTHONPATH": str(Path(__file__).resolve().parents[1]), "HR_INTERNAL_KEY_FILE": str(key)}
    ok = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert ok.returncode == 0 and ok.stdout.strip().endswith("64"), ok.stderr[-400:]
    for bad in (tmp_path / "missing", tmp_path / "empty"):
        if bad.name == "empty":
            bad.write_text("")
        r = subprocess.run([sys.executable, "-c", code], env={**env, "HR_INTERNAL_KEY_FILE": str(bad)},
                           capture_output=True, text=True, timeout=120)
        assert r.returncode != 0 and "HR_INTERNAL_KEY_FILE" in r.stderr, (bad.name, r.stdout, r.stderr[-300:])
