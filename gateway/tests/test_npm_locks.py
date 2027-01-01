"""The npm bases' lockfiles (#623, step 2, the npm half) and the pins in docker/entrypoint.sh describe
the same packages.

A base installs from its lock only when the entrypoint's spec equals the lock's package.json, so a pin
bumped in one place and not the other fails nothing at install: every volume quietly drops to an
unverified `npm install -g`. These tests make that a failure here instead."""
import json
import os
import re
import subprocess

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
ENTRYPOINT = os.path.join(ROOT, "docker", "entrypoint.sh")
LOCKS = os.path.join(ROOT, "docker", "locks", "npm")
SRC = open(ENTRYPOINT).read()

# lock name -> the entrypoint variable holding its spec
SPECS = {
    "claude": "CLAUDE_SPEC", "qwen": "QWEN_SPEC", "gemini": "GEMINI_SPEC", "cline": "CLINE_SPEC",
    "codex": "CODEX_SPEC", "pi": "PI_SPEC", "pi-mcp-adapter": "PI_MCP_SPEC", "mimo": "MIMO_SPEC",
    "minimax": "MINIMAX_SPEC", "tradingagents": "TRADINGAGENTS_SPEC",
}


def assignments() -> str:
    """Every line of the entrypoint that sets a pin or a spec, in order, for bash to evaluate."""
    keep = re.compile(r"^(export )?[A-Z_]+(_PIN|_VERSION|_SPEC|_URL)=")
    return "\n".join(line for line in SRC.splitlines() if keep.match(line))


def default_specs() -> dict[str, str]:
    script = assignments() + "\n" + "\n".join(f'echo "{v}=${v}"' for v in SPECS.values())
    out = subprocess.run(["env", "-i", "bash", "-c", script], capture_output=True, text=True, check=True).stdout
    return dict(line.split("=", 1) for line in out.splitlines())


def lock_spec(name: str) -> str:
    deps = json.load(open(os.path.join(LOCKS, name, "package.json")))["dependencies"]
    return " ".join(f"{k}@{v}" for k, v in deps.items())


def lock(name: str) -> dict:
    return json.load(open(os.path.join(LOCKS, name, "package-lock.json")))


def test_every_lock_dir_is_used():
    assert sorted(os.listdir(LOCKS)) == sorted(SPECS)


@pytest.mark.parametrize("name", sorted(SPECS))
def test_default_spec_is_the_lock(name):
    assert default_specs()[SPECS[name]] == lock_spec(name)


@pytest.mark.parametrize("name", sorted(SPECS))
def test_lock_matches_its_package_json(name):
    lk = lock(name)
    assert lk["lockfileVersion"] == 3
    assert lk["packages"][""]["dependencies"] == json.load(open(os.path.join(LOCKS, name, "package.json")))["dependencies"]


def _split_key(key: str) -> tuple[str, str]:
    """An overrides key, `name` or `name@version`, as (name, version or "")."""
    at = key.find("@", 1)
    return (key, "") if at < 0 else (key[:at], key[at + 1:])


def _resolve(packages: dict, at: str, dep: str):
    """The lock key Node's lookup finds for `dep` required from the package at key `at`."""
    base = at
    while True:
        key = f"{base}/node_modules/{dep}" if base else f"node_modules/{dep}"
        if key in packages:
            return key
        if not base:
            return None
        cut = base.rfind("/node_modules/")
        base = base[:cut] if cut >= 0 else ""


@pytest.mark.parametrize("name", sorted(SPECS))
def test_each_lock_holds_its_overrides(name):
    """package.json's overrides move a package inside a base's tree (an advisory's fix, without the base
    changing version). One added and not re-locked would change nothing a volume installs, so each must
    be in the lock: an override at the top on every copy of its package, one under a package@version on
    each copy that package's own tree requires. Each names an exact version, as every pin here does."""
    overrides = json.load(open(os.path.join(LOCKS, name, "package.json"))).get("overrides", {})
    packages = lock(name)["packages"]
    named = lambda pkg: [k for k, e in packages.items() if k and (e.get("name") or k.rsplit("node_modules/", 1)[1]) == pkg]
    for key, value in overrides.items():
        if isinstance(value, str):
            assert re.fullmatch(r"\d+\.\d+\.\d+", value), (key, value)
            copies = named(key)
            assert copies, f"{name}: the override names {key}, which is not in the lock"
            for k in copies:
                assert packages[k]["version"] == value, f"{name}: {k} is {packages[k]['version']}, the override says {value}"
            continue
        parent, version = _split_key(key)
        assert re.fullmatch(r"\d+\.\d+\.\d+", version), f"{name}: scope {key} by an exact version"
        for dep, want in value.items():
            assert re.fullmatch(r"\d+\.\d+\.\d+", want), (key, dep, want)
            found = 0
            for top in (k for k in named(parent) if packages[k]["version"] == version):
                seen, todo = set(), [top]
                while todo:
                    at = todo.pop()
                    if at in seen:
                        continue
                    seen.add(at)
                    entry = packages[at]
                    for d in {**entry.get("dependencies", {}), **entry.get("optionalDependencies", {})}:
                        k = _resolve(packages, at, d)
                        if k is None:
                            continue
                        if d == dep:
                            found += 1
                            assert packages[k]["version"] == want, f"{name}: {at} gets {dep} {packages[k]['version']}, the override says {want}"
                        todo.append(k)
            assert found, f"{name}: nothing under {key} requires {dep}"


@pytest.mark.parametrize("name", sorted(SPECS))
def test_every_package_is_fetched_by_url_and_digest(name):
    """No link, path or git dependency: `npm ci` installs those without an integrity check."""
    for key, entry in lock(name)["packages"].items():
        if not key:
            continue
        assert key.startswith("node_modules/"), key
        assert entry.get("resolved", "").startswith("https://"), key
        assert entry.get("integrity", "").startswith("sha512-"), key
        # The registry, or for minimax's own package the release archive its spec names; no other
        # host and no git or github: shorthand.
        if name == "minimax" and key == "node_modules/@minimax-ai/code":
            assert entry["resolved"] == default_specs()["MINIMAX_SPEC"].split("@", 2)[2], key
        else:
            assert entry["resolved"].startswith("https://registry.npmjs.org/"), key


@pytest.mark.parametrize("name", sorted(SPECS))
def test_musl_builds_carry_libc(name):
    """npm 10 skips a package whose lock entry names another libc, and writes no libc itself
    (scripts/lock-npm.sh adds it, from the registry or from the lock's libc.json). Without it,
    `npm ci` installs every musl build on glibc."""
    musl = [(k, e) for k, e in lock(name)["packages"].items()
            if e.get("os") == ["linux"] and "musl" in k.rsplit("/", 1)[-1]]
    if name in ("claude", "qwen", "pi-mcp-adapter", "minimax", "mimo"):
        assert musl, "this lock was expected to hold musl builds"
    for key, entry in musl:
        assert entry.get("libc") == ["musl"], key


@pytest.mark.parametrize("name", sorted(SPECS))
def test_libc_json_is_in_the_lock(name):
    """A libc.json entry is a statement about a package the lock holds, applied to it."""
    path = os.path.join(LOCKS, name, "libc.json")
    if not os.path.exists(path):
        return
    packages = lock(name)["packages"]
    for pkg, libc in json.load(open(path)).items():
        entry = packages.get(f"node_modules/{pkg}")
        assert entry is not None, pkg
        assert entry.get("libc") == libc, pkg


def test_minimax_sqlite_binding_is_the_locks_version():
    pin = re.search(r'^MINIMAX_SQLITE_PIN="([^"]+)"', SRC, re.M).group(1)
    assert lock("minimax")["packages"]["node_modules/better-sqlite3"]["version"] == pin


def test_no_npm_install_is_global():
    """An override goes where the lock goes, $TOOLS/npm/<name>, by the base's install uid. A global
    install wrote $TOOLS/bin and $TOOLS/lib, which every base shares, so it could only run as root,
    and so did every install script of the override's tree (#623, step 3)."""
    code = "\n".join(l for l in SRC.splitlines() if not l.lstrip().startswith("#"))
    assert not re.search(r"\bnpm\s+(?:install|i)\s+(?:[^\n]*\s)?(?:-g|--global)\b", code)
    assert "npm_g" not in code
    assert re.findall(r"\bnpm install\b[^\n]*", code) == ['npm install --no-audit --no-fund "$@" ) || { iu_drop "$nu_dir"; return 1; }']
    assert '( cd "$nu_dir" && iu npm install' in code


def test_npm_ci_runs_no_install_scripts():
    assert '( cd "$nl_dir" && iu npm ci --ignore-scripts --no-audit --no-fund )' in SRC
    # The scripts that do run are named, one call each.
    assert re.findall(r"install_npm \w+ \"\$\w+\" (@[^\s;]+)", SRC) == ["@anthropic-ai/claude-code"]


def test_the_one_install_script_is_claudes():
    """Every locked npm install runs with --ignore-scripts; the only package whose own script runs is
    Claude Code's (npm rebuild of exactly that package). A second name, on install_npm or on a direct
    npm_locked call, or a second rebuild, fails here rather than widening what runs as root."""
    code = "\n".join(l for l in SRC.splitlines() if not l.lstrip().startswith("#"))
    calls = re.findall(r"\b(?:install_npm \w+ \"\$\w+\"|npm_locked [\w-]+)([^;|)\n]*)", code)
    extra = [c.split("||")[0].strip() for c in calls]
    assert [e for e in extra if e] == ["@anthropic-ai/claude-code"], calls
    assert len(re.findall(r"\bnpm rebuild\b", code)) == 1
    assert len(re.findall(r"\bnpm ci\b", code)) == 1 and "npm ci --ignore-scripts" in code
