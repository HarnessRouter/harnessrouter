"""The caller's languages on a call: a hint for Gemini Live's transcript of what the caller says, from the call itself.

The model understands the caller in whatever language they speak. The words on screen are Gemini Live's own transcript
of the caller, and with nothing to go on it guesses each line's language: measured on gemini-3.8-live, an English
caller's "Perfect, thanks for confirming everything" came out as "perfecto Gracias. Por confirmar todo." So a call may
name the languages its caller speaks (the console sends the device's, as it sends its time zone), and a Realtime
Harness (0.2.5 and later) hands them to Gemini Live as inputAudioTranscription.languageCodes. An OpenAI call is given
none: its transcription takes one firm `language`, and a device's language is not always the caller's. The ports are
the gateway's own, as test_realtime_routes.py stands them in (its World).
"""
from __future__ import annotations

import pytest

from test_realtime_routes import GEMINI, _code, _refused, _with_gemini, gw, rp, w  # noqa: F401  (`w` is the fixture)


@pytest.fixture(autouse=True)
def _uhp_errors(monkeypatch):
    """The plane's refusals in the protocol's shape, as app.py installs them at import: a test file that reloads the
    plane before this one runs (test_realtime_harness.py) leaves its plain default in place."""
    monkeypatch.setattr(rp, "error", lambda *a, **k: gw.uhp_error(*a, **k))


# ── the parser is the harness's own rule ─────────────────────────────────────────────────────────
def test_languages_are_read_as_the_harness_reads_them_kept_as_written_once_in_order():
    assert rp.languages_of(["en-US", " es-MX ", "", "en-US", "cmn-Hans-CN"]) == ["en-US", "es-MX", "cmn-Hans-CN"]
    assert rp.languages_of("en-US, es ,,fr") == ["en-US", "es", "fr"]
    assert rp.languages_of(None) == [] and rp.languages_of("") == [] and rp.languages_of([]) == []
    assert rp.languages_of(["EN-us", "es-419", "ca-ES-valencia"]) == ["EN-us", "es-419", "ca-ES-valencia"]
    for bad in (["english"], ["en_US"], ["e"], ["en-"], ["en-US-toolongsubtag"], ["en-US-u-ca-gregory"], [7]):
        with pytest.raises(ValueError):
            rp.languages_of(bad)


def test_a_call_keeps_every_language_a_device_lists_and_refuses_more_than_it_takes_naming_both():
    many = [f"x{chr(97 + i)}" for i in range(20)]
    assert rp.call_languages(many) == many and not hasattr(rp, "MAX_LANGUAGES")
    assert rp.call_languages(",".join(many)) == many
    assert rp.call_languages(None) == [] and rp.call_languages(" , ") == []
    too_many = [f"x{chr(97 + i // 26)}{chr(97 + i % 26)}" for i in range(rp.MAX_LANGUAGE_ITEMS + 1)]
    with pytest.raises(Exception) as e:
        rp.call_languages(too_many)
    assert e.value.status_code == 422 and f"at most {rp.MAX_LANGUAGE_ITEMS} codes; this names 33" in str(e.value.detail)


def test_what_a_request_may_send_is_bounded_before_any_code_is_read():
    """A device lists a handful of languages. A list of 100,000 distinct codes (or a long string, or a long code) is
    refused at once: reading each one, deduping as it went, held the event loop for seconds (CAT and HR2, 12-03)."""
    import time
    many = [f"aa-{i:05d}" for i in range(100_000)]
    t = time.perf_counter()
    with pytest.raises(ValueError, match="at most 32"):
        rp.languages_of(many)
    with pytest.raises(ValueError, match="at most 512"):
        rp.languages_of(",".join(many))
    assert time.perf_counter() - t < 0.1
    thirty_two = [f"aa-{i:04d}" for i in range(32)]
    assert rp.call_languages(thirty_two) == thirty_two
    with pytest.raises(ValueError, match="at most 32"):
        rp.languages_of(thirty_two + ["bb"])
    with pytest.raises(ValueError):
        rp.languages_of(["en-" + "-".join(["abcdefgh"] * 4)])       # 39 characters: longer than any real code
    with pytest.raises(ValueError):
        rp.languages_of(["e" * 1_000_000])
    with pytest.raises(ValueError):
        rp.languages_of([{"a": 1}])


def test_more_than_thirty_two_is_refused_naming_the_field_before_anything_is_made(w):
    _with_gemini(w)
    e = _refused(lambda: w.create(model=GEMINI, languages=[f"aa-{i:04d}" for i in range(33)]))
    assert e.status_code == 422 and _code(e) == "invalid_input" and e.detail["param"] == "languages"
    assert [k for k in w.graph if k.startswith("hsess")] == [] and w.calls() == {} and w.rth.requests == []


# ── a call carries them ──────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("sent", [["en-US", "es-MX"], "en-US, es-MX", ["en-US", "es-MX", "en-US", " "]])
def test_a_gemini_call_hands_the_harness_the_callers_languages(w, sent):
    _with_gemini(w)
    w.create(model=GEMINI, languages=sent)
    assert w.rth.body()["harness"]["languages"] == ["en-US", "es-MX"]


def test_a_call_naming_nine_languages_hands_on_all_nine(w):
    _with_gemini(w)
    nine = ["en-US", "en-GB", "en", "es-MX", "es", "fr", "de", "it", "pt-BR"]
    w.create(model=GEMINI, languages=nine)
    assert w.rth.body()["harness"]["languages"] == nine


def test_an_openai_call_is_given_no_languages_its_transcription_would_take_the_first_as_firm(w):
    _with_gemini(w)
    w.create(model=rp.MODEL, languages=["en-US"])
    assert "languages" not in w.rth.body()["harness"]
    w.create(languages=["en-US"])                                             # the setup's own model: OpenAI's
    assert "languages" not in w.rth.body()["harness"]


@pytest.mark.parametrize("none", [None, [], "", " , "])
def test_a_call_naming_none_hands_on_none(w, none):
    _with_gemini(w)
    body = {} if none is None else {"languages": none}
    w.create(model=GEMINI, **body)
    assert "languages" not in w.rth.body()["harness"]


@pytest.mark.parametrize("bad", [["en-US", "english"], "en_US", ["en-US-u-ca-gregory"]])
def test_a_code_that_is_not_one_is_refused_naming_the_field_before_anything_is_made(w, bad):
    _with_gemini(w)
    e = _refused(lambda: w.create(model=GEMINI, languages=bad))
    assert e.status_code == 422 and _code(e) == "invalid_input" and e.detail["param"] == "languages"
    assert "is not a language code" in e.detail["message"]
    assert [k for k in w.graph if k.startswith("hsess")] == [] and w.calls() == {} and w.rth.requests == []
    assert w.cards == [] and gw._REALTIME_LOCKS == {}


def test_the_plane_refuses_a_bad_code_before_its_record_is_written():
    """A caller of the plane itself (not the route) is held to the same rule: nothing is put before the check."""
    class Ports:
        def __init__(self):
            self.puts = []

        async def put(self, sid, rec):
            self.puts.append(sid)
            return True

    import asyncio
    svc = rp.Service.__new__(rp.Service)
    svc.ports, svc.provider = Ports(), None
    with pytest.raises(Exception) as e:
        asyncio.run(svc.create({"org": "org-a"}, "chrn_a", {"default_model": GEMINI},
                               rp.SessionBody(languages=["not a code"])))
    assert e.value.status_code == 422 and e.value.detail["param"] == "languages"
    assert svc.ports.puts == []


def test_the_harness_mint_carries_languages_only_on_a_gemini_model():
    """HarnessRealtime.mint, the harness's request as it is built: Gemini Live takes the hint, OpenAI none."""
    import asyncio

    sent = []

    async def ask(method, path, body=None):
        sent.append(body)
        return 201, {"id": "rt_1", "connect": {"token": "t", "expires_at": "2030-01-01T00:00:00Z"}}

    class Gemini:
        async def configured(self, _model):
            return True

    h = rp.HarnessRealtime(None, key=lambda: "k", upstream=lambda _sid: ("https://up", "tok"), base="http://rth",
                           public="wss://pub", gemini=Gemini())
    h._ask = ask
    spec = dict(instructions="Hi.", tools=[], voice="Puck", max_minutes=5, session_id="hrrt_1", harness_id="chrn_a",
                languages=("en-US", "es"))
    asyncio.run(h.mint(rp.CallSpec(**spec, model=GEMINI)))
    assert sent[-1]["harness"]["languages"] == ["en-US", "es"]
    asyncio.run(h.mint(rp.CallSpec(**{**spec, "voice": "marin"}, model=rp.MODEL)))
    assert "languages" not in sent[-1]["harness"]
    asyncio.run(h.mint(rp.CallSpec(**{**spec, "languages": ()}, model=GEMINI)))
    assert "languages" not in sent[-1]["harness"]


def test_a_harness_takes_no_languages_of_its_own():
    """The languages are the call's, never a setup's: a harness write naming them is refused as an unknown field."""
    assert "languages" not in gw._harness_field_names()


def test_the_protocol_describes_languages_on_the_call_request():
    from test_bases_schema import _validator
    v = _validator("RealtimeSessionCreate")
    assert not list(v.iter_errors({"model": GEMINI, "time_zone": "Europe/Paris", "languages": ["en-US", "es"]}))
    assert not list(v.iter_errors({"languages": "en-US, es"}))
    assert list(v.iter_errors({"languages": 7}))


# ── the harness's askUser reaches the voice harness (UHP Tasks §3.2.2) ─────────────────────────────────
@pytest.mark.parametrize("stored,sent", [(None, True), ("true", True), ("false", False), ("False", False)])
def test_a_call_hands_the_harness_whether_it_may_put_a_question_on_the_screen(w, stored, sent):
    """A harness whose owner turned askUser off is given ask_user false, and the voice harness offers no question tool
    on the call; one that never set it may ask."""
    if stored is not None:
        w.graph["chrn_a"]["ask_user"] = stored
    w.create()
    assert w.rth.body()["harness"]["ask_user"] is sent
