"""Every download an install makes finishes or fails: none may hang the instance's start.

0.44.0-rc.1 (2026-12-07): two of three fresh instances sat 27 minutes on one installer's `curl -fsSL`,
the vendor CDN's connection open and silent mid-file, and the server never started. Every installer
uses a bare curl, so the rule is one file every install's curl reads (CURL_HOME in try_install's
subshell), not a flag on each call site, which a new installer would forget."""
import pathlib
import re

EP = (pathlib.Path(__file__).resolve().parents[2] / "docker" / "entrypoint.sh").read_text()


def _curlrc() -> list[str]:
    start = EP.index('INSTALL_CURL_HOME="$(mktemp -d)"')
    end = EP.index('> "$INSTALL_CURL_HOME/.curlrc"', start)
    block = EP[start:end]
    return [s for s in re.findall(r"'([^']+)'", block) if s != "%s\\n"]


def test_a_stalled_or_unreachable_download_is_abandoned_and_retried():
    rc = dict((line.split(" = ") + [""])[:2] for line in _curlrc())
    assert int(rc["connect-timeout"]) <= 60
    assert int(rc["speed-limit"]) > 0 and int(rc["speed-time"]) <= 300   # silence ends a transfer
    assert int(rc["retry"]) >= 1 and "retry-all-errors" in rc            # and it is tried again


def test_every_install_runs_with_it_and_nothing_after_the_installs_does():
    body = EP[EP.index("try_install() {"):EP.index("\n}\n", EP.index("try_install() {"))]
    assert 'export CURL_HOME="$INSTALL_CURL_HOME"' in body
    # and the function stands alone (scripts/test-install-env.py runs it lifted out, under set -u)
    assert '"${INSTALL_CURL_HOME:-}"' in body
    # exported only inside the install's subshell: the instance's own requests keep curl's defaults
    assert not re.search(r"^export CURL_HOME", EP, re.M)
