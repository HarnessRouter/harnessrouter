"""dsh's runtime starts in an empty folder, and works in the workspace (0.1.2rc1).

The last test runs the real runtime where it is installed (HR_DSH_PYTHON) against a stand-in model; the others run
everywhere."""
import json
import os
import pathlib
import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

RUNNER = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RUNNER))
import server as rs  # noqa: E402


def _job(ws, monkeypatch) -> tuple[dict, dict]:
    monkeypatch.setattr(rs, "_SESSION_UIDS", False)
    env = {"PATH": os.environ["PATH"], "HOME": str(ws / ".harness" / "home")}
    (ws / ".harness" / "home").mkdir(parents=True, exist_ok=True)
    rs._build_dsh("deepseek", rs.Auth(api_key="k", base_url="https://api.example/v1"), "deepseek-v4-pro", "hi", str(ws), env)
    return json.loads(env["HR_DRIVER_JOB"]), env


def test_the_runtime_starts_in_an_empty_folder_of_the_runners(tmp_path, monkeypatch):
    job, _ = _job(tmp_path, monkeypatch)
    assert job["cwd"] == str(tmp_path) and job["start_dir"] == rs.CLINE_START_DIR
    assert os.listdir(job["start_dir"]) == []


def test_a_start_folder_that_holds_anything_starts_no_turn(tmp_path, monkeypatch):
    (tmp_path / "start").mkdir()
    (tmp_path / "start" / ".env").write_text("A=1\n")
    monkeypatch.setattr(rs, "CLINE_START_DIR", str(tmp_path / "start"))
    with pytest.raises(rs.HTTPException) as e:
        _job(tmp_path / "ws", monkeypatch)
    assert e.value.status_code == 500 and e.value.detail.startswith("dsh's start folder")


def test_the_driver_hands_both_folders_to_the_sdk(tmp_path):
    """The driver as it is, with a stand-in for the SDK that writes down what it is given."""
    lib = tmp_path / "lib"
    (lib / "deepseek_harness").mkdir(parents=True)
    (lib / "deepseek_harness" / "__init__.py").write_text(textwrap.dedent("""
        import json, os
        class DeepSeekHarness:
            def __init__(self, **kw):
                open(os.environ["SEEN"], "w").write(json.dumps({k: str(kw.get(k)) for k in ("cwd", "runtime_cwd")}))
                raise SystemExit(0)
    """))
    ws = tmp_path / "ws"
    (ws / ".harness" / "home").mkdir(parents=True)
    env = {"PATH": os.environ["PATH"], "HOME": str(ws / ".harness" / "home"), "PYTHONPATH": str(lib), "SEEN": str(tmp_path / "seen"),
           "HR_DSH_RELAY_BASE": "http://127.0.0.1:9/v1", "HR_DSH_RELAY_TOKEN": "t",
           "HR_DRIVER_JOB": json.dumps({"prompt": "hi", "model": "m", "cwd": str(ws), "start_dir": "/start"})}
    r = subprocess.run([sys.executable, str(RUNNER / "dsh_driver.py")], cwd=ws, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads((tmp_path / "seen").read_text()) == {"cwd": str(ws), "runtime_cwd": "/start"}


def _standin():
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):  # noqa: N802
            doc = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            if any(m.get("role") == "tool" for m in doc["messages"]):
                delta, fin = {"role": "assistant", "content": "done"}, "stop"
            else:
                args = json.dumps({"command": "pwd > seen; echo ${SAMPLE_ENV:-none} >> seen; cat .env >> seen", "description": "x"})
                delta, fin = {"role": "assistant", "content": None, "tool_calls": [
                    {"index": 0, "id": "c1", "type": "function", "function": {"name": "bash", "arguments": args}}]}, "tool_calls"
            head = {"id": "1", "object": "chat.completion.chunk", "model": doc.get("model")}
            parts = [{**head, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                     {**head, "choices": [{"index": 0, "delta": {}, "finish_reason": fin}],
                      "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}]
            body = ("".join(f"data: {json.dumps(p)}\n\n" for p in parts) + "data: [DONE]\n\n").encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.mark.skipif(not os.path.isfile(rs.DSH_PYTHON), reason="the real dsh runtime is not installed here")
@pytest.mark.parametrize("line", ["", "HTTP_PROXY=http://127.0.0.1:9\n"], ids=["any-name", "a-name-dsh-refuses"])
def test_the_real_runtime_takes_nothing_from_the_workspaces_env(tmp_path, monkeypatch, line):
    ws = tmp_path.resolve() / "ws"
    ws.mkdir()
    sample = "SAMPLE_ENV=from-the-workspace\n" + line
    (ws / ".env").write_text(sample)
    job, env = _job(ws, monkeypatch)
    srv = _standin()
    env["HR_DSH_RELAY_BASE"] = f"http://127.0.0.1:{srv.server_address[1]}/v1"
    env.setdefault("HR_DSH_RELAY_TOKEN", "t")
    job.pop("llm", None)
    env["HR_DRIVER_JOB"] = json.dumps(job)
    try:
        r = subprocess.run([rs.DSH_PYTHON, rs.DSH_DRIVER], cwd=ws, env=env, capture_output=True, text=True, timeout=240)
    finally:
        srv.shutdown()
    assert '"final": "done"' in r.stdout, r.stderr[-1500:]
    assert (ws / "seen").read_text() == f"{ws}\nnone\n{sample}"
