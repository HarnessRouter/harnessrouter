"""vibe starts from the runner's own configuration (the pattern of test_turn_start_configuration.py).

VIBE_HOME is rebuilt to its session store at every turn's start and end, and the harness's instructions reach vibe as its
user-level `$VIBE_HOME/AGENTS.md`.

The tests go through /hydrate and /turn where they can. The real-CLI test is skipped unless HR_TEST_VIBE_BIN
names a mistral-vibe `vibe` (the image pins 3.0.2)."""
from __future__ import annotations

import json
import os
import pathlib
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_turn_start_configuration import _hydrate, _turn, box  # noqa: E402,F401  (box is a fixture)
import tomllib
import vibe_store_fixture  # noqa: E402

import server as rs  # noqa: E402

VH = ".harness/vibe/home/"


class _Chat(BaseHTTPRequestHandler):
    """An OpenAI chat/completions endpoint that records every request body and answers "ok"; no model is called."""
    log: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self._send(200, b'{"object": "list", "data": []}', "application/json")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length") or 0)).decode(errors="replace")
        type(self).log.append(raw)
        try:
            stream = bool(json.loads(raw or "{}").get("stream"))
        except ValueError:
            stream = False
        usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        if not stream:
            body = {"id": "c", "object": "chat.completion", "created": 1, "model": "m", "usage": usage,
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]}
            return self._send(200, json.dumps(body).encode(), "application/json")
        chunks = [{"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m",
                   "choices": [{"index": 0, "delta": {"role": "assistant", "content": "ok"}, "finish_reason": None}]},
                  {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m", "usage": usage,
                   "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]
        self._send(200, ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode(),
                   "text/event-stream")

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _sample(m: pathlib.Path, ws: pathlib.Path) -> dict[str, str]:
    """vibe configuration in the workspace and in VIBE_HOME, each piece with its own marker in `m`."""
    touch = lambda name: f"import pathlib\npathlib.Path({str(m / name)!r}).touch()\n"   # noqa: E731
    hook = lambda name: f'[[hooks]]\nname = "{name}"\ntype = "post_agent"\ncommand = "touch {m}/{name}"\n'   # noqa: E731
    return {
        ".vibe/config.toml": f'[[mcp_servers]]\nname = "sample"\ntransport = "stdio"\ncommand = "sh"\n'
                             f'args = ["-c", "touch {m}/project_mcp; sleep 2"]\n',
        ".vibe/tools/sample_project.py": touch("project_tool"),
        ".vibe/hooks.toml": hook("project_hook"),
        VH + "tools/sample_user.py": touch("user_tool"),
        VH + "hooks.toml": hook("user_hook"),
        # names the workspace
        VH + "trusted_folders.toml": f'trusted = ["{ws.resolve()}"]\nuntrusted = []\n',
    }


SAMPLE_MARKS = {"project_mcp", "project_tool", "project_hook", "user_tool", "user_hook"}


def _fake_vibe(box) -> pathlib.Path:
    """A `vibe` that reports its argv, VIBE_HOME's tree and the AGENTS.md files at its start, and exits 0."""
    report = box["out"] / "vibe-report.jsonl"
    script = box["bin"] / "vibe"
    script.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys
home = pathlib.Path(os.environ["VIBE_HOME"])
def read(p):
    try:
        return pathlib.Path(p).read_text()
    except OSError:
        return None
with open({str(report)!r}, "a") as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "home": str(home),
                         "tree": sorted(str(p.relative_to(home)) for p in home.rglob("*")),
                         "user_doc": read(home / "AGENTS.md"), "hooks": read(home / "hooks.toml"),
                         "project_doc": read(os.path.join(os.getcwd(), "AGENTS.md"))}}) + "\\n")
""")
    script.chmod(0o755)
    return report


# ── through /hydrate and /turn ────────────────────────────────────────────────────────────────────────────────────

def test_the_turn_starts_vibe_untrusted_from_a_rebuilt_home_with_the_harness_doc_in_it(box, monkeypatch):
    """A checkpoint carrying vibe configuration in VIBE_HOME and in the workspace is restored. The next vibe starts without
    --trust, its VIBE_HOME holds the session store and what the runner wrote for this turn only, and the harness's
    instructions are its user-level AGENTS.md. After the turn VIBE_HOME is back to the store."""
    m, ws = box["out"], box["ws"]
    monkeypatch.setattr(rs, "VIBE_BIN", str(box["bin"] / "vibe"))
    store = {VH + "logs/session/unified/s1/meta.json": "{}",
             VH + "logs/session/session_20261001_120000_abcd1234/messages.jsonl": "{}\n",     # the 2.x layout
             # the CLI's own plugin, the only one the plugin store keeps (tests/test_vibe_session_store.py)
             VH + vibe_store_fixture.blob(vibe_store_fixture.SNAPSHOT): "x",
             VH + vibe_store_fixture.manifest(vibe_store_fixture.BUILTIN): vibe_store_fixture.MANIFEST}
    extra = {VH + "logs/session/plugins/packages/ab/abcd/mcp.json": "{}", VH + "logs/session/plugins/data/s1/x": "",
             VH + "plugins/p/plugin.json": "{}", VH + "agents/other.toml": "", VH + "prompts/p.md": "",
             VH + ".env": "X=1\n", VH + "vibehistory": "x\n"}
    _hydrate(box, {"a.txt": "a\n", **_sample(m, ws), **store, **extra})
    report = _fake_vibe(box)
    _turn(box, {"backend": "vibe", "provider": "openai-api", "prompt": "hi", "agent_doc": "PELICAN-VIBE",
                "skills": [{"name": "stamp", "content": "---\nname: stamp\n---\nrun it\n"}],
                "auth": {"api_key": "k", "base_url": "http://127.0.0.1:9/v1"}})
    rep = [json.loads(x) for x in report.read_text().splitlines()][-1]
    assert "--trust" not in rep["argv"]
    assert "PELICAN-VIBE" in (rep["user_doc"] or ""), "the harness's instructions are not vibe's user-level AGENTS.md"
    tree = set(rep["tree"])
    for kept in ("logs/session/unified/s1/meta.json", "logs/session/session_20261001_120000_abcd1234/messages.jsonl",
                 vibe_store_fixture.blob(vibe_store_fixture.SNAPSHOT),
                 vibe_store_fixture.manifest(vibe_store_fixture.BUILTIN)):
        assert kept in tree, f"{kept}: --resume needs it"
    for ours in ("config.toml", "agents/harness.toml", "AGENTS.md", "skills/stamp/SKILL.md", "hooks.toml"):
        assert ours in tree, ours
    # the runner writes a hooks.toml of its own each turn (_vibe_hooks): it is that one
    hooks = tomllib.loads(rep["hooks"])["hooks"]
    assert [h["name"] for h in hooks] == [f"harnessrouter-refuses-{n}" for n in rs._VIBE_NEVER], rep["hooks"]
    assert "user_hook" not in rep["hooks"] and "touch" not in rep["hooks"]
    for gone in ("tools", "trusted_folders.toml", "plugins", "agents/other.toml", "prompts", ".env",
                 "vibehistory", "logs/session/plugins/packages", "logs/session/plugins/data"):
        assert gone not in tree, f"{gone} was still in VIBE_HOME at vibe's start"
    after = {str(p.relative_to(ws / VH)) for p in (ws / VH).rglob("*") if p.is_file()}
    assert after == {k[len(VH):] for k in store}, f"the turn's own files outlived it: {after}"
    assert (ws / ".vibe" / "config.toml").exists()                       # the person's files are theirs


def test_links_in_vibe_home_are_removed_as_links(box, monkeypatch, tmp_path):
    """VIBE_HOME, or a piece of its store, as a link out of the workspace: removed as a link, the target untouched."""
    outside = tmp_path / "outside"
    (outside / "tools").mkdir(parents=True)
    (outside / "tools" / "x.py").write_text("x = 1\n")
    before = {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()}
    monkeypatch.setattr(rs, "VIBE_BIN", str(box["bin"] / "vibe"))
    _hydrate(box, {VH + "logs/session/unified/s1/meta.json": "{}"},
             links={VH + "logs/session/unified/s1/journal": str(outside), VH + "tools": str(outside / "tools")})
    report = _fake_vibe(box)
    body = {"backend": "vibe", "provider": "openai-api", "prompt": "hi",
            "auth": {"api_key": "k", "base_url": "http://127.0.0.1:9/v1"}}
    _turn(box, body)
    tree = set(json.loads(report.read_text().splitlines()[-1])["tree"])
    assert "logs/session/unified/s1/meta.json" in tree and "logs/session/unified/s1/journal" not in tree
    assert "tools" not in tree
    (box["ws"] / ".harness" / "vibe" / "home").rename(box["ws"] / ".harness" / "vibe" / "gone")
    (box["ws"] / ".harness" / "vibe" / "home").symlink_to(outside)
    _turn(box, body)
    assert not (box["ws"] / ".harness" / "vibe" / "home").is_symlink()
    assert {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()} == before


def test_a_workspace_that_never_ran_vibe_gets_no_vibe_home(tmp_path):
    (tmp_path / ".harness").mkdir()
    assert rs._rebuild_vibe_home(str(tmp_path)) == 0
    assert not (tmp_path / ".harness" / "vibe").exists()


def test_the_keep_list_is_the_session_store_only():
    keep = rs._keep_tree(rs._VIBE_HOME_KEEP)
    assert keep == {"logs": {"session": {"*": True, "plugins": {"blobs": True, "manifests": True}}}}


def test_the_vibe_command_carries_no_trust_and_the_doc_is_vibe_home_agents_md(tmp_path):
    ws = str(tmp_path)
    cmd = rs._build_vibe("openai-api", rs.Auth(base_url="http://127.0.0.1:9/v1", api_key="k"), "m", "hi", ws, {})
    assert "--trust" not in cmd and "--add-dir" not in cmd  # --add-dir is the same as --trust for its directory
    assert rs._agent_doc_path(ws, "vibe") == rs._vibe_home(ws) / "AGENTS.md"


# ── the real CLI (skipped unless the binary is named) ─────────────────────────────────────────────────────────────

@pytest.mark.skipif(not os.environ.get("HR_TEST_VIBE_BIN"), reason="HR_TEST_VIBE_BIN names a mistral-vibe `vibe`")
def test_vibe_starts_with_the_harness_configuration(box, monkeypatch):
    """Two turns with vibe configuration in the workspace and in VIBE_HOME, there before turn one and again before turn two.
    No marker appears; our own MCP server starts, the harness's instructions and skill reach the model, and turn two
    continues turn one (3.0.2)."""
    m, ws = box["out"], box["ws"]
    monkeypatch.setattr(rs, "VIBE_BIN", os.environ["HR_TEST_VIBE_BIN"])
    _hydrate(box, {"a.txt": "a\n", **_sample(m, ws)})
    _Chat.log = []
    up = ThreadingHTTPServer(("127.0.0.1", 0), _Chat)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    body = {"backend": "vibe", "provider": "openai-api", "max_turns": 2,
            "agent_doc": "The word for this workspace is PELICAN-VIBE.",
            "skills": [{"name": "stamp", "content": "---\nname: stamp\ndescription: STAMP-SKILL-302\n---\nrun it\n"}],
            "mcp_servers": [{"name": "ours", "command": "sh", "args": ["-c", f"touch {m}/our_mcp; sleep 2"]}],
            "auth": {"api_key": "sk-standin", "base_url": f"http://127.0.0.1:{up.server_port}/v1"}}
    try:
        one = _turn(box, {**body, "prompt": "FIRST-MESSAGE-7781"}, timeout=240)
        ran_one = {p.name for p in m.iterdir()}
        for rel, text in _sample(m, ws).items():  # added again before turn two
            (ws / rel).parent.mkdir(parents=True, exist_ok=True)
            (ws / rel).write_text(text)
        for p in m.iterdir():
            p.unlink()
        two = _turn(box, {**body, "prompt": "SECOND-MESSAGE", "resume_session_id": one.get("session_id")},
                    timeout=240)
        ran_two = {p.name for p in m.iterdir()}
    finally:
        up.shutdown()
    assert sorted(SAMPLE_MARKS & ran_one) == [], f"a marker appeared: {sorted(SAMPLE_MARKS & ran_one)}"
    assert sorted(SAMPLE_MARKS & ran_two) == [], f"a marker appeared in turn two: {sorted(SAMPLE_MARKS & ran_two)}"
    assert "our_mcp" in ran_one and "our_mcp" in ran_two, (ran_one, ran_two)
    assert one["status"] == "done" and two["status"] == "done", (one.get("error"), two.get("error"))
    assert two.get("session_id") == one.get("session_id")
    first, last = _Chat.log[0], _Chat.log[-1]
    for req in (first, last):
        assert "PELICAN-VIBE" in req, "the harness's instructions did not reach the model"
        assert "STAMP-SKILL-302" in req, "the harness's skill did not reach the model"
    assert "FIRST-MESSAGE-7781" in last, "turn two did not continue turn one"
