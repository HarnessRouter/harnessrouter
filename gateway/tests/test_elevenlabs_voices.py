"""ElevenLabs retires its Default voices on 2026-12-31, and accounts created after March 2026 cannot use them at
all (#710). The catalog keeps every retired voice's name, mapped to the replacement ElevenLabs names for it, so a
caller who says "George" still gets a voice on any account, and nothing the gateway sends names a retired id."""
import json
import pathlib

CATALOG = json.loads((pathlib.Path(__file__).resolve().parents[1] / "media_catalog.json").read_text())

# ElevenLabs' retirement list: the 19 Default voices and their ids (help article "What are Default voices?").
RETIRED = {"Roger": "CwhRBWXzGAHq8TQ4Fs17", "Sarah": "EXAVITQu4vr4xnSDxMaL", "Laura": "FGY2WhTYpPnrIDTdsKH5",
           "Charlie": "IKne3meq5aSn9XLyUdCD", "George": "JBFqnCBsd6RMkjVDRZzb", "Callum": "N2lVS1w4EtoT3dr4eOWO",
           "River": "SAz9YHcvj6GT2YYXdXww", "Harry": "SOYHLrjzK2X1ezoPC6cr", "Liam": "TX3LPaxmHKxFdv7VOQHJ",
           "Alice": "Xb7hH8MSUJpSbSDYk0k2", "Matilda": "XrExE9yKIg1WjnnlVkGX", "Will": "bIHbv24MWmeRgasZH58o",
           "Jessica": "cgSgspJ2msm6clMCkdW9", "Eric": "cjVigY5qzO86Huf0OWal", "Chris": "iP95p4xoKVk53GoZ742B",
           "Brian": "nPczCjzI2devNBz1zQrb", "Daniel": "onwK4e9ZLuTAKqWW03F9", "Lily": "pFZP5JQG7iQjIQuC4Bku",
           "Bill": "pqHfZKP75CvOlQylNhV4"}


def _elevenlabs_tts() -> dict:
    cands = CATALOG["capabilities"]["text_to_speech"]["candidates"]
    (el,) = [c for c in cands if isinstance(c.get("voices"), dict) and "George" in c["voices"]]
    return el


def test_no_voice_the_gateway_can_send_is_a_retired_default_voice():
    voices = _elevenlabs_tts()["voices"]
    assert not set(voices.values()) & set(RETIRED.values())


def test_every_retired_name_still_answers_with_its_replacement():
    voices = _elevenlabs_tts()["voices"]
    for name in RETIRED:
        assert name in voices, name                       # a caller who says the old name still gets a voice
    assert voices["George"] == voices["Eldrin"] == "6WwXjDDEMyNmFG95zycZ"
    assert voices["Harry"] == voices["Kaelen"] == "10NkTYmU7tSz3Kkl3Lex"
    # the article's id for Callum's replacement answered voice_not_found; the Voice Library's is used
    assert voices["Callum"] == "5OSluWlAJntR1KG2pWaB"


def test_the_default_voice_is_the_replacement_for_george():
    el = _elevenlabs_tts()
    assert el["default_voice"] == "Eldrin" and el["voices"][el["default_voice"]] == "6WwXjDDEMyNmFG95zycZ"


def test_voices_not_on_the_retirement_list_are_unchanged():
    voices = _elevenlabs_tts()["voices"]
    assert voices["Bella"] == "hpp4J3VqNfWAUOO0d1Us" and voices["Adam"] == "pNInz6obpgDQGcFmaJgB"
    assert voices["Anna Su"] == "9lHjugDhwqoxA5MhX0az"
