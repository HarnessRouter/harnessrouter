"""T-18 and T-19 are shown to fail on servers that get a webhook wrong, one defect at a time (Tasks §9)."""
from __future__ import annotations

import pathlib
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from uhp_conformance import checks  # noqa: F401 — importing populates the registry
from uhp_conformance.client import Client
from uhp_conformance.context import Context
from uhp_conformance.registry import REGISTRY, Outcome

STUB = pathlib.Path(__file__).parent / "webhook_stub.py"
IDS = ("T-18", "T-19")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _run(defect: str, *, receiver: bool = True) -> dict:
    port = _free_port()
    srv = subprocess.Popen([sys.executable, str(STUB)],
                           env={"DEFECT": defect, "PORT": str(port), "PATH": "/usr/bin:/bin"},
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/uhp", timeout=1).read()
                break
            except (urllib.error.URLError, OSError):
                time.sleep(0.05)
        else:
            pytest.fail(f"the stub did not start for defect {defect!r}")
        ctx = Context(client=Client(f"http://127.0.0.1:{port}", "stub-key"), task_timeout=2.0,
                      webhook_receiver_url=f"http://127.0.0.1:{_free_port()}" if receiver else "")
        ctx.state["discovery"] = ctx.client.get("/v1/uhp").json
        return {c.id: c.run(ctx) for c in REGISTRY if c.id in IDS}
    finally:
        srv.terminate()
        srv.wait(timeout=5)


def _outcomes(got: dict) -> dict:
    return {i: r.outcome for i, r in got.items()}


def test_a_conformant_server_passes():
    got = _run("none")
    assert _outcomes(got) == {"T-18": Outcome.PASS, "T-19": Outcome.PASS}, got


def test_a_server_without_the_capability_skips():
    assert _outcomes(_run("no_capability")) == {i: Outcome.SKIP for i in IDS}


def test_without_an_address_for_the_receiver_only_the_delivery_skips():
    assert _outcomes(_run("none", receiver=False)) == {"T-18": Outcome.PASS, "T-19": Outcome.SKIP}


@pytest.mark.parametrize("defect, failing", [
    ("accepts_any_address", "T-18"), ("wrong_param", "T-18"), ("not_kept", "T-18"),
    ("ignored_in_silence", "T-18"), ("secret_changes", "T-18"),
    ("never_calls", "T-19"), ("bad_signature", "T-19"), ("carries_output", "T-19"),
    ("new_id_on_retry", "T-19"), ("repeats_accepted", "T-19")])
def test_each_defect_fails_its_check(defect, failing):
    got = _run(defect)
    assert got[failing].outcome is Outcome.FAIL, got[failing]
    if defect != "secret_changes":      # the one defect both checks can see
        assert [i for i, r in got.items() if r.outcome is Outcome.FAIL] == [failing]
