"""The realtime driver on Gemini Live: a typed turn on a google connection, through the Realtime Harness's Gemini wire.

What these pin:

  the driver posts the placeholder to the mint and reads Gemini's token from its answer (`name`, auth_tokens/…); it
      opens the Live API's constrained method with that token as `Authorization: Token …`, and the placeholder
      reaches nothing but the mint
  the session is told the harness's instructions and tools (each BLOCKING, so a call, its result and the answer are
      one turn), in audio with its transcript, the one modality these models answer in; the turn's text is that
      transcript
  the events are claude's stream-json, as for any provider: init, tool_use, tool_result, the answer, a result with
      the provider's usage (thinking counted as output); no served model, since the Live API names none
  a second turn replays the first, the tool call and its result as parts of the earlier turns
  a Realtime Harness that predates Gemini Live fails a google turn in words, before anything is minted

They run on a Realtime Harness that speaks Gemini Live (its `gemini` module, 0.2.0 on), the one docker/locks/realtime.lock.txt
pins, and skip on one that does not: the scripted provider below needs no key.
"""
import asyncio
import http.server
import json
import pathlib
import socket
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
pytest.importorskip("realtime_harness", reason="the Realtime Harness is installed on a venv of its own, not here")
pytest.importorskip("realtime_harness.gemini", reason="this Realtime Harness predates Gemini Live")
websockets = pytest.importorskip("websockets")

import realtime_driver as drv  # noqa: E402

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "realtime" / "mcp_weather.py"
PLACEHOLDER = "hr-relay-00000000-gemini"
TOKEN = "auth_tokens/test-ephemeral"
MODEL = "gemini-3.8-live"
USAGE = {"promptTokenCount": 546, "responseTokenCount": 30, "totalTokenCount": 576, "thoughtsTokenCount": 37,
         "promptTokensDetails": [{"modality": "TEXT", "tokenCount": 304}, {"modality": "AUDIO", "tokenCount": 222}],
         "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 30}]}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeGemini:
    """The Live API's BidiGenerateContent, as much as a typed turn uses: a weather question with the weather tool
    declared is a call, and its result is answered; "which city" names the last city the session mentions; anything
    else is "Hello." Each connection's headers, setup and turns are kept."""

    def __init__(self):
        self.sessions: list[dict] = []
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._main, daemon=True)

    def __enter__(self):
        self._thread.start()
        assert self._ready.wait(10)
        return self

    def __exit__(self, *exc):
        self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(10)

    def _main(self):
        asyncio.set_event_loop(self._loop)
        self._stop = asyncio.Event()

        async def serve():
            async with websockets.serve(self._serve, "127.0.0.1", 0) as srv:
                self.url = (f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}/ws/google.ai.generativelanguage.v1beta."
                            "GenerativeService.BidiGenerateContentConstrained")
                self._ready.set()
                await self._stop.wait()
        self._loop.run_until_complete(serve())

    async def _serve(self, ws):
        s = {"headers": {k.lower(): v for k, v in ws.request.headers.raw_items()}, "setup": None, "turns": []}
        self.sessions.append(s)

        async def send(m):
            await ws.send(json.dumps(m))

        async def say(text):
            for w in text.split(" "):
                await send({"serverContent": {"modelTurn": {"parts": [{"inlineData": {"mimeType": "audio/pcm;rate=24000",
                                                                                      "data": "AAAA"}}]},
                                              "outputTranscription": {"text": w + " "}}})
            await send({"serverContent": {"generationComplete": True}})
            await send({"serverContent": {"turnComplete": True}, "usageMetadata": USAGE})

        def text_of(t):
            return " ".join(str(p.get("text") or json.dumps(p.get("functionCall") or p.get("functionResponse") or ""))
                            for p in t.get("parts") or [])
        try:
            async for raw in ws:
                m = json.loads(raw)
                if "setup" in m:
                    s["setup"] = m["setup"]
                    await send({"setupComplete": {}})
                elif "clientContent" in m:
                    s["turns"] += m["clientContent"].get("turns") or []
                    asked = text_of(s["turns"][-1])
                    tools = [d["name"] for t in s["setup"].get("tools") or [] for d in t.get("functionDeclarations") or []]
                    if "weather" in asked.lower() and "weather" in tools:
                        await send({"toolCall": {"functionCalls": [{"id": "fc_1", "name": "weather", "args": {"city": "Paris"}}]}})
                    elif "which city" in asked.lower():
                        said = " ".join(text_of(t) for t in s["turns"][:-1])
                        await say("You asked about Paris." if "Paris" in said else "I do not know.")
                    else:
                        await say("Hello.")
                elif "toolResponse" in m:
                    r = m["toolResponse"]["functionResponses"][0]
                    s["turns"].append({"role": "user", "parts": [{"functionResponse": r}]})
                    await say("Paris is clear and 18 degrees." if "18" in json.dumps(r["response"]) else "No answer.")
        except websockets.ConnectionClosed:
            return


class Mint:
    """The relay's mint as the driver sees it: Gemini's token, as `name`."""

    def __init__(self):
        self.requests: list[dict] = []
        me = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("content-length") or 0)
                me.requests.append({"path": self.path, "auth": self.headers.get("authorization"),
                                    "body": json.loads(self.rfile.read(n) or b"{}")})
                raw = json.dumps({"name": TOKEN}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass
        self._srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self._srv.server_address[1]}/v1/auth_tokens"
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()

    def close(self):
        self._srv.shutdown()


@pytest.fixture
def mint():
    m = Mint()
    yield m
    m.close()


@pytest.fixture(scope="module")
def mcp_url():
    port = free_port()
    proc = subprocess.Popen([sys.executable, str(FIXTURE), str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 20
    while time.time() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.1)
    else:
        proc.kill()
        pytest.skip("the test tool server did not start")
    yield f"http://127.0.0.1:{port}/mcp"
    proc.terminate()
    proc.wait(timeout=10)


def turn(tmp_path, fake, mint, **job):
    events: list[dict] = []
    base = {"cwd": str(tmp_path), "model": MODEL, "prompt": "Say hello.", "provider": "google",
            "mint_url": mint.url, "api_key": PLACEHOLDER, "ws_url": fake.url}
    return events, drv.run_turn({**base, **job}, emit=events.append)


def kinds(events):
    out = []
    for e in events:
        if e["type"] in ("assistant", "user"):
            out += [c["type"] for c in e["message"]["content"]]
        else:
            out.append(e["type"] if e["type"] != "system" else f"system/{e['subtype']}")
    return out


def test_a_google_turn_runs_the_tool_and_answers_in_claudes_stream_json_with_the_providers_usage(tmp_path, mint, mcp_url):
    with FakeGemini() as fake:
        events, result = turn(tmp_path, fake, mint, prompt="What is the weather in Paris?", agent_doc="Be brief.",
                              mcp_servers=[{"name": "weather desk", "url": mcp_url}])
        s = fake.sessions[0]
    assert kinds(events) == ["system/init", "tool_use", "tool_result", "text", "result"]
    assert events[1]["message"]["content"][0]["name"] == "mcp__weather_desk__weather"
    assert json.loads(events[2]["message"]["content"][0]["content"]) == {"city": "Paris", "sky": "clear", "celsius": 18}
    assert result["subtype"] == "success" and result["result"] == "Paris is clear and 18 degrees."
    # the Live API names no served model, so none is reported; the usage is the provider's, thinking as output
    assert "model" not in result
    assert result["usage"] == {"input_tokens": 546, "output_tokens": 30 + 37}
    # the placeholder went to the mint and nowhere else; the socket opened with the token
    (req,) = mint.requests
    assert req["auth"] == f"Bearer {PLACEHOLDER}" and req["path"] == "/v1/auth_tokens"
    assert s["headers"]["authorization"] == f"Token {TOKEN}" and PLACEHOLDER not in json.dumps(s["headers"])
    setup = s["setup"]
    assert setup["model"] == f"models/{MODEL}" and setup["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert setup["outputAudioTranscription"] == {} and setup["systemInstruction"]["parts"][0]["text"].startswith("Be brief.")
    decls = {d["name"]: d for t in setup["tools"] for d in t["functionDeclarations"]}
    assert "weather" in decls and decls["weather"]["behavior"] == "BLOCKING"
    kept = json.loads((tmp_path / ".harness" / "realtime" / result["session_id"] / "items.json").read_text(encoding="utf-8"))
    assert [i["type"] for i in kept] == ["message", "function_call", "function_call_output", "message"]


def test_a_second_google_turn_replays_the_first_with_its_tool_call(tmp_path, mint, mcp_url):
    with FakeGemini() as fake:
        _, first = turn(tmp_path, fake, mint, prompt="What is the weather in Paris?",
                        mcp_servers=[{"name": "desk", "url": mcp_url}])
        _, second = turn(tmp_path, fake, mint, prompt="Which city did I just ask about?",
                         resume_session_id=first["session_id"], mcp_servers=[{"name": "desk", "url": mcp_url}])
        replay = fake.sessions[1]["turns"]
    assert second["result"] == "You asked about Paris."
    parts = [p for t in replay for p in t["parts"]]
    assert any(p.get("functionCall", {}).get("name") == "weather" for p in parts)
    assert any("functionResponse" in p for p in parts)


def test_a_harness_without_gemini_live_fails_a_google_turn_in_words_before_anything_is_minted(tmp_path, mint, monkeypatch):
    import dataclasses
    from realtime_harness import credentials

    @dataclasses.dataclass
    class OldConnection:                               # 0.1.0's: no provider
        url: str
        headers: dict
        model: str
        ref: dict
    monkeypatch.setattr(credentials, "Connection", OldConnection)
    with FakeGemini() as fake:
        events, result = turn(tmp_path, fake, mint)
        assert fake.sessions == []
    assert result["is_error"] is True and "does not run Gemini Live models" in result["result"]
    assert mint.requests == []
    assert drv.connection_for({"provider": "google", "ws_url": "wss://x"}, TOKEN, MODEL, OldConnection) is None


def test_the_mint_answer_must_be_a_gemini_token():
    with pytest.raises(drv.MintError):
        m = Mint()
        try:
            m_url = m.url
            import unittest.mock as um
            with um.patch.object(drv.urllib.request, "urlopen") as op:
                op.return_value.__enter__.return_value.read.return_value = json.dumps({"name": "not-a-token"}).encode()
                drv.mint_secret(m_url, PLACEHOLDER, MODEL, provider="google")
        finally:
            m.close()
