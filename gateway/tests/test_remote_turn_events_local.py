"""A turn this gateway runs itself reaches a viewer once, also when it ends while the viewer's poll is reading the cards."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402


@pytest.mark.asyncio
async def test_a_local_turn_that_ends_during_the_poll_is_not_sent_again(monkeypatch):
    async def principal(request):
        return {"org": "local", "member": "me", "via": "api_key", "workspace": "ws"}

    monkeypatch.setattr(gw, "REDIS_URL", "")
    monkeypatch.setattr(gw, "_redis_out", None)
    monkeypatch.setattr(gw, "_principal", principal)
    sid, rid = "hsess_local", "resp_local"
    base = f"local/98211493921626_{sid}"
    await gw._resp_put(rid, {"id": rid, "status": "running"}, "local", sid, None, "running", 1700000000.002, True)
    event = {"type": "assistant", "message": {"content": [{"type": "text", "text": "the answer"}]}}
    assert await gw._trace_put(f"{base}/events/1700000000003-abc-000000-00001.jsonl", json.dumps(event).encode())
    await gw._write_running_card({"prefix": base, "last_response_id": rid, "workspace": "ws"}, sid=sid, org="local", member="me",
                                 harness_id="codex", backend="codex", model="model", user_text="hello")

    def publish(ev):
        gw._bus_publish("local", "codex", "me", sid, rid, ev)
    publish({"type": "harness.turn.started", "user_text": "hello"})
    real, ended = gw._session_cards, asyncio.Event()

    async def cards(*a, **k):
        page = await real(*a, **k)              # read while the turn still ran
        if not ended.is_set():
            assert [c["status"] for c in page["sessions"]] == ["running"]
            publish({"type": "response.completed", "response": {"status": "completed"}})
            ended.set()
        return page
    monkeypatch.setattr(gw, "_session_cards", cards)
    stream = (await gw.harness_events("codex", gw.Request({"type": "http", "headers": []}))).body_iterator
    got = []
    try:
        assert await anext(stream) == ": connected\n\n"
        while True:
            try:
                got.append(json.loads((await asyncio.wait_for(anext(stream), 4)).removeprefix("data: "))["event"]["type"])
            except asyncio.TimeoutError:
                break
    finally:
        await stream.aclose()
        gw._turn_buffers.pop(sid, None)
    assert ended.is_set() and got == ["harness.turn.started", "response.completed"]


def test_only_a_turns_own_events_say_it_was_delivered_here():
    """A notice about a task's browser can come from a replica that doesn't run the turn; the trace is still followed."""
    gw._bus_delivered.pop("hsess_notice", None)
    for ev in ({"type": "browser.opened"}, {"type": "hr.ctrl.ws_invalidate"}):
        gw._bus_deliver("o", "codex", "me", "hsess_notice", "resp_n", ev)
    assert "hsess_notice" not in gw._bus_delivered
    gw._bus_deliver("o", "codex", "me", "hsess_notice", "resp_n", {"type": "response.output_text.delta", "delta": "x"})
    assert gw._bus_delivered.pop("hsess_notice") == "resp_n"


def test_what_is_remembered_has_a_bound(monkeypatch):
    monkeypatch.setattr(gw, "_bus_delivered", type(gw._bus_delivered)())
    monkeypatch.setattr(gw, "_BUS_DELIVERED_MAX", 3)
    for i in range(5):
        gw._bus_deliver("o", "codex", "me", f"s{i}", "r", {"type": "response.created"})
    assert list(gw._bus_delivered) == ["s2", "s3", "s4"]
