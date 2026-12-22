"""An answer carries a code and words that went through _error_words with the credentials in reach, never an
exception's own text. Each test plants a key and a URL-query token where a database, a turn or a restore can put them,
and reads the whole answer."""
import asyncio
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
import sql_plane  # noqa: E402

KEY = "hf_kp7vq2planted91c4e3b0"      # shorter than any key shape the scrubber knows: only an exact match removes it
QTOKEN = "qt-planted-0d8e5b7a2f6c"
QUERY_URL = f"https://hooks.example.com/in?token={QTOKEN}"


def _clean(text: str) -> None:
    low = str(text).lower()
    assert KEY not in low and QTOKEN not in low, text


DSN = f"postgresql://app:{KEY}@db.example.com:5432/shop?sslmode=require&sslpassword={QTOKEN}"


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


def test_a_database_error_reaches_the_agent_without_the_connection_strings_credentials(monkeypatch, capsys):
    """A driver that echoes its connection string: the password written as a parameter and the whole address with
    its query. sql_plane removes a URL's userinfo; the record's own credentials go at the door."""
    async def run_query(engine, dsn, sql, **kw):
        echoed = (f"connection to server failed (password={KEY}); tried "
                  f"postgresql://db.example.com:5432/shop?sslmode=require&sslpassword={QTOKEN}")
        raise sql_plane.SqlError(sql_plane._clean_db_error(OSError(echoed)))
    monkeypatch.setattr(gw.sql_plane, "run_query", run_query)
    headers = _hosted_door(monkeypatch, {"engine": "postgres", "dsn": DSN})
    got = _call(TestClient(gw.app), "/v1/mcp/database", headers, "query", {"sql": "select 1"})
    assert got["isError"] is True
    text = got["content"][0]["text"]
    _clean(text)
    assert "connection to server failed" in text            # the database's sentence still reaches the agent
    _clean(capsys.readouterr().out)


def _turn_that_raises(monkeypatch):
    async def principal(request):
        return {"org": "org-lines", "member": "me@local"}

    async def chain(org, backend, model):
        return [{"backend": backend}]

    async def execute(tr, **kw):
        raise RuntimeError(f"runner said: {KEY} at {QUERY_URL}")
    monkeypatch.setattr(gw, "_principal", principal)
    monkeypatch.setattr(gw, "_response_in_reach", lambda p, rec: asyncio.sleep(0, True))
    monkeypatch.setattr(gw, "_harness_in_reach", lambda p: asyncio.sleep(0, True))
    monkeypatch.setattr(gw, "_base_catalog_get", lambda h: {"id": h, "base": "dsh"}, raising=False)
    monkeypatch.setattr(gw, "_resolve_chain", chain)
    monkeypatch.setattr(gw, "_resp_execute", execute)


def test_a_streamed_turn_that_raises_says_an_internal_error_and_not_its_words(monkeypatch, capsys):
    _turn_that_raises(monkeypatch)
    r = TestClient(gw.app).post("/v1/responses", json={"input": "hi", "harness_id": "h_lines", "stream": True})
    assert r.status_code == 200, r.text
    _clean(r.text)
    failed = [json.loads(line[len("data: "):]) for line in r.text.splitlines()
              if line.startswith("data: ") and '"response.failed"' in line]
    assert failed and failed[-1]["response"]["error"]["message"] == gw._TURN_INTERNAL_ERROR
    out = capsys.readouterr().out
    _clean(out)
    assert "type=RuntimeError" in out                         # the operator still reads what raised


def test_a_background_turn_that_raises_says_an_internal_error_and_not_its_words(monkeypatch, capsys):
    _turn_that_raises(monkeypatch)
    with TestClient(gw.app) as c:
        r = c.post("/v1/responses", json={"input": "hi", "harness_id": "h_lines", "background": True})
        assert r.status_code == 200, r.text
        rid = r.json()["id"]
        deadline = time.time() + 20
        got = {}
        while time.time() < deadline:
            got = c.get(f"/v1/responses/{rid}").json()
            if got.get("status") == "failed":
                break
            time.sleep(0.1)
    assert got.get("status") == "failed", got
    _clean(json.dumps(got))
    assert got["error"]["message"] == gw._TURN_INTERNAL_ERROR and got["error"]["code"] == "turn_failed"
    out = capsys.readouterr().out
    _clean(out)
    assert "type=RuntimeError" in out


def test_a_recycle_answer_names_an_earlier_restore_failure_by_its_code(monkeypatch):
    calls = []

    class _R:
        status_code = 200
        headers = {"content-type": "application/json"}
        text = ""

        def json(self):
            return {"ok": True, "restored": True}

    async def relay(sid, params):
        calls.append(sid)
        if len(calls) == 1:
            raise RuntimeError(f"stream dropped at {QUERY_URL} ({KEY})")
        return _R()

    async def vertex(sid):
        return {"ws_sha": "abc123", "turn_status": "completed"}

    async def sleep(s):
        pass
    monkeypatch.setattr(gw, "_hydrate_relay", relay)
    monkeypatch.setattr(gw, "_vertex_get", vertex)
    monkeypatch.setattr(gw.asyncio, "sleep", sleep)
    out = asyncio.run(gw.recycle_session_sandbox("hsess_lines"))
    assert out["hydrated"] is True and len(calls) == 2
    _clean(json.dumps(out))
    assert out["hydrate_error"] == "RuntimeError"


@pytest.mark.parametrize("dsn, want", [
    (DSN, {KEY, QTOKEN}),
    ("mysql://root:short@db.example.com:3306/shop", {"short"}),
    ("postgresql://db.example.com/shop?user=app&password=" + KEY, {KEY}),
    ("host=db.example.com user=app password=" + KEY + " dbname=shop", {KEY}),
    ("postgresql://app:p%40ss-" + KEY + "@db.example.com/shop", {"p%40ss-" + KEY, "p@ss-" + KEY}),
    ("host=db.example.com password='it\\'s " + KEY + "' dbname=shop", {"it\\'s " + KEY, "it's " + KEY}),
    ("postgresql://db.example.com/shop", set()),
])
def test_the_credentials_of_a_connection_string_are_found_in_each_way_it_is_written(dsn, want):
    assert set(gw._dsn_secrets(dsn)) == want
