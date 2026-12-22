"""An error a person, an agent or a stored record reads is whole: no length of ours cuts it. Before it reaches any of
them it goes through the gateway's scrubber (_error_words), which takes out the connection's own key or token, the
turn's secret values, this instance's own credentials, every key this process sends or sealed, and every credential's
shape (a bearer, a URL's userinfo and its key or token parameters). The log lines at these places say only the error's
type and length, with its status or code: never its words.

One test per kind of place: a provider's refusal, the runner's refusal and a poll that fails while a turn runs, a
workspace restore and a checkpoint, a test of an MCP connection, a test of a memory engine, a memory engine's own
error and a memory's last error, HarnessRouter Cloud's refusal, and a plug call's record. Each plants the connection's
key and a token in a URL's query string in the error, with words past any old cut, and reads them back.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402  (environment: conftest.py)
import memory_mem0  # noqa: E402
import memory_plane  # noqa: E402

ORG = "org.errwords"
KEY = "Zq9vLr3TmK8wPx2Yh7Nc4Bd6Fg1Jk5Ws"           # a key of no known shape: only the exact match can take it out
QTOK = "QueryTok7e1b9c2d4f6a8b0c"                  # a token in an address's query string
TAIL = " ".join(f"word{i}" for i in range(400)) + " THE-END-OF-THE-WORDS"   # past every old cut (120 to 600)
URL = f"https://api.example/v1/call?token={QTOK}&page=2"


@pytest.fixture(autouse=True)
def _fresh_platform_secrets():
    gw._PLATFORM_SECRETS.clear()
    yield
    gw._PLATFORM_SECRETS.clear()


def _clean(text: str, *secrets: str) -> None:
    """`text` is whole (its last words are there) and holds none of `secrets`."""
    assert "THE-END-OF-THE-WORDS" in text, text[-200:]
    for s in (KEY, QTOK, *secrets):
        assert s not in text, s


def _quiet(out: str, *secrets: str) -> None:
    """A log holds neither a secret nor the error's words."""
    for s in (KEY, QTOK, "THE-END-OF-THE-WORDS", "word399", *secrets):
        assert s not in out, s


# ── the scrubber itself ──────────────────────────────────────────────────────────────────────────
def test_the_scrubber_takes_out_the_connections_key_a_url_token_the_platforms_own_and_keeps_the_rest(monkeypatch):
    own = "platformVendorSecret0123456789"
    monkeypatch.setenv("HR_TEST_VENDOR_API_KEY", own)
    said = (f"refused key {KEY} for {URL} with Authorization: Bearer abcdefghijklmnop0123 and internal "
            f"{own} and {gw.INTERNAL_KEY}; " + TAIL)
    out = gw._error_words(said, KEY)
    _clean(out, own, "abcdefghijklmnop0123", gw.INTERNAL_KEY)
    assert out.startswith("refused key ") and "page=2" in out


def test_a_turns_request_names_its_secret_values():
    body = {"env": {"DESK_TOKEN": "envSecretValue0123", "PLAIN": "a plain value here"}, "env_secret": ["DESK_TOKEN"],
            "auth": {"api_key": "connKeyValue012345"}, "idempotency_key": "resp_1:conn",
            "mcp_servers": [{"name": "desk", "url": "https://mcp.example", "auth": "mcpTokenValue0123",
                             "headers": {"X-Api-Key": "headerKeyValue0123", "Accept": "application/json"}}]}
    got = set(gw._turn_body_secrets(body))
    assert {"envSecretValue0123", "connKeyValue012345", "mcpTokenValue0123", "headerKeyValue0123"} <= got
    assert "a plain value here" not in got and "application/json" not in got and "resp_1:conn" not in got


def test_a_log_line_says_the_type_and_the_length_never_the_words():
    e = RuntimeError(f"failed with {KEY} at {URL} " + TAIL)
    line = gw._error_shape(e)
    assert line == f"type=RuntimeError len={len(str(e))}"
    assert gw._error_shape(text="x" * 9, status=502) == "type=text len=9 status=502"


# ── a provider's refusal ─────────────────────────────────────────────────────────────────────────
def test_a_providers_refusal_is_kept_whole_without_the_key_or_the_url_token(monkeypatch, capsys):
    monkeypatch.setattr(gw.control_store, "enabled", lambda: False)
    body = json.dumps({"error": {"code": "invalid_api_key", "message": f"Incorrect API key provided: {KEY}. "
                                 f"The call to {URL} was refused. " + TAIL}}).encode()
    rec = asyncio.run(gw._note_relay_refusal("sess_err1", {"api_key": KEY}, "mine", "openai", "gpt-x", 401, body))
    assert rec and rec["kind"] == "refused"
    _clean(rec["said"])
    assert rec["said"].startswith("401: invalid_api_key: Incorrect API key provided: ")
    _quiet(capsys.readouterr().out)


def test_a_key_tests_words_are_whole_without_the_key_or_the_url_token(monkeypatch, capsys):
    class Client:
        async def get(self, url, headers=None):
            text = json.dumps({"error": {"message": f"key {KEY} refused at {URL}; " + TAIL}})
            return httpx.Response(401, text=text, request=httpx.Request("GET", url))
    monkeypatch.setattr(gw, "_key_test_client", lambda: Client())
    verdict, status, said = asyncio.run(gw._key_test_read("typesafe", {"api_key": KEY}))
    assert (verdict, status) == ("refused", 401)
    _clean(said)
    _quiet(capsys.readouterr().out)


# ── the runner's refusal, and a poll that fails, while a turn runs ──────────────────────────────
ENV_SECRET, MCP_TOKEN, HEADER_SECRET = "deskEnvSecret0123456789", "mcpServerToken0123456789", "headerSecret0123456789"
SAID = (f"the request was refused: DESK_TOKEN={ENV_SECRET}, server token {MCP_TOKEN}, header {HEADER_SECRET}, "
        f"key {KEY}, at {URL} " + TAIL)


def _drive_a_turn(monkeypatch, start=None, poll=None):
    """_resp_execute against a runner that refuses the turn (`start`) or whose polls fail (`poll`), for a turn whose
    request carries a secret variable, an MCP server's token and header, and the connection's key."""
    async def _sandbox_json(path, sid, method="POST", body=None, **kw):
        if path == "/turn":
            if start is not None:
                raise start
            return {"turn_id": "t1", "status": "running"}
        if path.startswith("/turn/") and poll is not None:
            raise poll
        return {}

    async def _nothing(*a, **kw):
        return None

    async def _get_connection(org, name):
        return ({"provider": "anthropic", "base_url": "https://proxy.example/v1", "api_key": KEY}, "tenant-1")

    async def _harness_plugins(*a, **kw):
        return ([{"name": "desk", "url": "https://mcp.example/mcp", "auth": MCP_TOKEN,
                  "headers": {"X-Api-Key": HEADER_SECRET}}], [], [], [], [])

    async def _harness_env(*a, **kw):
        return ({"DESK_TOKEN": ENV_SECRET}, ["DESK_TOKEN"])

    def _auth_from_conn(*a, **kw):
        return {"api_key": KEY, "base_url": "https://proxy.example/v1"}

    async def _false(*a, **kw):
        return False

    async def _empty(*a, **kw):
        return []

    for name, fn in (("_sandbox_json", _sandbox_json), ("_vertex_get", _nothing), ("_vertex_upsert", _nothing),
                     ("_hydrate", _nothing), ("_harness_plugins", _harness_plugins), ("_harness_env", _harness_env),
                     ("_image_auth", _nothing), ("_get_connection", _get_connection),
                     ("_auth_from_conn", _auth_from_conn), ("_turn_cancelled", _false),
                     ("_collect_produced", _empty), ("_blob_put", _nothing), ("_checkpoint", _nothing),
                     ("_trace_finalize", _nothing), ("_browser_close", _nothing),
                     ("_recover_trace_cursor", _nothing), ("_trace_flush", _nothing)):
        monkeypatch.setattr(gw, name, fn)
    monkeypatch.setattr(gw, "RESP_POLL_S", 0)
    monkeypatch.setattr(gw.control_store, "enabled", lambda: False)
    tr = gw._RespTranslator("resp_err", "m", None, True, time.time())
    status, _produced, rec = asyncio.run(gw._resp_execute(
        tr, org=ORG, member="me@local", sid="sess_err", backend="claude", chain=["anthropic"],
        prompt="hi", files_in=[], resume=None, emit=lambda ev: asyncio.sleep(0)))
    return status, rec


def test_the_runners_refusal_of_a_turn_reaches_the_person_whole_without_the_turns_secrets(monkeypatch, capsys):
    status, rec = _drive_a_turn(monkeypatch, start=gw._SandboxRefused("sandbox /turn failed", 422, SAID))
    assert status == "failed"
    _clean(rec["tried"][-1]["error"], ENV_SECRET, MCP_TOKEN, HEADER_SECRET)
    _clean(gw._turn_failure_message(rec), ENV_SECRET, MCP_TOKEN, HEADER_SECRET)
    _quiet(capsys.readouterr().out, ENV_SECRET, MCP_TOKEN, HEADER_SECRET)


def test_a_turn_the_runner_never_took_logs_only_the_errors_shape(monkeypatch, capsys):
    status, rec = _drive_a_turn(monkeypatch, start=RuntimeError(SAID))
    assert status == "failed"
    out = capsys.readouterr().out
    assert f"the turn never started on anthropic: type=RuntimeError len={len(SAID)}" in out
    _quiet(out, ENV_SECRET, MCP_TOKEN, HEADER_SECRET)


def test_a_poll_that_keeps_failing_is_recorded_whole_without_the_turns_secrets(monkeypatch, capsys):
    status, rec = _drive_a_turn(monkeypatch, poll=RuntimeError(SAID))
    polled = [t for t in rec["tried"] if str(t.get("error") or "").startswith("poll: ")]
    assert polled, rec["tried"]
    _clean(polled[-1]["error"], ENV_SECRET, MCP_TOKEN, HEADER_SECRET)
    _quiet(capsys.readouterr().out, ENV_SECRET, MCP_TOKEN, HEADER_SECRET)


def test_the_sandboxs_own_refusal_is_whole_and_without_a_credential(monkeypatch):
    own = "platformRunnerSecret0123456"
    monkeypatch.setenv("HR_TEST_RUNNER_TOKEN", own)
    text = json.dumps({"detail": f"refused {own} at {URL} with Bearer {KEY}; " + TAIL})

    async def sandbox(path, sid, method, body=None, params=None):
        return httpx.Response(409, text=text, request=httpx.Request(method, "http://runner/x"))
    monkeypatch.setattr(gw, "_sandbox", sandbox)
    with pytest.raises(gw._SandboxRefused) as e:
        asyncio.run(gw._sandbox_json("/turn", "sess_x", body={}, attempts=1))
    _clean(e.value.detail, own)
    _clean(str(e.value), own)


# ── a workspace restore and a checkpoint ─────────────────────────────────────────────────────────
def test_a_failed_restore_is_recorded_whole_without_a_credential_and_logged_by_its_shape(monkeypatch, capsys):
    own = "platformBlobSecret0123456789"
    monkeypatch.setenv("HR_TEST_BLOB_SECRET", own)
    said = f"restore refused for {URL} with {own}; " + TAIL

    async def relay(sid, sha):
        return httpx.Response(500, text=said, request=httpx.Request("POST", "http://runner/hydrate"))

    async def vertex(sid):
        return {}
    monkeypatch.setattr(gw, "_hydrate_relay", relay)
    monkeypatch.setattr(gw, "_vertex_get", vertex)
    rec: dict = {}
    asyncio.run(gw._hydrate("sess_h", rec, force=True))
    assert rec["hydrate_error"].startswith("HTTP 500 restore refused for ")
    _clean(rec["hydrate_error"], own)
    out = capsys.readouterr().out
    assert f"type=text len={len(said)} status=500" in out
    _quiet(out, own)


def test_a_restore_that_raises_is_recorded_whole_and_logged_by_its_shape(monkeypatch, capsys):
    async def relay(sid, sha):
        raise httpx.ConnectError(f"could not reach {URL} as {KEY}; " + TAIL)

    async def vertex(sid):
        return {}
    gw.media_plane.remember_secret(KEY)               # a key this process sealed
    monkeypatch.setattr(gw, "_hydrate_relay", relay)
    monkeypatch.setattr(gw, "_vertex_get", vertex)
    rec: dict = {}
    asyncio.run(gw._hydrate("sess_h2", rec, force=True))
    assert rec["hydrate_error"].startswith("ConnectError: could not reach ")
    _clean(rec["hydrate_error"])
    out = capsys.readouterr().out
    assert "type=ConnectError len=" in out
    _quiet(out)


def test_a_failed_checkpoint_is_recorded_whole_without_a_credential(monkeypatch, capsys):
    async def relay(sid, commit=True):
        raise RuntimeError(f"upload to {URL} refused, Authorization: Bearer {KEY}; " + TAIL)
    monkeypatch.setattr(gw, "_checkpoint_relay", relay)
    rec: dict = {}
    asyncio.run(gw._checkpoint("sess_c", rec, mid_turn=True))
    _clean(rec["checkpoint_error"])
    _quiet(capsys.readouterr().out)


# ── a test of an MCP connection ──────────────────────────────────────────────────────────────────
def test_an_mcp_servers_test_says_its_error_whole_without_its_token_or_what_its_address_carries(monkeypatch):
    code = "addressCodeValue98765"          # a query value of no known name: the address's own values are taken out
    url = f"https://mcp.example/mcp?code={code}"

    async def no_ssrf(u):
        return None

    async def post(c, u, headers, msg):
        raise httpx.ConnectError(f"POST {u} with {headers.get('authorization')} failed; " + TAIL)
    monkeypatch.setattr(gw, "_ssrf_check", no_ssrf)
    monkeypatch.setattr(gw, "_mcp_probe_post", post)
    out = asyncio.run(gw._mcp_list_tools(url, KEY))
    assert out["ok"] is False and out["error"].startswith("unreachable: POST https://mcp.example/mcp?code=")
    _clean(out["error"], code)

    calls = []

    async def post2(c, u, headers, msg):
        calls.append(msg.get("method"))
        if msg.get("method") == "initialize":
            return 200, httpx.Headers({}), json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"serverInfo": {"name": "s"}}})
        if msg.get("method") == "tools/list":
            return 200, httpx.Headers({}), json.dumps({"jsonrpc": "2.0", "id": 2, "error": {
                "code": -32000, "message": f"bad token {KEY} for {u}; " + TAIL}})
        return 202, httpx.Headers({}), ""
    monkeypatch.setattr(gw, "_mcp_probe_post", post2)
    out = asyncio.run(gw._mcp_list_tools(url, KEY))
    assert out["ok"] is False and calls == ["initialize", "notifications/initialized", "tools/list"]
    _clean(out["error"], code)


# ── a test of a memory engine ────────────────────────────────────────────────────────────────────
def test_an_engines_test_says_why_whole_without_its_key_or_what_its_address_carries(monkeypatch):
    code = "engineAddrValue9876543"

    class Engine:
        async def create(self, mid, body):
            raise RuntimeError(f"the store at https://engine.example/v1?code={code} refused the write with token "
                               f"{KEY}; " + TAIL)

        async def drop(self, mid):
            return None
    monkeypatch.setattr(gw, "_memory_probe_provider", lambda engine, key, base, org: Engine())
    said = asyncio.run(gw._memory_round_trip("graphiti", KEY, f"https://engine.example/v1?code={code}", ORG))
    assert "couldn't keep a record (the store at " in said
    _clean(said, code)


# ── a memory engine's own error, and a memory's last error ──────────────────────────────────────
def test_a_memory_engines_error_is_whole_without_its_key(monkeypatch):
    def answer(request):
        return httpx.Response(500, text=f"upstream failed for Token {KEY} at {URL}; " + TAIL)
    monkeypatch.setattr(memory_mem0, "transport", httpx.MockTransport(answer))
    with pytest.raises(memory_mem0.Mem0Unavailable) as e:
        asyncio.run(memory_mem0.Mem0(KEY)._call("GET", "/v1/memories/"))
    assert e.value.message.startswith("mem0 did not answer: HTTP 500 upstream failed for Token ")
    _clean(e.value.message)
    for cls, name in ((memory_mem0.Mem0Unavailable, "mem0"),):
        msg = cls(f"{KEY} at {URL} " + TAIL).message
        assert msg.startswith(f"{name} did not answer: ")
        _clean(msg)


def test_a_memorys_last_error_is_whole_without_a_credential(monkeypatch):
    written = []

    class Graph:
        async def upsert(self, label, vid, props):
            written.append(props)

    async def load(org, mid):
        return {"id": mid}
    gw.media_plane.remember_secret(KEY)
    monkeypatch.setattr(memory_plane, "GRAPH", Graph())
    monkeypatch.setattr(memory_plane, "_load", load)
    asyncio.run(memory_plane.mark(ORG, "hmem_x", f"the engine refused {KEY} at {URL}; " + TAIL))
    _clean(written[-1]["last_error"])


# ── HarnessRouter Cloud's refusal ────────────────────────────────────────────────────────────────
def test_clouds_refusal_and_an_unreachable_cloud_are_said_whole_without_the_destinations_key(monkeypatch):
    said = gw._cloud_refusal(500, {}, f"<html>upstream {KEY} at {URL} " + TAIL + "</html>", KEY)
    assert said.startswith("cloud answered 500: <html>upstream ")
    _clean(said)
    said = gw._cloud_refusal(422, {"error": {"param": "base", "message": f"no base for key {KEY}; " + TAIL}}, "", KEY)
    assert said.startswith("HarnessRouter Cloud did not take the agent harness: no base for key ")
    _clean(said)

    async def no(u):
        return None

    class Client:
        async def get(self, url, headers=None, timeout=None):
            raise httpx.ConnectError(f"GET {url} as {headers['authorization']}; " + TAIL)
    monkeypatch.setattr(gw, "_cloud_base_refused", no)
    monkeypatch.setattr(gw, "_checked_http", lambda: Client())
    with pytest.raises(gw.HTTPException) as e:
        asyncio.run(gw._cloud_me(f"https://cloud.example?token={QTOK}", KEY))
    assert e.value.status_code == 502
    _clean(str(e.value.detail))


# ── a plug call's record ─────────────────────────────────────────────────────────────────────────
def test_a_plug_calls_record_keeps_its_error_and_detail_whole_without_the_plugs_credentials(monkeypatch):
    rows = []

    async def upsert(label, vid, props):
        rows.append(props)

    async def no_handle(sid):
        return None
    monkeypatch.setattr(gw, "_vg_upsert", upsert)
    monkeypatch.setattr(gw, "_plug_trace_handle", no_handle)
    monkeypatch.setattr(gw, "_report_usage", lambda *a, **k: None)
    detail = {"query": f"find {KEY}", "urls": [URL], "note": "n" * 2000}
    asyncio.run(gw._plug_call_record("h1", "sess_p", ORG, "ws", "github", "search", "read", time.time(), "error",
                                     f"GitHub said: bad credentials {KEY} for {URL}; " + TAIL, detail=detail,
                                     secrets=(KEY,)))
    row = rows[-1]
    _clean(row["error"])
    kept = json.loads(row["detail"])                       # whole, and still JSON
    assert kept["note"] == "n" * 2000 and KEY not in row["detail"] and QTOK not in row["detail"]
    assert kept["query"].startswith("find ") and kept["urls"][0].startswith("https://api.example/v1/call?token=")
