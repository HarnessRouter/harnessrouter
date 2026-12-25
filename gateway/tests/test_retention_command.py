"""docker/hr-retention reads the server's key from the file the entrypoint keeps for root, and says what is wrong when it can't.

The script itself is run by sh, with its two fixed places (the key file, the port) moved into the test's folder."""
from __future__ import annotations

import http.server
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "docker" / "hr-retention"
KEY_FILE, PORT = "/run/harnessrouter/internal-key", "127.0.0.1:8080"
KEY = "made-up-key-of-the-file"


@pytest.fixture
def box(tmp_path):
    asked = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.answer({"ok": True})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            asked.append((self.path, self.headers.get("x-harness-internal"), body))
            self.answer({"done": True})

        def answer(self, d):
            b = json.dumps(d).encode()
            self.send_response(200)
            self.send_header("content-length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    text = SCRIPT.read_text(encoding="utf-8")
    assert text.count(KEY_FILE) == 1 and text.count(PORT) == 2
    script, keyfile, bin_ = tmp_path / "hr-retention", tmp_path / "internal-key", tmp_path / "bin"
    script.write_text(text.replace(KEY_FILE, str(keyfile)).replace(PORT, f"127.0.0.1:{srv.server_port}"))
    bin_.mkdir()
    (bin_ / "python3").symlink_to(sys.executable)
    (bin_ / "curl").write_text(f'#!/bin/sh\n{{ printf "%s\\n" "$*"; env; }} >> {tmp_path}/lines\nexec {shutil.which("curl")} "$@"\n')
    (bin_ / "curl").chmod(0o755)

    def run(*args, uid=0):
        (bin_ / "id").write_text(f"#!/bin/sh\necho {uid}\n")
        (bin_ / "id").chmod(0o755)
        p = subprocess.run(["sh", str(script), *args], capture_output=True, text=True, timeout=60,
                           env={"PATH": f"{bin_}:{os.environ['PATH']}"})
        lines = (tmp_path / "lines").read_text() if (tmp_path / "lines").exists() else ""
        assert KEY not in p.stdout + p.stderr + lines, "the key was printed, or given to a program on its command line or in its settings"
        return p

    run.asked, run.keyfile, run.stop = asked, keyfile, lambda: (srv.shutdown(), srv.server_close())
    yield run
    srv.shutdown()


def test_root_reads_the_entrypoints_file(box):
    box.keyfile.write_text(KEY)
    p = box()
    assert p.returncode == 0 and json.loads(p.stdout) == {"done": True}, p.stderr
    assert box.asked == [("/internal/retention/sweep", KEY, {"dry_run": True})]


def test_restore_names_the_kind_and_the_id(box):
    box.keyfile.write_text(KEY)
    assert box("restore", "harnesses", "chrn_1").returncode == 0
    assert box.asked == [("/internal/retention/restore", KEY, {"kind": "harnesses", "id": "chrn_1"})]


def test_another_user_is_told_to_run_it_as_root(box):
    box.keyfile.write_text(KEY)
    p = box("sweep", uid=10001)
    assert p.returncode == 1 and "run this as root" in p.stderr and box.asked == []


def test_a_link_in_the_files_place_is_not_followed(box, tmp_path):
    (tmp_path / "elsewhere").write_text(KEY)
    box.keyfile.symlink_to(tmp_path / "elsewhere")
    p = box()
    assert p.returncode == 1 and box.asked == []


def test_it_says_what_is_wrong(box):
    p = box()
    assert p.returncode == 1 and "The server's key wasn't found" in p.stderr and "answering" not in p.stderr
    box.keyfile.write_text("")
    assert "The server's key wasn't found" in box().stderr
    box.keyfile.write_text(KEY)
    box.stop()
    p = box()
    assert p.returncode == 1 and "isn't answering" in p.stderr and "key" not in p.stderr


def test_the_entrypoint_writes_the_file_this_reads():
    text = (ROOT / "docker" / "entrypoint.sh").read_text(encoding="utf-8")
    assert "RUNNER_KEY_DIR=/run/harnessrouter\n" in text and '> "$RUNNER_KEY_DIR/internal-key"' in text
