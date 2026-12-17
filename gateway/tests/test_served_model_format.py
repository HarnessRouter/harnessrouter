"""`served_model` keeps the id as the provider reported it, with the vendor prefix added only where it is missing
and the vendor is known (#910). Cases run the whole path per base: what the CLI or the relay reports on the wire,
the runner's result event, the gateway's response."""
import importlib.util
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

_spec = importlib.util.spec_from_file_location("runner_server_for_format", Path(__file__).resolve().parents[2] / "runner" / "server.py")
rs = importlib.util.module_from_spec(_spec)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runner"))
_spec.loader.exec_module(rs)

USAGE = {"input_tokens": 3, "output_tokens": 2}


def _served(ev_model):
    """The served_model and its reason on the gateway's response for a result event carrying `ev_model`."""
    ev = {"type": "result", "result": "ok", "usage": USAGE}
    if ev_model is not None:
        ev["model"] = ev_model
    tr = gw._RespTranslator("resp_1", "gpt-5.4", None, True, 0.0)
    tr.feed(ev)
    obj = tr._response_obj("completed")
    return obj["served_model"], obj["served_model_reason"], obj["model"]


# (base, source, what the CLI reports, or the provider's answer the relay reads, expected served_model)
CLI = [
    ("claude", "cli", "claude-haiku-4-5-20251001", "anthropic/claude-haiku-4-5-20251001"),    # dated suffix kept
    ("claude", "cli", "claude-sonnet-4-6", "anthropic/claude-sonnet-4-6"),
    ("gemini", "cli", "gemini-3.8-flash", "google/gemini-3.8-flash"),                          # unprefixed on Gemini CLI
    ("gemini", "cli", "gemini-3.5-flash-001", "google/gemini-3.5-flash-001"),
    ("codex", "cli", "gpt-5.4", "openai/gpt-5.4"),
    ("codex", "cli", "gpt-5.4-mini", "openai/gpt-5.4-mini"),                                   # -mini is another model: kept whole
    ("pi", "cli", "openai/gpt-5.4", "openai/gpt-5.4"),                                         # already qualified: no second prefix
    ("hermes", "cli", "anthropic/claude-haiku-4.5", "anthropic/claude-haiku-4.5"),
    ("any", "cli", "acme-model-9", "acme-model-9"),                                            # unknown vendor: never guessed
    ("any", "cli", "claude-haiku-4-5-20251001-extra", "claude-haiku-4-5-20251001-extra"),      # not a version suffix: not matched
    ("any", "cli", "grok-4.7", "grok-4.7"),                                                    # two vendors carry it: never guessed
]
RELAY = [
    ("goose", "relay", b'{"id":"x","object":"chat.completion","model":"gpt-5.4-2026-08-01","choices":[]}', "openai/gpt-5.4-2026-08-01"),
    ("cline", "relay", b'data: {"id":"c","object":"chat.completion.chunk","model":"openai/gpt-5.4","choices":[]}\n\n', "openai/gpt-5.4"),
    ("qwen", "relay", b'{"type":"message_start","message":{"id":"m","model":"claude-sonnet-4-6"}}', "anthropic/claude-sonnet-4-6"),
    ("goose", "relay", b'{"id":"x","object":"chat.completion","model":"deepseek-v4-flash","choices":[]}', "deepseek/deepseek-v4-flash"),
    ("cline", "relay", b'{"id":"x","object":"chat.completion","model":"acme-model-9","choices":[]}', "acme-model-9"),
]


@pytest.mark.parametrize("base,source,reported,expected", CLI)
def test_what_the_cli_reports_keeps_its_exact_id_and_gains_only_a_known_missing_vendor(base, source, reported, expected):
    served, reason, asked = _served(reported)
    assert served == expected and reason is None
    assert served.endswith(reported.split("/")[-1])                    # the reported id is never rewritten, only prefixed
    assert asked == "gpt-5.4"                                          # UHP's `model` is untouched


@pytest.mark.parametrize("base,source,wire,expected", RELAY)
def test_what_the_relay_reads_off_the_providers_answer_is_qualified_the_same_way(base, source, wire, expected):
    reported = rs._served_model_in(wire)
    assert reported and expected.endswith(reported.split("/")[-1])
    served, reason, asked = _served(reported)
    assert served == expected and reason is None and asked == "gpt-5.4"


def test_a_base_whose_cli_and_relay_both_stay_silent_is_null_with_a_reason_not_a_guess():
    for silent in (None, ""):                                          # a CLI with no `model` on its result, and a relay that saw none
        served, reason, asked = _served(silent)
        assert served is None and reason == "not_reported" and asked == "gpt-5.4"


def test_the_prefix_is_added_once_and_an_already_qualified_id_is_returned_untouched():
    q = gw._qualify_served_model
    assert q("gpt-5.4") == "openai/gpt-5.4" and q(q("gpt-5.4")) == "openai/gpt-5.4"
    for qualified in ("openai/gpt-5.4", "somevendor/unknown-model", "~typesafe/jev-latest"):
        assert q(qualified) == qualified
    assert q("") == "" and q("  ") == "  "


def test_a_vendor_two_tables_disagree_on_is_not_chosen_for_the_caller():
    ambiguous = [n for n, v in gw._served_vendors().items() if len(v) > 1]
    assert ambiguous, "the tables name some model under two vendors (x-ai and spacexai for grok)"
    for name in ambiguous:
        assert "/" not in gw._qualify_served_model(name)


def test_the_realtime_stream_and_stored_turns_qualify_a_known_model_and_leave_an_unknown_one_as_reported(monkeypatch):
    # app.py installs the lookup on realtime_plane at import (some tests reload that module, so install it here too)
    assert "realtime_plane.qualify_served_model = _qualify_served_model" in Path(gw.__file__).read_text()
    monkeypatch.setattr(gw.realtime_plane, "qualify_served_model", gw._qualify_served_model)
    for harness_says, shown in (("gpt-5.4", "openai/gpt-5.4"), ("gpt-realtime-2.1", "gpt-realtime-2.1"),
                                ("openai/gpt-5.4", "openai/gpt-5.4")):
        cs = gw.realtime_plane.CallStream("hsess_s", "hrrt_c", "gpt-realtime-2.1")
        msg = {"id": "m1", "type": "message", "role": "assistant", "status": "completed",
               "content": [{"type": "output_text", "text": "Hi."}]}
        out = []
        for ev in ({"type": "response.created", "response": {"id": "r1", "input": []}},
                   {"type": "response.completed", "response": {"id": "r1", "status": "completed", "output": [msg],
                                                               "model": harness_says}}):
            out += cs.feed(ev)
        assert out[-1]["response"]["served_model"] == shown
        assert out[-1]["response"]["model"] == "gpt-realtime-2.1"          # what the call asked for, as asked


def test_a_hosted_table_filled_after_start_up_is_seen_and_cannot_leave_a_stale_unique_vendor(monkeypatch):
    """_hosted_models_refresh replaces the `harnessrouter` table after start-up. A map built before it must not
    keep a name unique that the refresh gave a second vendor (that would guess a prefix), and a model only the
    refresh knows must be qualified."""
    q = gw._qualify_served_model
    before = q("gpt-5.4"), q("zeta-1")
    assert before == ("openai/gpt-5.4", "zeta-1")
    monkeypatch.setitem(gw._VENDOR_MODELS, "harnessrouter",
                        {"acme/zeta-1": "acme/zeta-1", "otherco/gpt-5.4": "otherco/gpt-5.4"})
    assert q("zeta-1") == "acme/zeta-1"                     # a name only the refreshed table knows
    assert q("gpt-5.4") == "gpt-5.4"                        # now two vendors carry it: left as reported, not guessed
    monkeypatch.undo()
    assert q("gpt-5.4") == "openai/gpt-5.4" and q("zeta-1") == "zeta-1"


def test_an_edit_inside_a_table_that_keeps_its_size_is_seen_because_nothing_is_cached(monkeypatch):
    """The lookup is built from the tables on every call, so a same-size in-place edit (which a cache keyed on
    the tables' ids and lengths would miss) takes effect at once."""
    q = gw._qualify_served_model
    hosted = {"acme/zeta-1": "acme/zeta-1"}
    monkeypatch.setitem(gw._VENDOR_MODELS, "harnessrouter", hosted)
    assert q("zeta-1") == "acme/zeta-1"
    del hosted["acme/zeta-1"]
    hosted["acme/zeta-2"] = "acme/zeta-2"                   # same length, different content
    assert q("zeta-1") == "zeta-1" and q("zeta-2") == "acme/zeta-2"
    assert not hasattr(gw, "_SERVED_VENDORS") and not hasattr(gw, "_SERVED_VENDORS_KEY")


def test_building_the_lookup_on_each_call_is_cheap_enough_for_once_per_finished_turn():
    import time
    t0 = time.perf_counter()
    for _ in range(20):
        gw._served_vendors()
    per_call_ms = (time.perf_counter() - t0) / 20 * 1000
    assert per_call_ms < 50, per_call_ms
