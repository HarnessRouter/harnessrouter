"""A streamed tool call that arrives with no `index` gets one, because a client merges by it.

THE BUG, found by vibe's Google column (2026-10-19, the artifact scenario, 211 s): the turn failed
with `Tool call chunk missing index` AFTER the model had answered and written nothing back. The
message is the CLIENT's — vibe 2.26.1 raises it in `core/types.py` while merging a streamed tool
call's chunks — and the cause is the PROVIDER's shape. MEASURED straight at
generativelanguage.googleapis.com/v1beta/openai (gemini-3.8-flash, one function tool, stream=true):

    "tool_calls":[{"extra_content":{"google":{"thought_signature":"…"}},
                   "function":{"arguments":"{\\"content\\":\\"HELLO\\",\\"path\\":\\"hello.txt\\"}",
                               "name":"write_file"},
                   "id":"call_4217092","type":"function"}]

No `index`, where OpenAI's streaming shape has one on every tool-call delta. The index is
positional information only the stream has, so the relay supplies it — the same standing as
`_usage_without_nulls`, which writes a null token count as 0 for a client whose parser takes only
a number there.
"""
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
from server import (_hermes_relay_route, _rewrite_stream_line,  # noqa: E402
                    _rewrites_stream_lines, _tool_call_index_line)

# The line as Google really sends it, fields and order kept.
GOOGLE = (b'data: {"choices":[{"delta":{"role":"assistant","tool_calls":[{"extra_content":'
          b'{"google":{"thought_signature":"EuYCCuMC"}},"function":{"arguments":'
          b'"{\\"content\\":\\"HELLO\\",\\"path\\":\\"hello.txt\\"}","name":"write_file"},'
          b'"id":"call_4217092","type":"function"}]},"index":0}],'
          b'"model":"gemini-3.8-flash","object":"chat.completion.chunk"}')


def _calls(line: bytes) -> list:
    obj = json.loads(line.split(b"data:", 1)[1])
    return obj["choices"][0]["delta"]["tool_calls"]


def test_the_index_is_supplied_and_nothing_else_is_touched():
    out = _tool_call_index_line(GOOGLE, {})
    call = _calls(out)[0]
    assert call["index"] == 0
    # everything the provider sent is still there, Google's own signature included
    assert call["id"] == "call_4217092" and call["type"] == "function"
    assert call["function"]["name"] == "write_file"
    assert json.loads(call["function"]["arguments"]) == {"content": "HELLO", "path": "hello.txt"}
    assert call["extra_content"]["google"]["thought_signature"] == "EuYCCuMC"
    assert json.loads(out.split(b"data:", 1)[1])["model"] == "gemini-3.8-flash"


def test_two_calls_in_one_answer_stay_two():
    line = (b'data: {"choices":[{"delta":{"tool_calls":['
            b'{"id":"call_a","type":"function","function":{"name":"ls","arguments":"{}"}},'
            b'{"id":"call_b","type":"function","function":{"name":"grep","arguments":"{}"}}'
            b']},"index":0}]}')
    calls = _calls(_tool_call_index_line(line, {}))
    assert [c["index"] for c in calls] == [0, 1]


def test_a_calls_later_chunks_keep_its_own_index():
    # the same call across three chunks: the id comes once, the arguments follow without it
    state: dict = {}
    first = _calls(_tool_call_index_line(
        b'data: {"choices":[{"delta":{"tool_calls":[{"id":"call_a","type":"function",'
        b'"function":{"name":"write_file","arguments":""}}]},"index":0}]}', state))
    more = _calls(_tool_call_index_line(
        b'data: {"choices":[{"delta":{"tool_calls":[{"function":{"arguments":"{\\"a\\":1}"}}]},'
        b'"index":0}]}', state))
    assert first[0]["index"] == 0 and more[0]["index"] == 0


def test_a_second_call_after_a_continuation_is_still_the_next_index():
    state: dict = {}
    _tool_call_index_line(b'data: {"choices":[{"delta":{"tool_calls":[{"id":"call_a",'
                          b'"function":{"arguments":""}}]},"index":0}]}', state)
    _tool_call_index_line(b'data: {"choices":[{"delta":{"tool_calls":[{"function":'
                          b'{"arguments":"{}"}}]},"index":0}]}', state)
    out = _calls(_tool_call_index_line(b'data: {"choices":[{"delta":{"tool_calls":[{"id":"call_b",'
                                       b'"function":{"arguments":"{}"}}]},"index":0}]}', state))
    assert out[0]["index"] == 1


def test_each_choice_counts_its_own_calls():
    state: dict = {}
    _tool_call_index_line(b'data: {"choices":[{"delta":{"tool_calls":[{"id":"a"}]},"index":0}]}', state)
    out = _tool_call_index_line(b'data: {"choices":[{"delta":{"tool_calls":[{"id":"b"}]},"index":1}]}',
                                state)
    obj = json.loads(out.split(b"data:", 1)[1])
    assert obj["choices"][0]["delta"]["tool_calls"][0]["index"] == 0


def test_an_index_the_provider_sent_is_never_overwritten():
    line = (b'data: {"choices":[{"delta":{"tool_calls":[{"index":3,"id":"call_a",'
            b'"function":{"name":"ls","arguments":"{}"}}]},"index":0}]}')
    assert _tool_call_index_line(line, {}) is line          # untouched, byte for byte
    assert _calls(line)[0]["index"] == 3


def test_a_line_with_no_tool_call_is_passed_through_byte_for_byte():
    for line in (b'data: {"choices":[{"delta":{"content":"hi"},"index":0}]}',
                 b'data: [DONE]',
                 b': OPENROUTER PROCESSING',
                 b'',
                 b'data: not json at all',
                 b'event: ping'):
        assert _tool_call_index_line(line, {}) is line


def test_the_repair_runs_only_where_the_route_asked_for_it():
    assert _rewrite_stream_line(GOOGLE, {}, {}) is GOOGLE
    assert _calls(_rewrite_stream_line(GOOGLE, {"tool_index_fill": True}, {}))[0]["index"] == 0


def test_a_route_carries_the_flag():
    base, tok = _hermes_relay_route("https://up.example/v1", "k", tool_index_fill=True)
    import server as S
    _up, _key, flags = S._HERMES_RELAY["routes"][tok]
    assert flags.get("tool_index_fill") is True
    plain_base, plain_tok = _hermes_relay_route("https://up.example/v1", "k")
    assert S._HERMES_RELAY["routes"][plain_tok][2].get("tool_index_fill") is False


def test_vibes_own_route_asks_for_it():
    # the one base measured to need it; its builder is where the flag is turned on
    src = (pathlib.Path(__file__).resolve().parents[1] / "server.py").read_text()
    vibe = src.split("def _build_vibe(", 1)[1].split("\ndef ", 1)[0]
    assert "tool_index_fill=True" in vibe


def test_every_rewrite_flag_is_named_in_the_gate_THAT_FORWARDS_THE_REWRITE():
    """The invariant that would have saved a column run.

    `_rewrite_stream_line` is only reached when the streaming loop decides to forward rewritten
    lines instead of the raw read, and that decision is its own expression. `tool_index_fill` was
    added to the rewriter, this file's other nine tests passed, and the Google column failed again
    with the identical error — because the gate still named only the two older flags, so the bytes
    went through untouched. Any flag the rewriter reads must turn the gate on too.

    The gate is one function now, _rewrites_stream_lines, shared by the streaming loop and the
    stream's last line (#382), so the expression is checked to be that function and the function is
    asked about each flag, rather than the expression's text searched for the flag's name.
    """
    import re
    src = (pathlib.Path(__file__).resolve().parents[1] / "server.py").read_text()
    rewriter = src.split("def _rewrite_stream_line(", 1)[1].split("\ndef ", 1)[0]
    read = set(re.findall(r'flags\.get\("([a-z_]+)"\)', rewriter))
    assert read, "the rewriter reads no flags; this test is looking at the wrong function"
    gate = src.split("out_lines = [] if", 1)[1].split("else None", 1)[0]
    assert gate.strip() == "_rewrites_stream_lines(flags)", gate
    tail = src.split("tail_bytes = _rewrite_stream_line(", 1)[0].rsplit("\n", 2)[-2]
    assert "_rewrites_stream_lines(flags)" in tail, tail   # the last line goes through the same gate
    missing = sorted(f for f in read if not _rewrites_stream_lines({f: True}))
    assert not missing, f"the rewriter acts on {missing}, which the gate never turns on"


# Azure OpenAI's opening chunk, as measured 2026-12-13 straight at <resource>.openai.azure.com/openai/v1
# (gpt-6-sol, streamed): no choice, the prompt filter's results, no usage. fx 0.0.20 refuses a chunk with
# no choice before the answer has finished (InvalidChunk); every Azure turn of fx's column failed so.
AZURE_OPENING = (b'data: {"choices":[],"created":0,"id":"","model":"","object":"",'
                 b'"prompt_filter_results":[{"prompt_index":0,"content_filter_results":{}}]}')
AZURE_TRAILER = (b'data: {"choices":[],"created":1,"id":"c1","model":"gpt-6-sol","object":"chat.completion.chunk",'
                 b'"usage":{"completion_tokens":4,"prompt_tokens":11,"total_tokens":15}}')
AZURE_TEXT = (b'data: {"choices":[{"content_filter_results":{},"delta":{"content":"OK"},"finish_reason":null,'
              b'"index":0}],"id":"c1","model":"gpt-6-sol","object":"chat.completion.chunk","usage":null}')


def test_the_choiceless_opening_chunk_is_dropped_and_nothing_else_is():
    flags = {"choiceless_drop": True}
    assert _rewrite_stream_line(AZURE_OPENING, flags, {}) == b""
    assert _rewrite_stream_line(AZURE_TRAILER, flags, {}) == AZURE_TRAILER     # usage kept
    assert _rewrite_stream_line(AZURE_TEXT, flags, {}) == AZURE_TEXT           # a choice never touched
    assert _rewrite_stream_line(AZURE_OPENING, {}, {}) is AZURE_OPENING         # only where asked


def test_a_route_that_drops_choiceless_chunks_forwards_the_rewrite():
    from server import _rewrites_stream_lines
    assert _rewrites_stream_lines({"choiceless_drop": True}) is True


def test_fxs_own_route_asks_for_both_repairs():
    src = (pathlib.Path(__file__).resolve().parents[1] / "server.py").read_text()
    fx = src.split("def _build_fx(", 1)[1].split("\ndef ", 1)[0]
    assert "tool_index_fill=True" in fx and "choiceless_drop=True" in fx


# Google's two chunks for one tool call, as measured 2026-12-13 straight at
# generativelanguage.googleapis.com/v1beta/openai (gemini-4-neon, one function tool, streamed).
GOOGLE_CALL = (b'data: {"choices":[{"delta":{"role":"assistant","tool_calls":[{"extra_content":{"google":'
               b'{"thought_signature":"sig"}},"function":{"arguments":"{\\"path\\":\\"hello.txt\\",\\"content\\":'
               b'\\"HELLO\\"}","name":"write_file"},"id":"call_1","type":"function"}]},"index":0}],"created":1,'
               b'"id":"g1","model":"gemini-4-neon","object":"chat.completion.chunk","usage":{"completion_tokens":27,'
               b'"prompt_tokens":111,"total_tokens":190}}')
GOOGLE_STOP = (b'data: {"choices":[{"delta":{"role":"assistant"},"finish_reason":"stop","index":0}],"created":1,'
               b'"id":"g1","model":"gemini-4-neon","object":"chat.completion.chunk","usage":{"completion_tokens":27,'
               b'"prompt_tokens":111,"total_tokens":190}}')
PLAIN_STOP = (b'data: {"choices":[{"delta":{"role":"assistant"},"finish_reason":"stop","index":0}],'
              b'"id":"g2","model":"gemini-4-neon","object":"chat.completion.chunk"}')


def _finish(line: bytes) -> str:
    return json.loads(line[5:])["choices"][0]["finish_reason"]


def test_a_stop_after_a_streamed_tool_call_finishes_as_tool_calls():
    flags, state = {"tool_index_fill": True, "tool_finish_fix": True}, {}
    first = _rewrite_stream_line(GOOGLE_CALL, flags, state)
    assert _calls(first)[0]["index"] == 0
    assert _finish(_rewrite_stream_line(GOOGLE_STOP, flags, state)) == "tool_calls"


def test_a_plain_answers_stop_and_routes_that_did_not_ask_are_untouched():
    assert _rewrite_stream_line(PLAIN_STOP, {"tool_finish_fix": True}, {}) == PLAIN_STOP
    state = {}
    _rewrite_stream_line(GOOGLE_CALL, {"tool_index_fill": True}, state)
    assert _finish(_rewrite_stream_line(GOOGLE_STOP, {"tool_index_fill": True}, state)) == "stop"


def test_the_finish_repair_forwards_the_rewrite_and_fx_asks_for_it():
    from server import _rewrites_stream_lines
    assert _rewrites_stream_lines({"tool_finish_fix": True}) is True
    src = (pathlib.Path(__file__).resolve().parents[1] / "server.py").read_text()
    fx = src.split("def _build_fx(", 1)[1].split("\ndef ", 1)[0]
    assert "tool_finish_fix=True" in fx
