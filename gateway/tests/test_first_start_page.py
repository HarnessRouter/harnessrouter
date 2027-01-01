"""While the agents install, the port answers: a page for a person, a 503 for a program, both with the real count. Before,
the first start's minutes looked like a broken container: nothing answered and Docker called it unhealthy."""
import json
import os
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


def _bash4(script: str) -> subprocess.CompletedProcess:
    bash = next((b for b in ("/usr/local/bin/bash", "/usr/bin/bash", "/bin/bash")
                 if pathlib.Path(b).exists() and subprocess.run([b, "-c", "declare -A x=()"], capture_output=True).returncode == 0), None)
    if not bash:
        assert not os.environ.get("CI"), "CI has bash 4 and must run this"
        pytest.skip("needs bash 4, which the image has")
    return subprocess.run([bash, "-c", script], capture_output=True, text=True, timeout=30)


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
    get.port = port
    yield get, tmp_path
    proc.terminate()
    proc.wait(10)


def _put(d, total, seen, *now):
    (d / "total").write_text(f"{total}\n")
    (d / "seen").write_text("".join(f"b{i}\n" for i in range(seen)))
    (d / "now").mkdir(exist_ok=True)
    for i, label in enumerate(now):
        (d / "now" / f"b{i}").write_text(f"{label}\n")


def test_the_counts_are_the_ones_on_disk_and_absent_when_there_are_none(page):
    get, d = page
    assert json.loads(get("/starting.json")[2]) == {"status": "starting"}
    _put(d, 30, 13, "OpenHands")                       # the thirteenth is being installed: twelve are done
    assert json.loads(get("/starting.json")[2]) == {"status": "starting", "done": 12, "total": 30, "now": "OpenHands"}
    _put(d, 30, 13, "OpenHands", "Pi")                 # two at once: neither is done
    assert json.loads(get("/starting.json")[2]) == {"status": "starting", "done": 11, "total": 30, "now": "OpenHands, Pi"}
    (d / "now" / "b0").unlink(); (d / "now" / "b1").unlink()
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
    fns = "\n".join(_fn(n) for n in ("starting_note", "starting_now", "starting_done", "starting_up", "starting_down", "current"))
    script = f"""set -euo pipefail
declare -A STAMP_WANT=(); STAMPS={tmp_path}/none; PY={sys.executable}; PORT=1; HR_BACKENDS=a,b,b,unknown
STARTING_DIR=""; STARTING_PID=""
backend_bin() {{ case "$1" in a|b) echo /nope/$1 ;; esac; }}
mktemp() {{ command mktemp -d {tmp_path}/s.XXXXXX; }}
setpriv() {{ :; }}; env() {{ exec sleep 60; }}; INSTALLS_AT_ONCE=1; installs_below() {{ :; }}
{fns}
starting_up; D=$STARTING_DIR; P=$STARTING_PID
current a one || true; starting_now a "Agent A"
echo "$(cat $D/total) $(cat $D/seen) $(cat $D/now/a)"; starting_done a; [ -z "$(ls $D/now)" ]; kill -0 $P && echo up
starting_down; kill -0 $P 2>/dev/null || echo down; [ -e "$D" ] || echo gone
current b two || echo quiet
"""
    r = _bash4(script)
    assert r.stdout.split("\n")[:5] == ["2 a Agent A", "up", "down", "gone", "quiet"], r.stderr


@pytest.mark.parametrize("breaks", ["mktemp() { return 1; }", "chmod() { return 1; }",
                                    "mktemp() { command mktemp -d $T/s.XXXXXX | tee $T/dir; command chmod 500 $(cat $T/dir); }; printf() { return 1; }"])
def test_a_page_that_cannot_start_never_stops_the_instance(tmp_path, breaks):
    fns = "\n".join(_fn(n) for n in ("starting_note", "starting_now", "starting_done", "starting_up", "starting_down"))
    r = _bash4(f"""set -euo pipefail
T={tmp_path}; PY=false; PORT=1; HR_BACKENDS=a; STARTING_DIR=""; STARTING_PID=""
backend_bin() {{ echo /nope; }}
mktemp() {{ command mktemp -d $T/s.XXXXXX; }}
env() {{ echo started; }}
{fns}
{breaks}
starting_up; starting_note a; starting_now a A; starting_done a; starting_down
echo "went on [$STARTING_DIR$STARTING_PID] $(ls -d $T/s.* 2>/dev/null | wc -l | tr -d ' ')"
""")
    assert r.returncode == 0 and r.stdout == "went on [] 0\n", (r.stdout, r.stderr)


def test_connections_are_bounded_and_come_back(page):
    get, d = page
    _put(d, 30, 3)
    port = get.port
    get("/starting.json")
    held = [socket.create_connection(("127.0.0.1", port), 5) for _ in range(64)]
    time.sleep(0.3)
    with socket.create_connection(("127.0.0.1", port), 5) as one_more:
        assert one_more.recv(10) == b""                # closed, not queued
    for s in held:
        s.close()
    time.sleep(0.3)
    assert get("/starting.json")[0] == 503


def test_every_agent_is_counted_and_the_page_leaves_before_the_console_starts():
    names = set(re.findall(r"^    ([a-z-]+)\)\s+echo ", _fn("backend_bin"), re.M))
    asked = set(re.findall(r"! current ([a-z-]+) ", EP))
    assert len(names) > 30 and names == asked
    order = [EP.index(x) for x in ("\nstarting_up\ninstall_backends\n", "\nstarting_down\n", "exec node --require /app/console-peer.cjs server.js")]
    assert order == sorted(order)
    # no secret in its environment, and a uid no other process of the instance has
    assert "env -i" in _fn("starting_up") and EP.count("--reuid=65533") == 1 and "--reuid=65533" in _fn("starting_up")


def test_docker_waits_longer_than_a_first_start_before_it_says_unhealthy():
    minutes = int(re.search(r"--start-period=(\d+)m", (ROOT / "Dockerfile").read_text())[1])
    assert minutes >= 30
