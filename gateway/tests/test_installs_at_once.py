"""The first start installs several agents at once. None waits for another, none stops another, and what needs a finished
install runs after the last one ended."""
import re

import pytest
from test_first_start_page import EP, _bash4, _fn

FNS = "\n".join(_fn(n) for n in ("starting_note", "starting_now", "starting_done", "install_ended", "installs_below", "install_base", "install_now", "try_install", "current", "after_earlier_commands", "apt_alone"))
SETUP = """set -euo pipefail
T={t}; STAMPS=$T/stamps; STARTING_DIR=""; INSTALL_CURL_HOME=""; INSTALLS_AT_ONCE={n}
declare -A STAMP_WANT=() INSTALL_PIDS=(); INSTALLS_DIR=$T/runs; mkdir $T/runs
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
    assert "cut off" not in out                         # b failed and said why itself
    assert "a=v1 b=none c=v1 d=v1 e=v1" in out and "the page is still up" in out and "a is current" in out
    assert int(re.search(r"at once (\d+)", out)[1]) == n
    assert "WARN: could not install Agent b — it will not be available:\n[harnessrouter]   no network for b\n" in out
    assert [bool(re.search(rf"Agent {x} is installed \(\d+ s\)", out)) for x in "abcde"] == [True, False, True, True, True]
    if n == 1:                                          # one after another: each ends before the next begins
        assert out.index("Agent a is installed") < out.index("installing b") < out.index("could not install Agent b") < out.index("installing c")


@pytest.mark.parametrize("cores, free_mb, limit, used, asked, want", [
    (4, 16000, "max", 0, "", 3), (2, 16000, "max", 0, "", 2), (1, 16000, "max", 0, "", 1),
    (4, 3200, "max", 0, "", 3), (4, 2900, "max", 0, "", 2), (4, 900, "max", 0, "", 1), (8, 16000, str(4 << 30), 2 << 30, "", 2),
    (4, 16000, "max", 0, "1", 1), (1, 900, "max", 0, "5", 5), (4, 16000, "max", 0, "many", 3),
    ("4 of 1.0", 16000, "max", 0, "", 1), ("8 of 2.5", 16000, "max", 0, "", 2), ("2 of 4.0", 16000, "max", 0, "", 2), ("8 of 0.5", 16000, "max", 0, "", 1)])
def test_fewer_at_once_on_a_smaller_machine(tmp_path, cores, free_mb, limit, used, asked, want):
    (tmp_path / "meminfo").write_text(f"MemTotal: 99999999 kB\nMemAvailable: {free_mb * 1024} kB\n")
    (tmp_path / "max").write_text(f"{limit}\n")
    (tmp_path / "current").write_text(f"{used}\n")
    cores, _, share = str(cores).partition(" of ")            # what `docker run --cpus` leaves of them
    (tmp_path / "cpu").write_text(f"{int(float(share) * 100000)} 100000\n" if share else "max 100000\n")
    fn = _fn("installs_at_once")
    for a, b in (("/proc/meminfo", "meminfo"), ("/sys/fs/cgroup/memory.max", "max"), ("/sys/fs/cgroup/memory.current", "current"), ("/sys/fs/cgroup/cpu.max", "cpu")):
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


@pytest.mark.parametrize("n", [1, 3])
def test_two_that_want_one_command_the_earlier_has_it_however_slow(tmp_path, n):
    """`slow` comes first and takes longest; `quick` is done long before and wants the same name."""
    go = """
TOOLS=$T/tools; mkdir -p $TOOLS/bin
backend_bin() { case "$1" in venv) echo $TOOLS/venv/bin/x ;; *) echo $TOOLS/bin/$1 ;; esac; }
npm() { sleep $2; after_earlier_commands; [ ! -e $TOOLS/bin/both ] || { echo "both is another base's"; return 1; }; echo "$1" > $TOOLS/bin/both; : > $TOOLS/bin/$1; chmod 755 $TOOLS/bin/$1; }
venv() { sleep 3; echo "$SECONDS" > $T/venv-ended; mkdir -p $TOOLS/venv/bin; : > $TOOLS/venv/bin/x; chmod 755 $TOOLS/venv/bin/x; }
current venv v1 || install_base venv Venv venv
current slow v1 || install_base slow Slow npm slow 1.2
current quick v1 || install_base quick Quick npm quick 0
installs_below 1
echo "both is $(cat $TOOLS/bin/both)'s, left $(ls $INSTALLS_DIR | wc -l | tr -d ' ')"
"""
    r = _bash4(SETUP.format(t=tmp_path, n=n) + FNS + go)
    assert r.returncode == 0 and "both is slow's, left 0" in r.stdout, (r.stdout, r.stderr)
    assert "Slow is installed" in r.stdout and "could not install Quick" in r.stdout
    if n == 3:                                          # nobody waits for one that puts no command there
        assert r.stdout.index("could not install Quick") < r.stdout.index("Venv is installed")


@pytest.mark.parametrize("earlier, limit, least, most", [("me=$BASHPID; up=$(ps -o ppid= -p $me); echo killed > $T/killed; kill -9 $up $me", 900, 0, 3), ("sleep 5; false", 2, 2, 4)],
                         ids=["it-was-killed", "it-hangs"])
def test_an_earlier_one_that_never_tidies_up_holds_nobody(tmp_path, earlier, limit, least, most):
    go = """
TOOLS=$T/tools; mkdir -p $TOOLS/bin $STAMPS $T/page/now; STARTING_DIR=$T/page; backend_bin() { echo $TOOLS/bin/$1; }
echo older > $TOOLS/bin/first; chmod 755 $TOOLS/bin/first; echo v0 > $STAMPS/first      # an earlier version of it is on the volume
first() { sleep 0.5; EARLIER; }
npm() { after_earlier_commands; echo "$SECONDS" > $T/linked; : > $TOOLS/bin/$1; chmod 755 $TOOLS/bin/$1; }
current first v1 || install_base first First first
current later v1 || install_base later Later npm later
installs_below 1; [ ! -e $TOOLS/bin/first ] || echo "first is still there"; [ -z "$(ls $T/page/now)" ] || echo "the page still names one"
echo "linked after $(cat $T/linked), left $(ls $INSTALLS_DIR | wc -l | tr -d ' ')"
""".replace("EARLIER", earlier)
    assert FNS.count("SECONDS + 900") == 1
    r = _bash4(SETUP.format(t=tmp_path, n=3) + FNS.replace("SECONDS + 900", f"SECONDS + {limit}") + go)
    said = re.search(r"linked after (\d+), left 0", r.stdout)
    assert (tmp_path / "killed").exists() == ("kill" in earlier) and ("could not install First" in r.stdout) != ("kill" in earlier), r.stdout
    assert ("WARN: the install of first was cut off before its end" in r.stdout) == ("kill" in earlier), r.stdout
    assert "still" not in r.stdout and "install of later was cut off" not in r.stdout
    assert r.returncode == 0 and "Later is installed" in r.stdout and said and least <= int(said[1]) <= most, (r.stdout, r.stderr)


def test_the_apt_lock_is_waited_for_and_not_handed_on(tmp_path):
    """What a package starts and leaves running doesn't keep the lock, and one that waits too long says so and goes on."""
    fn = _fn("apt_alone").replace("/run/harnessrouter-apt.lock", str(tmp_path / "lock")).replace("-w 900", "-w 1")
    r = _bash4(f"""set -euo pipefail
{fn}
leaves() {{ sleep 20 >/dev/null 2>&1 & echo "$!" > {tmp_path}/left; }}
apt_alone leaves; apt_alone echo "second had it"
flock {tmp_path}/lock sleep 4 & sleep 0.5
apt_alone echo never || echo "went on"
kill "$(cat {tmp_path}/left)"; wait
""")
    assert r.returncode == 0, r.stderr
    assert "second had it" in r.stdout and "another install has used apt" in r.stdout and r.stdout.rstrip().endswith("went on") and "never" not in r.stdout
