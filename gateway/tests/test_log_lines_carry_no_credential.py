"""A log line carries ids, codes, types, lengths and counts, and a name only when it is one the gateway knows; never
other text read off a connection, a reference or an error. Each test plants a key and a URL-query token where the
line's value comes from and reads every line printed."""
import asyncio
import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

KEY = "hf_kp7vq2planted91c4e3b0"      # a vendor prefix the shape list leaves alone: only an exact match removes it
QTOKEN = "qt-planted-0d8e5b7a2f6c"
QUERY_URL = f"https://hooks.example.com/in?token={QTOKEN}"


def _clean(text: str) -> None:
    low = str(text).lower()
    assert KEY not in low and QTOKEN not in low, text


# ── log lines ────────────────────────────────────────────────────────────────────────────────

def test_a_connection_header_that_is_not_sent_is_named_by_place_and_length(capsys):
    conn = {"name": "edge", "headers": {f"Authorization: Bearer {KEY}": "x", "X-Title": "My app",
                                         f"X-Hook {QUERY_URL}": "y", KEY: "", "x-forwarded-for": "10.0.0.1"}}
    assert gw._conn_headers(conn) == {"X-Title": "My app"}
    out = capsys.readouterr().out
    _clean(out)
    assert "header 1 of 5" in out and "header 3 of 5" in out and "header 4 of 5" in out
    assert "header 'x-forwarded-for' not sent" in out          # a name the gateway reserves is still said


def test_a_reference_that_is_not_a_stored_secret_is_named_by_length_and_fingerprint(capsys):
    ref = f"vault:{KEY}?token={QTOKEN}"
    assert asyncio.run(gw._resolve_mcp_auth("org-lines", ref, use=gw.USE_ENV, ws="")) == ""
    out = capsys.readouterr().out
    _clean(out)
    key = ref[len("vault:"):]
    assert f"({len(key)} characters, {gw._mcp_sha8(key)})" in out


def test_a_provider_this_gateway_does_not_know_is_logged_as_other(capsys):
    conn = {"name": "c1", "provider": f"{KEY} {QUERY_URL}", "api_key": "sk-real-key-not-logged"}
    assert gw._auth_from_conn(conn, sid="hsess_lines") is None
    out = capsys.readouterr().out
    _clean(out)
    assert "provider=other" in out


def test_a_refusal_on_a_connection_names_its_provider_only_when_it_is_a_known_one(capsys):
    body = b'{"error": {"message": "invalid api key"}}'
    assert asyncio.run(gw._note_relay_refusal("hsess_lines", {"api_key": "k"}, "c1", f"{KEY} {QUERY_URL}", "m1",
                                              401, body))
    assert asyncio.run(gw._note_relay_refusal("hsess_lines2", {"api_key": "k"}, "c1", "openai", "m1", 401, body))
    out = capsys.readouterr().out
    _clean(out)
    assert "provider=other " in out and "provider=openai " in out


def _hosted_door(monkeypatch, record: dict):
    async def vertex(hid):
        return {"org": "org-lines", "mcp_servers": "[]"}

    async def resolve(server, hid, org, listed, key="", check_enabled=False):
        return {"id": f"mcp.{server}"}, record
    monkeypatch.setattr(gw, "_harness_vertex", vertex)
    monkeypatch.setattr(gw, "_hosted_resolve", resolve)
    return {"authorization": "Bearer " + gw._mint_hosted_cred("h_lines", "hsess_lines", "harness-hosted-lines")}


def _call(client, path: str, headers: dict, name: str, arguments: dict) -> dict:
    r = client.post(path, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                 "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def test_a_media_tool_that_raises_logs_the_errors_shape_and_not_its_words(monkeypatch, capsys):
    async def tool(name, args, hid, sid, org, entry_id):
        raise RuntimeError(f"upload refused for {QUERY_URL} with key {KEY}")
    monkeypatch.setattr(gw, "_media_tool_call", tool)
    headers = _hosted_door(monkeypatch, {"server": "media", "harness": "h_lines"})
    got = _call(TestClient(gw.app), "/v1/mcp/media", headers, "list_capabilities", {})
    assert got["isError"] is True
    _clean(json.dumps(got))
    out = capsys.readouterr().out
    _clean(out)
    assert "type=RuntimeError" in out
