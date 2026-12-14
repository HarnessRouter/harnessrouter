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


# TokenRouter's stream for one Claude tool call that follows text, as measured 2026-12-14 straight at
# api.tokenrouter.com/v1 (anthropic/claude-fable-5.2, one write_file tool, streamed); fields and order
# kept, the message and call ids shortened. Every delta of the call says index 1, and there is no 0.
def _tr(delta: str, finish: str = "null") -> bytes:
    return ('data: {"id":"msg_01","object":"chat.completion.chunk","created":1797221842,'
            '"model":"claude-fable-5-2","system_fingerprint":null,"choices":[{"delta":' + delta +
            ',"logprobs":null,"finish_reason":' + finish + ',"index":0}],"usage":null}').encode()


TR_STREAM = [
    _tr('{"content":"","role":"assistant"}'),
    _tr('{"content":"I\'ll create hello.txt with the single word HELLO."}'),
    _tr('{"tool_calls":[{"index":1,"id":"toolu_01","type":"function","function":{"name":"write_file","arguments":""}}]}'),
    _tr('{"tool_calls":[{"index":1,"type":"function","function":{"arguments":""}}]}'),
    _tr('{"tool_calls":[{"index":1,"type":"function","function":{"arguments":"{\\"path\\""}}]}'),
    _tr('{"tool_calls":[{"index":1,"type":"function","function":{"arguments":": \\"hello.txt\\", \\"content\\": \\"H"}}]}'),
    _tr('{"tool_calls":[{"index":1,"type":"function","function":{"arguments":"ELLO\\"}"}}]}'),
    _tr('{}', '"tool_calls"'),
]
FX_FLAGS = {"tool_index_fill": True, "choiceless_drop": True, "tool_finish_fix": True, "tool_index_dense": True}


def _merged(lines: list) -> dict:
    """The calls as a client that merges by index sees them: {index: (name, arguments)}."""
    out: dict = {}
    for line in lines:
        delta = json.loads(line.split(b"data:", 1)[1])["choices"][0]["delta"]
        for tc in delta.get("tool_calls") or []:
            name, args = out.get(tc["index"], ("", ""))
            fn = tc.get("function") or {}
            out[tc["index"]] = (name or fn.get("name") or "", args + (fn.get("arguments") or ""))
    return out


def test_tokenrouters_call_after_text_is_numbered_from_0_on_fxs_route():
    state: dict = {}
    got = [_rewrite_stream_line(line, FX_FLAGS, state) for line in TR_STREAM]
    calls = _merged(got)
    assert list(calls) == [0], calls                       # one call, numbered 0: no gap for fx to refuse
    name, args = calls[0]
    assert name == "write_file" and json.loads(args) == {"path": "hello.txt", "content": "HELLO"}
    # the text, the opening and the finish go through as they came
    assert got[0] is TR_STREAM[0] and got[1] is TR_STREAM[1] and got[-1] is TR_STREAM[-1]


def test_without_the_repair_the_measured_stream_keeps_its_gap():
    assert list(_merged(TR_STREAM)) == [1]                 # what fx refused (InvalidToolName)
    flags = {k: v for k, v in FX_FLAGS.items() if k != "tool_index_dense"}
    state: dict = {}
    assert list(_merged([_rewrite_stream_line(line, flags, state) for line in TR_STREAM])) == [1]


def test_a_stream_already_numbered_from_0_is_untouched_byte_for_byte():
    # claude-sonnet-5.5 on the same surface numbered the same call 0 (3 of 3)
    from server import _tool_index_dense_line
    state: dict = {}
    for line in [ln.replace(b'"index":1,', b'"index":0,') for ln in TR_STREAM]:
        assert _tool_index_dense_line(line, state) is line


def test_two_calls_keep_their_order_and_each_its_own_number():
    from server import _tool_index_dense_line
    state: dict = {}
    a = _tr('{"tool_calls":[{"index":1,"id":"toolu_a","type":"function","function":{"name":"ls","arguments":"{}"}}]}')
    b = _tr('{"tool_calls":[{"index":3,"id":"toolu_b","type":"function","function":{"name":"cat","arguments":""}}]}')
    b2 = _tr('{"tool_calls":[{"index":3,"type":"function","function":{"arguments":"{}"}}]}')
    a2 = _tr('{"tool_calls":[{"index":1,"type":"function","function":{"arguments":""}}]}')
    got = [_tool_index_dense_line(x, state) for x in (a, b, b2, a2)]
    assert [_calls(x)[0]["index"] for x in got] == [0, 1, 1, 0]


def test_each_choice_numbers_its_own_calls():
    from server import _tool_index_dense_line
    state: dict = {}
    for n in (0, 1):
        line = (b'data: {"choices":[{"delta":{"tool_calls":[{"index":2,"id":"t' + str(n).encode() +
                b'","function":{"name":"ls","arguments":"{}"}}]},"index":' + str(n).encode() + b'}]}')
        assert _calls(_tool_index_dense_line(line, state))[0]["index"] == 0


def test_the_dense_repair_runs_only_where_asked_and_fx_asks_for_it():
    assert _rewrite_stream_line(TR_STREAM[2], {}, {}) is TR_STREAM[2]
    assert _rewrite_stream_line(TR_STREAM[2], {"tool_index_fill": True}, {}) is TR_STREAM[2]
    assert _rewrites_stream_lines({"tool_index_dense": True}) is True
    base, tok = _hermes_relay_route("https://up.example/v1", "k", tool_index_dense=True)
    import server as S
    assert S._HERMES_RELAY["routes"][tok][2].get("tool_index_dense") is True
    src = (pathlib.Path(__file__).resolve().parents[1] / "server.py").read_text()
    fx = src.split("def _build_fx(", 1)[1].split("\ndef ", 1)[0]
    assert "tool_index_dense=True" in fx


# TokenRouter's Gemini stream for one tool call, as measured 2026-12-14 straight at api.tokenrouter.com/v1
# (google/gemini-3.7-flash, one write_file tool, streamed, 2 of 2); fields and order kept, ids and the
# usage details shortened. The call finishes `tool_calls`, and then come a choice with `content: ""` and
# one finishing `stop`, both with `usage: null`: fx 0.0.20 takes nothing after a finish but a chunk with
# usage (InconsistentFinishReason), so every Gemini artifact turn of fx's TokenRouter column failed.
def _trg(choices: str, usage: str = "null", fp: str = "null") -> bytes:
    return ('data: {"id":"chatcmpl-01","object":"chat.completion.chunk","created":1797223150,'
            '"model":"gemini-3.7-flash","system_fingerprint":' + fp + ',"choices":' + choices +
            ',"usage":' + usage + '}').encode()


TRG_STREAM = [
    _trg('[{"delta":{"content":"","role":"assistant"},"logprobs":null,"finish_reason":null,"index":0}]'),
    _trg('[{"delta":{"content":"I will create a file named hello.txt containing the text HELLO."},"logprobs":null,"finish_reason":null,"index":0}]'),
    _trg('[{"delta":{"content":"","tool_calls":[{"index":0,"id":"call_01","type":"function","function":{"name":"write_file",'
         '"arguments":"{\\"content\\":\\"HELLO\\",\\"path\\":\\"hello.txt\\"}"}}]},"logprobs":null,"finish_reason":"tool_calls","index":0}]'),
    _trg('[{"delta":{"content":""},"logprobs":null,"finish_reason":null,"index":0}]'),
    _trg('[{"delta":{},"logprobs":null,"finish_reason":"stop","index":0}]'),
    _trg('[]', '{"prompt_tokens":54,"completion_tokens":94,"total_tokens":148}', '""'),
    b'data: [DONE]',
]


def test_after_tokenrouters_gemini_finish_only_the_usage_trailer_reaches_fx():
    flags = {"tool_index_fill": True, "choiceless_drop": True, "tool_finish_fix": True,
             "tool_index_dense": True, "plain_stream": True}
    state: dict = {}
    got = [_rewrite_stream_line(line, flags, state) for line in TRG_STREAM]
    assert got[:3] == TRG_STREAM[:3]                       # the answer and its call, as they came
    assert got[3] == b"" and got[4] == b""                 # the two usage-less chunks after the finish
    trailer = json.loads(got[5][5:])
    assert trailer["choices"] == [] and trailer["usage"]["total_tokens"] == 148
    assert got[6] == b"data: [DONE]"
    # what fx keeps of it: one call, finishing tool_calls
    assert _merged([x for x in got[:3]]) == {0: ("write_file", '{"content":"HELLO","path":"hello.txt"}')}


def test_without_plain_stream_the_usage_less_chunks_reach_fx_after_the_finish():
    flags = {"tool_index_fill": True, "choiceless_drop": True, "tool_finish_fix": True, "tool_index_dense": True}
    state: dict = {}
    got = [_rewrite_stream_line(line, flags, state) for line in TRG_STREAM]
    assert got[3] == TRG_STREAM[3]                         # what fx refused (InconsistentFinishReason)


def test_fxs_route_asks_for_plain_stream():
    src = (pathlib.Path(__file__).resolve().parents[1] / "server.py").read_text()
    fx = src.split("def _build_fx(", 1)[1].split("\ndef ", 1)[0]
    assert "plain_stream=True" in fx
