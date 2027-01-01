"""The task, session and file tools on the public control plane (#916).

Driven through /v1/mcp with an API key resolved on every call, against the same stores the REST routes use, and
compared with those routes for the same key. The agent's own run is a stand-in (`_resp_execute`): everything before
it and after it is the gateway's."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import pathlib
import sys
import tarfile
import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import Field

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402  (environment: conftest.py)
import mcp_tasks as mt  # noqa: E402

ORG = "org-mcpharness"
KEYS = {k: {"org": ORG, "member": k, "workspace": ws, "workspace_default": False, "via": "api_key"}
        for k, ws in (("key-a", "ws-a"), ("key-b", "ws-b"))}
CANARY = "canary-tok-5d2e8f1b9c"
PNG = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"
PROTOCOL = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}


class Agent:
    """The stand-in for a run: what it was given, and what it does next (say, ask, or wait for the test)."""

    def __init__(self):
        self.calls: list[dict] = []
        self.say, self.ask, self.hold = "DONE", None, False

    async def __call__(self, tr, **kw):
        self.calls.append(kw)
        while self.hold and not await gw._turn_cancelled(kw["sid"], kw["org"], tr.resp_id):
            await asyncio.sleep(0.02)
        await gw._vertex_upsert(kw["sid"], {"status": "done", "turn_status": "completed"})    # as a run's own end does
        if self.ask:
            tr.incomplete_reason = "input_required"
            tr.set_input_request(self.ask)
            self.ask = None
            return "incomplete", [], {"status": "incomplete"}
        tr.feed({"type": "assistant", "message": {"content": [{"type": "text", "text": self.say}]}})
        return "completed", [], {"status": "done"}


@pytest.fixture()
def agent(monkeypatch):
    a = Agent()

    async def chain(*_, **__):
        return ["c1"]
    monkeypatch.setattr(gw, "_resolve_chain", chain)
    monkeypatch.setattr(gw, "_resp_execute", a)
    return a


class Workspace:
    """The live working directory, in memory: the runner that keeps it is not here."""

    def __init__(self):
        self.held: dict[tuple[str, str], bytes] = {}

    async def read(self, sid, path):
        return self.held.get((sid, path))

    async def write(self, sid, path, data):
        self.held[(sid, path)] = data
        return True

    async def checkpoint(self, sid):
        """What the session's files are listed from."""
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as t:
            for (_, path), data in ((k, v) for k, v in self.held.items() if k[0] == sid):
                info = tarfile.TarInfo("./" + path)
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
        return tarfile.open(fileobj=io.BytesIO(buf.getvalue()))


@pytest.fixture(scope="module")
def served():
    with TestClient(gw.app) as c:       # one loop for the module: a background task outlives the call that starts it
        yield c


@pytest.fixture()
def api(served, monkeypatch):
    async def resolve(token):
        return dict(KEYS[token]) if token in KEYS else None
    monkeypatch.setattr(gw, "_key_principal", resolve)
    return served


def rpc(api, key: str, method: str, params: dict, name: str = "", **headers) -> dict:
    r = api.post("/v1/mcp", content=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": PROTOCOL}}),
                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": method,
                          **({"Mcp-Name": name} if name else {}), **headers})
    assert r.status_code == 200, r.text
    return r.json()


def call(api, tool: str, key: str = "key-a", headers: dict | None = None, **args) -> dict:
    return rpc(api, key, "tools/call", {"name": tool, "arguments": args}, tool, **(headers or {}))["result"]


def ok(result: dict) -> dict:
    assert result["isError"] is False, result
    return json.loads(result["content"][0]["text"])


def refused(result: dict) -> str:
    assert result["isError"] is True, result
    return result["content"][0]["text"]


def rest(api, method: str, path: str, key: str = "key-a", **kw):
    return api.request(method, path, headers={"Authorization": f"Bearer {key}"}, **kw)


def made(api, key: str = "key-a", **extra) -> str:
    r = rest(api, "POST", "/v1/harnesses", key, json={"name": f"h-{uuid.uuid4().hex[:6]}", "base": "claude-code",
                                                     "memory": "none", **extra})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def ran(api, hid: str, prompt: str = "do it", **args) -> dict:
    """A task run to its end."""
    t = ok(call(api, "task_run", harness_id=hid, prompt=prompt, **args))
    return ok(call(api, "task_get", response_id=t["response_id"], wait_seconds=10))


# ── what is listed ──────────────────────────────────────────────────────────────────────────────
def test_every_tool_is_listed_and_says_what_it_risks(api):
    listed = {t["name"]: t for t in rpc(api, "key-a", "tools/list", {})["result"]["tools"]}
    ours = {t["name"] for t in mt.tools()}
    assert ours <= set(listed) and ours == set(mt._CALLS) and len(ours) == 14
    for name in ours:
        t = listed[name]
        assert t["inputSchema"]["additionalProperties"] is False, name
        assert set(t["annotations"]) == {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}, name
    for name in ("session_delete",):
        assert listed[name]["annotations"]["destructiveHint"] is True and "ask the user first" in listed[name]["description"]
    for name in ("task_run", "task_continue", "task_answer"):
        assert "credit" in listed[name]["description"] and listed[name]["annotations"]["openWorldHint"] is True
    assert "passes through this chat" in listed["task_answer"]["description"]


# Every route #916 names, and the tool that stands on it. `/v1/sessions/{sid}/events` carries voice calls only, so a
# task is followed on its trace; a session's cancel stops the response that runs in it, which task_cancel names.
ROUTES = {
    ("POST", "/v1/responses"): "task_run", ("GET", "/v1/responses/{response_id}"): "task_get",
    ("POST", "/v1/responses/{response_id}/cancel"): "task_cancel", ("GET", "/v1/traces/{sid}/events"): "task_events",
    ("GET", "/v1/sessions"): "session_list", ("GET", "/v1/sessions/{sid}"): "session_get",
    ("PATCH", "/v1/sessions/{sid}"): "session_rename", ("DELETE", "/v1/sessions/{sid}"): "session_delete",
    ("GET", "/v1/sessions/{sid}/turns"): "session_turns", ("POST", "/v1/files"): "file_upload",
    ("GET", "/v1/sessions/{sid}/files"): "session_files", ("GET", "/v1/sessions/{sid}/files/{path:path}"): "session_file_read",
}


def test_every_route_of_the_issue_is_served_and_has_its_tool():
    served = {(m, r.path) for r in gw.app.routes for m in getattr(r, "methods", None) or ()}
    assert set(ROUTES) <= served, set(ROUTES) - served
    assert set(mt._CALLS) - set(ROUTES.values()) == {"task_continue", "task_answer"}   # the same POST /v1/responses


# ── tasks ───────────────────────────────────────────────────────────────────────────────────────
def test_a_task_answers_at_once_runs_on_and_is_continued_in_its_session(api, agent):
    hid = made(api)
    agent.hold = True
    t = ok(call(api, "task_run", harness_id=hid, prompt="Write a poem", max_step=3, timeout_seconds=60, reasoning_effort="low"))
    assert t["status"] == "in_progress" and t["session_id"] and "Still running" in t["note"]
    waited = ok(call(api, "task_get", response_id=t["response_id"], wait_seconds=1))
    assert waited["status"] == "in_progress"
    agent.hold = False
    done = ok(call(api, "task_get", response_id=t["response_id"], wait_seconds=10))
    assert (done["status"], done["answer"]) == ("completed", "DONE") and "note" not in done
    sent = agent.calls[0]
    assert (sent["harness_id"], sent["max_step"], sent["timeout_s"], sent["effort"]) == (hid, 3, 60, "low")
    more = ok(call(api, "task_continue", response_id=t["response_id"], prompt="Shorter"))
    assert more["session_id"] == t["session_id"] and more["response_id"] != t["response_id"]
    ok(call(api, "task_get", response_id=more["response_id"], wait_seconds=10))
    turns = ok(call(api, "session_turns", session_id=t["session_id"]))["turns"]
    assert [(x["asked"], x["answer"]) for x in turns] == [("Write a poem", "DONE"), ("Shorter", "DONE")]


def test_a_long_answer_is_read_from_its_start(api, agent):
    agent.say = "".join(f"{i:06d}" for i in range(9000))
    t = ran(api, made(api))
    assert (t["answer"], t["answer_characters"]) == (agent.say[-mt.FILE_TEXT:], len(agent.say)) and "next_offset" not in t
    assert t["answer_offset"] == len(agent.say) - mt.FILE_TEXT
    got, at = "", 0
    while at is not None:
        page = ok(call(api, "task_get", response_id=t["response_id"], offset=at))
        assert page["answer_offset"] == at if "answer_offset" in page else True
        got, at = got + page["answer"], page.get("next_offset")
    assert got == agent.say
    assert "answer" not in ok(call(api, "task_get", response_id=t["response_id"], offset=len(agent.say)))
    agent.say = "short"
    assert not {"answer_offset", "answer_characters", "next_offset"} & set(ran(api, made(api)))


def test_a_whole_number_written_with_a_point_is_that_number(api, agent, monkeypatch):
    ws = Workspace()
    monkeypatch.setattr(gw.BACKING, "workspace", ws)
    hid = made(api)
    t = ran(api, hid, max_step=3.0, timeout_seconds=60.0)
    assert repr((agent.calls[0]["max_step"], agent.calls[0]["timeout_s"])) == "(3, 60)"
    sid = t["session_id"]
    ws.held[(sid, "a.txt")] = b"0123456789"
    assert ok(call(api, "session_file_read", session_id=sid, path="a.txt", offset=5.0))["text"] == "56789"
    assert ok(call(api, "task_get", response_id=t["response_id"], wait_seconds=1.0, offset=1.0))["answer"] == "ONE"
    limits = []
    listed_by = gw.list_sessions

    async def listing(*args, **kw):
        limits.append(kw["limit"])
        return await listed_by(*args, **kw)
    monkeypatch.setattr(gw, "list_sessions", listing)
    ok(call(api, "session_list", harness_id=hid, limit=1.0))
    assert repr(limits) == "[1]"
    assert len(ok(call(api, "session_turns", session_id=sid, limit=1.0))["turns"]) == 1
    listed = {t["name"]: t["inputSchema"]["properties"] for t in mt.tools()}
    assert {(n, k) for n, ks in mt._WHOLE.items() for k in ks} == {
        (n, k) for n, ps in listed.items() for k, p in ps.items() if p.get("type") == "integer"}


def test_a_value_the_route_cannot_take_is_named_and_not_quoted(api, agent, monkeypatch):
    hid, bad = made(api), "secret-\ud800"
    sid = ran(api, hid)["session_id"]
    for tool, field, args in (("task_run", "model", {"harness_id": hid, "prompt": "p", "model": bad}),
                              ("task_run", "file_ids", {"harness_id": hid, "prompt": "p", "file_ids": [bad]}),
                              ("session_rename", "title", {"session_id": sid, "title": bad}),
                              ("mcp_secret_set", "token", {"ref": "r", "token": bad}),
                              ("mcp_secret_set", "url", {"ref": "r", "token": "t0ken-1", "url": bad})):
        said = refused(call(api, tool, **args))
        assert f"`{field}`" in said and "secret-" not in said and "moment" not in said, (tool, said)

    class Task(gw.CreateResponseBody):
        previous_response_id: str = Field(default="", max_length=3)

    class Secret(gw.McpSecretBody):
        token: str = Field(max_length=3)

    class Title(gw.SessionPatch):
        title: str = Field(max_length=3)
    for body, tool, field, args in ((("CreateResponseBody", Task), "task_continue", "response_id", {"response_id": "secret-r", "prompt": "p"}),
                                    (("McpSecretBody", Secret), "mcp_secret_set", "token", {"ref": "r", "token": "secret-t"}),
                                    (("SessionPatch", Title), "session_rename", "title", {"session_id": sid, "title": "secret-n"})):
        monkeypatch.setattr(gw, *body)
        said = refused(call(api, tool, **args))
        assert f"`{field}`" in said and "secret-" not in said and "moment" not in said, (tool, said)


def test_a_clients_fixed_idempotency_key_does_not_answer_a_new_task_with_an_old_one(api, agent):
    hid, headers = made(api), {"Idempotency-Key": "set-in-the-client-config"}
    first, second = (ok(call(api, "task_run", headers=headers, harness_id=hid, prompt=p)) for p in ("one", "two"))
    assert first["response_id"] != second["response_id"]


def test_a_running_task_is_cancelled(api, agent):
    agent.hold = True
    t = ok(call(api, "task_run", harness_id=made(api), prompt="Take long"))
    ok(call(api, "task_cancel", response_id=t["response_id"]))
    assert ok(call(api, "task_get", response_id=t["response_id"], wait_seconds=10))["status"] != "in_progress"


def test_a_question_is_shown_and_its_answer_goes_on_with_the_task(api, agent):
    agent.ask = {"kind": "choice", "prompt": "Which tone?", "options": [{"id": "dry", "label": "Dry"}, {"id": "warm", "label": "Warm"}]}
    t = ran(api, made(api))
    q = t["question"]
    assert t["stopped_because"] == "input_required" and [o["id"] for o in q["options"]] == ["dry", "warm"]
    said = refused(call(api, "task_answer", response_id=t["response_id"], question_id=q["id"], answer="loud"))
    assert "option ids" in said
    assert "either" in refused(call(api, "task_answer", response_id=t["response_id"], question_id=q["id"]))
    went = ok(call(api, "task_answer", response_id=t["response_id"], question_id=q["id"], answer="warm"))
    assert went["session_id"] == t["session_id"]
    assert ok(call(api, "task_get", response_id=went["response_id"], wait_seconds=10))["status"] == "completed"
    assert "Warm" in agent.calls[-1]["prompt"]
    refused(call(api, "task_answer", response_id=t["response_id"], question_id=q["id"], answer="dry"))    # once only


def test_a_form_is_answered_by_question_and_its_secret_is_shown_nowhere(api, agent, capsys, caplog):
    agent.ask = {"kind": "form", "title": "Connect", "questions": [
        {"id": "q1", "kind": "free_text", "prompt": "Which account?"}, {"id": "q2", "kind": "secret", "prompt": "Its token?"}]}
    t = ran(api, made(api))
    went = ok(call(api, "task_answer", response_id=t["response_id"], question_id=t["question"]["id"],
                   answers={"q1": "ops", "q2": CANARY}))
    ok(call(api, "task_get", response_id=went["response_id"], wait_seconds=10))
    assert CANARY in agent.calls[-1]["extra_env"].values() and CANARY not in agent.calls[-1]["prompt"]
    out = capsys.readouterr()
    seen = json.dumps([call(api, "task_get", response_id=went["response_id"]), call(api, "session_turns", session_id=t["session_id"])])
    assert CANARY not in seen + out.out + out.err + caplog.text


def _store_events(sid: str, name: str, events: list[dict]) -> None:
    async def put():
        base = await gw._trace_base(sid)
        assert await gw._blob_put(f"{base}/events/{name}.jsonl", "".join(json.dumps(e) + "\n" for e in events).encode(),
                                  kb=gw.TRACE_KB)
    asyncio.run(put())


def test_events_are_read_on_from_where_the_last_answer_stopped(api, agent):
    sid = ran(api, made(api))["session_id"]
    had = ok(call(api, "task_events", session_id=sid))
    many = [{"type": "assistant", "n": i, "text": "x" * 1200} for i in range(60)]
    _store_events(sid, "9000000000001-aa-000001-00060", many)
    got, cursor, calls = [], had["next"], 0
    while True:
        result = call(api, "task_events", session_id=sid, cursor=cursor)
        page = ok(result)
        assert len(result["content"][0]["text"]) < mt.TEXT_CAP * 1.3
        got += page["events"]
        cursor, calls = page["next"], calls + 1
        if not page["more"]:
            break
    assert [e["n"] for e in got] == list(range(60)) and calls > 2
    assert ok(call(api, "task_events", session_id=sid, cursor=cursor))["events"] == []
    _store_events(sid, "9000000000002-aa-000002-00001", [{"type": "late", "text": "y" * 9000}])
    late = ok(call(api, "task_events", session_id=sid, cursor=cursor))["events"]
    assert late[0]["type"] == "late" and "more characters" in late[0]["text"]
    assert "cursor" in refused(call(api, "task_events", session_id=sid, cursor="nonsense"))


# ── sessions and files ──────────────────────────────────────────────────────────────────────────
def test_a_session_is_read_renamed_and_deleted_for_good(api, agent):
    hid = made(api)
    t = ran(api, hid)
    sid = t["session_id"]
    assert ok(call(api, "session_rename", session_id=sid, title="My poem")) == {"session_id": sid, "title": "My poem"}
    s = ok(call(api, "session_get", session_id=sid))
    assert (s["title"], s["harness_id"]) == ("My poem", hid) and not {"billing_org", "heartbeat", "trace_blob"} & set(s)
    want = [c["session_id"] for c in rest(api, "GET", f"/v1/sessions?harness={hid}").json()["sessions"]]
    assert [c["session_id"] for c in ok(call(api, "session_list", harness_id=hid))["sessions"]] == want
    assert ok(call(api, "session_delete", session_id=sid))["deleted"] is True
    assert rest(api, "GET", f"/v1/sessions/{sid}").status_code == 404
    assert "deleted" in refused(call(api, "session_get", session_id=sid))


def test_an_uploaded_file_reaches_the_agent(api, agent):
    f = ok(call(api, "file_upload", filename="notes.txt", text="héllo"))
    b = ok(call(api, "file_upload", filename="dot.png", base64=base64.b64encode(PNG).decode(), media_type="image/png"))
    assert f["bytes"] == 6 and b["bytes"] == len(PNG)
    ran(api, made(api), file_ids=[f["file_id"], b["file_id"]])
    sent = {x["filename"]: base64.b64decode(x["content_b64"]) for x in agent.calls[-1]["files_in"]}
    assert sent == {"notes.txt": "héllo".encode(), "dot.png": PNG}
    assert "base64" in refused(call(api, "file_upload", filename="x", base64="***"))
    for kind in ("text/plain; charset=utf-8", 'text/x; a="b c"; d=e', "application/vnd.api+json"):
        ok(call(api, "file_upload", filename="x", text="x", media_type=kind))
    for kind in ("text", "text/", "/plain", "text/plain\r\nX-A: b", "text/plain\n", "text/pl\u0105in", "text/plain; charset", "a b/c"):
        assert "`media_type`" in refused(call(api, "file_upload", filename="x", text="x", media_type=kind)), kind
    assert "either" in refused(call(api, "file_upload", filename="x"))
    assert "No file" in refused(call(api, "task_run", harness_id=made(api), prompt="p", file_ids=["file_" + "0" * 32]))


def test_a_sessions_file_is_read_as_text_or_as_a_link_under_the_same_key(api, agent, monkeypatch):
    ws = Workspace()
    monkeypatch.setattr(gw.BACKING, "workspace", ws)
    monkeypatch.setattr(gw, "_workspace_tar", ws.checkpoint)
    sid = ran(api, made(api))["session_id"]
    long = "é" * (mt.FILE_TEXT + 5)
    for path, data in (("out/a b.txt", long.encode()), ("dot.png", PNG)):
        r = rest(api, "PUT", f"/v1/sessions/{sid}/files/{path}", json={"content_b64": base64.b64encode(data).decode()})
        assert r.status_code == 200, r.text
    want = {f["path"] for f in rest(api, "GET", f"/v1/sessions/{sid}/files").json()["files"]}
    assert {f["path"] for f in ok(call(api, "session_files", session_id=sid))["files"]} == want == {"out/a b.txt", "dot.png"}
    assert [f["path"] for f in ok(call(api, "session_files", session_id=sid, under="out/"))["files"]] == ["out/a b.txt"]
    first = ok(call(api, "session_file_read", session_id=sid, path="out/a b.txt"))
    rest_of = ok(call(api, "session_file_read", session_id=sid, path="out/a b.txt", offset=first["next_offset"]))
    assert first["text"] + rest_of["text"] == long and "next_offset" not in rest_of
    link = call(api, "session_file_read", session_id=sid, path="dot.png")["content"][1]
    assert link["type"] == "resource_link" and link["mimeType"] == "image/png"
    read = rpc(api, "key-a", "resources/read", {"uri": link["uri"]}, link["uri"])
    assert base64.b64decode(read["result"]["contents"][0]["blob"]) == PNG
    for key, uri in (("key-b", link["uri"]), ("key-a", link["uri"] + "x"), ("key-a", "harnessrouter://sessions"),
                     ("key-a", f"harnessrouter://sessions/{sid}/files/..%2F..%2Fetc%2Fpasswd")):
        assert rpc(api, key, "resources/read", {"uri": uri}, uri)["error"]["code"] == -32602, uri
    listed = rpc(api, "key-a", "resources/list", {"cursor": "harnessrouter:"})["result"]
    assert listed["resources"] == [] and "nextCursor" not in listed


# ── what a key may not reach ────────────────────────────────────────────────────────────────────
def test_nothing_of_another_workspace_is_reached_through_any_tool(api, agent):
    hid = made(api)
    agent.ask = {"kind": "free_text", "prompt": "Which?"}
    t = ran(api, hid)
    up = ok(call(api, "file_upload", filename="a.txt", text="x"))
    rid, sid = t["response_id"], t["session_id"]
    runs = len(agent.calls)
    reach = {
        "task_run": {"harness_id": hid, "prompt": "p"},
        "task_continue": {"response_id": rid, "prompt": "p"},
        "task_answer": {"response_id": rid, "question_id": t["question"]["id"], "answer": "b"},
        "task_get": {"response_id": rid}, "task_events": {"session_id": sid}, "task_cancel": {"response_id": rid},
        "session_get": {"session_id": sid}, "session_turns": {"session_id": sid}, "session_rename": {"session_id": sid, "title": "b"},
        "session_delete": {"session_id": sid}, "session_files": {"session_id": sid},
        "session_file_read": {"session_id": sid, "path": "a.txt"}}
    assert set(mt._CALLS) - set(reach) == {"session_list", "file_upload"}
    for tool, args in reach.items():
        for headers in ({}, {"x-harness-workspace": "ws-a"}):
            said = refused(call(api, tool, "key-b", headers, **args))
            assert "ws-a" not in said and said != mt.NEUTRAL, (tool, said)
    assert sid not in json.dumps(call(api, "session_list", "key-b"))
    refused(call(api, "task_run", "key-b", harness_id=made(api, "key-b"), prompt="p", file_ids=[up["file_id"]]))
    assert len(agent.calls) == runs, "no refused call ran anything"
    assert ok(call(api, "task_get", response_id=rid))["question"], "the question still stands"


def test_an_unexpected_failure_says_nothing_of_itself(api, monkeypatch, caplog):
    async def broken(*_, **__):
        raise RuntimeError(f"boom {CANARY}")
    monkeypatch.setattr(gw, "list_sessions", broken)
    with caplog.at_level(logging.ERROR):
        assert refused(call(api, "session_list")) == mt.NEUTRAL

    async def upstream(*_, **__):
        raise gw.HTTPException(502, f"the store said {CANARY}")
    for route, tool, args in (("session_detail", "session_get", {"session_id": "s"}), ("get_trace_events", "task_events", {"session_id": "s"})):
        monkeypatch.setattr(gw, route, upstream)
        assert refused(call(api, tool, **args)) == mt.NEUTRAL
    assert "session_list" in caplog.text and "RuntimeError" in caplog.text and CANARY not in caplog.text


def test_a_long_listing_says_what_it_left_out():
    rows = [{"n": i, "text": "x" * 500} for i in range(200)]
    first, last = mt._fit(rows, "rows", {}), mt._fit(rows, "rows", {}, newest_last=True)
    for page in (first, last):
        assert len(mt._json(page)) <= mt.TEXT_CAP and page["left_out"] == 200 - len(page["rows"]) > 0
    assert first["rows"][0]["n"] == 0 and last["rows"][-1]["n"] == 199
