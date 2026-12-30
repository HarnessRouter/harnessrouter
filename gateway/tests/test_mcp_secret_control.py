"""The MCP secret tools on the public control plane (#917): a secret goes in and never comes back out.

Driven through /v1/mcp with an API key resolved on every call, against the same secret store the REST routes
use, and compared with PUT and DELETE /v1/mcp-secrets/{ref} for the same key: what a tool answers is what the
route answers, without the store's tenant, and what a key may not reach is refused through both."""
from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import tempfile

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402  (environment: conftest.py)
import backing  # noqa: E402
import mcp_secret_control as msc  # noqa: E402

ORG = "org-mcpsecret"
CANARY = "canary-tok-7f3a9c1e5b2d"
GOOD = "https://mcp.good.example/mcp"
KEYS = {
    "key-org": {"org": ORG, "member": "key-org", "workspace": "default", "workspace_default": True, "via": "api_key"},
    "key-a": {"org": ORG, "member": "key-a", "workspace": "ws-a", "workspace_default": False, "via": "api_key"},
    "key-b": {"org": ORG, "member": "key-b", "workspace": "ws-b", "workspace_default": False, "via": "api_key"},
}


@pytest.fixture()
def store(monkeypatch):
    monkeypatch.setenv("HR_SECRET_KEY", "k")
    s = backing.FileSecretStore(tempfile.mkdtemp(prefix="hr-mcpsecret-"))
    monkeypatch.setattr(gw.BACKING, "secrets", s)
    monkeypatch.setattr(gw, "_org_tenant", lambda org: org or None)
    return s


@pytest.fixture()
def resolved(monkeypatch):
    """Every key resolution, counted: the key is resolved on each request, never kept from an earlier one."""
    seen: list[str] = []

    async def resolve(token):
        seen.append(token)
        return dict(KEYS[token]) if token in KEYS else None
    monkeypatch.setattr(gw, "_key_principal", resolve)
    return seen


@pytest.fixture()
def api(store, resolved):
    return TestClient(gw.app)


def run(coro):
    return asyncio.run(coro)


def call(api, key: str, name: str, arguments: dict, ws: str | None = None):
    """One tools/call on /v1/mcp: (the HTTP response, the tool result)."""
    headers = {"Authorization": f"Bearer {key}", "MCP-Protocol-Version": "2026-07-28",
               "Mcp-Method": "tools/call", "Mcp-Name": name}
    if ws:
        headers["x-harness-workspace"] = ws
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": arguments,
                       "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                                 "io.modelcontextprotocol/clientCapabilities": {}}}}
    r = api.post("/v1/mcp", json=body, headers=headers)
    return r, (r.json().get("result") if r.status_code == 200 else None)


def answer(result: dict) -> dict:
    assert result["isError"] is False, result
    return json.loads(result["content"][0]["text"])


def refusal(result: dict) -> str:
    assert result["isError"] is True, result
    return result["content"][0]["text"]


def rest(api, key: str, method: str, ref: str, ws: str | None = None, **body):
    headers = {"Authorization": f"Bearer {key}", **({"x-harness-workspace": ws} if ws else {})}
    if method == "PUT":
        return api.put(f"/v1/mcp-secrets/{ref}", json=body, headers=headers)
    return api.delete(f"/v1/mcp-secrets/{ref}", headers=headers)


def stored(ref: str) -> str | None:
    return run(gw._vault_get(ORG, gw._mcp_secret_key(ref)))


def listed(api) -> dict:
    headers = {"Authorization": "Bearer key-org", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/list"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
            "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                                 "io.modelcontextprotocol/clientCapabilities": {}}}}
    r = api.post("/v1/mcp", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return {t["name"]: t for t in r.json()["result"]["tools"]}


# ── what is listed ──────────────────────────────────────────────────────────────────────────────
def test_both_tools_are_listed_as_writes_that_replace_and_say_what_they_change(api):
    tools = listed(api)
    for name in ("mcp_secret_set", "mcp_secret_delete"):
        t = tools[name]
        assert t["annotations"]["readOnlyHint"] is False and t["annotations"]["destructiveHint"] is True
        assert t["annotations"]["idempotentHint"] is True and t["annotations"]["openWorldHint"] is False
        assert "harness" in t["description"], "a tool that changes what a harness can reach says so"
        assert t["inputSchema"]["additionalProperties"] is False and "outputSchema" not in t
    assert "never" in tools["mcp_secret_set"]["description"] and "returned" in tools["mcp_secret_set"]["description"]
    assert tools["mcp_secret_set"]["inputSchema"]["required"] == ["ref", "token"]


# ── parity with the REST routes ─────────────────────────────────────────────────────────────────
def test_a_set_answers_what_the_route_answers_and_stores_the_token(api):
    _, res = call(api, "key-a", "mcp_secret_set", {"ref": "github", "token": CANARY, "url": GOOD})
    got = answer(res)
    assert stored("github") == CANARY
    r = rest(api, "key-a", "PUT", "github", token=CANARY, url=GOOD)
    assert r.status_code == 200, r.text
    want = {k: v for k, v in r.json().items() if k != "tenant"}
    assert got == want == {"ref": f"vault:{gw._mcp_secret_key('github')}", "other_workspaces_dropped": 0}


def test_a_delete_answers_what_the_route_answers_and_removes_the_token(api):
    call(api, "key-a", "mcp_secret_set", {"ref": "github", "token": CANARY, "url": GOOD})
    got = answer(call(api, "key-a", "mcp_secret_delete", {"ref": "github"})[1])
    assert stored("github") is None
    rest(api, "key-a", "PUT", "linear", token=CANARY, url=GOOD)
    r = rest(api, "key-a", "DELETE", "linear")
    assert r.status_code == 200 and got == {**r.json(), "ref": f"vault:{gw._mcp_secret_key('github')}"}
    assert got == {"ref": f"vault:{gw._mcp_secret_key('github')}", "deleted": True}


def test_a_secret_that_is_not_there_is_refused_in_the_routes_own_words(api):
    text = refusal(call(api, "key-a", "mcp_secret_delete", {"ref": "never-stored"})[1])
    r = rest(api, "key-a", "DELETE", "never-stored")
    assert r.status_code == 404 and r.json()["error"]["message"] in text


def test_an_address_that_cannot_bind_is_refused_in_the_routes_own_words(api):
    text = refusal(call(api, "key-a", "mcp_secret_set", {"ref": "x", "token": CANARY, "url": "ftp://nope"})[1])
    r = rest(api, "key-a", "PUT", "x", token=CANARY, url="ftp://nope")
    assert r.status_code == 422 and r.json()["error"]["message"] in text
    assert stored("x") is None


# ── the key, on every request ───────────────────────────────────────────────────────────────────
def test_the_key_is_resolved_on_every_call_and_an_unknown_one_is_refused(api, resolved):
    before = len(resolved)
    call(api, "key-a", "mcp_secret_set", {"ref": "a1", "token": CANARY})
    call(api, "key-a", "mcp_secret_delete", {"ref": "a1"})
    assert resolved[before:].count("key-a") >= 2
    r, _ = call(api, "not-a-key", "mcp_secret_set", {"ref": "a2", "token": CANARY})
    assert r.status_code == 401 and stored("a2") is None


# ── workspaces ──────────────────────────────────────────────────────────────────────────────────
def test_a_key_held_to_a_workspace_cannot_write_or_delete_another_workspaces_secret(api):
    answer(call(api, "key-b", "mcp_secret_set", {"ref": "shared", "token": "b-token-original", "url": GOOD})[1])
    over = refusal(call(api, "key-a", "mcp_secret_set", {"ref": "shared", "token": CANARY, "url": GOOD})[1])
    gone = refusal(call(api, "key-a", "mcp_secret_delete", {"ref": "shared"})[1])
    # naming the other workspace in the header changes nothing for a key held to its own
    named = refusal(call(api, "key-a", "mcp_secret_delete", {"ref": "shared"}, ws="ws-b")[1])
    assert stored("shared") == "b-token-original"
    r = rest(api, "key-a", "DELETE", "shared")
    assert r.status_code == 404
    assert over == gone == named and r.json()["error"]["message"] in over


def test_a_key_for_the_whole_organization_acts_in_the_workspace_it_names(api):
    answer(call(api, "key-org", "mcp_secret_set", {"ref": "org-wide", "token": CANARY, "url": GOOD}, ws="ws-b")[1])
    binding = run(gw._mcp_binding_get(ORG, gw._mcp_secret_key("org-wide")))
    assert binding is not None and binding["workspaces"] == {gw._mcp_ws(ORG, "ws-b")}


# ── a secret never comes back out ───────────────────────────────────────────────────────────────
def _sweep(api, monkeypatch, store) -> list[str]:
    """Every way a call can end, each answer as the client receives it."""
    out: list[str] = []

    def keep(key, name, args, ws=None):
        r, _ = call(api, key, name, args, ws)
        out.append(r.text)

    keep("key-a", "mcp_secret_set", {"ref": "c1", "token": CANARY, "url": GOOD})            # stored
    keep("key-a", "mcp_secret_set", {"ref": "c1", "token": CANARY})                         # replaced
    keep("key-b", "mcp_secret_set", {"ref": "c1", "token": CANARY, "url": GOOD})            # refused: another workspace
    keep("key-a", "mcp_secret_set", {"ref": "c2", "token": CANARY, "url": "ftp://" + CANARY})   # refused: address
    keep("key-a", "mcp_secret_set", {"ref": "c3", "token": CANARY, "extra": CANARY})        # bad arguments
    keep("key-a", "mcp_secret_set", {"ref": "c3", "token": [CANARY]})                       # bad arguments
    keep("key-a", "mcp_secret_set", {"token": CANARY})                                      # bad arguments
    keep("key-a", "mcp_secret_set", {"ref": "", "token": CANARY})                           # bad arguments
    keep("key-a", "mcp_secret_set", {"ref": "c3", "token": ""})                             # bad arguments
    keep("not-a-key", "mcp_secret_set", {"ref": "c4", "token": CANARY})                     # no key

    real_put = store.put

    async def vault_down(*a, **kw):
        raise RuntimeError(f"vault write failed for {CANARY}")
    monkeypatch.setattr(store, "put", vault_down)
    keep("key-a", "mcp_secret_set", {"ref": "c5", "token": CANARY})                         # the vault fails
    monkeypatch.setattr(store, "put", real_put)

    async def http_said_it(*a, **kw):
        raise HTTPException(500, f"upstream echoed {CANARY}")
    monkeypatch.setattr(gw, "_mcp_secret_store", http_said_it)
    keep("key-a", "mcp_secret_set", {"ref": "c6", "token": CANARY})                         # an HTTP error that quotes it

    async def uhp_said_it(*a, **kw):
        raise gw.uhp_error(422, "invalid_secret_use", f"refused {CANARY}", "token", {"echo": CANARY})
    monkeypatch.setattr(gw, "_mcp_secret_store", uhp_said_it)
    keep("key-a", "mcp_secret_set", {"ref": "c7", "token": CANARY})                         # a refusal that quotes it

    async def broken(*a, **kw):
        raise ValueError(CANARY)
    monkeypatch.setattr(gw, "_mcp_secret_store", broken)
    keep("key-a", "mcp_secret_set", {"ref": "c8", "token": CANARY})                         # an internal error
    monkeypatch.setattr(gw, "_mcp_secret_delete", broken)
    keep("key-a", "mcp_secret_delete", {"ref": "c1"})
    return out


def test_no_answer_ever_carries_the_token(api, monkeypatch, store, capsys, caplog):
    answers = _sweep(api, monkeypatch, store)
    assert len(answers) == 15
    for text in answers:
        assert CANARY not in text, text
    captured = capsys.readouterr()
    assert CANARY not in captured.out and CANARY not in captured.err
    assert CANARY not in caplog.text


def test_every_failure_in_the_sweep_is_a_tool_error_or_a_refused_request(api, monkeypatch, store):
    answers = [json.loads(t) for t in _sweep(api, monkeypatch, store)]
    assert answers[0]["result"]["isError"] is False and answers[1]["result"]["isError"] is False
    for a in answers[2:9] + answers[10:]:
        assert a["result"]["isError"] is True, a
    assert answers[9]["error"]["code"] in (-32001, -32600) or "error" in answers[9]


# ── the module on its own ───────────────────────────────────────────────────────────────────────
class _Seam:
    def __init__(self, fail: Exception | None = None):
        self.fail, self.calls = fail, []

    async def store(self, ref, token, url, env):
        self.calls.append(("store", ref, url, env))
        if self.fail:
            raise self.fail
        return {"ref": f"vault:mcp-{ref}", "tenant": "t-1", "other_workspaces_dropped": 0, "token": token}

    async def delete(self, ref):
        self.calls.append(("delete", ref))
        if self.fail:
            raise self.fail
        return {"ref": f"vault:mcp-{ref}", "deleted": True}


def test_only_the_named_fields_of_an_answer_come_back():
    res = run(msc.run(_Seam(), "mcp_secret_set", {"ref": "r", "token": CANARY}))
    assert json.loads(res["content"][0]["text"]) == {"ref": "vault:mcp-r", "other_workspaces_dropped": 0}


def test_a_refusal_says_its_own_words_with_the_token_taken_out():
    res = run(msc.run(_Seam(msc.Refused("not_found", f"No secret {CANARY} here.")), "mcp_secret_set",
                      {"ref": "r", "token": CANARY}))
    assert res["isError"] is True and CANARY not in res["content"][0]["text"]
    assert "No secret" in res["content"][0]["text"]


def test_a_seams_own_failure_is_one_neutral_line():
    res = run(msc.run(_Seam(RuntimeError(CANARY)), "mcp_secret_delete", {"ref": "r"}))
    assert res == {"content": [{"type": "text", "text": "The secret store could not complete the call."}], "isError": True}


@pytest.mark.parametrize("args", [None, "{}", [], {"ref": "r"}, {"ref": 3, "token": "x"}, {"ref": "r", "token": 3},
                                  {"ref": " ", "token": "x"}, {"ref": "r", "token": "x", "url": 3},
                                  {"ref": "r", "token": "x", "env": "yes"}])
def test_arguments_that_do_not_make_a_call_never_reach_the_seam(args):
    seam = _Seam()
    res = run(msc.run(seam, "mcp_secret_set", args))
    assert res["isError"] is True and seam.calls == []


def test_an_unknown_tool_is_refused():
    assert run(msc.run(_Seam(), "mcp_secret_get", {"ref": "r"}))["isError"] is True


def test_the_module_imports_nothing_of_the_gateway():
    src = pathlib.Path(msc.__file__).read_text()
    assert "import app" not in src and "from app" not in src


@pytest.mark.parametrize("token", ["e", "ref", "harness", "0"])
def test_a_token_that_is_part_of_the_answer_does_not_break_the_reference(api, store, token):
    r, result = call(api, "key-a", "mcp_secret_set", {"ref": "short", "token": token})
    assert r.status_code == 200 and not result["isError"]
    assert json.loads(result["content"][0]["text"]) == {"ref": "vault:harness-mcp-short", "other_workspaces_dropped": 0}


def test_a_store_failure_is_logged_by_type_and_never_by_its_words(caplog):
    class Broken:
        async def store(self, ref, token, url, env):
            raise RuntimeError(f"vault said {token}")
    result = run(msc.run(Broken(), "mcp_secret_set", {"ref": "s", "token": CANARY}))
    assert result["isError"] and result["content"][0]["text"] == msc.NEUTRAL
    assert "mcp_secret_set" in caplog.text and "RuntimeError" in caplog.text and CANARY not in caplog.text
