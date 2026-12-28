"""What an agent on Dassi was given and Dassi cannot use. Its standalone build takes no MCP server, so its memory, its
connected apps and its tool servers never reach its turn: the turn is sent none of them, its instructions name none of
their tools, and the person reads once a conversation which ones were left out, in their own words."""
import asyncio
import json
import pathlib
import sys
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

ORIGIN, REAL_PLUGINS = "https://gw.example", gw._harness_plugins


def _hosted(name, path):
    return {"id": f"mcp.{path}", "name": name, "url": f"{ORIGIN}/v1/mcp/{path}", "auth": f"vault:{gw._HOSTED_SECRET_PREFIX}{path}"}


OWN = {"id": "wiki", "name": "Team wiki", "url": "https://wiki.example/mcp"}
PLUGS, MEDIA, MEMORY, DATABASE = (_hosted("plugs", "plugs"), _hosted("media", "media"), _hosted("memories", "memories"),
                                  _hosted("Orders", "database"))
EVERY = [OWN, PLUGS, MEDIA, MEMORY, DATABASE]


def _turn(monkeypatch, entries=(), *, backend="dassi", types=(), resume=None, fails_first=False):
    model = "gpt-6-luna" if backend == "dassi" else "claude-opus-5.5"
    """One turn; the servers are what _harness_plugins really builds from the entries. (runner bodies, record, reply, trace)"""
    bodies, said, traced, asked = [], [], [], []

    async def runner(path, _sid, method="POST", body=None, **kw):
        if path == "/turn":
            bodies.append(body if body is not None else kw.get("json"))
            return {"turn_id": f"rt{len(bodies)}"}
        if method == "GET" and path.startswith("/turn/"):
            if fails_first and len(bodies) == 1:
                return {"done": True, "status": "failed", "error": "it broke", "events": [], "n_total": 0}
            evs = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "Hi."}]}},      # as the driver sends them
                   {"type": "result", "subtype": "success", "is_error": False, "result": "Hi.", "usage": {}}]
            since = int((kw.get("params") or {}).get("since") or 0)
            return {"done": True, "status": "done", "events": evs[since:], "n_total": len(evs)}
        return {}

    def answers(value):
        async def fn(*_a, **_k):
            return value
        return fn

    async def memory(*_a, **_k):
        asked.append(1)
        return "## Memory\ncall memory_recall", {}, 0

    async def trace(_tr, status):
        traced.extend(status.get("events") or [])
        return True

    async def no_block(_url):
        return None
    conn = {"name": "c", "provider": "openai" if backend == "dassi" else "anthropic", "base_url": "https://api.example/v1", "api_key": "sk-own-0123456789abcdef"}
    monkeypatch.setattr(gw, "_own_origins", lambda: [ORIGIN])
    monkeypatch.setattr(gw, "_ssrf_check", no_block)
    monkeypatch.setattr(gw, "_memories_go_with", lambda *_a, **_k: True)
    hv = {"org": "org_1", "base": backend, "system_prompt": "Be brief.", "mcp_servers": json.dumps(list(entries))}
    servers = asyncio.run(REAL_PLUGINS("chrn_d", "org_1", {}, hv=hv, sid="sess_d"))[0]
    for name, fn in (("_sandbox_json", runner), ("_vertex_get", answers(None)), ("_vertex_upsert", answers(None)),
                     ("_hydrate", answers(None)), ("_harness_plugins", answers((servers, [], [], [], []))),
                     ("_harness_plug_types", answers(list(types))), ("_memories_turn_start", memory),
                     ("_memories_person_begin", answers(None)), ("_harness_env", answers(({}, []))),
                     ("_image_auth", answers(None)), ("_get_connection", answers((conn, "tenant-1"))),
                     ("_auth_from_conn", lambda *_a, **_k: {"token": "t", "base_url": "https://gw.test/v1/llm"}),
                     ("_turn_cancelled", answers(False)), ("_collect_produced", answers([])), ("_blob_put", answers(None)),
                     ("_checkpoint", answers(None)), ("_trace_finalize", answers(None)), ("_browser_close", answers(None)),
                     ("_recover_trace_cursor", answers(None)), ("_trace_flush", trace),
                     ("_mapped_integration_conn", answers(None))):
        monkeypatch.setattr(gw, name, fn)
    monkeypatch.setattr(gw, "RESP_POLL_S", 0)
    monkeypatch.setattr(gw.control_store, "enabled", lambda: False)
    tr = gw._RespTranslator("resp_left_out", model, None, True, time.time())

    async def emit(ev):
        if ev.get("type") == "response.output_text.delta":
            said.append(str(ev.get("delta") or ""))
    status, _p, rec = asyncio.run(gw._resp_execute(
        tr, org="org_1", member="me@local", sid="sess_d", backend=backend, chain=["one", "two"], prompt="hi", files_in=[],
        resume=resume, emit=emit, model_req=model, harness_id="chrn_d", hv=hv, user_text="hi"))
    assert status == "completed", rec.get("tried")
    return bodies, rec, "".join(said), traced, asked


def test_everything_an_agent_can_have_is_said_in_the_persons_words(monkeypatch):
    bodies, rec, reply, traced, asked = _turn(monkeypatch, EVERY, types=["github"])
    want = ("Dassi can't use this agent's memory, connected apps or tools (Team wiki, image and video, Orders). "
            "This conversation runs without them.")
    assert reply.count(want) == 1 and reply.index(want) < reply.index("Hi.")
    assert not [w for w in ("plugs", "media", "memories", "mcp", "gw.example") if w in reply]
    assert bodies[0]["mcp_servers"] == [] and not (rec.get("plugins") or {}).get("mcp")
    assert bodies[0]["agent_doc"] == "Be brief." and not asked, "no Memory section, no apps guide"


@pytest.mark.parametrize("entries,types,want", [
    ([MEMORY], [], "Dassi can't use this agent's memory. This conversation runs without it."),
    ([PLUGS], ["github"], "Dassi can't use this agent's connected apps. This conversation runs without them."),
    ([MEDIA], [], "Dassi can't use this agent's tools (image and video). This conversation runs without them."),
    ([OWN], [], "Dassi can't use this agent's tools (Team wiki). This conversation runs without them."),
    ([PLUGS], [], None),            # the connected-apps entry with no app in it
    ([], [], None),
])
def test_each_alone(monkeypatch, entries, types, want):
    _b, _r, reply, _t, _a = _turn(monkeypatch, entries, types=types)
    assert (want in reply) if want else ("can't use" not in reply)


def test_a_conversation_that_goes_on_does_not_say_it_again(monkeypatch):
    bodies, _r, reply, _t, _a = _turn(monkeypatch, [OWN], resume="dassi-1")
    assert "can't use" not in reply and bodies[0]["mcp_servers"] == []


def test_it_is_said_once_when_the_first_connection_fails(monkeypatch):
    bodies, _r, reply, _t, _a = _turn(monkeypatch, [OWN], fails_first=True)
    assert len(bodies) == 2 and reply.count("can't use") == 1


def test_another_base_gets_its_servers_and_its_guides_as_before(monkeypatch):
    bodies, rec, reply, _t, asked = _turn(monkeypatch, EVERY, backend="claude", types=["github"])
    names = ["Team wiki", "plugs", "media", "memories", "Orders"]
    assert "can't use" not in reply and asked and "## Memory" in bodies[0]["agent_doc"]
    assert [s["name"] for s in bodies[0]["mcp_servers"]] == names == rec["plugins"]["mcp"]
    assert bodies[0]["agent_doc"] != "Be brief.\n\n## Memory\ncall memory_recall", "the apps guide is there too"
