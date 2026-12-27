"""One picture a provider refuses for itself, too large or nothing it can read: that one is left out, the others stay, the model
and the person are told, and the conversation is not stuck on it. The wordings are the providers' own, from their
documentation, their client libraries and their users' reports."""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server  # noqa: E402
from tests.test_pictures_refused import FORMATS, MISTRAL_SAYS, MODEL, NEMOTRON_SAYS, NO_PICTURES, _texts, _World  # noqa: E402

UNREAD, LARGE = server._PICTURE_LINES["unread"], server._PICTURE_LINES["large"]
AT = {      # where each provider says the first picture sits, in its own words for one it cannot read
    "chat": "Invalid image data. messages[0].content[1].image_url",
    "responses": "Invalid image data. (param: input[2].output[0].image_url)",
    "messages": "messages.0.content.0.tool_result.content.0.image.source.base64.data: Could not process image",
    "google": "Invalid value at 'contents[0].parts[1].inline_data': Provided image is not valid."}


def _pictures(doc) -> list[str]:
    """The pictures a request carries, by the number each was given (_World_.call)."""
    out: list[str] = []

    def walk(x):
        if isinstance(x, dict):
            if server._is_image_part(x):
                out.append(json.dumps(x).split("pic", 1)[1][0])
            else:
                [walk(v) for v in x.values()]
        elif isinstance(x, list):
            [walk(v) for v in x]
    walk(doc)
    return out


class _Own(_World):
    """The relay with every picture of the conversation a picture of its own; `same` are given the first one's data."""

    def body(self, n, model, same=()):
        doc, seen = json.loads(json.dumps(FORMATS[self.fmt][2](n, model))), [0]

        def number(x):
            for k, v in list(x.items()) if isinstance(x, dict) else list(enumerate(x)):
                if isinstance(v, dict) and server._is_image_part(v):
                    i = 0 if seen[0] in same else seen[0]
                    seen[0] += 1
                    x[k] = json.loads(json.dumps(v).replace("iVBO", f"pic{i}iVBO").replace("files/", f"files/pic{i}-"))
                elif isinstance(v, (dict, list)):
                    number(v)
        number(doc)
        return doc

    def seen(self) -> list[str]:
        return ["".join(_pictures(doc)) for doc in self.sent]


@pytest.fixture
def world(monkeypatch):
    made: list[_Own] = []
    monkeypatch.setattr(server, "_PICTURES_OUT", {})

    def make(*a, **k):
        made.append(_Own(monkeypatch, *a, **k))
        return made[-1]
    yield make
    for w in made:
        w.up.shutdown()
        w.up.server_close()


def _stream(*events) -> tuple[int, bytes]:
    return 200, b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in events)


# ── which picture goes ──

@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("fmt", list(FORMATS))
def test_the_picture_the_provider_names_goes_and_the_others_stay(world, fmt, stream):
    w = world(fmt, [(400, AT[fmt])])
    status, said = w.call(3, stream=stream)
    assert status == 200 and b"done" in said
    assert w.seen() == ["012", "12"]
    assert [t for t in _texts(w.sent[1]) if t["text"] == UNREAD] == [{**FORMATS[fmt][3], "text": UNREAD}]
    assert w.note() == server._PICTURE_NOTES["unread"]


@pytest.mark.parametrize("fmt", list(FORMATS))
def test_unnamed_only_the_most_recent_goes(world, fmt):
    w = world(fmt, [(400, "Could not process image")])
    assert w.call(3)[0] == 200 and w.seen() == ["012", "01"]
    assert UNREAD in json.dumps(w.sent[1]) and w.note() == server._PICTURE_NOTES["unread"]


@pytest.mark.parametrize("at", [
    "messages.0.content.1.image.source.base64.data: ",       # Anthropic's shape, of a request this relay did not send
    "messages[9].content[1].image_url: ", "messages[0].content[0].image_url: ", "messages[0].content[1]: ", "messages[0].content: ",
    "messages[0].content[-1].image_url: ", "messages[0].parts.content[1].image_url: ", "messages[0].role[1].image_url: "])
def test_a_place_that_is_not_for_certain_a_picture_of_this_request_is_no_place(world, at):
    w = world("chat", [(400, at + "Could not process image")])
    assert w.call(3)[0] == 200 and w.seen() == ["012", "01"]


def test_every_picture_a_refusal_names_goes(world):
    w = world("chat", [(400, AT["chat"] + "; messages[0].content[2].image_url: Could not process image")])
    assert w.call(3)[0] == 200 and w.seen() == ["012", "2"]


def test_the_same_picture_shown_twice_goes_twice(world):
    w = world("responses", [(400, AT["responses"])])
    assert w.call(3, same=(2,))[0] == 200 and w.seen() == ["010", "1"]


@pytest.mark.parametrize("message,kind", [
    ("messages.4.content.1.image.source.base64: image exceeds 5 MB maximum: 6291456 bytes > 5242880 bytes", "large"),
    ("messages.4.content.1.image.source.base64.data: At least one of the image dimensions exceed max allowed size: 8000 pixels", "large"),
    ("At least one of the image dimensions exceed max allowed size for many-image requests: 2000 pixels", "large"),
    ("The maximum image size is 2 MB", "large"), ("image_too_large", "large"), ("image_file_too_large", "large"),
    ("Could not process image", "unread"),
    ("messages.0.content.1.image.source.base64.data: Image does not match the provided media type image/jpeg", "unread"),
    ("The image was specified using the image/png media type, but the image appears to be a image/jpeg image", "unread"),
    ("messages.0.content.1.image.source.base64.media_type: Input should be 'image/jpeg', 'image/png', 'image/gif' or 'image/webp'", "unread"),
    ("You uploaded an unsupported image. Please make sure your image is valid.", "unread"),
    ("The image data you provided does not represent a valid image. Please check your input and try again.", "unread"),
    ("Invalid image data.", "unread"), ("Invalid base64 image_url.", "unread"), ("image_parse_error", "unread"),
    ("unsupported_image_media_type", "unread"), ("empty_image_file", "unread"),
    ("Unable to process input image. Please retry or report in https://developers.generativeai.google/guide/troubleshooting", "unread"),
    ("Provided image is not valid", "unread"), ("This model does not support image format bmp", "unread")])
def test_each_wording_is_read_for_what_it_says(world, message, kind):
    w = world("responses", [(400, message)])
    assert w.call(3)[0] == 200 and w.seen() == ["012", "01"]
    assert server._PICTURE_LINES[kind] in json.dumps(w.sent[1]) and w.note() == server._PICTURE_NOTES[kind]


@pytest.mark.parametrize("status,message", [
    *((s, "Could not process image") for s in (401, 403, 408, 429, 500, 502, 503, 504, 529)),
    (400, "Request contains an invalid argument."), (400, "This model does not support image generation"),
    (400, "image_content_policy_violation: your image was declined by our safety system"),
    (400, "failed_to_download_image: Error while downloading https://example.com/a.png"), (413, "Request body too large")])
def test_no_other_answer_takes_a_picture_out(world, status, message):
    w = world("responses", [(status, message)] * 6)
    assert w.call(3)[0] == status
    assert set(w.seen()) == {"012"} and w.note() is None and server._PICTURES_OUT == {}


# ── what is kept: that picture, on that conversation, for that model, for an hour ──

def test_the_picture_is_kept_out_for_an_hour_and_new_ones_go(world, monkeypatch):
    w = world("responses", [(400, AT["responses"])])
    now, real = [0.0], time.monotonic
    monkeypatch.setattr(server.time, "monotonic", lambda: real() + now[0])
    w.call(3)
    w.turn()
    assert w.note() is None
    w.call(4)                                       # at once, with the picture that came since; its person is told too
    assert w.seen() == ["012", "12", "123"] and w.note() == server._PICTURE_NOTES["unread"]
    now[0] = server._IMAGES_CAP_KEEP_S - 60
    w.call(3)
    now[0] = server._IMAGES_CAP_KEEP_S + 1
    w.call(3)
    assert w.seen()[3:] == ["12", "012"] and server._PICTURES_OUT == {}


def test_another_model_and_another_conversation_still_see_it(world):
    w = world("responses", [(400, AT["responses"])])
    w.call(3)
    w.call(3, model="gpt-6.1-sol")
    w.turn(session="s-another")
    w.call(3)
    w.turn()
    w.call(3)
    assert w.seen() == ["012", "12", "012", "012", "12"]


def test_what_is_kept_is_a_hash_and_a_kind(world):
    w = world("responses", [(400, AT["responses"])])
    w.call(3)
    assert [(len(k), kind) for k, (kind, _until) in server._PICTURES_OUT.items()] == [(32, "unread")]


def test_a_second_picture_is_kept_beside_the_first(world):
    w = world("responses", [(400, AT["responses"]), (200, b'{"done": 1}'), (400, "image_too_large")])
    w.call(3)
    w.call(3)
    w.call(3)
    assert w.seen() == ["012", "12", "12", "1", "1"]
    assert w.note() == f"{server._PICTURE_NOTES['large']} {server._PICTURE_NOTES['unread']}"


def test_an_unnamed_picture_whose_absence_did_not_help_is_not_kept(world):
    w = world("responses", [(400, "Could not process image")] * 6)
    assert w.call(3)[0] == 400 and w.seen()[0] == "012" and set(w.seen()[1:]) == {"01"}      # once per call, then it goes back
    assert server._PICTURES_OUT == {} and w.note() == server._PICTURE_STUCK


def test_an_unnamed_picture_refused_again_inside_a_200_is_not_kept(world):
    failed = {"type": "response.failed", "response": {"error": {"code": "image_parse_error", "message": "Could not process image"}}}
    w = world("responses", [_stream(failed), _stream(failed)])
    assert b"response.failed" in w.call(3, stream=True)[1] and w.seen() == ["012", "01"]
    assert server._PICTURES_OUT == {} and w.note() == server._PICTURE_STUCK


def test_a_named_one_is_kept_whatever_the_second_answer(world):
    w = world("responses", [(400, AT["responses"]), (503, "busy")])
    assert w.call(3)[0] == 503 and server._PICTURES_OUT
    w.call(3)
    assert w.seen() == ["012", "12", "12"]


def test_a_helper_models_picture_is_kept_out_and_not_said_of_the_turn(world):
    w = world("responses", [(400, AT["responses"])])
    for _ in range(2):
        assert w.call(3, model="gpt-5.4-nano")[0] == 200
    assert w.seen() == ["012", "12", "12"] and w.note() is None


# ── nothing left to take out: the person is told the way on ──

UNNAMED = "Could not process image"


def test_an_older_picture_nobody_names_is_said_with_the_way_on(world):
    w = world("responses", [(400, UNNAMED)] * 6)
    assert w.call(3)[0] == 400
    assert server._pictures_stuck(w.rec) == ("This conversation contains an image this model can't use. "
                                             "Start a new task, or switch to another model.")


@pytest.mark.parametrize("model,sent", [("gpt-6.1-sol", "012"), ("nemotron-3-super", "")])
def test_another_model_does_go_on_with_that_conversation(world, model, sent):
    """One that takes pictures is shown them all, one that reads text only gets the lines in their place."""
    w = world("responses", [(400, UNNAMED)] * 2)
    w.call(3)
    w.turn(model=model)
    assert w.call(3, model=model)[0] == 200 and w.seen()[-1] == sent and server._pictures_stuck(w.rec) == ""


@pytest.mark.parametrize("second", [(400, AT["responses"]), (400, MISTRAL_SAYS.replace("8", "1")), (400, "Request contains an invalid argument."),
                                    (500, UNNAMED), (429, UNNAMED), (401, UNNAMED)])
def test_a_second_answer_that_leaves_something_to_do_or_is_of_something_else_is_not_that(world, second):
    w = world("responses", [(400, UNNAMED)] + [second] * 5)
    assert w.call(3)[0] == second[0] and w.note() is None


@pytest.mark.parametrize("message,stuck", [(UNNAMED, True), (NEMOTRON_SAYS, True), ("Request contains an invalid argument.", False)])
@pytest.mark.parametrize("fmt", list(FORMATS))
def test_a_call_with_no_picture_this_relay_knows(world, monkeypatch, fmt, message, stuck):
    w = world(fmt, [(400, message)] * 6)
    monkeypatch.setattr(server, "_image_count", lambda _body: 0)
    assert w.call(3)[0] == 400 and bool(server._pictures_stuck(w.rec)) == stuck


def test_a_later_call_of_the_turn_that_goes_takes_it_back(world):
    w = world("responses", [(400, UNNAMED)] * 2)
    w.call(3)
    w.call(0, model="gpt-5.4-nano")                 # a helper model's call says nothing of the turn's own
    assert w.note() == server._PICTURE_STUCK
    w.call(0)
    assert w.note() is None


def test_a_later_call_that_fails_of_something_else_takes_it_back(world):
    w = world("responses", [(400, UNNAMED)] * 2 + [(500, "busy")] * 3)
    w.call(3)
    w.call(3)
    assert w.note() is None


def test_a_helper_models_is_not_the_turns(world):
    w = world("responses", [(400, UNNAMED)] * 6)
    assert w.call(3, model="gpt-5.4-nano")[0] == 400 and w.note() is None


# ── beside a limit on how many ──

def test_a_picture_left_out_for_itself_takes_no_place_of_the_limit(world):
    w = world("responses", [(400, "Could not process image"), (200, b'{"done": 1}'), (400, MISTRAL_SAYS.replace("8", "2"))])
    w.call(4)
    w.call(4)
    assert w.seen() == ["0123", "012", "012", "12"]
    assert "at most 2 pictures" in w.note() and server._PICTURE_NOTES["unread"] in w.note()


def test_a_model_that_takes_none_is_said_alone(world):
    w = world("responses", [(400, AT["responses"]), (200, b'{"done": 1}'), (400, NEMOTRON_SAYS)])
    w.call(3)
    w.call(3)
    assert w.seen()[-1] == "" and w.note() == NO_PICTURES


# ── inside a 200 ──

CREATED = [{"type": "response.created", "response": {"id": "r"}}, {"type": "response.in_progress", "response": {"id": "r"}}]
IN_A_STREAM = {     # what comes before the answer, then the refusal, each as its own API sends it
    "responses": [*CREATED, {"type": "response.failed", "response": {"id": "r", "status": "failed", "error": {
        "code": "image_parse_error", "message": AT["responses"]}}}],
    "chat": [{"id": "c", "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]},
             {"id": "c", "choices": [{"index": 0, "delta": {"content": ""}, "finish_reason": "error"}],
              "error": {"code": 400, "message": AT["chat"]}}],
    "messages": [{"type": "ping"}, {"type": "error", "error": {"type": "invalid_request_error", "message": AT["messages"]}}],
    "google": [{"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": AT["google"]}}]}
ANSWERED = {"responses": {"type": "response.output_text.delta", "delta": "Hi"}, "chat": {"choices": [{"delta": {"content": "Hi"}}]},
            "messages": {"type": "content_block_start", "content_block": {"type": "text", "text": ""}},
            "google": {"candidates": [{"content": {"parts": [{"text": "Hi"}]}}]}}


@pytest.mark.parametrize("fmt", list(FORMATS))
def test_a_refusal_inside_a_200_before_the_answer_is_the_same(world, fmt):
    w = world(fmt, [_stream(*IN_A_STREAM[fmt])])
    assert w.call(3, stream=True) == (200, b'data: {"done": 1}\n\n')         # nothing of the refused answer
    assert w.seen() == ["012", "12"] and w.note() == server._PICTURE_NOTES["unread"]


def test_a_model_that_says_so_inside_a_200_gets_no_pictures(world):
    failed = {"type": "response.failed", "response": {"error": {"code": "invalid_image", "message": NEMOTRON_SAYS}}}
    w = world("responses", [_stream(*CREATED, failed)])
    w.call(3, stream=True)
    assert w.seen() == ["012", ""] and w.note() == NO_PICTURES


@pytest.mark.parametrize("fmt", list(FORMATS))
def test_a_refusal_after_the_answer_began_goes_on_as_it_came(world, fmt):
    events = [*IN_A_STREAM[fmt][:-1], ANSWERED[fmt], IN_A_STREAM[fmt][-1]]
    w = world(fmt, [_stream(*events)])
    assert w.call(3, stream=True) == _stream(*events) and w.seen() == ["012"] and w.note() is None


@pytest.mark.parametrize("code", ["server_error", "rate_limit_exceeded", "overloaded_error", "api_error", 429, 500, 502, 503])
def test_a_providers_own_failure_inside_a_200_takes_no_picture_out(world, code):
    failed = {"type": "response.failed", "response": {"error": {"code": code, "message": "Could not process image"}}}
    w = world("responses", [_stream(*CREATED, failed)])
    assert b"response.failed" in w.call(3, stream=True)[1] and w.seen() == ["012"] and w.note() is None


def test_a_call_without_pictures_is_not_held(world, monkeypatch):
    def never(_up):
        raise AssertionError("looked at")
    monkeypatch.setattr(server, "_stream_head", never)
    w = world("chat", [_stream(*IN_A_STREAM["chat"])])
    assert w.call(0, stream=True)[0] == 200 and w.seen() == [""]


class _Slow:
    """A provider's answer in pieces, each after its wait; a piece that is an exception is raised."""
    status, headers = 200, {}

    def __init__(self, *pieces):
        self.pieces = list(pieces)

    def read1(self, _n=-1):
        if not self.pieces:
            return b""
        wait, piece = self.pieces.pop(0)
        time.sleep(wait)
        if isinstance(piece, Exception):
            raise piece
        return piece


def _head(*pieces):
    """What _stream_head makes of a stream: how long it held it, the refusal, and all of the answer it hands on."""
    t = time.monotonic()
    again, refused = server._stream_head(_Slow(*pieces))
    held, got = time.monotonic() - t, b""
    try:
        while chunk := again.read1(65536):
            got += chunk
    except OSError:
        got += b"<broken>"
    return held, refused, got


OPEN, TEXT = b'data: {"type": "response.created"}\n\n', b'data: {"type": "response.output_text.delta", "delta": "Hi"}\n\n'


def test_a_quiet_start_is_held_for_a_moment_only_and_nothing_is_lost(monkeypatch):
    monkeypatch.setattr(server, "_STREAM_HEAD_S", 0.05)
    held, refused, got = _head((0, OPEN), (0.4, TEXT), (0, TEXT))
    assert held < 0.3 and refused == b"" and got == OPEN + TEXT + TEXT


def test_an_answer_begun_is_handed_on_at_once():
    held, refused, got = _head((0, OPEN + TEXT[:20]), (0, TEXT[20:]), (0.4, TEXT))
    assert held < 0.3 and refused == b"" and got == OPEN + TEXT + TEXT


def test_a_refusal_in_two_pieces_is_read_whole():
    said = b'data: {"error": {"code": "image_parse_error", "message": "Could not process image"}}\n\n'
    assert b"Could not process image" in _head((0, OPEN + said[:30]), (0, said[30:]))[1]


@pytest.mark.parametrize("pieces,left", [(((0, OPEN), (0, ConnectionResetError("gone"))), OPEN + b"<broken>"), (((0, OPEN),), OPEN), ((), b"")])
def test_a_stream_that_ends_or_breaks_at_its_start_does_so_where_it_did(pieces, left):
    assert _head(*pieces)[1:] == (b"", left)


# ── booked and counted as the other refusals ──

@pytest.mark.parametrize("used", [True, False])
@pytest.mark.parametrize("fmt", list(FORMATS))
def test_a_refusal_inside_a_200_counts_once_wherever_its_stream_names_the_use(world, fmt, used):
    """Anthropic names it when the answer opens, a chat provider in each chunk, the other two with the refusal itself."""
    u = {"responses": {"input_tokens": 1000, "output_tokens": 0}, "chat": {"prompt_tokens": 1000, "completion_tokens": 0},
         "messages": {"input_tokens": 1000, "output_tokens": 0}, "google": {"promptTokenCount": 1000}}[fmt]
    chunk = {"id": "c", "object": "chat.completion.chunk", **({"usage": u} if used else {})}
    w = world(fmt, [_stream(*{
        "responses": [{"type": "response.failed", "response": {"error": {"code": "image_parse_error", "message": AT[fmt]},
                                                               **({"usage": u} if used else {})}}],
        "chat": [{**chunk, "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]},
                 {**chunk, "choices": [], "error": {"code": 400, "message": AT[fmt]}}],
        "messages": [{"type": "message_start", "message": {"id": "m", **({"usage": u} if used else {})}},
                     {"type": "error", "error": {"type": "invalid_request_error", "message": AT[fmt]}}],
        "google": [{"error": {"code": 400, "message": AT[fmt]}, **({"usageMetadata": u} if used else {})}]}[fmt])])
    assert w.call(3, stream=True)[0] == 200 and w.seen() == ["012", "12"]
    assert (w.rec["routes"][0].get("usage") or {}).get("input_tokens") == (1000 if used else None)


def test_the_refused_stream_counts_only_where_the_provider_names_a_use(world):
    for usage, booked in ((None, None), ({"input_tokens": 1000, "output_tokens": 0, "total_tokens": 1000}, 1000)):
        failed = json.loads(json.dumps(IN_A_STREAM["responses"][-1]))
        failed["response"].update({"usage": usage} if usage else {})
        server._PICTURES_OUT.clear()
        w = world("responses", [_stream(*CREATED, failed)])
        assert w.call(3, stream=True)[0] == 200 and w.seen() == ["012", "12"]
        assert (w.rec["routes"][0].get("usage") or {}).get("input_tokens") == booked


def test_one_line_says_which_kind_and_nothing_of_the_conversation(world, capsys):
    w = world("responses", [(400, AT["responses"] + " s0.png")])
    w.call(3)
    said = capsys.readouterr().out
    lines = [x for x in said.splitlines() if "pictures refused" in x]
    assert len(lines) == 1 and f"base=deepagents model={MODEL} status=400 sent=3 one=unread named=1 count=1:" in lines[0]
    assert "make the deck" not in said and "pic0" not in said and "s0.png" not in said
    assert not [k for k in server._PICTURES_OUT if k in said]


# ── beside the relay's other repairs ──

def test_a_thinking_level_on_trial_goes_without_the_picture_too(world):
    failed = {"type": "response.failed", "response": {"error": {"code": "image_parse_error", "message": AT["responses"]}}}
    w = world("responses", [_stream(*CREATED, failed), (400, "Unsupported value: reasoning.effort")])
    w.rec["routes"][0].update({"effort": "high", "effort_route": "openai"})
    assert w.call(3, stream=True, model="gpt-5.4")[0] == 200 and w.seen() == ["012", "12", "12"]
    assert ["reasoning" in doc for doc in w.sent] == [True, True, False]


def test_a_picture_refused_for_itself_in_a_tools_answer_takes_no_other_with_it(world):
    """The repair for a model that takes no picture in a tool's answer would leave out every one there is."""
    def looks(n, model):
        call = [{"role": "assistant", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "f", "arguments": "{}"}}
                                                     for i in range(n)]}]
        return {"model": model, "messages": call + [{"role": "tool", "tool_call_id": f"c{i}", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,pic{i}iVBO"}}]} for i in range(n)]}
    w = world("chat", [(400, "Could not process image")] * 6)
    w.body = lambda n, model, same=(): looks(n, model)
    assert w.call(3)[0] == 400 and w.seen()[0] == "012" and set(w.seen()[1:]) == {"01"}
