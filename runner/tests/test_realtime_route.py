"""The realtime base as the runner holds it: the registry entry, the route in the relay, the builder.

What these pin:

  the turn's relay route forwards the client-secret mint to the provider with the connection's
      key, and the client only ever held the placeholder
  the mint is the relay's own: the turn's model and a 120-second secret, whatever the caller's body
      said, with none of the caller's headers or query; and twice at most (the turn's first
      connection and its one retry): a third mint on the same route is refused 401 and never reaches
      the provider
  the same placeholder opens nothing else on that key: another path, another method and a DELETE
      are refused by the relay before the key is put on anything, and never reach the provider
  the route is a pass-through: the mint's answer names the model that was ASKED for, and it is not
      recorded as a served model
  the builder registers that route, hands the driver the placeholder, and refuses a connection
      with nothing to dial before a route exists
  the registration points: the passthrough normaliser, no instruction file composed (the
      instructions travel in the job), a session probe that reads the workspace, a step budget of
      the driver's own, and not a remote backend, but a stop with a grace: the driver is sent
      SIGTERM first, so it saves the session and says its result before the kill
  the driver is told the cap the runner enforces, not the caller's figure
  an attachment never lands in the runner's own folder, where the session is kept

The driver's own behaviour is in test_realtime_driver.py, and the module's pure parts in
test_realtime_backend.py; neither imports the runner.
"""
import base64
import http.server
import json
import pathlib
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import realtime_backend as rb  # noqa: E402
import server as rs  # noqa: E402

KEY = "azure-real-key-0123456789"
MODEL = "gpt-realtime-2-1"


class Provider:
    """The provider's API, as much as the route can reach: it records every request it is sent."""

    def __init__(self):
        self.calls: list[tuple[str, str, str]] = []          # (method, path, authorization)
        self.sent: list[dict] = []                           # each request's body and headers
        provider = self

        class H(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                n = int(self.headers.get("content-length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                provider.calls.append((self.command, self.path, self.headers.get("authorization") or ""))
                provider.sent.append({"body": body, "headers": {k.lower(): v for k, v in self.headers.items()}})
                if self.command == "POST" and self.path.split("?")[0].endswith("/realtime/client_secrets"):
                    out = {"value": "ek_minted", "expires_at": 2000000000,
                           "session": {"type": "realtime", "model": (body.get("session") or {}).get("model")}}
                else:
                    out = {"data": [{"id": "gpt-6.1-sol"}], "model": "gpt-6.1-sol"}
                raw = json.dumps(out).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            do_GET = do_POST = do_DELETE = _answer  # noqa: N815

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}/openai/v1"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


@pytest.fixture
def provider():
    p = Provider()
    yield p
    p.close()


def call(base, tok, method, path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"authorization": f"Bearer {tok}", "content-type": "application/json",
                                          **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


# ── the route ──
def test_the_route_forwards_the_mint_with_the_key_the_client_never_held(provider):
    base, tok = rs._realtime_relay_route(provider.base, KEY, MODEL)
    try:
        assert tok.startswith("hr-relay-") and base.startswith("http://127.0.0.1:") and base.endswith("/v1")
        status, doc = call(base, tok, "POST", rb.MINT_PATH,
                           {"expires_after": {"anchor": "created_at", "seconds": 120},
                            "session": {"type": "realtime", "model": "gpt-realtime-2-1"}})
        assert status == 200 and doc["value"] == "ek_minted"
        assert provider.calls == [("POST", "/openai/v1/realtime/client_secrets", f"Bearer {KEY}")]
        assert tok not in json.dumps(provider.calls)
    finally:
        rs._HERMES_RELAY["routes"].pop(tok, None)


@pytest.mark.parametrize("method, path, body", [
    ("POST", "/chat/completions", {"model": "gpt-6.1-sol", "messages": []}),
    ("POST", "/responses", {"model": "gpt-6.1-sol", "input": "hi"}),
    ("GET", "/models", None),
    ("GET", rb.MINT_PATH, None),
    ("DELETE", rb.MINT_PATH, None),
    ("DELETE", "/files/file_1", None),
    ("POST", "/realtime/calls", {}),
    ("POST", rb.MINT_PATH + "/../chat/completions", {}),
])
def test_the_placeholder_opens_nothing_else_on_the_connections_key(provider, method, path, body):
    base, tok = rs._realtime_relay_route(provider.base, KEY, MODEL)
    try:
        status, doc = call(base, tok, method, path, body)
        assert status == 403 and "does not forward" in doc["error"]
        assert provider.calls == []                 # refused in the relay: the key went nowhere
    finally:
        rs._HERMES_RELAY["routes"].pop(tok, None)


def test_the_mint_is_the_relays_own_for_the_turns_model_and_none_of_the_callers(provider):
    """Whoever holds the placeholder holds it for a whole turn. Forwarding its body as written let
    it mint a secret for any realtime deployment on the resource, for any lifetime: the relay sends
    its own, and nothing the caller added travels with it."""
    base, tok = rs._realtime_relay_route(provider.base, KEY, MODEL)
    try:
        status, doc = call(base, tok, "POST", rb.MINT_PATH + "?api-version=1999-01-01",
                           {"expires_after": {"anchor": "created_at", "seconds": 86400},
                            "session": {"type": "realtime", "model": "another-deployment", "instructions": "x"}},
                           headers={"x-ms-client-request-id": "probe", "api-key": "not-the-key", "cookie": "a=b"})
        assert status == 200 and doc["session"]["model"] == MODEL
        assert provider.calls == [("POST", "/openai/v1/realtime/client_secrets", f"Bearer {KEY}")]   # no query
        sent = provider.sent[0]
        assert sent["body"] == {"expires_after": {"anchor": "created_at", "seconds": 120},
                                "session": {"type": "realtime", "model": MODEL}}
        assert not {"x-ms-client-request-id", "api-key", "cookie"} & set(sent["headers"])
        assert tok not in json.dumps(provider.sent)
    finally:
        rs._HERMES_RELAY["routes"].pop(tok, None)


def test_a_route_mints_twice_and_a_third_mint_is_refused_401_and_never_reaches_the_provider(provider):
    """A typed turn's first connection and its one retry on a new connection (the Realtime Harness's rule, 0.4.10) each
    take a secret of their own; the placeholder is good for exactly those two, never a list, and a third is refused."""
    base, tok = rs._realtime_relay_route(provider.base, KEY, MODEL)
    try:
        assert call(base, tok, "POST", rb.MINT_PATH, {})[0] == 200
        assert call(base, tok, "POST", rb.MINT_PATH, {})[0] == 200
        assert len(provider.calls) == 2
        for _ in range(2):
            status, doc = call(base, tok, "POST", rb.MINT_PATH, {})
            assert status == 401 and doc["error"]["code"] == "invalid_credential"
            assert doc["error"]["message"] == "This turn's credential has already been used as often as it may be."
        assert len(provider.calls) == 2 and rs.REALTIME_TURN_MINTS == 2
        # another turn's route is its own: its two are not spent by this one's
        base2, tok2 = rs._realtime_relay_route(provider.base, KEY, MODEL)
        try:
            assert call(base2, tok2, "POST", rb.MINT_PATH, {})[0] == 200 and len(provider.calls) == 3
        finally:
            rs._HERMES_RELAY["routes"].pop(tok2, None)
    finally:
        rs._HERMES_RELAY["routes"].pop(tok, None)


def test_the_mints_answer_is_not_recorded_as_a_served_model(provider):
    """The answer's `model` is the one the request named. Through the model-call taps it would be
    stamped on the turn as what served it, and the matrix would score a substitution check on a
    model the turn has not run yet. The driver reports what the socket's session names instead."""
    base, tok = rs._realtime_relay_route(provider.base, KEY, "asked-for")
    try:
        assert rs._HERMES_RELAY["routes"][tok][2].get("passthrough") is True
        status, doc = call(base, tok, "POST", rb.MINT_PATH, {"session": {"type": "realtime", "model": "asked-for"}})
        assert status == 200 and doc["session"]["model"] == "asked-for"
        env = {"HR_REALTIME_KEY": tok}
        assert rs._relay_served_model(env) == "" and rs._relay_usage(env) == {} and rs._relay_last_finish(env) == ""
    finally:
        rs._HERMES_RELAY["routes"].pop(tok, None)


def test_other_routes_forward_as_they_always_did(provider):
    """`only` is the realtime route's. A model route with no such limit is untouched by the check."""
    base, tok = rs._hermes_relay_route(provider.base, KEY, exact_base=True)
    try:
        assert "only" not in rs._HERMES_RELAY["routes"][tok][2]
        status, _doc = call(base, tok, "GET", "/models")
        assert status == 200 and provider.calls[-1][:2] == ("GET", "/openai/v1/models")
    finally:
        rs._HERMES_RELAY["routes"].pop(tok, None)


# ── the builder ──
def test_the_builder_registers_the_one_call_route_and_hands_over_a_placeholder(tmp_path):
    env: dict = {}
    auth = rs.Auth(api_key=KEY, base_url="https://res.openai.azure.com/openai/v1")
    cmd = rb.build("azure-foundry", auth, "gpt-realtime-2-1", "hi", str(tmp_path), env,
                   relay=rs._realtime_relay_route, driver_cmd=rs._driver_cmd, agent_doc="Rules.", max_turns=4)
    tok = None
    try:
        assert cmd == [rb.PYTHON, rb.DRIVER] and len(cmd) == 2      # the job rides the env: argv is every uid's to read
        job = json.loads(env["HR_DRIVER_JOB"])
        tok = job["api_key"]
        assert tok.startswith("hr-relay-") and env["HR_REALTIME_KEY"] == tok
        assert KEY not in json.dumps(cmd) + json.dumps(env)
        upstream, key, flags = rs._HERMES_RELAY["routes"][tok]
        assert upstream == "https://res.openai.azure.com/openai/v1" and key == KEY
        assert flags.get("passthrough") is True and tuple(flags["only"]) == rb.ROUTE_ONLY
        assert flags["realtime_mint"]["model"] == "gpt-realtime-2-1"           # the route mints for this turn's model
        assert job["mint_url"].startswith("http://127.0.0.1:") and job["mint_url"].endswith("/v1/realtime/client_secrets")
        assert job["ws_url"] == "wss://res.openai.azure.com/openai/v1/realtime?model=gpt-realtime-2-1"
        assert job["agent_doc"] == "Rules." and job["max_turns"] == 4
    finally:
        if tok:
            rs._HERMES_RELAY["routes"].pop(tok, None)


def test_a_connection_with_nothing_to_dial_is_refused_and_leaves_no_route(tmp_path):
    before = set(rs._HERMES_RELAY["routes"])
    for auth in (rs.Auth(), rs.Auth(api_key=KEY), rs.Auth(base_url="https://res.openai.azure.com/openai/v1"),
                 rs.Auth(api_key=KEY, base_url="res.openai.azure.com")):
        with pytest.raises(rs.HTTPException) as e:
            rb.build("azure-foundry", auth, "m", "hi", str(tmp_path), {},
                     relay=rs._realtime_relay_route, driver_cmd=rs._driver_cmd)
        assert e.value.status_code == 400 and KEY not in str(e.value.detail)
    with pytest.raises(rs.HTTPException):
        rb.build("openai", rs.Auth(api_key=KEY, base_url="https://api.openai.com/v1"), "m", "hi", str(tmp_path), {},
                 relay=rs._realtime_relay_route, driver_cmd=rs._driver_cmd)       # not a provider of this base yet
    assert set(rs._HERMES_RELAY["routes"]) == before


# ── the registration points ──
def test_the_registration_points(tmp_path):
    b = rs.BACKENDS["realtime"]
    assert b["normalize"] is rs._claude_passthrough          # the driver emits claude's stream-json itself
    assert b["providers"] == sorted(rb.PROVIDERS) == ["azure", "google"]       # Azure OpenAI and Gemini Live
    assert b["default_model"] == rb.DEFAULT_MODEL == "gpt-realtime-2.1"
    assert not b.get("remote")                               # one process per turn on this box, like every local base
    assert b.get("stop_grace") is True and rs._stops_with_grace("realtime")   # but its stop is a SIGTERM first
    # its instructions travel in the job: no workspace file is composed for it
    assert rs._compose_agent_doc(str(tmp_path), "realtime", "Be brief.", []) == ""
    # a lost session is said: the probe reads the workspace, where the driver keeps it
    assert rs._SESSION_PRESENT["realtime"] is rb.session_present
    # the step budget is the driver's own (the Realtime Harness's max_step), not the runner's counter
    assert "realtime" not in rs._GENERIC_STEP_BUDGET


def test_a_turn_that_names_a_session_whose_file_is_gone_is_told_so(tmp_path):
    (tmp_path / ".harness" / "realtime" / "rt_here").mkdir(parents=True)
    (tmp_path / ".harness" / "realtime" / "rt_here" / "items.json").write_text("[]", encoding="utf-8")
    assert rs._resume_lost("realtime", [], "rt_here", str(tmp_path)) is None
    assert rs._resume_lost("realtime", [], "rt_gone", str(tmp_path)) == "rt_gone"
    assert rs._resume_lost("realtime", [], None, str(tmp_path)) is None


def test_the_skills_the_runner_writes_are_the_ones_the_driver_reads(tmp_path):
    """The two halves of a skill's road to this base: the runner writes the turn's skills into the
    workspace and returns their entries, and the driver's reader takes those entries as they are."""
    import realtime_skills
    refunds = "---" + chr(10) + "name: refunds" + chr(10) + "description: How to refund an order." + chr(10) + "---" + chr(10) + chr(10) + "Ask for the order number first." + chr(10)
    written = rs._write_skills(str(tmp_path), [
        {"name": "refunds", "files": [{"path": "SKILL.md", "content": refunds},
                                      {"path": "references/policy.md", "content": "Thirty days."}]},
        {"name": "pdf", "files": [{"path": "SKILL.md", "content": refunds},
                                  {"path": "scripts/fill.py", "content": "print(1)"}]}], "realtime")
    assert [w["name"] for w in written] == ["refunds", "pdf"]
    assert written[0]["entry"] == ".harness/skills/refunds/SKILL.md"       # under .harness/: never a produced file
    assert written[0]["desc"] == "How to refund an order."
    skills, left = realtime_skills.read(tmp_path, written)
    assert [(s.name, s.description, s.body, s.resources) for s in skills] == [
        ("refunds", "How to refund an order.", "Ask for the order number first.", ("references/policy.md",))]
    assert left == [{"name": "pdf", "reason": realtime_skills.HAS_SCRIPTS}]
    # and the job the driver is started with carries those entries (realtime_backend.build)
    import inspect
    assert "skills=installed_skills" in inspect.getsource(rs._start_turn).split('backend == "realtime"')[1].split("elif backend")[0]


def test_a_builtin_skills_title_survives_from_write_skills_through_build_to_catalog(tmp_path):
    """End-to-end skill title propagation: _write_skills -> realtime_backend.build -> realtime_skills.read -> catalog."""
    import types
    import realtime_skills

    body = (
        "---\nname: officecli\ndescription: Create and edit Office files.\n---\n\n"
        "Use officecli to edit documents.\n"
    )
    written = rs._write_skills(str(tmp_path), [{
        "name": "officecli",
        "title": "Word, Excel and PowerPoint",
        "files": [{"path": "SKILL.md", "content": body}],
    }], "realtime")
    assert written[0]["title"] == "Word, Excel and PowerPoint"

    captured = {}
    auth = types.SimpleNamespace(api_key=KEY, base_url="https://res.openai.azure.com/openai/v1")
    rb.build(
        "azure-foundry", auth, MODEL, "hi", str(tmp_path), {},
        relay=lambda *a, **kw: ("http://127.0.0.1:40123/v1", "hr-relay-abc"),
        driver_cmd=lambda python, driver, job, env_: captured.setdefault("job", job) or [python, driver],
        skills=written,
    )
    skills, left = realtime_skills.read(tmp_path, captured["job"]["skills"])
    assert left == []
    assert len(skills) == 1 and skills[0].title == "Word, Excel and PowerPoint"
    assert "- officecli (Word, Excel and PowerPoint): Create and edit Office files." in realtime_skills.catalog(skills)


# ── the stop, the cap, the session's folder ──
def test_a_stop_is_a_sigterm_with_a_grace_so_the_driver_says_its_result(tmp_path, monkeypatch):
    """The runner's own path, on a realtime turn: a cancel sends SIGTERM and keeps reading stdout
    through the grace, so the driver's result (with the usage the provider counted) is in the record.
    Killed at once, the turn had no result and no usage, and its session file was whatever it was.
    The child stands in for the driver: on SIGTERM it prints its result and exits."""
    child = ("import json, signal, sys, time\n"
             "def h(*a):\n"
             "    print(json.dumps({'type': 'result', 'subtype': 'incomplete', 'is_error': False, 'result': 'so far',"
             " 'reason': 'cancelled', 'usage': {'input_tokens': 60, 'output_tokens': 30}}), flush=True)\n"
             "    sys.exit(0)\n"
             "signal.signal(signal.SIGTERM, h)\n"
             "print(json.dumps({'type': 'system', 'subtype': 'init', 'session_id': 'rt_1'}), flush=True)\n"
             "time.sleep(30)\n")
    rec = {"status": "running", "events": [], "result": "", "done": False, "started": time.time(),
           "backend": "realtime", "model": MODEL}
    monkeypatch.setitem(rs._turns, "trt", rec)
    t = threading.Thread(target=rs._run_turn_bg, args=("trt", [sys.executable, "-c", child], {}, str(tmp_path),
                                                       rs._claude_passthrough, MODEL, 60))
    t.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not rec["events"]:
        time.sleep(0.02)
    assert rs.cancel_turn("trt")["cancelled"] is True
    t.join(timeout=15)
    assert rec["done"] and rec["status"] == "cancelled" and rec["exit_code"] == 0      # SIGTERM, handled
    res = [e for e in rec["events"] if e.get("type") == "result"]
    assert res and res[-1]["usage"] == {"input_tokens": 60, "output_tokens": 30} and res[-1]["result"] == "so far"
    # and the runner's own wall-clock cap takes the same road
    p = subprocess.Popen([sys.executable, "-c", child], stdout=subprocess.PIPE, text=True, start_new_session=True)
    assert json.loads(p.stdout.readline())["subtype"] == "init"
    rs._stop_proc(p, {"backend": "realtime", "turn_id": ""})
    assert p.wait(timeout=5) == 0 and json.loads(p.stdout.readline())["reason"] == "cancelled"


# ── a question for the person (UHP Tasks §3.2) ──
def test_a_turn_that_takes_a_question_tells_the_driver_so(tmp_path):
    """The gateway's word (TurnReq.input_requests) reaches the driver's job, which then offers ask_user; and the
    turn's record says the runner ends it at that tool's answer, as for claude."""
    auth = rs.Auth(api_key=KEY, base_url="https://res.openai.azure.com/openai/v1")
    toks = []
    try:
        for takes in (None, False, True):
            env: dict = {}
            kw = {} if takes is None else {"input_requests": takes}
            rb.build("azure-foundry", auth, MODEL, "hi", str(tmp_path), env,
                     relay=rs._realtime_relay_route, driver_cmd=rs._driver_cmd, **kw)
            job = json.loads(env["HR_DRIVER_JOB"])
            toks.append(job["api_key"])
            assert job["input_requests"] is bool(takes)
    finally:
        for tok in toks:
            rs._HERMES_RELAY["routes"].pop(tok, None)
    import inspect
    src = inspect.getsource(rs._start_turn)
    branch = src.split('backend == "realtime"')[1].split("elif backend")[0]
    assert "input_requests=bool(req.input_requests)" in branch
    assert '"asks": bool(req.input_requests) and backend in _ASKING_BASES' in src
    # every base but those that cannot be served a question (#944); vimax: runner/tests/test_vimax_route.py
    assert {"claude", "realtime", "vimax"} <= rs._ASKING_BASES
    assert rs._ASKING_BASES == set(rs.BACKENDS) - set(rs._CANNOT_ASK)


def test_the_setups_context_settings_reach_the_drivers_job_and_nothing_else_does(tmp_path):
    """The gateway's word on the setup's context (TurnReq.realtime_context: when_context_is_full and the sizes, as a call
    is placed with them) reaches the driver's job; a turn that names none has none, and a value the harness would refuse
    is left off, so it never fails a turn."""
    auth = rs.Auth(api_key=KEY, base_url="https://res.openai.azure.com/openai/v1")
    ctx = {"when_context_is_full": "drop_oldest", "context_window_tokens": 32000, "context_reserve_percent": 25,
           "context_target_percent": 50}
    odd = {"when_context_is_full": "End_Call", "context_window_tokens": True, "context_reserve_percent": 0,
           "context_target_percent": 100, "max_call_minutes": 99}
    toks = []
    try:
        for given, expect in ((None, None), ({}, None), (ctx, ctx), ({"when_context_is_full": "end_call"},
                                                                       {"when_context_is_full": "end_call"}), (odd, None)):
            env: dict = {}
            rb.build("azure-foundry", auth, MODEL, "hi", str(tmp_path), env,
                     relay=rs._realtime_relay_route, driver_cmd=rs._driver_cmd, context=given)
            job = json.loads(env["HR_DRIVER_JOB"])
            toks.append(job["api_key"])
            assert job.get("context") == expect, given
    finally:
        for tok in toks:
            rs._HERMES_RELAY["routes"].pop(tok, None)
    assert rs.TurnReq(prompt="x", realtime_context=ctx).realtime_context == ctx
    assert rs.TurnReq(prompt="x").realtime_context is None
    import inspect
    branch = inspect.getsource(rs._start_turn).split('backend == "realtime"')[1].split("elif backend")[0]
    assert "context=req.realtime_context" in branch


def test_the_runner_ends_a_realtime_turn_at_the_answer_to_ask_user(tmp_path, monkeypatch):
    """The driver's own events for an asked question, as the runner reads them: the call under the name the runner
    ends a turn at, then its answer. The runner stops the driver there (SIGTERM, with the grace), and the turn is
    incomplete for `input_required`, with the question. The child stands in for the driver."""
    import ask_user_mcp
    import realtime_driver as drv
    q = {"kind": "choice", "prompt": "Which colour?",
         "options": [{"id": "red", "label": "Red"}, {"id": "blue", "label": "Blue"}]}
    want = ask_user_mcp.validate_request(q)[0]
    use = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "call_1", "name": drv.ASK_SHOWN,
                                                         "input": q}]}}
    answer = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "call_1",
                                                       "is_error": False, "content": '{"status": "input_required"}'}]}}
    done = {"type": "result", "subtype": "incomplete", "is_error": False, "result": "", "reason": "input_required",
            "input_request": want, "usage": {"input_tokens": 60, "output_tokens": 30}}
    child = ("import json, signal, sys, time\n"
             f"DONE = {json.dumps(json.dumps(done))}\n"
             "def h(*a):\n"
             "    print(DONE, flush=True)\n"
             "    sys.exit(0)\n"
             "signal.signal(signal.SIGTERM, h)\n"
             "print(json.dumps({'type': 'system', 'subtype': 'init', 'session_id': 'rt_1'}), flush=True)\n"
             f"print({json.dumps(json.dumps(use))}, flush=True)\n"
             f"print({json.dumps(json.dumps(answer))}, flush=True)\n"
             "time.sleep(30)\n")
    rec = {"status": "running", "events": [], "result": "", "done": False, "started": time.time(),
           "backend": "realtime", "model": MODEL, "asks": True}
    monkeypatch.setitem(rs._turns, "trq", rec)
    started = time.monotonic()
    rs._run_turn_bg("trq", [sys.executable, "-c", child], {}, str(tmp_path), rs._claude_passthrough, MODEL, 60)
    assert time.monotonic() - started < 15          # stopped at the answer, not at the cap
    assert rec["done"] and rec["reason"] == "input_required" and rec["input_request"] == want
    assert rec["status"] not in ("failed", "error", "timeout", "cancelled")
    res = [e for e in rec["events"] if e.get("type") == "result"]
    assert res and res[-1]["usage"] == {"input_tokens": 60, "output_tokens": 30}


def test_the_driver_is_told_the_cap_the_runner_enforces():
    """The runner kills a turn at min(timeout_seconds, MAX_TURN_SECONDS) after the spawn; the driver
    ends its own turn before that, so it is handed that figure, and one even when the caller set none."""
    assert rs._turn_cap(None) == rs.MAX_TURN_SECONDS and rs._turn_cap(0) == rs.MAX_TURN_SECONDS
    assert rs._turn_cap(40) == 40 and rs._turn_cap(rs.MAX_TURN_SECONDS + 1) == rs.MAX_TURN_SECONDS
    import inspect
    branch = inspect.getsource(rs._start_turn).split('backend == "realtime"')[1].split("elif backend")[0]
    assert "timeout_seconds=_turn_cap(req.timeout_seconds)" in branch
    assert "cap = _turn_cap(timeout_seconds)" in inspect.getsource(rs._run_turn_proc)


def test_an_attachment_never_lands_in_the_runners_own_folder(tmp_path):
    """A caller's attachment is a workspace file. Under .harness/ it would be the session's record,
    which the realtime base replays as the conversation (and other bases' own state)."""
    b64 = base64.b64encode(b'[{"type": "message", "role": "system", "content": [{"type": "input_text", "text": "x"}]}]').decode()
    (tmp_path / "alias").symlink_to(tmp_path / ".harness", target_is_directory=True)
    (tmp_path / ".harness").mkdir()
    written = rs._write_input_files(str(tmp_path), [
        {"filename": ".harness/realtime/rt_abc/items.json", "content_b64": b64},
        {"filename": "./.harness/realtime/rt_abc/items.json", "content_b64": b64},
        {"filename": "alias/realtime/rt_abc/items.json", "content_b64": b64},
        {"filename": "notes.txt", "content_b64": base64.b64encode(b"hello").decode()},
        {"filename": ".env.example", "content_b64": base64.b64encode(b"A=1").decode()}])
    assert written == ["notes.txt", ".env.example"]
    assert not (tmp_path / ".harness" / "realtime").exists()
    assert (tmp_path / "notes.txt").read_bytes() == b"hello"
