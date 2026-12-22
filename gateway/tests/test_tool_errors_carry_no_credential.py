"""Words an agent or a person reads from a failed tool, media job, connection test or schema go through _error_words
with the connection's own secrets in reach; a log line names a workspace file by its length and extension and a route
by its template. Each test plants a key and a URL-query token (and, where the call has one, the connection's own
address or the text it was entering) where the failing call can put them, and reads everything that comes out."""
import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
import backing  # noqa: E402
import browser_plane  # noqa: E402
import media_plane  # noqa: E402
import plugs_plane  # noqa: E402
import sql_plane  # noqa: E402

KEY = "hf_kp7vq2planted91c4e3b0"      # shorter than any key shape the scrubber knows: only an exact match removes it
QTOKEN = "qt-planted-0d8e5b7a2f6c"
QUERY_URL = f"https://hooks.example.com/in?token={QTOKEN}"
# a provider's signed download link: its signature parameter is not one the shapes name, so only the address's own
# values (_url_secrets) take it out
SIGNED_URL = f"https://files.example.com/out/clip.mp4?X-Amz-Expires=900&X-Amz-Signature={QTOKEN}"
PATH_TOKEN = "sess-planted-4f2a9c1e7b"
CONNECT_URL = f"wss://connect.example.com/{PATH_TOKEN}?apiKey={QTOKEN}"
LIVE_URL = f"https://live.example.com/view/{PATH_TOKEN}"
TYPED = "pw-planted-77c1a9e2"
PERSON_FILE = "clients/acme-payroll-2026.xlsx"
DSN = f"postgresql://app:{KEY}@db.example.com:5432/shop?sslmode=require&sslpassword={QTOKEN}"


def _clean(text, *more) -> None:
    text = str(text)
    for v in (KEY, QTOKEN, *more):
        assert v not in text, text


def _result_text(resp) -> str:
    return json.loads(resp.body)["result"]["content"][0]["text"]


# ── the browser plug ─────────────────────────────────────────────────────────────────────────

class _Registry:
    def __init__(self, rec):
        self.rec = rec

    async def get(self, sid):
        return self.rec

    async def bump(self, sid, **kw):
        return None


class _Attached:
    def __init__(self, rec):
        self.allow, self.deny, self.host_cache = [], [], {}
        self.closed, self.opened = False, False
        self.lock = asyncio.Lock()
        self.cdp_url, self.live_url = rec["cdp_url"], rec["live_url"]


def _browser(monkeypatch, *, attach_error=None, call_error=None) -> list[dict]:
    rec = {"sid": "s1", "hid": "h1", "org": "o1", "workspace": "w1", "vendor_id": "v1", "cdp_url": CONNECT_URL,
           "live_url": LIVE_URL, "control": "agent"}
    rows: list[dict] = []

    async def attach(r):
        if attach_error is not None:
            raise attach_error
        return _Attached(r)

    async def call(s, tool, args):
        raise call_error

    async def upsert(label, vid, props):
        rows.append(props)

    async def no_trace(sid):
        return None
    monkeypatch.setattr(browser_plane, "configured", lambda: True)
    monkeypatch.setattr(browser_plane, "api_key", lambda: KEY)
    monkeypatch.setattr(browser_plane, "registry", _Registry(rec))
    monkeypatch.setattr(browser_plane, "attach", attach)
    monkeypatch.setattr(browser_plane, "call", call)
    monkeypatch.setattr(gw, "_vg_upsert", upsert)
    monkeypatch.setattr(gw, "_plug_trace_handle", no_trace)
    monkeypatch.setattr(gw, "_report_usage", lambda *a, **k: None)
    return rows


def _browser_call(tool: str, args: dict) -> str:
    return _result_text(asyncio.run(gw._browser_plug_call(1, "h1", "s1", "o1", "w1", tool, {"risk": "write"}, args,
                                                          {}, time.time())))


def test_a_browser_tool_error_reaches_the_agent_and_the_record_without_the_sessions_secrets(monkeypatch):
    said = f"Typing failed: Target closed; text {TYPED!r}; browser {CONNECT_URL}; key {KEY}; page {QUERY_URL}"
    rows = _browser(monkeypatch, call_error=browser_plane.BrowserToolError(said))
    out = _browser_call("type", {"ref": "e1", "text": TYPED})
    assert out.startswith("Typing failed: Target closed")            # the agent still reads what went wrong
    _clean(out, PATH_TOKEN, TYPED)
    assert rows and rows[-1]["outcome"] == "error"
    _clean(json.dumps(rows), PATH_TOKEN, TYPED)


def test_a_browser_that_cannot_be_reached_is_recorded_without_its_addresses_or_key(monkeypatch):
    rows = _browser(monkeypatch, attach_error=ConnectionError(f"connect_over_cdp {CONNECT_URL} refused; live view "
                                                              f"{LIVE_URL}; key {KEY}"))
    out = _browser_call("snapshot", {})
    _clean(out, PATH_TOKEN)
    assert rows and rows[-1]["outcome"] == "error" and rows[-1]["error"].startswith("attach: ConnectionError")
    _clean(json.dumps(rows), PATH_TOKEN)


# ── media jobs ───────────────────────────────────────────────────────────────────────────────

def test_a_media_providers_refusal_reaches_the_agent_and_the_attempts_without_its_key(monkeypatch):
    cand = {"model": "m1", "provider": "p1"}
    steps = [(cand, []), (None, [])]
    monkeypatch.setattr(gw.media_plane, "resolve", lambda *a, **k: steps.pop(0))

    async def call(c, prov, params, budget):
        raise media_plane.MediaError(f"the provider refused key {KEY}; see {QUERY_URL}")
    monkeypatch.setattr(gw, "_media_call", call)
    budget = type("Budget", (), {"billed": 0})()
    providers = {"p1": {"api_key": KEY, "base_url": "https://p.example.com"}}
    with pytest.raises(gw._MediaNoModel) as got:
        asyncio.run(gw._media_chain("text_to_video", {}, providers, budget))
    assert got.value.attempts and "the provider refused" in got.value.attempts[0]["error"]
    _clean(got.value.text)
    _clean(json.dumps(got.value.attempts))


def test_a_finished_render_that_could_not_be_fetched_is_recorded_without_its_signed_address(monkeypatch):
    """No key is in reach here (a download link carries its own): the link's values are taken out."""
    async def fetch(url):
        raise media_plane.MediaError(f"the file at {url} could not be read")
    monkeypatch.setattr(gw, "_media_fetch", fetch)
    payload = type("Payload", (), {"data": None, "url": SIGNED_URL, "transcript": ""})()
    job = {"id": "j1"}
    assert asyncio.run(gw._media_land_payload(job, payload)) is False
    assert job["error"].startswith("the file at https://files.example.com/out/clip.mp4")
    _clean(job["error"])


def test_a_chain_that_cannot_read_its_starting_picture_records_why_through_the_cleaner(monkeypatch):
    async def providers():
        return {}

    async def read_image(session, med):
        raise media_plane.MediaError(f"the picture could not be read from {QUERY_URL}")
    monkeypatch.setattr(gw, "_media_providers", providers)
    monkeypatch.setattr(gw, "_media_read_image", read_image)
    job = {"id": "j1", "attempts": [], "model": "m0", "session": "s1", "capability": "image_to_video",
           "params": {"from_media": "med1"}}
    assert asyncio.run(gw._media_job_resubmit(job, None)) is False
    assert "the picture could not be read" in job["attempts"][0]["error"]
    _clean(job["attempts_json"])


def test_a_media_tool_that_cannot_use_its_input_picture_says_why_through_the_cleaner(monkeypatch):
    async def resolve(sid, ref):
        raise media_plane.MediaError(f"that picture is not readable at {QUERY_URL}")
    monkeypatch.setattr(gw, "_media_resolve_input_image", resolve)
    got = asyncio.run(gw._media_tool_call("generate_video", {"prompt": "a boat", "from_image": "med_1"},
                                          "h1", "s1", "o1", "e1"))
    assert got["isError"] is True and "that picture is not readable" in got["content"][0]["text"]
    _clean(got["content"][0]["text"])


# ── connection tests, schemas and query answers ─────────────────────────────────────────────

def _probe(monkeypatch, answers: list):
    async def no_ssrf(url):
        return None

    async def post(c, url, headers, msg):
        step = answers.pop(0)
        if isinstance(step, Exception):
            raise step
        return step
    monkeypatch.setattr(gw, "_ssrf_check", no_ssrf)
    monkeypatch.setattr(gw, "_mcp_probe_post", post)


def test_a_connection_test_refused_at_initialize_says_why_without_the_servers_token(monkeypatch):
    _probe(monkeypatch, [gw._McpProbeRefused(f"the answer quoted Bearer {KEY} for {QUERY_URL}")])
    got = asyncio.run(gw._mcp_list_tools(QUERY_URL, KEY))
    assert got["ok"] is False and got["error"].startswith("initialize: the answer quoted")
    _clean(got["error"])


def test_a_connection_test_refused_at_tools_list_says_why_without_the_servers_token(monkeypatch):
    init = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"serverInfo": {"name": "s"}}})
    _probe(monkeypatch, [(200, httpx.Headers(), init), (202, httpx.Headers(), ""),
                         gw._McpProbeRefused(f"the list quoted {KEY} for {QUERY_URL}")])
    got = asyncio.run(gw._mcp_list_tools(QUERY_URL, KEY))
    assert got["ok"] is False and got["error"].startswith("tools/list: the list quoted")
    _clean(got["error"])


def _echo() -> sql_plane.SqlError:
    return sql_plane.SqlError(sql_plane._clean_db_error(OSError(
        f"connection to server failed (password={KEY}); tried "
        f"postgresql://db.example.com:5432/shop?sslmode=require&sslpassword={QTOKEN}")))


def test_a_database_connection_test_says_why_without_the_connection_strings_credentials(monkeypatch):
    async def validate(engine, conn):
        return engine, conn, "db.example.com", "shop"

    async def introspect(*a, **kw):
        raise _echo()
    monkeypatch.setattr(gw, "_db_validate", validate)
    monkeypatch.setattr(gw.sql_plane, "introspect", introspect)
    got = asyncio.run(gw._db_probe("postgres", DSN))
    assert got["ok"] is False and "connection to server failed" in got["error"]
    _clean(got["error"])


def _schema_rows(monkeypatch):
    async def run_query(engine, dsn, sql, **kw):
        if sql.startswith("SELECT * FROM"):
            raise _echo()
        return {"columns": ["s", "t", "c", "d", "n"], "rows": [["public", "orders", "id", "int", "NO"]],
                "truncated": False}
    monkeypatch.setattr(gw.sql_plane, "run_query", run_query)


def test_a_schema_table_that_could_not_be_sampled_says_why_without_the_credentials(monkeypatch):
    _schema_rows(monkeypatch)

    async def vertex(hid):
        return {"org": "org-lines", "mcp_servers": "[]"}

    async def resolve(server, hid, org, listed, key="", check_enabled=False):
        return {"id": "mcp.database"}, {"engine": "postgres", "dsn": DSN, "sample_rows": 2}
    monkeypatch.setattr(gw, "_harness_vertex", vertex)
    monkeypatch.setattr(gw, "_hosted_resolve", resolve)
    headers = {"authorization": "Bearer " + gw._mint_hosted_cred("h_lines", "hsess_lines", "harness-hosted-lines")}
    r = TestClient(gw.app).post("/v1/mcp/database", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "schema", "arguments": {}}})
    text = r.json()["result"]["content"][0]["text"]
    assert "connection to server failed" in json.loads(text)["tables"][0]["sample_error"]
    _clean(text)


def _route_door(monkeypatch):
    async def principal(request):
        return {"org": "org-lines", "member": "me@local"}

    async def harness(hid, caller):
        return {"org": "org-lines", "mcp_servers": "[]"}

    async def resolve(server, hid, org, listed, entry_id=None, **kw):
        return {"id": "mcp.database"}, {"engine": "postgres", "dsn": DSN, "sample_rows": 2}
    monkeypatch.setattr(gw, "_pub_principal", principal)
    monkeypatch.setattr(gw, "_harness_for_route", harness)
    monkeypatch.setattr(gw, "_hosted_resolve", resolve)


def test_a_dashboard_query_answer_carries_the_databases_sentence_without_the_credentials(monkeypatch):
    async def run_query(*a, **kw):
        raise _echo()
    monkeypatch.setattr(gw.sql_plane, "run_query", run_query)
    _route_door(monkeypatch)
    r = TestClient(gw.app).post("/v1/harnesses/h1/servers/e1/query", json={"sql": "select 1"})
    assert r.status_code == 502 and "connection to server failed" in r.text
    _clean(r.text)


def test_a_schema_answer_carries_each_tables_sample_error_without_the_credentials(monkeypatch):
    _schema_rows(monkeypatch)
    _route_door(monkeypatch)
    r = TestClient(gw.app).get("/v1/harnesses/h1/servers/e1/schema")
    assert r.status_code == 200 and "connection to server failed" in r.json()["tables"][0]["sample_error"]
    _clean(r.text)


# ── plugs ────────────────────────────────────────────────────────────────────────────────────

def test_a_backend_health_error_inside_a_plug_result_carries_no_credential(monkeypatch):
    def answer(request):
        return httpx.Response(500, text=f"health failed for Bearer {KEY} at {QUERY_URL}")
    monkeypatch.setattr(plugs_plane, "transport", httpx.MockTransport(answer))
    out = json.loads(asyncio.run(plugs_plane.call("insforge", "get_project", {}, {"api_key": KEY},
                                                  {"url": "https://backend.example.com"})))
    assert out["health"]["error"].startswith("InsForge answered 500: health failed")
    _clean(json.dumps(out))


def test_a_refused_application_secret_is_said_without_the_secret(monkeypatch):
    async def token(c, fields, config):
        raise plugs_plane.PlugToolError(f"AADSTS7000215: Invalid client secret provided ({fields['client_secret']}) "
                                        f"at {QUERY_URL}")
    monkeypatch.setattr(plugs_plane, "_m365_token", token)
    with pytest.raises(HTTPException) as got:
        asyncio.run(gw._m365_connect("o1", {"mode": "application", "tenant_id": "t", "client_id": "c"}, {},
                                     {"client_secret": KEY}))
    assert got.value.status_code == 400 and "AADSTS7000215" in json.dumps(got.value.detail)
    _clean(json.dumps(got.value.detail))


# ── workspace files in log lines ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path, want", [
    (PERSON_FILE, "len=30 ext=.xlsx"),
    (".harness/agent-subdir", "len=21 ext=- top=.harness"),
    ("tmp/run/notes.md", "len=16 ext=.md top=tmp"),
    ("drafts/offer letter.my-secret-token", "len=35 ext=-"),
])
def test_a_workspace_path_is_named_by_its_length_its_extension_and_a_folder_we_make(path, want):
    assert backing.ws_path_label(path) == want


def test_a_removal_record_the_store_refused_is_logged_without_the_files_name(monkeypatch, capsys):
    async def refused(key, body, kb=None):
        return False
    monkeypatch.setattr(gw, "_blob_put", refused)
    assert asyncio.run(gw._put_tombstone("s1", PERSON_FILE)) is False
    out = capsys.readouterr().out
    assert "tombstone rejected sid=s1" in out and "ext=.xlsx" in out
    assert "acme-payroll" not in out and "clients/" not in out


def test_an_apps_copy_not_stored_is_logged_without_the_files_name_or_the_errors_words(capsys):
    class Blob:
        async def put(self, kb, key, data):
            raise RuntimeError(f"store refused {PERSON_FILE} with {KEY} at {QUERY_URL}")
    assert asyncio.run(backing.put_app_capture(Blob(), "kb", "s1", PERSON_FILE, b"x")) is False
    out = capsys.readouterr().out
    assert "durable capture failed sid=s1" in out and "ext=.xlsx" in out
    _clean(out, "acme-payroll")


def test_a_moved_apps_copy_not_carried_is_logged_without_either_name(monkeypatch, capsys):
    async def got(sid, cid):
        return b"x", "", ""

    async def put(*a, **kw):
        raise RuntimeError(f"store refused {KEY}")
    monkeypatch.setattr(gw, "_container_file_bytes", got)
    monkeypatch.setattr(gw.backing, "put_app_capture", put)
    state = ({PERSON_FILE: ("c1", True)}, {})
    asyncio.run(gw._carry_captures("s1", "clients", "archive/acme-old", state))
    out = capsys.readouterr().out
    assert "capture not carried sid=s1" in out and "ext=.xlsx" in out
    _clean(out, "acme-payroll", "acme-old")


# ── the sweep: log lines with an error's or a request's words ───────────────────────────────

def test_a_media_fetch_retry_is_logged_by_its_errors_shape():
    why = gw._media_fetch_why(RuntimeError(f"pool closed for {SIGNED_URL} with {KEY}"))
    assert why.startswith("type=RuntimeError len=")
    _clean(why)


def test_a_record_too_long_is_logged_by_its_route_and_not_the_path_it_came_on(capsys):
    route = type("Route", (), {"path": "/v1/sessions/{sid}/files/{path:path}"})()
    request = Request({"type": "http", "method": "PUT", "path": f"/v1/sessions/s1/files/{PERSON_FILE}",
                       "query_string": f"token={QTOKEN}".encode(), "headers": [], "route": route})
    asyncio.run(gw._store_too_long(request, backing.StoreTooLong("too long")))
    out = capsys.readouterr().out
    assert "too_long on PUT /v1/sessions/{sid}/files/{path:path}" in out
    _clean(out, "acme-payroll")


@pytest.mark.parametrize("name, logged", [
    ("claude-sonnet-4-5", "'claude-sonnet-4-5'"),
    ("openai/gpt-5.1", "'openai/gpt-5.1'"),
    (f"sk-proj-{'Ab3' * 16}", "(a model name of 56 characters)"),
    (f"use {KEY} please", f"(a model name of {len(KEY) + 11} characters)"),
])
def test_a_model_a_request_named_is_logged_as_an_id_or_by_its_length(name, logged):
    assert gw._model_label(name) == logged
