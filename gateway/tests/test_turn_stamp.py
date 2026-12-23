"""The session names the turn that runs on it, also when the write that says so at accept is lost."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
from test_ran_on import drive  # noqa: E402,F401 - the fixture: a whole turn through _resp_execute


def test_a_turn_whose_accept_write_was_lost_is_still_the_one_the_session_names(drive, monkeypatch):  # noqa: F811
    # what the session still says then: its previous turn, whose record the orphan sweep would read this one by
    session = {"running_response_id": "resp_before", "turn_status": "completed"}

    async def write(_sid, fields):
        session.update(fields)
    monkeypatch.setattr(gw, "_vertex_upsert", write)
    drive()
    assert session["running_response_id"] == "resp_ran"


def test_no_turn_gate_is_left_from_another_test_first():
    gw._sems["_global"] = asyncio.Semaphore(2)
    gw._tenant_sems["gates.example"] = asyncio.Semaphore(2)


def test_no_turn_gate_is_left_from_another_test_then():
    assert gw._sems == {} and gw._tenant_sems == {}
