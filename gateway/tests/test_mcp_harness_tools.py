"""Harness reads and writes through the public MCP endpoint (#916).

Every call goes through POST /v1/mcp and the registry the gateway serves, never a stand-in, so a tool that is not
registered fails here. Keys are fake, records live in the test's local store and no model or provider is called."""
from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402  (environment: conftest.py)
import backing  # noqa: E402

MODERN, LEGACY = "2026-07-28", "2025-06-18"
TOOLS = {"harness_list", "harness_get", "harness_list_models"}
BY_ID = ("harness_get", "harness_list_models")
LEAK = "LEAK-do-not-show"
# What a harness reads as over MCP. A field added to the REST answer stays out until it is added here on purpose.
FIELDS = {"id", "name", "kit", "base", "baseLabel", "defaultModel", "maxStep", "timeoutSeconds", "reasoningEffort",
          "voice", "askUser", "brainModel", "calibrates", "environment", "workspace", "createdAt", "memories",
          "disabledTools", "hasSystemPrompt", "additionalHeaders", "envNames", "mcpServers", "skills", "plugins"}
SAME_AS_REST = FIELDS - {"hasSystemPrompt", "additionalHeaders", "envNames", "mcpServers", "skills", "plugins"}


def _hid() -> str:
    return f"chrn_{uuid.uuid4().hex}"


class World:
    """One organization with harnesses in two workspaces, and the keys that reach them."""

    def __init__(self):
        self.org, self.other = f"org-{uuid.uuid4().hex[:12]}", f"org-{uuid.uuid4().hex[:12]}"
        self.a, self.b, self.default, self.unstamped, self.deleted, self.foreign = (_hid() for _ in range(6))

        def key(org, ws="", default=False):
            return {"org": org, "member": "svc", "workspace": ws, "workspace_default": default, "via": "api_key",
                    "key_id": "hash"}
        self.keys = {"a": key(self.org, "space.a"), "b": key(self.org, "space.b"), "org": key(self.org),
                     "default": key(self.org, "default", True), "foreign": key(self.other)}

    def put(self, hid, **props):
        base = {"org": self.org, "workspace": "space.a", "name": "Reader", "base": "codex", "base_label": "Codex",
                "created_at": "1000", "deleted": "0"}
        asyncio.run(gw._vg_upsert("Harness", hid, {**base, **props}))


@pytest.fixture
def world(monkeypatch):
    w = World()
    w.put(w.a, name="A", created_at="1000")
    w.put(w.b, name="B", workspace="space.b", created_at="2000")
    w.put(w.default, name="Default", workspace="default", created_at="3000")
    w.put(w.unstamped, name="Old", workspace="", created_at="4000")
    w.put(w.deleted, name="Gone", deleted="1", created_at="5000")
    w.put(w.foreign, name="Theirs", org=w.other, created_at="6000")

    async def resolve(token):
        return dict(w.keys[token]) if token in w.keys else None
    monkeypatch.setattr(gw, "_key_principal", resolve)
    return w


@pytest.fixture
def client(world):
    return TestClient(gw.app)


def rpc(method, params=None, *, key="a", version=MODERN):
    params = dict(params or {})
    headers = {"Authorization": f"Bearer {key}", "MCP-Protocol-Version": version}
    if version == MODERN:
        params["_meta"] = {"io.modelcontextprotocol/protocolVersion": MODERN,
                           "io.modelcontextprotocol/clientCapabilities": {}}
        headers["Mcp-Method"] = method
        if method == "tools/call":
            headers["Mcp-Name"] = params["name"]
    return {"json": {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, "headers": headers}


def call(client, tool, arguments=None, **kw):
    r = client.post("/v1/mcp", **rpc("tools/call", {"name": tool, "arguments": arguments or {}}, **kw))
    assert r.status_code == 200, r.text
    return r


def ok(client, tool, arguments=None, **kw):
    """A successful call's structured content, having checked that its text says exactly the same."""
    body = call(client, tool, arguments, **kw).json()
    assert "error" not in body, body
    result = body["result"]
    assert result["isError"] is False, result
    assert [c["type"] for c in result["content"]] == ["text"]
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"]


def refused(client, tool, arguments=None, **kw):
    """The error a tool reports about itself: a result with isError, not a protocol error."""
    result = call(client, tool, arguments, **kw).json()["result"]
    assert result["isError"] is True, result
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"]["error"]


def rest(client, path, key="a"):
    return client.get(path, headers={"Authorization": f"Bearer {key}"})


def names(client, key):
    return [h["name"] for h in ok(client, "harness_list", key=key)["harnesses"]]


# ── discovery ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("version", [MODERN, LEGACY])
def test_the_gateway_offers_the_three_tools(client, version):
    tools = {t["name"]: t for t in client.post("/v1/mcp", **rpc("tools/list", version=version)).json()["result"]["tools"]}
    assert TOOLS <= set(tools)
    for name in TOOLS:
        t = tools[name]
        assert t["description"].strip() and t["annotations"]["readOnlyHint"] is True
        assert t["inputSchema"]["type"] == "object" and t["inputSchema"]["additionalProperties"] is False
    assert not tools["harness_list"]["inputSchema"].get("properties")
    for name in BY_ID:
        schema = tools[name]["inputSchema"]
        assert schema["required"] == ["harness_id"] and set(schema["properties"]) == {"harness_id"}
        assert schema["properties"]["harness_id"]["type"] == "string"


def test_both_openings_advertise_tools(client):
    found = client.post("/v1/mcp", **rpc("server/discover")).json()["result"]
    assert found["capabilities"]["tools"] == {}
    opened = client.post("/v1/mcp", **rpc("initialize", {"protocolVersion": LEGACY, "capabilities": {}, "clientInfo": {
        "name": "t", "version": "1"}}, version=LEGACY)).json()["result"]
    assert opened["capabilities"]["tools"] == {}


# ── what a read answers, beside REST ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("version", [MODERN, LEGACY])
@pytest.mark.parametrize("key", ["a", "b", "org", "default"])
def test_the_list_has_the_harnesses_rest_lists_in_its_order(client, key, version):
    mine = ok(client, "harness_list", key=key, version=version)
    theirs = rest(client, "/v1/harnesses", key).json()
    assert [h["id"] for h in mine["harnesses"]] == [h["id"] for h in theirs["harnesses"]]
    for h, r in zip(mine["harnesses"], theirs["harnesses"]):
        assert set(h) == FIELDS
        assert {k: h[k] for k in SAME_AS_REST} == {k: r[k] for k in SAME_AS_REST}


@pytest.mark.parametrize("version", [MODERN, LEGACY])
def test_one_harness_reads_as_rest_reads_it(client, world, version):
    world.put(world.a, max_step="7", timeout_seconds="90", default_model="gpt-5.4", disabled_tools=json.dumps(["shell"]),
              system_prompt="Be brief.", additional_headers=json.dumps(["X-User"]))
    h = ok(client, "harness_get", {"harness_id": world.a}, version=version)
    r = rest(client, f"/v1/harnesses/{world.a}").json()
    assert set(h) == FIELDS and {k: h[k] for k in SAME_AS_REST} == {k: r[k] for k in SAME_AS_REST}
    assert h["maxStep"] == 7 and h["timeoutSeconds"] == 90 and h["disabledTools"] == ["shell"]
    assert h["hasSystemPrompt"] is True and h["additionalHeaders"] == ["X-User"]


def test_a_harness_says_which_memory_it_has_and_not_why(client, world):
    world.put(world.a, memory_info=json.dumps({"id": "mem_1", "name": "Notes", "engine": "mem0", "scope": "shared"}),
              memory_reason=LEAK)
    listed = ok(client, "harness_list")["harnesses"][0]
    assert listed["memory"] == {"id": "mem_1", "name": "Notes", "engine": "mem0", "scope": "shared", "provisioned": False}
    # reading one looks the memory up as REST does: this one was never stored, so it is gone
    assert ok(client, "harness_get", {"harness_id": world.a})["memory"] is None
    assert rest(client, f"/v1/harnesses/{world.a}").json()["memory"] is None


def test_a_voice_harness_says_what_it_does_when_its_context_is_full(client, world):
    world.put(world.a, base="realtime", when_context_is_full="drop_oldest", context_window_tokens="9000")
    h, r = ok(client, "harness_get", {"harness_id": world.a}), rest(client, f"/v1/harnesses/{world.a}").json()
    more = {"whenContextIsFull", "contextWindowTokens", "contextReservePercent", "contextTargetPercent"}
    assert more <= set(r) and set(h) == FIELDS | more
    assert {k: h[k] for k in more} == {k: r[k] for k in more} and h["contextWindowTokens"] == 9000


@pytest.mark.parametrize("servable", [None, set(), {"gpt-5.4"}], ids=["unrestricted", "none", "one"])
def test_the_models_are_the_ones_rest_lists_with_what_can_run(client, world, monkeypatch, servable):
    async def can_run(org, backend):
        assert (org, backend) == (world.org, "codex")
        return servable
    monkeypatch.setattr(gw, "_servable_models", can_run)
    m = ok(client, "harness_list_models", {"harness_id": world.a})
    assert m == rest(client, f"/v1/harnesses/{world.a}/models").json()
    assert m["harness_id"] == world.a and m["backend"] == "codex" and m["models"]
    assert m["default"] == m["fallback"] == next(x["id"] for x in m["models"] if x["default"])
    for x in m["models"]:
        assert x["available"] is (servable is None or x["id"] in servable), x


def test_a_saved_model_off_the_catalog_is_still_its_default_and_fallback(client, world, monkeypatch):
    async def can_run(org, backend):
        return set()
    monkeypatch.setattr(gw, "_servable_models", can_run)
    world.put(world.a, default_model="a-model-of-ours")
    m = ok(client, "harness_list_models", {"harness_id": world.a})
    assert m["default"] == m["fallback"] == "a-model-of-ours"
    assert m["models"][0]["id"] == "a-model-of-ours" and m["models"][0]["available"] is False


def test_a_base_no_longer_offered_runs_no_model(client, world):
    world.put(world.a, base="gonebase")
    m = ok(client, "harness_list_models", {"harness_id": world.a})
    assert m == {"harness_id": world.a, "backend": "gonebase", "default": "", "fallback": "", "models": []}


# ── who may read what ──────────────────────────────────────────────────────────────────────────

def test_each_key_lists_its_own_reach(client):
    assert names(client, "a") == ["A"] and names(client, "b") == ["B"]
    assert names(client, "default") == ["Old", "Default"]              # an unstamped harness is the Default Workspace's
    assert names(client, "org") == ["Old", "Default", "B", "A"]
    assert names(client, "foreign") == ["Theirs"]


@pytest.mark.parametrize("tool", BY_ID)
def test_a_harness_out_of_reach_is_the_404_rest_gives(client, world, tool):
    path = "/v1/harnesses/{}" + ("/models" if tool == "harness_list_models" else "")
    for key, hid in (("a", world.b), ("a", world.default), ("a", world.unstamped), ("a", world.deleted), ("a", world.foreign),
                     ("a", _hid()), ("org", world.deleted), ("org", world.foreign), ("foreign", world.a)):
        r = rest(client, path.format(hid), key)
        said = refused(client, tool, {"harness_id": hid}, key=key)
        assert r.status_code == 404 and said["code"] == "harness_not_found"
        assert said == {k: r.json()["error"][k] for k in ("type", "code", "message", "param")}


@pytest.mark.parametrize("tool", BY_ID)
@pytest.mark.parametrize("key", ["org", "default"])
def test_a_key_with_organization_reach_reads_any_harness_of_it_by_id(client, world, tool, key):
    for hid in (world.a, world.b, world.default, world.unstamped):
        got = ok(client, tool, {"harness_id": hid}, key=key)
        assert hid in (got.get("id"), got.get("harness_id"))


def test_a_console_caller_is_read_from_its_own_headers(client, world, monkeypatch):
    monkeypatch.setattr(gw, "INTERNAL_KEY", "console-key")
    r = rpc("tools/call", {"name": "harness_list", "arguments": {}})
    r["headers"].pop("Authorization")
    r["headers"].update({"X-Harness-Internal": "console-key", "X-Harness-Org": world.org, "X-Harness-Workspace": "space.b"})
    got = client.post("/v1/mcp", **r).json()["result"]["structuredContent"]["harnesses"]
    assert [h["name"] for h in got] == ["B"]


@pytest.mark.parametrize("tool, args", [("harness_list", {}), ("harness_get", {"harness_id": "a"}),
                                        ("harness_list_models", {"harness_id": "a"})])
def test_the_caller_is_resolved_once(client, world, monkeypatch, tool, args):
    seen, real = [], gw._principal

    async def counted(request):
        seen.append(request.url.path)
        return await real(request)
    monkeypatch.setattr(gw, "_principal", counted)
    ok(client, tool, {k: world.a for k in args})
    assert seen == ["/v1/mcp"]


@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_no_key_and_a_credential_made_for_one_harness_read_nothing(client, world, tool):
    args = {"harness_id": world.a} if tool in BY_ID else {}
    assert client.post("/v1/mcp", **rpc("tools/call", {"name": tool, "arguments": args}, key="nobody")).status_code == 401
    calibration = gw._mint_calibration_token("hsess_x", world.org, world.a, 600)
    assert client.post("/v1/mcp", **rpc("tools/call", {"name": tool, "arguments": args}, key=calibration)).status_code == 403


async def test_callers_at_the_same_moment_each_get_their_own(world, monkeypatch):
    """Every read waits until all of them are inside, so a caller kept anywhere but on its own request would show."""
    keys = ["a", "b", "default", "foreign"] * 3
    inside, everyone, real = [0], asyncio.Event(), gw._vg_list_by_org

    async def together(label, org):
        if label == "Harness":
            inside[0] += 1
            if inside[0] == len(keys):
                everyone.set()
            await asyncio.wait_for(everyone.wait(), 10)
        return await real(label, org)
    monkeypatch.setattr(gw, "_vg_list_by_org", together)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gw.app), base_url="http://test") as c:
        answers = await asyncio.gather(*(c.post("/v1/mcp", **rpc("tools/call", {"name": "harness_list", "arguments": {}}, key=k))
                                         for k in keys))
    want = {"a": ["A"], "b": ["B"], "default": ["Old", "Default"], "foreign": ["Theirs"]}
    for k, r in zip(keys, answers):
        assert [h["name"] for h in r.json()["result"]["structuredContent"]["harnesses"]] == want[k]


# ── arguments and failures ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tool, args", [
    *[(t, a) for t in BY_ID for a in ({}, {"harness_id": ""}, {"harness_id": None}, {"harness_id": 7}, {"harness_id": ["x"]},
                                      {"harness_id": LEAK}, {"harness_id": "../sessions"}, {"harness_id": "chrn_\ud800"},
                                      {"harness_id": "chrn_" + "0" * 32 + "\n"},
                                      {"harness_id": "chrn_" + "0" * 32, "workspace": LEAK})],
    ("harness_list", {"workspace": LEAK}), ("harness_list", {"org": LEAK})])
def test_arguments_the_schema_does_not_take_are_refused_before_any_read(client, monkeypatch, tool, args):
    async def no_read(*a, **k):
        raise AssertionError("a refused call read the store")
    monkeypatch.setattr(gw, "_vertex_get", no_read)
    monkeypatch.setattr(gw, "_vg_list_by_org", no_read)
    # sent as escaped JSON: a lone surrogate is legal there and is not UTF-8
    r = rpc("tools/call", {"name": tool, "arguments": args})
    r = client.post("/v1/mcp", content=json.dumps(r["json"]), headers=r["headers"])
    assert r.json()["result"]["isError"] is True and "Invalid tool arguments" in r.text and LEAK not in r.text


@pytest.mark.parametrize("raised", [RuntimeError(LEAK), gw.HTTPException(502, LEAK)], ids=["bug", "unnamed"])
def test_a_failure_with_no_public_words_says_nothing_of_itself(client, world, monkeypatch, caplog, raised):
    async def fails(*a, **k):
        raise raised
    monkeypatch.setattr(gw, "_vertex_get", fails)
    r = call(client, "harness_get", {"harness_id": world.a})
    assert r.json()["error"] == {"code": -32603, "message": "Internal error"}
    assert LEAK not in r.text and LEAK not in caplog.text


def test_a_stored_credential_that_cannot_be_opened_is_named_as_that(client, world, monkeypatch):
    async def sealed(*a, **k):
        raise backing.SecretsNotConfigured(LEAK)
    monkeypatch.setattr(gw, "_servable_models", sealed)
    said = refused(client, "harness_list_models", {"harness_id": world.a})
    assert said["code"] == "secrets_not_configured" and LEAK not in json.dumps(said)


# ── credentials stay in ────────────────────────────────────────────────────────────────────────

def _full_of_credentials(world):
    server = {"url": f"https://mcp.example/x?key={LEAK}", "auth": LEAK, "headers": {"X-Api": LEAK}}
    world.put(world.a, system_prompt=f"The password is {LEAK}", memory_reason=LEAK, source=LEAK, member=LEAK,
              env=json.dumps({"API_TOKEN": LEAK, "REGION": "us-east-1", "HELD": "vault:org-ref"}),
              additional_headers=json.dumps(["X-User", f"Authorization: Bearer {LEAK}"]),
              mcp_servers=json.dumps([
                  {"name": "crm", **server},
                  # its host is filled in per task, so the store keeps its values as they are written
                  {"name": "per task", **server, "url": "https://$headers.X-Host/x", "enabled": False},
                  {"name": "signed in", **server, "url": f"https://user:{LEAK}@mcp.example/x", "transport": LEAK},
                  {"name": "local", "transport": "stdio", "command": f"/bin/{LEAK}", "args": [LEAK], "env": {"K": LEAK}}]),
              skills=json.dumps([{"name": "notes", "files": [{"path": "SKILL.md", "content": LEAK}]},
                                 {"id": "docs", "enabled": "false", "blob": LEAK, "source": {"url": f"https://x/{LEAK}"}}]),
              plugins=json.dumps([{"name": "pack", "enabled": True, "blob": LEAK, "manifest": {"note": LEAK},
                                   "mcpServers": [server], "skipped": [{"path": LEAK}]}]))


@pytest.mark.parametrize("tool", sorted(TOOLS))
@pytest.mark.parametrize("version", [MODERN, LEGACY])
def test_no_credential_reaches_a_result_or_the_log(client, world, tool, version, caplog, capsys):
    _full_of_credentials(world)
    r = call(client, tool, {"harness_id": world.a} if tool in BY_ID else {}, version=version)
    assert r.json()["result"]["isError"] is False
    out = capsys.readouterr()
    for text in (r.text, caplog.text, out.out, out.err):
        assert LEAK not in text and "vault:" not in text
    assert "us-east-1" not in r.text                     # an environment value is never told apart from a secret one


def test_what_is_left_says_what_the_harness_has(client, world):
    _full_of_credentials(world)
    h = ok(client, "harness_get", {"harness_id": world.a})
    assert h == next(x for x in ok(client, "harness_list")["harnesses"] if x["id"] == world.a)
    assert set(h) == FIELDS | {"memory"} and h["memory"] is None
    assert h["envNames"] == ["API_TOKEN", "HELD", "REGION"] and h["additionalHeaders"] == ["X-User"]
    assert h["mcpServers"] == [{"name": "crm", "transport": "http", "enabled": True},
                               {"name": "per task", "transport": "http", "enabled": False},
                               {"name": "signed in", "transport": "other", "enabled": True},
                               {"name": "local", "transport": "stdio", "enabled": True}]
    assert h["skills"] == [{"name": "notes", "enabled": True}, {"name": "docs", "enabled": False}]
    assert h["plugins"] == [{"name": "pack", "enabled": True}]


def test_a_field_added_to_rest_is_not_passed_on(client, world, monkeypatch):
    real_h, real_m = gw._harness_out, gw._harness_models_view

    async def models(*a, **k):
        view = await real_m(*a, **k)
        return {**view, "apiKey": LEAK, "models": [{**m, "apiKey": LEAK} for m in view["models"]]}
    monkeypatch.setattr(gw, "_harness_out", lambda *a, **k: {**real_h(*a, **k), "apiKey": LEAK})
    monkeypatch.setattr(gw, "_harness_models_view", models)
    for tool in sorted(TOOLS):
        ok(client, tool, args := {"harness_id": world.a} if tool in BY_ID else {})
        assert LEAK not in call(client, tool, args).text


@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_nested_fields_added_to_rest_are_not_passed_on(client, world, monkeypatch, tool):
    real_h, real_m = gw._harness_out, gw._harness_models_view

    def harness(*args, **kwargs):
        h = real_h(*args, **kwargs)
        h["memories"] = {"count": 2, "future_field": LEAK}
        return h

    async def models(*args, **kwargs):
        view = await real_m(*args, **kwargs)
        view["models"][0].update(
            voices=[{"id": "v", "label": "Voice", "default": True, "future_field": LEAK}],
            brains=[{"id": "b", "label": "Brain", "provider": "local", "future_field": LEAK}],
            runs_on={"provider": "local", "future_field": LEAK},
        )
        return view

    monkeypatch.setattr(gw, "_harness_out", harness)
    monkeypatch.setattr(gw, "_harness_models_view", models)
    body = ok(client, tool, {"harness_id": world.a} if tool in BY_ID else {})
    assert LEAK not in json.dumps(body)
    if tool == "harness_list_models":
        model = body["models"][0]
        assert model["voices"] == [{"id": "v", "label": "Voice", "default": True}]
        assert model["brains"] == [{"id": "b", "label": "Brain", "provider": "local"}]
        assert model["runs_on"] == {"provider": "local"}
    else:
        h = body["harnesses"][0] if tool == "harness_list" else body
        assert h["memories"] == {"count": 2}


def test_records_of_an_odd_shape_still_read(client, world):
    world.put(world.a, skills=json.dumps({"not": "a list"}), mcp_servers="{", env="[]", plugins="7",
              additional_headers=json.dumps([1, None]), disabled_tools=json.dumps(["x", 2]))
    h = ok(client, "harness_get", {"harness_id": world.a})
    assert (h["skills"], h["mcpServers"], h["envNames"], h["plugins"], h["additionalHeaders"]) == ([], [], [], [], [])


# ── REST stays as it was ───────────────────────────────────────────────────────────────────────

def test_rest_still_answers_the_whole_harness_with_its_version(client, world):
    _full_of_credentials(world)
    one = rest(client, f"/v1/harnesses/{world.a}")
    assert one.status_code == 200 and one.headers["etag"] == f'"{gw._harness_version(asyncio.run(gw._vertex_get(world.a)))}"'
    body = one.json()
    assert body["env"] == {"API_TOKEN": LEAK, "REGION": "us-east-1", "HELD": "vault:org-ref"}
    assert body["systemPrompt"].endswith(LEAK) and body["skills"][0]["files"][0]["content"] == LEAK
    assert body["mcpServers"][0]["auth"].startswith("vault:")      # an earlier record is moved to the store on this read
    listed = next(h for h in rest(client, "/v1/harnesses").json()["harnesses"] if h["id"] == world.a)
    assert listed["env"] == body["env"] and "etag" not in rest(client, "/v1/harnesses").headers


def test_an_earlier_record_is_moved_to_the_secret_store_on_an_mcp_read_too(client, world):
    _full_of_credentials(world)
    ok(client, "harness_get", {"harness_id": world.a})
    stored = json.loads(asyncio.run(gw._vertex_get(world.a))["mcp_servers"])
    assert stored[0]["auth"].startswith("vault:") and stored[0]["headers"]["X-Api"].startswith("vault:")


# ── writes through the same public routes ─────────────────────────────────────────────────────

_CREATE = {"name": "Writer", "base": "codex", "memory": "none"}
_WRITES = ("harness_create", "harness_update", "harness_delete")


@pytest.mark.parametrize("version", [MODERN, LEGACY])
def test_write_schemas_and_annotations(client, version):
    tools = {t["name"]: t for t in client.post("/v1/mcp", **rpc("tools/list", version=version)).json()["result"]["tools"]}
    fields = gw.HarnessBody.model_json_schema(by_alias=False)["properties"]
    for name in _WRITES:
        schema, hints = tools[name]["inputSchema"], tools[name]["annotations"]
        assert hints["readOnlyHint"] is False
        assert hints["destructiveHint"] is (name != "harness_create")
        assert hints["idempotentHint"] is (name != "harness_create")
        assert schema["additionalProperties"] is False
        expected = {} if name == "harness_delete" else dict(fields)
        required = set() if name == "harness_delete" else {"name", "base"}
        if name != "harness_create":
            expected.update(tools["harness_get"]["inputSchema"]["properties"])
            required.add("harness_id")
        assert schema["properties"] == expected
        assert set(schema["required"]) == required


@pytest.mark.parametrize("version", [MODERN, LEGACY])
def test_write_lifecycle_and_rest_visibility(client, world, version):
    made = ok(client, "harness_create", {**_CREATE, "ask_user": False, "system_prompt": "Keep it short."}, version=version)
    hid = made["id"]
    assert made["workspace"] == "space.a" and made["hasSystemPrompt"] and not made["askUser"]
    assert hid in [h["id"] for h in ok(client, "harness_list", version=version)["harnesses"]]
    assert rest(client, f"/v1/harnesses/{hid}", key="b").status_code == 404
    assert rest(client, f"/v1/harnesses/{hid}").json()["systemPrompt"] == "Keep it short."

    # The replacement clears the prompt it names as empty but keeps ask_user when omitted, even when it was explicitly false.
    updated = ok(client, "harness_update", {"harness_id": hid, "name": "Edited", "base": "codex",
                                             "system_prompt": "", "max_step": 8}, version=version)
    assert updated["id"] == hid and updated["name"] == "Edited" and updated["maxStep"] == 8
    assert not updated["hasSystemPrompt"] and not updated["askUser"]
    assert rest(client, f"/v1/harnesses/{hid}").json()["name"] == "Edited"
    assert ok(client, "harness_get", {"harness_id": hid}, version=version) == updated

    for _ in range(2):
        assert ok(client, "harness_delete", {"harness_id": hid}, version=version) == {"id": hid, "deleted": True}
    assert rest(client, f"/v1/harnesses/{hid}").status_code == 404
    assert refused(client, "harness_update", {**_CREATE, "harness_id": hid})["code"] == "harness_not_found"


@pytest.mark.parametrize("tool", ["harness_update", "harness_delete"])
def test_write_outside_the_callers_reach_changes_nothing(client, world, tool):
    for hid in (world.b, world.foreign, _hid()):
        args = {"harness_id": hid}
        if tool == "harness_update":
            args.update(_CREATE)
        assert refused(client, tool, args) == refused(client, "harness_get", {"harness_id": hid})
    assert rest(client, f"/v1/harnesses/{world.b}", "b").json()["name"] == "B"
    assert rest(client, f"/v1/harnesses/{world.foreign}", "foreign").json()["name"] == "Theirs"


@pytest.mark.parametrize("tool", _WRITES)
def test_writes_resolve_one_caller_and_reject_calibration(client, world, monkeypatch, tool):
    args = {} if tool == "harness_delete" else dict(_CREATE)
    if tool != "harness_create":
        args["harness_id"] = world.a
    calibration = gw._mint_calibration_token("hsess_x", world.org, world.a, 600)
    for key, status in (("nobody", 401), (calibration, 403)):
        assert client.post("/v1/mcp", **rpc("tools/call", {"name": tool, "arguments": args}, key=key)).status_code == status
    seen, real = [], gw._principal

    async def counted(request):
        seen.append(request.url.path)
        return await real(request)
    monkeypatch.setattr(gw, "_principal", counted)
    ok(client, tool, args)
    assert seen == ["/v1/mcp"]


@pytest.mark.parametrize("tool, args", [
    ("harness_create", {"name": "missing base"}),
    ("harness_create", {**_CREATE, "workspace": "space.b"}),
    ("harness_create", {**_CREATE, "env": LEAK}),
    ("harness_update", _CREATE),
    ("harness_update", {**_CREATE, "harness_id": _hid() + "\n"}),
    ("harness_delete", {"harness_id": _hid(), "org": LEAK}),
])
def test_invalid_writes_are_rejected_before_storage(client, monkeypatch, tool, args):
    async def no_write(*a, **kw):
        pytest.fail("invalid arguments reached storage")
    monkeypatch.setattr(gw, "_vg_upsert", no_write)
    r = call(client, tool, args)
    assert r.json()["result"]["isError"] and LEAK not in r.text


@pytest.mark.parametrize("tool", ["harness_create", "harness_update"])
def test_write_results_and_refusals_do_not_echo_secrets(client, world, caplog, capsys, tool):
    body = {**_CREATE, "system_prompt": LEAK, "env": {"API_TOKEN": LEAK},
            "mcp_servers": [{"name": "crm", "url": "https://crm.example/mcp", "auth": LEAK}],
            "skills": [{"name": "notes", "content": LEAK}]}
    if tool == "harness_update":
        body["harness_id"] = world.a
    result = ok(client, tool, body)
    assert result["envNames"] == ["API_TOKEN"] and result["hasSystemPrompt"]
    assert result["mcpServers"] == [{"name": "crm", "enabled": True, "transport": "http"}]
    assert result["skills"] == [{"name": "notes", "enabled": True}]
    assert LEAK not in json.dumps(result)
    assert rest(client, f"/v1/harnesses/{result['id']}").json()["env"]["API_TOKEN"] == LEAK
    error = refused(client, tool, {**body, "env": {f"invalid key {LEAK}": "x"}})
    assert error["code"] == "invalid_env_name" and LEAK not in json.dumps(error)
    out, err = capsys.readouterr()
    assert LEAK not in out + err + caplog.text


def test_create_retries_share_rest_idempotency_and_workspace(client):
    key = uuid.uuid4().hex
    headers = {"Authorization": "Bearer a", "Idempotency-Key": key}
    made = client.post("/v1/harnesses", headers=headers, json=_CREATE).json()

    def create(body, key):
        req = rpc("tools/call", {"name": "harness_create", "arguments": body})
        req["headers"].update({"Idempotency-Key": key, "X-Harness-Workspace": "space.b"})
        return client.post("/v1/mcp", **req).json()["result"]["structuredContent"]

    assert create(_CREATE, key)["id"] == made["id"]
    assert create({**_CREATE, "name": "Different"}, key)["error"]["code"] == "idempotency_key_reused"
    second = create(_CREATE, uuid.uuid4().hex)
    assert second["workspace"] == "space.a" and second["id"] != made["id"]
    assert names(client, "a").count("Writer") == 2 and "Writer" not in names(client, "b")


def test_update_respects_if_match_and_immutable_base(client, world):
    path = f"/v1/harnesses/{world.a}"
    tag = rest(client, path).headers["etag"]
    body = {**_CREATE, "harness_id": world.a}

    def update(name):
        req = rpc("tools/call", {"name": "harness_update", "arguments": {**body, "name": name}})
        req["headers"]["If-Match"] = tag
        return client.post("/v1/mcp", **req).json()["result"]["structuredContent"]

    assert update("First")["name"] == "First"
    assert update("Stale")["error"]["code"] == "precondition_failed"
    assert refused(client, "harness_update", {**body, "base": "hermes"})["code"] == "harness_mismatch"
    assert rest(client, path).json()["name"] == "First"


_SET = {"system_prompt": "Keep it short.", "env": {"REGION": "west"},
        "mcp_servers": [{"name": "crm", "url": "https://crm.example/mcp"}],
        "skills": [{"name": "notes", "content": "Take notes."}], "disabled_tools": ["bash"],
        "additional_headers": ["X-Team"]}


@pytest.mark.parametrize("field", _SET)
def test_an_update_that_leaves_out_a_setting_is_refused_and_changes_nothing(client, field):
    hid = ok(client, "harness_create", {**_CREATE, **_SET})["id"]
    before = rest(client, f"/v1/harnesses/{hid}").json()
    body = {**_CREATE, **_SET, "harness_id": hid, "name": "Edited"}
    said = refused(client, "harness_update", {k: v for k, v in body.items() if k != field})
    assert (said["code"], said["param"]) == ("settings_missing", field)
    assert f"leaves out: {field}. " in said["message"]
    assert rest(client, f"/v1/harnesses/{hid}").json() == before
    assert ok(client, "harness_update", body)["name"] == "Edited"


@pytest.mark.parametrize("empty", ["", None])
def test_an_empty_value_clears_a_setting_and_all_missing_ones_are_named(client, empty):
    hid = ok(client, "harness_create", {**_CREATE, **_SET})["id"]
    said = refused(client, "harness_update", {**_CREATE, "harness_id": hid})
    assert f"leaves out: {', '.join(f for f in ('system_prompt', 'env', 'mcp_servers', 'skills', 'disabled_tools', 'additional_headers'))}. " in said["message"]
    cleared = {f: (type(v)() if empty == "" else None) for f, v in _SET.items()}
    after = ok(client, "harness_update", {**_CREATE, **cleared, "harness_id": hid})
    assert not after["hasSystemPrompt"] and not after["envNames"] and not after["mcpServers"] and not after["skills"]
    assert not after["additionalHeaders"] and not after.get("disabledTools")


def test_an_update_over_rest_still_clears_what_it_leaves_out(client):
    hid = ok(client, "harness_create", {**_CREATE, **_SET})["id"]
    put = client.put(f"/v1/harnesses/{hid}", headers={"Authorization": "Bearer a"}, json=_CREATE)
    assert put.status_code == 200 and not put.json()["systemPrompt"]


def test_a_plain_skill_refusal_returns_no_input(client):
    # The REST error embeds the supplied skill name when there is no skill payload.
    r = call(client, "harness_create", {**_CREATE, "skills": [{"name": LEAK}]})
    assert r.json()["result"]["isError"] and LEAK not in r.text
    assert "Writer" not in names(client, "a")


def test_delete_only_returns_the_retention_notice(client, world, monkeypatch):
    async def keep(*args):
        return {"memory_kept": "kept for 30 days", "future_field": LEAK}
    monkeypatch.setattr(gw, "_harness_memory_kept", keep)
    result = ok(client, "harness_delete", {"harness_id": world.a})
    assert result == {"id": world.a, "deleted": True, "memory_kept": "kept for 30 days"}
