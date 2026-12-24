"""The gateway's test environment, set once, before any test module imports `app`.

`app` reads its configuration at import and never again, so whichever test module imports it
first decides the environment for the whole run. Three files (database, media, media_attack) each
set a full environment at the top and relied on being that first module; any new file sorting
before `test_database_mcp.py` that imported `app` bare silently won the race with no environment,
and 100+ tests in those files failed on collection order alone. pytest loads conftest before any
test module, so this is the one place the environment lives. The per-file `os.environ.update`
blocks still run, later and harmlessly: same keys, and each keeps its own data directory."""
import os
import sys
import tempfile

import pytest

_DATA = tempfile.mkdtemp(prefix="hr-gwtest-")
os.environ.update({
    "HR_BACKING": "local",
    "HR_DATA_DIR": _DATA,
    "HARNESS_WORKSPACE": os.path.join(_DATA, "workspaces"),
    "HR_SECRET_KEY": "test-passphrase-not-a-real-one",
    "HARNESS_INTERNAL_KEY": "test-internal-key",
    "HARNESS_GLOBAL_TENANT": "global",
    "HARNESS_PUBLIC_BASE_URL": "https://gateway.example",
    "HR_POOL_AUTH": "none",
    "HR_IDENTITY_MODE": "off",
    "HR_MEDIA_SWEEP_S": "3600",
    # no memory engines are looked for at start: a test that wants them asks (_memory_discover), against its own stubs
    "HR_MEMORY_DISCOVER": "0",
    # a connection check's probe memory is dropped once, not again minutes later in a test's closed loop
    "HR_MEMORY_PROBE_SWEEP_S": "0",
    # a key saved is tried with a real call to its vendor; tests that save keys never reach a vendor, so it is off
    # here, and test_key_test.py turns it on with a fake vendor
    "HR_KEY_TEST": "off",
})


@pytest.fixture
def realtime_plane_put_back():
    """For a test that reloads realtime_plane to read its settings again: the module is afterwards exactly as it was. A
    reload also drops what app.py set on it at import (its error shape, the served model's name), and app.py is not
    imported a second time, so every later test in the run would have been without them."""
    import realtime_plane as rp
    was = dict(vars(rp))
    yield
    vars(rp).clear()
    vars(rp).update(was)


@pytest.fixture(autouse=True)
def _fresh_turn_gates(monkeypatch):
    """Every test starts with no turn gate made. The gates (app._sems, app._tenant_sems) are made at a turn's first pass
    and keep the size of that moment, max(2, cpu_count) here: one test's gate held the next file's turns back on a
    2-core machine, and never on a laptop."""
    gw = sys.modules.get("app")
    if gw is not None and hasattr(gw, "_sems") and hasattr(gw, "_tenant_sems"):
        monkeypatch.setattr(gw, "_sems", {})
        monkeypatch.setattr(gw, "_tenant_sems", {})
    yield
