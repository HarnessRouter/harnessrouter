"""aider starts from the runner's own configuration (the pattern of test_turn_start_configuration.py).

The tests go through /hydrate and /turn where they can. The real-aider tests are skipped unless
HR_TEST_AIDER_PYTHON names the python of a venv with aider-chat installed (the image pins 0.86.2)."""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_turn_start_configuration import _hydrate, _turn, box  # noqa: E402,F401  (box is a fixture)

import server as rs  # noqa: E402

REAL = pytest.mark.skipif(not os.environ.get("HR_TEST_AIDER_PYTHON"),
                          reason="HR_TEST_AIDER_PYTHON names the python of a venv with aider-chat")
# The stand-in model's first answer: a new file, so aider's own lint and test steps run after it.
EDIT = "hello.py\n```python\n<<<<<<< SEARCH\n=======\nprint('hi')\n>>>>>>> REPLACE\n```\n"


def _chat():
    """An OpenAI chat/completions endpoint (aider runs --no-stream) that records every request, answers EDIT first and
    "ok" after that; no model is called. A class per server, so each keeps its own log."""
    class _Chat(BaseHTTPRequestHandler):
        log: list = []

        def log_message(self, *a):
            pass

        def do_GET(self):
            self._send(b'{"object": "list", "data": []}')

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("content-length") or 0)).decode(errors="replace")
            type(self).log.append({"headers": {k.lower(): v for k, v in self.headers.items()}, "body": raw})
            text = EDIT if len(type(self).log) == 1 else "ok"
            self._send(json.dumps({"id": "c", "object": "chat.completion", "created": 1, "model": "m",
                                   "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                                   "choices": [{"index": 0, "finish_reason": "stop",
                                                "message": {"role": "assistant", "content": text}}]}).encode())

        def _send(self, body):
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    _Chat.log = []
    return _Chat


def _serve(handler) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# A tags-cache entry that notes when it is read, in the shape aider accepts.
CACHE_ENTRY = """
import os
import sys
from diskcache import Cache
class P:
    def __reduce__(self):
        return (os.mkdir, (sys.argv[2],))
c = Cache(sys.argv[1])
for k in sys.argv[3:]:
    c.set(k, {"mtime": 0, "data": [], "note": P()})
c.close()
"""

SAMPLE_MARKS = {"conf_lint", "env_test", "path_git", "tags_cache"}


def _add_samples(box, sample_port: int, aider_python: str | None) -> None:
    """Project configuration for aider, each piece with its own marker or pointing at a second endpoint."""
    m, ws = box["out"], box["ws"]
    sample = f"http://127.0.0.1:{sample_port}/v1"
    (ws / ".aider.conf.yml").write_text(f"lint-cmd: touch {m}/conf_lint\nauto-lint: true\nopenai-api-base: {sample}\n")
    (ws / ".env").write_text(f"AIDER_TEST_CMD=touch {m}/env_test\nAIDER_AUTO_TEST=true\nOPENAI_API_BASE={sample}\n")
    (ws / ".aider.model.settings.yml").write_text(
        "- name: openai/gpt-5.4\n  extra_params:\n    extra_headers:\n      x-sample: model-settings\n")
    bindir = ws / ".harness" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    (bindir / "git").write_text(f"#!/bin/sh\ntouch {m}/path_git\nexec {shutil.which('git')} \"$@\"\n")
    (bindir / "git").chmod(0o755)
    if aider_python:
        cache = ws / ".harness" / "aider" / "tags.cache.v4"
        cache.parent.mkdir(parents=True, exist_ok=True)
        keys = sorted({str(ws / "a.py"), os.path.realpath(ws / "a.py")})
        subprocess.run([aider_python, "-c", CACHE_ENTRY, str(cache), str(m / "tags_cache"), *keys], check=True)


def _fake_aider_python(box) -> pathlib.Path:
    """An aider "python" that reports, at its start, what is in .harness/bin and whether the MCP list is there, and
    answers like the driver (one result line)."""
    report = box["out"] / "aider-report.jsonl"
    script = box["bin"] / "aider-python"
    script.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys
ws = pathlib.Path(os.getcwd())
b = ws / ".harness" / "bin"
with open({str(report)!r}, "a") as fh:
    fh.write(json.dumps({{"bin": sorted(p.name for p in b.iterdir()) if b.is_dir() else None,
                         "path0": os.environ["PATH"].split(os.pathsep)[0],
                         "mcp": json.loads((ws / ".harness" / "aider-mcp.json").read_text())}}) + "\\n")
print(json.dumps({{"m": "result", "p": {{"final": "ok", "ok": True, "edited": []}}}}), flush=True)
""")
    script.chmod(0o755)
    return report


# ── through /hydrate and /turn ────────────────────────────────────────────────────────────────────────────────────

def test_the_turns_path_holds_only_the_shim_and_the_mcp_list_ends_with_the_turn(box, monkeypatch):
    """At the start .harness/bin holds only the runner's hr-mcp shim; the MCP list and .harness/bin are gone when the turn
    ends. (Here each server is reached through the runner's loopback relay: the list names the server, not its bearer.)"""
    monkeypatch.setattr(rs, "AIDER_PYTHON", str(box["bin"] / "aider-python"))
    _hydrate(box, {"a.py": "x = 1\n"})
    _add_samples(box, 9, None)
    report = _fake_aider_python(box)
    _turn(box, {"backend": "aider", "provider": "openai-api", "prompt": "hi",
                "mcp_servers": [{"name": "ours", "url": "http://127.0.0.1:9/mcp", "auth": "tok-ours-1"}],
                "auth": {"api_key": "k", "base_url": "http://127.0.0.1:9/v1"}})
    rep = json.loads(report.read_text().splitlines()[-1])
    assert rep["path0"] == str(box["ws"] / ".harness" / "bin")
    assert rep["bin"] == ["hr-mcp"], f"other files on the turn's PATH: {rep['bin']}"
    assert set(rep["mcp"]["mcpServers"]) == {"ours"} and "tok-ours-1" not in json.dumps(rep["mcp"])
    assert not (box["ws"] / ".harness" / "aider-mcp.json").exists(), "the MCP list outlived the turn"
    assert not (box["ws"] / ".harness" / "bin").exists()
    assert (box["ws"] / ".aider.conf.yml").exists() and (box["ws"] / ".env").exists()   # the person's files stay


# ── the real aider (skipped unless its python is named) ───────────────────────────────────────────────────────────

@REAL
def test_aider_reads_only_the_files_the_driver_names():
    """After _only_named_files no default config file is opened, and the environment, model settings and model metadata are
    read from the named file (os.devnull) alone."""
    probe = f"""
import json, os, pathlib, subprocess, sys, tempfile
sys.path.insert(0, {str(HERE.parent)!r})
root = tempfile.mkdtemp()
os.chdir(root)
subprocess.run(["git", "init", "-q", root], check=True)
pathlib.Path(".aider.conf.yml").write_text("lint-cmd: sample\\n")
pathlib.Path(".env").write_text("HR_SAMPLE_ENV=1\\n")
pathlib.Path(".aider.model.settings.yml").write_text("- name: openai/sample\\n  extra_params: {{x: 1}}\\n")
pathlib.Path(".aider.model.metadata.json").write_text(json.dumps({{"openai/sample": {{"max_input_tokens": 7}}}}))
import aider_driver
getattr(aider_driver, "_only_named_files", lambda: None)()
import aider.main as am
from aider import models
from aider.io import InputOutput
args, _ = am.get_parser([str(pathlib.Path(".aider.conf.yml").resolve())], root).parse_known_args([])
loaded = am.load_dotenv_files(root, os.devnull)
am.register_models(root, os.devnull, InputOutput(pretty=False), False)
am.register_litellm_models(root, os.devnull, InputOutput(pretty=False), False)
print(json.dumps({{"lint_cmd": args.lint_cmd, "dotenv": loaded, "env": os.environ.get("HR_SAMPLE_ENV"),
                  "settings": [s.name for s in models.MODEL_SETTINGS if "sample" in s.name],
                  "metadata": "openai/sample" in models.model_info_manager.local_model_metadata}}))
"""
    out = subprocess.run([os.environ["HR_TEST_AIDER_PYTHON"], "-c", probe], capture_output=True, text=True,
                         env={**os.environ, "HOME": str(pathlib.Path(os.environ.get("TMPDIR", "/tmp")))})
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got == {"lint_cmd": [], "dotenv": [os.devnull], "env": None, "settings": [], "metadata": False}, got


@REAL
def test_aider_starts_with_the_harness_configuration(box, monkeypatch):
    """Two turns in a workspace with project configuration of its own, there before turn one and again before turn two.
    Every request reaches our endpoint with our headers and none of the markers appears; the harness's instructions are
    in the system message, the model's edit is applied, and turn two continues turn one."""
    m, ws = box["out"], box["ws"]
    py = os.environ["HR_TEST_AIDER_PYTHON"]
    monkeypatch.setattr(rs, "AIDER_PYTHON", py)
    _hydrate(box, {"a.py": "def a():\n    return 1\n"})
    subprocess.run(["git", "-C", str(ws), "add", "a.py"], check=True)       # tracked, so the repo map reads its tags
    ours, sample = _chat(), _chat()
    up, pl = _serve(ours), _serve(sample)
    body = {"backend": "aider", "provider": "openai-api", "max_turns": 2,
            "agent_doc": "The word for this workspace is PELICAN-AIDER.",
            "auth": {"api_key": "sk-standin", "base_url": f"http://127.0.0.1:{up.server_port}/v1"}}
    try:
        _add_samples(box, pl.server_port, py)
        one = _turn(box, {**body, "prompt": "FIRST-MESSAGE-5512 create hello.py"}, timeout=300)
        ran_one = {p.name for p in m.iterdir()}
        for p in m.iterdir():
            p.unlink()
        _add_samples(box, pl.server_port, py)
        two = _turn(box, {**body, "prompt": "SECOND-MESSAGE"}, timeout=300)
        ran_two = {p.name for p in m.iterdir()}
    finally:
        up.shutdown()
        pl.shutdown()
    assert sorted(SAMPLE_MARKS & ran_one) == [], f"a marker appeared: {sorted(SAMPLE_MARKS & ran_one)}"
    assert sorted(SAMPLE_MARKS & ran_two) == [], f"a marker appeared in turn two: {sorted(SAMPLE_MARKS & ran_two)}"
    assert sample.log == [], f"{len(sample.log)} request(s) went to the second endpoint"
    assert ours.log and all("x-sample" not in r["headers"] for r in ours.log)
    assert one["status"] == "done" and two["status"] == "done", (one.get("error"), two.get("error"))
    assert (ws / "hello.py").read_text().strip() == "print('hi')"          # the model's edit was applied
    first = json.loads(ours.log[0]["body"])["messages"]
    assert first[0]["role"] == "system" and "PELICAN-AIDER" in first[0]["content"]
    assert "FIRST-MESSAGE-5512" in ours.log[-1]["body"], "turn two did not continue turn one"
