"""The first start installs several agents at once. None waits for another, none stops another, and what needs a finished
install runs after the last one ended."""
import re

import pytest
from test_first_start_page import EP, _bash4, _fn

FNS = "\n".join(_fn(n) for n in ("starting_note", "starting_now", "starting_done", "installs_below", "install_base", "install_now", "try_install", "current"))
SETUP = """set -euo pipefail
T={t}; STAMPS=$T/stamps; STARTING_DIR=""; INSTALL_CURL_HOME=""; INSTALLS_AT_ONCE={n}
declare -A STAMP_WANT=() INSTALL_PIDS=()
root_dir() {{ mkdir -p "$1"; }}
backend_bin() {{ echo "$T/bin-$1"; }}
install_env_only() {{ :; }}
install_as_uid() {{ shift; "$@"; }}
"""
GO = """
sleep 30 & PAGE=$!
job() { echo x >> $T/running; echo "$(wc -l < $T/running)" >> $T/most; sleep 0.6; sed -i 1d $T/running; [ "$1" != b ] || { echo "no network for b"; return 1; }; printf '#!/bin/sh\\n' > $T/bin-$1; chmod 755 $T/bin-$1; }
sed() { ( command flock 8; command sed "$@" ) 8>$T/lock; }
for x in a b c d e; do current $x "v1" || { echo "installing $x"; install_base $x "Agent $x" job $x || true; }; done
installs_below 1
kill -0 $PAGE && echo "the page is still up"; kill $PAGE
for x in a b c d e; do printf '%s=%s ' $x "$(cat $STAMPS/$x 2>/dev/null || echo none)"; done; echo
echo "at once $(sort -n $T/most | tail -1)"
current a v1 && echo "a is current"
"""


@pytest.mark.parametrize("n", [1, 3])
def test_so_many_run_at_once_and_a_failed_one_stops_nobody(tmp_path, n):
    r = _bash4(SETUP.format(t=tmp_path, n=n) + FNS + GO)
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert "a=v1 b=none c=v1 d=v1 e=v1" in out and "the page is still up" in out and "a is current" in out
    assert int(re.search(r"at once (\d+)", out)[1]) == n
    assert "WARN: could not install Agent b — it will not be available:\n[harnessrouter]   no network for b\n" in out
    assert [bool(re.search(rf"Agent {x} is installed \(\d+ s\)", out)) for x in "abcde"] == [True, False, True, True, True]
    if n == 1:                                          # one after another: each ends before the next begins
        assert out.index("Agent a is installed") < out.index("installing b") < out.index("could not install Agent b") < out.index("installing c")


@pytest.mark.parametrize("cores, free_mb, limit, used, asked, want", [
    (4, 16000, "max", 0, "", 3), (2, 16000, "max", 0, "", 2), (1, 16000, "max", 0, "", 1),
    (4, 3200, "max", 0, "", 2), (4, 900, "max", 0, "", 1), (8, 16000, str(4 << 30), 1 << 30, "", 2),
    (4, 16000, "max", 0, "1", 1), (1, 900, "max", 0, "5", 5), (4, 16000, "max", 0, "many", 3)])
def test_fewer_at_once_on_a_smaller_machine(tmp_path, cores, free_mb, limit, used, asked, want):
    (tmp_path / "meminfo").write_text(f"MemTotal: 99999999 kB\nMemAvailable: {free_mb * 1024} kB\n")
    (tmp_path / "max").write_text(f"{limit}\n")
    (tmp_path / "current").write_text(f"{used}\n")
    fn = _fn("installs_at_once")
    for a, b in (("/proc/meminfo", "meminfo"), ("/sys/fs/cgroup/memory.max", "max"), ("/sys/fs/cgroup/memory.current", "current")):
        assert fn.count(a) == 1
        fn = fn.replace(a, str(tmp_path / b))
    r = _bash4(f"set -euo pipefail\nnproc() {{ echo {cores}; }}\nHR_INSTALLS_AT_ONCE='{asked}'\n{fn}\ninstalls_at_once")
    assert r.stdout.strip() == str(want), r.stderr


def test_what_reads_a_finished_install_comes_after_the_last_one():
    body = _fn("install_backends")
    end = body.index("\n  installs_below 1\n")
    assert end > body.rindex("install_base ")
    assert all(m.start() > end for m in re.finditer(r"export HR_|\$TOOLS/[a-z-]*venv|chromium_libs|chromium_current", body))


def test_apt_runs_for_one_at_a_time():
    """dpkg fails while another holds its lock, so every apt-get stands in a function that only apt_alone calls."""
    for name in ("chromium_libs", "dassi_browser"):
        assert _fn(name) == f"{name}() {{ apt_alone {name}_now; }}" and "apt-get" in _fn(f"{name}_now")
        assert len(re.findall(rf"\b{name}_now\b", EP)) == 2
    calls = [ln for ln in EP.splitlines() if "apt-get" in ln and not ln.lstrip().startswith("#")]
    assert len(calls) == 4 and all(ln in _fn("chromium_libs_now") + _fn("dassi_browser_now") for ln in calls)
