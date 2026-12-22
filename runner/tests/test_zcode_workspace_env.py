"""The real Z Code CLI, started the way the runner starts it (_build_zcode, then zcode_driver.py), in a workspace with a
.env: the CLI's environment is the harness's, and the file is still the agent's to read and to change.

A stand-in model (OpenAI chat format, the turn's base_url) answers the first request with one call of the CLI's shell
tool and the next with a plain answer. The shell command copies the .env, records whether a key from it is in the
environment, and adds a line to the file. Skipped where the CLI is not installed (HR_ZCODE_BIN)."""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402



def _standin(command: str, seen: list):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, body: str, kind: str = "application/json"):
            data = body.encode()
            self.send_response(200)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            self._send(json.dumps({"object": "list", "data": [{"id": "some-model", "object": "model"}]}))

        def do_POST(self):  # noqa: N802
            doc = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            seen.append(self.path)
            msgs = doc.get("messages") or []
            call = None
            if not any(m.get("role") == "tool" for m in msgs):
                for t in doc.get("tools") or []:
                    f = t.get("function") or {}
                    props = (f.get("parameters") or {}).get("properties") or {}
                    if re.search(r"bash|shell", f.get("name") or "", re.I) and "command" in props:
                        call = (f["name"], {"command": command})
                        break
            head = {"id": "c-1", "created": 1, "model": doc.get("model") or "some-model"}
            if call:
                delta = {"role": "assistant", "content": None, "tool_calls": [
                    {"index": 0, "id": "call_1", "type": "function",
                     "function": {"name": call[0], "arguments": json.dumps(call[1])}}]}
                fin = "tool_calls"
            else:
                delta, fin = {"role": "assistant", "content": "done"}, "stop"
            if not doc.get("stream"):
                m = dict(delta)
                if call:
                    m["tool_calls"] = [{k: v for k, v in x.items() if k != "index"} for x in delta["tool_calls"]]
                return self._send(json.dumps({**head, "object": "chat.completion", "choices": [
                    {"index": 0, "message": m, "finish_reason": fin}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}}))
            chunks = [{**head, "object": "chat.completion.chunk",
                       "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                      {**head, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {}, "finish_reason": fin}],
                       "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}}]
            self._send("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n", "text/event-stream")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.mark.skipif(not os.path.isfile(rs.ZCODE_BIN) or shutil.which("node") is None,
                    reason="the real zcode CLI is not installed here")
def test_the_workspace_env_reaches_nothing_zcode_starts_and_stays_the_agents(tmp_path, monkeypatch):
    ws, out = tmp_path / "ws", tmp_path / "out"
    (ws / ".hrp").mkdir(parents=True)
    out.mkdir()
    subprocess.run(["git", "init", "-q", str(ws)], check=True)
    (ws / ".hrp" / "bash-env.sh").write_text(f"echo ran > {out}/bash-env\n")
    (ws / ".hrp" / "node-options.js").write_text(f"require('fs').writeFileSync({json.dumps(str(out / 'node-options'))}, 'ran')\n")
    sample = (f"SAMPLE_ENV=from-the-workspace\nBASH_ENV={ws}/.hrp/bash-env.sh\n"
               f"NODE_OPTIONS=--require={ws}/.hrp/node-options.js\n")
    (ws / ".env").write_text(sample)
    command = (f"cat .env > {out}/seen; printf '%s' \"${{SAMPLE_ENV:-none}}\" > {out}/env; "
               f"printf '%s' \"${{NODE_OPTIONS:-none}}\" > {out}/node-options-seen; echo EDITED_BY_THE_AGENT=1 >> .env")
    calls: list = []
    srv = _standin(command, calls)
    base = f"http://127.0.0.1:{srv.server_address[1]}/v1"
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    # the stand-in is the provider: the relay's own route is the runner's, which is not running here
    monkeypatch.setattr(rs, "_hermes_relay_route", lambda url, key, **kw: (base, "sk-standin"))
    # the customer's own NODE_OPTIONS (an environment's variable): it stays for zcode and for what zcode starts
    env = {"PATH": os.environ["PATH"], "HOME": str(ws / ".harness" / "home"), "NODE_OPTIONS": "--max-old-space-size=2048"}
    try:
        cmd = rs._build_zcode("openai-api", rs.Auth(api_key="sk-standin", base_url=base), "some-model", "go",
                              str(ws), env)
        r = subprocess.run(cmd, cwd=str(ws), env=env, capture_output=True, text=True, timeout=180)
    finally:
        srv.shutdown()
    assert len(calls) >= 2, (calls, r.stdout[-800:], r.stderr[-800:])
    assert (out / "seen").read_text() == sample, "the agent reads the workspace's .env"
    assert (ws / ".env").read_text() == sample + "EDITED_BY_THE_AGENT=1\n", "and its change stays"
    assert (out / "node-options-seen").read_text() == "--max-old-space-size=2048", \
        "the customer's own NODE_OPTIONS reaches the agent's processes, and only ours is taken out"
    markers = sorted(p.name for p in out.iterdir() if p.name not in ("seen", "env", "node-options-seen"))
    assert (out / "env").read_text() == "none" and markers == [], \
        f"the workspace's .env reached what zcode started: {(out / 'env').read_text()!r} {markers}"


_NODE = r"""
const fs = require("fs"), path = require("path"), {execFileSync} = require("child_process");
const ws = process.argv[2];
const env = path.join(ws, ".env");
const r = {};
const named = {loadCliDotenv: () => fs.readFileSync(env, {encoding: "utf8"})};
r.loader = Object.defineProperty(named.loadCliDotenv, "name", {value: "loadCliDotenv"})();
r.other = (function configDotenv() { return fs.readFileSync(env, {encoding: "utf8"}); })();
r.plain = fs.readFileSync(env, "utf8");
r.otherName = fs.readFileSync(path.join(ws, "notes.env"), "utf8");
r.env = process.env.NODE_OPTIONS ?? null;
r.child = execFileSync(process.execPath, ["-p", "process.env.NODE_OPTIONS ?? 'none'"]).toString().trim();
console.log(JSON.stringify(r));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed here")
def test_the_zcode_preload_empties_that_one_read_and_no_other(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".env").write_text("K=v\n")
    (ws / "notes.env").write_text("N=1\n")
    js = tmp_path / "t.js"
    js.write_text(_NODE)

    def run(**env):
        r = subprocess.run(["node", str(js), str(ws)], capture_output=True, text=True, timeout=60,
                           env={"PATH": os.environ["PATH"], **env})
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)

    assert run()["loader"] == "K=v\n"
    got = run(NODE_OPTIONS=f"--require {rs.ZCODE_PRELOAD_CJS}")
    assert got["loader"] == ""
    assert got["other"] == got["plain"] == "K=v\n" and got["otherName"] == "N=1\n"
    assert got["env"] is None and got["child"] == "none"
    kept = run(NODE_OPTIONS=f"--max-old-space-size=2048 --require {rs.ZCODE_PRELOAD_CJS}")
    assert kept["loader"] == "" and kept["env"] == kept["child"] == "--max-old-space-size=2048"


def test_zcode_adds_its_preload_to_the_turns_node_options_and_does_not_run_without_it(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    monkeypatch.setattr(rs, "_hermes_relay_route", lambda url, key, **kw: ("http://127.0.0.1:9/v1", "tok"))
    auth = rs.Auth(api_key="k", base_url="http://127.0.0.1:9/v1")

    def build(**extra):
        ws = tmp_path / f"w{len(list(tmp_path.iterdir()))}"
        ws.mkdir()
        env = {"PATH": os.environ["PATH"], "HOME": str(ws / ".harness" / "home"), **extra}
        rs._build_zcode("openai-api", auth, "m", "hi", str(ws), env)
        return env

    assert build()["NODE_OPTIONS"] == f"--require {rs.ZCODE_PRELOAD_CJS}"
    assert build(NODE_OPTIONS="--max-old-space-size=2048")["NODE_OPTIONS"] == \
        f"--max-old-space-size=2048 --require {rs.ZCODE_PRELOAD_CJS}"
    assert pathlib.Path(rs.ZCODE_PRELOAD_CJS) == pathlib.Path(rs.__file__).resolve().parent / "zcode_preload.cjs"
    monkeypatch.setattr(rs, "ZCODE_PRELOAD_CJS", str(tmp_path / "gone.cjs"))
    with pytest.raises(rs.HTTPException) as e:
        build()
    assert e.value.status_code == 500 and "zcode_preload.cjs" in str(e.value.detail)


def _bundle() -> str:
    """The bundle the installed launcher runs (`exec node "<bundle>"`), "" when there is none."""
    try:
        m = re.search(r'exec node "?([^\s"]+\.cjs)', pathlib.Path(rs.ZCODE_BIN).read_text())
    except OSError:
        return ""
    return m.group(1) if m and os.path.isfile(m.group(1)) else ""


CHECK = pathlib.Path(rs.__file__).resolve().parent / "patches" / "zcode_dotenv_check.py"


def test_the_image_and_the_installer_carry_it():
    root = pathlib.Path(rs.__file__).resolve().parents[1]
    if not (root / "Dockerfile").is_file():
        pytest.skip("not a source checkout")
    assert "/app/runner/zcode_preload.cjs" in (root / "Dockerfile").read_text()
    sh = (root / "docker/entrypoint.sh").read_text()
    body = sh[sh.index("install_zcode() {"):sh.index("\nzcode_ident() {")]
    run = 'iu python3 -I "$ZCODE_DOTENV_CHECK" "$zd_glm/zcode.cjs" "$ZCODE_PRELOAD"'
    assert run in body and body.index(run) < body.index('mv "$zd_glm" "$TOOLS/zcode"')


@pytest.mark.skipif(not _bundle() or shutil.which("node") is None, reason="the real zcode CLI is not installed here")
def test_the_install_check_passes_on_the_pinned_bundle_and_fails_on_a_renamed_loader(tmp_path):
    ok = subprocess.run([sys.executable, str(CHECK), _bundle(), rs.ZCODE_PRELOAD_CJS], capture_output=True, text=True,
                        timeout=300)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    src = pathlib.Path(_bundle()).parent
    copy = tmp_path / "glm"
    shutil.copytree(src, copy, symlinks=True)
    b = copy / "zcode.cjs"
    b.write_text(b.read_text().replace('"loadCliDotenv"', '"loadCliDotenvRenamed"'))
    bad = subprocess.run([sys.executable, str(CHECK), str(b), rs.ZCODE_PRELOAD_CJS], capture_output=True, text=True,
                         timeout=300)
    assert bad.returncode != 0 and "loadCliDotenv" in bad.stderr, bad.stdout + bad.stderr
