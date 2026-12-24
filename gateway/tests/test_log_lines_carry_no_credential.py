"""A log line carries ids, codes, types, lengths and counts, and a name only when it is one the gateway knows; never
other text read off a connection, a reference or an error. Each test plants a key and a URL-query token where the
line's value comes from and reads every line printed."""
import asyncio
import json
import sys
from pathlib import Path

from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

KEY = "hf_kp7vq2planted91c4e3b0"      # shorter than any key shape the scrubber knows: only an exact match removes it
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


# ── an error said by its shape, wherever it is logged ───────────────────────────────────────────

def _raises(*_a, **_kw):
    raise RuntimeError(f"store said: {KEY} at {QUERY_URL}")


async def _araises(*_a, **_kw):
    _raises()


def _shape_only(out: str) -> None:
    _clean(out)
    assert "type=RuntimeError len=" in out, out


def test_a_price_table_that_could_not_be_read_is_logged_by_its_shape(monkeypatch, capsys):
    class _C:
        get = staticmethod(_araises)
    monkeypatch.setattr(gw, "ENGINE_URL", "https://engine.example")
    monkeypatch.setattr(gw, "BILLING_INTERNAL_KEY", "billing-key-for-the-test")
    monkeypatch.setattr(gw, "_pricing_table", {})
    monkeypatch.setattr(gw, "_pricing_fetched_at", 0.0)
    monkeypatch.setattr(gw, "_pricing_warned", False)
    monkeypatch.setattr(gw, "_client", lambda *a, **kw: _C())
    asyncio.run(gw._refresh_pricing_table())
    _shape_only(capsys.readouterr().out)


def test_a_startup_step_that_raises_is_logged_by_its_shape(monkeypatch, capsys):
    class _Secrets:
        reencrypt_plaintext = staticmethod(_araises)
    monkeypatch.setattr(gw.BACKING, "secrets", _Secrets())
    asyncio.run(gw._start_secrets_at_rest())
    monkeypatch.setattr(gw, "_media_policy_load", _araises)
    asyncio.run(gw._start_media_policy())
    out = capsys.readouterr().out
    _shape_only(out)
    assert out.count("type=RuntimeError") == 2


def test_readiness_says_a_store_that_is_down_by_its_shape(monkeypatch):
    class _Blob:
        probe = staticmethod(_araises)

    class _Response:
        status_code = 200
    monkeypatch.setattr(gw.BACKING, "blob", _Blob())
    monkeypatch.setattr(gw.control_store, "enabled", lambda: True)
    monkeypatch.setattr(gw.control_store, "healthcheck", _araises)
    got = asyncio.run(gw.readyz(_Response()))
    _clean(json.dumps(got, default=str))
    checks = got.get("checks", got)
    assert str(checks["blob"]).startswith("down: type=RuntimeError")
    assert str(checks["control_store"]).startswith("down: type=RuntimeError")


def test_workspace_writes_that_raise_are_logged_by_their_shape(monkeypatch, capsys):
    monkeypatch.setattr(gw, "_blob_put", _araises)
    assert asyncio.run(gw._put_tombstone("hsess_lines", "notes.txt")) is False
    monkeypatch.setattr(gw, "_container_file_bytes", _araises)
    asyncio.run(gw._carry_captures("hsess_lines", "a", "b", ({"a/notes.txt": ("cid1", True)}, {})))
    out = capsys.readouterr().out
    _shape_only(out)
    assert out.count("type=RuntimeError") == 2


def test_the_storage_layer_logs_an_error_by_its_shape(capsys):
    import backing

    class _Blob:
        get = staticmethod(_araises)
        put = staticmethod(_araises)
    files = backing.RunnerWorkspaceFiles("http://runner.invalid", "k", blob=_Blob(), kb="kb", ckpt_kb="ck",
                                         key_for=lambda s: f"ck/{s}")
    assert asyncio.run(files._change_checkpoint("hsess_lines", "rm", "notes.txt", "", live=True)) == backing.WS_FAILED
    assert asyncio.run(backing.put_app_capture(_Blob(), "kb", "hsess_lines", "notes.txt", b"x")) is False
    ckpt = backing.CheckpointWorkspaceFiles(_Blob(), "kb", lambda s: f"ck/{s}", on_rewrite=_araises)
    assert asyncio.run(ckpt._store("hsess_lines", "ck/hsess_lines", b"tar")) is False
    out = capsys.readouterr().out
    _shape_only(out)
    assert out.count("type=RuntimeError") == 3


def test_a_media_poll_that_raises_is_logged_by_its_shape(monkeypatch, capsys):
    job = {"id": "mjob_lines", "status": "running", "provider_task_id": "t1", "next_poll_at": 0}

    async def same(jid):
        return dict(job)

    async def stalled(fresh):
        return fresh
    monkeypatch.setattr(gw, "_media_job_get", same)
    monkeypatch.setattr(gw, "_media_job_live", _araises)
    monkeypatch.setattr(gw, "_media_job_stalled", stalled)
    asyncio.run(gw._media_job_advance(job, None))
    _shape_only(capsys.readouterr().out)


def test_a_media_catalog_that_cannot_be_read_is_logged_by_its_shape(monkeypatch, capsys):
    import pathlib
    import media_plane
    monkeypatch.setattr(pathlib.Path, "read_text", _raises)
    media_plane.catalog.cache_clear()
    try:
        assert media_plane.catalog() == {"providers": {}, "capabilities": {}}
    finally:
        monkeypatch.undo()
        media_plane.catalog.cache_clear()
    _shape_only(capsys.readouterr().out)


def test_a_browser_record_that_cannot_be_read_is_logged_by_its_shape(monkeypatch, capsys):
    monkeypatch.setattr(gw.browser_plane.registry, "get", _araises)
    asyncio.run(gw._browser_close("hsess_lines", "turn ended"))
    _shape_only(capsys.readouterr().out)


def test_a_turn_whose_cancel_marker_could_not_be_written_logs_its_shape(monkeypatch, capsys):
    async def principal(request):
        return {"org": "org-lines", "member": "me@local"}

    async def chain(org, backend, model):
        return [{"backend": backend}]

    async def execute(tr, **kw):
        raise HTTPException(409, "stopped here for the test")
    real = gw._vertex_upsert

    async def upsert(sid, props, *a, **kw):
        if "running_response_id" in props and props.get("turn_status") == "starting":
            _raises()
        return await real(sid, props, *a, **kw)
    monkeypatch.setattr(gw, "_principal", principal)
    monkeypatch.setattr(gw, "_response_in_reach", lambda p, rec: asyncio.sleep(0, True))
    monkeypatch.setattr(gw, "_harness_in_reach", lambda p: asyncio.sleep(0, True))
    monkeypatch.setattr(gw, "_base_catalog_get", lambda h: {"id": h, "base": "dsh"}, raising=False)
    monkeypatch.setattr(gw, "_resolve_chain", chain)
    monkeypatch.setattr(gw, "_resp_execute", execute)
    monkeypatch.setattr(gw, "_vertex_upsert", upsert)
    TestClient(gw.app).post("/v1/responses", json={"input": "hi", "harness_id": "h_lines", "stream": True})
    out = capsys.readouterr().out
    _clean(out)
    assert "[cancel] accept-time running_response_id write failed" in out and "type=RuntimeError" in out


# ── names the gateway knows, and lengths ────────────────────────────────────────────────────────

def test_a_key_test_names_the_provider_only_when_it_is_a_known_one(monkeypatch, capsys):
    async def call(provider, cfg, model, pid):
        return "ok", 200, ""
    monkeypatch.setattr(gw, "_integration_models", lambda integ: {"m1": "pid1"})
    monkeypatch.setattr(gw, "_key_test_call", call)
    integ = {"name": "c1", "provider": f"{KEY} {QUERY_URL}", "config": {}}
    assert asyncio.run(gw._key_test_one(integ, True, ["m1"]))["result"] == "ok"
    out = capsys.readouterr().out
    _clean(out)
    assert "provider=other " in out


def _broker(monkeypatch, conn: dict, upstream=None):
    async def vertex(sid):
        return {}

    async def resolve(conn_name, org):
        return dict(conn)
    monkeypatch.setattr(gw, "_verify_turn_cred", lambda tok: ("hsess_lines", "c1"))
    monkeypatch.setattr(gw, "_vertex_get", vertex)
    monkeypatch.setattr(gw, "_broker_resolve", resolve)
    if upstream is not None:
        async def send(rc, req, org_supplied, sid):
            return upstream(req)
        monkeypatch.setattr(gw, "_broker_send", send)
    return TestClient(gw.app)


def test_a_path_the_broker_refuses_is_logged_by_route_and_length(monkeypatch, capsys):
    client = _broker(monkeypatch, {"name": "c1", "provider": "openai", "base_url": "https://api.example.com/v1",
                                    "api_key": "k-not-logged"})
    path = f"v1/{KEY}/{QTOKEN}"
    r = client.post(f"/v1/llm/{path}", headers={"authorization": "Bearer hrt_any"}, json={})
    assert r.status_code == 403
    out = capsys.readouterr().out
    _clean(out)
    assert f"other ({len(path) - 3} characters)" in out


def test_a_path_with_no_address_on_a_full_url_connection_is_logged_by_route_and_length(monkeypatch, capsys):
    client = _broker(monkeypatch, {"name": "c1", "provider": "custom", "full_url": "1", "api_format": "openai",
                                    "base_url": "https://llm.example.com/v1/chat/completions", "api_key": "k"})
    path = f"v1/models/{KEY}-{QTOKEN}"
    r = client.post(f"/v1/llm/{path}", headers={"authorization": "Bearer hrt_any"}, json={})
    assert r.status_code == 404
    out = capsys.readouterr().out
    _clean(out)
    assert f"models/* ({len(path) - 3} characters)" in out


def test_a_google_refusal_is_logged_by_route_and_length(monkeypatch, capsys):
    import httpx

    def upstream(req):
        return httpx.Response(400, json={"error": {"message": "bad request"}}, request=req)
    client = _broker(monkeypatch, {"name": "c1", "provider": "google", "api_key": "k",
                                    "base_url": "https://generativelanguage.example.com/v1beta/openai"}, upstream)
    path = f"v1/models/{KEY}-{QTOKEN}"
    r = client.post(f"/v1/llm/{path}", headers={"authorization": "Bearer hrt_any"}, json={"model": "m"})
    assert r.status_code == 400
    out = capsys.readouterr().out
    _clean(out)
    assert f"path=models/* ({len(path) - 3} characters)" in out
