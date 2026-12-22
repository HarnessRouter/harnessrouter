"""While the agents install, the port answers: a page for a person, a 503 for a program, both with the real count. Before,
the first start's minutes looked like a broken container: nothing answered and Docker called it unhealthy."""
import json
import pathlib
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
EP = (ROOT / "docker" / "entrypoint.sh").read_text()
LOGO = ROOT / "ui" / "public" / "harnessrouter-wordmark.svg"


def _fn(name: str) -> str:
    # one line, or up to the brace that stands alone at the start of a line
    m = re.search(rf"^{name}\(\)[ ]*\{{(?:[^\n]*\}}$|[ ]*\n.*?^\}}$)", EP, re.M | re.S)
    assert m, name
    return m[0]


@pytest.fixture
def page(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-I", str(ROOT / "docker" / "starting.py"), str(port), str(tmp_path), str(LOGO)])

    def get(path="/", accept="text/html", method="GET"):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"accept": accept}, method=method)
        for _ in range(100):
            try:
                urllib.request.urlopen(req, timeout=5)
                raise AssertionError("answered as if it were ready")
            except urllib.error.HTTPError as e:
                return e.code, dict((k.lower(), v) for k, v in e.headers.items()), e.read().decode()
            except urllib.error.URLError:
                time.sleep(0.05)
        raise AssertionError("no answer")
    yield get, tmp_path
    proc.terminate()
    proc.wait(10)


def _put(d, total, seen, now=""):
    (d / "total").write_text(f"{total}\n")
    (d / "seen").write_text("".join(f"b{i}\n" for i in range(seen)))
    (d / "now").write_text(f"{now}\n")


def test_the_counts_are_the_ones_on_disk_and_absent_when_there_are_none(page):
    get, d = page
    assert json.loads(get("/starting.json")[2]) == {"status": "starting"}
    _put(d, 30, 13, "OpenHands")                       # the thirteenth is being installed: twelve are done
    assert json.loads(get("/starting.json")[2]) == {"status": "starting", "done": 12, "total": 30, "now": "OpenHands"}
    _put(d, 30, 30)
    assert json.loads(get("/starting.json")[2])["done"] == 30


def test_a_person_gets_the_page_and_a_program_an_error_it_can_retry(page):
    get, d = page
    _put(d, 30, 13, "</script><b>x")
    code, head, body = get("/studio?x=1")
    assert code == 503 and head["retry-after"] == "15" and head["content-type"].startswith("text/html")
    assert "Installing your agents" in body and '"done": 12' in body and "<svg" in body
    assert body.count("</script>") == 1                # a name can't close the page's script
    for method, path in (("GET", "/api/harness/v1/models"), ("POST", "/v1/responses")):
        code, head, body = get(path, "application/json", method)
        assert code == 503 and head["retry-after"] == "15"
        assert json.loads(body)["error"]["message"].endswith("12 of 30 are done.")


def test_the_start_script_writes_the_counts_and_takes_the_page_down(tmp_path):
    """The script's own functions, run as they are: a page that is no longer there can't hold the console's port."""
    fns = "\n".join(_fn(n) for n in ("starting_note", "starting_now", "starting_up", "starting_down", "current"))
    script = f"""set -euo pipefail
declare -A STAMP_WANT=(); STAMPS={tmp_path}/none; PY={sys.executable}; PORT=1; HR_BACKENDS=a,b,b,unknown
STARTING_DIR=""; STARTING_PID=""
backend_bin() {{ case "$1" in a|b) echo /nope/$1 ;; esac; }}
mktemp() {{ command mktemp -d {tmp_path}/s.XXXXXX; }}
setpriv() {{ :; }}; env() {{ exec sleep 60; }}
{fns}
starting_up; D=$STARTING_DIR; P=$STARTING_PID
current a one || true; starting_now "Agent A"
echo "$(cat $D/total) $(cat $D/seen) $(cat $D/now)"; kill -0 $P && echo up
starting_down; kill -0 $P 2>/dev/null || echo down; [ -e "$D" ] || echo gone
current b two || echo quiet
"""
    bash = next((b for b in ("/opt/homebrew/bin/bash", "/usr/local/bin/bash", "/bin/bash")
                 if pathlib.Path(b).exists() and subprocess.run([b, "-c", "declare -A x=()"], capture_output=True).returncode == 0), None)
    if not bash:
        pytest.skip("needs bash 4, which the image has")
    r = subprocess.run([bash, "-c", script], capture_output=True, text=True, timeout=30)
    assert r.stdout.split("\n")[:5] == ["2 a Agent A", "up", "down", "gone", "quiet"], r.stderr


def test_every_agent_is_counted_and_the_page_leaves_before_the_console_starts():
    names = set(re.findall(r"^    ([a-z-]+)\)\s+echo ", _fn("backend_bin"), re.M))
    asked = set(re.findall(r"! current ([a-z-]+) ", EP))
    assert len(names) > 30 and names == asked
    order = [EP.index(x) for x in ("\nstarting_up\ninstall_backends\n", "\nstarting_down\n", "exec node server.js")]
    assert order == sorted(order)
    # no secret in its environment, and a uid no other process of the instance has
    assert "env -i" in _fn("starting_up") and EP.count("--reuid=65533") == 1 and "--reuid=65533" in _fn("starting_up")


def test_docker_waits_longer_than_a_first_start_before_it_says_unhealthy():
    minutes = int(re.search(r"--start-period=(\d+)m", (ROOT / "Dockerfile").read_text())[1])
    assert minutes >= 30
