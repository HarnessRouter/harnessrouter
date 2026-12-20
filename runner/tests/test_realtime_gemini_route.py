"""The realtime base on Gemini Live, as the runner holds it: the job a google turn is given, and its relay route.

What these pin:

  a google turn's driver is handed the relay's placeholder for the mint, and the Live API's constrained method on
      the key's own host for the socket, which carries no credential; the key is in nothing it is given
  the route forwards Gemini's token mint (POST /v1beta/auth_tokens) with the key in x-goog-api-key, the one header
      Google takes it in, and nothing else on the key: the chat API under the same key is refused in the relay
  the mint is the relay's own: one session (`uses: 1`) of the turn's model, held to that model whatever the
      session's setup names (`fieldMask: model`), started within the secret's two minutes; and it is sent once
  an Azure turn's route is what it always was
"""
import datetime
import http.server
import json
import pathlib
import sys
import threading
import types
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
pytest.importorskip("fastapi")
import realtime_backend as rb  # noqa: E402

KEY = "AQ.SENTINEL-google-key"
MODEL = "gemini-3.8-live"
GOOGLE_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"


def test_a_google_turns_job_mints_through_the_relay_and_opens_the_live_apis_constrained_method():
    calls = {}

    def relay(base_url, api_key, model, **kw):
        calls["relay"] = (base_url, api_key, model, kw)
        return "http://127.0.0.1:40123/v1", "hr-relay-abc"

    def driver_cmd(python, driver, job, env_):
        calls["job"] = job
        return [python, driver]
    env: dict = {}
    rb.build("google", types.SimpleNamespace(api_key=KEY, base_url=GOOGLE_BASE), MODEL, "hi", "/ws", env,
             relay=relay, driver_cmd=driver_cmd)
    assert calls["relay"] == ("https://generativelanguage.googleapis.com/v1beta", KEY, MODEL, {"provider": "google"})
    job = calls["job"]
    assert job["provider"] == "google" and job["mint_url"] == "http://127.0.0.1:40123/v1/auth_tokens"
    assert job["ws_url"] == ("wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta."
                             "GenerativeService.BidiGenerateContentConstrained")
    assert job["api_key"] == "hr-relay-abc" == env["HR_REALTIME_KEY"] and KEY not in json.dumps(job)
    # "gemini" is the wire's name for the same provider
    rb.build("gemini", types.SimpleNamespace(api_key=KEY, base_url=GOOGLE_BASE), MODEL, "hi", "/ws", {},
             relay=relay, driver_cmd=driver_cmd)
    assert calls["job"]["provider"] == "google"


def test_the_mint_the_relay_sends_for_a_google_turn_is_one_session_of_its_model():
    t = 1_900_000_000.0
    body = json.loads(rb.mint_body(MODEL, "google", now=t))
    at = lambda x: datetime.datetime.fromtimestamp(x, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    assert body == {"uses": 1, "expireTime": at(t + rb.GEMINI_SESSION_S), "newSessionExpireTime": at(t + rb.SECRET_TTL_S),
                    "bidiGenerateContentSetup": {"model": f"models/{MODEL}"}, "fieldMask": "model"}
    assert rb.mint_headers("google", KEY) == {"x-goog-api-key": KEY}
    assert rb.mint_headers("azure", "k") == {"authorization": "Bearer k"}
    assert rb.route_only("google") == (("POST", "/auth_tokens"),) and rb.route_only("azure") == rb.ROUTE_ONLY
    assert json.loads(rb.mint_body("d", "azure")) == json.loads(rb.mint_body("d"))     # Azure's as it was


def test_a_google_connection_with_nothing_to_dial_is_refused_before_a_route_exists():
    from fastapi import HTTPException
    made = []
    for base in ("generativelanguage.googleapis.com", "ftp://generativelanguage.googleapis.com/x", ""):
        with pytest.raises(HTTPException) as e:
            rb.build("google", types.SimpleNamespace(api_key=KEY, base_url=base), MODEL, "hi", "/ws", {},
                     relay=lambda *a, **k: made.append(a) or ("x", "y"), driver_cmd=lambda *a: [])
        assert e.value.status_code == 400 and KEY not in str(e.value.detail)
    assert made == []


# ── the route, as the relay holds it ────────────────────────────────────────────────────────────
rs = pytest.importorskip("server", reason="the runner's own requirements")


class Google:
    """Google's API on loopback: it records every request it is sent and answers a token at /v1beta/auth_tokens."""

    def __init__(self):
        self.sent: list[dict] = []
        me = self

        class H(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                n = int(self.headers.get("content-length") or 0)
                me.sent.append({"method": self.command, "path": self.path,
                                "headers": {k.lower(): v for k, v in self.headers.items()},
                                "body": json.loads(self.rfile.read(n) or b"{}") if n else {}})
                raw = json.dumps({"name": "auth_tokens/once"}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            do_GET = do_POST = _answer  # noqa: N815

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}/v1beta"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


@pytest.fixture
def google():
    g = Google()
    yield g
    g.srv.shutdown()


def call(base, tok, method, path, body=None):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"authorization": f"Bearer {tok}", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_the_route_mints_googles_token_with_the_key_in_its_header_twice_at_most_and_nothing_else(google):
    base, tok = rs._realtime_relay_route(google.base, KEY, MODEL, provider="google")
    try:
        flags = rs._HERMES_RELAY["routes"][tok][2]
        assert flags["passthrough"] is True and tuple(flags["only"]) == rb.GEMINI_ROUTE_ONLY
        status, doc = call(base, tok, "POST", "/auth_tokens", {"uses": 99, "bidiGenerateContentSetup": {"model": "models/x"}})
        assert status == 200 and doc == {"name": "auth_tokens/once"}
        (sent,) = google.sent
        assert sent["method"] == "POST" and sent["path"] == "/v1beta/auth_tokens"
        assert sent["headers"]["x-goog-api-key"] == KEY and "authorization" not in sent["headers"]
        assert sent["body"]["uses"] == 1 and sent["body"]["bidiGenerateContentSetup"] == {"model": f"models/{MODEL}"}
        assert sent["body"]["fieldMask"] == "model" and tok not in json.dumps(google.sent)
        status, doc = call(base, tok, "POST", "/auth_tokens", {})                 # the one retry's own token
        assert status == 200 and len(google.sent) == 2 and google.sent[1]["body"]["uses"] == 1
        status, doc = call(base, tok, "POST", "/auth_tokens", {})                 # never a third
        assert status == 401 and doc["error"]["code"] == "invalid_credential" and len(google.sent) == 2
        for method, path in (("POST", "/openai/chat/completions"), ("GET", "/models"), ("POST", "/realtime/client_secrets"),
                             ("GET", "/auth_tokens")):
            status, doc = call(base, tok, method, path, {} if method == "POST" else None)
            assert status == 403 and "does not forward" in doc["error"], path
        assert len(google.sent) == 2                                              # the key went nowhere else
    finally:
        rs._HERMES_RELAY["routes"].pop(tok, None)


def test_the_builder_registers_a_google_turns_route_on_the_keys_version_root(tmp_path):
    env: dict = {}
    cmd = rb.build("google", rs.Auth(api_key=KEY, base_url=GOOGLE_BASE), MODEL, "hi", str(tmp_path), env,
                   relay=rs._realtime_relay_route, driver_cmd=rs._driver_cmd)
    job = json.loads(env["HR_DRIVER_JOB"])
    tok = job["api_key"]
    try:
        assert cmd == [rb.PYTHON, rb.DRIVER]
        upstream, key, flags = rs._HERMES_RELAY["routes"][tok]
        assert upstream == "https://generativelanguage.googleapis.com/v1beta" and key == KEY
        assert flags["realtime_mint"] == {"model": MODEL, "sent": 0, "provider": "google"}
        assert job["mint_url"].endswith("/v1/auth_tokens") and KEY not in json.dumps(cmd) + json.dumps(env)
    finally:
        rs._HERMES_RELAY["routes"].pop(tok, None)
