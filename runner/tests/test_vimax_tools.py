"""The tools the vimax driver adds to ViMax's own (runner/vimax_tools.py).

What these pin:

  an MCP server's tools are offered as `mcp__<server>__<tool>` with the server's own schema, a call is
      one tools/call on that server, and its answer is the tool's result
  the wire is Streamable HTTP as a real server speaks it: an answer as JSON or as an event stream, the
      session id and the protocol version sent back, a forgotten session started again once
  a server the turn runs without is named with the reason and never stops the turn: one with neither an
      address nor a command, an SSE address the runner did not bridge, one that does not answer
  a server that runs as a command is started from its argv (never a shell) in the workspace, its tools are
      offered and called like a remote server's, and it is ended, with what it started, before the turn's
      result goes out; its environment is a short list of names, scrubbed, and its own env, never the
      driver's secrets; an answer too large or too late ends it, and a server loud on stderr never blocks
  a disabled tool is not offered, by the harness's list and by the server's own
  ask_user is offered only when the job says the turn takes a question; an accepted call ends the turn
      as incomplete with the question, under the name the runner ends a turn at; a refused call ends nothing
  write_file writes text inside the workspace and nowhere else, and not into the folders the person is
      not shown: it is refused there with the reason, and a model that writes again is not stopped

The driver's tests run on ViMax's own source (HR_VIMAX_SRC); the module's own need nothing.
"""
import http.server
import json
import os
import pathlib
import sys
import threading
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import vimax_tools as vt  # noqa: E402


# ── stand-ins for ViMax's own types ───────────────────────────────────────────────────────────
class Spec:
    def __init__(self, name, description, handler, schema=None, json_schema=None):
        self.name, self.description, self.handler, self.schema, self.json_schema = name, description, handler, schema, json_schema


class Arg:
    def __init__(self, type_, required=False):
        self.type, self.required = type_, required


class Result:
    def __init__(self, name, ok, content):
        self.name, self.ok, self.content = name, ok, content


class Registry:
    def __init__(self, *names):
        self.specs = {n: object() for n in names}

    def get_spec(self, name):
        return self.specs.get(name)

    def register(self, spec):
        self.specs[spec.name] = spec


class FakeMcp:
    """A Streamable HTTP MCP server at the level of one message: (url, headers, payload, timeout) ->
    (status, headers, answer). `tools` by address; a tool answers with `answers[name](arguments)`."""

    def __init__(self, tools=None, answers=None, session="sess-1", down=()):
        self.tools = tools if tools is not None else {"http://127.0.0.1:9/a/mcp": [
            {"name": "forecast", "description": "The weather for a city.",
             "inputSchema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}},
            {"name": "alerts"}]}
        self.answers = answers or {"forecast": lambda a: {"content": [{"type": "text", "text": f"sunny in {a.get('city')}"}]}}
        self.session, self.down, self.sent = session, set(down), []

    def __call__(self, url, headers, payload, timeout):
        self.sent.append((url, dict(headers), payload))
        if url in self.down:
            raise OSError(f"connection refused: {url} with secret-in-an-address")
        method = payload.get("method")
        if method == "notifications/initialized":
            return 202, {}, None
        ok = lambda result: (200, {}, {"jsonrpc": "2.0", "id": payload["id"], "result": result})  # noqa: E731
        if method == "initialize":
            status, _h, doc = ok({"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}})
            return status, ({"mcp-session-id": self.session} if self.session else {}), doc
        if method == "tools/list":
            return ok({"tools": self.tools[url]})
        if method == "tools/call":
            name = payload["params"]["name"]
            if name not in self.answers:
                return 200, {}, {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32602, "message": f"Unknown tool: {name}"}}
            return ok(self.answers[name](payload["params"]["arguments"]))
        return 404, {}, None


WEATHER = {"name": "weather", "url": "http://127.0.0.1:9/a/mcp", "transport": "", "enabled": True, "disabled_tools": []}


def connect(servers, fake=None, registry=None):
    fake = fake or FakeMcp()
    registry = registry or Registry()
    added, unavailable = vt.connect_mcp(registry, servers, Spec, Result, fake)
    return registry, added, unavailable, fake


def run(coro):
    import asyncio
    return asyncio.run(coro)


# ── an MCP server's tools ─────────────────────────────────────────────────────────────────────
def test_a_servers_tools_are_offered_under_its_name_with_its_own_schema():
    registry, added, unavailable, fake = connect([WEATHER])
    assert added == ["mcp__weather__forecast", "mcp__weather__alerts"] and unavailable == []
    spec = registry.specs["mcp__weather__forecast"]
    assert spec.description == "The weather for a city."
    assert spec.json_schema == {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
    # a tool that declares no arguments is still an object the model's API accepts, described by its name
    bare = registry.specs["mcp__weather__alerts"]
    assert bare.json_schema == {"type": "object", "properties": {}} and bare.description == "alerts"
    # the server was started the way the protocol says: initialize, the notification, then the list
    assert [p.get("method") for _u, _h, p in fake.sent] == ["initialize", "notifications/initialized", "tools/list"]
    assert fake.sent[0][2]["params"]["protocolVersion"] == vt.PROTOCOL
    # what it answered at the start goes back on everything after: its session and the version it speaks
    for _u, headers, _p in fake.sent[1:]:
        assert headers == {"Mcp-Session-Id": "sess-1", "MCP-Protocol-Version": "2025-03-26"}
    assert fake.sent[0][1] == {}


def test_a_call_is_one_tools_call_on_that_server_and_its_answer_is_the_result():
    registry, _added, _un, fake = connect([WEATHER])
    got = run(registry.specs["mcp__weather__forecast"].handler({"city": "Oslo"}, None))
    assert (got.name, got.ok, got.content) == ("mcp__weather__forecast", True, "sunny in Oslo")
    url, headers, payload = fake.sent[-1]
    assert url == WEATHER["url"] and headers["Mcp-Session-Id"] == "sess-1"
    assert payload["method"] == "tools/call" and payload["params"] == {"name": "forecast", "arguments": {"city": "Oslo"}}
    # arguments that are not an object are not sent as they came
    run(registry.specs["mcp__weather__forecast"].handler("Oslo", None))
    assert fake.sent[-1][2]["params"]["arguments"] == {}


def test_a_tool_that_fails_and_a_server_that_refuses_are_error_results_with_their_own_words():
    answers = {"forecast": lambda a: {"isError": True, "content": [{"type": "text", "text": "no such city"}]}}
    registry, _a, _u, fake = connect([WEATHER], FakeMcp(answers=answers))
    got = run(registry.specs["mcp__weather__forecast"].handler({"city": "Atlantis"}))
    assert (got.ok, got.content) == (False, "no such city")
    got = run(registry.specs["mcp__weather__alerts"].handler({}))            # the server knows no such tool
    assert got.ok is False and got.content == "weather did not answer alerts (Unknown tool: alerts)."
    fake.down.add(WEATHER["url"])                                            # the server went away mid-turn
    got = run(registry.specs["mcp__weather__forecast"].handler({"city": "Oslo"}))
    assert got.ok is False and got.content == "weather did not answer forecast (OSError)."
    assert "secret-in-an-address" not in got.content


def test_an_answer_that_is_not_text_is_said_and_a_long_one_is_cut():
    assert vt.result_text({"content": [{"type": "text", "text": "a"}, {"type": "image", "data": "AAAA"}, "junk",
                                       {"type": "text", "text": "b"}]}) == "a\n[image content, not shown]\nb"
    assert vt.result_text({"content": [], "structuredContent": {"temp": 3}}) == '{"temp": 3}'
    assert vt.result_text({}) == ""
    long = vt.result_text({"content": [{"type": "text", "text": "x" * (vt.MAX_RESULT_CHARS + 10)}]})
    assert long.startswith("x" * vt.MAX_RESULT_CHARS + "\n[cut: the answer was ") and len(long) < vt.MAX_RESULT_CHARS + 80


def test_a_server_the_turn_runs_without_is_named_with_the_reason():
    servers = [{"name": "local", "url": ""},
               {"name": "old", "url": "http://127.0.0.1:9/b/sse"},
               {"name": "old too", "url": "http://127.0.0.1:9/c/mcp", "transport": "SSE"},
               {"name": "down", "url": "http://127.0.0.1:9/d/mcp"},
               {"name": "off", "url": "http://127.0.0.1:9/e/mcp", "enabled": False},
               "not a server", WEATHER]
    registry, added, unavailable, fake = connect(servers, FakeMcp(down=["http://127.0.0.1:9/d/mcp"]))
    assert added == ["mcp__weather__forecast", "mcp__weather__alerts"]       # the others never stop this one
    assert unavailable == [
        {"name": "local", "reason": "it has neither an address nor a command"},
        {"name": "old", "reason": "it speaks the older SSE transport at an address, and this base speaks it only "
                                  "through the runner's bridge"},
        {"name": "old_too", "reason": "it speaks the older SSE transport at an address, and this base speaks it "
                                      "only through the runner's bridge"},
        {"name": "down", "reason": "it did not answer (OSError)"}]
    assert {u for u, _h, _p in fake.sent} == {"http://127.0.0.1:9/d/mcp", WEATHER["url"]}    # nothing was asked of the rest


@pytest.mark.parametrize("status,doc,why", [
    (500, None, "HTTP 500"),
    (200, None, "its answer could not be read"),
    (200, {"jsonrpc": "2.0", "id": 1, "result": "not an object"}, "its answer could not be read"),
    (200, {"jsonrpc": "2.0", "id": 1, "error": {"message": "go away"}}, "go away"),
    (200, {"jsonrpc": "2.0", "id": 1, "error": {}}, "it refused the request"),
])
def test_a_server_that_answers_badly_is_named_with_what_it_did(status, doc, why):
    _r, added, unavailable, _f = connect([WEATHER], lambda *a: (status, {}, doc))
    assert added == [] and unavailable == [{"name": "weather", "reason": f"it did not answer ({why})"}]


def test_a_disabled_tool_of_the_servers_own_list_is_not_offered():
    for key in ("disabled_tools", "disabledTools"):
        _r, added, unavailable, _f = connect([{"name": "weather", "url": WEATHER["url"], key: ["forecast"]}])
        assert added == ["mcp__weather__alerts"] and unavailable == []


def test_a_tool_that_cannot_be_offered_is_left_out_and_said():
    tools = {WEATHER["url"]: [{"name": "forecast"}, {"name": "has space"}, {"name": "x" * 60}, {"name": ""}, {"name": "taken"}]}
    registry, added, unavailable, _f = connect([WEATHER], FakeMcp(tools=tools), Registry("mcp__weather__taken"))
    assert added == ["mcp__weather__forecast"]
    assert unavailable == [{"name": "weather", "reason": f"3 of its tools could not be offered (has space, {'x' * 60}, taken)"}]
    assert not isinstance(registry.specs["mcp__weather__taken"], Spec)       # the one that was there is not replaced


def test_no_more_tools_are_added_than_a_model_takes(monkeypatch):
    monkeypatch.setattr(vt, "MAX_TOOLS", 3)
    tools = {WEATHER["url"]: [{"name": f"t{i}"} for i in range(10)]}
    _r, added, unavailable, _f = connect([WEATHER], FakeMcp(tools=tools))
    assert added == ["mcp__weather__t0", "mcp__weather__t1", "mcp__weather__t2"]
    assert unavailable == [{"name": "weather", "reason": "7 of its tools could not be offered (t3, t4, t5, t6, t7, …)"}]


def test_a_server_is_named_by_what_a_function_name_can_carry():
    assert vt.server_name({"name": "my server.v2"}, 0) == "my_server_v2"
    assert vt.server_name({"name": "  "}, 2) == "server3" and vt.server_name({}, 0) == "server1"
    assert vt.server_name({"name": "n" * 80}, 0) == "n" * 40


def test_a_long_list_of_tools_is_read_to_its_end_and_no_further():
    pages = {None: {"tools": [{"name": "a"}], "nextCursor": "p2"}, "p2": {"tools": [{"name": "b"}, "junk"], "nextCursor": ""}}
    asked = []

    def post(url, headers, payload, timeout):
        if payload.get("method") != "tools/list":
            return FakeMcp()(url, headers, payload, timeout)
        asked.append(payload["params"])
        return 200, {}, {"jsonrpc": "2.0", "id": payload["id"], "result": pages[payload["params"].get("cursor")]}

    _r, added, _u, _f = connect([WEATHER], post)
    assert added == ["mcp__weather__a", "mcp__weather__b"] and asked == [{}, {"cursor": "p2"}]
    # a server that always says there is more is not read forever
    server = vt.McpServer("s", "u", post=lambda u, h, p, t: (200, {}, {"jsonrpc": "2.0", "id": p["id"], "result": {
        "tools": [{"name": "again"}], "nextCursor": "more"}}))
    assert len(server.tools()) == vt.MAX_PAGES


def test_a_server_that_forgot_the_session_is_started_again_once():
    fake = FakeMcp()
    server = vt.McpServer("weather", WEATHER["url"], post=fake)
    server.start()
    lost = {"n": 1}

    def post(url, headers, payload, timeout):
        if payload.get("method") == "tools/call" and lost["n"]:
            lost["n"] -= 1
            fake.sent.append((url, dict(headers), payload))
            return 404, {}, None
        return fake(url, headers, payload, timeout)

    server._post = post
    fake.session = "sess-2"
    assert server.call("forecast", {"city": "Oslo"}) == (True, "sunny in Oslo")
    assert [p.get("method") for _u, _h, p in fake.sent[2:]] == ["tools/call", "initialize", "notifications/initialized", "tools/call"]
    assert fake.sent[-1][1]["Mcp-Session-Id"] == "sess-2" and fake.sent[3][1] == {}     # a new start carries no old session
    lost["n"] = 2                                                                       # and only once
    with pytest.raises(vt.McpError) as e:
        server.call("forecast", {"city": "Oslo"})
    assert e.value.status == 404
    # any other refusal is not a forgotten session either: nothing is started again
    before = len(fake.sent)
    server._post = lambda u, h, p, t: (fake.sent.append((u, dict(h), p)), (500, {}, None))[1]
    with pytest.raises(vt.McpError) as e:
        server.call("forecast", {"city": "Oslo"})
    assert e.value.status == 500 and len(fake.sent) == before + 1
    # a 404 from a server that never gave a session is not a forgotten session
    plain = vt.McpServer("p", "u", post=lambda u, h, p, t: (404, {}, None))
    with pytest.raises(vt.McpError):
        plain.call("x", {})


# ── the wire, against a real HTTP server ──────────────────────────────────────────────────────
class _Handler(http.server.BaseHTTPRequestHandler):
    mode = "json"
    seen: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)))
        type(self).seen.append((dict((k.lower(), v) for k, v in self.headers.items()), payload))
        if "id" not in payload:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        answer = {"jsonrpc": "2.0", "id": payload["id"], "result": {"echo": payload["method"]}}
        if self.mode == "refuse":
            body, ctype, status = b'{"error": "no"}', "application/json", 403
        elif self.mode == "events":
            # a notification of the server's own first, a comment, an answer to another id, a two-line data, then ours
            other = json.dumps({"jsonrpc": "2.0", "id": 999, "result": {"echo": "someone else's"}})
            mine = json.dumps(answer)
            cut = mine.index('"result"')
            body = (": hello\n\ndata: " + json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "id": payload["id"]})
                    + "\n\nevent: message\ndata: " + other + "\n\nevent: message\ndata: " + mine[:cut] + "\ndata: " + mine[cut:]
                    + "\n\n").encode()
            ctype, status = "text/event-stream", 200
        elif self.mode == "garbage":
            body, ctype, status = b"<html>", "application/json", 200
        else:
            body, ctype, status = json.dumps(answer).encode(), "application/json; charset=utf-8", 200
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Mcp-Session-Id", "wire-1")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def wire():
    _Handler.seen = []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}/mcp"
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("mode", ["json", "events"])
def test_an_answer_is_read_as_json_and_as_an_event_stream(wire, monkeypatch, mode):
    monkeypatch.setattr(_Handler, "mode", mode)
    status, headers, doc = vt._post(wire, {"X-Own": "1"}, {"jsonrpc": "2.0", "id": 7, "method": "tools/list"}, 5.0)
    assert status == 200 and headers["mcp-session-id"] == "wire-1"
    assert doc == {"jsonrpc": "2.0", "id": 7, "result": {"echo": "tools/list"}}
    sent, payload = _Handler.seen[-1]
    assert payload == {"jsonrpc": "2.0", "id": 7, "method": "tools/list"}
    assert sent["accept"] == "application/json, text/event-stream" and sent["content-type"] == "application/json"
    assert sent["x-own"] == "1"


def test_a_notification_waits_for_no_answer_and_a_refusal_is_its_status(wire, monkeypatch):
    assert vt._post(wire, {}, {"jsonrpc": "2.0", "method": "notifications/initialized"}, 5.0)[::2] == (202, None)
    monkeypatch.setattr(_Handler, "mode", "refuse")
    assert vt._post(wire, {}, {"jsonrpc": "2.0", "id": 1, "method": "initialize"}, 5.0)[::2] == (403, None)
    monkeypatch.setattr(_Handler, "mode", "garbage")
    assert vt._post(wire, {}, {"jsonrpc": "2.0", "id": 1, "method": "initialize"}, 5.0)[::2] == (200, None)


def test_a_real_server_is_started_listed_and_called_over_the_wire(wire, monkeypatch):
    monkeypatch.setattr(_Handler, "mode", "events")
    server = vt.McpServer("w", wire)
    server.start()
    assert server.tools() == []                                   # the stand-in has no tools; it answered
    methods = [p.get("method") for _h, p in _Handler.seen]
    assert methods == ["initialize", "notifications/initialized", "tools/list"]
    assert "mcp-session-id" not in _Handler.seen[0][0]
    assert _Handler.seen[2][0]["mcp-session-id"] == "wire-1" and _Handler.seen[2][0]["mcp-protocol-version"] == vt.PROTOCOL


def test_an_event_stream_is_not_read_forever():
    def lines(n):
        for _ in range(n):
            yield b": keep-alive\n"
    with pytest.raises(vt.McpError) as e:
        vt._from_events(lines(10), 1, time.monotonic() - 1)       # past its time
    assert str(e.value) == "it did not answer in time"
    big = [b"data: " + b"x" * (vt.MAX_BODY // 2) + b"\n"] * 3
    with pytest.raises(vt.McpError) as e:
        vt._from_events(iter(big), 1, time.monotonic() + 60)
    assert str(e.value) == "its answer is too large"
    # a stream that ends without a blank line after the answer still gave it; one that never answers gives none
    assert vt._from_events(iter([b'data: {"id": 1, "result": {}}\n']), 1, time.monotonic() + 60) == {"id": 1, "result": {}}
    assert vt._from_events(iter([b'data: {"id": 2, "result": {}}\n', b"\n"]), 1, time.monotonic() + 60) is None
    assert vt._from_events(iter([b"data:{\"id\": 1, \"result\": {}}\r\n", b"\r\n"]), 1, time.monotonic() + 60) == {"id": 1, "result": {}}


# ── write_file ────────────────────────────────────────────────────────────────────────────────
def test_write_file_writes_text_inside_the_workspace_and_nowhere_else(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    (root / "dir").mkdir()
    spec = vt.write_spec(Spec, Arg, Result, root)
    assert spec.name == "write_file" and set(spec.schema) == {"path", "content"}
    assert all(a.type is str and a.required for a in spec.schema.values())
    got = spec.handler({"path": "notes/shot list.txt", "content": "one\ntwo é"})
    assert (got.ok, got.content) == (True, "Wrote 10 bytes to notes/shot list.txt.")
    assert (root / "notes" / "shot list.txt").read_bytes() == "one\ntwo é".encode()       # exactly as given
    assert spec.handler({"path": "notes/shot list.txt", "content": ""}).ok                  # replaced, and empty is text
    assert (root / "notes" / "shot list.txt").read_bytes() == b""
    outside = tmp_path / "outside.txt"
    for path, why in (("../outside.txt", "The path is outside the workspace."), (str(outside), "The path is outside the workspace."),
                      (".", "The path is outside the workspace."), ("dir", "The path is a folder."), ("  ", "A path is needed.")):
        got = spec.handler({"path": path, "content": "x"})
        assert (got.ok, got.content) == (False, why), path
    assert not outside.exists()
    assert spec.handler({"path": "a.txt", "content": 5}).content == "The content must be text."
    assert spec.handler({"path": "a.txt"}).content == "The content must be text."
    big = spec.handler({"path": "big.txt", "content": "x" * (vt.MAX_FILE_BYTES + 1)})
    assert big.ok is False and str(vt.MAX_FILE_BYTES) in big.content and not (root / "big.txt").exists()
    assert spec.handler({"path": "edge.txt", "content": "x" * vt.MAX_FILE_BYTES}).ok


@pytest.mark.skipif(os.name == "nt", reason="making a symlink needs a privilege on Windows")
def test_write_file_does_not_follow_a_link_out_of_the_workspace(tmp_path):
    root, out = tmp_path / "ws", tmp_path / "out"
    root.mkdir()
    out.mkdir()
    (root / "link").symlink_to(out, target_is_directory=True)
    got = vt.write_spec(Spec, Arg, Result, root).handler({"path": "link/x.txt", "content": "x"})
    assert got.ok is False and not (out / "x.txt").exists()


def test_write_file_does_not_write_where_the_person_is_not_shown(tmp_path):
    import vimax_backend
    root = tmp_path / "ws"
    root.mkdir()
    spec = vt.write_spec(Spec, Arg, Result, root)
    # ViMax's own two folders are among them: a file there is ViMax's state, never the task's output
    assert {f.rstrip("/") for f in vimax_backend.OWN_FILES} <= set(vt.KEPT_FROM_THE_PERSON)
    for top in vt.KEPT_FROM_THE_PERSON:
        for path in (f"{top}/hello.txt", f"{top}/20261208-081337-vimax/hello.txt", f"./{top}/a/../hello.txt"):
            got = spec.handler({"path": path, "content": "HELLO"})
            assert got.ok is False and got.content.startswith(f"{top}/ is ViMax's own folder") and "hello.txt" in got.content, path
        assert not (root / top).exists()                                   # refused before a folder is made
        assert top in spec.description
    # only the top of the workspace counts, and only the name itself
    for path in ("notes/.vimax/a.txt", ".working_dir.txt", ".vimaxes/a.txt"):
        assert spec.handler({"path": path, "content": "x"}).ok, path


# ── ask_user, on its own ──────────────────────────────────────────────────────────────────────
def test_ask_user_is_the_stdio_servers_tool_and_takes_one_question():
    import ask_user_mcp
    spec, asked = vt.ask_spec(Spec, Result)
    assert (spec.name, spec.description, spec.json_schema) == ("ask_user", ask_user_mcp.DESCRIPTION, ask_user_mcp.INPUT_SCHEMA)
    assert vt.ASK_SHOWN == "mcp__harnessrouter__ask_user"
    bad = spec.handler({"kind": "choice", "prompt": "Which?"})                 # a choice with no options cannot be asked
    assert bad.ok is False and bad.content.startswith("ask_user: ") and asked == []
    good = spec.handler({"kind": "confirm", "prompt": "Render now?"})
    assert good.ok is True and json.loads(good.content) == {"status": "input_required"}
    assert asked == [ask_user_mcp.validate_request({"kind": "confirm", "prompt": "Render now?"})[0]]
    again = spec.handler({"kind": "confirm", "prompt": "And then?"})
    assert again.ok is False and "one question at a time" in again.content and len(asked) == 1


# ── through the driver, on ViMax itself ───────────────────────────────────────────────────────
import vimax_driver as drv  # noqa: E402

SRC = os.environ.get("HR_VIMAX_SRC", "") or drv.source_dir()
vimax = pytest.mark.skipif(not SRC or not (pathlib.Path(SRC) / "agent_runtime" / "loop.py").is_file(),
                           reason="ViMax is not here: it is installed in a venv of its own (or name a tree in HR_VIMAX_SRC)")


def turn(tmp_path, llm, post=None, **job):
    events: list[dict] = []
    job = {"cwd": str(tmp_path), "src": SRC, "model": "test-model", "prompt": "hello", **job}
    result = drv.run_turn(job, emit=events.append, llm=llm, started=time.monotonic(), post=post)
    return events, result


def script(*steps):
    sys.path.insert(0, SRC)
    from test_vimax_driver import Script
    return Script(*steps)


def uses(events):
    return [e["message"]["content"][0] for e in events if e["type"] == "assistant" and e["message"]["content"][0]["type"] == "tool_use"]


def results(events):
    return [e["message"]["content"][0] for e in events if e["type"] == "user"]


@vimax
def test_vimaxs_model_is_offered_an_mcp_servers_tools_and_a_call_reaches_the_server(tmp_path):
    fake = FakeMcp()
    llm = script(("call", "mcp__weather__forecast", {"city": "Oslo"}, "call_3"), "It is sunny.")
    events, result = turn(tmp_path, llm, fake, mcp_servers=[WEATHER, {"name": "local", "url": ""}])
    assert {"mcp__weather__forecast", "mcp__weather__alerts"} <= set(llm.seen[0]["tools"])
    assert uses(events) == [{"type": "tool_use", "id": "call_3", "name": "mcp__weather__forecast", "input": {"city": "Oslo"}}]
    assert results(events) == [{"type": "tool_result", "tool_use_id": "call_3", "is_error": False, "content": "sunny in Oslo"}]
    assert result["subtype"] == "success" and result["result"] == "It is sunny."
    # the model was sent the server's own schema, and ViMax gave it the answer
    assert "sunny in Oslo" in json.dumps(llm.seen[1]["messages"])
    # the server it runs without is named with the reason, and the one it runs with is not
    assert next(e for e in events if e.get("subtype") == "mcp_unavailable")["servers"] == [
        {"name": "local", "reason": "it has neither an address nor a command"}]


@vimax
def test_a_disabled_mcp_tool_is_not_offered_and_cannot_be_run(tmp_path):
    fake = FakeMcp()
    llm = script(("call", "mcp__weather__forecast", {"city": "Oslo"}), "ok")
    events, _ = turn(tmp_path, llm, fake, mcp_servers=[WEATHER], tools_disabled=["mcp__weather__forecast"])
    assert "mcp__weather__forecast" not in llm.seen[0]["tools"] and "mcp__weather__alerts" in llm.seen[0]["tools"]
    assert results(events)[0]["is_error"] is True and "Unknown tool" in results(events)[0]["content"]
    assert not [p for _u, _h, p in fake.sent if p.get("method") == "tools/call"]


@vimax
def test_a_turn_with_no_servers_asks_nothing_and_says_nothing(tmp_path):
    llm = script("ok")
    events, result = turn(tmp_path, llm, lambda *a: pytest.fail("nothing is asked of a server that is not there"))
    assert result["subtype"] == "success" and not [e for e in events if e.get("subtype") == "mcp_unavailable"]
    assert not [t for t in llm.seen[0]["tools"] if t.startswith("mcp__")]


@vimax
def test_write_file_is_offered_beside_vimaxs_own_and_can_be_disabled(tmp_path):
    llm = script(("call", "write_file", {"path": "script.txt", "content": "INT. KITCHEN"}), "Saved.")
    events, result = turn(tmp_path, llm)
    assert "write_file" in llm.seen[0]["tools"] and "write_json" in llm.seen[0]["tools"]
    assert (tmp_path / "script.txt").read_text(encoding="utf-8") == "INT. KITCHEN" and results(events)[0]["is_error"] is False
    llm = script(("call", "write_file", {"path": "other.txt", "content": "x"}), "ok")
    events, _ = turn(tmp_path, llm, tools_disabled=["write_file"])
    assert "write_file" not in llm.seen[0]["tools"] and not (tmp_path / "other.txt").exists()
    # ViMax's own check of the arguments applies to it: a missing one is refused before the tool runs
    llm = script(("call", "write_file", {"path": "third.txt"}), "ok")
    events, _ = turn(tmp_path, llm)
    assert results(events)[0]["is_error"] is True and "content" in results(events)[0]["content"]


@vimax
def test_a_file_refused_in_vimaxs_own_folder_is_written_again_where_the_person_sees_it(tmp_path):
    llm = script(("call", "write_file", {"path": ".working_dir/20261208-081337-vimax/hello.txt", "content": "HELLO"}),
                 ("call", "write_file", {"path": "hello.txt", "content": "HELLO"}), "DONE")
    events, result = turn(tmp_path, llm)
    first, second = results(events)
    assert first["is_error"] is True and ".working_dir/ is ViMax's own folder" in first["content"]
    assert second["is_error"] is False and (tmp_path / "hello.txt").read_text(encoding="utf-8") == "HELLO"
    assert not (tmp_path / ".working_dir" / "20261208-081337-vimax" / "hello.txt").exists()


@vimax
def test_ask_user_is_offered_only_on_a_turn_that_takes_a_question(tmp_path):
    llm = script("ok")
    turn(tmp_path, llm)
    assert "ask_user" not in llm.seen[0]["tools"]
    llm = script("ok")
    turn(tmp_path, llm, input_requests=True)
    assert "ask_user" in llm.seen[0]["tools"]
    for name in ("ask_user", "mcp__harnessrouter__ask_user"):          # off by the model's name for it, and by the trace's
        llm = script(("call", "ask_user", {"kind": "confirm", "prompt": "Render now?"}), "ok")
        events, result = turn(tmp_path, llm, input_requests=True, tools_disabled=[name])
        assert "ask_user" not in llm.seen[0]["tools"]
        assert result["subtype"] == "success" and uses(events)[0]["name"] == "ask_user"     # not the name a turn ends at


@vimax
def test_an_accepted_question_ends_the_turn_with_the_question(tmp_path):
    ask = {"kind": "choice", "prompt": "Which ending?", "options": [{"id": "a", "label": "Happy"}, {"id": "b", "label": "Sad"}]}
    llm = script(("call", "ask_user", ask, "call_9"), "This must never be sampled.")
    events, result = turn(tmp_path, llm, input_requests=True, prompt="Write the ending.")
    assert uses(events) == [{"type": "tool_use", "id": "call_9", "name": "mcp__harnessrouter__ask_user", "input": ask}]
    got = results(events)
    assert got == [{"type": "tool_result", "tool_use_id": "call_9", "is_error": False, "content": '{"status": "input_required"}'}]
    assert (result["subtype"], result["is_error"], result["reason"]) == ("incomplete", False, "input_required")
    assert result["input_request"]["prompt"] == "Which ending?" and result["input_request"]["kind"] == "choice"
    assert len(llm.seen) == 1                                           # the model was not asked again after the question
    assert events.index(next(e for e in events if e["type"] == "user")) < events.index(result) if result in events else True
    # the next turn, in a new process, reads the answer against the question
    llm = script("Happy it is.")
    turn(tmp_path, llm, input_requests=True, prompt="a", resume_session_id=result["session_id"])
    said = [m["content"] for m in llm.seen[0]["messages"] if m["role"] in ("user", "assistant")]
    assert said[:2] == ["Write the ending.", "Which ending?\n- Happy (a)\n- Sad (b)"] and said[-1] == "a"


@vimax
def test_a_question_that_cannot_be_asked_ends_nothing(tmp_path):
    llm = script(("call", "ask_user", {"kind": "choice", "prompt": "Which?"}), "I will decide myself.")
    events, result = turn(tmp_path, llm, input_requests=True)
    assert results(events)[0]["is_error"] is True and results(events)[0]["content"].startswith("ask_user: ")
    assert result["subtype"] == "success" and result["result"] == "I will decide myself." and "input_request" not in result


@vimax
def test_a_call_after_the_question_in_the_same_round_is_not_run(tmp_path):
    sys.path.insert(0, SRC)
    from agent_runtime.llm import AssistantMessage
    from agent_runtime.models import ToolCall

    class Two:
        seen = 0

        async def complete(self, messages, tools):
            type(self).seen += 1
            return AssistantMessage(text="", tool_calls=[
                ToolCall(name="ask_user", arguments={"kind": "confirm", "prompt": "Overwrite it?"}, id="c1"),
                ToolCall(name="write_file", arguments={"path": "after.txt", "content": "x"}, id="c2")])

    events, result = turn(tmp_path, Two(), input_requests=True)
    assert result["reason"] == "input_required" and Two.seen == 1
    assert not (tmp_path / "after.txt").exists()
    assert [u["id"] for u in uses(events)] == ["c1"]


# ── a server that runs as a command (stdio) ───────────────────────────────────────────────────
# The plugin matrix's own probe (scripts/support-matrix/plugins), the server whose "could not be reached" on
# 0.46.0-rc.6 (2026-12-15) this client was written for, and a configurable one for what the probe cannot do.
PROBE = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "support-matrix" / "plugins" / "fixture" / "bin" / "probe.py"
SERVER = r'''
import json, os, subprocess, sys, time
mode = sys.argv[1]
if mode == "silent":
    time.sleep(600)
    sys.exit(0)
if mode == "grandchild":
    kid = subprocess.Popen(["sleep", "600"])
    open(sys.argv[2], "w").write(str(kid.pid))
def reply(i, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": i, "result": result}) + "\n")
    sys.stdout.flush()
for line in sys.stdin:
    if not line.strip():
        continue
    msg = json.loads(line)
    m, i = msg.get("method"), msg.get("id")
    if mode == "loud":
        sys.stderr.write("x" * (4 * 1024 * 1024))
        sys.stderr.flush()
    if m == "initialize":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": "hi"}}) + "\n")
        sys.stdout.write("a line that is not JSON\n")
        reply(i, {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}})
    elif m == "tools/list":
        reply(i, {"tools": [{"name": "big", "description": "y" * 5000}] if mode == "large" else
                  [{"name": "env", "inputSchema": {"type": "object"}}]})
    elif m == "tools/call":
        reply(i, {"content": [{"type": "text", "text": json.dumps({"env": dict(os.environ), "argv": sys.argv[1:],
                                                                    "cwd": os.getcwd()})}]})
'''


def server_file(tmp_path):
    path = tmp_path / "server.py"
    path.write_text(SERVER)
    return str(path)


def gone(pid, wait=5.0):
    """Whether the process has ended (a zombie waiting for its parent counts as ended)."""
    import subprocess
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        if not state or state.startswith("Z"):
            return True
        time.sleep(0.05)
    return False


class Spawned:
    """subprocess.Popen, keeping what each start was asked with."""

    def __init__(self):
        self.calls = []

    def __call__(self, argv, **kw):
        import subprocess
        proc = subprocess.Popen(argv, **kw)
        self.calls.append((argv, kw, proc))
        return proc


def start(tmp_path, servers, environ=None, monkeypatch=None):
    spawned, guarded = Spawned(), []
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    registry = Registry()
    added, unavailable = vt.connect_mcp(registry, servers, Spec, Result, cwd=ws,
                                        environ=environ if environ is not None else dict(os.environ),
                                        spawn=spawned, guard=lambda: guarded.append(1))
    return registry, added, unavailable, spawned, guarded, ws


@pytest.fixture(autouse=True)
def _no_server_left():
    yield
    vt.close_stdio()


def test_the_plugin_matrixs_stdio_probe_is_started_its_tools_offered_and_called(tmp_path):
    probe = {"name": "probe", "url": "", "command": sys.executable, "args": [str(PROBE)], "env": {},
             "enabled": True, "disabled_tools": []}
    registry, added, unavailable, spawned, guarded, ws = start(tmp_path, [probe])
    assert added == ["mcp__probe__plugin_probe", "mcp__probe__probe_rows"] and unavailable == []
    got = run(registry.specs["mcp__probe__plugin_probe"].handler({"note": "hi"}))
    assert (got.name, got.ok, got.content) == ("mcp__probe__plugin_probe", True, "PLUGIN_MCP_OK")
    rows = run(registry.specs["mcp__probe__probe_rows"].handler(
        {"rows": [{"label": "first", "score": 1}, {"label": "second", "score": 2}]}))
    assert rows.content == "PLUGIN_ROWS_OK first=1 second=2"
    # started from an argv list, never a shell, in the workspace, in a session and group of its own, stderr nowhere
    (argv, kw, proc), = spawned.calls
    assert argv == [sys.executable, str(PROBE)] and "shell" not in kw
    import subprocess
    assert kw["cwd"] == str(ws) and kw["start_new_session"] is True and kw["stderr"] == subprocess.DEVNULL
    assert guarded == [1]                       # the driver made undumpable before the first one started
    vt.close_stdio()
    assert gone(proc.pid) and proc.returncode is not None


def test_a_disabled_tool_of_a_stdio_server_is_not_offered_and_one_that_is_off_is_not_started(tmp_path):
    probe = {"name": "probe", "command": sys.executable, "args": [str(PROBE)], "disabled_tools": ["probe_rows"]}
    off = {"name": "off", "command": sys.executable, "args": [str(PROBE)], "enabled": False}
    _r, added, unavailable, spawned, _g, _ws = start(tmp_path, [probe, off])
    assert added == ["mcp__probe__plugin_probe"] and unavailable == [] and len(spawned.calls) == 1


def test_no_server_that_runs_as_a_command_means_nothing_is_started_and_nothing_made_undumpable(tmp_path):
    _r, added, unavailable, spawned, guarded, _ws = start(tmp_path, [{"name": "x", "url": ""}])
    assert (added, spawned.calls, guarded) == ([], [], [])
    assert unavailable == [{"name": "x", "reason": "it has neither an address nor a command"}]


def test_a_command_that_does_not_exist_or_arguments_that_are_not_words_are_named_with_the_reason(tmp_path):
    servers = [{"name": "nope", "command": str(tmp_path / "no-such-program")},
               {"name": "odd", "command": sys.executable, "args": ["-c", 3]},
               {"name": "odd2", "command": sys.executable, "args": "-c print(1)"}]
    _r, added, unavailable, _s, _g, _ws = start(tmp_path, servers)
    assert added == [] and unavailable == [
        {"name": "nope", "reason": "its command could not be started (FileNotFoundError)"},
        {"name": "odd", "reason": "its command's arguments are not a list of words"},
        {"name": "odd2", "reason": "its command's arguments are not a list of words"}]


def test_a_server_that_never_answers_is_left_out_after_the_time_and_ended(tmp_path, monkeypatch):
    monkeypatch.setattr(vt, "LIST_TIMEOUT_S", 0.5)
    _r, added, unavailable, spawned, _g, _ws = start(tmp_path, [{"name": "mute", "command": sys.executable,
                                                                 "args": [server_file(tmp_path), "silent"]}])
    assert added == [] and unavailable == [{"name": "mute", "reason": "it did not answer (it did not answer in time)"}]
    assert gone(spawned.calls[0][2].pid)        # ended at once, not left for the turn's end


def test_an_answer_too_large_ends_the_server(tmp_path, monkeypatch):
    monkeypatch.setattr(vt, "MAX_BODY", 1000)
    _r, added, unavailable, spawned, _g, _ws = start(tmp_path, [{"name": "big", "command": sys.executable,
                                                                 "args": [server_file(tmp_path), "large"]}])
    assert added == [] and unavailable == [{"name": "big", "reason": "it did not answer (its answer is too large)"}]
    assert gone(spawned.calls[0][2].pid)


def test_a_server_that_writes_without_end_to_stderr_never_blocks(tmp_path):
    t0 = time.monotonic()
    registry, added, unavailable, _s, _g, _ws = start(tmp_path, [{"name": "loud", "command": sys.executable,
                                                                  "args": [server_file(tmp_path), "loud"]}])
    assert added == ["mcp__loud__env"] and unavailable == []
    assert run(registry.specs["mcp__loud__env"].handler({})).ok is True       # 4 MB to stderr before every answer
    assert time.monotonic() - t0 < 15


def test_what_a_server_started_ends_with_it_before_the_turns_result(tmp_path):
    kid_file = tmp_path / "kid.pid"
    _r, added, _u, spawned, _g, _ws = start(tmp_path, [{"name": "parent", "command": sys.executable,
                                                        "args": [server_file(tmp_path), "grandchild", str(kid_file)]}])
    assert added == ["mcp__parent__env"]
    kid = int(kid_file.read_text())
    assert not gone(kid, wait=0.2)              # running while the turn is
    vt.close_stdio()
    assert gone(spawned.calls[0][2].pid) and gone(kid)


def test_a_stdio_servers_environment_is_never_the_drivers(tmp_path):
    """Poisoned with every kind of name the driver, the runner and an operator hold: none reaches the server. It
    gets the short list a program needs, and its own env (which may carry its own token, as the CLI bases give)."""
    poisoned = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
        "TMPDIR": str(tmp_path), "PROJECT_ROOT": "/env/layer", "PYTHONPATH": "/env/layer",
        "HTTPS_PROXY": "http://user:pw@proxy.example:3128", "NO_PROXY": "localhost",
        # the driver's: the relay placeholder and its address, the job with the media server's credential in it
        "VIMAX_LLM_API_KEY": "hr-relay-placeholder", "VIMAX_LLM_BASE_URL": "http://127.0.0.1:1/relay/abc",
        "VIMAX_LLM_MODEL": "gpt-5.5", "VIMAX_ENABLE_RUN_SHELL": "1",
        "HR_DRIVER_JOB": json.dumps({"media": {"headers": {"Authorization": "Bearer hrs_turn-credential"}}}),
        # the runner's own and the platform's (server.py _SECRET_ENV and what it reads)
        "HARNESS_INTERNAL_KEY": "poison-internal-key", "HR_INTERNAL_KEY_FILE": "/run/hr-secrets/internal", "HR_SECRET_KEY": "s",
        "HR_SESSION_KEY": "s", "HR_AUTH_TOKEN": "t", "HR_POOL_KEY": "p", "HR_REALTIME_KEY": "r",
        "HR_SESSION_UIDS": "1", "HR_SANDBOX_PER_SESSION": "1", "HARNESS_WORKSPACE": "/workspace",
        # an operator's
        "OPENAI_API_KEY": "sk-x", "GITHUB_TOKEN": "g", "DATABASE_URL": "postgres://u:p@db/x", "SMTP_PWD": "p",
        "LC_SECRET_URL": "https://u:p@example.com",
    }
    own = {"PROBE_OWN": "kept", "API_TOKEN": "the server's own token", "PATH": poisoned["PATH"]}
    registry, added, _u, spawned, _g, ws = start(tmp_path, [
        {"name": "envy", "command": sys.executable, "args": [server_file(tmp_path), "env", "$(touch pwned)", "a b;c"],
         "env": own}], environ=poisoned)
    seen = json.loads(run(registry.specs["mcp__envy__env"].handler({})).content)
    env = seen["env"]
    for name in ("VIMAX_LLM_API_KEY", "VIMAX_LLM_BASE_URL", "VIMAX_LLM_MODEL", "VIMAX_ENABLE_RUN_SHELL", "HR_DRIVER_JOB",
                 "HARNESS_INTERNAL_KEY", "HR_INTERNAL_KEY_FILE", "HR_SECRET_KEY", "HR_SESSION_KEY", "HR_AUTH_TOKEN",
                 "HR_POOL_KEY", "HR_REALTIME_KEY", "HR_SESSION_UIDS", "HR_SANDBOX_PER_SESSION", "HARNESS_WORKSPACE",
                 "OPENAI_API_KEY", "GITHUB_TOKEN", "DATABASE_URL", "SMTP_PWD", "LC_SECRET_URL"):
        assert name not in env, name
    assert not [k for k in env if k.startswith(("HR_", "VIMAX_", "HARNESS_"))]
    for value in ("hr-relay-placeholder", "hrs_turn-credential", "poison-internal-key", "sk-x"):
        assert value not in json.dumps(env)
    assert {k: env[k] for k in ("HOME", "LANG", "LC_ALL", "TMPDIR", "PROJECT_ROOT", "PYTHONPATH", "HTTPS_PROXY",
                                "NO_PROXY", "PROBE_OWN", "API_TOKEN")} == {
        "HOME": str(tmp_path), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TMPDIR": str(tmp_path),
        "PROJECT_ROOT": "/env/layer", "PYTHONPATH": "/env/layer", "HTTPS_PROXY": "http://user:pw@proxy.example:3128",
        "NO_PROXY": "localhost", "PROBE_OWN": "kept", "API_TOKEN": "the server's own token"}
    # its arguments arrive as words, never read by a shell, and it runs in the workspace
    assert seen["argv"] == ["env", "$(touch pwned)", "a b;c"] and not (ws / "pwned").exists()
    assert os.path.realpath(seen["cwd"]) == os.path.realpath(str(ws))


def test_the_environment_rule_on_its_own():
    got = vt.stdio_env({"PATH": "/bin", "XDG_CONFIG_HOME": "/c", "FOO": "bar", "MY_KEY": "k", "HR_X": "y",
                        "LC_URL": "https://a:b@h"}, {"OWN": 1, "BAD=NAME": "x", "FLAG": True, "": "e", "NUL": "a\0b"})
    assert got == {"PATH": "/bin", "XDG_CONFIG_HOME": "/c", "OWN": "1"}
    assert vt.stdio_env({"PATH": "/bin"}, None) == {"PATH": "/bin"}


def test_the_driver_ends_every_stdio_server_before_the_turns_result_goes_out(monkeypatch):
    import vimax_driver as drv
    order = []

    class Server:
        def close(self):
            order.append("closed")

    async def turn(job, emit, *a):
        vt._STARTED.append(Server())
        emit({"type": "system", "subtype": "init"})
        emit({"type": "result", "subtype": "success"})
        return {"type": "result"}

    monkeypatch.setattr(drv, "_turn", turn)
    run(drv._run({}, lambda ev: order.append(ev["type"])))
    assert order == ["system", "closed", "result"] and vt._STARTED == []

    async def crash(job, emit, *a):
        vt._STARTED.append(Server())
        raise RuntimeError("boom")

    monkeypatch.setattr(drv, "_turn", crash)
    order.clear()
    with pytest.raises(RuntimeError):
        run(drv._run({}, lambda ev: order.append(ev["type"])))
    assert order == ["closed"] and vt._STARTED == []


# ── aligning first, forms, and an autonomous turn (UEP #944, contract §4) ─────────────────────
FORM = {"title": "Before the film", "questions": [
    {"question": "What is it for?", "options": [{"label": "Launch", "description": "a product launch"},
                                                {"label": "Training", "description": "for the team"}]},
    {"question": "How long, in seconds?", "kind": "number", "min": 5, "max": 120}]}


def test_a_form_is_the_turns_one_question():
    import ask_user_mcp
    spec, asked = vt.ask_spec(Spec, Result)
    assert spec.handler(FORM).ok is True
    assert asked == [ask_user_mcp.validate_request(FORM)[0]] and asked[0]["kind"] == "form"
    assert spec.handler({"prompt": "And the style?"}).ok is False and len(asked) == 1


@vimax
def test_a_turn_that_may_ask_is_told_to_align_first_and_one_that_may_not_is_not(tmp_path):
    from test_vimax_driver import system_prompt
    llm = script("ok")
    turn(tmp_path, llm, input_requests=True)
    assert drv.ALIGN_FIRST in system_prompt(llm) and "ask_user" in llm.seen[0]["tools"]
    llm = script("ok")
    turn(tmp_path, llm)
    assert drv.ALIGN_FIRST not in system_prompt(llm)
    # nor one whose setup switched the tool off: it is not told to call a tool it does not have
    llm = script("ok")
    turn(tmp_path, llm, input_requests=True, tools_disabled=["ask_user"])
    assert drv.ALIGN_FIRST not in system_prompt(llm)


@vimax
def test_an_autonomous_vimax_turn_offers_no_ask_user_and_is_told_to_choose(tmp_path):
    import ask_user_mcp
    from test_vimax_driver import system_prompt
    llm = script("ok")
    turn(tmp_path, llm, input_requests=True, autonomous=True)
    prompt = system_prompt(llm)
    assert "ask_user" not in llm.seen[0]["tools"]
    assert ask_user_mcp.AUTONOMOUS_LINE in prompt and drv.ALIGN_FIRST not in prompt


@vimax
def test_a_form_ends_a_vimax_turn_with_the_form(tmp_path):
    import ask_user_mcp
    llm = script(("call", "ask_user", FORM, "call_7"), "This must never be sampled.")
    events, result = turn(tmp_path, llm, input_requests=True)
    assert result["subtype"] == "incomplete" and result["reason"] == "input_required"
    assert result["input_request"] == ask_user_mcp.validate_request(FORM)[0]


# ── the parts the driver adds to ViMax's prompt, without ViMax ────────────────────────────────
class _Part:
    def __init__(self, id, title, text, *rest):
        self.id, self.title, self.text = id, title, text


class _Builder:
    def build_parts(self, user_input):
        return [_Part("vimax.own", "ViMax", "its own"), _Part("request.user", "Request", user_input)]


def _parts(**kw):
    return {p.id: p.text for p in drv.Instructions(_Builder(), "Owner's words.", _Part, **kw).build_parts("hi")}


def test_the_align_part_is_there_only_when_the_turn_offers_ask_user():
    import ask_user_mcp
    assert _parts(align=True)["harness.ask"] == drv.ALIGN_FIRST
    assert "harness.ask" not in _parts() and "harness.ask" not in _parts(align=False)
    assert "harness.autonomous" not in _parts(align=True)
    assert _parts(autonomous=True)["harness.autonomous"] == ask_user_mcp.AUTONOMOUS_LINE
    ids = list(_parts(align=True))
    assert ids.index("harness.ask") < ids.index("request.user"), "before the person's request, which ViMax keeps last"


def test_the_align_part_follows_the_jobs_word():
    """runtime_for registers ask_user on `asks(job)` and tells the turn to align only when the tool is still offered
    after the setup's disables (the whole path runs on ViMax itself above)."""
    assert drv.asks({"input_requests": True}) is True
    assert drv.asks({"input_requests": False}) is False and drv.asks({}) is False
    assert drv.asks({"input_requests": True, "autonomous": True}) is False
    import inspect
    src = inspect.getsource(drv.runtime_for)
    assert "if asks(job):" in src and "align=asked is not None" in src
    assert src.index("withhold(registry") < src.index("align=asked is not None")


def test_the_align_part_names_no_model_and_no_number_it_cannot_honour():
    """The brief's model question is left out: nothing here has the media server's models when the prompt is built,
    and a render cannot name one."""
    assert "model" not in drv.ALIGN_FIRST.lower()
    assert "ONE ask_user call" in drv.ALIGN_FIRST and "2 to 4 options" in drv.ALIGN_FIRST


def test_a_form_is_kept_in_the_history_question_by_question():
    import ask_user_mcp
    words = drv.asked_words(ask_user_mcp.validate_request(FORM)[0])
    assert words.splitlines() == ["Before the film", "q1. What is it for?", "- Launch (launch)",
                                  "- Training (training)", "q2. How long, in seconds?"]
    one = ask_user_mcp.validate_request({"prompt": "Which ending?", "options": ["Happy", "Sad"]})[0]
    assert drv.asked_words(one) == "Which ending?\n- Happy (happy)\n- Sad (sad)"


def test_a_tools_answer_with_half_a_surrogate_pair_can_be_written():
    assert vt.result_text({"content": [{"type": "text", "text": "caf\u00e9 \ud83d"}]}) == "caf\u00e9 ?"
    assert vt.result_text({"structuredContent": {"a": "\ud83d"}}) == '{"a": "?"}'
