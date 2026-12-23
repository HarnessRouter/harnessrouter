"""Who can place a voice call, with calls on as they are by default: a person of the instance, signed in at its console or
with one of its API keys. Nobody else, whatever they hold: no credential, one made for a task's own tools or files, or a
guess at the console's identity headers. There is no phone number and no other way in, so an outside caller has none."""
import pathlib
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
import realtime_plane as rp  # noqa: E402

PLACE = "/v1/harnesses/{harness_id}/realtime/sessions"
ROUTES = {("POST", PLACE), ("POST", "/v1/realtime/sessions/{sid}/tool-calls"), ("POST", "/v1/realtime/sessions/{sid}/end"),
          ("POST", "/v1/realtime/upstream"), ("WEBSOCKET", "/v1/realtime/live")}     # the last two take a live call's own credential


@pytest.fixture
def asked(monkeypatch):
    """The gateway as an instance runs it, no call setting set; `asked` lists the callers let in as far as the harness."""
    monkeypatch.delenv("HR_REALTIME", raising=False)
    monkeypatch.setattr(gw, "INTERNAL_KEY", "the-console-key")
    seen: list[dict] = []

    async def reach(p, hid):
        seen.append(p)
        raise gw.HTTPException(404, "no such harness")

    async def key(tok):
        return {"org": "org-a", "member": "m"} if tok == "sk-hr-of-this-instance" else None
    monkeypatch.setattr(gw, "_harness_in_reach", reach)
    monkeypatch.setattr(gw, "_key_principal", key)
    return seen


def _place(headers):
    return TestClient(gw.app, raise_server_exceptions=False).post(PLACE.format(harness_id="chrn_a"), json={}, headers=headers)


@pytest.mark.parametrize("headers", [
    {},
    {"authorization": "Bearer sk-hr-of-another-instance"},
    {"authorization": f"Bearer {gw.memory_relay.PREFIX}x"},
    {"authorization": "Bearer hrc_x"},
    {"x-harness-org": "org-a", "x-harness-member": "m"},
    {"x-harness-internal": "a-guess", "x-harness-org": "org-a"},
], ids=["none", "unknown key", "memory service", "calibration", "identity headers alone", "wrong console key"])
def test_an_outside_caller_places_no_call(asked, headers):
    assert rp.enabled()                                 # calls are on, and still
    assert _place(headers).status_code == 401
    assert asked == []


@pytest.mark.parametrize("headers", [{"authorization": "Bearer sk-hr-of-this-instance"},
                                     {"x-harness-internal": "the-console-key", "x-harness-org": "org-a", "x-harness-member": "m"}],
                         ids=["api key", "console"])
def test_a_person_of_the_instance_gets_as_far_as_the_harness(asked, headers):
    assert _place(headers).status_code == 404
    assert [p["org"] for p in asked] == ["org-a"]


def test_there_is_one_way_to_place_a_call():
    """A new route that touches calls has to be added here, by someone who has asked who can reach it."""
    found = {(m, r.path) for r in gw.app.routes if "realtime" in getattr(r, "path", "")
             for m in (getattr(r, "methods", None) or {"WEBSOCKET"}) - {"HEAD"}}
    assert found == ROUTES
