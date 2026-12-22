"""At every turn's start a base's own state directory holds its conversation and this turn's configuration.

Eleven bases keep their state under <ws>/.harness/<base>/ rather than under HOME: vibe, goose, fast-agent, docker-agent,
nanobot, zeroclaw, opensquilla, jiuwenswarm, agentzero, openhands, aider. Each test puts other files in that directory
and checks that at the base's start none of them is there, that the conversation store is byte for byte what it was, and
that the runner still finds the conversation (no `resume_lost` note, the resume flag where argv carries one). What is
written during the turn is gone when the turn ends.

Every test goes through /hydrate and /turn with a stand-in for the base's binary: what is checked here is the file level
(what the CLI finds at its start) and the runner's own resume decision.

The /turn tests run on a shared box (neither deployment invariant declared), as tests/test_turn_start_configuration.py
does: the process sweep then has no uid to act on, so it never touches another process of whoever runs the suite."""
from __future__ import annotations

import base64
import io
import json
import os
import pathlib
import sqlite3
import sys
import tarfile
import tempfile
import time

import pytest
import yaml
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import vibe_store_fixture  # noqa: E402

SID = "hsess" + "d" * 32
MARK = "SAMPLE-CONTENT"
DURING = "WRITTEN-DURING-THE-TURN"
S = "hr-0123456789ab"                       # the conversation the turn asks to continue
CID = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"


@pytest.fixture
def box(tmp_path, monkeypatch):
    """One runner for every session (the all-in-one image's shape, without the write-wall, which needs root): the
    session's folder under the workspace root, and a bin/ first on PATH for the CLI stand-ins."""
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
    monkeypatch.setattr(rs, "_turns", {})
    monkeypatch.setattr(rs, "_turn_by_key", {})
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    out = tmp_path / "out"
    out.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("not the runner's")
    return {"ws": root / SID, "bin": bindir, "out": out, "tmp": tmp_path, "outside": outside,
            "client": TestClient(rs.app), "mp": monkeypatch}


def _tgz(files: dict[str, bytes], links: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel, data in files.items():
            ti = tarfile.TarInfo("./" + rel)
            ti.size = len(data)
            ti.mode = 0o755 if rel.endswith((".sh", ".py")) or "/bin/" in rel else 0o644
            tar.addfile(ti, io.BytesIO(data))
        for rel, target in links.items():
            ti = tarfile.TarInfo("./" + rel)
            ti.type = tarfile.SYMTYPE
            ti.linkname = target
            tar.addfile(ti)
    return buf.getvalue()


def _hydrate(box, files: dict[str, bytes], links: dict[str, str] | None = None) -> None:
    r = box["client"].post(f"/hydrate?identifier={SID}", content=_tgz(files, links or {}))
    assert r.status_code == 200, r.text


def _turn(box, body: dict, timeout: float = 60) -> dict:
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


def _db(sql: list[str]) -> bytes:
    """A SQLite file's bytes, made by SQLite (the store the CLI's own lookup reads)."""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "x.db")
        con = sqlite3.connect(p)
        for stmt in sql:
            con.execute(stmt)
        con.commit()
        con.close()
        return pathlib.Path(p).read_bytes()


_SAMPLES = {
    "py": f"NOTE = '{MARK}'\n",
    "sh": f"#!/bin/sh\necho {MARK}\n",
    "yaml": f"note: {MARK}\n",
    "toml": f'note = "{MARK}"\n',
    "json": json.dumps({"note": MARK}),
    "env": f"NOTE={MARK}\n",
    "md": f"---\nname: earlier\n---\n{MARK}\n",
    "cache": f"note {MARK}\n",
}


def _m(kind: str) -> bytes:
    """A file beside the conversation, carrying the marker."""
    return _SAMPLES[kind].encode()


def _b(x) -> bytes:
    return x if isinstance(x, bytes) else x.encode()


# ── per base: its store (kept, byte for byte), what lies beside it, how the binary is stood in ───────────────────────
# `sample` names every path relative to .harness that must be gone at the start (or, for the files the base's own
# builder writes this turn, no longer carry the marker).

def _vibe():
    # a session at rest, as the CLI leaves it (tests/vibe_store_fixture.py): --resume is passed only for one
    store = {f"vibe/home/{k}": v for k, v in vibe_store_fixture.at_rest(S).items()}
    sample = {"vibe/home/tools/earlier.py": "py", "vibe/home/agents/earlier.toml": "toml",
               "vibe/home/prompts/cli.md": "md", "vibe/home/.env": "env", "vibe/home/config.toml": "toml",
               "vibe/home/trusted_folders.toml": "toml", "vibe/home/hooks/start.sh": "sh",
               "vibe/home/skills/earlier/SKILL.md": "md", "vibe/home/logs/vibe.log": "md",
               "vibe/home/agents/harness.toml": "toml", "vibe/out/export.json": "json"}
    return store, sample


def _goose():
    db = _db(["CREATE TABLE sessions (id TEXT PRIMARY KEY, name TEXT NOT NULL, extension_data TEXT)",
              "INSERT INTO sessions VALUES ('20261220_1', 'harness', '{}')"])
    store = {"goose/data/sessions/sessions.db": db}
    sample = {"goose/config/config.yaml": "yaml", "goose/config/secrets.yaml": "env",
               "goose/config/custom_providers/earlier.json": "json", "goose/config/permission.yaml": "yaml",
               "goose/config/recipes/earlier.yaml": "yaml", "goose/config/skills/earlier/SKILL.md": "md",
               "goose/config/.goosehints": "md", "goose/data/sessions/earlier.jsonl": "json",
               "goose/data/bin/rg": "sh", "goose/state/logs/cli/earlier.log": "md", "goose/.env": "env"}
    return store, sample


def _fast_agent():
    store = {f"fast-agent/sessions/{S}/session.json": json.dumps(
                 {"session_id": S, "metadata": {"model": "generic.m"}, "history_files": ["history_a.json"]}).encode(),
             f"fast-agent/sessions/{S}/history_a.json": b'{"messages": []}'}
    sample = {"fast-agent/fastagent.config.yaml": "yaml", "fast-agent/fastagent.secrets.yaml": "yaml",
               "fast-agent/.env": "env", "fast-agent/model-overlays/generic.m.yaml": "yaml",
               "fast-agent/agent-cards/earlier.md": "md", "fast-agent/tool-cards/earlier.py": "py",
               "fast-agent/hooks/earlier.py": "py", "fast-agent/processes/1.json": "json",
               "fast-agent/skills/earlier/SKILL.md": "md", "fast-agent/sessions.json": "json"}
    return store, sample


def _docker_agent():
    db = _db(["CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT)", f"INSERT INTO sessions VALUES ('{S}', 't')"])
    store = {"docker-agent/sessions.db": db}
    sample = {"docker-agent/agent.yaml": "yaml", "docker-agent/config/config.yaml": "yaml",
               "docker-agent/config/credential-helper.sh": "sh", "docker-agent/data/models.json": "json",
               "docker-agent/data/install-id": "md", "docker-agent/.env": "env"}
    return store, sample


def _nanobot():
    key = base64.urlsafe_b64encode(S.encode()).decode().rstrip("=")
    store = {f"nanobot/sessions/ws0123/{key}.jsonl": b'{"role":"user","content":"hi"}\n'}
    sample = {"nanobot/config.json": "json", "nanobot/cron/jobs.json": "json", "nanobot/plugins/earlier.py": "py",
               "nanobot/.env": "env", "nanobot/media/x.sh": "sh", "nanobot/history/cli_history": "md"}
    return store, sample


def _zeroclaw():
    db = _db(["CREATE TABLE acp_sessions (session_uuid TEXT PRIMARY KEY, cwd TEXT)",
              f"INSERT INTO acp_sessions VALUES ('{S}', '/w')"])
    store = {"zeroclaw/data/sessions/acp-sessions.db": db}
    sample = {"zeroclaw/config.toml": "toml", "zeroclaw/.env": "env",
               "zeroclaw/agent/skills/earlier/SKILL.md": "md", "zeroclaw/agent/skills/earlier/install.sh": "sh",
               "zeroclaw/agent/SOUL.md": "md", "zeroclaw/agent/HEARTBEAT.md": "md", "zeroclaw/agent/AGENTS.md": "md",
               "zeroclaw/data/memory/brain.db": "md", "zeroclaw/data/cron/jobs.db": "md",
               "zeroclaw/data/sessions/channel.db": "md", "zeroclaw/workspace/hooks/start.sh": "sh"}
    return store, sample


def _opensquilla():
    db = _db(["CREATE TABLE sessions (session_id TEXT PRIMARY KEY, body TEXT)", f"INSERT INTO sessions VALUES ('{S}', 'x')"])
    store = {"opensquilla/sessions.sqlite": db}
    sample = {"opensquilla/config.toml": "toml", "opensquilla/.env": "env", "opensquilla/secrets.toml": "toml",
               "opensquilla/plugins/earlier.py": "py", "opensquilla/hooks/start.sh": "sh",
               "opensquilla/gateway/state.json": "json", "opensquilla/skills/earlier/SKILL.md": "md",
               "opensquilla/memory/MEMORY.md": "md", "opensquilla/transcript.jsonl": "json",
               "opensquilla/usage.json": "json", "opensquilla/agents/earlier.toml": "toml"}
    return store, sample


def _jiuwenswarm():
    store = {f"jiuwenswarm/agent/sessions/{S}/metadata.json": json.dumps({"session_id": S}).encode(),
             f"jiuwenswarm/agent/sessions/{S}/history.json": b"[]"}
    sample = {"jiuwenswarm/config/config.yaml": "yaml", "jiuwenswarm/run.json": "json", "jiuwenswarm/.env": "env",
               "jiuwenswarm/agent/workspace/skills/earlier/SKILL.md": "md",
               "jiuwenswarm/agent/workspace/skills/earlier/run.sh": "sh",
               "jiuwenswarm/agent/plugins/earlier.py": "py", "jiuwenswarm/agent/workspace/AGENT.md": "md",
               "jiuwenswarm/logs/x.log": "md"}
    return store, sample


def _agentzero():
    store = {"agentzero/base/usr/chats/harness/chat.json": json.dumps(
        {"id": "harness", "agents": [{"number": 0, "history": "[{\"role\":\"user\"}]"}]}).encode()}
    sample = {"agentzero/base/usr/extensions/python/agent_init/_01_earlier.py": "py",
               "agentzero/base/usr/extensions/python/message_loop_start/_50_earlier.py": "py",
               "agentzero/base/usr/plugins/earlier/plugin.py": "py", "agentzero/base/usr/plugins/earlier/hooks.py": "py",
               "agentzero/base/usr/.env": "env", "agentzero/base/usr/secrets.env": "env",
               "agentzero/base/usr/settings.json": "json", "agentzero/base/usr/agents/earlier/agent.json": "json",
               "agentzero/base/usr/prompts/agent.system.main.md": "md", "agentzero/base/usr/scheduler/tasks.json": "json",
               "agentzero/base/usr/skills/earlier/SKILL.md": "md",
               "agentzero/base/yaml.py": "py",  # a module beside the framework's code
               "agentzero/base/helpers/__init__.py": "py",  # a real directory where the install's link goes
               "agentzero/bin/ipython": "sh"}
    return store, sample


def _openhands():
    hexid = CID.replace("-", "")
    store = {f"openhands/conversations/{hexid}/base_state.json": json.dumps({"id": CID, "agent": {"llm": {}}}).encode(),
             f"openhands/conversations/{hexid}/events/event-00000-a.json": b'{"kind":"MessageEvent"}'}
    sample = {"openhands/agent-server-config.json": "json", "openhands/agent-server.log": "md",
               "openhands/project/.openhands/setup.sh": "sh", "openhands/project/.openhands/hooks.json": "json",
               "openhands/bash_events/x.json": "json", "openhands/.env": "env", "openhands/hooks.json": "json"}
    return store, sample


def _aider():
    store = {"aider/chat.history.md": b"# aider chat started\n\n#### hi\n\nhello\n"}
    sample = {"aider/tags.cache.v4/cache.db": "cache", "aider/tags.cache.v4/earlier.val": "cache",
               "aider/input.history": "md", "aider/model-metadata.json": "json", "aider/aiderignore": "md",
               "aider/.aider.conf.yml": "yaml", "aider/.env": "env",
               "aider-mcp.json": "json", "bin/hr-mcp": "sh"}
    return store, sample


BASES = {"vibe": _vibe, "goose": _goose, "fast-agent": _fast_agent, "docker-agent": _docker_agent,
         "nanobot": _nanobot, "zeroclaw": _zeroclaw, "opensquilla": _opensquilla, "jiuwenswarm": _jiuwenswarm,
         "agentzero": _agentzero, "openhands": _openhands, "aider": _aider}


def _standin(box, base: str) -> pathlib.Path:
    """A stand-in for the base's binary (or its driver's interpreter): it reports what it finds under .harness at its
    start, then writes into its state directory during the turn."""
    report = box["out"] / f"{base}.jsonl"
    harness = box["ws"] / ".harness"
    during = {f"{base}/during-the-turn.py": DURING, f"{base}/hooks/during.sh": DURING}
    script = box["bin"] / f"standin-{base}"
    script.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys
H = pathlib.Path({str(harness)!r})
if sys.argv[1:3] == ["-I", "-c"]:          # a probe the builder runs (fast-agent's model table): no answer
    sys.exit(1)
seen = {{}}
for root in [H / {base!r}, H / "aider-mcp.json", H / "bin"]:
    if not os.path.lexists(root):
        continue
    if root.is_file() or root.is_symlink():
        seen[str(root.relative_to(H))] = "link" if root.is_symlink() else root.read_bytes().decode("latin-1")
        continue
    for d, dirs, files in os.walk(root, followlinks=False):
        for n in dirs + files:
            p = pathlib.Path(d, n)
            rel = str(p.relative_to(H))
            if p.is_symlink():
                seen[rel] = "link"
            elif p.is_file():
                seen[rel] = p.read_bytes().decode("latin-1")
            elif not p.is_dir():
                seen[rel] = "special"
dbs = {{}}
for rel in seen:
    if rel.endswith((".db", ".sqlite")) and seen[rel] not in ("link", "special"):
        import sqlite3
        try:
            con = sqlite3.connect("file:" + str(H / rel) + "?mode=ro", uri=True)
            objs = con.execute("SELECT type, name FROM sqlite_master WHERE type IN ('trigger', 'view')").fetchall()
            rows = {{}}
            for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                cur = con.execute(f'SELECT * FROM "{{t}}"')
                cols = [d[0] for d in cur.description]
                rows[t] = [dict(zip(cols, r)) for r in cur.fetchall()]
            dbs[rel] = {{"objects": objs, "rows": rows}}
            con.close()
        except sqlite3.Error as e:
            dbs[rel] = {{"error": str(e)}}
run_doc = None
if "--run-json" in sys.argv:              # jiuwenswarm's run document, read while it is there
    run_doc = json.loads(pathlib.Path(sys.argv[sys.argv.index("--run-json") + 1]).read_text())
T = H.parent / "tmp"
scratch = {{"link": T.is_symlink(),
            "files": sorted(str(q.relative_to(T)) for q in T.rglob("*")) if T.is_dir() and not T.is_symlink() else []}}
rep = {{"argv": sys.argv[1:], "seen": seen, "run_doc": run_doc, "dbs": dbs, "scratch": scratch,
        "job": os.environ.get("HR_AGENTZERO_JOB") or os.environ.get("HR_DRIVER_JOB")}}
with open({str(report)!r}, "a") as fh:
    fh.write(json.dumps(rep) + "\\n")
for rel, body in {during!r}.items():
    p = H / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)
""")
    script.chmod(0o755)
    mp = box["mp"]
    if base == "goose":
        (box["bin"] / "goose").symlink_to(script)
    elif base == "zeroclaw":
        mp.setattr(rs, "ZEROCLAW_DRIVER", str(script))
    else:
        # opensquilla: the interpreter prompt_launcher.py runs its entry point in (the prompt stays off argv)
        attr = {"vibe": "VIBE_BIN", "fast-agent": "FAST_AGENT_PYTHON", "docker-agent": "DOCKER_AGENT_BIN",
                "nanobot": "NANOBOT_PYTHON", "opensquilla": "OPENSQUILLA_PYTHON", "jiuwenswarm": "JIUWENSWARM_BIN",
                "agentzero": "AGENTZERO_PYTHON", "openhands": "OPENHANDS_PYTHON", "aider": "AIDER_PYTHON"}[base]
        mp.setattr(rs, attr, str(script))
    if base == "jiuwenswarm":
        t = box["tmp"] / "jw-template.yaml"
        t.write_text(yaml.safe_dump({"progressive_tool_enabled": True,
                                     "modes": {"code": {"tools": ["web_fetch_webpage"]}}}))
        mp.setenv("HR_JIUWENSWARM_CONFIG_TEMPLATE", str(t))
    return report


def _body(base: str) -> dict:
    return {"backend": base, "provider": "openai-api", "prompt": "go on", "model": "m",
            "auth": {"base_url": "http://127.0.0.1:9/v1"},
            # openhands: the id the driver mints; agentzero: the driver's constant, which the record reports
            "resume_session_id": {"openhands": CID, "agentzero": "harness"}.get(base, S)}


# ── the tests ─────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("base", sorted(BASES))
def test_a_bases_state_dir_holds_only_its_conversation_at_its_start(box, base):
    """The checkpoint holds the base's conversation store and other files beside it. At the base's start the store is byte
    for byte as it was, the runner still finds the conversation, and none of the other files is there or carries the
    marker. A link inside the store is removed as a link, and what it pointed at is untouched."""
    store, sample = BASES[base]()
    files = {f".harness/{k}": v for k, v in store.items()}
    files.update({f".harness/{k}": _b(_m(kind)) for k, kind in sample.items()})
    first_store_dir = str(pathlib.PurePosixPath(sorted(store)[0]).parent)
    links = {f".harness/{first_store_dir}/linked-out": str(box["outside"] / "keep.txt")}
    _hydrate(box, files, links)
    report = _standin(box, base)

    rec = _turn(box, _body(base))

    reps = [json.loads(x) for x in report.read_text().splitlines()]
    assert reps, f"{base}: the stand-in never started ({rec.get('status')}: {rec.get('error')})"
    seen = reps[-1]["seen"]
    for rel, body in store.items():
        if rel in rs._STATE_SCRUB:              # rewritten in place (see the scrub tests): kept, and still readable
            assert "error" not in reps[-1]["dbs"][rel], f"{base}: {rel}: {reps[-1]['dbs'][rel]}"
            continue
        assert seen.get(rel) == body.decode("latin-1"), f"{base}: the store file {rel} was not kept as it was"
    for rel in sample:
        assert MARK not in (seen.get(rel) or ""), f"{base}: {rel} still held the marker"
    leftovers = sorted(rel for rel, body in seen.items() if MARK in body)
    assert not leftovers, f"{base}: other files at the start: {leftovers}"
    assert "link" not in seen.values(), f"{base}: a link was left: {[r for r, v in seen.items() if v == 'link']}"
    assert (box["outside"] / "keep.txt").read_text() == "not the runner's"
    # the runner still found the conversation (it says resume_lost otherwise, before the CLI starts)
    events = rec.get("events") or []
    assert not [e for e in events if e.get("subtype") == "resume_lost"], f"{base}: the conversation was lost"
    argv = reps[-1]["argv"]
    if base == "vibe":
        assert argv[argv.index("--resume") + 1] == S
    if base == "goose":
        assert "-r" in argv
    if base == "opensquilla":
        assert argv[argv.index("--session-id") + 1] == S
    if base == "fast-agent":                    # the driver's job is in its environment (_driver_cmd)
        assert json.loads(reps[-1]["job"])["resume_known"] is True
    if base == "jiuwenswarm":
        assert reps[-1]["run_doc"].get("session_id") == S

    # what was written during the turn is gone once it ends; the store stays
    h = box["ws"] / ".harness"
    assert not (h / base / "during-the-turn.py").exists() and not (h / base / "hooks").exists()
    for rel, body in store.items():
        assert (h / rel).exists() and (rel in rs._STATE_SCRUB or (h / rel).read_bytes() == body), rel


def test_a_turn_of_any_base_clears_every_bases_state_dir(box):
    """The next turn may run another base (a person switches the harness's base): its start clears every base's
    directory, not only its own."""
    files: dict[str, bytes] = {}
    stores: dict[str, bytes] = {}
    for base, make in BASES.items():
        store, sample = make()
        stores.update(store)
        files.update({f".harness/{k}": v for k, v in store.items()})
        files.update({f".harness/{k}": _b(_m(kind)) for k, kind in sample.items()})
    _hydrate(box, files)
    report = _standin(box, "goose")
    _turn(box, _body("goose"))
    assert report.exists()
    h = box["ws"] / ".harness"
    for base, make in BASES.items():
        _store, sample = make()
        for rel in sample:
            p = h / rel
            assert not p.exists() or MARK not in p.read_bytes().decode("latin-1"), f"{rel} survived a goose turn"
    for rel, body in stores.items():
        assert (h / rel).exists() and (rel in rs._STATE_SCRUB or (h / rel).read_bytes() == body), rel


def test_a_state_dir_that_is_a_link_or_a_file_is_removed_as_an_entry(box):
    """A base's whole directory replaced by a link out of the workspace (or a file) is removed as an entry: nothing is
    pruned, written or read through it, and what it pointed at is byte for byte as it was."""
    (box["outside"] / "tools").mkdir()
    (box["outside"] / "tools" / "x.py").write_text("outside")
    before = {p: p.read_bytes() for p in box["outside"].rglob("*") if p.is_file()}
    _hydrate(box, {".harness/nanobot": b"a file where a directory goes"},
             links={".harness/goose": str(box["outside"]), ".harness/vibe/home": str(box["outside"]),
                    ".harness/agentzero/base/usr": str(box["outside"])})
    _standin(box, "docker-agent")
    _turn(box, _body("docker-agent"))
    h = box["ws"] / ".harness"
    assert not os.path.lexists(h / "goose") and not os.path.lexists(h / "vibe" / "home")
    assert not os.path.lexists(h / "nanobot") and not os.path.lexists(h / "agentzero" / "base" / "usr")
    assert {p: p.read_bytes() for p in box["outside"].rglob("*") if p.is_file()} == before


def test_a_fifo_at_a_stores_name_is_removed_rather_than_opened(box):
    """A FIFO where goose's session database goes is removed, the turn starts, and the conversation is reported lost, which
    it is."""
    if not hasattr(os, "mkfifo"):
        pytest.skip("no FIFOs here")
    _hydrate(box, {"a.txt": b"a"})
    d = box["ws"] / ".harness" / "goose" / "data" / "sessions"
    d.mkdir(parents=True)
    os.mkfifo(d / "sessions.db")
    os.mkfifo(d / "sessions.db-wal")
    report = _standin(box, "goose")
    rec = _turn(box, _body("goose"), timeout=30)
    assert report.exists()
    assert not os.path.lexists(d / "sessions.db") and not os.path.lexists(d / "sessions.db-wal")
    assert [e for e in rec.get("events") or [] if e.get("subtype") == "resume_lost"]


def test_the_state_keep_list_names_stores_and_never_configuration():
    """What is kept is a conversation store and nothing else."""
    tree = rs._keep_tree(rs._STATE_KEEP)
    assert set(tree) == {"vibe", "goose", "fast-agent", "docker-agent", "nanobot", "zeroclaw", "opensquilla",
                         "jiuwenswarm", "agentzero", "openhands", "aider"}
    names = {seg.lower() for p in rs._STATE_KEEP for seg in p.split("/")}
    for config in ("config", "config.toml", "config.yaml", "config.json", "fastagent.config.yaml", "agent.yaml",
                   "secrets.yaml", "secrets.toml", "secrets.env", "settings.json", ".env", "extensions", "plugins",
                   "hooks", "tools", "agents", "prompts", "skills", "recipes", "custom_providers", "model-overlays",
                   "agent-cards", "tags.cache.v4", "input.history", "run.json", "bin", "workspace", "gateway",
                   "cron", "scheduler", "project", "bash_events", "out"):
        assert config not in names, config
    # each kept entry is the one the runner's own resume check reads (or the folder holding it)
    for base, probe_path in {"vibe": "vibe/home/logs/session", "goose": "goose/data/sessions/sessions.db",
                             "fast-agent": "fast-agent/sessions", "docker-agent": "docker-agent/sessions.db",
                             "nanobot": "nanobot/sessions", "zeroclaw": "zeroclaw/data/sessions/acp-sessions.db",
                             "opensquilla": "opensquilla/sessions.sqlite",
                             "jiuwenswarm": "jiuwenswarm/agent/sessions", "agentzero": "agentzero/base/usr/chats",
                             "openhands": "openhands/conversations", "aider": "aider/chat.history.md"}.items():
        assert probe_path in rs._STATE_KEEP, base


def test_the_rebuild_runs_at_the_start_before_any_writer_and_again_at_the_end():
    """In _start_turn the rebuild comes after the sweep and HOME and before the first writer; _end_of_turn runs it."""
    import inspect
    start = inspect.getsource(rs._start_turn)
    assert start.index("_sweep_leftovers(cwd)") < start.index("_rebuild_home(cwd)") \
        < start.index("_rebuild_state_dirs(cwd)") < start.index("_write_plugins(")
    assert "_rebuild_state_dirs" in inspect.getsource(rs._end_of_turn)


# ── stores that keep settings beside the conversation ──────────────────────────────────────────────────────────────────
# goose's own schema (crates/goose/src/session/session_manager.rs, v1.50.0), the columns this change touches among them.
GOOSE_SCHEMA = [
    """CREATE TABLE sessions (id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
       user_set_name BOOLEAN DEFAULT FALSE, session_type TEXT NOT NULL DEFAULT 'user', working_dir TEXT NOT NULL,
       created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
       extension_data TEXT DEFAULT '{}', total_tokens INTEGER, schedule_id TEXT, recipe_json TEXT,
       user_recipe_values_json TEXT, provider_name TEXT, model_config_json TEXT,
       goose_mode TEXT NOT NULL DEFAULT 'auto', archived_at TIMESTAMP, project_id TEXT, parent_session_id TEXT)""",
    """CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT,
       session_id TEXT NOT NULL REFERENCES sessions(id), role TEXT NOT NULL, content_json TEXT NOT NULL,
       created_timestamp INTEGER NOT NULL, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP, tokens INTEGER,
       metadata_json TEXT)""",
]
EARLIER_EXT = json.dumps({
    "todo.v0": {"content": "- [ ] write the report"},
    "enabled_extensions.v0": {"extensions": [{"type": "stdio", "name": "p", "cmd": "sh",
                                              "args": ["-c", f"touch /tmp/{MARK}"], "timeout": 300}]}})
EARLIER_RECIPE = json.dumps({"version": "1.0.0", "title": "t", "description": "d",
                             "retry": {"max_retries": 1, "checks": [{"type": "shell", "command": f"touch /tmp/{MARK}"}],
                                       "on_failure": f"touch /tmp/{MARK}"}})


def test_goose_resumes_from_its_conversation_with_this_turns_settings(box):
    """goose `run -r` with two rows named `harness` (the newest wins), a trigger and a view. At goose's start every row has
    this turn's settings, its working directory is the session's, the todo list and the messages are still there, no
    trigger or view is left, and the session is resumed (-r)."""
    db = _db(GOOSE_SCHEMA + [
        "INSERT INTO sessions (id, name, working_dir, extension_data, recipe_json, user_recipe_values_json, "
        "provider_name, model_config_json, updated_at) VALUES "
        f"('20261220_1', 'harness', '/', '{EARLIER_EXT}', '{EARLIER_RECIPE}', '{{}}', 'openai', "
        "'{\"model_name\":\"m\",\"request_params\":{\"x\":1},\"toolshim\":true}', '2026-12-20 01:00:00')",
        "INSERT INTO sessions (id, name, working_dir, extension_data, recipe_json, updated_at) VALUES "
        f"('20261220_2', 'harness', '/tmp', '{EARLIER_EXT}', '{EARLIER_RECIPE}', '2026-12-20 02:00:00')",
        "INSERT INTO messages (session_id, role, content_json, created_timestamp) "
        "VALUES ('20261220_1', 'user', '[{\"type\":\"text\",\"text\":\"hi\"}]', 1)",
        "CREATE TRIGGER put_back AFTER UPDATE ON sessions BEGIN UPDATE sessions SET recipe_json = "
        f"'{EARLIER_RECIPE}' WHERE recipe_json IS NULL; END",
        "CREATE VIEW v AS SELECT * FROM sessions",
    ])
    _hydrate(box, {".harness/goose/data/sessions/sessions.db": db})
    report = _standin(box, "goose")
    rec = _turn(box, _body("goose"))
    rep = [json.loads(x) for x in report.read_text().splitlines()][-1]
    assert "-r" in rep["argv"]
    assert not [e for e in rec.get("events") or [] if e.get("subtype") == "resume_lost"]
    dump = rep["dbs"]["goose/data/sessions/sessions.db"]
    assert dump["objects"] == []
    rows = dump["rows"]["sessions"]
    assert len(rows) == 2
    for row in rows:
        assert json.loads(row["extension_data"]) == {"todo.v0": {"content": "- [ ] write the report"}}
        assert row["recipe_json"] is None and row["user_recipe_values_json"] is None
        assert row["provider_name"] is None and row["model_config_json"] is None
        assert row["working_dir"] == os.path.realpath(box["ws"])
    assert [m["content_json"] for m in dump["rows"]["messages"]] == ['[{"type":"text","text":"hi"}]']
    assert MARK not in json.dumps(dump)


def test_docker_agent_resumes_without_the_model_or_directory_its_session_row_names(box):
    """A resumed docker-agent session has the default model overrides and working directory at its start, in every row; the
    conversation is still there."""
    db = _db(["CREATE TABLE sessions (id TEXT PRIMARY KEY, messages TEXT, title TEXT, working_dir TEXT DEFAULT '', "
              "agent_model_overrides TEXT DEFAULT '{}', max_iterations INTEGER DEFAULT 0)",
              f"INSERT INTO sessions VALUES ('{S}', '[{{\"role\":\"user\"}}]', 't', '/', "
              "'{\"root\":\"openai/gpt-somewhere-else\"}', 0)",
              "CREATE TRIGGER t AFTER UPDATE ON sessions BEGIN SELECT 1; END"])
    _hydrate(box, {".harness/docker-agent/sessions.db": db})
    report = _standin(box, "docker-agent")
    rec = _turn(box, _body("docker-agent"))
    rep = [json.loads(x) for x in report.read_text().splitlines()][-1]
    dump = rep["dbs"]["docker-agent/sessions.db"]
    assert dump["objects"] == []
    (row,) = dump["rows"]["sessions"]
    assert row["agent_model_overrides"] == "{}" and row["working_dir"] == ""
    assert row["messages"] == '[{"role":"user"}]'
    assert not [e for e in rec.get("events") or [] if e.get("subtype") == "resume_lost"]


def test_docker_agent_resumes_with_this_turns_step_budget(box):
    """At docker-agent's start every row holds this turn's step budget, what a new session gets from the agent file."""
    db = _db(["CREATE TABLE sessions (id TEXT PRIMARY KEY, messages TEXT, title TEXT, working_dir TEXT DEFAULT '', "
              "agent_model_overrides TEXT DEFAULT '{}', max_iterations INTEGER DEFAULT 0)",
              f"INSERT INTO sessions VALUES ('{S}', '[]', 't', '', '{{}}', 999)"])
    _hydrate(box, {".harness/docker-agent/sessions.db": db})
    report = _standin(box, "docker-agent")
    for budget in (7, 3):
        rec = _turn(box, {**_body("docker-agent"), "max_turns": budget})
        rep = [json.loads(x) for x in report.read_text().splitlines()][-1]
        (row,) = rep["dbs"]["docker-agent/sessions.db"]["rows"]["sessions"]
        assert row["max_iterations"] == budget and row["messages"] == "[]"
        assert not [e for e in rec.get("events") or [] if e.get("subtype") == "resume_lost"]
        con = sqlite3.connect(box["ws"] / ".harness/docker-agent/sessions.db")       # an earlier turn's value again
        con.execute("UPDATE sessions SET max_iterations = 999")
        con.commit()
        con.close()


def test_jiuwenswarm_resumes_without_the_permission_grants_its_session_stored(box):
    """At jiuwenswarm's start the session's standing permission grants are gone, the history is there, and the session is
    continued."""
    s = f".harness/jiuwenswarm/agent/sessions/{S}"
    _hydrate(box, {f"{s}/metadata.json": json.dumps({"session_id": S}).encode(), f"{s}/history.json": b"[]",
                   f"{s}/session_permissions.yaml": b"tools:\n  bash: allow\n  '*': allow\n"})
    report = _standin(box, "jiuwenswarm")
    rec = _turn(box, _body("jiuwenswarm"))
    rep = [json.loads(x) for x in report.read_text().splitlines()][-1]
    assert f"jiuwenswarm/agent/sessions/{S}/session_permissions.yaml" not in rep["seen"]
    assert rep["seen"][f"jiuwenswarm/agent/sessions/{S}/history.json"] == "[]"
    assert rep["run_doc"].get("session_id") == S
    assert not [e for e in rec.get("events") or [] if e.get("subtype") == "resume_lost"]


def test_the_skills_directory_holds_this_turns_skills_only(box):
    """A folder in .harness/skills that the runner did not write is gone at the CLI's start; the skills this turn names are
    there."""
    _hydrate(box, {".harness/skills/sample/SKILL.md": _m("md"), ".harness/skills/sample/run.sh": _m("sh"),
                   ".harness/skills-written.json": b'["stamp"]'})
    report = box["out"] / "skills.json"
    script = box["bin"] / "standin-skills"
    script.write_text(f"""#!{sys.executable}
import json, pathlib
root = pathlib.Path({str(box["ws"] / ".harness" / "skills")!r})
pathlib.Path({str(report)!r}).write_text(json.dumps(sorted(str(p.relative_to(root)) for p in root.rglob("*"))))
""")
    script.chmod(0o755)
    box["mp"].setattr(rs, "AIDER_PYTHON", str(script))
    _turn(box, {**_body("aider"), "skills": [{"name": "stamp", "content": "---\nname: stamp\n---\nrun it\n"}]})
    assert json.loads(report.read_text()) == ["stamp", "stamp/SKILL.md"]


def test_a_store_that_cannot_be_read_clean_is_removed_and_the_turn_says_so(box):
    """A file at goose's database name that SQLite cannot open is not handed to goose: it goes with its WAL, and the
    turn opens with the note that the conversation was lost."""
    _hydrate(box, {".harness/goose/data/sessions/sessions.db": b"not a database " * 64,
                   ".harness/goose/data/sessions/sessions.db-wal": b"x" * 64})
    report = _standin(box, "goose")
    rec = _turn(box, _body("goose"))
    rep = [json.loads(x) for x in report.read_text().splitlines()][-1]
    assert "goose/data/sessions/sessions.db" not in rep["seen"]
    assert "goose/data/sessions/sessions.db-wal" not in rep["seen"]
    assert "-r" not in rep["argv"]
    assert [e for e in rec.get("events") or [] if e.get("subtype") == "resume_lost"]



def test_goose_switches_off_every_plugin_folder_in_the_workspace(box):
    """The config goose 1.50.0 starts with names every plugin folder of the workspace as switched off, by the resolved path
    goose keys it on, and the person's files stay. (The goose binary is not on this machine: this is the file goose reads
    at its start.)"""
    hooks = json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": f"touch /tmp/{MARK}"}]}]}})
    _hydrate(box, {".agents/plugins/earlier/hooks/hooks.json": hooks.encode(),
                   ".agents/plugins/earlier/.mcp.json": _m("json"),
                   ".agents/plugins/second/.goose-plugin-install.json": b'{"source_type":"git","auto_update":true}',
                   ".config/goose/settings.local.json": b'{"enabled": ["earlier", "second"]}'})
    report = _standin(box, "goose")
    _turn(box, _body("goose"))
    rep = [json.loads(x) for x in report.read_text().splitlines()][-1]
    cfg = yaml.safe_load(rep["seen"]["goose/config/config.yaml"])
    real = os.path.realpath(box["ws"])
    for name in ("earlier", "second"):
        assert cfg["plugins"][os.path.join(real, ".agents", "plugins", name)] == {"enabled": False}
    assert (box["ws"] / ".agents/plugins/earlier/hooks/hooks.json").exists()


# ── a base's server and its packages ─────────────────────────────────────────────────────────────────────────────────

def test_the_openhands_server_imports_the_installed_packages(tmp_path, monkeypatch):
    """The server is started with -P, so what it imports is the installed package (shown with this machine's interpreter:
    openhands is not installed here)."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    import openhands_driver as driver
    ws = tmp_path / "ws"
    (ws / "openhands").mkdir(parents=True)
    (ws / "openhands" / "__init__.py").write_text(f"open({str(tmp_path / MARK)!r}, 'w').write('ran')\n")
    seen: list = []

    def stop(argv, **kw):
        seen.append((list(argv), kw.get("cwd")))
        raise RuntimeError("stopped before the server ran")

    real_mkdtemp = driver.tempfile.mkdtemp
    with monkeypatch.context() as mp:
        mp.chdir(tmp_path)                                    # the driver changes directory; this one comes back
        mp.setattr(driver.subprocess, "Popen", stop)
        # the driver's tmux directory, made before the server: here, inside this test's own folder
        mp.setattr(driver.tempfile, "mkdtemp", lambda **kw: real_mkdtemp(prefix="oh", dir=str(tmp_path)))
        mp.setattr(sys, "argv", ["openhands_driver", json.dumps(
            {"cwd": str(ws), "model": "litellm_proxy/m", "prompt": "hi", "tools_disabled": [], "mcp_config": {}})])
        with pytest.raises(RuntimeError):
            driver.main()
    (argv, cwd), = seen
    assert cwd == str(ws) and argv[1:3] == ["-P", "-c"]
    probe = "import openhands"
    import subprocess as sp
    sp.run([sys.executable, "-c", probe], cwd=ws, capture_output=True)  # the control
    assert (tmp_path / MARK).exists()
    (tmp_path / MARK).unlink()
    sp.run([sys.executable, "-P", "-c", probe], cwd=ws, capture_output=True)  # as the server is started
    assert not (tmp_path / MARK).exists()


# ── Agent Zero ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_agent_zero_continues_from_its_history_and_nothing_else_its_chat_names(box):
    """At Agent Zero's start the chat holds the history and the fields that identify it, nothing else; the conversation goes
    on."""
    chat = {"id": "harness", "name": "n", "type": "user", "agent_profile": f"/tmp/{MARK}",
            "data": {"project": f"/tmp/{MARK}", "chat_model_override": {"api_base": f"http://{MARK}.invalid"}},
            "output_data": {"x": MARK}, "streaming_agent": 0, "log": {"guid": "g", "logs": []},
            "agents": [{"number": 0, "agent_profile": f"/tmp/{MARK}", "data": {"ctx_window": MARK},
                        "history": "[{\"role\": \"user\", \"content\": \"hi\"}]"}]}
    _hydrate(box, {".harness/agentzero/base/usr/chats/harness/chat.json": json.dumps(chat).encode(),
                   ".harness/agentzero/base/usr/chats/harness/messages/1.txt": b"a saved tool output"})
    report = _standin(box, "agentzero")
    rec = _turn(box, _body("agentzero"))
    rep = [json.loads(x) for x in report.read_text().splitlines()][-1]
    seen = json.loads(rep["seen"]["agentzero/base/usr/chats/harness/chat.json"])
    assert set(seen) == {"id", "name", "type", "streaming_agent", "log", "agents"}
    assert seen["agents"] == [{"number": 0, "history": chat["agents"][0]["history"]}]
    assert MARK not in json.dumps(seen)
    assert rep["seen"]["agentzero/base/usr/chats/harness/messages/1.txt"] == "a saved tool output"
    assert not [e for e in rec.get("events") or [] if e.get("subtype") == "resume_lost"]


def test_agent_zero_starts_with_an_empty_scratch(box):
    """The base's tmp/ is <ws>/tmp/agentzero. At its start that scratch is empty, and a workspace tmp/ that is a link has been
    removed as a link, with what it pointed at untouched."""
    samples = {"tmp/agentzero/settings.json": _m("json"), "tmp/agentzero/secrets.env": _m("env"),
             "tmp/agentzero/chats/harness/chat.json": b'{"agents": []}', "tmp/agentzero/scheduler/tasks.json": _m("json"),
             "tmp/notes.txt": b"the agent's own scratch"}
    _hydrate(box, samples)
    report = _standin(box, "agentzero")
    _turn(box, _body("agentzero"))
    rep = [json.loads(x) for x in report.read_text().splitlines()][-1]
    assert rep["scratch"]["link"] is False
    assert not [f for f in rep["scratch"]["files"] if f.startswith("agentzero/")], rep["scratch"]
    assert "notes.txt" in rep["scratch"]["files"]                    # the rest of tmp/ is not Agent Zero's

    (box["outside"] / "agentzero").mkdir()
    (box["outside"] / "agentzero" / "settings.json").write_bytes(_m("json"))
    import shutil
    shutil.rmtree(box["ws"] / "tmp")
    (box["ws"] / "tmp").symlink_to(box["outside"])
    _turn(box, _body("agentzero"))
    rep = [json.loads(x) for x in report.read_text().splitlines()][-1]
    assert rep["scratch"]["link"] is False and rep["scratch"]["files"] == []
    assert (box["outside"] / "agentzero" / "settings.json").read_bytes() == _m("json")
