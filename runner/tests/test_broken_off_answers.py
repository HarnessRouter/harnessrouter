"""A provider that closes every answer before its end is not asked again without a pause, for as long as the turn runs.

A stream names its end (finish_reason, stop_reason, response.completed). Without one a client may take the answer for
one that goes on and ask again at once: opencode did, 843 times in 30 s. After twelve such answers in a row the relay
makes the next call wait, longer each time, and refuses nothing. Only the same question asked again counts: a server that
never names an end works well for an agent that brings something new each time. An answer with an end, or one that calls a tool, starts
the count again. A connection that breaks counts like one that closes. A client that hangs up while it waits is not answered, and no call is made for it.
"""
import http.client
import http.server
import json
import pathlib
import socket
import struct
import sys
import threading
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402

CHAT = {"choices": [{"index": 0, "delta": {"content": "Half"}, "finish_reason": None}]}
CALL = {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "ls", "arguments": "{}"}}]},
                     "finish_reason": None}]}
ASK = [{"role": "user", "content": "hi"}]
QUOTED = {"choices": [{"index": 0, "delta": {"content": '"finish_reason":"stop" "type":"response.completed"'}, "finish_reason": None}]}
SAID = {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Half"}}
BEGUN = {"type": "message_start", "message": {"id": "m1", "role": "assistant", "content": [], "stop_reason": None}}
BROKEN = {"chat": ("/chat/completions", [CHAT]), "its words name an end": ("/chat/completions", [QUOTED]),
          "nothing": ("/chat/completions", []), "messages": ("/messages", [BEGUN, SAID]),
          "responses": ("/responses", [{"type": "response.created", "response": {"status": "in_progress"}},
                                       {"type": "response.output_text.delta", "delta": "Half"}])}
WHOLE = {"chat": ("/chat/completions", [CHAT, {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]),
         "chat, a tool and no end": ("/chat/completions", [CALL]),
         "messages": ("/messages", [BEGUN, SAID, {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}]),
         "messages, a tool and no end": ("/messages", [BEGUN, {"type": "content_block_start", "index": 0,
                                                              "content_block": {"type": "tool_use", "id": "t1", "name": "ls"}}]),
         "responses": ("/responses", [{"type": "response.completed", "response": {"status": "completed"}}]),
         "responses, at its limit": ("/responses", [{"type": "response.incomplete", "response": {"status": "incomplete"}}]),
         "another API": ("/models/m:streamGenerateContent?alt=sse",
                         [{"candidates": [{"content": {"parts": [{"text": "All"}]}, "finishReason": "STOP"}]}]),
         "responses, a tool and no end": ("/responses", [{"type": "response.output_item.added",
                                                         "item": {"type": "function_call", "name": "ls"}}])}


@pytest.fixture
def relay():
    """ask(path, events, stream) sends one call through the relay; the provider answers it with those events."""
    answer, seen = [None, True], []

    class Provider(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            seen.append(self.path)
            events, stream = answer
            data = ("".join(f"data: {json.dumps(e)}\n\n" for e in events) if stream else json.dumps({"choices": []})).encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream" if stream else "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass
    up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    base, token = rs._hermes_relay_route(f"http://127.0.0.1:{up.server_port}/v1", "made-up")
    host, prefix = base.removeprefix("http://").split("/", 1)

    def send(path, asked=None):
        c = http.client.HTTPConnection(host, timeout=20)
        c.request("POST", f"/{prefix}{path}", json.dumps({"model": "m", "stream": True, **(asked or {"messages": ASK})}),
                  {"authorization": f"Bearer {token}", "content-type": "application/json"})
        return c

    def ask(path, events, stream=True, asked=None) -> bytes:
        answer[:] = [events, stream]
        c = send(path, asked)
        r = c.getresponse()
        body = r.read()
        assert r.status == 200
        c.close()
        return body
    yield type("Relay", (), {"ask": staticmethod(ask), "send": staticmethod(send), "seen": seen,
                             "flags": rs._HERMES_RELAY["routes"][token][2]})
    up.shutdown()
    up.server_close()


@pytest.fixture
def noted(monkeypatch):
    """The waits asked for, without waiting."""
    waits: list[float] = []
    real = rs._broken_off_wait

    def wait(n):
        waits.append(real(n))
        return 0.0
    monkeypatch.setattr(rs, "_broken_off_wait", wait)
    return waits


@pytest.mark.parametrize("kind", sorted(BROKEN))
def test_the_pause_grows_after_twelve_broken_answers_in_a_row(relay, noted, kind):
    for _ in range(20):
        relay.ask(*BROKEN[kind])
    assert noted == [0.0] * 12 + [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0, 30.0]
    assert len(relay.seen) == 20, "every call is made: none is refused"


@pytest.mark.parametrize("kind", sorted(WHOLE))
def test_an_answer_with_an_end_or_a_tool_starts_the_count_again(relay, noted, kind):
    for _ in range(15):
        relay.ask(*BROKEN["chat"])
    relay.ask(*WHOLE[kind])
    assert not relay.flags["broken_off"]
    relay.ask(*BROKEN["chat"])
    assert noted[-2:] == [4.0 * 2, 0.0]


def test_the_wait_has_a_top_however_many_there_were():
    assert rs._broken_off_wait(100_000) == 30.0


# ── the same question, or something new ───────────────────────────────────────────────────────────────────────────

def _looping(path):
    """What opencode 1.18 sent on each API while it looped: the half answer added to its history, and nothing else.
    On Messages the answers grow inside one message, and the cache marker moves along."""
    mark = {"cache_control": {"type": "ephemeral"}}
    for n in range(20):
        if path == "/responses":
            yield {"input": [{"role": "system", "content": "You are"}, {"role": "user", "content": [{"type": "input_text", "text": "do it"}]},
                             *[{"role": "assistant", "content": [{"type": "output_text", "text": "Half"}]}] * n]}
        elif path == "/messages":
            half = [{"type": "text", "text": "Half"} for _ in range(n)]
            if half:
                half[-1].update(mark)
            yield {"messages": [{"role": "user", "content": [{"type": "text", "text": "do it", **({} if n > 1 else mark)}]},
                                *([{"role": "assistant", "content": half}] if half else [])]}
        else:
            yield {"messages": [{"role": "system", "content": "You are"}, {"role": "user", "content": "do it"},
                                *[{"role": "assistant", "content": "Half"}] * n]}


def _working(path, results="text"):
    """An agent that writes its tool calls as plain text, or a turn whose results come as the API's own."""
    said: list = [{"role": "user", "content": "do it"}]
    for n in range(20):
        yield {"input" if path == "/responses" else "messages": list(said)}
        result = f"result {n}" if results == "text" else "ok"
        said += [{"role": "assistant", "content": "Half"},
                 {"role": "user", "content": result} if results == "text"
                 else {"type": "function_call_output", "call_id": f"c{n}", "output": result} if path == "/responses"
                 else {"role": "tool", "tool_call_id": f"c{n}", "content": result}]


@pytest.mark.parametrize("kind", ["chat", "messages", "responses"])
def test_a_client_that_only_adds_the_half_answer_asks_the_same_again(relay, noted, kind):
    path, events = BROKEN[kind]
    for asked in _looping(path):
        relay.ask(path, events, asked=asked)
    assert noted == [0.0] * 12 + [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0, 30.0]


@pytest.mark.parametrize("results", ["text", "its own"])
@pytest.mark.parametrize("kind", ["chat", "messages", "responses"])
def test_an_agent_that_works_on_a_server_that_never_names_an_end_never_waits(relay, noted, kind, results):
    path, events = BROKEN[kind]
    for asked in _working(path, results):
        relay.ask(path, events, asked=asked)
    assert len(noted) == 20 and set(noted) == {0.0}


def test_two_that_loop_side_by_side_are_both_counted(relay, noted):
    for _ in range(14):
        for who in ("one", "two"):
            relay.ask(*BROKEN["chat"], asked={"messages": [{"role": "user", "content": who}]})
    assert noted[-4:] == [1.0, 1.0, 2.0, 2.0]


def test_only_some_questions_are_kept(relay, noted):
    for n in range(rs._BROKEN_OFF_KEPT + 5):
        relay.ask(*BROKEN["chat"], asked={"messages": [{"role": "user", "content": str(n)}]})
    assert len(relay.flags["broken_off"]) == rs._BROKEN_OFF_KEPT


@pytest.mark.parametrize("body", [b"not json", b"[1]", b'"x"', b'{"input": "do it"}', b'{"messages": [1, null]}', b"{}"])
def test_a_request_of_another_shape_is_the_same_only_as_it_came(body):
    assert rs._brought(body) == rs._brought(body)


def test_a_question_asked_as_one_text_is_told_from_another():
    assert rs._brought(b'{"input": "one"}') != rs._brought(b'{"input": "two"}')


def test_an_answer_that_is_not_streamed_starts_the_count_again(relay, noted):
    for _ in range(13):
        relay.ask(*BROKEN["chat"])
    relay.ask("/chat/completions", [], stream=False)
    assert not relay.flags["broken_off"]


def test_many_whole_answers_never_wait(relay, noted):
    for _ in range(30):
        relay.ask(*WHOLE["chat"])
    assert set(noted) == {0.0}


def test_the_answer_reaches_the_client_as_it_came(relay):
    assert relay.ask(*BROKEN["chat"]) == f"data: {json.dumps(CHAT)}\n\n".encode()


def test_the_next_call_really_waits_and_is_then_made(relay, monkeypatch):
    monkeypatch.setattr(rs, "_broken_off_wait", lambda n: 0.6 if n else 0.0)
    relay.ask(*BROKEN["chat"])
    t0 = time.monotonic()
    relay.ask(*WHOLE["chat"])
    assert 0.6 <= time.monotonic() - t0 < 5 and len(relay.seen) == 2


def test_no_call_is_made_for_a_client_that_hung_up_while_it_waited(relay, monkeypatch):
    monkeypatch.setattr(rs, "_broken_off_wait", lambda n: 1.0 if n else 0.0)
    relay.ask(*BROKEN["chat"])
    c = relay.send("/chat/completions")
    time.sleep(0.3)
    c.sock.shutdown(socket.SHUT_RDWR)
    c.close()
    time.sleep(1.5)
    assert len(relay.seen) == 1


HALF = f"data: {json.dumps(CHAT)}\n\n".encode()
ENDED = HALF + b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'


def _break(conn, kind: str, said: bytes, stop: threading.Event) -> None:
    """An answer that says `said` and then goes away as `kind` names it, never with the stream's own end."""
    conn.recv(65536)
    conn.sendall(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ntransfer-encoding: chunked\r\n\r\n"
                 + b"%x\r\n" % len(said) + said + b"\r\n")
    if kind == "cut inside a chunk":
        conn.sendall(b"40\r\ndata: ")
    elif kind == "reset":
        time.sleep(0.2)         # the relay has read what was said
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    elif kind == "silence":
        stop.wait(5)
    elif kind == "keep-alive lines only":
        while not stop.wait(0.05):
            conn.sendall(b"3\r\n:\n\n\r\n")
    conn.close()


@pytest.mark.parametrize("kind", ["closed", "cut inside a chunk", "reset", "silence", "keep-alive lines only"])
@pytest.mark.parametrize("said,counted", [(HALF, [13]), (ENDED, [])], ids=["half", "ended first"])
def test_a_connection_that_breaks_counts_whichever_way_it_broke(noted, monkeypatch, kind, said, counted):
    """The relay leaves its loop another way here, with an error event for the client: a client that asks again at
    once waits all the same."""
    monkeypatch.setattr(rs, "HR_RELAY_UPSTREAM_TIMEOUT_S", 0.4)
    stop, up = threading.Event(), socket.create_server(("127.0.0.1", 0))

    def serve():
        while not stop.is_set():
            try:
                _break(up.accept()[0], kind, said, stop)
            except OSError:
                pass
    base, token = rs._hermes_relay_route(f"http://127.0.0.1:{up.getsockname()[1]}/v1", "made-up")
    flags = rs._HERMES_RELAY["routes"][token][2]
    flags["broken_off"] = {rs._brought(json.dumps({"messages": ASK}).encode()): 12}
    threading.Thread(target=serve, daemon=True).start()
    host, prefix = base.removeprefix("http://").split("/", 1)
    c = http.client.HTTPConnection(host, timeout=20)
    c.request("POST", f"/{prefix}/chat/completions", json.dumps({"model": "m", "stream": True, "messages": ASK}),
              {"authorization": f"Bearer {token}", "content-type": "application/json"})
    with pytest.raises(http.client.IncompleteRead) as cut:
        c.getresponse().read()
    stop.set()
    up.close()
    assert b"the provider stopped answering mid-stream" in cut.value.partial
    assert noted == [1.0] and list(flags["broken_off"].values()) == counted


def test_each_turn_counts_for_itself(relay, noted):
    for _ in range(15):
        relay.ask(*BROKEN["chat"])
    _base, token = rs._hermes_relay_route("http://127.0.0.1:9/v1", "made-up")
    assert not rs._HERMES_RELAY["routes"][token][2].get("broken_off")
