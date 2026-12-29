"""The container is healthy when a person can use it: the gateway answers AND the console's sign-in page does. The command is
the Dockerfile's own, run here against two small servers."""
import contextlib
import http.server
import pathlib
import re
import subprocess
import threading

import pytest

DOCKERFILE = pathlib.Path(__file__).resolve().parents[2] / "Dockerfile"


@contextlib.contextmanager
def answers(path: str, status: int):
    class One(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status if self.path == path else 404)
            self.end_headers()

        def log_message(self, *_a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), One)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(("gateway", "console", "healthy"), [(200, 200, True), (200, 503, False), (503, 200, False), (200, None, False)])
def test_healthy_needs_the_gateway_and_the_console(gateway, console, healthy):
    command = re.search(r"^HEALTHCHECK .*\\\n\s+CMD (.+)$", DOCKERFILE.read_text(), re.MULTILINE)[1]
    assert "127.0.0.1:8080/" in command
    with answers("/healthz", gateway) as g, answers("/login", console or 503) as c:
        port = c if console else 1                  # nothing listens on port 1
        done = subprocess.run(["sh", "-c", command.replace("127.0.0.1:8080/", f"127.0.0.1:{g}/")], timeout=20, capture_output=True,
                              env={"PATH": "/usr/bin:/bin", "PORT": str(port)})
    assert (done.returncode == 0) is healthy, done.stderr
