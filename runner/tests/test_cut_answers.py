"""A turn whose last answer was cut must not read as completed.

The relay sees how each model answer ended. An answer whose stream closed before its end fails the turn, and one that
stopped at the model's output limit leaves it incomplete, with what was said kept in both. Some servers never name an end
and only close the stream: there a clean close is an end, until that upstream has named one. Only the answer the person is
looking at counts: not a title's, not one that called a tool, not one the agent asked for again and got whole.
"""
import collections
import contextlib
import http.client
import http.server
import json
import pathlib
import sys
import threading
import time
import urllib.request
import uuid

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import answer_end  # noqa: E402
import server as rs  # noqa: E402

BROKE = "The model's answer broke off before its end. Send the message again."
HALF = "The report has three parts. First,"
CHAT = "/chat/completions"
GOOGLE = "/models/m:streamGenerateContent?alt=sse"


def _chat(text="", why=None, **more):
    return {"choices": [{"index": 0, "delta": {"content": text, **more}, "finish_reason": why}]}


def _google(text, why=None, **part):
    return {"candidates": [{"content": {"parts": [{"text": text, **part}]}, **({"finishReason": why} if why else {})}]}


SAID = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": HALF}}
RSAID = {"type": "response.output_text.delta", "delta": HALF}
STREAMS = {      # one answer as each API streams it: its events without an end, then how each end is told
    CHAT: ([_chat("The report has three "), _chat("parts. First,")], _chat(why="stop"), _chat(why="length")),
    "/messages": ([{"type": "message_start", "message": {"stop_reason": None}}, SAID],
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                  {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}}),
    "/responses": ([{"type": "response.created", "response": {"status": "in_progress"}}, RSAID],
                   {"type": "response.completed", "response": {"status": "completed"}},
                   {"type": "response.incomplete", "response": {"status": "incomplete",
                                                                "incomplete_details": {"reason": "max_output_tokens"}}}),
    GOOGLE: ([_google("Let me think", thought=True), _google(HALF)], _google("", "STOP"), _google("", "MAX_TOKENS")),
}


def answer(path, events, done=False, at=None):
    a = answer_end.begin(path)
    for e in events:
        a.line(f"data: {json.dumps(e)}".encode())
    if done:
        a.line(b"data: [DONE]")
    flags: dict = {}
    answer_end.keep(flags, a)
    if at is not None:
        a.at = at
    return flags


def ended(*routes, final=HALF):
    return answer_end.last_shown(routes, final)


@pytest.mark.parametrize("path", STREAMS)
def test_each_api_says_how_its_answer_ended(path):
    said, stop, length = STREAMS[path]
    assert ended(answer(path, said)) == "broken"
    assert ended(answer(path, [*said, stop])) == ""
    assert ended(answer(path, [*said, length])) == "length"


WHOLE = [(CHAT, {"choices": [{"index": 0, "message": {"content": HALF}, "finish_reason": "length"}]}),
         (CHAT, {"choices": [{"index": 0, "message": {"content": [{"type": "text", "text": HALF}]}, "finish_reason": "length"}]}),
         ("/messages", {"type": "message", "content": [{"type": "text", "text": HALF}], "stop_reason": "max_tokens"}),
         ("/responses", {"object": "response", "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"},
                         "output": [{"type": "message", "content": [{"type": "output_text", "text": HALF}]}]}),
         ("/models/m:generateContent", _google(HALF, "MAX_TOKENS"))]


@pytest.mark.parametrize("path,doc", WHOLE, ids=["chat", "chat parts", "messages", "responses", "google"])
def test_an_answer_that_was_not_streamed_says_it_too(path, doc):
    a = answer_end.begin(path)
    a.whole(doc)
    assert (a.text, a.end, a.tool) == (HALF, "length", False)


TOOLS = [(CHAT, _chat(tool_calls=[{"index": 0, "id": "c", "function": {"name": "ls"}}])),
         ("/messages", {"type": "content_block_start", "content_block": {"type": "tool_use", "id": "t", "name": "ls"}}),
         ("/responses", {"type": "response.output_item.added", "item": {"type": "function_call", "name": "ls"}}),
         (GOOGLE, {"candidates": [{"content": {"parts": [{"functionCall": {"name": "ls"}}]}}]})]


@pytest.mark.parametrize("path,call", TOOLS, ids=["chat", "messages", "responses", "google"])
def test_an_answer_that_called_a_tool_is_not_judged(path, call):
    assert ended(answer(path, [*STREAMS[path][0], call])) == ""


FAILED = {"type": "response.failed", "response": {"status": "failed", "error": {"code": "server_error"}}}


def test_a_response_that_failed_has_not_ended_its_answer():
    """The Responses API says `response.failed` when the answer broke off on its side: that is no end."""
    said = STREAMS["/responses"][0]
    assert ended(answer("/responses", [*said, FAILED])) == "broken"
    a = answer_end.begin("/responses")
    a.whole({"object": "response", "status": "failed", "error": {"code": "server_error"},
             "output": [{"type": "message", "content": [{"type": "output_text", "text": HALF}]}]})
    assert (a.text, a.end) == (HALF, "")


def test_a_provider_that_only_closes_the_stream_properly_has_ended_its_answer():
    """Some never give a reason. Their every answer would be broken otherwise."""
    assert ended(answer(CHAT, STREAMS[CHAT][0], done=True)) == ""
    assert ended(answer("/messages", [SAID, {"type": "message_stop"}])) == ""


def test_the_limit_is_kept_when_the_stream_is_closed_properly_after_it():
    assert ended(answer(CHAT, [*STREAMS[CHAT][0], _chat(why="length")], done=True)) == "length"


LONG = "The report has three parts, and the first of them says that"
STOP = _chat(why="stop")


def _turn(*answers):
    """Routes of a turn whose answers came in this order: (words, how it ended)."""
    more = {"stop": [STOP], "length": [_chat(why="length")], "tool": [TOOLS[0][1]], "": []}
    return [answer(CHAT, [_chat(words), *more[end]], at=float(i)) for i, (words, end) in enumerate(answers)]


@pytest.mark.parametrize("answers,final,how", [
    ([("Hello.", "stop"), (LONG, "")], f"Hello.\n{LONG}", "broken"),
    ([(LONG, ""), ("All of it.", "stop")], f"{LONG}\n\nAll of it.", ""),
    ([(LONG, ""), ("Report in parts", "stop")], LONG, "broken"),
    ([(LONG, "length"), ("Report in parts", "")], LONG, "length"),
    ([(LONG, "stop"), ("Report in parts", "")], LONG, ""),
    ([(LONG, ""), ("Report in parts", "stop")], f"Hello.\n{LONG}", ""),
    ([("word " * 100, ""), ("Many words", "stop")], "Hello. " + "word " * 100, "broken"),
], ids=["the last one", "asked again and got whole", "a title since", "a title since that broke", "only the title broke",
        "a title since, not all that is shown", "a title since, a long stretch"])
def test_the_answer_the_person_sees_is_the_one_that_counts(answers, final, how):
    assert ended(*_turn(*answers), final=final) == how


@pytest.mark.parametrize("old", ["OK", "Done.", LONG])
@pytest.mark.parametrize("cut", ["", "length"])
def test_a_good_answer_the_agent_reshaped_is_not_taken_for_an_earlier_one_that_was_cut(old, cut):
    """Its words are not found again as they came, and an earlier short answer fits the end of nearly anything."""
    for last, shown in ((f"**All set.** {old}", f"All set. {old}"), (f"*{old}*", f"{old}" if len(old) < 40 else f"So: {old}"),
                        ("The files are written.", f"The files are written.\n\n--\n{old}")):
        assert ended(*_turn((old, cut), ("", "tool"), (last, "stop")), final=shown) == "", shown


def test_words_said_whole_once_are_not_called_cut_for_being_said_twice():
    assert ended(*_turn(("Done.", ""), ("Done.", "stop"))[::-1], final="Done.") == ""
    assert ended(*_turn(("Done.", "stop"), ("Done.", "")), final="Done.") == ""


def test_words_are_compared_without_their_spacing_and_only_at_the_end():
    long = "word " * 5000
    assert ended(answer(CHAT, [_chat(long)]), final=long.replace(" ", "\n")) == "broken"
    assert ended(answer(CHAT, STREAMS[CHAT][0]), final=f"{HALF} and more of the agent's own") == ""
    assert ended(answer(CHAT, [_chat("")]), final="") == "" == ended(answer(CHAT, [_chat("")]), final="x")


@pytest.mark.parametrize("line", [b"data: {", b"data: 5", b"data: []", b'data: {"choices": 3}', b": note", b"",
                                  b'data: {"choices": [{"delta": {"content": [1]}}]}', b'data: {"candidates": {"a": 1}}'])
def test_a_line_of_another_shape_is_passed_over(line):
    a = answer_end.begin(CHAT)
    a.line(line)
    assert (a.text, a.end, a.tool) == ("", "", False)


def test_only_model_calls_are_read_and_only_the_last_few_are_kept():
    assert answer_end.begin("/models") is None and answer_end.begin("/embeddings") is None
    flags: dict = {}
    for _ in range(50):
        answer_end.keep(flags, answer_end.begin(CHAT))
    answer_end.keep(flags, None)
    assert len(flags["answers"]) == answer_end.KEPT


# ── what the relay keeps of a real call ───────────────────────────────────────────────────────────────────────────

@pytest.fixture
def relayed(monkeypatch):
    """One call through the relay, on a route of its own as each task has; the provider answers with these bytes, cut
    off if asked (`cut`: inside a chunk, or before the length it named). Gives the notes on the route."""
    monkeypatch.setattr(answer_end.Upstream, "named", collections.OrderedDict())
    reply: list = []

    class Provider(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            kind, data, cut = reply
            self.send_response(200)
            self.send_header("content-type", kind)
            if cut == "chunk":
                self.send_header("transfer-encoding", "chunked")
                data = b"%x\r\n" % len(data) + data + b"\r\n40\r\ndata: "
            else:
                self.send_header("content-length", str(len(data) + (50 if cut else 0)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass
    up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=up.serve_forever, daemon=True).start()

    def call(data: bytes, kind="text/event-stream", path=CHAT, cut="", key="made-up", model="m") -> dict:
        reply[:] = [kind, data, cut]
        base, token = rs._hermes_relay_route(f"http://127.0.0.1:{up.server_port}/v1", key)
        req = urllib.request.Request(base + path, json.dumps({"model": model, "messages": []}).encode(),
                                     {"authorization": f"Bearer {token}", "content-type": "application/json"})
        with contextlib.suppress(http.client.IncompleteRead):
            urllib.request.urlopen(req, timeout=10).read()
        return rs._HERMES_RELAY["routes"][token][2]
    yield call
    up.shutdown()
    up.server_close()


def _sse(*events, end="\n\n") -> bytes:
    return "\n\n".join(f"data: {json.dumps(e)}" for e in events).encode() + end.encode()


def test_the_relay_keeps_how_a_streamed_answer_ended(relayed):
    said = STREAMS[CHAT][0]
    assert ended(relayed(_sse(*said, _chat(why="stop")))) == ""
    assert ended(relayed(_sse(*said))) == "broken"
    assert ended(relayed(_sse(*said, _chat(why="length")))) == "length"
    assert ended(relayed(_sse(*said, _chat(why="length"), end=""))) == "length", "a last line that has no line end"


def test_the_relay_keeps_an_answer_that_was_not_streamed(relayed):
    def doc(**end):
        return json.dumps({"choices": [{"index": 0, "message": {"content": HALF}, **end}]}).encode()
    kept = relayed(doc(finish_reason="length"), kind="application/json")
    assert ended(kept) == "length"
    kept = relayed(doc(), kind="application/json")
    assert ended(kept) == "" and [a.text for a in kept["answers"]] == [HALF], "it came whole, whatever it leaves out"
    assert not relayed(b"not json", kind="application/json").get("answers")
    assert not relayed(doc(), kind="application/json", path="/embeddings").get("answers")


# ── a whole turn: a stand-in agent that ends well, on a route whose last answer was cut ───────────────────────────

INIT = {"type": "system", "subtype": "init", "session_id": "s"}
USED = {"input_tokens": 7, "output_tokens": 3}


@pytest.fixture
def turn(tmp_path):
    def run(flags, final=HALF, backend="claude", result=None, stop=None) -> dict:
        ws = tmp_path / "ws"
        ws.mkdir(exist_ok=True)
        rs._collected_at_turn_start(str(ws))
        steps = [INIT, {"type": "assistant", "message": {"content": [{"type": "text", "text": final}]}},
                 {"type": "result", "subtype": "success", "is_error": False, "result": final, "usage": dict(USED), **(result or {})}]
        tid = "cut-" + uuid.uuid4().hex
        rs._turns[tid] = {"status": "running", "events": [], "result": "", "done": False, "started": time.time(),
                          "backend": backend, "model": "m", "routes": [flags], **(stop or {})}
        script = ("import json,sys\nprint('banner 501 of a program', file=sys.stderr)\n"      # reads like a refusal
                  "for s in json.loads(sys.argv[1]): print(json.dumps(s))")
        rs._run_turn_proc(tid, [sys.executable, "-c", script, json.dumps(steps)], {"PATH": "/usr/bin:/bin"}, str(ws),
                          rs._claude_passthrough, "m")
        return rs._turns.pop(tid)
    return run


def _last(rec):
    return [e for e in rec["events"] if e.get("type") == "result"][-1]


def _said(rec):
    return "".join(b.get("text", "") for e in rec["events"] if e.get("type") == "assistant" for b in e["message"]["content"])


def test_a_turn_whose_answer_broke_off_is_failed_and_keeps_what_was_said(turn):
    rec = turn(answer(CHAT, STREAMS[CHAT][0]))
    assert (rec["status"], rec["error"], rec["reason"]) == ("failed", BROKE, "answer_broke_off")
    assert _said(rec) == HALF
    assert {k: _last(rec)["usage"][k] for k in USED} == USED


def test_a_turn_cut_at_the_output_limit_is_incomplete_and_keeps_its_answer(turn):
    rec = turn(answer(CHAT, [*STREAMS[CHAT][0], _chat(why="length")]))
    assert (rec["status"], rec["reason"], rec["result"]) == ("incomplete", "max_output_tokens", HALF)
    assert _last(rec)["is_error"] is False and _said(rec) == HALF
    assert {k: _last(rec)["usage"][k] for k in USED} == USED


SAYS = STREAMS[CHAT][0]


def test_three_tasks_on_a_server_that_never_names_an_end_are_done(turn, relayed, capsys):
    assert [turn(relayed(_sse(*SAYS)))["status"] for _ in range(3)] == ["done"] * 3
    assert capsys.readouterr().out.count("upstream names no end") == 1, "said once for the connection"


@pytest.mark.parametrize("cut", ["chunk", "length"])
def test_a_task_on_that_server_whose_connection_was_cut_is_failed(turn, relayed, cut):
    assert turn(relayed(_sse(*SAYS)))["status"] == "done"
    assert turn(relayed(_sse(*SAYS), cut=cut))["error"] == BROKE
    assert turn(relayed(_sse(*SAYS)))["status"] == "done", "a cut says nothing about how it ends its answers"


def test_the_first_answer_of_a_maker_s_own_api_is_judged(turn, relayed, monkeypatch):
    monkeypatch.setattr(answer_end, "_NAME_THEIR_ENDS", ("127.0.0.1",))
    assert turn(relayed(_sse(*SAYS)))["error"] == BROKE


def test_an_upstream_that_named_an_end_once_is_judged_from_then_on(turn, relayed):
    assert turn(relayed(_sse(*SAYS)))["status"] == "done"
    assert turn(relayed(_sse(*SAYS, _chat(why="stop"))))["status"] == "done"
    assert turn(relayed(_sse(*SAYS), key="another"))["status"] == "done"
    assert turn(relayed(_sse(*SAYS), model="another"))["status"] == "done"
    assert turn(relayed(_sse(*SAYS)))["error"] == BROKE
    assert turn(relayed(_sse(*SAYS)))["error"] == BROKE


def test_the_output_limit_counts_on_any_upstream(turn, relayed):
    assert turn(relayed(_sse(*SAYS, _chat(why="length"))))["status"] == "incomplete"


def test_an_answer_that_was_not_streamed_says_nothing_about_streams(turn, relayed):
    relayed(json.dumps({"choices": [{"message": {"content": HALF}, "finish_reason": "stop"}]}).encode(), kind="application/json")
    assert turn(relayed(_sse(*SAYS)))["status"] == "done"


@pytest.mark.parametrize("base,known", [("https://api.openai.com/v1", True), ("https://api.anthropic.com", True),
                                        ("https://generativelanguage.googleapis.com/v1beta/openai", True),
                                        ("https://mine.openai.azure.com/openai/v1", True),
                                        ("https://mine.cognitiveservices.azure.com/openai/v1", True), ("https://openai.azure.com/", False),
                                        ("https://api.openai.com.example.org/v1", False), ("https://notapi.openai.com/v1", False),
                                        ("http://127.0.0.1:8000/v1", False), ("", False)])
def test_only_the_makers_own_addresses_are_known_beforehand(base, known):
    assert answer_end.Upstream(base, "k", "m").names_its_ends() is known


def test_another_address_key_or_model_is_another_upstream(monkeypatch):
    monkeypatch.setattr(answer_end.Upstream, "named", collections.OrderedDict())
    answer_end.Upstream("http://a.example/v1", "k", "m").saw(True)
    answer_end.Upstream("http://a.example/v1", "k", "m").saw(False)
    known = {(b, k, m): answer_end.Upstream(f"http://{b}.example/v1", k, m).names_its_ends()
             for b in "ab" for k in "kx" for m in "my"}
    assert [who for who, yes in known.items() if yes] == [("a", "k", "m")]


def test_a_connection_behind_the_broker_is_known_again_by_the_gateway_s_name(turn, relayed, monkeypatch):
    monkeypatch.setattr(answer_end.Upstream, "names", collections.OrderedDict())
    for turn_key in ("turn-1", "turn-2", "turn-3"):
        answer_end.Upstream.behind(turn_key, " 0a1b")
    answer_end.Upstream.behind("elsewhere", " ffff")
    answer_end.Upstream.behind("maker", "api.openai.com 9c9c")
    answer_end.Upstream.behind("azure", ".openai.azure.com 9c9d")
    assert turn(relayed(_sse(*SAYS), key="turn-1"))["status"] == "done"
    assert turn(relayed(_sse(*SAYS, _chat(why="stop")), key="turn-2"))["status"] == "done"
    assert turn(relayed(_sse(*SAYS), key="turn-3"))["error"] == BROKE
    assert turn(relayed(_sse(*SAYS), key="turn-3", model="another"))["status"] == "done"
    assert turn(relayed(_sse(*SAYS), key="elsewhere"))["status"] == "done"
    assert turn(relayed(_sse(*SAYS), key="maker"))["error"] == BROKE
    assert turn(relayed(_sse(*SAYS), key="azure"))["error"] == BROKE
    assert not any("turn-" in k for k in answer_end.Upstream.names)


def test_only_so_many_names_are_kept_and_none_without_one(monkeypatch):
    monkeypatch.setattr(answer_end.Upstream, "names", collections.OrderedDict())
    monkeypatch.setattr(answer_end.Upstream, "KEPT", 3)
    answer_end.Upstream.behind("k", None)
    assert not answer_end.Upstream.names
    for n in range(9):
        answer_end.Upstream.behind(f"k{n}", "a.example 1")
    assert len(answer_end.Upstream.names) == 3


def test_a_turn_notes_the_gateway_s_name():
    assert rs.Auth(api_key="k", upstream="a.example 1").upstream == "a.example 1"
    source = pathlib.Path(rs.__file__).read_text()
    assert "answer_end.Upstream.behind(auth.api_key, auth.upstream)" in source


def test_an_upstream_is_kept_as_a_hash_and_only_so_many(monkeypatch):
    monkeypatch.setattr(answer_end.Upstream, "named", collections.OrderedDict())
    monkeypatch.setattr(answer_end.Upstream, "KEPT", 3)
    for n in range(9):
        answer_end.Upstream("https://a.example", "the-key", str(n)).saw(True)
    assert len(answer_end.Upstream.named) == 3 and "the-key" not in repr(vars(answer_end.Upstream("https://a.example", "the-key", "m")))


def test_a_turn_with_a_whole_answer_is_done(turn):
    assert turn(answer(CHAT, [*STREAMS[CHAT][0], _chat(why="stop")]))["status"] == "done"
    assert turn({})["status"] == "done"


def test_a_spoken_turn_is_not_judged(turn):
    assert turn(answer(CHAT, STREAMS[CHAT][0]), backend="realtime")["status"] == "done"


@pytest.mark.parametrize("how,status", [({"stop": {"cancelled": True}}, "cancelled"),
                                        ({"result": {"subtype": "error_max_turns"}}, "max_turns"),
                                        ({"result": {"subtype": "error", "is_error": True}}, "failed")],
                         ids=["stopped", "step limit", "failed"])
def test_an_end_with_its_own_reason_keeps_it(turn, how, status):
    rec = turn(answer(CHAT, STREAMS[CHAT][0]), **how)
    assert rec["status"] == status and rec.get("error") != BROKE
