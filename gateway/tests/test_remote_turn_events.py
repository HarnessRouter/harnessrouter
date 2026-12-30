"""A viewer on another replica follows a running turn from the trace when Redis is off."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402


@pytest.mark.asyncio
async def test_remote_turn_follows_only_this_response_through_its_last_chunk(monkeypatch):
    async def principal(request):
        return {"org": "remote", "member": "me", "via": "api_key", "workspace": "ws"}

    monkeypatch.setattr(gw, "REDIS_URL", "")
    monkeypatch.setattr(gw, "_principal", principal)
    sid, rid = "hsess_remote", "resp_remote"
    base = f"remote/98211493921626_{sid}"
    await gw._resp_put(rid, {"id": rid, "status": "running"}, "remote", sid, None,
                       "running", 1700000000.002, True)

    async def chunk(ms, text):
        event = {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}
        assert await gw._trace_put(f"{base}/events/{ms}-abc-000000-00001.jsonl", json.dumps(event).encode())

    # A prior turn ended in the same second. The other cards must never enter this stream.
    await chunk(1700000000001, "previous answer")
    await chunk(1700000000002, "current answer")
    for session, member, workspace, response_id in [
        (sid, "me", "ws", rid),
        ("hsess_else", "me", "else", rid),
        ("hsess_other", "other", "ws", rid),
        ("hsess_missing", "me", "ws", "resp_missing"),  # no record to tell where the turn starts
    ]:
        tr = {"prefix": f"remote/98211493921626_{session}", "last_response_id": response_id, "workspace": workspace}
        await gw._write_running_card(tr, sid=session, org="remote", member=member, harness_id="codex",
                                     backend="codex", model="model", user_text="follow up")

    response = await gw.harness_events("codex", gw.Request({"type": "http", "headers": []}))
    stream = response.body_iterator

    async def frame():
        msg = json.loads((await asyncio.wait_for(anext(stream), 6)).removeprefix("data: "))
        assert msg["session_id"] == sid and msg["response_id"] == rid
        return msg

    try:
        assert await anext(stream) == ": connected\n\n"
        start = await frame()
        assert start["replay"] and start["event"]["type"] == "harness.turn.started"

        # Wait for the first read before writing the next chunk. The start arrives before that read.
        while True:
            msg = await frame()
            assert msg["replay"]
            if "delta" in msg["event"]:
                assert msg["event"]["delta"] == "current answer"
                break

        # The last chunk and the terminal card arrive together between polls.
        await chunk(1700000000003, " final words")
        card = await gw._prior_manifest(base)
        await gw._index_manifest(base, dict(card, status="timeout"))
        events = []
        while True:
            msg = await frame()
            assert not msg.get("replay")
            events.append(msg["event"])
            if "response" in events[-1]:
                break
        assert [ev["delta"] for ev in events if "delta" in ev] == [" final words"]
        assert events[-1]["type"] == "response.incomplete"
        assert events[-1]["response"]["status"] == "incomplete"
    finally:
        await stream.aclose()
