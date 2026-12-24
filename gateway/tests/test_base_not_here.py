"""A base this instance has not installed is not offered as ready; and a harness saved on a base that a later
version took out of the catalog is still read, listed and deleted, and its tasks are refused in words."""
import asyncio
import inspect
import os
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
import app as A


# ── a base this instance has not installed (HR_BACKENDS_INSTALLED, from docker/entrypoint.sh) ──────

def _bases(monkeypatch):
    async def org_member(_request):
        return "local", "owner"

    async def servable(_org, _backend):
        return None

    monkeypatch.setattr(A, "_pub_org_member", org_member)
    monkeypatch.setattr(A, "_servable_models", servable)
    return {b["id"]: b for b in asyncio.run(A.list_bases(None))["bases"]}


def test_without_the_installed_list_every_base_reads_as_the_catalog_says(monkeypatch):
    """Where nothing installs bases at start (no HR_BACKENDS_INSTALLED), nothing is withheld."""
    monkeypatch.delenv("HR_BACKENDS_INSTALLED", raising=False)
    bases = _bases(monkeypatch)
    assert bases["vimax"]["status"] == "ready" and "statusReason" not in bases["vimax"]
    assert A._backend_installed("vimax")
    A._require_installed("vimax")


def test_a_base_the_instance_did_not_install_reads_not_installed_with_the_reason(monkeypatch):
    monkeypatch.setenv("HR_BACKENDS_INSTALLED", "claude,codex,dcode")
    bases = _bases(monkeypatch)
    assert bases["vimax"]["status"] == "not_installed"
    reason = bases["vimax"]["statusReason"]
    assert reason.startswith("ViMax is not installed on this instance.") and "HR_BACKENDS" in reason
    assert "—" not in reason
    assert bases["codex"]["status"] == "ready" and bases["claude-code"]["status"] == "ready"
    assert bases["dcode"]["status"] == "ready" and "statusReason" not in bases["dcode"]
    # any base, not only vimax: one whose install failed reads the same
    assert bases["jcode"]["status"] == "not_installed"
    # and a turn on it is refused in words, with the same reason
    with pytest.raises(A.HTTPException) as refused:
        A._require_installed("vimax")
    assert refused.value.status_code == 400 and refused.value.detail == reason
    A._require_installed("codex")
    # installed, it is ready
    monkeypatch.setenv("HR_BACKENDS_INSTALLED", "codex,vimax")
    assert _bases(monkeypatch)["vimax"]["status"] == "ready"


def test_new_setup_does_not_offer_a_base_the_instance_did_not_install(monkeypatch):
    async def servable(_org, _backend):
        return None

    monkeypatch.setattr(A, "_servable_models", servable)
    monkeypatch.setenv("HR_BACKENDS_INSTALLED", "codex,dcode")
    offered = asyncio.run(A._setup_bases("local"))
    assert "vimax" not in offered and "hermes" not in offered
    assert "codex" in offered and "dcode" in offered
    monkeypatch.setenv("HR_BACKENDS_INSTALLED", "codex,dcode,vimax")
    assert "vimax" in asyncio.run(A._setup_bases("local"))


def test_a_turn_checks_the_base_is_installed_before_its_model_or_connections():
    src = inspect.getsource(A.create_response)
    check = src.index("_require_installed(backend)")
    assert src.index("backend = (_backend_of_harness(hv)") < check < src.index("_resolve_model_policy(")


def test_every_catalog_backend_is_one_the_entrypoint_can_report():
    """HR_BACKENDS_INSTALLED is built from the entrypoint's backend_bin table: a catalog backend
    missing there would always read not installed."""
    entry = (pathlib.Path(__file__).resolve().parents[2] / "docker" / "entrypoint.sh").read_text()
    table = entry[entry.index("backend_bin() {"):entry.index("\n}\n", entry.index("backend_bin() {"))]
    for b in {b["backend"] for b in A._BASE_CATALOG.values()}:
        assert f"\n    {b})" in table or f"\n    {b}) " in table, b
    assert 'export HR_BACKENDS_INSTALLED=' in entry


# ── a harness saved on a base the catalog no longer has ────────────────────────────────────────────

GONE = {"id": "chrn_" + "a" * 32, "org": "local", "name": "Old one", "base": "gonebase", "base_label": "Gone Base",
        "default_model": "gpt-6.1-sol", "disabled_tools": '["shell"]'}


def test_a_turn_on_it_is_refused_in_words_and_never_guesses_another_base():
    assert A._backend_of_harness(GONE) == ""
    with pytest.raises(A.HTTPException) as refused:
        A._turn_base_check(GONE)
    assert refused.value.status_code == 422
    said = str(refused.value.detail)
    assert "Gone Base is no longer supported. Duplicate this harness and choose another agent harness for the copy." in said
    # the check runs before a backend is picked by the model's name, and after the caller is known to own the harness
    src = inspect.getsource(A.create_response)
    at = src.index("_turn_base_check(hv)")
    assert src.index("_turn_harness_owned(principal, hv)") < at < src.index("await _credit_gate(") < src.index("_route_backend(")


@pytest.mark.parametrize("hv", [None, {}, {"base": ""}, {"base": "claude"}, {"base": "deepseek-harness"}, {"base": "Codex"}])
def test_a_base_that_is_there_or_never_named_passes(hv):
    A._turn_base_check(hv)


def test_it_still_reads_with_everything_a_copy_takes():
    out = A._harness_out(GONE)
    assert out["base"] == "gonebase" and out["baseLabel"] == "Gone Base"
    assert out["defaultModel"] == "gpt-6.1-sol" and out["disabledTools"] == ["shell"]


@pytest.mark.parametrize("read", ["get_harness_models", "get_harness_models_public"])
def test_it_lists_no_models_rather_than_another_bases(monkeypatch, read):
    async def reach(*_a, **_k):
        return GONE

    async def org(*_a, **_k):
        return {"org": "local"}

    for name in ("_harness_in_reach",):
        monkeypatch.setattr(A, name, reach)
    for name in ("_owned_org", "_pub_principal"):
        monkeypatch.setattr(A, name, org)
    fn = getattr(A, read)
    out = asyncio.run(fn("local", GONE["id"], None) if read == "get_harness_models" else fn(GONE["id"], None))
    assert out["models"] == []


@pytest.mark.parametrize("asked, unknown, installed", [("codex,gonebase", "gonebase", "codex"), ("gonebase", "gonebase", "")])
def test_an_instance_told_to_install_it_starts_and_says_so(tmp_path, asked, unknown, installed):
    """HR_BACKENDS from before the update may still name it: the start goes on with the rest, and one line says what to do."""
    entry = (pathlib.Path(__file__).resolve().parents[2] / "docker" / "entrypoint.sh").read_text()
    table = entry[entry.index("wanted()   {"):entry.index("\n}\n", entry.index("backend_bin() {")) + 3]
    report = entry[entry.index('avail=""; missing=""'):entry.index("# runner (loopback only).")]
    (tmp_path / "bin").mkdir()
    codex = tmp_path / "bin" / "codex"
    codex.write_text("")
    codex.chmod(0o755)
    run = subprocess.run(["bash", "-c", f'set -euo pipefail\n{table}\n{report}\necho "list=$HR_BACKENDS_INSTALLED"'],
                         env={"PATH": os.environ["PATH"], "HR_BACKENDS": asked, "TOOLS": str(tmp_path), "DATA_DIR": "/data"},
                         capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert f"backends available: {installed or 'none'}\n" in run.stdout and f"list={installed}\n" in run.stdout
    assert f"HR_BACKENDS names what this version does not have: {unknown} " in run.stdout
    assert "requested but not installed" not in run.stdout
