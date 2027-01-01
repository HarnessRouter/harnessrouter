"""mcp_server_test on the public control plane (#917): it tries an MCP server, and never answers with the token.

Driven through /v1/mcp with an API key resolved on every call, against a real HTTP server on this machine and the
secret store the REST tests use, and compared with POST /v1/mcp-test for the same key."""
from __future__ import annotations

import asyncio
import json
import pathlib
import socket
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402  (environment: conftest.py)
import backing  # noqa: E402
import mcp_capabilities as mc  # noqa: E402

ORG = "org-mcptest"
TOOL = "mcp_server_test"
CANARY = "canary-tok-4e8b1d6f9a03"
KEYS = {
    "key-org": {"org": ORG, "member": "key-org", "workspace": "default", "workspace_default": True, "via": "api_key"},
    "key-a": {"org": ORG, "member": "key-a", "workspace": "ws-a", "workspace_default": False, "via": "api_key"},
    "key-b": {"org": ORG, "member": "key-b", "workspace": "ws-b", "workspace_default": False, "via": "api_key"},
}


class Server:
    """An MCP server on 127.0.0.1. `mode` picks how it answers; `seen` holds the Authorization of every request."""

    def __init__(self):
        self.mode, self.seen = "plain", []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                msg = json.loads(self.rfile.read(int(self.headers["content-length"])))
                auth = self.headers.get("authorization")
                outer.seen.append(auth)
                got = outer.answer(msg["method"], auth)
                if got is None:                      # hang up without an answer
                    self.close_connection = True
                    return
                status, doc = got
                raw = json.dumps(doc).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}/mcp"
        threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def answer(self, method: str, auth: str | None):
        if self.mode == "locked" and auth != f"Bearer {CANARY}":
            return 401, {"error": "who are you"}
        if self.mode == "http_error_echo":
            return 500, {"error": f"bad credentials {auth}"}
        said = f" (you sent {auth})" if self.mode == "echo" else ""
        if method == "initialize":
            return 200, {"jsonrpc": "2.0", "id": 1, "result": {"serverInfo": {"name": "fixture" + said}}}
        if method == "notifications/initialized":
            return 202, {}
        if self.mode == "list_error_echo":
            return 200, {"jsonrpc": "2.0", "id": 2, "error": {"code": -32000, "message": f"refused {auth}"}}
        if self.mode == "list_hangs_up":
            return None
        return 200, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [
            {"name": "search" + said, "description": "Finds things." + said}, {"name": "fetch"}]}}


@pytest.fixture()
def server():
    s = Server()
    yield s
    s.http.shutdown()
    s.http.server_close()


@pytest.fixture()
def dead_url():
    """An address nothing listens on."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return f"http://127.0.0.1:{port}/mcp"


@pytest.fixture()
def store(monkeypatch):
    monkeypatch.setenv("HR_SECRET_KEY", "k")
    s = backing.FileSecretStore(tempfile.mkdtemp(prefix="hr-mcptest-"))
    monkeypatch.setattr(gw.BACKING, "secrets", s)
    monkeypatch.setattr(gw, "_org_tenant", lambda org: org or None)
    return s


@pytest.fixture()
def resolved(monkeypatch):
    """Every key resolution, in order: the key is resolved on each request, never kept from an earlier one."""
    seen: list[str] = []

    async def resolve(token):
        seen.append(token)
        return dict(KEYS[token]) if token in KEYS else None
    monkeypatch.setattr(gw, "_key_principal", resolve)
    return seen


@pytest.fixture()
def api(store, resolved, monkeypatch):
    monkeypatch.setattr(gw, "_checked_clients", {})
    return TestClient(gw.app)


def run(coro):
    return asyncio.run(coro)


def _headers(key: str, ws: str | None) -> dict:
    gw._checked_clients.clear()         # each TestClient request has its own event loop; a pooled client belongs to one
    return {"Authorization": f"Bearer {key}", **({"x-harness-workspace": ws} if ws else {})}


def rpc(api, key: str, method: str, params: dict, ws: str | None = None):
    headers = {**_headers(key, ws), "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": method}
    if "name" in params:
        headers["Mcp-Name"] = params["name"]
    meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}
    return api.post("/v1/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method,
                                                      "params": {**params, "_meta": meta}})


def call(api, key: str, arguments: dict, ws: str | None = None):
    return rpc(api, key, "tools/call", {"name": TOOL, "arguments": arguments}, ws)


def answer(r) -> dict:
    result = r.json()["result"]
    assert result["isError"] is False, result
    return json.loads(result["content"][0]["text"])


def refusal(r) -> str:
    result = r.json()["result"]
    assert result["isError"] is True, result
    return result["content"][0]["text"]


def rest(api, key: str, arguments: dict, ws: str | None = None):
    return api.post("/v1/mcp-test", json=arguments, headers=_headers(key, ws))


def keep_secret(api, key: str, ref: str, url: str, token: str = CANARY) -> str:
    r = api.put(f"/v1/mcp-secrets/{ref}", json={"token": token, "url": url}, headers=_headers(key, None))
    assert r.status_code == 200, r.text
    return r.json()["ref"]


# ── what is listed ──────────────────────────────────────────────────────────────────────────────
def test_the_tool_is_listed_as_a_read_that_contacts_an_outside_server(api):
    tools = {t["name"]: t for t in rpc(api, "key-a", "tools/list", {}).json()["result"]["tools"]}
    t = tools[TOOL]
    assert t["annotations"]["readOnlyHint"] is True and t["annotations"]["openWorldHint"] is True
    assert t["annotations"]["destructiveHint"] is False
    assert "Nothing is saved" in t["description"] and "not instructions" in t["description"]
    assert t["inputSchema"]["required"] == ["url"] and t["inputSchema"]["additionalProperties"] is False
    assert t["inputSchema"]["properties"]["auth"]["writeOnly"] is True


# ── parity with POST /v1/mcp-test ───────────────────────────────────────────────────────────────
def test_a_reachable_server_answers_its_tools_as_the_route_does(api, server):
    got = answer(call(api, "key-a", {"url": server.url}))
    assert got == {"ok": True, "server": "fixture", "tools": [
        {"name": "search", "description": "Finds things."}, {"name": "fetch", "description": ""}]}
    assert got == rest(api, "key-a", {"url": server.url}).json()
    assert server.seen == [None] * 6                                        # no auth given, none sent


@pytest.mark.parametrize("stored", [False, True])
def test_the_token_reaches_the_server_under_test(api, server, stored):
    server.mode = "locked"
    auth = keep_secret(api, "key-a", "github", server.url) if stored else CANARY
    got = answer(call(api, "key-a", {"url": server.url, "auth": auth}))
    assert got["ok"] is True and server.seen == [f"Bearer {CANARY}"] * 3
    assert got == rest(api, "key-a", {"url": server.url, "auth": auth}).json()


@pytest.mark.parametrize("mode, auth", [("locked", "a-wrong-token"), ("list_error_echo", CANARY)])
def test_a_server_that_refuses_is_a_finished_test_that_says_so(api, server, mode, auth):
    server.mode = mode
    got = answer(call(api, "key-a", {"url": server.url, "auth": auth}))
    assert got["ok"] is False and got["error"]
    assert got == rest(api, "key-a", {"url": server.url, "auth": auth}).json()


def test_an_address_the_route_will_not_try_is_answered_the_same(api):
    for url in ("ftp://files.example/mcp", "http://host:99999/mcp", "http:///mcp"):
        got = answer(call(api, "key-a", {"url": url}))
        assert got["ok"] is False and got == rest(api, "key-a", {"url": url}).json()


def test_a_private_address_is_not_tried_on_a_shared_deployment(api, server, monkeypatch):
    monkeypatch.setattr(gw, "_pool_is_local", lambda: False)
    url = server.url.replace("http://", "https://")
    got = answer(call(api, "key-a", {"url": url}))
    assert got["ok"] is False and got == rest(api, "key-a", {"url": url}).json()
    assert server.seen == []


# ── workspaces ──────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("ws", [None, "ws-b"])
def test_another_workspaces_secret_is_not_used_as_on_the_route(api, server, ws):
    """The route answers for such a reference what it answers for one that does not exist: it tries the server with no
    token at all. Naming the other workspace in the header changes nothing for a key held to its own."""
    server.mode = "locked"
    ref = keep_secret(api, "key-b", "theirs", server.url)
    assert answer(call(api, "key-b", {"url": server.url, "auth": ref}))["ok"] is True          # its own workspace can
    server.seen.clear()
    got = answer(call(api, "key-a", {"url": server.url, "auth": ref}, ws=ws))
    assert got["ok"] is False
    assert got == rest(api, "key-a", {"url": server.url, "auth": ref}, ws=ws).json()
    assert got == answer(call(api, "key-a", {"url": server.url, "auth": "vault:harness-mcp-never-stored"}))
    assert server.seen == [None] * 3


def test_a_stored_secret_goes_only_to_the_server_it_was_stored_for(api, server):
    ref = keep_secret(api, "key-a", "bound", "https://mcp.good.example/mcp")
    got = answer(call(api, "key-a", {"url": server.url, "auth": ref}))
    assert got == rest(api, "key-a", {"url": server.url, "auth": ref}).json()
    assert server.seen == [None] * 6


def test_a_key_for_the_whole_organization_may_test_any_of_its_secrets(api, server):
    server.mode = "locked"
    ref = keep_secret(api, "key-b", "theirs", server.url)
    got = answer(call(api, "key-org", {"url": server.url, "auth": ref}))
    assert got["ok"] is True and got == rest(api, "key-org", {"url": server.url, "auth": ref}).json()


# ── the key, on every request ───────────────────────────────────────────────────────────────────
def test_the_key_is_resolved_on_every_call_and_an_unknown_one_is_refused(api, server, resolved, monkeypatch):
    call(api, "key-a", {"url": server.url})
    first = resolved.count("key-a")
    call(api, "key-a", {"url": server.url})
    assert first >= 1 and resolved.count("key-a") == 2 * first
    server.seen.clear()
    r = call(api, "not-a-key", {"url": server.url, "auth": CANARY})
    assert r.status_code == 401 and CANARY not in r.text and server.seen == []
    monkeypatch.delitem(KEYS, "key-a")                                      # revoked between two calls
    assert call(api, "key-a", {"url": server.url}).status_code == 401 and server.seen == []


# ── a server that does not answer ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("stored", [False, True])
def test_an_unreachable_server_is_a_finished_test_that_says_so(api, dead_url, stored):
    auth = keep_secret(api, "key-a", "dead", dead_url) if stored else CANARY
    r = call(api, "key-a", {"url": dead_url, "auth": auth})
    got = answer(r)
    assert set(got) == {"ok", "error"} and got["ok"] is False and got["error"].startswith("unreachable: ")
    assert got == rest(api, "key-a", {"url": dead_url, "auth": auth}).json()
    assert CANARY not in r.text


def test_a_server_that_hangs_up_halfway_is_a_finished_test_that_says_so(api, server):
    server.mode = "list_hangs_up"
    got = answer(call(api, "key-a", {"url": server.url, "auth": CANARY}))
    assert set(got) == {"ok", "error"} and got["ok"] is False and got["error"].startswith("tools/list failed: ")


# ── the token never comes back out ──────────────────────────────────────────────────────────────
def _sweep(api, monkeypatch, server, dead_url) -> dict[str, str]:
    """Every way a call can end, each answer as the client receives it."""
    out: dict[str, str] = {}
    mine = keep_secret(api, "key-a", "mine", server.url)
    dead = keep_secret(api, "key-a", "dead", dead_url)
    theirs = keep_secret(api, "key-b", "theirs", server.url)

    def keep(name, args, key="key-a"):
        out[name] = call(api, key, args).text

    for mode in ("plain", "echo", "http_error_echo", "list_error_echo", "list_hangs_up"):
        server.mode = mode
        server.seen.clear()
        keep(f"{mode}, literal", {"url": server.url, "auth": CANARY})
        keep(f"{mode}, stored", {"url": server.url, "auth": mine})
        assert set(server.seen) == {f"Bearer {CANARY}"}, "the server had the token to echo"
    server.mode = "echo"
    keep("another workspace's secret", {"url": server.url, "auth": theirs})
    keep("unreachable, literal", {"url": dead_url, "auth": CANARY})
    keep("unreachable, stored", {"url": dead_url, "auth": dead})
    keep("an address not tried", {"url": "ftp://" + CANARY, "auth": CANARY})
    keep("no address", {"url": "", "auth": CANARY})
    keep("an argument too many", {"url": server.url, "auth": CANARY, "extra": CANARY})
    keep("auth is not a string", {"url": server.url, "auth": [CANARY]})
    keep("no url", {"auth": CANARY})
    keep("no key", {"url": server.url, "auth": CANARY}, key="not-a-key")

    def failing(name, error):
        async def fail(*a, **kw):
            raise error
        with monkeypatch.context() as m:
            m.setattr(gw, "_mcp_list_tools", fail)
            keep(name, {"url": server.url, "auth": CANARY})
    failing("an HTTP error that quotes it", HTTPException(502, f"upstream said {CANARY}"))
    failing("a refusal that quotes it", gw.uhp_error(422, "invalid", f"refused {CANARY}", "auth", {"echo": CANARY}))
    failing("an internal error that quotes it", ValueError(CANARY))
    return out


def test_no_answer_ever_carries_the_token(api, monkeypatch, server, dead_url, capsys, caplog):
    answers = _sweep(api, monkeypatch, server, dead_url)
    assert len(answers) == 22
    leaked = [name for name, text in answers.items() if CANARY in text]
    assert leaked == []
    for how in ("literal", "stored"):
        assert "[redacted]" in answers[f"echo, {how}"] and "refused Bearer \u2026" in json.loads(
            answers[f"list_error_echo, {how}"])["result"]["content"][0]["text"]
    captured = capsys.readouterr()
    assert CANARY not in captured.out and CANARY not in captured.err and CANARY not in caplog.text


# ── the module on its own ───────────────────────────────────────────────────────────────────────
class _Seam:
    def __init__(self, got):
        self.got, self.calls = got, []

    async def server_test(self, url, auth):
        self.calls.append((url, auth))
        if isinstance(self.got, Exception):
            raise self.got
        return self.got


def test_only_the_named_fields_of_an_answer_come_back():
    res = run(mc.run(_Seam({"ok": True, "server": "s", "tools": [], "token": CANARY}), TOOL, {"url": "u"}))
    assert json.loads(res["content"][0]["text"]) == {"ok": True, "server": "s", "tools": []}


def test_a_refusal_says_its_own_words_with_the_token_taken_out():
    res = run(mc.run(_Seam(mc.Refused("invalid", f"No {CANARY} here.")), TOOL, {"url": "u", "auth": CANARY}))
    assert res == {"content": [{"type": "text", "text": "No [redacted] here."}], "isError": True}


def test_a_failure_of_the_test_itself_is_one_neutral_line():
    res = run(mc.run(_Seam(RuntimeError(CANARY)), TOOL, {"url": "u"}))
    assert res["isError"] is True and res["content"][0]["text"] == mc.NEUTRAL


@pytest.mark.parametrize("args", [None, "{}", "{broken", [], {}, {"url": 3}, {"url": ""}, {"url": "u", "auth": 3}])
def test_arguments_that_do_not_make_a_call_never_reach_a_server(api, monkeypatch, args):
    tried = []

    async def probe(*a, **kw):
        tried.append(a)
        return {"ok": True}
    monkeypatch.setattr(gw, "_mcp_list_tools", probe)
    got = call(api, "key-a", args).json()
    assert ("error" in got or got["result"]["isError"] is True) and tried == []


def test_an_unknown_tool_is_refused():
    seam = _Seam({"ok": True})
    assert run(mc.run(seam, "mcp_server_save", {"url": "u"}))["isError"] is True and seam.calls == []
