"""The vimax base in the runner: where it is registered, and a turn's route.

  the registry entry: the passthrough normaliser, a stop with a grace, the generic step budget
  no instruction file is composed for it, and a lost session is said
  a turn's route is the ordinary model route: the placeholder ViMax's client is handed reaches the
      provider with the connection's key, and the route is the one the runner reads the turn's usage from

These import the runner, so they run where the runner does.
"""
import http.server
import json
import pathlib
import sys
import threading
import urllib.request

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server as rs  # noqa: E402
import vimax_backend as vb  # noqa: E402

KEY = "sk-the-connections-real-key-0123456789"


def test_the_registration_points(tmp_path):
    b = rs.BACKENDS["vimax"]
    assert b["normalize"] is rs._claude_passthrough          # the driver emits claude's stream-json itself
    assert b["providers"] == sorted(vb.PROVIDERS) == ["anthropic", "azure", "openai", "openai-api", "tokenrouter"]
    assert b["default_model"] == vb.DEFAULT_MODEL
    assert not b.get("remote")                               # one process per turn on this box
    assert b.get("stop_grace") is True and rs._stops_with_grace("vimax")     # the driver saves the conversation first
    # the owner's instructions travel in the job: no workspace file is composed for it
    assert rs._compose_agent_doc(str(tmp_path), "vimax", "Be brief.", []) == ""
    assert rs._SESSION_PRESENT["vimax"] is vb.session_present
    # ViMax takes no step budget: the runner's counter stops the turn at the harness's
    assert "vimax" in rs._GENERIC_STEP_BUDGET


def test_a_turn_that_names_a_session_whose_file_is_gone_is_told_so(tmp_path):
    path = vb.history_path(str(tmp_path), "here")
    path.parent.mkdir(parents=True)
    path.write_text("[]", encoding="utf-8")
    assert rs._resume_lost("vimax", [], "here", str(tmp_path)) is None
    assert rs._resume_lost("vimax", [], "gone", str(tmp_path)) == "gone"


def test_the_placeholder_reaches_the_provider_with_the_key_and_the_usage_is_the_routes(tmp_path):
    seen: list[dict] = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("content-length") or 0)
            seen.append({"path": self.path, "auth": self.headers.get("authorization"), "body": json.loads(self.rfile.read(n))})
            raw = json.dumps({"id": "c", "object": "chat.completion", "model": "served-model",
                              "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "hi"}}],
                              "usage": {"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15}}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        env: dict = {}
        auth = rs.Auth(api_key=KEY, base_url=f"http://127.0.0.1:{srv.server_address[1]}/v1")
        cmd = vb.build("openai-api", auth, "asked-model", "a film", str(tmp_path), env,
                       relay=lambda base, key: rs._hermes_relay_route(base, key, **vb.RELAY_FLAGS),
                       driver_cmd=rs._driver_cmd)
        assert cmd == [vb.PYTHON, vb.DRIVER]
        assert KEY not in json.dumps(env)
        # what ViMax's client does with what it was handed
        req = urllib.request.Request(env["VIMAX_LLM_BASE_URL"] + "/chat/completions", method="POST",
                                     data=json.dumps({"model": env["VIMAX_LLM_MODEL"], "messages": [{"role": "user", "content": "x"}]}).encode(),
                                     headers={"authorization": f"Bearer {env['VIMAX_LLM_API_KEY']}", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            assert json.loads(r.read())["choices"][0]["message"]["content"] == "hi"
    finally:
        srv.shutdown()
    assert seen[0]["auth"] == f"Bearer {KEY}" and seen[0]["path"] == "/v1/chat/completions"
    assert seen[0]["body"]["model"] == "asked-model"
    # the result the driver leaves empty is filled from this route, and the served model is the provider's word
    usage = rs._relay_usage(env)
    assert usage.get("input_tokens") == 11 and usage.get("output_tokens") == 4
    assert rs._relay_served_model(env) == "served-model"


def test_a_claude_model_is_sent_the_cache_breakpoints_and_no_other_model_is(tmp_path, monkeypatch):
    """ViMax's client sets no cache breakpoint. The route asks the relay for them (RELAY_FLAGS), and the runner hands
    the turn that route: a Claude request leaves with one on its system message and one on its last message, and
    another model's leaves as ViMax wrote it."""
    import inspect
    assert vb.RELAY_FLAGS == {"stream_usage": True, "chat_cache": True, "image_media_types": True}
    assert "_hermes_relay_route(base, key, **vimax_backend.RELAY_FLAGS)" in inspect.getsource(rs)
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers.get("content-length") or 0))))
            raw = json.dumps({"model": "m", "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}],
                              "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(rs, "_CHAT_CACHE_HOSTS", frozenset({"127.0.0.1"}))      # the test upstream reads them back
    messages = [{"role": "system", "content": "You make films."}, {"role": "user", "content": "a film"}]
    try:
        for model in ("claude-sonnet-5.5", "gpt-5.5"):
            env: dict = {}
            auth = rs.Auth(api_key=KEY, base_url=f"http://127.0.0.1:{srv.server_address[1]}/v1")
            vb.build("openai-api", auth, model, "a film", str(tmp_path), env,
                     relay=lambda base, key: rs._hermes_relay_route(base, key, **vb.RELAY_FLAGS), driver_cmd=rs._driver_cmd)
            req = urllib.request.Request(env["VIMAX_LLM_BASE_URL"] + "/chat/completions", method="POST",
                                         data=json.dumps({"model": model, "messages": messages}).encode(),
                                         headers={"authorization": f"Bearer {env['VIMAX_LLM_API_KEY']}", "content-type": "application/json"})
            urllib.request.urlopen(req, timeout=20).read()
    finally:
        srv.shutdown()
    claude, other = seen

    def marks(body):
        return [m["role"] for m in body["messages"] if isinstance(m["content"], list)
                and any(isinstance(p, dict) and p.get("cache_control") for p in m["content"])]
    assert marks(claude) == ["system", "user"]
    assert marks(other) == [] and [m["role"] for m in other["messages"]] == ["system", "user"]


def test_a_turn_that_takes_a_question_is_told_so_and_ends_at_the_question(tmp_path):
    """ask_user is built into the driver (vimax_tools.ask_spec): the job says whether the turn takes a question, the
    runner ends the turn at the call's result, and an MCP server reaches the driver at its relay address."""
    import inspect
    seen = {}
    servers = rs._mcp_through_relay([{"name": "weather", "url": "https://mcp.example.com/mcp", "auth": "Bearer server-key"}])
    try:
        for takes in (None, False, True):
            vb.build("openai-api", rs.Auth(api_key=KEY, base_url="https://api.example/v1"), "m", "p", str(tmp_path), {},
                     relay=lambda base, key: ("http://127.0.0.1:9/v1", "placeholder"),
                     driver_cmd=lambda py, drv, job, env: seen.__setitem__("job", job) or [py, drv],
                     mcp_servers=servers, **({} if takes is None else {"input_requests": takes}))
            assert seen["job"]["input_requests"] is bool(takes)
        entry = seen["job"]["mcp_servers"][0]
        assert entry["name"] == "weather" and entry["url"].startswith("http://127.0.0.1:") and entry["url"].endswith("/mcp")
        assert "server-key" not in json.dumps(seen["job"])
    finally:
        for s in servers:
            rs._MCP_RELAY["routes"].pop(s["url"].split("/")[3], None)
    src = inspect.getsource(rs._start_turn)
    branch = src.split('backend == "vimax"')[1].split("elif backend")[0]
    assert "input_requests=bool(req.input_requests)" in branch
    # ViMax's own trees are kept off what a turn produced, before the turn is built
    assert "_git_exclude(cwd, vimax_backend.OWN_FILES" in branch
    assert branch.index("_git_exclude(") < branch.index("vimax_backend.build(")
    assert "vimax" in rs._ASKING_BASES
    import vimax_tools
    assert rs._is_ask_tool(vimax_tools.ASK_SHOWN) and not rs._is_ask_tool(vimax_tools.ASK)


# The type is read from the first bytes only (server._IMAGE_MAGIC), so a picture's opening bytes are all these
# need: built by hand, because the runner's test environment has no imaging library (CI, 2026-12-15).
def _jpeg_bytes() -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + bytes(64) + b"\xff\xd9"


def _png_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x08\x00\x00\x00\x08\x08\x02\x00\x00\x00" + bytes(64)


def _data(media: str, raw: bytes) -> str:
    import base64
    return f"data:{media};base64," + base64.b64encode(raw).decode()


def test_an_inline_picture_is_declared_as_what_its_bytes_are():
    """ViMax names its frames .png and the driver hands it a JPEG of a large picture (vimax_media.fit_picture), so a
    request declared a JPEG as image/png and Anthropic refused it (0.46.0-rc.1, 2026-12-15, every Claude film). The
    relay declares each inline picture as its bytes say, and changes nothing else."""
    jpg, png = _jpeg_bytes(), _png_bytes()
    body = {"model": "m", "messages": [{"role": "user", "content": [
        {"type": "text", "text": "which frame"},
        {"type": "image_url", "image_url": {"url": _data("image/png", jpg)}},     # the refused case
        {"type": "image_url", "image_url": {"url": _data("image/png", png)}},     # right already
        {"type": "image_url", "image_url": {"url": _data("image/png", b"not a picture at all, just bytes")}},
        {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}]}]}
    out = json.loads(rs._image_media_types(json.dumps(body).encode()))
    urls = [p["image_url"]["url"] for p in out["messages"][0]["content"] if p["type"] == "image_url"]
    assert urls[0] == _data("image/jpeg", jpg)
    assert urls[1] == _data("image/png", png)
    assert urls[2] == _data("image/png", b"not a picture at all, just bytes")      # bytes we cannot place: as it came
    assert urls[3] == "https://example.com/a.png"
    assert out["messages"][0]["content"][0] == {"type": "text", "text": "which frame"}
    # nothing to change: the very same bytes go on; and a body that is not JSON is left alone
    right = json.dumps({"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": _data("image/png", png)}}]}]}).encode()
    assert rs._image_media_types(right) is right
    assert rs._image_media_types(b"not json") == b"not json"
    assert rs._image_type_of(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"


def test_the_vimax_route_sends_the_corrected_type_and_another_route_does_not_touch_it(tmp_path):
    jpg = _jpeg_bytes()
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            seen.append(json.loads(self.rfile.read(int(self.headers.get("content-length") or 0))))
            raw = json.dumps({"model": "m", "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}],
                              "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    msg = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": _data("image/png", jpg)}}]}]
    try:
        for flags in (vb.RELAY_FLAGS, {"stream_usage": True}):
            base, tok = rs._hermes_relay_route(f"http://127.0.0.1:{srv.server_address[1]}/v1", KEY, **flags)
            req = urllib.request.Request(base + "/chat/completions", method="POST",
                                         data=json.dumps({"model": "claude-fable-5-2", "messages": msg}).encode(),
                                         headers={"authorization": f"Bearer {tok}", "content-type": "application/json"})
            urllib.request.urlopen(req, timeout=20).read()
    finally:
        srv.shutdown()
    vimax_sent, other_sent = (b["messages"][0]["content"][0]["image_url"]["url"] for b in seen)
    assert vimax_sent == _data("image/jpeg", jpg)
    assert other_sent == _data("image/png", jpg)
