"""A picture the model's provider refuses: the call goes once more without it, the model and the person are told, and nothing
else about the turn changes. Each wire format the relay speaks, whole and streamed answers; the wordings are the providers'
own (test_relay_images), Google's the one its API gives for a model without image input."""
import contextvars
import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server  # noqa: E402
from tests import test_codex_command_output, test_hermes_step_budget  # noqa: E402
from tests.test_relay_images import MISTRAL_SAYS, NEMOTRON_SAYS, _chat, _err, _messages, _responses  # noqa: E402

MODEL = "gpt-6.2-sol"
GOOGLE_SAYS = "Image input modality is not enabled for models/gemma-3-27b-it"
NO_PICTURES = "The model of this turn takes no pictures, so it did not see the ones in this conversation."


def _google(n: int, model: str) -> dict:
    """Google's native shape: a person's pictures, one as data and the rest as files, and one in a function's answer."""
    parts = [{"text": "look"}, {"inlineData": {"mimeType": "image/png", "data": "iVBO"}}]
    parts += [{"fileData": {"mimeType": "image/png", "fileUri": f"files/{i}"}} for i in range(n - 2)]
    answer = {"functionResponse": {"name": "read_file", "response": {"output": "s.png"},
                                   "parts": [{"inlineData": {"mimeType": "image/png", "data": "iVBO"}}]}}
    return {"contents": [{"role": "user", "parts": parts}, {"role": "user", "parts": [answer]}]}


FORMATS = {      # name: path, streamed path, body, the text part a picture becomes
    "chat": ("/chat/completions", "", _chat, {"type": "text"}),
    "responses": ("/responses", "", _responses, {"type": "input_text"}),
    "messages": ("/messages", "", lambda n, model: {**_messages(n), "model": model, "max_tokens": 9}, {"type": "text"}),
    "google": ("beta/models/{m}:generateContent", "beta/models/{m}:streamGenerateContent?alt=sse", _google, {}),
}


class _World:
    """One turn's route onto the relay, and an upstream that answers with `answers` in order, then plainly. An answer is
    (status, words), a body cut short (`cut`), or a connection closed without a word (None)."""

    def __init__(self, monkeypatch, fmt="responses", answers=(), backend="deepagents"):
        monkeypatch.setattr(server, "_IMAGES_CAP_SEEN", {})
        monkeypatch.setattr(server, "_PICTURES_REFUSED", {})
        self.fmt, self.sent, left = fmt, [], list(answers)
        sent = self.sent

        class Upstream(BaseHTTPRequestHandler):
            def do_POST(self):
                doc = json.loads(self.rfile.read(int(self.headers["content-length"])))
                sent.append(doc)
                now = left.pop(0) if left else (200, b'data: {"done": 1}\n\n' if doc.get("stream") or "alt=sse" in self.path
                                                else b'{"done": 1}')
                if now is None:
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                status, body = now[0], now[1] if isinstance(now[1], bytes) else _err(now[1])
                self.send_response(status)
                self.send_header("content-type", "text/event-stream" if body.startswith(b"data:") else "application/json")
                self.send_header("content-length", str(len(body) + (99 if "cut" in now else 0)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        self.up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        threading.Thread(target=self.up.serve_forever, daemon=True).start()
        self.root = f"http://127.0.0.1:{self.up.server_address[1]}"
        self.turn(backend)

    def turn(self, backend="deepagents", model=MODEL, session="s-pictures"):
        """Another turn of the same process."""
        self.rec = {"model": model, "routes": []}
        token = server._TURN_THINKING.set({"asked": "", "applied": "", "routes": self.rec["routes"], "backend": backend,
                                             "session": session})
        try:
            self.base, self.tok = (server._gemini_relay_route(self.root, "sk-key", model, model) if self.fmt == "google"
                                   else server._hermes_relay_route(self.root + "/v1", "sk-key"))
        finally:
            server._TURN_THINKING.reset(token)

    def body(self, n, model):
        return FORMATS[self.fmt][2](n, model)

    def call(self, n=3, stream=False, model=MODEL, **more):
        path, streamed, _b, _t = FORMATS[self.fmt]
        doc = {**self.body(n, model, **more), **({"stream": True} if stream and not streamed else {})}
        req = urllib.request.Request(self.base + (streamed if stream and streamed else path).format(m=model), method="POST",
                                     data=json.dumps(doc).encode(),
                                     headers={"authorization": f"Bearer {self.tok}", "x-goog-api-key": self.tok,
                                              "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except OSError:
            return 0, b""

    def pictures(self) -> list[int]:
        return [server._image_count(json.dumps(doc).encode()) for doc in self.sent]

    def note(self):
        said = server._pictures_note(self.rec)
        return said and said["text"]


@pytest.fixture
def world(monkeypatch):
    made: list[_World] = []

    def make(*a, **k):
        made.append(_World(monkeypatch, *a, **k))
        return made[-1]
    yield make
    for w in made:
        w.up.shutdown()
        w.up.server_close()


def _texts(x) -> list:
    if isinstance(x, dict):
        return ([x] if "text" in x and not isinstance(x["text"], (dict, list)) else []) + [t for v in x.values() for t in _texts(v)]
    return [t for v in x for t in _texts(v)] if isinstance(x, list) else []


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("fmt", list(FORMATS))
def test_a_refused_picture_goes_out_once_more_as_a_line_that_says_so(world, fmt, stream):
    w = world(fmt, [(400, GOOGLE_SAYS if fmt == "google" else NEMOTRON_SAYS)])
    status, said = w.call(3, stream=stream)
    assert status == 200 and b"done" in said
    assert w.pictures() == [3, 0]
    told = [t for t in _texts(w.sent[1]) if t["text"] == server._IMAGE_TEXT_ONLY]
    assert told == [{**FORMATS[fmt][3], "text": server._IMAGE_TEXT_ONLY}] * (2 if fmt == "google" else 3)
    if fmt == "google":                             # a function's answer takes no text among its parts
        answer = w.sent[1]["contents"][1]["parts"][0]["functionResponse"]
        assert answer == {"name": "read_file", "response": {"output": "s.png", "images": server._IMAGE_TEXT_ONLY}}
    assert w.note() == NO_PICTURES


@pytest.mark.parametrize("status,message", [
    (500, NEMOTRON_SAYS), (502, NEMOTRON_SAYS), (503, NEMOTRON_SAYS), (529, NEMOTRON_SAYS), (504, NEMOTRON_SAYS),
    (429, NEMOTRON_SAYS), (408, NEMOTRON_SAYS), (401, NEMOTRON_SAYS), (403, NEMOTRON_SAYS),
    (400, "Request contains an invalid argument."), (400, "This model does not support image generation")])
def test_no_other_refusal_takes_a_picture_out(world, status, message):
    w = world("responses", [(status, message)] * 6)
    assert w.call(3)[0] == status and set(w.pictures()) == {3}
    assert w.note() is None and server._IMAGES_CAP_SEEN == {}


@pytest.mark.parametrize("message", [
    "messages.0.content.1.image.source.base64: image exceeds 5 MB maximum: 6291456 bytes > 5242880 bytes",
    "The maximum image size is 2 MB", "Image dimensions exceed the maximum of 2 pixels", "Could not process image",
    "This model does not support image format bmp", "This model does not support the image_type image/bmp"])
def test_a_word_on_one_picture_is_no_word_on_how_many_the_model_takes(message):
    assert server._images_refused(_err(message)) is None


@pytest.mark.parametrize("fmt", list(FORMATS))
def test_a_call_nobody_answered_is_not_sent_again_without_its_pictures(world, fmt):
    w = world(fmt, [None] * 6)
    assert w.call(3)[0] != 200 and set(w.pictures()) == {3} and w.note() is None


def test_a_refusal_that_could_not_be_read_whole_takes_no_picture_out(world):
    w = world("responses", [(400, NEMOTRON_SAYS, "cut")] * 6)
    assert w.call(3)[0] != 200 and set(w.pictures()) == {3} and server._IMAGES_CAP_SEEN == {}


@pytest.mark.parametrize("fmt", list(FORMATS))
def test_a_second_refusal_goes_back_as_it_is(world, fmt):
    says = GOOGLE_SAYS if fmt == "google" else NEMOTRON_SAYS
    w = world(fmt, [(400, MISTRAL_SAYS.replace("8", "2")), (400, says), (400, says), (400, says)])
    assert w.call(3)[0] == 400
    assert w.pictures()[0] == 3 and set(w.pictures()[1:]) == {2}                   # taken out once per call


def test_a_refused_call_counts_only_where_the_provider_names_what_it_used(world):
    w = world("responses", [(400, NEMOTRON_SAYS)])
    w.call(3)
    assert not w.rec["routes"][0].get("usage")
    used = {"input_tokens": 1000, "output_tokens": 0, "total_tokens": 1000}
    w = world("responses", [(400, json.dumps({"error": {"message": NEMOTRON_SAYS}, "usage": used}).encode())])
    assert w.call(3)[0] == 200 and (w.rec["routes"][0].get("usage") or {}).get("input_tokens") == 1000


def test_one_line_names_the_base_and_the_model_and_nothing_of_the_conversation(world, capsys):
    w = world("responses", [(400, NEMOTRON_SAYS)])
    w.call(3)
    said = capsys.readouterr().out
    lines = [x for x in said.splitlines() if "pictures refused" in x]
    assert len(lines) == 1 and f"base=deepagents model={MODEL} status=400 sent=3 takes=0 count=1:" in lines[0]
    assert "make the deck" not in said and "base64" not in said and "s0.png" not in said


def test_the_line_counts(world, monkeypatch, capsys):
    w = world("responses", [(400, NEMOTRON_SAYS), (200, b'{"done": 1}'), (400, NEMOTRON_SAYS)])
    monkeypatch.setattr(server, "_images_learned", lambda _route: None)
    w.call(3)
    w.call(3)
    assert "count=2:" in capsys.readouterr().out


# ── what is kept, and for how long ──

def test_a_refusal_is_kept_for_an_hour_and_then_the_provider_is_asked_again(world, monkeypatch):
    w = world("responses", [(400, NEMOTRON_SAYS)])
    now, real = [0.0], time.monotonic
    monkeypatch.setattr(server.time, "monotonic", lambda: real() + now[0])
    w.call(3)
    w.call(3)
    assert w.pictures() == [3, 0, 0]                # kept: sent without them at once
    now[0] = server._IMAGES_CAP_KEEP_S - 60
    w.call(3)
    assert w.pictures() == [3, 0, 0, 0]
    now[0] = server._IMAGES_CAP_KEEP_S + 1
    w.call(3)
    assert w.pictures() == [3, 0, 0, 0, 3]          # the model takes them now


@pytest.mark.parametrize("fmt", ["responses", "google"])
def test_a_kept_refusal_is_of_that_model(world, fmt):
    w = world(fmt, [(400, GOOGLE_SAYS if fmt == "google" else NEMOTRON_SAYS)])
    w.call(3)
    w.turn(model="gpt-6.1-sol")
    w.call(3, model="gpt-6.1-sol")
    assert w.pictures() == [3, 0, 3] and w.note() is None


def test_a_kept_refusal_is_of_that_conversation(world):
    w = world("responses", [(400, NEMOTRON_SAYS)])
    w.call(3)
    w.turn(session="s-another")
    w.call(3)
    assert w.pictures() == [3, 0, 3] and w.note() is None
    w.turn()
    w.call(3)
    assert w.pictures() == [3, 0, 3, 0]


@pytest.mark.parametrize("own,after", [
    ({"output": "s.png"}, {"output": "s.png", "images": server._IMAGE_TEXT_ONLY}), ({}, {"images": server._IMAGE_TEXT_ONLY}),
    ({"images": ["s.png"]}, {"images": ["s.png"], "images_2": server._IMAGE_TEXT_ONLY}),
    ({"images": 3, "images_2": None, "n": 1}, {"images": 3, "images_2": None, "n": 1, "images_3": server._IMAGE_TEXT_ONLY})])
def test_a_line_in_a_functions_answer_never_takes_the_place_of_the_tools_own_field(own, after):
    """Google's native shape, with a tool that answers `images` itself; two pictures in one answer are one line."""
    part = {"inlineData": {"mimeType": "image/png", "data": "iVBO"}}
    body = json.dumps({"contents": [{"parts": [{"functionResponse": {"name": "f", "response": own, "parts": [part, part]}}]}]})
    once = server._fit_images(body.encode(), 0)
    assert json.loads(once)["contents"][0]["parts"][0]["functionResponse"] == {"name": "f", "response": after}


def test_a_smaller_limit_stays_and_refusals_no_longer_kept_are_let_go(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(server, "_IMAGES_CAP_SEEN", {})
    monkeypatch.setattr(server.time, "monotonic", lambda: now[0])
    server._images_learn(("h", "a"), 2)
    server._images_learn(("h", "a"), 8)
    assert server._images_learned(("h", "a")) == 2
    now[0] += server._IMAGES_CAP_KEEP_S + 1
    server._images_learn(("h", "b"), 2)
    assert list(server._IMAGES_CAP_SEEN) == [("h", "b")]


# ── the person's note ──

def test_a_later_turn_whose_pictures_are_left_out_at_once_says_it_too(world):
    w = world("responses", [(400, NEMOTRON_SAYS)])
    w.call(3)
    w.turn()
    assert w.note() is None
    w.call(3)
    assert w.pictures() == [3, 0, 0] and w.note() == NO_PICTURES


@pytest.mark.parametrize("n,words", [(2, "at most 2 pictures in one request"), (1, "at most 1 picture in one request")])
def test_a_model_with_a_limit_is_said_with_its_number(world, n, words):
    w = world("responses", [(400, MISTRAL_SAYS.replace("8", str(n)))])
    w.call(3)
    assert w.pictures() == [3, n] and words in w.note() and "earlier ones" in w.note()


def test_a_helper_model_that_takes_no_pictures_is_not_said_of_the_turns_own(world):
    w = world("responses", [(400, NEMOTRON_SAYS)])
    assert w.call(3, model="gpt-5.4-nano")[0] == 200 and w.pictures() == [3, 0] and w.note() is None


def test_a_vendors_spelling_of_the_turns_model_is_the_turns_model(world):
    w = world("responses", [(400, NEMOTRON_SAYS)])
    w.call(3, model="openai/" + MODEL)
    assert w.note() == NO_PICTURES


LEFT_OUT = [{"pictures_left_out": {MODEL: {"0"}}}]


def _ended(monkeypatch, rec_of) -> list:
    """The last two events of a turn whose route left its pictures out."""
    real = server._pictures_note
    monkeypatch.setattr(server, "_pictures_note", lambda rec: real({**rec, "model": MODEL, "routes": LEFT_OUT}))
    return [(e["type"], e.get("text")) for e in rec_of()["events"][-2:]]


AFTER_THE_RESULT = [("result", None), ("system", NO_PICTURES)]     # before it, the note would stand in for the answer


@pytest.mark.parametrize("failed", [False, True])
def test_a_command_turn_ends_with_the_note(monkeypatch, tmp_path, failed):
    def run():
        rec = server._turns["t-pictures"] = {"events": [], "status": "running", "done": False, "model": MODEL}
        said = {"type": "result", "subtype": "error" if failed else "success", "is_error": failed, "result": "An answer."}
        try:
            server._run_turn_proc("t-pictures", [sys.executable, "-c", f"import json; print(json.dumps({said!r}))"],
                                  dict(server.os.environ), str(tmp_path), lambda ev, state: [ev], MODEL)
        finally:
            server._turns.pop("t-pictures", None)
        return rec
    last = _ended(monkeypatch, run)
    assert last == ([("result", None)] if failed else AFTER_THE_RESULT)         # a failed turn's last word is its reason


def test_an_app_server_turn_ends_with_the_note(monkeypatch, tmp_path):
    assert _ended(monkeypatch, lambda: test_codex_command_output._turn(tmp_path, [])) == AFTER_THE_RESULT


def test_a_hermes_turn_ends_with_the_note(monkeypatch, tmp_path):
    rows = [{"role": "user", "content": "go"}, {"role": "assistant", "content": "An answer."}]
    assert _ended(monkeypatch, lambda: test_hermes_step_budget._run(
        monkeypatch, tmp_path, "pictures", rows, ["sh", "-c", "exit 0"])) == AFTER_THE_RESULT


@pytest.mark.parametrize("stuck", [True, False])
@pytest.mark.parametrize("base", ["command", "app-server", "hermes"])
def test_a_failed_turn_is_told_the_way_on_where_a_picture_is_why(monkeypatch, tmp_path, base, stuck):
    """Its reason is that sentence; what the harness itself said stays in the failure's detail."""
    real = server._pictures_stuck
    left = {"stuck"} if stuck else {"unread"}
    monkeypatch.setattr(server, "_pictures_stuck", lambda rec: real({**rec, "model": MODEL, "routes": [{"pictures_left_out": {MODEL: left}}]}))
    if base == "command":
        rec = server._turns["t-pictures"] = {"events": [], "status": "running", "done": False, "model": MODEL}
        said = {"type": "result", "subtype": "error", "is_error": True, "result": "API Error: 400"}
        server._run_turn_proc("t-pictures", [sys.executable, "-c", f"import json; print(json.dumps({said!r}))"],
                              dict(server.os.environ), str(tmp_path), lambda ev, state: [ev], MODEL)
        server._turns.pop("t-pictures", None)
    elif base == "app-server":
        monkeypatch.setattr(test_codex_command_output, "_FAKE", "raise SystemExit('API Error: 400')")
        rec = test_codex_command_output._turn(tmp_path, [])
    else:
        rec = test_hermes_step_budget._run(monkeypatch, tmp_path, "pictures", [{"role": "user", "content": "go"}],
                                           ["sh", "-c", "echo 'API Error: 400' >&2; exit 1"])
    assert rec["status"] == "failed" and (server._PICTURE_STUCK in rec["error"]) == stuck
    assert not stuck or rec["error"] == server._PICTURE_STUCK


def test_a_started_turn_names_its_base_and_its_conversation_on_its_routes():
    token = server._TURN_THINKING.set({"asked": "", "applied": "", "routes": [], "backend": "pi", "session": "s1"})
    try:
        assert server._turn_route({"model": "m"}) == {"model": "m", "backend": "pi", "session": "s1"}
    finally:
        server._TURN_THINKING.reset(token)


def test_a_turn_is_started_with_its_own_conversation_on_its_routes(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "WORKSPACE_ROOT", str(tmp_path))
    seen: list = []

    def read(*_a):
        seen.append(dict(server._TURN_THINKING.get()))
        raise RuntimeError("far enough")
    monkeypatch.setattr(server.tracecontext, "parse", read)
    with pytest.raises(RuntimeError, match="far enough"):
        contextvars.copy_context().run(server._start_turn, server.TurnReq(
            backend="claude", provider="anthropic", model=MODEL, prompt="hi"), "s-started")
    assert [(t["session"], t["backend"]) for t in seen] == [("s-started", "claude")]
