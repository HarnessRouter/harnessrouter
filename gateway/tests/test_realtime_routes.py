"""Voice calls on a Realtime setup: the routes, on this gateway's own ports.

test_realtime_plane.py tests the plane on ports a test owns. Here the ports are the gateway's: the
record is its graph (a dict here), the tools are its plugs server (a stand-in that records the
request it was sent), the call is carried by a Realtime Harness and Azure stands behind it (one httpx
MockTransport that tells them apart by host), and the caller is whoever `_principal` says. So what is
asserted is who may place, use and end a call, which session it is a task of, what the plugs server,
the harness and Azure were asked, what was kept, and that nothing happens while the switch is off.
"""
from __future__ import annotations

import asyncio
import base64
import collections
import json
import os
import pathlib
import re
import sys
import tempfile
import time

import httpx
import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402

rp = gw.realtime_plane
PLUGS_MCP = gw.plugs_mcp            # the plugs server itself, before a World stands it in
ORG = "org-a"
PERSON = {"org": ORG, "member": "ana@example.com", "workspace": "space.a", "workspace_default": False, "via": "person"}
KEY_A = {"org": ORG, "member": "svc-a", "workspace": "space.a", "workspace_default": False, "via": "api_key"}
KEY_B = {"org": ORG, "member": "svc-b", "workspace": "space.b", "workspace_default": False, "via": "api_key"}
OTHER_ORG = {"org": "org-x", "member": "eve", "workspace": "", "workspace_default": False, "via": "api_key"}
AZURE_KEY = "SENTINEL-azure-key-never-leaves"
OPERATOR_KEY = "SENTINEL-operator-key"
CONNECT_TOKEN = "connect-token-for-the-device"
RTH, PUBLIC = "http://rth.internal:8790", "wss://voice.example"
PLUGS_RECORD = gw._HOSTED_SECRET_PREFIX + "plugs-1"
T0 = 1_900_000_000.0
NOW_T0 = "Now: Sunday 17 March 2030, 17:46 (UTC)."      # the line a call placed at T0 is told the date by
MCP_TOOLS = [{"name": "github__list_pull_requests", "description": "Open pull requests.",
              "inputSchema": {"type": "object", "properties": {"state": {"type": "string"}}}}]


@pytest.fixture(autouse=True)
def _no_skills_of_the_image(tmp_path, monkeypatch):
    """The image's own skills are whatever the machine has in its folder. Here it has none, wherever the tests run."""
    monkeypatch.setattr(gw, "_BUILTIN_SKILLS_DIR", str(tmp_path / "no-built-in-skills"))
    read = gw._builtin_skills           # some tests put their own in its place
    read.cache_clear()
    yield
    read.cache_clear()


class _Req:
    def __init__(self, headers=None, path="/", method="POST"):
        self.headers, self.method = headers or {}, method
        self.url = type("U", (), {"path": path})()


def _plugs_entry() -> dict:
    return {"name": "plugs", "url": gw._own_origins()[0] + gw._HOSTED_MCP_PREFIX + gw._PLUGS_SERVER,
            "auth": "vault:" + PLUGS_RECORD}


def _harness(hid, org=ORG, ws="space.a", deleted="0", plugs=True, base="realtime") -> dict:
    return {"id": hid, "org": org, "workspace": ws, "deleted": deleted, "name": "Neo", "base": base,
            "system_prompt": "You are Neo.", "mcp_servers": json.dumps([_plugs_entry()] if plugs else [])}


class Rth:
    """The Realtime Harness's API as this gateway uses it: each call it was asked to place, with its record (the
    turns it holds) and its events (what GET /v1/sessions/{id}/events streams)."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.calls: dict[str, dict] = {}
        self.create_status = 201

    def handle(self, r: httpx.Request) -> httpx.Response:
        self.requests.append(r)
        if r.method == "POST" and r.url.path == "/v1/realtime/sessions":
            if self.create_status != 201:
                return httpx.Response(self.create_status, json={"error": {"code": "invalid_input", "message": OPERATOR_KEY}})
            rid = f"hsess_relay{len(self.calls) + 1}"
            self.calls[rid] = {"body": json.loads(r.content), "responses": [], "events": [], "status": "connecting",
                               "record": {}}
            return httpx.Response(201, json={"id": rid, "object": "session", "kind": "realtime", "status": "connecting",
                                             "connect": {"transport": "websocket", "url": "ws://rth.internal:8790/v1/realtime/connect",
                                                         "token": f"{CONNECT_TOKEN}-{len(self.calls)}",
                                                         "expires_at": "2030-03-17T17:47:40Z"}})
        m = re.match(r"^/v1/sessions/([^/]+)(/cancel|/events|/items)?$", r.url.path)
        c = self.calls.get(m.group(1)) if m else None
        if c is None:
            return httpx.Response(404, json={"error": {"code": "session_not_found"}})
        if m.group(2) == "/cancel":
            c["status"] = "ended"
            return httpx.Response(200, json={"id": m.group(1), "status": "ended"})
        if m.group(2) == "/items":
            c.setdefault("told", []).append((c["status"], json.loads(r.content)))
            return httpx.Response(200, json={"delivered": True, "call_id": "rth_res_1", "truncated": False})
        if m.group(2) == "/events":
            body = ": keep-alive\n\n" + "".join(f"data: {json.dumps(e)}\n\n" for e in c["events"])
            return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={"id": m.group(1), "status": c["status"], "responses": c["responses"], **c["record"]})

    def body(self, i: int = -1) -> dict:
        creates = [r for r in self.requests if r.url.path == "/v1/realtime/sessions"]
        return json.loads(creates[i].content)


class World:
    def __init__(self, monkeypatch):
        self.labels: dict[str, str] = {}             # the label each vertex was first written under
        self.graph = {"chrn_a": _harness("chrn_a"), "chrn_b": _harness("chrn_b", ws="space.b"),
                      "chrn_gone": _harness("chrn_gone", deleted="1"), "chrn_x": _harness("chrn_x", org="org-x"),
                      "chrn_bare": _harness("chrn_bare", plugs=False), "chrn_code": _harness("chrn_code", base="claude-code")}
        self.now = [T0]
        self.azure: list[httpx.Request] = []
        self.rth = Rth()
        self.plugs: list[tuple] = []                 # (claims of the credential, the JSON-RPC request)
        self.plugs_answer = lambda req: {"result": ({"tools": MCP_TOOLS} if req["method"] == "tools/list" else
                                                     {"content": [{"type": "text", "text": "2 open pull requests"}]})}
        self.usage: list[tuple] = []
        self.cards: list[dict] = []
        self.blobs: dict[str, bytes] = {}
        self.blob_ok = True
        self.spawned: list[str] = []
        self.followers: list[str] = []
        self.connections = [{"name": "Azure OpenAI", "provider": "azure-foundry",
                             "config": {"base_url": "https://voice-res.openai.azure.com/openai/v1", "api_key": AZURE_KEY}}]
        self.who = dict(PERSON)
        self._mp = monkeypatch
        mp = monkeypatch

        async def principal(request):
            return dict(self.who)

        async def vertex_get(vid):
            return dict(self.graph[vid]) if vid in self.graph else None

        async def graph_upsert(label, vid, props, **kw):
            self.labels.setdefault(vid, label)
            self.graph.setdefault(vid, {}).update({k: v for k, v in props.items()})

        async def graph_update_if(label, vid, was, props):
            now = self.graph.get(vid)
            if now is None or any(str(now.get(k) or "") != str(x) for k, x in was.items()):
                return False
            await graph_upsert(label, vid, props)
            return True

        async def graph_find(label, where=None, **kw):
            return [{**v, "id": k} for k, v in self.graph.items() if self.labels.get(k, label) == label
                    and all(str(v.get(f)) == str(x) for f, x in (where or {}).items())]

        async def integrations():
            return self.connections

        async def index_manifest(base, manifest, **kw):
            self.cards.append(dict(manifest))

        async def plugs_mcp(request):
            claims = gw._verify_hosted_cred(gw._broker_token(request))
            req = json.loads(await request.body())
            self.plugs.append((claims, req))
            answer = self.plugs_answer(req)
            if isinstance(answer, Exception):
                raise answer
            return JSONResponse({"jsonrpc": "2.0", "id": req.get("id"), **answer})

        def azure(request: httpx.Request) -> httpx.Response:
            self.azure.append(request)
            return httpx.Response(200, json={"value": "ek_secret_1", "expires_at": self.now[0] + 120,
                                             "session": {"id": "sess_1", "audio": {"output": {"voice": "marin"}}}})

        async def blob_put(file_id, data, kb=None):
            if self.blob_ok:
                self.blobs[file_id] = data
            return self.blob_ok

        async def blob_get(file_id, kb=None):
            return self.blobs.get(file_id)

        async def nothing(*a, **k):
            return None

        def spawn(coro):
            self.followers.append(coro.cr_frame.f_locals.get("call", "") if coro.cr_frame else "")
            coro.close()                              # a test runs a follower itself, when it means to

        # The runner, as the gateway reaches it for a call's run_command: whether it runs commands (GET /exec; the
        # image's runner does, behind its write-wall), each command (POST /exec), a task's workspace restored
        # (/hydrate: this runner holds it) and kept (the checkpoint).
        self.sandboxed = True
        self.runner: list[tuple] = []                 # (method, path, session, body)
        self.exec_answer = lambda body: {"text": json.dumps({"exit_code": 0, "duration_ms": 5, "stdout": "ok\n",
                                                             "stderr": ""}), "exit_code": 0, "duration_ms": 5,
                                         "timed_out": False}
        self.hydrate_answer = {"ok": True, "skipped": True, "restored": False}
        self.checkpoints: list[str] = []

        async def sandbox(path, sid, method="POST", body=None, params=None, content=None):
            self.runner.append((method, path, sid, body))
            if path == "/exec" and method == "GET":
                return httpx.Response(200, json={"available": self.sandboxed, "reason": "" if self.sandboxed else
                                                 "commands are not run here, because tasks here have no sandbox"})
            if path == "/exec":
                answer = self.exec_answer(body)
                return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)
            if path == "/hydrate":
                return httpx.Response(200, json=self.hydrate_answer)
            return httpx.Response(404, json={"detail": "not here"})

        async def checkpoint_relay(sid, commit=True):
            self.checkpoints.append(sid)
            return True, 1024, "sha-after-call", "head", "commit"

        mp.setattr(gw, "_principal", principal)
        mp.setattr(gw, "_vertex_get", vertex_get)
        mp.setattr(gw, "_harness_vertex", vertex_get)
        mp.setattr(gw.BACKING.graph, "get", vertex_get)
        mp.setattr(gw.BACKING.graph, "upsert", graph_upsert)
        mp.setattr(gw.BACKING.graph, "update_if", graph_update_if)
        mp.setattr(gw.BACKING.graph, "find", graph_find)
        mp.setattr(gw.BACKING.graph, "find_strict", graph_find)
        mp.setattr(gw, "_vg_edge", nothing)
        mp.setattr(gw, "_blob_put", blob_put)
        mp.setattr(gw, "_blob_get", blob_get)
        mp.setattr(gw, "_blob_get_or_raise", blob_get)
        mp.setattr(gw, "_RESP_CACHE", collections.OrderedDict())
        mp.setattr(gw, "_REALTIME_KEPT", {})
        mp.setattr(gw, "_integrations_doc", integrations)
        mp.setattr(gw, "_index_manifest", index_manifest)
        mp.setattr(gw, "plugs_mcp", plugs_mcp)
        mp.setattr(gw, "_report_usage", lambda org, metric, amount, **kw: self.usage.append((org, metric, amount, kw)))
        mp.setattr(gw, "_spawn_forever", lambda name, fn: self.spawned.append(name))
        import control_sqlite
        # a store of its own: a call on a session holds that session as a turn does, and is refused without one
        mp.setattr(gw.control_store, "_cont", control_sqlite.SqliteContainer(
            os.path.join(tempfile.mkdtemp(prefix="hr-rt-"), "control.db")))
        mp.setattr(gw.control_store, "enabled", lambda: True)
        locks: dict[str, float] = {}

        async def try_lock(name, ttl_s):
            if locks.get(name, 0.0) > time.time():
                return False
            locks[name] = time.time() + ttl_s
            return True

        async def unlock(name):
            locks.pop(name, None)
        mp.setattr(gw, "_REALTIME_LOCKS", locks)                 # where the tests look for what a call holds
        mp.setattr(gw.control_store, "try_lock", try_lock)
        mp.setattr(gw.control_store, "unlock", unlock)
        mp.setattr(rp, "transport", httpx.MockTransport(
            lambda r: self.rth.handle(r) if r.url.host == "rth.internal" else azure(r)))
        mp.setattr(rp, "clock", lambda: self.now[0])
        mp.setattr(rp, "ENABLED", True)
        mp.setattr(gw.REALTIME, "provider", rp.HarnessRealtime(
            gw._REALTIME_AZURE, key=lambda: OPERATOR_KEY, base=RTH, public=PUBLIC,
            upstream=lambda sid: gw._realtime_upstream_of(sid)))
        mp.setattr(gw.REALTIME.ports, "spawn", spawn)
        mp.setattr(gw.REALTIME, "_following", set())
        mp.setattr(gw, "_sandbox", sandbox)
        mp.setattr(gw, "_checkpoint_relay", checkpoint_relay)
        mp.setattr(gw, "_RUNNER_SHELL", {})
        mp.setattr(gw, "_CALL_SHELL", collections.OrderedDict())

    def off(self):
        self._mp.setattr(rp, "ENABLED", False)

    def create(self, hid="chrn_a", **body):
        return asyncio.run(gw.realtime_session_create(hid, _Req(), rp.SessionBody(**body)))

    def tool(self, sid, name="github__list_pull_requests", arguments="{}", call_id="call_1"):
        return asyncio.run(gw.realtime_tool_call(sid, rp.ToolCallBody(call_id=call_id, name=name, arguments=arguments), _Req()))

    def end(self, sid):
        return asyncio.run(gw.realtime_session_end(sid, _Req()))

    def calls(self) -> dict:
        return {k: v for k, v in self.graph.items() if k.startswith(rp.SID_PREFIX)}

    def harness_call(self, out) -> dict:
        """The call the harness holds for a call this gateway placed."""
        ref = json.loads(self.graph[out["call_id"]]["rt_ref"])
        return self.rth.calls[ref["session"]]

    def turns(self, sid) -> list[dict]:
        return asyncio.run(gw._session_turns_data(sid))["turns"]

    def events(self, sid) -> list:
        """GET /v1/sessions/{sid}/events, read to its end: the comments and each event."""
        async def go():
            resp = await gw.session_events(sid, _Req(method="GET"))
            out = []
            async for chunk in resp.body_iterator:
                text = chunk if isinstance(chunk, str) else chunk.decode()
                for frame in text.split("\n\n"):
                    if frame.startswith("data: "):
                        out.append(json.loads(frame[6:]))
                    elif frame.startswith(":"):
                        out.append(frame)
            return out
        return asyncio.run(go())


@pytest.fixture
def w(monkeypatch):
    return World(monkeypatch)


def _refused(fn) -> HTTPException:
    with pytest.raises(HTTPException) as e:
        fn()
    return e.value


def _code(e: HTTPException) -> str:
    return str(e.detail.get("code")) if isinstance(e.detail, dict) else ""


# ── the switch ──────────────────────────────────────────────────────────────────────────────────
def test_the_instance_serves_no_call_until_its_operator_turns_them_on(w):
    w.off()
    e = _refused(w.create)
    assert e.status_code == 403 and _code(e) == "realtime_not_enabled" and e.detail["message"] == rp.NOT_OPEN
    e = _refused(lambda: w.tool(rp.SID_PREFIX + "0" * 32))
    assert e.status_code == 403 and _code(e) == "realtime_not_enabled"
    assert w.azure == [] and w.rth.requests == [] and w.plugs == [] and w.calls() == {}


def test_calls_are_on_as_shipped_and_off_when_the_operator_says_so(realtime_plane_put_back):
    import importlib
    saved = os.environ.pop("HR_REALTIME", None)
    try:
        assert importlib.reload(rp).enabled() is True
        for word in ("0", "false", "no", "off", "OFF"):
            os.environ["HR_REALTIME"] = word
            assert importlib.reload(rp).enabled() is False
        os.environ.pop("HR_REALTIME")
    finally:
        if saved is not None:
            os.environ["HR_REALTIME"] = saved


def test_the_sweep_runs_whatever_the_switch_says(w):
    asyncio.run(gw._start_realtime_sweep())
    assert w.spawned == ["realtime-sweep"]
    w.spawned.clear()
    w.off()
    asyncio.run(gw._start_realtime_sweep())
    assert w.spawned == ["realtime-sweep"]                # a call opened before the switch went off is still metered


def test_a_call_opened_before_the_switch_went_off_is_ended_by_the_sweep_of_an_instance_started_with_it_off(w):
    out = w.create(max_minutes=1)
    w.off()                                               # the operator turns calls off and starts the instance again
    asyncio.run(gw._start_realtime_sweep())
    assert w.spawned == ["realtime-sweep"]
    w.now[0] += 120
    assert asyncio.run(gw.REALTIME.sweep_once()) == 1
    call = w.graph[out["call_id"]]
    assert call["status"] == "done" and call["rt_open"] == "0" and w.harness_call(out)["status"] == "ended"
    assert [(u[0], u[1]) for u in w.usage] == [(ORG, rp.METRIC)] and w.usage[0][2] == pytest.approx(0.1)
    assert w.graph[out["session_id"]]["status"] == "done"                 # and its task is no longer running
    e = _refused(w.create)                                # and placing a call is still refused
    assert e.status_code == 403 and _code(e) == "realtime_not_enabled"


def test_with_no_call_open_the_sweep_takes_no_lock_and_asks_no_provider(w, monkeypatch):
    locks = []

    async def lock(name, ttl):
        locks.append(name)
        return True
    monkeypatch.setattr(gw, "_realtime_lock", lock)
    w.off()
    assert asyncio.run(gw.REALTIME.sweep_once()) == 0
    assert locks == [] and w.azure == [] and w.rth.requests == [] and w.plugs == [] and w.usage == []


def test_a_call_that_started_is_ended_and_metered_after_the_switch_goes_off(w):
    sid = w.create()["session_id"]
    w.now[0] += 90
    w.off()
    out = w.end(sid)
    assert out["minutes"] == pytest.approx(1.5) and out["spend_usd"] == pytest.approx(0.15)
    assert [(u[0], u[1]) for u in w.usage] == [(ORG, rp.METRIC)] and w.usage[0][2] == pytest.approx(0.15)


# ── calls are for Realtime setups ───────────────────────────────────────────────────────────────
def test_a_setup_on_another_base_takes_no_call_and_nothing_is_written_or_asked(w):
    before = dict(w.graph)
    e = _refused(lambda: w.create("chrn_code"))
    assert e.status_code == 409 and _code(e) == "realtime_base_only" and e.detail["message"] == "Calls are for Realtime setups."
    assert w.graph == before and w.cards == [] and w.rth.requests == [] and w.azure == [] and w.plugs == []


def test_an_instance_whose_calls_go_straight_to_the_provider_places_none(w, monkeypatch):
    monkeypatch.setattr(gw.REALTIME, "provider", gw._REALTIME_AZURE)
    e = _refused(w.create)
    assert e.status_code == 503 and _code(e) == "realtime_needs_harness" and e.detail["message"] == rp.NEEDS_HARNESS
    assert w.calls() == {} and w.azure == [] and gw.REALTIME.offered() is None


def test_the_bases_say_calls_are_carried_over_a_websocket_and_for_which_base(w):
    assert gw.REALTIME.offered() == {"transport": "websocket", "bases": ["realtime"]}
    w.off()
    assert gw.REALTIME.offered() is None


# ── a call is a task of its setup ───────────────────────────────────────────────────────────────
def test_a_call_with_no_session_starts_a_new_task_listed_at_once_while_it_runs(w):
    out = w.create(voice="cedar", max_minutes=7)
    sid, call = out["session_id"], out["call_id"]
    assert sid.startswith("hsess") and call.startswith(rp.SID_PREFIX) and out["continued"] is False
    # how the device connects: the harness's address and its one-time token
    assert out["connect"] == {"transport": "websocket", "url": PUBLIC + "/v1/realtime/connect",
                              "token": f"{CONNECT_TOKEN}-1", "expires_at": "2030-03-17T17:47:40Z"}
    assert out["client_secret"] == out["connect"]["token"] and out["connect_url"] == out["connect"]["url"]
    assert out["transport"] == "websocket" and "webrtc_url" not in out and out["model"] == rp.MODEL
    # the task: a session of this setup, live while the call is, named on the call's record
    s = w.graph[sid]
    assert s["tenant"] == ORG and s["harness_id"] == "chrn_a" and s["workspace"] == "space.a" and s["backend"] == "realtime"
    assert s["status"] == "live" and s["rt_call"] == call
    assert w.cards[-1]["session_id"] == sid and w.cards[-1]["status"] == "running" and w.cards[-1]["title"] == "Voice call"
    assert w.cards[-1]["backend"] == "realtime" and w.cards[-1]["call"] == {"id": call, "live": True}
    rec = w.graph[call]
    assert rec["session_id"] == sid and rec["status"] == rp.LIVE and rec["kind"] == rp.KIND and rec["rt_relayed"] == "1"
    assert rec["workspace"] == "space.a" and rec["rt_prev"] == "" and rec["member_id"] == "ana@example.com"
    # placed on the harness with the setup's instructions, nothing earlier to say, and the call's own credentials
    h = w.rth.body()["harness"]
    assert h["instructions"] == f"You are Neo.\n\n{rp.CALL_NOTE}\n\n{NOW_T0}" and h["voice"] == "cedar" and h["max_call_minutes"] == 7
    assert w.azure == []                                  # the provider is asked when the harness connects, not now
    assert w.followers == [call]                          # and its follower started beside the request
    seen = json.dumps(out) + json.dumps(w.graph, default=str) + json.dumps(w.cards, default=str)
    assert AZURE_KEY not in seen and OPERATOR_KEY not in seen and CONNECT_TOKEN not in json.dumps(w.graph, default=str)


def _said(w, sid, *pairs):
    """Turns already in a session, as a typed task leaves them."""
    prev = None
    for n, (user, assistant) in enumerate(pairs):
        rid = f"resp_{sid[-6:]}{n:026d}"
        w.blobs[f"responses/{rid}.json"] = json.dumps({
            "id": rid, "object": "response", "status": "completed", "model": "gpt-realtime-2.1", "previous_response_id": prev,
            "_input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": user}]}],
            "output": [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": assistant}]}],
            "_session_id": sid, "_org": ORG, "created_at": int(T0) - 100 + n}).encode()
        w.graph[rid] = {"session_id": sid, "org": ORG, "created_at": str(T0 - 100 + n), "status": "completed"}
        prev = rid
    return prev


def _typed_session(w, sid="hsess" + "1" * 32, hid="chrn_a", ws="space.a", **extra):
    w.graph[sid] = {"tenant": ORG, "harness_id": hid, "workspace": ws, "status": "done", "backend": "realtime",
                    "trace_blob": f"{ORG}/0001_{sid}", "created_at": str(T0 - 200), **extra}
    return sid


def test_a_call_on_a_session_continues_it_from_what_was_said_in_it(w):
    sid = _typed_session(w)
    last = _said(w, sid, ("What is the code word?", "It is pineapple."), ("Spell it.", "P-I-N-E-A-P-P-L-E."))
    out = w.create(session_id=sid)
    assert out["session_id"] == sid and out["continued"] is True
    h = w.rth.body()["harness"]["instructions"]
    assert h.startswith(f"You are Neo.\n\n{rp.CALL_NOTE}\n\n{NOW_T0}\n\nThis call continues a conversation")
    assert "user: What is the code word?\nassistant: It is pineapple." in h and h.index("pineapple") < h.index("P-I-N-E")
    rec = w.graph[out["call_id"]]
    assert rec["session_id"] == sid and rec["rt_prev"] == last          # its first turn follows the session's last
    assert w.graph[sid]["status"] == "live" and w.graph[sid]["rt_call"] == out["call_id"]
    assert len([k for k in w.graph if k.startswith("hsess")]) == 1        # no new task


def test_what_a_continued_call_starts_from_is_the_whole_conversation_oldest_first(w):
    sid = _typed_session(w)
    _said(w, sid, *[(f"question {n} " + "q" * 400, f"answer {n} " + "a" * 400) for n in range(20)])
    w.create(session_id=sid)
    h = w.rth.body()["harness"]["instructions"]
    assert "question 0 " + "q" * 400 in h and "answer 19 " + "a" * 400 in h          # whole
    assert h.index("question 0 ") < h.index("answer 19 ")


@pytest.mark.parametrize("make", [
    lambda w: _typed_session(w, hid="chrn_bare"),                       # another setup's task
    lambda w: _typed_session(w, ws="space.b") and "hsess" + "1" * 32,   # another workspace's, for a key of space.a
    lambda w: "hsess" + "9" * 32,                                       # no such task
    lambda w: _typed_session(w, status="deleted"),                      # a deleted one
], ids=["other-setup", "other-workspace", "unknown", "deleted"])
def test_a_session_that_is_not_this_setups_or_not_the_callers_is_not_found(w, make):
    w.who = dict(KEY_A)
    sid = make(w)
    e = _refused(lambda: w.create(session_id=sid))
    assert e.status_code == 404 and _code(e) == "session_not_found"
    assert w.calls() == {} and w.rth.requests == []


def test_a_session_with_a_call_live_or_a_turn_running_is_busy(w):
    out = w.create()
    e = _refused(lambda: w.create(session_id=out["session_id"]))
    assert e.status_code == 409 and _code(e) == "session_busy" and e.detail["message"] == rp.CALL_BUSY
    sid = _typed_session(w, "hsess" + "2" * 32, status="running", turn_status="running")
    e = _refused(lambda: w.create(session_id=sid))
    assert e.status_code == 409 and _code(e) == "session_busy" and e.detail["message"] == rp.TURN_BUSY
    assert len(w.calls()) == 1


def test_a_call_being_placed_holds_its_session_as_a_turn_does(w, tmp_path, monkeypatch):
    import control_sqlite
    cs = gw.control_store
    monkeypatch.setattr(cs, "_cont", control_sqlite.SqliteContainer(str(tmp_path / "control.db")))
    monkeypatch.setattr(cs, "enabled", lambda: True)
    monkeypatch.setattr(cs, "_ENDPOINT", "")
    monkeypatch.setattr(cs, "_local_mode", lambda: True)
    sid = _typed_session(w)
    org = w.graph[sid]["tenant"]

    def admit(owner):
        return asyncio.run(cs.lease_admit(org, sid, owner, 90))
    turn = admit("resp_turn")                                       # a turn accepted, and not on the session yet
    e = _refused(lambda: w.create(session_id=sid))
    assert e.status_code == 409 and _code(e) == "session_busy" and e.detail["message"] == rp.TURN_BUSY
    assert w.calls() == {}
    asyncio.run(cs.lease_release(org, sid, "resp_turn", turn["fence"]))
    placing, held = gw._realtime_context, []

    async def context(at):
        held.append(await cs.lease_admit(org, sid, "resp_meanwhile", 90))
        return await placing(at)
    monkeypatch.setattr(gw, "_realtime_context", context)
    out = w.create(session_id=sid)
    assert [h["rejected"] for h in held] == [True] and w.graph[sid]["rt_call"] == out["call_id"]
    assert not admit("resp_after").get("rejected")                   # given back: the live call itself refuses a turn now


def test_a_call_that_ended_leaves_its_session_ready_for_the_next(w):
    out = w.create()
    w.now[0] += 30
    w.end(out["session_id"])
    assert w.graph[out["session_id"]]["status"] == "done"
    again = w.create(session_id=out["session_id"])
    assert again["session_id"] == out["session_id"] and again["call_id"] != out["call_id"]
    assert w.graph[out["session_id"]]["rt_call"] == again["call_id"]


def test_a_new_task_whose_call_did_not_start_is_not_left_running(w):
    w.rth.create_status = 503
    e = _refused(w.create)
    assert e.status_code == 502 and OPERATOR_KEY not in json.dumps(e.detail)
    (sid,) = [k for k in w.graph if k.startswith("hsess")]
    assert w.graph[sid]["status"] == "failed" and w.cards == []
    (rec,) = w.calls().values()
    assert rec["status"] == "failed" and rec["rt_open"] == "0" and w.usage == []


# ── who may place a call ────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who, hid", [
    (KEY_B, "chrn_a"),            # another workspace's key
    (KEY_A, "chrn_b"),            # another workspace's harness
    (PERSON, "chrn_x"),           # another organization's harness
    (OTHER_ORG, "chrn_a"),        # another organization's caller
    (PERSON, "chrn_gone"),        # a deleted harness
    (PERSON, "chrn_nope"),        # no such harness
    (PERSON, "realtime"),         # a built-in base: no record, so no call
], ids=["key-of-b", "harness-of-b", "harness-of-x", "caller-of-x", "deleted", "unknown", "base-id"])
def test_a_harness_that_is_not_the_callers_takes_no_call_and_nothing_is_written(w, who, hid):
    w.who = dict(who)
    before = dict(w.graph)
    e = _refused(lambda: w.create(hid))
    assert e.status_code == 404 and _code(e) == "harness_not_found"
    assert w.rth.requests == [] and w.plugs == [] and w.graph == before


def test_a_caller_with_no_organization_is_refused(w):
    w.who = {"org": "", "member": "x"}
    assert _refused(w.create).status_code == 400
    assert _refused(lambda: w.end(rp.SID_PREFIX + "0" * 32)).status_code == 400


# ── the tools are the harness's plugs, asked as its own CLI asks ────────────────────────────────
def test_the_plugs_server_is_asked_with_a_credential_for_this_harness_this_call_and_its_record(w):
    out = w.create()
    ((listed_as, listed),) = w.plugs
    assert listed_as == ("chrn_a", out["call_id"], PLUGS_RECORD) and listed["method"] == "tools/list"
    assert out["tools"] == ["github__list_pull_requests"]
    # the harness runs the call's tools: the tool calls route runs none, by the session's id or the call's
    for sid in (out["session_id"], out["call_id"]):
        assert w.tool(sid) == {"status": "refused", "detail": "This call's tools are run by the harness that carries it."}
    assert len(w.plugs) == 1


def test_a_harness_with_no_plugs_starts_a_call_with_no_tools_and_the_server_is_not_asked(w):
    out = w.create("chrn_bare")
    # no plug tools and no server of its own: the call's run_command alone, the base's own tool
    assert out["tools"] == [] and w.plugs == [] and [s["name"] for s in w.rth.body()["harness"]["mcp_servers"]] == ["shell"]
    assert asyncio.run(gw._realtime_plugs("chrn_bare", out["call_id"], "tools/call", {"name": "x"})) == (
        gw._tool_text("No plugins are included on this agent.", True), None)


def test_an_entry_that_names_no_record_this_server_holds_is_not_a_plugs_entry():
    entry = _plugs_entry()
    assert gw._realtime_plugs_key({"mcp_servers": json.dumps([entry])}) == PLUGS_RECORD
    assert gw._realtime_plugs_key({"mcp_servers": json.dumps([{**entry, "auth": "vault:harness-mcp-other"}])}) == ""
    assert gw._realtime_plugs_key({"mcp_servers": json.dumps([{**entry, "auth": "a-literal-token"}])}) == ""
    assert gw._realtime_plugs_key({"mcp_servers": json.dumps([{**entry, "url": "https://elsewhere.example/v1/mcp/plugs"}])}) == ""
    assert gw._realtime_plugs_key(None) == ""


def test_a_plugs_server_that_refuses_or_errs_is_a_call_with_no_tools_and_a_tool_answer_in_words(w, capsys):
    w.plugs_answer = lambda req: HTTPException(401, "invalid or expired turn credential")
    out = w.create()
    assert out["tools"] == [] and "could not be listed" in capsys.readouterr().out
    w.plugs_answer = lambda req: {"error": {"code": -32601, "message": "method not found: tools/call"}}
    result, parked = asyncio.run(gw._realtime_plugs("chrn_a", out["call_id"], "tools/call", {"name": "x"}))
    assert parked is None and result == gw._tool_text("method not found: tools/call", True)


# ── a call is its caller's to use and to end ────────────────────────────────────────────────────
@pytest.mark.parametrize("who", [KEY_B, OTHER_ORG], ids=["another-workspace", "another-organization"])
def test_another_callers_call_is_not_found_and_nothing_runs_or_is_metered(w, who):
    out = w.create()
    w.who = dict(who)
    w.now[0] += 60
    for sid in (out["session_id"], out["call_id"]):
        for call in (lambda: w.tool(sid), lambda: w.end(sid)):
            e = _refused(call)
            assert e.status_code == 404 and _code(e) == "session_not_found"
    assert w.usage == [] and w.graph[out["call_id"]]["status"] == rp.LIVE


def test_a_session_that_never_held_a_call_is_ended_as_nothing(w):
    sid = _typed_session(w)
    assert w.end(sid) == {"minutes": 0.0, "spend_usd": 0.0}
    assert w.tool(sid)["status"] == "refused" and w.plugs == [] and w.usage == []
    e = _refused(lambda: w.end(rp.SID_PREFIX + "f" * 32))
    assert e.status_code == 404 and _code(e) == "session_not_found"


def test_a_key_of_the_calls_own_workspace_ends_it_by_its_session_and_once(w):
    out = w.create()
    w.who = dict(KEY_A)
    w.now[0] += 60
    assert w.end(out["session_id"])["minutes"] == pytest.approx(1.0)
    assert w.end(out["session_id"])["minutes"] == pytest.approx(1.0)      # asked again: the same figures
    assert w.end(out["call_id"])["minutes"] == pytest.approx(1.0)         # and by the call's own id
    assert len(w.usage) == 1                                              # and metered once
    assert w.usage[0][3]["task_id"] == out["session_id"]                  # to the task it belongs to
    assert w.harness_call(out)["status"] == "ended"                       # hung up on the harness
    s = w.graph[out["session_id"]]
    assert s["status"] == "done" and w.cards[-1]["status"] == "completed" and w.cards[-1]["call"]["live"] is False
    assert w.cards[-1]["spend_usd"] == pytest.approx(0.1)


def test_stop_on_a_task_with_a_call_live_hangs_it_up(w):
    out = w.create()
    w.now[0] += 30
    r = asyncio.run(gw.cancel_session(out["session_id"], _Req()))
    assert r["cancelled"] is True and r["call_ended"] is True and r["minutes"] == pytest.approx(0.5)
    assert w.graph[out["call_id"]]["status"] == "done" and w.graph[out["session_id"]]["status"] == "done"


# ── a hang-up while the call is being placed ──
def _at_the_mint(w, monkeypatch, do, fail=False):
    """`do(call)` runs after the call was asked for and before the harness has named it (or refused it: `fail`)."""
    real = gw.REALTIME.provider.mint

    async def mint(spec):
        await do(spec.session_id)
        if fail:
            raise rp.ProviderError(502, "The voice service could not be reached.")
        return await real(spec)
    monkeypatch.setattr(gw.REALTIME.provider, "mint", mint)


def _hangups(w) -> int:
    return len([r for r in w.rth.requests if r.url.path.endswith("/cancel")])


@pytest.mark.parametrize("ways", [["end"], ["end", "end"], ["cancel"], ["cancel", "end"]])
def test_a_call_hung_up_while_it_is_being_placed_is_ended_once_it_is_named(w, monkeypatch, ways):
    sid, asked = _typed_session(w), []

    async def hang_up(call):
        for way in ways:
            await (gw.realtime_session_end(sid, _Req()) if way == "end" else gw.cancel_session(sid, _Req()))
        asked.append((call, _hangups(w)))
    with monkeypatch.context() as m:
        _at_the_mint(w, m, hang_up)
        e = _refused(lambda: w.create(session_id=sid))
    (call, before), = asked
    assert e.status_code == 409 and _code(e) == "call_ended" and CONNECT_TOKEN not in str(e.detail)
    assert before == 0 and _hangups(w) == 1 and w.usage == []
    rec = w.graph[call]
    assert (rec["status"], rec["rt_open"], rec["rt_end_reason"]) == ("failed", "0", "hung up while placing")
    assert w.graph[sid]["status"] == "done" and w.cards[-1]["call"]["live"] is False
    # asked again, nothing more is sent or billed; and the task takes a call
    w.end(sid)
    assert _hangups(w) == 1 and w.usage == []
    again = w.create(session_id=sid)
    assert w.graph[again["call_id"]]["status"] == "live"


def test_a_call_hung_up_while_it_is_being_placed_and_never_named_is_asked_nothing(w, monkeypatch):
    sid = _typed_session(w)
    with monkeypatch.context() as m:
        _at_the_mint(w, m, lambda call: gw.realtime_session_end(sid, _Req()), fail=True)
        assert _refused(lambda: w.create(session_id=sid)).status_code == 502
    assert _hangups(w) == 0 and all(v["rt_open"] == "0" for v in w.calls().values())
    assert w.graph[w.create(session_id=sid)["call_id"]]["status"] == "live"    # that hang-up was never the next call's


def test_a_hang_up_that_read_the_task_just_before_its_call_was_live_ends_it_as_a_live_one(w, monkeypatch):
    sid = _typed_session(w)
    old = w.create(session_id=sid)["call_id"]
    w.end(sid)
    call, real, first = w.create(session_id=sid)["call_id"], gw.REALTIME.call_of, []

    async def call_of(p, s):
        first.append(await real(p, s))
        return old if len(first) == 1 else first[-1]            # the read from before
    monkeypatch.setattr(gw.REALTIME, "call_of", call_of)
    before = _hangups(w)
    w.end(sid)
    assert first == [call, call] and _hangups(w) == before + 1 and w.graph[call]["status"] == "done"


def test_a_stop_that_read_the_task_just_before_its_call_was_live_ends_it_as_a_live_one(w, monkeypatch):
    sid = _typed_session(w)
    before = dict(w.graph[sid], id=sid)
    call = w.create(session_id=sid)["call_id"]

    async def owned(request, s):
        return before["tenant"], before
    monkeypatch.setattr(gw, "_owned_session", owned)
    r = asyncio.run(gw.cancel_session(sid, _Req()))
    assert r["call_ended"] is True and _hangups(w) == 1 and w.graph[call]["status"] == "done"


def test_a_call_placed_on_a_task_that_is_deleted_meanwhile_is_ended_once_it_is_named(w, monkeypatch):
    sid = _typed_session(w)

    async def deleted(call):
        await gw.REALTIME.settle(sid, dict(w.graph[sid]), "deleted")
    with monkeypatch.context() as m:
        _at_the_mint(w, m, deleted)
        assert _refused(lambda: w.create(session_id=sid)).status_code == 409
    assert _hangups(w) == 1 and all(v["rt_open"] == "0" for v in w.calls().values()) and w.usage == []


@pytest.mark.parametrize("which", ["task", "call"])
def test_a_delete_that_read_just_before_the_call_was_live_ends_it_as_a_live_one(w, which):
    sid = _typed_session(w)
    old = dict(w.graph[sid])
    call = w.create(session_id=sid)["call_id"]
    target, v = (sid, old) if which == "task" else (call, {**w.graph[call], "status": "minting"})
    asyncio.run(gw.REALTIME.settle(target, v, "deleted"))
    assert _hangups(w) == 1 and w.graph[call]["status"] == "done" and w.graph[call]["rt_open"] == "0"


def test_a_calibration_credential_reaches_only_calls_of_the_harness_it_drives():
    held = {"org": ORG, "calibration": {"inner": "chrn_a"}}
    assert asyncio.run(gw._realtime_reach(held, {"harness_id": "chrn_a", "workspace": "space.a"}))
    assert not asyncio.run(gw._realtime_reach(held, {"harness_id": "chrn_b", "workspace": "space.a"}))
    assert not asyncio.run(gw._realtime_reach(KEY_B, {"harness_id": "chrn_a", "workspace": "space.a"}))
    assert asyncio.run(gw._realtime_reach(PERSON, {"harness_id": "chrn_a", "workspace": "space.b"}))   # a person is not narrowed


# ── the provider's connection, given to the harness per connection ──────────────────────────────
def test_an_entra_connection_mints_with_the_gateways_own_sign_in_on_the_deployment_its_row_names(w, monkeypatch):
    asked = []

    async def entra_token(conn):
        asked.append(conn)
        return "entra-token-1"
    monkeypatch.setattr(gw, "_entra_token", entra_token)
    cfg = {"base_url": "https://voice-res.openai.azure.com/openai/v1", "auth": "entra",
           "tenant_id": "t-1", "client_id": "c-1", "client_secret": "SENTINEL-entra-secret"}
    w.connections = [{"name": "Azure", "provider": "azure-foundry", "config": cfg, "rows_v": 2,
                      "models": [{"canonical": rp.MODEL, "provider_id": "gpt-realtime-2-1"}]}]
    out = w.create()
    tok = w.rth.body()["upstream"]["token"]
    got = asyncio.run(gw.realtime_upstream(_Req({"authorization": "Bearer " + tok})))
    req = w.azure[0]
    assert req.headers["authorization"] == "Bearer entra-token-1" and "api-key" not in req.headers
    assert asked == [{**cfg, "provider": "azure-foundry"}]
    assert got["deployment"] == "gpt-realtime-2-1" == json.loads(req.content)["session"]["model"]
    assert "SENTINEL-entra-secret" not in json.dumps(out) + json.dumps(got) + json.dumps(w.graph, default=str)


def test_an_instance_with_no_azure_connection_says_so_when_the_harness_asks(w):
    w.connections = [{"name": "OpenRouter", "provider": "openrouter", "config": {"api_key": "sk-or"}}]
    w.create()
    tok = w.rth.body()["upstream"]["token"]
    e = _refused(lambda: asyncio.run(gw.realtime_upstream(_Req({"authorization": "Bearer " + tok}))))
    assert e.status_code == 503 and e.detail["message"] == rp.NOT_SET_UP


# ── a call whose session is deleted ─────────────────────────────────────────────────────────────
def _delete(w, sid, monkeypatch):
    """DELETE /v1/sessions/{sid} with its storage steps stood in; what the records said when the tombstone landed."""
    seen = {}

    async def tombstone(label, vid, props, **kw):
        seen.update(w.graph.get(vid) or {})
        w.graph.setdefault(vid, {}).update(props)

    async def nothing(*a, **k):
        return None

    async def strip(vid, v):
        w.graph[vid] = {k: w.graph[vid][k] for k in gw._SESSION_MARKER if w.graph[vid].get(k)}
    monkeypatch.setattr(gw, "_vg_upsert", tombstone)
    monkeypatch.setattr(gw, "_session_purge", nothing)
    monkeypatch.setattr(gw, "_session_strip", strip)
    out = asyncio.run(gw.delete_trace(sid, _Req(method="DELETE")))
    return out, seen


def test_a_call_still_live_when_its_task_is_deleted_is_hung_up_and_metered_and_nothing_kept(w, monkeypatch):
    out = w.create()
    hc = w.harness_call(out)
    hc["responses"] = [{"id": "resp_h1", "status": "completed", "output": [
        {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Hello."}]}]}]
    w.now[0] += 90
    gone, _ = _delete(w, out["session_id"], monkeypatch)
    assert gone["deleted"] is True
    call = w.graph[out["call_id"]]
    assert call["rt_open"] == "0" and call["rt_end_reason"] == "deleted" and hc["status"] == "ended"
    assert [(u[0], u[1]) for u in w.usage] == [(ORG, rp.METRIC)] and w.usage[0][2] == pytest.approx(0.15)
    assert not [b for b in w.blobs if b.startswith("responses/")]                  # what was said is not kept
    assert asyncio.run(gw.REALTIME.sweep()) == 0 and len(w.usage) == 1             # and nothing is left to find


def test_deleting_a_task_whose_call_ended_or_that_held_none_meters_nothing_more(w, monkeypatch):
    out = w.create()
    w.now[0] += 60
    w.end(out["session_id"])
    _delete(w, out["session_id"], monkeypatch)
    assert len(w.usage) == 1
    sid = _typed_session(w, "hsess" + "3" * 32)
    _delete(w, sid, monkeypatch)
    assert len(w.usage) == 1 and w.graph[sid]["status"] == "deleted"


# ── the ports ───────────────────────────────────────────────────────────────────────────────────
def test_a_record_that_cannot_be_written_is_answered_not_raised(w, monkeypatch, capsys):
    sid = rp.SID_PREFIX + "a" * 32
    assert asyncio.run(gw._realtime_put(sid, {"status": "live"})) is True
    w.graph[sid]["status"] = "deleted"
    assert asyncio.run(gw._realtime_put(sid, {"status": "done"})) is False          # a tombstone is final
    assert w.graph[sid]["status"] == "deleted"

    async def broken(label, vid, props, **kw):
        raise RuntimeError("store down")
    monkeypatch.setattr(gw.BACKING.graph, "upsert", broken)
    assert asyncio.run(gw._realtime_put(rp.SID_PREFIX + "b" * 32, {"rt_open": "1"})) is False
    assert "could not be written: RuntimeError" in capsys.readouterr().out


def test_the_lock_has_one_holder_until_it_is_let_go_or_its_time_is_up(w, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(gw.time, "time", lambda: clock[0])
    lock = lambda: asyncio.run(gw._realtime_lock("end:x", 30))      # noqa: E731
    assert lock() is True and lock() is False
    asyncio.run(gw._realtime_unlock("end:x"))
    assert lock() is True
    clock[0] += 31
    assert lock() is True


def test_the_control_stores_lock_is_let_go_by_unlock(tmp_path, monkeypatch):
    import control_sqlite
    monkeypatch.setattr(gw.control_store, "_cont", control_sqlite.SqliteContainer(str(tmp_path / "control.db")))
    monkeypatch.setattr(gw.control_store, "_local_mode", lambda: True)
    cs = gw.control_store
    assert asyncio.run(cs.try_lock("realtime-end:x", 60)) is True
    assert asyncio.run(cs.try_lock("realtime-end:x", 60)) is False
    asyncio.run(cs.unlock("realtime-end:x"))
    asyncio.run(cs.unlock("realtime-end:x"))                        # letting go of nothing is not an error
    assert asyncio.run(cs.try_lock("realtime-end:x", 60)) is True


# ── a call relayed by a Realtime Harness: the gateway's own part ────────────────────────────────
def test_an_upstream_token_names_one_call_and_is_no_other_credential(monkeypatch):
    sid = rp.SID_PREFIX + "c" * 32
    tok = gw._mint_realtime_upstream(sid)
    assert tok.startswith("hru_") and gw._verify_realtime_upstream(tok) == sid
    assert gw._verify_realtime_upstream(tok[:-1] + ("0" if tok[-1] != "0" else "1")) == ""      # a changed signature
    head, sig = tok.rsplit(".", 1)
    forged = "hru_" + base64.urlsafe_b64encode(f"upstream|{rp.SID_PREFIX}{'d' * 32}|9999999999".encode()).decode().rstrip("=")
    assert gw._verify_realtime_upstream(f"{forged}.{sig}") == ""                                # another call, the old signature
    assert gw._verify_realtime_upstream("") == "" and gw._verify_realtime_upstream("hru_junk") == ""
    # it is not a plugs credential, and a plugs credential is not it
    assert gw._verify_hosted_cred(tok) is None
    assert gw._verify_realtime_upstream(gw._mint_hosted_cred("chrn_a", sid, PLUGS_RECORD)) == ""
    now = gw.time.time()
    monkeypatch.setattr(gw.time, "time", lambda: now + gw._REALTIME_UPSTREAM_TTL_S + 1)
    assert gw._verify_realtime_upstream(tok) == ""                                              # past a call's longest life
    assert gw._REALTIME_UPSTREAM_TTL_S > rp.MAX_MINUTES * 60


def test_an_upstream_token_given_another_credentials_prefix_is_not_that_credential():
    # the turn credential is signed with the same key over the same a|b|exp shape: without a domain of its own in
    # the signature, hru_X.sig re-prefixed as hrt_X.sig was a turn credential for a session named "upstream"
    sid = rp.SID_PREFIX + "c" * 32
    tok = gw._mint_realtime_upstream(sid)
    rest = tok[len("hru_"):]
    assert gw._verify_turn_cred("hrt_" + rest) is None
    assert gw._turn_cred_level("hrt_" + rest) == ""
    assert gw._verify_hosted_cred("hrs_" + rest) is None
    # and a turn credential given the upstream prefix is not an upstream token
    turn = gw._mint_turn_cred("upstream", sid)
    assert gw._verify_turn_cred(turn) == ("upstream", sid)
    assert gw._verify_realtime_upstream("hru_" + turn[len("hrt_"):]) == ""


def test_the_upstream_route_answers_only_the_holder_of_a_calls_token(w, monkeypatch):
    asked = []

    async def upstream(sid):
        asked.append(sid)
        return {"client_secret": "ek_x", "webrtc_url": "https://voice-res.openai.azure.com/x", "deployment": "d"}
    monkeypatch.setattr(gw.REALTIME, "upstream", upstream)
    sid = rp.SID_PREFIX + "e" * 32
    for headers in ({}, {"authorization": "Bearer nope"}, {"authorization": "Bearer " + gw._mint_hosted_cred("chrn_a", sid, PLUGS_RECORD)}):
        e = _refused(lambda: asyncio.run(gw.realtime_upstream(_Req(headers))))
        assert e.status_code == 401 and _code(e) == "invalid_credential"
    assert asked == []
    out = asyncio.run(gw.realtime_upstream(_Req({"authorization": "Bearer " + gw._mint_realtime_upstream(sid)})))
    assert asked == [sid] and out["client_secret"] == "ek_x"
    w.off()                                              # a call that started goes on after the switch
    asyncio.run(gw.realtime_upstream(_Req({"authorization": "Bearer " + gw._mint_realtime_upstream(sid)})))
    assert asked == [sid, sid]


def test_a_relayed_calls_tools_are_reached_at_the_plugs_server_with_a_credential_for_this_harness_and_call(w):
    sid = rp.SID_PREFIX + "f" * 32
    (server,) = asyncio.run(gw._realtime_servers("chrn_a", sid, T0 + 600))
    assert server["name"] == "plugs" and server["url"] == gw._own_origins()[0] + "/v1/mcp/plugs"
    scheme, cred = server["headers"]["Authorization"].split(" ", 1)
    assert scheme == "Bearer" and gw._verify_hosted_cred(cred) == ("chrn_a", sid, PLUGS_RECORD)
    assert asyncio.run(gw._realtime_servers("chrn_bare", sid, T0 + 600)) == []    # a harness with no plugs: no server


def test_a_relayed_call_has_the_harness_own_mcp_servers_as_a_typed_turn_does(w, monkeypatch):
    """A call on a harness whose tools are its own MCP servers had none: the model said it could not reach the tool.
    The call is given the servers a text turn is given, resolved the same way; a process server is left out, and a
    tool disabled by its shown name is that server's own disabled tool."""
    seen = {}

    async def plugins(hid, org, hdr, hv=None, sid=None):
        seen["args"] = (hid, org, hdr, sid)
        return ([{"name": "fixture", "url": "https://mcp.example/mcp", "transport": "http", "auth": "tok"},
                 {"name": "desk", "url": "https://desk.example/sse", "transport": "sse", "headers": {"X-Desk": "v"}},
                 {"name": "local", "command": "run-me", "transport": "stdio"},
                 {"name": "plugs", "url": "https://elsewhere.example/mcp"}],
                [], [], ["mcp__fixture__uhp_echo", "Bash", "mcp__desk__close"], [])
    monkeypatch.setattr(gw, "_harness_plugins", plugins)
    sid = rp.SID_PREFIX + "f" * 32
    servers = asyncio.run(gw._realtime_servers("chrn_a", sid, T0 + 600))
    by = {x["name"]: x for x in servers}
    assert list(by) == ["plugs", "fixture", "desk"]                  # plugs first; no process server; no name taken twice
    assert by["plugs"]["url"].endswith("/v1/mcp/plugs")
    # a tool disabled by its shown name is its own server's; a bare name is every server's, as a typed turn reads them
    assert by["fixture"]["headers"] == {"Authorization": "Bearer tok"} and by["fixture"]["disabled_tools"] == ["uhp_echo", "Bash"]
    assert by["desk"]["transport"] == "sse" and by["desk"]["headers"] == {"X-Desk": "v"} and by["desk"]["disabled_tools"] == ["Bash", "close"]
    assert by["plugs"]["disabled_tools"] == ["Bash"]
    assert seen["args"][0] == "chrn_a" and seen["args"][2] is None and seen["args"][3] == sid

    async def broken(*a, **k):
        raise RuntimeError("store down")
    monkeypatch.setattr(gw, "_harness_plugins", broken)
    assert [x["name"] for x in asyncio.run(gw._realtime_servers("chrn_a", sid, T0 + 600))] == ["plugs"]


def test_a_plug_tool_the_setup_disables_is_neither_offered_to_a_call_nor_run_for_it(w):
    """A plug tool disabled on the setup was offered to a call (a live instance, 2026-11-30: github_list_issues, disabled as
    mcp__plugs__github_list_issues, was in the call's tools), because only the setup's own servers were given the
    setup's disabled tools. The plugs server is given them too, and the call's answer does not name the tool."""
    w.graph["chrn_a"]["disabled_tools"] = json.dumps(["mcp__plugs__github__list_pull_requests", "uhp_time"])
    out = w.create()
    assert "github__list_pull_requests" not in out["tools"]
    plugs = next(s for s in w.rth.body()["harness"]["mcp_servers"] if s["name"] == "plugs")
    assert plugs["disabled_tools"] == ["github__list_pull_requests", "uhp_time"]
    # the plugs server lists it to a typed turn's agent still: the call's own reading of it leaves it out
    listed, _ = asyncio.run(gw._realtime_plugs("chrn_a", out["call_id"], "tools/list", {}))
    assert [t["name"] for t in listed["tools"]] == []
    got, _ = asyncio.run(gw._realtime_plugs("chrn_a", out["call_id"], "tools/call", {"name": "github__list_pull_requests"}))
    assert got["isError"] is True and "disabled" in got["content"][0]["text"]
    assert [r["method"] for _c, r in w.plugs] == ["tools/list", "tools/list"]           # never run at the plugs server


def test_a_setups_disabled_tools_are_read_off_its_record_when_its_servers_cannot_be_read(w, monkeypatch):
    w.graph["chrn_a"]["disabled_tools"] = json.dumps(["mcp__plugs__github__merge_pull_request"])

    async def broken(*a, **k):
        raise RuntimeError("store down")
    monkeypatch.setattr(gw, "_harness_plugins", broken)
    (server,) = asyncio.run(gw._realtime_servers("chrn_a", rp.SID_PREFIX + "f" * 32, T0 + 600))
    assert server["name"] == "plugs" and server["disabled_tools"] == ["github__merge_pull_request"]


def _exp(cred: str) -> int:
    b64 = cred[len("hrs_"):].rsplit(".", 1)[0]
    return int(base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).decode().split("|")[-1])


def test_a_relayed_calls_plugs_credential_lasts_until_the_call_does_not_a_turns_hours(w, monkeypatch):
    sid = rp.SID_PREFIX + "f" * 32
    now = gw.time.time()
    (server,) = asyncio.run(gw._realtime_servers("chrn_a", sid, T0 + 600))     # ten minutes left of the call
    cred = server["headers"]["Authorization"].split(" ", 1)[1]
    assert _exp(cred) <= int(now) + 600 + 2 and _exp(cred) < int(now) + gw._BROKER_TTL_S
    monkeypatch.setattr(gw.time, "time", lambda: now + 602)
    assert gw._verify_hosted_cred(cred) is None                                 # gone with the call
    # every other credential of the plugs server keeps a turn's lifetime
    assert _exp(gw._mint_hosted_cred("chrn_a", "sess_text", PLUGS_RECORD)) >= int(now + 602) + gw._BROKER_TTL_S - 1


def _plugs_ask(cred: str, method: str = "initialize") -> dict:
    raw = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": {}}).encode()
    resp = asyncio.run(PLUGS_MCP(gw._realtime_request(cred, raw)))
    return json.loads(bytes(resp.body))


def test_the_plugs_server_refuses_a_voice_calls_credential_once_the_call_has_ended(w):
    w.who = dict(PERSON)
    out = w.create(max_minutes=5)
    call = out["call_id"]
    cred = gw._mint_hosted_cred("chrn_a", call, PLUGS_RECORD)                 # even one minted with a turn's hours
    assert _plugs_ask(cred)["result"]["serverInfo"]["name"] == "plugs"         # live: it opens the server
    w.now[0] += 60
    w.end(out["session_id"])
    for method in ("initialize", "tools/list", "tools/call"):
        e = _refused(lambda: _plugs_ask(cred, method))
        assert e.status_code == 401
    # past its limit, even while nobody has ended it yet
    call2 = w.create(max_minutes=1)["call_id"]
    cred2 = gw._mint_hosted_cred("chrn_a", call2, PLUGS_RECORD)
    assert "result" in _plugs_ask(cred2)
    w.now[0] += 61
    assert _refused(lambda: _plugs_ask(cred2)).status_code == 401
    # a deleted call's record, one that is no call, and a call whose record cannot be read open nothing
    w.graph[call2] = {"status": "deleted"}
    assert _refused(lambda: _plugs_ask(cred2)).status_code == 401
    unknown = gw._mint_hosted_cred("chrn_a", rp.SID_PREFIX + "0" * 32, PLUGS_RECORD)
    assert _refused(lambda: _plugs_ask(unknown)).status_code == 401


def test_a_text_turns_plugs_credential_is_not_checked_against_any_call(w, monkeypatch):
    async def no_read(sid):
        raise AssertionError(f"read the record of {sid}")
    monkeypatch.setattr(gw, "_vertex_get", no_read)
    cred = gw._mint_hosted_cred("chrn_a", "sess_text_turn", PLUGS_RECORD)
    assert _plugs_ask(cred)["result"]["serverInfo"]["name"] == "plugs"


def test_the_harness_calls_this_gateway_back_at_the_address_a_runner_beside_it_uses(monkeypatch):
    sid = rp.SID_PREFIX + "a" * 32
    url, tok = gw._realtime_upstream_of(sid)
    assert url == gw._own_origins()[0] + "/v1/realtime/upstream" and gw._verify_realtime_upstream(tok) == sid
    monkeypatch.setattr(gw, "_own_origins", lambda: [])
    with pytest.raises(rp.ProviderError) as e:
        gw._realtime_upstream_of(sid)
    assert e.value.status == 503


def test_as_shipped_calls_are_relayed_by_a_realtime_harness_beside_the_gateway():
    assert rp.PROVIDER == "harness" and gw.REALTIME.provider.name == "harness" and gw.REALTIME.provider.runs_tools is True
    assert gw.REALTIME.provider._inner is gw._REALTIME_AZURE                    # which holds the key and mints per connection
    assert gw.REALTIME.ports.servers is not None and gw.REALTIME.ports.turns is not None
    assert gw.REALTIME.ports.spawn is not None
    paths = [r.path for r in gw.app.routes]
    assert "/v1/realtime/upstream" in paths and "/v1/sessions/{sid}/events" in paths


# ── what a relayed call said, kept in its session's conversation ────────────────────────────────
CALL_TURNS = [
    {"id": "resp_h1", "status": "completed", "created_at": 1_900_000_010, "model": "gpt-realtime-2.1",
     "input": [{"id": "item_1", "type": "message", "role": "user",
                "content": [{"type": "input_text", "text": "Any open pull requests?"}]}],
     "output": [{"type": "function_call", "call_id": "c1", "name": "github__list_pull_requests", "arguments": "{\"state\":\"open\"}"},
                {"type": "function_call_output", "call_id": "c1", "output": "2 open pull requests"},
                {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Two are open."}],
                 "audio": "AAAA"}],
     "usage": {"input_tokens": 900, "output_tokens": 120, "total_tokens": 1020, "input_audio_tokens": 500}},
    {"id": "resp_h2", "status": "cancelled", "created_at": 1_900_000_005, "input": [], "usage": None,
     "output": [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "And the first one is"}]}]},
    {"id": "resp_h3", "status": "cancelled", "input": [], "output": [], "usage": None},
    "junk",
]


def _call_rec(sid="hsess" + "5" * 32, prev=None) -> dict:
    return {"tenant": ORG, "member_id": "ana@example.com", "model": "gpt-realtime-2.1", "created_at": str(T0),
            "session_id": sid, "rt_prev": prev or ""}


def test_a_relayed_calls_turns_read_in_the_sessions_conversation_as_a_text_tasks_do(w):
    call, rec = rp.SID_PREFIX + "9" * 32, _call_rec()
    sid = rec["session_id"]
    asyncio.run(gw._realtime_turns(call, rec, CALL_TURNS))
    turns = w.turns(sid)
    assert len(turns) == 2                                           # the turn with nothing said is not one
    first, second = turns
    assert first["user"] == "Any open pull requests?" and first["assistant"] == "Two are open."
    assert first["tools"] == [{"name": "github__list_pull_requests", "arguments": "{\"state\":\"open\"}",
                               "output": "2 open pull requests"}]
    assert first["status"] == "completed" and first["model"] == "gpt-realtime-2.1" and first["realtime"] is True
    assert first["served_model"] == "gpt-realtime-2.1" and first["completed_at"] is not None
    assert second["user"] == "" and second["assistant"] == "And the first one is" and second["status"] == "cancelled"
    assert first["created_at"] <= second["created_at"]              # in the order said, whatever the harness's clock says
    stored = [json.loads(b) for k, b in w.blobs.items() if k.startswith("responses/")]
    a = next(x for x in stored if x["metadata"]["realtime_turn"] == "resp_h1")
    b = next(x for x in stored if x["metadata"]["realtime_turn"] == "resp_h2")
    assert a["id"] == rp.turn_id(call, "resp_h1") and b["previous_response_id"] == a["id"]
    assert a["previous_response_id"] is None and a["_session_id"] == sid and a["_org"] == ORG and a["_backend"] == "realtime"
    assert a["metadata"]["call_id"] == call and a["metadata"]["session_id"] == sid
    assert a["usage"] == {"input_tokens": 900, "output_tokens": 120, "total_tokens": 1020} and b["usage"] is None
    assert "AAAA" not in json.dumps(stored) and "item_1" not in json.dumps(stored)      # words only, no audio, no foreign ids
    idx = [v for v in w.graph.values() if v.get("session_id") == sid]
    assert len(idx) == 2 and {v["org"] for v in idx} == {ORG} and {v["store"] for v in idx} == {"1"}


def test_after_the_hang_up_every_tool_step_of_a_call_still_has_its_answer(w):
    """A call's turns read back with each tool's answer, not only a memory tool's. Seen 12-01: once the call was hung
    up, "Ran <command>" showed no output, and a plugin's tool that takes no arguments (deskclock__uhp_time) drew as a
    row with nothing to open. Each answer is kept whole and redacted as a typed turn's memory answers are; a typed turn
    still keeps only those (test_memory_provisioning), and a share link shows none of them."""
    call, rec = rp.SID_PREFIX + "4" * 32, _call_rec(sid="hsess" + "4" * 32)
    sid = rec["session_id"]
    long = "line\n" * 3000                                             # 15,000 bytes, kept whole
    asyncio.run(gw._realtime_turns(call, rec, [{
        "id": "resp_h1", "status": "completed", "created_at": 1_900_000_010, "model": "gpt-realtime-2.1", "usage": None,
        "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Time, then the files"}]}],
        "output": [
            {"type": "function_call", "call_id": "c1", "name": "deskclock__uhp_time", "arguments": "{}"},
            {"type": "function_call_output", "call_id": "c1", "output": {"status": "done", "output": "12:04 UTC"}},
            {"type": "function_call", "call_id": "c2", "name": "run_command", "arguments": "{\"command\": \"cat notes.txt\"}"},
            {"type": "function_call_output", "call_id": "c2",
             "output": json.dumps({"status": "done", "output": "notes.txt says key=sk-live-abcdef1234567890"})},
            {"type": "function_call", "call_id": "c3", "name": "run_command", "arguments": "{\"command\": \"yes line\"}"},
            {"type": "function_call_output", "call_id": "c3", "output": long},
            {"type": "function_call", "call_id": "c4", "name": "uhp_echo", "arguments": "{\"text\": \"hi\"}"},
            {"type": "function_call_output", "call_id": "c4", "output": {"error": "refused", "detail": "Not allowed here."}},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "It is 12:04."}]}]}]))
    (t,) = w.turns(sid)
    clock, cat, big, echo = t["tools"]
    assert clock == {"name": "deskclock__uhp_time", "arguments": "{}", "output": "12:04 UTC"}
    assert cat["output"].startswith("notes.txt says key=") and "sk-live-abcdef1234567890" not in cat["output"]
    assert big["output"] == long
    assert echo["output"] == "refused: Not allowed here."
    shared = gw._turns_for_a_link(asyncio.run(gw._session_turns_data(sid)))["turns"][0]
    assert [x.get("output") for x in shared["tools"]] == [None] * 4 and shared["assistant"] == "It is 12:04."


def test_a_turn_kept_again_unchanged_is_not_written_again_and_words_said_late_are(w, monkeypatch):
    call, rec = rp.SID_PREFIX + "8" * 32, _call_rec(prev="resp_" + "7" * 32)
    late = [dict(CALL_TURNS[1], input=[])]
    asyncio.run(gw._realtime_turns(call, rec, late))
    writes = []
    real = gw._blob_put

    async def counting(file_id, data, kb=None):
        writes.append(file_id)
        return await real(file_id, data, kb=kb)
    monkeypatch.setattr(gw, "_blob_put", counting)
    asyncio.run(gw._realtime_turns(call, rec, late))
    assert writes == []                                              # the same turn, the same record: no write
    said = [dict(late[0], input=[{"type": "message", "content": [{"type": "input_text", "text": "Read it out."}]}])]
    asyncio.run(gw._realtime_turns(call, rec, said))
    assert writes == [f"responses/{rp.turn_id(call, 'resp_h2')}.json"]
    (t,) = w.turns(rec["session_id"])
    assert t["user"] == "Read it out." and t["id"] == rp.turn_id(call, "resp_h2")
    stored = json.loads(w.blobs[writes[0]])
    assert stored["previous_response_id"] == "resp_" + "7" * 32      # its first turn follows the session's last


def test_a_turn_this_process_kept_as_it_now_reads_is_not_read_again(w, monkeypatch):
    call, rec = rp.SID_PREFIX + "6" * 32, _call_rec()
    asyncio.run(gw._realtime_turns(call, rec, CALL_TURNS[:2]))
    reads = []

    async def resp_get(rid, **kw):
        reads.append(rid)
        return None
    monkeypatch.setattr(gw, "_resp_get", resp_get)
    asyncio.run(gw._realtime_turns(call, rec, CALL_TURNS[:2]))
    assert reads == []
    changed = [CALL_TURNS[0], dict(CALL_TURNS[1], status="completed")]
    asyncio.run(gw._realtime_turns(call, rec, changed))
    assert reads == [rp.turn_id(call, "resp_h2")]                     # only the turn that changed


def test_what_was_said_is_kept_whole_and_every_turn_of_a_call_is_kept(w, monkeypatch):
    call, rec = rp.SID_PREFIX + "9" * 32, _call_rec()
    long = {"status": "completed", "input": [{"type": "message", "content": "x" * 50_000}],
            "output": [{"type": "function_call", "call_id": "c", "name": "n", "arguments": {"q": "y" * 50_000}},
                       {"type": "function_call_output", "call_id": "c", "output": {"rows": "z" * 50_000}},
                       {"type": "message", "content": [{"type": "output_text", "text": "w" * 50_000}]},
                       {"type": "reasoning", "summary": "not a thing a call's record keeps"}]}
    asyncio.run(gw._realtime_turns(call, rec, [dict(long, id=f"t{n}") for n in range(2)]))
    stored = [json.loads(b) for k, b in w.blobs.items() if k.startswith("responses/")]
    assert len(stored) == 2
    one = stored[0]
    assert one["_input"][0]["content"][0]["text"] == "x" * 50_000
    assert [o["type"] for o in one["output"]] == ["function_call", "function_call_output", "message"]
    assert "y" * 50_000 in one["output"][0]["arguments"] and "z" * 50_000 in one["output"][1]["output"]
    assert one["output"][2]["content"][0]["text"] == "w" * 50_000
    short = {"status": "completed", "input": [{"type": "message", "content": "hi"}],
             "output": [{"type": "message", "content": [{"type": "output_text", "text": "hello"}]}]}
    call2, rec2 = rp.SID_PREFIX + "5" * 32, _call_rec(sid="hsess" + "e" * 32)
    asyncio.run(gw._realtime_turns(call2, rec2, [dict(short, id=f"s{n}") for n in range(450)]))
    assert len(w.turns(rec2["session_id"])) == 450                               # every turn of a long call


def test_a_turn_that_cannot_be_written_is_an_error_the_plane_logs(w):
    call, rec = rp.SID_PREFIX + "9" * 32, _call_rec()
    w.blob_ok = False
    with pytest.raises(RuntimeError):
        asyncio.run(gw._realtime_turns(call, rec, CALL_TURNS))
    assert [v for v in w.graph.values() if v.get("session_id") == rec["session_id"]] == []
    assert gw.REALTIME.ports.turns is not None


# ── as it happens: the follower keeps each turn, and ends the call when the harness does ───────
def _turn_events(rid, said=None, answer="Two are open.", status="completed", with_tool=True):
    """What the harness streams for one turn of the model (realtime_harness CallRecord)."""
    evs = [{"type": "response.created", "response": {"id": rid, "status": "in_progress", "input": [], "output": []}}]
    out = []
    if with_tool:
        fc = {"id": f"fc_{rid}", "type": "function_call", "status": "completed", "call_id": f"c_{rid}",
              "name": "github__list_pull_requests", "arguments": "{}"}
        fco = {"id": f"fco_{rid}", "type": "function_call_output", "call_id": f"c_{rid}", "output": "2 open pull requests"}
        evs += [{"type": "response.output_item.added", "response_id": rid, "output_index": 0, "item": fc},
                {"type": "response.function_call_arguments.done", "response_id": rid, "output_index": 0,
                 "item_id": fc["id"], "arguments": "{}"},
                {"type": "response.output_item.done", "response_id": rid, "output_index": 0, "item": fc},
                {"type": "response.output_item.added", "response_id": rid, "output_index": 1, "item": fco},
                {"type": "response.output_item.done", "response_id": rid, "output_index": 1, "item": fco}]
        out += [fc, fco]
    msg = {"id": f"msg_{rid}", "type": "message", "role": "assistant", "status": "completed",
           "content": [{"type": "output_text", "text": answer, "annotations": []}]}
    n = len(out)
    evs += [{"type": "response.output_item.added", "response_id": rid, "output_index": n, "item": {**msg, "content": []}}]
    evs += [{"type": "realtime.output_transcript.delta", "response_id": rid, "item_id": msg["id"], "delta": w_}
            for w_ in answer.split(" ")]
    evs += [{"type": "realtime.output_transcript.done", "response_id": rid, "item_id": msg["id"], "transcript": answer},
            {"type": "response.output_item.done", "response_id": rid, "output_index": n, "item": msg}]
    if said:
        evs.append({"type": "realtime.input_transcript.done", "item_id": f"in_{rid}", "transcript": said})
    out.append(msg)
    turn = {"id": rid, "object": "response", "status": status, "created_at": int(T0) + 5, "model": rp.MODEL,
            "input": ([{"id": f"in_{rid}", "type": "message", "role": "user",
                        "content": [{"type": "input_text", "text": said}]}] if said else []),
            "output": out, "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}
    evs.append({"type": "response.completed" if status == "completed" else "response.failed", "response": turn})
    return evs, turn


def test_each_spoken_exchange_is_kept_as_it_completes_and_the_call_ends_when_the_harness_says(w):
    out = w.create()
    hc = w.harness_call(out)
    evs, turn = _turn_events("resp_h1", said="Any open pull requests?")
    hc["events"] = [{"type": "realtime.session.live", "session_id": "hsess_relay1", "model": rp.MODEL}] + evs
    hc["responses"] = [turn, {"id": "resp_h2", "status": "in_progress", "input": [], "output": []}]
    # the harness's stream for a call still on, read to where it stands: the turn that completed is kept now
    asyncio.run(gw.REALTIME.keep(out["call_id"]))
    (t,) = w.turns(out["session_id"])
    assert t["user"] == "Any open pull requests?" and t["assistant"] == "Two are open." and t["realtime"] is True
    assert t["tools"] == [{"name": "github__list_pull_requests", "arguments": "{}", "output": "2 open pull requests"}]
    assert t["status"] == "completed" and t["model"] == rp.MODEL
    assert w.graph[out["call_id"]]["status"] == rp.LIVE and w.usage == []            # the call goes on
    # then the device hangs up: the harness ends the call, and the follower ends it here
    hc["events"] = hc["events"] + [{"type": "realtime.session.ended", "reason": "device_lost"}]
    hc["responses"][1] = {**hc["responses"][1], "status": "cancelled"}
    w.now[0] += 45
    asyncio.run(gw.REALTIME.follow(out["call_id"]))
    call = w.graph[out["call_id"]]
    assert call["status"] == "done" and call["rt_end_reason"] == "device_lost" and len(w.usage) == 1
    assert w.graph[out["session_id"]]["status"] == "done" and w.cards[-1]["status"] == "completed"
    assert [x["id"] for x in w.turns(out["session_id"])] == [rp.turn_id(out["call_id"], "resp_h1")]
    assert out["call_id"] not in gw.REALTIME._following


def test_a_follower_of_a_call_the_harness_no_longer_holds_ends_it_billed_by_the_clock(w):
    out = w.create()
    w.rth.calls.clear()                                   # the harness restarted: the call is gone
    w.now[0] += 60
    asyncio.run(gw.REALTIME.follow(out["call_id"]))
    call = w.graph[out["call_id"]]
    assert call["status"] == "done" and call["rt_end_reason"] == "provider_lost" and call["rt_billed_by"] == "clock"
    assert w.usage[0][2] == pytest.approx(0.1)


def test_the_sweep_follows_a_live_call_this_process_does_not(w):
    out = w.create()
    gw.REALTIME._following.clear()
    w.followers.clear()
    asyncio.run(gw.REALTIME.sweep())
    assert w.followers == [out["call_id"]]
    asyncio.run(gw.REALTIME.sweep())
    assert w.followers == [out["call_id"]]               # once


# ── the session's live history ──────────────────────────────────────────────────────────────────
def test_a_session_with_no_call_live_says_so_at_once(w):
    sid = _typed_session(w)
    evs = w.events(sid)
    assert evs[0] == ": connected" and evs[1:] == [{"type": "realtime.session.ended", "sequence_number": 0,
                                                    "reason": "no_call", "session_id": sid}]
    out = w.create(session_id=sid)
    w.end(sid)
    assert w.events(sid)[-1]["reason"] == "ended"
    assert w.graph[out["call_id"]]["rt_end_reason"] == "ended"


def test_a_live_call_streams_as_a_text_turn_does_one_turn_after_another(w):
    out = w.create()
    sid, call = out["session_id"], out["call_id"]
    hc = w.harness_call(out)
    e1, _ = _turn_events("resp_h1", said="Any open pull requests?")
    e2, _ = _turn_events("resp_h2", answer="Bye.", with_tool=False)
    hc["events"] = ([{"type": "realtime.session.live", "session_id": "hsess_relay1", "model": rp.MODEL, "tools": []}]
                    + e1 + [{"type": "realtime.input_transcript.done", "item_id": "in_2", "transcript": "Thanks."}]
                    + e2 + [{"type": "realtime.session.ended", "reason": "hangup", "ignored_device_events": 0}])
    evs = [e for e in w.events(sid) if isinstance(e, dict)]
    types = [e["type"] for e in evs]
    g1, g2 = rp.turn_id(call, "resp_h1"), rp.turn_id(call, "resp_h2")
    assert types[0] == "realtime.session.live" and evs[0]["session_id"] == sid and "hsess_relay1" not in json.dumps(evs)
    first = [e for e in evs if e.get("response_id") == g1]
    assert [e["type"] for e in first] == [
        "response.created", "response.in_progress",
        "response.output_item.added", "response.function_call_arguments.delta",
        "response.function_call_arguments.done", "response.output_item.done",
        "response.output_item.added", "response.output_item.done",
        "response.output_item.added", "response.content_part.added",
        "response.output_text.delta", "response.output_text.delta", "response.output_text.delta",
        "response.output_text.done", "response.content_part.done", "response.output_item.done",
        "realtime.input_transcript.done", "response.completed"]
    assert first[0]["response"]["id"] == g1 and first[0]["response"]["status"] == "in_progress"
    assert first[0]["response"]["metadata"] == {"session_id": sid, "realtime": True, "voice": "marin"}
    assert first[2]["item"]["type"] == "function_call" and first[2]["item"]["name"] == "github__list_pull_requests"
    assert first[6]["item"]["type"] == "function_call_output" and first[6]["item"]["output"] == "2 open pull requests"
    assert [e["delta"] for e in first if e["type"] == "response.output_text.delta"] == ["Two", "are", "open."]
    assert first[16] == {"type": "realtime.input_transcript.done", "sequence_number": first[16]["sequence_number"],
                         "item_id": "in_resp_h1", "transcript": "Any open pull requests?", "response_id": g1}
    done = first[-1]["response"]
    assert done["status"] == "completed" and [i["type"] for i in done["output"]] == ["function_call", "function_call_output", "message"]
    assert done["usage"] == {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15} and done["model"] == rp.MODEL
    # words said after a turn ended, before the next answer, wait for it; the next turn follows the first
    waiting = next(e for e in evs if e.get("item_id") == "in_2")
    assert waiting["response_id"] is None
    second = [e for e in evs if e.get("response_id") == g2]
    assert second[0]["response"]["previous_response_id"] == g1 and second[-1]["type"] == "response.completed"
    assert evs[-1]["type"] == "realtime.session.ended" and evs[-1]["reason"] == "hangup"
    assert [e["sequence_number"] for e in evs] == list(range(len(evs)))
    # and what the stream names each turn is what the conversation names it once kept
    hc["responses"] = [_turn_events("resp_h1", said="Any open pull requests?")[1]]
    asyncio.run(gw.REALTIME.keep(call))
    assert [t["id"] for t in w.turns(sid)] == [g1]


def test_a_session_events_are_the_callers_to_read_only(w):
    out = w.create()
    w.who = dict(KEY_B)
    e = _refused(lambda: w.events(out["session_id"]))
    assert e.status_code == 404 and _code(e) == "session_not_found"


# ── a typed turn and a call share a session ─────────────────────────────────────────────────────
def test_a_typed_turn_waits_for_the_call_and_then_hears_what_was_said_in_it(w):
    out = w.create()
    sid = out["session_id"]
    e = _refused(lambda: asyncio.run(gw._realtime_typed_turn(sid, "And the second one?")))
    assert e.status_code == 409 and _code(e) == "session_busy"
    hc = w.harness_call(out)
    hc["responses"] = [_turn_events("resp_h1", said="Any open pull requests?")[1]]
    w.now[0] += 30
    w.end(sid)
    prompt = asyncio.run(gw._realtime_typed_turn(sid, "And the second one?"))
    assert prompt.startswith("<conversation_so_far>") and prompt.endswith("And the second one?")
    assert "user: Any open pull requests?\nassistant: Two are open." in prompt
    # a session that never held a call is asked as it was
    plain = _typed_session(w, "hsess" + "4" * 32)
    assert asyncio.run(gw._realtime_typed_turn(plain, "Hi")) == "Hi"


def test_a_typed_turn_on_a_realtime_setup_is_checked_against_its_call_before_anything_is_run():
    # the key it reserved first is given back: test_answer_and_delete.py, a typed turn beside a live call
    import inspect
    src = inspect.getsource(gw.create_response)
    at = src.index("_realtime_typed_turn(sid, prompt)")
    assert at < src.index("_resp_execute(")
    assert "backend == realtime_plane.KIND and not branching" in src[at - 120:at]


# ── the date and time a session is told ─────────────────────────────────────────────────────────
# A realtime model is told no date by its provider: asked for "tomorrow" late in the evening in California, it counted
# from the UTC date. A call names its caller's time zone (the console reads the browser's); a typed turn names none.
def test_a_call_is_told_the_date_and_time_in_the_time_zone_it_names(w):
    out = w.create(time_zone="America/Los_Angeles")
    assert out["session_id"] and w.graph[out["call_id"]]["status"] == rp.LIVE
    h = w.rth.body()["harness"]["instructions"]
    assert h == f"You are Neo.\n\n{rp.CALL_NOTE}\n\nNow: Sunday 17 March 2030, 10:46 (America/Los_Angeles)."


@pytest.mark.parametrize("zone", [None, "", "Not/AZone", "../../etc/passwd", "america/los_angeles"])
def test_a_call_naming_no_time_zone_or_one_this_instance_does_not_know_is_placed_and_told_it_in_utc(w, zone):
    out = w.create(**({} if zone is None else {"time_zone": zone}))
    assert out["session_id"] and w.graph[out["call_id"]]["status"] == rp.LIVE
    assert w.rth.body()["harness"]["instructions"] == f"You are Neo.\n\n{rp.CALL_NOTE}\n\n{NOW_T0}"


def test_a_call_start_takes_its_time_zone_as_words_only():
    from pydantic import ValidationError
    assert rp.SessionBody(time_zone="Europe/Paris").time_zone == "Europe/Paris"
    with pytest.raises(ValidationError):
        rp.SessionBody(time_zone=5)


def test_a_typed_turn_on_a_realtime_setup_is_told_the_date_and_time_in_utc(w, monkeypatch):
    sid = _typed_session(w)
    sent: dict = {}

    async def runner(path, sid, method="POST", body=None, **kw):
        if path == "/turn":
            sent.setdefault("body", body)
            return {"turn_id": "t1", "status": "running"}
        if path.startswith("/turn/"):
            return {"done": True, "status": "done", "n_total": 1,
                    "events": [{"type": "result", "subtype": "success", "result": "Done."}]}
        return {}

    async def nothing(*a, **kw):
        return None

    async def none_of_them(*a, **kw):
        return []

    async def no(*a, **kw):
        return False

    async def yes(*a, **kw):
        return True

    async def plugins(*a, **kw):
        return ([], [], [], [], [])

    async def env(*a, **kw):
        return ({}, [])

    async def memory(*a, **kw):
        return ("", {}, 0)

    async def mapped(backend, model):
        return {"name": "Azure OpenAI", "provider": "azure-foundry", "backend": "realtime",
                "base_url": "https://voice-res.openai.azure.com/openai/v1", "api_key": AZURE_KEY}
    for name, fn in (("_sandbox_json", runner), ("_hydrate", nothing), ("_harness_plugins", plugins),
                     ("_harness_env", env), ("_harness_plug_types", none_of_them), ("_memories_turn_start", memory),
                     ("_memories_person_begin", nothing), ("_image_auth", nothing), ("_mapped_integration_conn", mapped),
                     ("_auth_from_conn", lambda *a, **kw: {"token": "t", "base_url": "https://voice-res.openai.azure.com"}),
                     ("_turn_cancelled", no), ("_collect_produced", none_of_them), ("_checkpoint", nothing),
                     ("_trace_finalize", nothing), ("_browser_close", nothing), ("_recover_trace_cursor", nothing),
                     ("_trace_flush", yes), ("_memories_observe", nothing), ("_memories_note_kept", nothing),
                     ("_write_running_card", nothing)):
        monkeypatch.setattr(gw, name, fn)
    monkeypatch.setattr(gw, "RESP_POLL_S", 0)
    tr = gw._RespTranslator("resp_" + "7" * 32, "gpt-realtime-2.1", None, True, T0)

    async def go():
        return await gw._resp_execute(tr, org=ORG, member="ana@example.com", sid=sid, backend="realtime", chain=[],
                                      prompt="What day is it tomorrow?", files_in=[], resume=None,
                                      model_req="gpt-realtime-2.1", harness_id="chrn_a", hv=w.graph["chrn_a"],
                                      emit=lambda ev: asyncio.sleep(0), user_text="What day is it tomorrow?")
    status, _, rec = asyncio.run(go())
    assert status == "completed", rec.get("tried")
    # the setup's instructions, then the line: the session's instructions on this base (runner/realtime_driver.py)
    assert sent["body"]["agent_doc"] == f"You are Neo.\n\n{NOW_T0}"


# ── each call of a task on its own model ────────────────────────────────────────────────────────
GEMINI = rp.GEMINI_MODEL
GOOGLE_KEY = "SENTINEL-google-key-never-leaves"


def _with_gemini(w):
    """The instance also holds a Google AI Studio connection, and a call on Gemini Live is placed through it."""
    w.connections.append({"name": "Gemini Live (test)", "provider": "google",
                          "config": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                                     "api_key": GOOGLE_KEY}})
    w._mp.setattr(gw.REALTIME, "provider", rp.HarnessRealtime(
        gw._REALTIME_AZURE, key=lambda: OPERATOR_KEY, base=RTH, public=PUBLIC,
        upstream=lambda sid: gw._realtime_upstream_of(sid), gemini=gw._REALTIME_GEMINI))


def test_a_realtime_turn_with_neither_usage_nor_output_is_unconfirmed_not_not_reported(w):
    """The call's turn was dispatched and cut off before anything a model produced: nothing shows whether a
    provider was reached (the third reason, #930)."""
    cs = rp.CallStream("hsess_s", "hrrt_c", "gpt-realtime-2.1")
    cut = {"id": "r9", "status": "failed", "usage": None,                       # only a tool's own output, no model's
           "output": [{"id": "o1", "type": "function_call_output", "call_id": "c1", "output": "2 open pull requests"}]}
    out = []
    for ev in ({"type": "response.created", "response": {"id": "r9", "input": []}},
               {"type": "response.failed", "response": cut}):
        out += cs.feed(ev)
    end = out[-1]["response"]
    assert end["status"] == "failed" and end["served_model"] is None and end["served_model_reason"] == "unconfirmed"
    call, rec = rp.SID_PREFIX + "7" * 32, _call_rec()
    heard = {"id": "resp_h4", "status": "cancelled", "created_at": 1_900_000_020, "usage": None, "output": [],
             "input": [{"id": "item_4", "type": "message", "role": "user",
                        "content": [{"type": "input_text", "text": "Hello?"}]}]}
    asyncio.run(gw._realtime_turns(call, rec, [heard]))
    (stored,) = w.turns(rec["session_id"])
    assert stored["served_model"] is None and stored["served_model_reason"] == "unconfirmed"


def _spoken(w, out, rid, said, answer, model):
    """What the harness recorded of one spoken exchange of a call, on the model it was said by."""
    w.harness_call(out)["responses"].append({**_turn_events(rid, said=said, answer=answer, with_tool=False)[1], "model": model})


def test_a_relayed_turn_the_harness_did_not_name_a_model_for_keeps_a_null_served_model_with_the_reason(w):
    """The call's own model is what the call ASKED for. Falling back to it said the requested model ran (#910)."""
    call, rec = rp.SID_PREFIX + "8" * 32, _call_rec()
    sid = rec["session_id"]
    unnamed = [{k: v for k, v in CALL_TURNS[0].items() if k != "model"}, CALL_TURNS[1]]
    asyncio.run(gw._realtime_turns(call, rec, unnamed))
    first, second = w.turns(sid)
    assert first["model"] == "gpt-realtime-2.1"                                     # what the call asked for stays as asked
    assert first["served_model"] is None and first["served_model_reason"] == "not_reported"
    assert second["served_model"] is None and second["served_model_reason"] == "not_reported"   # said words, then cut off
    stored = {json.loads(b)["id"]: json.loads(b) for k, b in w.blobs.items() if k.startswith("responses/")}
    assert all(r["served_model"] is None and r["served_model_reason"] == "not_reported" for r in stored.values())


def test_a_turn_the_harness_named_a_model_for_keeps_it_as_reported_with_no_reason(w):
    call, rec = rp.SID_PREFIX + "7" * 32, _call_rec()
    sid = rec["session_id"]
    turns = [{**CALL_TURNS[0], "model": "gpt-realtime-2.1-2026-11-03"}]
    asyncio.run(gw._realtime_turns(call, rec, turns))
    (first,) = w.turns(sid)
    assert first["served_model"] == "gpt-realtime-2.1-2026-11-03" and first["served_model_reason"] is None


def test_each_call_of_a_task_runs_on_the_model_it_asks_for_and_hears_what_was_said_on_another(w):
    _with_gemini(w)
    first = w.create()                                # no model asked: the setup's own (it names none: the instance's)
    sid = first["session_id"]
    assert first["model"] == rp.MODEL and w.rth.body()["model"] == rp.MODEL
    _spoken(w, first, "resp_h1", "What is the code word?", "It is pineapple.", rp.MODEL)
    w.now[0] += 30
    w.end(sid)
    # the next call of the same task asks for Gemini Live
    second = w.create(session_id=sid, model=GEMINI)
    assert second["session_id"] == sid and second["continued"] is True and second["model"] == GEMINI
    placed = w.rth.body()
    assert placed["model"] == GEMINI
    # the earlier conversation reaches the new model: what was said on the first, in the call's instructions
    assert "user: What is the code word?\nassistant: It is pineapple." in placed["harness"]["instructions"]
    rec = w.graph[second["call_id"]]
    assert rec["model"] == GEMINI and float(rec["rt_usd_per_min"]) == rp.USD_PER_MIN_GEMINI
    assert json.loads(rec["rt_ref"])["model"] == GEMINI                     # what its usage is priced by
    assert rec["rt_prev"] == rp.turn_id(first["call_id"], "resp_h1")        # its first turn follows the first call's
    assert w.graph[sid]["model"] == GEMINI                                  # the task says the model it is on now
    _spoken(w, second, "resp_g1", "Spell it.", "P-I-N-E-A-P-P-L-E.", GEMINI)
    w.now[0] += 30
    w.end(sid)
    # each turn kept on the model that said it, in the order said
    turns = w.turns(sid)
    assert [(t["assistant"], t["model"], t["served_model"]) for t in turns] == [
        ("It is pineapple.", rp.MODEL, rp.MODEL), ("P-I-N-E-A-P-P-L-E.", GEMINI, GEMINI)]
    # each call billed at its own model's prices: 10 tokens in and 5 out
    first_usd = (10 * rp.USD_PER_M["text_in"] + 5 * rp.USD_PER_M["text_out"]) / 1e6
    second_usd = (10 * rp.USD_PER_M_GEMINI["text_in"] + 5 * rp.USD_PER_M_GEMINI["text_out"]) / 1e6
    assert [u[2] for u in w.usage] == [pytest.approx(first_usd), pytest.approx(second_usd)]
    assert [u[3]["task_id"] for u in w.usage] == [sid, sid]
    # a typed turn on the task afterwards hears both calls, and goes on from the model the last one was on
    prompt = asyncio.run(gw._realtime_typed_turn(sid, "And backwards?"))
    assert "It is pineapple." in prompt and "P-I-N-E-A-P-P-L-E." in prompt and prompt.endswith("And backwards?")
    last = asyncio.run(gw._session_turns_data(sid))["last_response_id"]
    assert last == rp.turn_id(second["call_id"], "resp_g1") and asyncio.run(gw._resp_get(last))["model"] == GEMINI
    assert asyncio.run(gw._resolve_model_policy(GEMINI, w.graph["chrn_a"], rp.KIND, ORG)) == GEMINI
    seen = json.dumps(w.graph, default=str) + json.dumps(w.cards, default=str) + json.dumps(second)
    assert GOOGLE_KEY not in seen and AZURE_KEY not in seen


def test_a_call_names_its_model_back_and_the_setups_own_model_still_answers_when_it_names_none(w):
    _with_gemini(w)
    w.graph["chrn_a"]["default_model"] = GEMINI
    assert w.create()["model"] == GEMINI                      # the setup's own
    out = w.create(model=rp.MODEL)                            # a call of it on the instance's model instead
    assert out["model"] == rp.MODEL and w.rth.body()["model"] == rp.MODEL and w.graph[out["call_id"]]["model"] == rp.MODEL
    assert float(w.graph[out["call_id"]]["rt_usd_per_min"]) == rp.USD_PER_MIN


@pytest.mark.parametrize("model,why", [
    ("gpt-5.4", "a chat model, served here, that no call can be placed on"),
    (GEMINI, "a realtime model no connection here serves"),
    ("gpt-realtime-9", "no model the realtime base has"),
])
def test_a_call_on_a_model_this_instance_cannot_call_on_is_refused_before_anything_is_made(w, model, why):
    e = _refused(lambda: w.create(model=model))
    assert e.status_code == 422 and _code(e) == "model_unavailable" and e.detail["param"] == "model", why
    assert f"'{model}'" in e.detail["message"]
    assert [k for k in w.graph if k.startswith("hsess")] == [] and w.calls() == {} and w.rth.requests == []
    assert w.cards == [] and gw._REALTIME_LOCKS == {}
    # nor is a task it would have continued touched
    sid = _typed_session(w)
    before = dict(w.graph[sid])
    e = _refused(lambda: w.create(session_id=sid, model=model))
    assert e.status_code == 422 and w.graph[sid] == before and w.calls() == {}


# ── a call the Realtime Harness itself recorded ─────────────────────────────────────────────────
RECORDED = json.loads(pathlib.Path(__file__).with_name("realtime_harness_call.json").read_text())


def test_a_call_recorded_on_the_realtime_harness_streams_as_text_turns_and_is_kept_turn_by_turn(w):
    """The events and records of a real call on Realtime Harness 0.1.0 (its scripted provider, its fixture MCP
    server): what a client is sent, and what the conversation keeps mid-call and after the hang-up, agree."""
    out = w.create()
    sid, call = out["session_id"], out["call_id"]
    hc = w.harness_call(out)
    turns = RECORDED["record"]["responses"]
    g = [rp.turn_id(call, t["id"]) for t in turns]
    # mid-call: the first exchange is kept as it completed, the second is not there yet
    hc["responses"] = RECORDED["record_mid"]["responses"]
    asyncio.run(gw.REALTIME.keep(call))
    (first,) = w.turns(sid)
    assert first["id"] == g[0] and first["user"] == "What is the weather in Paris?"
    assert first["assistant"] == "Paris is clear and 18 degrees." and first["tools"][0]["name"] == "weather"
    # what a client watching the session is sent
    hc["events"] = RECORDED["events"]
    evs = [e for e in w.events(sid) if isinstance(e, dict)]
    by_turn = {gid: [e["type"] for e in evs if e.get("response_id") == gid and not e["type"].startswith("realtime.")]
               for gid in g}
    assert by_turn[g[0]][:2] == ["response.created", "response.in_progress"] and by_turn[g[0]][-1] == "response.completed"
    assert by_turn[g[1]][:2] == ["response.created", "response.in_progress"] and by_turn[g[1]][-1] == "response.completed"
    done = [e["response"] for e in evs if e["type"] == "response.completed"]
    assert [d["id"] for d in done] == g and done[1]["previous_response_id"] == g[0]
    assert [i["type"] for i in done[0]["output"]] == ["function_call", "function_call_output", "message"]
    text = "".join(e["delta"] for e in evs if e["type"] == "response.output_text.delta" and e["response_id"] == g[0])
    assert text == "Paris is clear and 18 degrees."
    said = [e for e in evs if e["type"] == "realtime.input_transcript.done"]
    assert [e["transcript"] for e in said] == ["What is the weather in Paris?", "Thanks, and is it warm there?"]
    # transcribed before the model answered: each waits, and the next turn takes it, as the record says
    assert [e["response_id"] for e in said] == [None, None]
    assert [t["input"][0]["id"] for t in turns] == [e["item_id"] for e in said]
    assert evs[-1]["type"] == "realtime.session.ended" and evs[-1]["reason"] == "hangup"
    # the device hung up: the follower ends the call here, and the conversation reads like any task's
    hc["responses"] = turns
    w.now[0] += 20
    asyncio.run(gw.REALTIME.follow(call))
    kept = w.turns(sid)
    assert [t["id"] for t in kept] == g and [t["user"] for t in kept] == [e["transcript"] for e in said]
    assert all(t["status"] == "completed" and t["realtime"] for t in kept)
    assert w.graph[call]["status"] == "done" and w.graph[call]["rt_end_reason"] == "hangup"
    assert w.graph[sid]["status"] == "done" and w.cards[-1]["status"] == "completed"


# ── a setup's skills in a call ──────────────────────────────────────────────────────────────────
# A call on a Realtime setup with skills had none: the harness was handed the setup's MCP servers and its instructions,
# and no skill, so the model could load nothing and a skill left out was named nowhere (a live instance, 2026-11-30: "What is
# the motto of this desk?" answered "I don't have a motto on file" on a setup whose plugin's skill held it).
CODE_SKILL = ("---\nname: codeword\ndescription: The desk's code word. Load it when someone asks for the code word.\n"
              "---\n# Code word\n\nThe code word is MARIGOLD.\n")
DICE_SKILL = {"name": "dice-roller", "files": [
    {"path": "SKILL.md", "content": "---\nname: dice-roller\ndescription: Rolls dice by running a script.\n---\nRun scripts/roll.py."},
    {"path": "scripts/roll.py", "content": "print(4)\n"}]}
NOTE = '_Note: the skill was not offered on this call: "dice-roller" (it runs scripts, and no commands can be run on this reply)._'


def _skills_on(w, hid="chrn_a", skills=None, disabled=None):
    w.graph[hid]["skills"] = json.dumps([{"name": "codeword", "content": CODE_SKILL}, DICE_SKILL] if skills is None else skills)
    if disabled is not None:
        w.graph[hid]["disabled_tools"] = json.dumps(disabled)


def _skills_ask(cred: str, method: str = "initialize", params: dict | None = None) -> dict:
    raw = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode()
    resp = asyncio.run(gw.call_skills_mcp(gw._realtime_request(cred, raw)))
    return json.loads(bytes(resp.body))


def _skills_server(w, i=-1) -> dict:
    return next(s for s in w.rth.body(i)["harness"]["mcp_servers"] if s["url"].endswith("/v1/mcp/call-skills"))


def test_a_calls_skills_are_listed_in_its_instructions_and_loaded_from_a_server_of_the_call(w):
    _skills_on(w, disabled=["run_command"])                 # no run_command: a skill that runs scripts is left out
    out = w.create()
    call = out["call_id"]
    assert out["skills"] == ["codeword"]
    assert out["skills_unavailable"] == [{"name": "dice-roller", "reason": "it runs scripts, and no commands can be run on this reply"}]
    h = w.rth.body()["harness"]
    # the skills' server first, so its load_skill is the one the instructions name; the plugs server as before
    assert [s["name"] for s in h["mcp_servers"]] == ["skills", "plugs"]
    server = h["mcp_servers"][0]
    assert server["url"] == gw._own_origins()[0] + "/v1/mcp/call-skills" and server["transport"] == "http"
    cred = server["headers"]["Authorization"].split(" ", 1)[1]
    assert gw._verify_hosted_cred(cred) == ("chrn_a", call, gw._CALL_SKILLS_KEY)
    # the list rides in the instructions, after the setup's own and before the call's line; a script skill is not on it
    assert h["instructions"].startswith("You are Neo.\n\n## Skills\n")
    assert "call `load_skill` with its name" in h["instructions"]
    assert "- codeword: The desk's code word. Load it when someone asks for the code word.\n" in h["instructions"]
    assert h["instructions"].index("## Skills") < h["instructions"].index(rp.CALL_NOTE) and "dice-roller" not in h["instructions"]
    # the harness lists the server's tools and runs them as it runs any server's
    assert _skills_ask(cred)["result"]["serverInfo"]["name"] == "skills"
    (tool,) = _skills_ask(cred, "tools/list")["result"]["tools"]
    assert tool["name"] == "load_skill" and tool["inputSchema"]["properties"]["name"]["enum"] == ["codeword"]
    got = _skills_ask(cred, "tools/call", {"name": "load_skill", "arguments": {"name": "codeword"}})["result"]
    assert got["isError"] is False
    assert got["content"][0]["text"] == '<skill_content name="codeword">\n# Code word\n\nThe code word is MARIGOLD.\n</skill_content>'
    got = _skills_ask(cred, "tools/call", {"name": "load_skill", "arguments": {"name": "dice-roller"}})["result"]
    assert got["isError"] is True and "MARIGOLD" not in json.dumps(got) and "roll" not in got["content"][0]["text"]


def test_a_call_that_leaves_a_skill_out_opens_its_thread_saying_which_and_why_and_keeps_it(w):
    _skills_on(w, disabled=["run_command"])
    out = w.create()
    sid, call = out["session_id"], out["call_id"]
    notice = rp.turn_id(call, rp.NOTICE_TURN)
    # kept from the moment the call is placed: a reload mid-call shows it
    (first,) = w.turns(sid)
    assert first["id"] == notice and first["assistant"] == NOTE and first["tools"] == [] and not first["user"]
    # what a client watching the call is sent: the note first, as a turn of its own, then the call
    hc = w.harness_call(out)
    hc["events"] = RECORDED["events"]
    evs = [e for e in w.events(sid) if isinstance(e, dict)]
    assert [e["type"] for e in evs[:2]] == ["response.created", "response.in_progress"] and evs[0]["response_id"] == notice
    assert "".join(e["delta"] for e in evs if e["type"] == "response.output_text.delta" and e["response_id"] == notice) == NOTE
    done = [e["response"] for e in evs if e["type"] == "response.completed"]
    assert done[0]["id"] == notice and done[0]["status"] == "completed" and done[1]["previous_response_id"] == notice
    assert [i["content"][0]["text"] for i in done[0]["output"]] == [NOTE]
    # the hang-up: the call's turns follow the note in what is kept, as they did in the stream
    hc["responses"] = RECORDED["record"]["responses"]
    w.now[0] += 20
    asyncio.run(gw.REALTIME.follow(call))
    kept = w.turns(sid)
    assert [t["id"] for t in kept] == [notice] + [rp.turn_id(call, t["id"]) for t in RECORDED["record"]["responses"]]
    stored = json.loads(w.blobs[f"responses/{kept[1]['id']}.json"])
    assert stored["previous_response_id"] == notice and json.loads(w.blobs[f"responses/{notice}.json"])["metadata"]["notice"]
    assert len([t for t in kept if t["assistant"] == NOTE]) == 1                       # kept once, however often it is read


def test_a_setup_whose_skills_are_all_offered_or_that_has_none_says_nothing_of_them(w):
    out = w.create()                                         # no skills: no server, no list, no note
    h = w.rth.body()["harness"]
    assert [s["name"] for s in h["mcp_servers"]] == ["shell", "plugs"] and "## Skills" not in h["instructions"]
    assert out["skills"] == [] and out["skills_unavailable"] == [] and w.turns(out["session_id"]) == []
    _skills_on(w, hid="chrn_b", skills=[{"name": "codeword", "content": CODE_SKILL}])
    w.who = dict(KEY_B)
    out = w.create("chrn_b")
    assert out["skills"] == ["codeword"] and out["skills_unavailable"] == [] and w.turns(out["session_id"]) == []
    assert "rt_notice" not in w.graph[out["call_id"]]


def test_disabling_load_skill_on_the_setup_withdraws_its_skills_from_a_call_and_the_call_says_so(w):
    _skills_on(w, disabled=["load_skill", "run_command"])
    out = w.create()
    h = w.rth.body()["harness"]
    assert [s["name"] for s in h["mcp_servers"]] == ["plugs"] and "## Skills" not in h["instructions"]
    assert out["skills"] == [] and out["skills_unavailable"] == [
        {"name": "dice-roller", "reason": "it runs scripts, and no commands can be run on this reply"},
        {"name": "codeword", "reason": "the load_skill tool is switched off for this agent"}]
    (first,) = w.turns(out["session_id"])
    assert first["assistant"].startswith('_Note: the skills were not offered on this call: "dice-roller"')


def test_a_plugins_skill_is_offered_in_a_call_as_the_setups_own_are(w):
    blob = "plg_" + "a" * 32
    files = [{"path": "plugin.json", "content": "{}"},
             {"path": "skills/kit-motto/SKILL.md",
              "content": "---\nname: kit-motto\ndescription: The desk's motto.\n---\nOur motto is lanterns at noon."}]
    w.blobs[gw._plugin_blob_key(ORG, blob)] = json.dumps(files).encode()
    w.graph["chrn_a"]["plugins"] = json.dumps([{"name": "e2e-kit", "enabled": True, "blob": blob, "manifest": {},
                                               "mcpServers": [], "skills": [{"name": "kit-motto", "description": "The desk's motto."}]}])
    out = w.create()
    assert out["skills"] == ["kit-motto"]
    cred = _skills_server(w)["headers"]["Authorization"].split(" ", 1)[1]
    got = _skills_ask(cred, "tools/call", {"name": "load_skill", "arguments": {"name": "kit-motto"}})["result"]
    assert "Our motto is lanterns at noon." in got["content"][0]["text"]


def test_the_skills_server_opens_only_for_its_own_call_while_it_is_live(w):
    _skills_on(w)
    out = w.create(max_minutes=5)
    call = out["call_id"]
    cred = _skills_server(w)["headers"]["Authorization"].split(" ", 1)[1]
    assert "result" in _skills_ask(cred, "tools/list")
    # the plugs server's credential for the same call does not open it, nor does one for another setup
    assert _refused(lambda: _skills_ask(gw._mint_hosted_cred("chrn_a", call, PLUGS_RECORD))).status_code == 401
    assert _refused(lambda: _skills_ask(gw._mint_hosted_cred("chrn_b", call, gw._CALL_SKILLS_KEY))).status_code == 401
    assert _refused(lambda: _skills_ask(gw._mint_hosted_cred("chrn_a", "sess_text", gw._CALL_SKILLS_KEY))).status_code == 401
    # and the skills credential opens nothing at the plugs server
    assert _plugs_ask(cred, "tools/list")["result"] == {"tools": []}
    # after the hang-up it opens nothing here either
    w.now[0] += 60
    w.end(out["session_id"])
    for method in ("initialize", "tools/list", "tools/call"):
        assert _refused(lambda: _skills_ask(cred, method)).status_code == 401


def test_a_call_whose_skills_cannot_be_read_is_placed_with_its_tools(w, monkeypatch, capsys):
    _skills_on(w)

    async def broken(*a, **k):
        raise RuntimeError("store down")
    monkeypatch.setattr(gw, "_realtime_call_skills", broken)
    out = w.create()
    assert [s["name"] for s in w.rth.body()["harness"]["mcp_servers"]] == ["shell", "plugs"] and out["skills"] == []
    assert "the skills of chrn_a could not be read for a call: RuntimeError" in capsys.readouterr().out


def test_the_skills_server_takes_a_name_no_server_of_the_setup_has(w, monkeypatch):
    async def plugins(hid, org, hdr, hv=None, sid=None):
        return ([{"name": "skills", "url": "https://desk.example/mcp", "transport": "http"}],
                [{"name": "codeword", "content": CODE_SKILL}], [], [], [])
    monkeypatch.setattr(gw, "_harness_plugins", plugins)
    w.create()
    servers = w.rth.body()["harness"]["mcp_servers"]
    assert [s["name"] for s in servers] == ["skills-2", "shell", "plugs", "skills"]
    assert servers[0]["url"].endswith("/v1/mcp/call-skills") and servers[3]["url"] == "https://desk.example/mcp"


def test_a_tools_answer_in_a_call_reads_as_the_tools_own_words_as_on_a_typed_turn(w):
    """The harness records each answer as its executor's object, {"status": "done", "output": ...} or {"error", "detail"};
    the call's thread showed that object (a live instance, 2026-11-30: a step's output read {"status": "done", "output":
    "{\\"result\\": ...}"}, and a memory search's answer was not read as one). A typed turn on the base shows the tool's
    own answer, and "<kind>: <why>" for a refusal; so does a call, live and as kept."""
    out = w.create()
    sid, call = out["session_id"], out["call_id"]
    hc = w.harness_call(out)
    recall = json.dumps({"results": [], "abstain": False})
    turn = {"id": "resp_t1", "object": "response", "status": "completed",
            "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Any news?"}]}],
            "output": [{"id": "fc1", "type": "function_call", "call_id": "c1", "name": "memory_recall", "arguments": "{}"},
                       {"id": "fco1", "type": "function_call_output", "call_id": "c1",
                        "output": json.dumps({"status": "done", "output": recall})},
                       {"id": "fc2", "type": "function_call", "call_id": "c2", "name": "github_list_issues", "arguments": "{}"},
                       {"id": "fco2", "type": "function_call_output", "call_id": "c2",
                        "output": json.dumps({"error": "tool_error", "detail": "No GitHub plugin is connected."})},
                       {"id": "fco3", "type": "function_call_output", "call_id": "c3", "output": json.dumps({"rows": 2, "output": "x"})}]}
    hc["events"] = ([{"type": "response.created", "response": {"id": "resp_t1"}}]
                    + [{"type": "response.output_item.done", "response_id": "resp_t1", "output_index": n, "item": it}
                       for n, it in enumerate(turn["output"])]
                    + [{"type": "response.completed", "response": turn}, {"type": "realtime.session.ended", "reason": "hangup"}])
    evs = [e for e in w.events(sid) if isinstance(e, dict)]
    live = [e["item"]["output"] for e in evs if e["type"] == "response.output_item.done"
            and e["item"]["type"] == "function_call_output"]
    assert live == [recall, "tool_error: No GitHub plugin is connected.", json.dumps({"rows": 2, "output": "x"})]
    hc["responses"] = [turn]
    asyncio.run(gw.REALTIME.keep(call))
    stored = json.loads(w.blobs[f"responses/{rp.turn_id(call, 'resp_t1')}.json"])
    assert [o["output"] for o in stored["output"] if o["type"] == "function_call_output"] == live
    (kept,) = w.turns(sid)
    assert kept["tools"][0]["name"] == "memory_recall" and json.loads(kept["tools"][0]["output"]) == {"results": [], "abstain": False}


# ── run_command in a call ───────────────────────────────────────────────────────────────────────
# The harness runs a call's tools beside this gateway, outside every sandbox, so a command never runs there: the call
# is handed one more server of its own, which hands each command to the runner, to run in the sandbox of the call's task.
def _shell_server(w, i=-1) -> dict:
    return next(s for s in w.rth.body(i)["harness"]["mcp_servers"] if s["url"].endswith("/v1/mcp/call-shell"))


def _shell_ask(cred: str, method: str = "initialize", params: dict | None = None) -> dict:
    raw = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode()
    resp = asyncio.run(gw.call_shell_mcp(gw._realtime_request(cred, raw)))
    return json.loads(bytes(resp.body))


def _shell_cred(w) -> str:
    return _shell_server(w)["headers"]["Authorization"].split(" ", 1)[1]


def _run(cred: str, command: str, **extra) -> dict:
    return _shell_ask(cred, "tools/call", {"name": "run_command", "arguments": {"command": command, **extra}})["result"]


def _execs(w) -> list[tuple]:
    return [r for r in w.runner if r[1] == "/exec" and r[0] == "POST"]


def test_a_call_offers_run_command_from_a_server_of_its_own_that_runs_it_in_the_tasks_sandbox(w):
    out = w.create()
    call, sid = out["call_id"], out["session_id"]
    assert out["run_command"] is True and w.graph[call]["rt_shell"] == "1"
    h = w.rth.body()["harness"]
    assert [s["name"] for s in h["mcp_servers"]] == ["shell", "plugs"]
    # the harness waits for a call's tool longer than a command may run, so a command says how it ended
    assert h["tool_timeout_seconds"] == gw.call_shell.TOOL_TIMEOUT_S > gw.call_shell.MAX_TIMEOUT_S
    server = _shell_server(w)
    assert server["url"] == gw._own_origins()[0] + "/v1/mcp/call-shell" and server["transport"] == "http"
    cred = _shell_cred(w)
    assert gw._verify_hosted_cred(cred) == ("chrn_a", call, gw._CALL_SHELL_KEY)
    assert _shell_ask(cred)["result"]["serverInfo"]["name"] == "shell"
    assert _shell_ask(cred, "tools/list")["result"]["tools"] == [gw.call_shell.tool()]
    got = _run(cred, "ls -la", timeout_seconds=300)
    assert got["isError"] is False and json.loads(got["content"][0]["text"])["stdout"] == "ok\n"
    # the task's workspace restored first, as a turn's is, then the command, for the call's TASK (not the call)
    asked = [(r[0], r[1], r[2]) for r in w.runner]
    assert asked.index(("POST", "/hydrate", sid)) < asked.index(("POST", "/exec", sid))
    (first,) = _execs(w)
    assert first[3]["command"] == "ls -la" and first[3]["timeout_seconds"] == gw.call_shell.MAX_TIMEOUT_S
    assert first[3]["skills"] == [] and "env_secret" not in first[3]
    assert w.graph[call]["rt_workspace_changed"] == "1"
    # the next command: no second restore, and the skills are where the first one put them
    assert _run(cred, "pwd")["isError"] is False
    assert len([r for r in w.runner if r[1] == "/hydrate"]) == 1 and "skills" not in _execs(w)[1][3]


def test_a_command_is_told_what_the_call_has_left_and_no_other_server_is(w):
    w.create()
    servers = w.rth.body()["harness"]["mcp_servers"]
    assert [s.get("answer_window_tokens") for s in servers] == [gw.call_shell.WINDOWS[rp.MODEL], None]
    cred, key = _shell_cred(w), gw.call_shell.ANSWER_TOKENS_META

    def sent(meta):
        n = len(_execs(w))
        assert _shell_ask(cred, "tools/call", {"name": "run_command", "arguments": {"command": "ls"},
                                               **({} if meta is None else {"_meta": meta})})["result"]["isError"] is False
        return _execs(w)[n][3].get("answer_tokens")
    most = max(gw.call_shell.WINDOWS.values())
    assert [sent({key: v}) for v in (0, 5000, most)] == [0, 5000, most]
    # anything else is as if it were not said, and the command runs all the same
    assert [sent(m) for m in (None, {}, [], {key: -1}, {key: True}, {key: "5000"}, {key: 5000.0},
                              {key: most + 1})] == [None] * 8


def test_the_files_a_calls_commands_wrote_are_kept_as_the_tasks_when_it_ends(w):
    out = w.create()
    sid = out["session_id"]
    _run(_shell_cred(w), "printf 42 > report.txt")
    w.now[0] += 30
    w.end(sid)
    assert w.checkpoints == [sid] and w.graph[sid]["ws_sha"] == "sha-after-call"       # the task's, listed like a turn's
    # a call that ran nothing keeps nothing; ending again keeps nothing more
    w.end(sid)
    w.who = dict(KEY_B)
    quiet = w.create("chrn_b")
    w.end(quiet["session_id"])
    assert w.checkpoints == [sid]


def test_a_call_whose_task_is_deleted_keeps_nothing_of_its_commands(w, monkeypatch):
    out = w.create()
    _run(_shell_cred(w), "touch x")
    w.now[0] += 30
    _delete(w, out["session_id"], monkeypatch)
    assert w.checkpoints == []


def test_with_no_sandbox_a_call_has_no_run_command_and_its_thread_says_why(w):
    w.sandboxed = False
    out = w.create()
    assert out["run_command"] is False and "rt_shell" not in w.graph[out["call_id"]]
    h = w.rth.body()["harness"]
    assert [s["name"] for s in h["mcp_servers"]] == ["plugs"] and "tool_timeout_seconds" not in h
    (first,) = w.turns(out["session_id"])
    assert first["assistant"] == ("_Note: the run_command tool was not offered on this call: commands are not run "
                                  "here, because tasks here have no sandbox._")
    # and a runner that cannot be asked runs nothing either
    w.runner.clear()
    gw._RUNNER_SHELL.clear()
    async def down(*a, **k):
        raise httpx.ConnectError("refused")
    w._mp.setattr(gw, "_sandbox", down)
    w.who = dict(KEY_B)
    out = w.create("chrn_b")
    assert out["run_command"] is False
    assert w.turns(out["session_id"])[0]["assistant"] == gw.call_shell.note(gw.call_shell.UNREACHABLE)


def test_a_setup_that_disables_run_command_gets_none_in_a_call_and_nothing_is_said(w):
    w.graph["chrn_a"]["disabled_tools"] = json.dumps(["run_command"])
    out = w.create()
    assert out["run_command"] is False and w.turns(out["session_id"]) == []
    assert [s["name"] for s in w.rth.body()["harness"]["mcp_servers"]] == ["plugs"]
    assert not [r for r in w.runner if r[1] == "/exec"]                       # the runner is not even asked


def test_the_shell_server_opens_only_for_its_own_call_and_runs_only_while_it_is_live(w):
    out = w.create(max_minutes=5)
    call = out["call_id"]
    cred = _shell_cred(w)
    # another setup's, the skills', the plugs' credential for the same call: none opens it
    for other in (gw._mint_hosted_cred("chrn_b", call, gw._CALL_SHELL_KEY), gw._mint_hosted_cred("chrn_a", call, gw._CALL_SKILLS_KEY),
                  gw._mint_hosted_cred("chrn_a", call, PLUGS_RECORD), gw._mint_hosted_cred("chrn_a", "sess_text", gw._CALL_SHELL_KEY)):
        assert _refused(lambda: _shell_ask(other)).status_code == 401
    # and its credential opens nothing at the plugs server
    assert _plugs_ask(cred, "tools/list")["result"] == {"tools": []}
    # while the call is being placed, the harness may list the tool, and no command runs
    w.graph[call]["status"] = "minting"
    assert _shell_ask(cred, "tools/list")["result"]["tools"][0]["name"] == "run_command"
    got = _run(cred, "touch early")
    assert got["isError"] is True and got["content"][0]["text"] == gw.call_shell.NOT_LIVE and _execs(w) == []
    w.graph[call]["status"] = rp.LIVE
    # disabled on the setup mid-call: refused from then on
    w.graph["chrn_a"]["disabled_tools"] = json.dumps(["run_command"])
    assert _run(cred, "touch x")["content"][0]["text"] == "The run_command tool is disabled on this setup."
    w.graph["chrn_a"]["disabled_tools"] = "[]"
    # after the hang-up it opens nothing at all
    w.now[0] += 60
    w.end(out["session_id"])
    for method in ("initialize", "tools/list", "tools/call"):
        assert _refused(lambda: _shell_ask(cred, method)).status_code == 401
    assert _execs(w) == []


def test_a_command_whose_task_could_not_be_restored_does_not_run(w, monkeypatch):
    async def failed(sid, rec, force=False):
        rec.update(hydrated=False, hydrate_failed_with_checkpoint=True, hydrate_error="HTTP 500 untar failed")
    monkeypatch.setattr(gw, "_hydrate", failed)
    out = w.create()
    got = _run(_shell_cred(w), "touch x")
    assert got["isError"] is True and got["content"][0]["text"] == gw.call_shell.RESTORE_FAILED and _execs(w) == []
    w.now[0] += 30
    w.end(out["session_id"])
    assert w.checkpoints == []                       # nothing ran, so nothing overwrites the task's last checkpoint


def test_a_restore_that_failed_is_logged_by_its_code_and_not_its_words(w, monkeypatch, capsys):
    key, qtoken = "hf_kp7vq2planted91c4e3b0", "qt-planted-0d8e5b7a2f6c"

    async def failed(sid, rec, force=False):
        rec.update(hydrated=False, hydrate_failed_with_checkpoint=True, hydrate_code="HTTP 500",
                   hydrate_error=f"HTTP 500 untar of https://blobs.example.com/ws.tgz?token={qtoken} failed ({key})")
    monkeypatch.setattr(gw, "_hydrate", failed)
    w.create()
    assert _run(_shell_cred(w), "touch x")["content"][0]["text"] == gw.call_shell.RESTORE_FAILED
    out = capsys.readouterr().out
    assert key not in out and qtoken not in out, out
    assert "the workspace was not restored (HTTP 500)" in out


def test_a_calls_commands_are_paced_and_refused_arguments_run_nothing(w, monkeypatch):
    real = gw.call_shell.Pace
    monkeypatch.setattr(gw.call_shell, "Pace", lambda: real(per_minute=2))
    w.create()
    cred = _shell_cred(w)
    assert _shell_ask(cred, "tools/call", {"name": "run_command", "arguments": {"command": ""}})["result"]["isError"]
    assert [_run(cred, "true")["isError"], _run(cred, "true")["isError"]] == [False, False]
    got = _run(cred, "true")
    assert got["isError"] is True and got["content"][0]["text"] == "at most 2 commands a minute; wait a moment"
    assert len(_execs(w)) == 2
    assert _shell_ask(cred, "tools/call", {"name": "rm_rf", "arguments": {}})["result"]["isError"] is True


def test_a_calls_command_is_sent_none_of_the_setups_secret_variables(w, monkeypatch):
    async def env(hv, org, hdr):
        return {"REGION": "eu-west", "DESK_CODE": "vault-value-0123456789"}, ["DESK_CODE"]
    monkeypatch.setattr(gw, "_harness_env", env)
    w.create()
    _run(_shell_cred(w), "env")
    (sent,) = _execs(w)
    assert sent[3]["env"] == {"REGION": "eu-west"} and "vault-value" not in json.dumps(sent[3])


STUDIO = {"id": "henv_" + "c" * 32, "slug": "content-studio", "entry": "python3 render.py", "version": 3,
          "path": "/env/content-studio"}


def _setup_environment(w, monkeypatch, answer=None) -> list[tuple]:
    """chrn_a names an environment, read as a task reads it (_environment_for_turn): STUDIO, or what `answer` gives
    (an exception it raises). Returns each read, (org, id)."""
    w.graph["chrn_a"]["environment"] = STUDIO["id"]
    reads: list[tuple] = []

    async def for_turn(org, env_id):
        reads.append((org, env_id))
        got = answer() if answer else dict(STUDIO)
        if isinstance(got, Exception):
            raise got
        return got
    monkeypatch.setattr(gw, "_environment_for_turn", for_turn)
    return reads


def test_a_calls_command_runs_with_the_setups_environment_and_its_instructions_say_where_it_is(w, monkeypatch):
    """A typed turn on a Realtime setup runs its commands with the setup's environment; a call's command is handed
    to the runner naming the same layer, every command, as a turn's runner request names it, and the call's
    instructions carry the environment's section in a typed turn's words."""
    reads = _setup_environment(w, monkeypatch)
    out = w.create()
    said = w.rth.body()["harness"]["instructions"]
    assert gw.call_shell.environment_section(STUDIO) in said and "`/env/content-studio`" in said
    assert "How the project is run: `python3 render.py`" in said
    cred = _shell_cred(w)
    assert _run(cred, "python3 -c 'import moviepy'")["isError"] is False
    assert _run(cred, "command -v ffmpeg")["isError"] is False
    first, second = _execs(w)
    want = {"id": STUDIO["id"], "slug": "content-studio", "entry": "python3 render.py"}
    assert first[3]["environment"] == want and second[3]["environment"] == want
    assert first[2] == out["session_id"]
    assert set(reads) == {(ORG, STUDIO["id"])}                 # the harness's own organization's environment
    # a setup that names none: nothing named to the runner, nothing said in the instructions
    w.who = dict(KEY_B)
    w.create("chrn_b")
    assert "Project environment" not in w.rth.body()["harness"]["instructions"]
    _run(_shell_cred(w), "true")
    assert "environment" not in _execs(w)[-1][3] and len(_execs(w)) == 3


@pytest.mark.parametrize(("code", "status", "why"), [
    ("environment_not_ready", 409, "ENV_NOT_READY"), ("environment_not_found", 404, "ENV_GONE"),
    ("environment_unavailable", 502, "ENV_UNREAD")])
def test_a_command_whose_environment_cannot_be_used_is_refused_in_words_and_never_run_without_it(w, monkeypatch, code,
                                                                                               status, why):
    """A typed turn naming an environment with nothing built is refused before it starts; a call's command is refused,
    and the model reads why. Nothing runs without the layer, and the instructions say nothing of it."""
    _setup_environment(w, monkeypatch, answer=lambda: gw.uhp_error(status, code, "not now", "environment"))
    out = w.create()
    assert out["run_command"] is True and "Project environment" not in w.rth.body()["harness"]["instructions"]
    got = _run(_shell_cred(w), "python3 -c 'import moviepy'")
    assert got["isError"] is True and got["content"][0]["text"] == f"The command was not run: {getattr(gw.call_shell, why)}."
    assert _execs(w) == [] and "rt_workspace_changed" not in w.graph[out["call_id"]]


def test_a_command_the_runner_refuses_is_said_to_the_model(w):
    w.exec_answer = lambda body: httpx.Response(409, json={"detail": "a turn is running in this task"})
    w.create()
    got = _run(_shell_cred(w), "true")
    assert got["isError"] is True and got["content"][0]["text"] == "The command was not run: a turn is running in this task."


def test_with_run_command_a_calls_skill_that_carries_scripts_is_offered_and_written_where_load_skill_says(w):
    _skills_on(w)
    out = w.create()
    assert out["skills"] == ["codeword", "dice-roller"] and out["skills_unavailable"] == [] and out["run_command"]
    h = w.rth.body()["harness"]
    assert [s["name"] for s in h["mcp_servers"]] == ["skills", "shell", "plugs"] and "- dice-roller: " in h["instructions"]
    assert w.turns(out["session_id"]) == []                                  # nothing left out, nothing said
    cred = _skills_server(w)["headers"]["Authorization"].split(" ", 1)[1]
    got = _skills_ask(cred, "tools/call", {"name": "load_skill", "arguments": {"name": "dice-roller"}})["result"]
    assert "This skill's files are in the folder `.harness/skills/dice-roller` of the workspace" in got["content"][0]["text"]
    got = _skills_ask(cred, "tools/call", {"name": "read_skill_resource", "arguments": {"name": "dice-roller", "path": "scripts/roll.py"}})
    assert got["result"]["content"][0]["text"] == "print(4)\n"
    _run(_shell_cred(w), "cd .harness/skills/dice-roller && python3 scripts/roll.py")
    (first,) = _execs(w)
    assert [s.get("name") for s in first[3]["skills"]] == ["codeword", "dice-roller"]


def test_a_built_in_skill_is_named_in_a_calls_list_as_the_person_switched_it_on(w):
    """Settings › Capabilities › Skills shows the image's "officecli" as "Word, Excel and PowerPoint", and that is what
    a caller asks for ("change it to PPT"). The call's list named it "officecli" alone, and a gemini-3.8-live call with
    it on said it had no way to make a PowerPoint (2026-12-02). It is listed under both names, on every model."""
    office = ("---\nname: officecli\ndescription: Create and modify Office documents (.docx, .xlsx, .pptx).\n---\n"
              "# officecli\n\nRun officecli.")
    w._mp.setattr(gw, "_builtin_skills", lambda: {"officecli": {
        "title": "Word, Excel and PowerPoint", "description": "", "default_enabled": True, "origin": "image",
        "files": [{"path": "SKILL.md", "content": office}, {"path": "install.sh", "content": "true\n"}]}})
    _skills_on(w, skills=[])
    _with_gemini(w)
    for model in (rp.MODEL, GEMINI):
        out = w.create(model=model)
        assert out["skills"] == ["officecli"] and out["run_command"] and out["model"] == model
        assert ("- officecli (Word, Excel and PowerPoint): Create and modify Office documents (.docx, .xlsx, .pptx).\n"
                in w.rth.body()["harness"]["instructions"])


def test_a_call_with_no_address_of_the_harness_named_connects_through_the_console():
    """The harness beside this gateway needs no address of its own: the device is given a path on this API's base."""
    beside = rp.HarnessRealtime(None, key=lambda: "k", upstream=lambda s: ("u", "t"), base="http://127.0.0.1:8790")
    assert beside.public == "" and rp._on_this_machine(beside.base)
    assert not rp._on_this_machine("https://voice.example") and not rp._on_this_machine("http://127.0.0.1.example")
    away = rp.HarnessRealtime(None, key=lambda: "k", upstream=lambda s: ("u", "t"), base="https://voice.example")
    with pytest.raises(rp.ProviderError) as e:                              # one elsewhere needs its address said
        asyncio.run(away._ask("GET", "/v1/sessions/x"))
    assert e.value.status == 503
