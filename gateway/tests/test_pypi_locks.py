"""Every Python base installs from a hashed lock, and its own pins are the ones the lock covers (#623).

docker/entrypoint.sh installs a Python base from docker/locks/<base>.lock.txt only when the base's
requirements are exactly the ones in <base>.in; anything else is treated as an operator's override and
installed unlocked, with an "unverified" stamp and one WARN line. So a pin bumped in the script and not
in the .in (or the other way round) would not fail anything: every volume would quietly go back to an
unverified install. These tests evaluate the script's own default pins and hold them to the .in files,
and hold each lock to what --require-hashes on the image's pip can actually install."""
import hashlib
import os
import pathlib
import re
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[2]
LOCKS = ROOT / "docker" / "locks"
ENTRY = (ROOT / "docker" / "entrypoint.sh").read_text()

# base → the array of requirements docker/entrypoint.sh builds for it
PINNED = {
    "aider": "AIDER_REQS", "qoder": "QODER_REQS", "cheetahclaws": "CHEETAHCLAWS_REQS",
    "systemone": "SYSTEMONE_REQS", "openhands": "OPENHANDS_REQS", "opensquilla": "OPENSQUILLA_REQS",
    "nanobot": "NANOBOT_REQS", "dsh": "DSH_REQS", "hermes": "HERMES_REQS",
    "realtime": "REALTIME_REQS", "vimax": "VIMAX_REQS", "deeptutor": "DEEPTUTOR_REQS",
}
LOCKED = sorted(p.name[: -len(".lock.txt")] for p in LOCKS.glob("*.lock.txt"))
REQ = re.compile(r"^(\S+?)(?:==(\S+)| @ (\S+))(.*?)(?: \\)?$")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirement_lines(text: str):
    return [l for l in text.splitlines() if l and not l[0].isspace() and not l.startswith("#")]


def _defaults() -> dict[str, str]:
    """What each base's requirements are with no HR_* override set: the script's own assignments,
    evaluated by bash in an empty environment."""
    names = "|".join(v.removesuffix("_REQS") for v in PINNED.values())
    lines = [l for l in ENTRY.splitlines()
             if re.match(rf"^({names})_[A-Z0-9_]+=", l) or l.startswith('if [ "$SYSTEMONE_PIN" =')]
    script = "\n".join(lines) + "\n" + "\n".join(
        f'printf "%s\\t%s\\n" {base} "${{{var}[*]}}"' for base, var in PINNED.items())
    out = subprocess.run(["env", "-i", "bash", "-c", script], capture_output=True, text=True, check=True)
    return dict(l.split("\t", 1) for l in out.stdout.splitlines())


def test_every_base_installed_from_a_lock_has_one():
    code = "\n".join(l for l in ENTRY.splitlines() if not l.lstrip().startswith("#"))
    used = set(re.findall(r'\b(?:install_pinned_venv|is_locked) ([a-z][a-z0-9-]*) ', code))
    used = {u for u in used if not u.startswith('"')}
    for base in sorted(used | set(PINNED)):
        assert (LOCKS / f"{base}.in").is_file(), f"docker/locks/{base}.in is missing"
        assert (LOCKS / f"{base}.lock.txt").is_file(), f"docker/locks/{base}.lock.txt is missing"


def test_the_scripts_default_pins_are_the_ones_each_lock_was_compiled_from():
    defaults = _defaults()
    for base in PINNED:
        compiled_from = " ".join(_requirement_lines((LOCKS / f"{base}.in").read_text()))
        assert defaults[base] == compiled_from, (
            f"{base}: entrypoint.sh asks for {defaults[base]!r} but {base}.lock.txt was compiled from "
            f"{compiled_from!r}; every volume would install it unverified")


def _overrides(base: str) -> dict[str, str]:
    """docker/locks/<base>.overrides, which scripts/lock-pypi.sh passes as --override, by name."""
    path = LOCKS / f"{base}.overrides"
    if not path.is_file():
        return {}
    return {_norm(n): v for n, v in (l.split("==", 1) for l in _requirement_lines(path.read_text()))}


def _pinned(lock: str) -> dict[str, str]:
    return {_norm(n): v for n, v in re.findall(r"^(\S+)==(\S+) ", lock, re.M)}


def test_each_lock_holds_its_direct_pins():
    for base in LOCKED:
        lock = (LOCKS / f"{base}.lock.txt").read_text()
        # An override wins over a direct pin too: agentzero.in is upstream's list as it stands, with its
        # mcp==1.27.0, and the lock holds the override's mcp.
        overrides = _overrides(base)
        for req in _requirement_lines((LOCKS / f"{base}.in").read_text()):
            m = REQ.match(req)
            if not m:   # a range (Agent Zero's floors): the constraints decide it, the lock records it
                continue
            name = re.sub(r"\[.*\]", "", m.group(1))
            if m.group(2):
                want = overrides.get(_norm(name), m.group(2))
                assert _pinned(lock).get(_norm(name)) == want, f"{base}.lock.txt does not pin {name}=={want}"
            elif m.group(3):
                assert f"{name} @ {m.group(3)} " in lock, f"{base}.lock.txt does not name {m.group(3)}"


def test_each_lock_holds_its_overrides():
    """An override added and not re-locked would change nothing a volume installs."""
    for path in sorted(LOCKS.glob("*.overrides")):
        base = path.name[: -len(".overrides")]
        pinned = _pinned((LOCKS / f"{base}.lock.txt").read_text())
        for name, version in _overrides(base).items():
            assert pinned.get(name) == version, f"{base}.lock.txt does not pin {name}=={version} ({path.name})"


def test_every_distribution_in_every_lock_is_hashed():
    for base in LOCKED + ["build"]:
        text = (LOCKS / f"{base}.lock.txt").read_text()
        blocks = re.split(r"\n(?=\S)", text.strip())
        for block in blocks:
            if block.startswith("#"):
                continue
            assert "--hash=sha256:" in block, f"{base}.lock.txt: {block.splitlines()[0]} has no hash"


def test_the_new_locks_carry_no_environment_markers():
    # A `platform_release >= '19.0'` marker (macOS) makes the image's pip parse the host kernel's
    # release ("6.8.0-1070-gcp") as a version and crash. scripts/lock-pypi.sh resolves for the image's
    # two Linux platforms, which writes no markers at all.
    for base in list(PINNED) + ["agentzero", "build"]:
        for line in _requirement_lines((LOCKS / f"{base}.lock.txt").read_text()):
            assert " ; " not in line, f"{base}.lock.txt carries a marker: {line}"


def test_only_named_distributions_are_built_from_source():
    assert "--only-binary=:all:" in ENTRY
    assert "--no-build-isolation" in ENTRY  # the backend for those comes from build.lock.txt
    # the build backend's own lock holds setuptools and nothing it would fetch at build time
    assert [REQ.match(l).group(1) for l in _requirement_lines((LOCKS / "build.lock.txt").read_text())] == ["setuptools"]


def test_no_lock_names_another_index_or_an_unnamed_url():
    """A lock line is a distribution and its hashes, nothing else: an --index-url, --extra-index-url,
    --find-links or --trusted-host in a lock would move where pip fetches from, under the same hashes'
    authority. A direct URL is allowed only for the two distributions that have no PyPI release here:
    the release wheels of opensquilla, systemone and the Realtime Harness, all on github.com and
    all hashed."""
    named = {"opensquilla": "https://github.com/TokenRhythm/opensquilla/releases/download/",
             "systemone-harness": "https://github.com/HarnessRouter/SystemOneHarness/releases/download/",
             "realtime-harness": "https://github.com/HarnessRouter/RealtimeHarness/releases/download/"}
    for path in sorted(LOCKS.glob("*.lock.txt")):
        for line in path.read_text().splitlines():
            s = line.strip()
            assert not re.match(r"^(-i|-f|--index-url|--extra-index-url|--find-links|--trusted-host|--no-index)\b", s), \
                f"{path.name}: {s}"
            m = re.match(r"^(\S+?)(?:\[[^\]]*\])? @ (\S+)", s)
            if m:
                assert m.group(1) in named and m.group(2).startswith(named[m.group(1)]), f"{path.name}: {s}"


def _func(name: str) -> str:
    m = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", ENTRY, re.S | re.M)
    if not m:
        m = re.search(rf"^{name}\(\) \{{.*?\}}\n", ENTRY, re.M)
    assert m, f"docker/entrypoint.sh has no {name}()"
    return m.group(0)


def test_a_volume_holding_the_previous_realtime_harness_is_replaced_from_the_lock(tmp_path):
    """The lock moved to the Realtime Harness 0.2.1 while the script's default stayed 0.2.0, so every volume kept
    installing 0.2.0, unlocked and unverified (the test instance's venv reported 0.2.0). With the default the lock was
    compiled from: a volume stamped with the 0.2.0 install is not current, its venv is installed again from
    realtime.lock.txt by hash, and a venv whose package reports another version than the pin is refused and removed.
    The installs themselves are stand-ins here (the real one fetches); everything that decides is the script's own.
    Moved on with each release: the previous image is the one before this lock's (0.4.21, before 0.4.23)."""
    assignments = "\n".join(l for l in ENTRY.splitlines() if re.match(r"^REALTIME_[A-Z_]+=", l))
    funcs = "".join(_func(f) for f in ("file_sha", "lock_reqs", "is_locked", "pinned_ident", "current",
                                       "install_pinned_venv", "install_realtime"))
    tools, stamps, log = tmp_path / "tools", tmp_path / "stamps", tmp_path / "log"
    stamps.mkdir()
    script = f"""
TOOLS={tools}; STAMPS={stamps}; HR_LOCKS_DIR={LOCKS}
{funcs}
backend_bin() {{ echo "$TOOLS/realtime-venv/bin/python"; }}
iu() {{ "$@"; }}
# a venv as the install's checks see it: its imports pass, and its realtime_harness reports $1
venv_reporting() {{
  mkdir -p "$TOOLS/realtime-venv/bin"; : > "$TOOLS/realtime-venv/bin/rth"; chmod +x "$TOOLS/realtime-venv/bin/rth"
  cat > "$TOOLS/realtime-venv/bin/python" <<PY
#!/bin/sh
[ "\\$1" = "-I" ] || exit 0
exec python3 -c 'import sys, types; sys.modules["realtime_harness"] = types.SimpleNamespace(__version__="'$1'"); code = sys.argv[1]; sys.argv = ["-c", *sys.argv[2:]]; exec(code)' "\\$3" "\\$4"
PY
  chmod +x "$TOOLS/realtime-venv/bin/python"
}}
install_locked_venv() {{ echo "locked $4" >> {log}; venv_reporting "$WHEEL"; }}
install_unlocked_venv() {{ echo "unlocked $4" >> {log}; venv_reporting "$WHEEL"; }}

# the volume as the previous image left it: 0.2.4, stamped as that image stamped it
HR_REALTIME_VERSION=0.4.21
{assignments}
WHEEL=0.4.21 install_realtime || exit 10
pinned_ident realtime "${{REALTIME_REQS[@]}}" > "$STAMPS/realtime"
echo "before $(cat "$STAMPS/realtime")"
unset HR_REALTIME_VERSION HR_REALTIME_SPEC
# this image's defaults
{assignments}
want="$(pinned_ident realtime "${{REALTIME_REQS[@]}}")"
echo "want $want"
current realtime "$want" && echo "current" || echo "stale"
: > {log}
WHEEL=0.4.23 install_realtime && echo "installed $REALTIME_PIN" || echo "refused"
# a wheel that reports another version than the one pinned is refused, and leaves no venv
WHEEL=0.4.21 install_realtime && echo "installed a mismatch" || echo "mismatch refused"
[ -e "$TOOLS/realtime-venv" ] && echo "venv left" || echo "venv removed"
"""
    out = subprocess.run(["env", "-i", f"PATH={os.environ['PATH']}", "bash", "-c", script],
                         capture_output=True, text=True)
    lines = out.stdout.splitlines()
    assert out.returncode == 0, out.stderr
    before = next(l for l in lines if l.startswith("before "))
    assert "/v0.4.21/" in before and before.endswith(" unverified")
    want = next(l for l in lines if l.startswith("want "))
    assert want == f"want {' '.join(_requirement_lines((LOCKS / 'realtime.in').read_text()))} lock:" \
        + hashlib.sha256((LOCKS / "realtime.lock.txt").read_bytes()).hexdigest()
    assert "stale" in lines and "current" not in lines
    assert "installed 0.4.23" in lines
    assert log.read_text().splitlines() == ["locked realtime.lock.txt", "locked realtime.lock.txt"]
    assert "mismatch refused" in lines and "venv removed" in lines
