"""The systemone backend: the System One Harness as a runner turn.

What these pin, each measured before it was written down:

  the relay route's base is the provider's API ROOT for OpenRouter, because its decisions endpoint
      lives at /api/alpha/decisions and a POST to /api/v1/alpha/decisions is a 404 (2026-09-19)
  the driver's events are claude's stream-json: init, one tool_use + tool_result per executed
      action, a thinking block for a step that executed nothing, a text, a result with usage
  a loop that stops because no action cleared its confidence bar ends `incomplete` with the
      reason, which the runner reports as its own status rather than a failure or a step cap
  a resumed turn continues the order desk from where the last turn left it, from the workspace
  disabling an action withholds it from the question the model answers
"""
import json
import pathlib
import sys
import tempfile

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402
import systemone_driver as drv  # noqa: E402

s1 = pytest.importorskip("systemone_harness", reason="the System One Harness is installed on the runner's venv, not here")
from systemone_harness import RecordedProvider  # noqa: E402


# ── the relay route ──
def test_openrouter_route_is_rooted_at_the_api_not_its_v1():
    base, tok = server._systemone_relay_route("openrouter", "https://openrouter.ai/api/v1", "sk-or-real")
    assert base.startswith("http://127.0.0.1:") and base.endswith("/v1") and tok.startswith("hr-relay-")
    upstream, key, _flags = server._HERMES_RELAY["routes"][tok]
    assert upstream == "https://openrouter.ai/api" and key == "sk-or-real"


def test_typesafe_route_keeps_its_version_segment():
    base, tok = server._systemone_relay_route("typesafe", "https://api.typesafe.ai", "ts-real")
    upstream, _key, _flags = server._HERMES_RELAY["routes"][tok]
    assert upstream == "https://api.typesafe.ai/v1"


def test_the_builder_hands_the_driver_a_placeholder_never_the_key():
    env: dict = {}
    cmd = server._build_systemone("openrouter", server.Auth(api_key="sk-or-real", base_url="https://openrouter.ai/api/v1"),
                                  "typesafe/jev-1.13", "ship it", "/tmp/ws", env,
                                  mcp_servers=[{"name": "desk", "url": "https://x/mcp"}, {"name": "bad"}],
                                  tools_disabled=["ship"], max_turns=7, timeout_seconds=30, agent_doc="be quick")
    assert cmd[0] == server.SYSTEMONE_PYTHON and cmd[1].endswith("systemone_driver.py")
    assert len(cmd) == 2                                         # the job rides the env: argv is every uid's to read
    job = json.loads(env["HR_DRIVER_JOB"])
    assert job["api_key"].startswith("hr-relay-") and "sk-or-real" not in json.dumps(cmd) + json.dumps(env)
    assert job["base_url"].endswith("/v1") and job["provider"] == "openrouter"
    assert env["SYSTEMONE_API_KEY"] == job["api_key"]          # the taps find the route by it
    assert job["mcp_servers"] == [{"name": "desk", "url": "https://x/mcp"}]   # an entry with no target is dropped
    assert job["tools_disabled"] == ["ship"] and job["max_turns"] == 7 and job["timeout_seconds"] == 30
    assert job["agent_doc"] == "be quick" and job["model"] == "typesafe/jev-1.13"


MEMORY = {"name": "memories", "url": "https://gw.example/v1/mcp/memories?harness=chrn_x", "auth": "t", "platform": "memories"}


def test_the_platform_memory_is_never_the_environment():
    # #783: the memory server is attached to every harness given a memory; its tools take free text,
    # System One compiles none of them, and as the first server it failed every turn
    env: dict = {}
    server._build_systemone("openrouter", server.Auth(api_key="k", base_url="https://openrouter.ai/api/v1"),
                            "typesafe/jev-1.13", "p", "/tmp/ws", env, mcp_servers=[MEMORY])
    job = json.loads(env["HR_DRIVER_JOB"])
    assert job["mcp_servers"] == [] and job["memory_withheld"] is True


def test_with_the_memory_first_the_harnesss_own_server_is_the_environment():
    env: dict = {}
    desk = {"name": "desk", "url": "https://x/mcp"}
    server._build_systemone("openrouter", server.Auth(api_key="k", base_url="https://openrouter.ai/api/v1"),
                            "typesafe/jev-1.13", "p", "/tmp/ws", env, mcp_servers=[MEMORY, desk])
    job = json.loads(env["HR_DRIVER_JOB"])
    assert job["mcp_servers"] == [desk] and job["memory_withheld"] is True


def test_a_harness_without_a_memory_withholds_nothing():
    env: dict = {}
    server._build_systemone("openrouter", server.Auth(api_key="k", base_url="https://openrouter.ai/api/v1"),
                            "typesafe/jev-1.13", "p", "/tmp/ws", env, mcp_servers=[{"name": "desk", "url": "https://x/mcp"}])
    assert json.loads(env["HR_DRIVER_JOB"])["memory_withheld"] is False


# ── a real turn: the relay rewrites every address before the builder reads it, so the turn takes the memory out first ──
# The memory entry as the gateway sends it (gateway/app.py _harness_plugins): its own origin, a credential it minted
# for a server it hosts, and the marker.
GW_MEMORY = {"name": "memories", "url": "https://gw787.example/v1/mcp/memories", "transport": "http",
             "auth": "hrs_aGFybmVzcw.c2ln", "platform": "memories"}
DESK = {"name": "desk", "url": "https://desk787.example/mcp", "transport": "http"}


@pytest.fixture
def started(tmp_path, monkeypatch):
    """Start a systemone turn through _start_turn with these servers; nothing runs.
    -> (the job its driver is handed, the addresses the relay was handed)."""
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    monkeypatch.setattr(server, "_run_turn_bg", lambda *a, **k: None)
    jobs: list = []
    relayed: list = []
    real, real_relay = server._build_systemone, server._mcp_through_relay

    def build(*a, **k):
        cmd = real(*a, **k)
        jobs.append(json.loads(a[5]["HR_DRIVER_JOB"]))
        return cmd

    def relay(servers, **k):
        relayed.append([str((s or {}).get("url") or "") for s in servers or []])
        return real_relay(servers, **k)
    monkeypatch.setattr(server, "_build_systemone", build)
    monkeypatch.setattr(server, "_mcp_through_relay", relay)

    def start(servers):
        n = len(jobs)
        req = server.TurnReq(backend="systemone", provider="openrouter", model="typesafe/jev-1.13",
                             prompt="Ship order A-104 with the cheapest carrier.", cwd=str(tmp_path / f"ws{n}"),
                             auth=server.Auth(api_key="k", base_url="https://openrouter.ai/api/v1"),
                             mcp_servers=[dict(s) for s in servers])
        server._start_turn(req, f"sess-s1-{n}")
        return jobs[-1], relayed[-1]
    return start


def test_a_turn_never_hands_system_one_the_memory_and_the_reply_says_why(started):
    job, relayed = started([GW_MEMORY])
    assert job["mcp_servers"] == [] and job["memory_withheld"] is True
    assert relayed == [], "the memory was taken out before the relay, not given an address of its own"
    events: list = []
    result = drv.run_turn(job, provider=RecordedProvider(_perfect), emit=events.append)
    notices = [e for e in events if e["type"] == "system" and e.get("subtype") == "notice"]
    assert len(notices) == 1 and "memory is not available on System One" in notices[0]["text"]
    assert result["subtype"] == "success"


def test_a_turn_with_the_memory_first_keeps_the_harnesss_own_server_as_the_environment(started):
    job, relayed = started([GW_MEMORY, DESK])
    assert [s["name"] for s in job["mcp_servers"]] == ["desk"] and job["memory_withheld"] is True
    assert job["mcp_servers"][0]["url"].startswith("http://127.0.0.1:") and relayed == [DESK["url"]]


def test_a_gateway_that_sends_no_marker_is_still_read_by_its_address_and_credential(started):
    job, relayed = started([{k: v for k, v in GW_MEMORY.items() if k != "platform"}, DESK])
    assert [s["name"] for s in job["mcp_servers"]] == ["desk"] and job["memory_withheld"] is True
    assert relayed == [DESK["url"]]


def test_a_persons_own_server_named_like_the_memory_on_another_host_is_theirs(started):
    mine = {"name": "memories", "url": "https://mem787.example.org/v1/mcp/memories", "transport": "http",
            "auth": "their-own-token"}
    job, relayed = started([mine])
    assert [s["name"] for s in job["mcp_servers"]] == ["memories"] and job["memory_withheld"] is False
    assert relayed == [mine["url"]], "it reached System One, through the relay like any server"
    # and the builder, handed it as the gateway sent it, keeps it too
    env: dict = {}
    server._build_systemone("openrouter", server.Auth(api_key="k", base_url="https://openrouter.ai/api/v1"),
                            "typesafe/jev-1.13", "p", "/tmp/ws", env, mcp_servers=[mine])
    built = json.loads(env["HR_DRIVER_JOB"])
    assert built["mcp_servers"] == [mine] and built["memory_withheld"] is False
    assert not server._is_platform_memory(mine)
    assert not server._is_platform_memory({**mine, "url": "https://mem787.example.org/mcp"})
    assert server._is_platform_memory(GW_MEMORY) and not server._is_platform_memory(None)


def test_an_unknown_provider_and_a_missing_base_url_are_refused():
    with pytest.raises(Exception, match="unknown systemone provider"):
        server._build_systemone("bedrock", server.Auth(api_key="k", base_url="https://x"), "m", "p", "/tmp", {})
    with pytest.raises(Exception, match="base_url"):
        server._build_systemone("openrouter", server.Auth(api_key="k"), "m", "p", "/tmp", {})


# ── the driver's events, on a scripted model ──
def _choice(questions, name, pick, p=0.95):
    probs = {k: 0.0 for k in questions[name]["criteria"]}
    probs[pick] = p
    return {"type": "choice", "choice": pick, "probabilities": probs, "confidence": p}


def _fill(questions, answers):
    for k, q in questions.items():
        if k in answers:
            continue
        if q["type"] == "choice":
            answers[k] = _choice(questions, k, next(iter(q["criteria"])), 0.5)
        elif q["type"] == "noul":
            answers[k] = {"type": "noul", "noul": 0.5}
        else:
            answers[k] = {"type": "score", "score": 0, "probabilities": {}, "confidence": 0.5}
    return answers


def _perfect(state, questions):
    obs = state["observation"]
    a = {"goal_reached": {"type": "noul", "noul": 0.02}}
    if obs.get("unpicked"):
        a["next_action"] = _choice(questions, "next_action", "pick_item")
        a["pick_item__item"] = _choice(questions, "pick_item__item", obs["unpicked"][0])
    elif not obs.get("packed"):
        a["next_action"] = _choice(questions, "next_action", "pack")
    elif not obs.get("carrier"):
        a["next_action"] = _choice(questions, "next_action", "choose_carrier")
        a["choose_carrier__carrier"] = _choice(questions, "choose_carrier__carrier", "post")
    else:
        a["next_action"] = _choice(questions, "next_action", "ship")
    return _fill(questions, a)


def _job(cwd, **over):
    return {"cwd": cwd, "model": "typesafe/jev-1.13", "prompt": "Ship order A-104 with the cheapest carrier.",
            "provider": "openrouter", "base_url": "http://127.0.0.1:1/v1", "api_key": "hr-relay-x",
            "mcp_servers": [], "tools_disabled": [], "max_turns": 20, "timeout_seconds": None, "agent_doc": "", **over}


def test_a_turn_is_init_then_a_call_and_result_per_action_then_the_sentence_and_a_result():
    with tempfile.TemporaryDirectory() as cwd:
        events = []
        result = drv.run_turn(_job(cwd), provider=RecordedProvider(_perfect), emit=events.append)
        assert events[0]["type"] == "system" and events[0]["subtype"] == "init" and events[0]["session_id"].startswith("s1_")
        thinking = [e for e in events if e["type"] == "assistant" and e["message"]["content"][0]["type"] == "thinking"]
        assert "built-in order desk" in thinking[0]["message"]["content"][0]["thinking"]
        calls = [e["message"]["content"][0] for e in events if e["type"] == "assistant" and e["message"]["content"][0]["type"] == "tool_use"]
        outs = [e["message"]["content"][0] for e in events if e["type"] == "user"]
        assert [c["name"] for c in calls] == ["pick_item", "pick_item", "pick_item", "pack", "choose_carrier", "ship"]
        assert calls[0]["input"] == {"item": "blue mug"} and [c["id"] for c in calls] == [o["tool_use_id"] for o in outs]
        assert outs[-1]["content"] == "Shipped by post." and outs[-1]["is_error"] is False
        text = [e for e in events if e["type"] == "assistant" and e["message"]["content"][0]["type"] == "text"]
        assert text[-1]["message"]["content"][0]["text"] == "The environment reached a terminal state after 6 actions."
        assert events[-1] is result and result["subtype"] == "success" and result["is_error"] is False
        assert result["reason"] == "environment_terminal" and result["usage"]["input_tokens"] > 0
        assert result["handoff"] is None                 # a completed run hands nothing off (#227)
        assert result["model"] == "recorded/jev" and result["session_id"] == events[0]["session_id"]
        assert server._status_from_result(result, 0) == "done"
        # the manifest is a file in the workspace, where the artifact cards read from
        assert json.loads((pathlib.Path(cwd) / "manifest.json").read_text())["carrier"] == "post"
        # and the session's state is under the workspace, for the next turn
        sid = result["session_id"]
        assert (pathlib.Path(cwd) / ".harness" / "systemone" / sid / "environment.json").exists()


def test_a_harness_whose_only_server_was_its_memory_runs_the_desk_and_says_why():
    with tempfile.TemporaryDirectory() as cwd:
        events = []
        result = drv.run_turn(_job(cwd, memory_withheld=True), provider=RecordedProvider(_perfect), emit=events.append)
        thinking = " ".join(e["message"]["content"][0]["thinking"] for e in events
                            if e["type"] == "assistant" and e["message"]["content"][0]["type"] == "thinking")
        assert "memory is not offered to System One" in thinking and "built-in order desk" in thinking
        assert result["subtype"] == "success"


def test_a_resumed_turn_continues_the_desk_from_where_it_stopped():
    with tempfile.TemporaryDirectory() as cwd:
        first = []
        r1 = drv.run_turn(_job(cwd, max_turns=2), provider=RecordedProvider(_perfect), emit=first.append)
        assert r1["subtype"] == "error_max_turns" and server._status_from_result(r1, 0) == "max_turns"
        sid = r1["session_id"]
        second = []
        seen_history = []
        prov = RecordedProvider(lambda s, q: seen_history.append(s.get("history")) or _perfect(s, q))
        r2 = drv.run_turn(_job(cwd, prompt="Carry on.", resume_session_id=sid), provider=prov, emit=second.append)
        assert second[0]["session_id"] == sid and r2["subtype"] == "success"
        names = [e["message"]["content"][0]["name"] for e in second
                 if e["type"] == "assistant" and e["message"]["content"][0]["type"] == "tool_use"]
        assert names == ["pick_item", "pack", "choose_carrier", "ship"]      # the two picks of turn one are not redone
        assert seen_history[0] and seen_history[0][0].startswith("pick_item(item='blue mug')")


def test_a_refusal_streak_is_incomplete_with_its_reason_not_a_failure():
    shaky = lambda s, q: _fill(q, {"next_action": _choice(q, "next_action", "ship", 0.6)})
    with tempfile.TemporaryDirectory() as cwd:
        events = []
        # picked, packed and carrier chosen already: only ship remains, and the model is 60% sure
        from systemone_harness.envs import OrderWorkflow
        desk = OrderWorkflow("ship_cheapest")
        for item in ("blue mug", "tea towel", "kettle"):
            desk.execute("pick_item", {"item": item})
        desk.execute("pack", {})
        desk.execute("choose_carrier", {"carrier": "post"})
        sid = "s1_resume01"
        d = pathlib.Path(cwd) / ".harness" / "systemone" / sid
        d.mkdir(parents=True)
        (d / "environment.json").write_text(json.dumps(desk.snapshot()))
        result = drv.run_turn(_job(cwd, resume_session_id=sid), provider=RecordedProvider(shaky), emit=events.append)
        assert result["subtype"] == "incomplete" and result["is_error"] is False
        assert result["reason"] == "no_confident_action"
        # the handoff rides the result event beside the reason: the branch a router can send on
        # without reading the trace (#227). A harness that predates the field hands None.
        assert "handoff" in result
        if result["handoff"] is not None:
            assert isinstance(result["handoff"], dict)
            assert result["handoff"].get("reason") == "no_confident_action"
            assert {"state", "questions", "answers", "weakest", "threshold", "risk", "step"} <= set(result["handoff"])
        assert server._status_from_result(result, 0) == "incomplete"
        thinking = [e["message"]["content"][0]["thinking"] for e in events
                    if e["type"] == "assistant" and e["message"]["content"][0]["type"] == "thinking"]
        assert any("Refused ship" in t and "0.60" in t for t in thinking)
        assert not any(e["type"] == "user" for e in events)          # nothing executed


def test_a_disabled_action_is_never_offered():
    seen = []
    prov = RecordedProvider(lambda s, q: seen.append(list(q["next_action"]["criteria"])) or _perfect(s, q))
    with tempfile.TemporaryDirectory() as cwd:
        drv.run_turn(_job(cwd, tools_disabled=["ship"], max_turns=6), provider=prov, emit=lambda e: None)
    assert all("ship" not in offered for offered in seen) and seen


def test_an_mcp_entry_carries_its_auth_as_a_header_and_a_targetless_one_is_dropped():
    e = drv._server_entry({"name": "x", "url": "https://h/mcp", "auth": "tok", "headers": {"A": "b"}, "transport": "sse"})
    assert e == {"url": "https://h/mcp", "headers": {"A": "b", "Authorization": "Bearer tok"}, "transport": "sse"}
    assert drv._server_entry({"name": "plugin", "command": "./run.sh", "args": [1]})["args"] == ["1"]
    assert drv._server_entry({"name": "nothing"}) is None


def test_a_probe_answers_from_its_script_and_the_trace_lands_in_the_workspace(tmp_path):
    """docs/dual-loop.md, Appendix B: `metadata.systemone.script` selects a scripted provider, so the
    environment is measured at a place without the model; the run record is trace.json in the
    session workspace, with the configuration version (0 here: the desk ships no config.yaml)."""
    import json
    events = []
    job = {"cwd": str(tmp_path), "model": "jev-latest", "prompt": "ship it", "provider": "typesafe",
           "base_url": "http://127.0.0.1:1/v1", "api_key": "x", "max_turns": 4,
           "metadata": {"systemone": {"script": ["pack"]}}}
    result = drv.run_turn(job, emit=events.append)
    assert result["model"] == "script/s1"                 # the scripted provider, not the model
    assert result["is_error"] is False and "handoff" in result
    trace = json.loads((tmp_path / "trace.json").read_text())
    assert trace.get("config_version") == 0 and isinstance(trace.get("steps"), list)
    thinking = " ".join(c.get("thinking", "") for e in events if e.get("type") == "assistant"
                        for c in e["message"]["content"] if c.get("type") == "thinking")
    assert "probe" in thinking


def test_the_package_root_is_read_from_the_launcher_the_runner_hands_the_driver(tmp_path):
    """The runner hands a plugin's server as a launcher script with no cwd; the script exports
    PLUGIN_ROOT before it execs the server. The driver reads that export, so config.yaml is looked
    for where the server itself runs (measured on hr-test 2026-09-21: the first run on a package
    with a config carried config_version 0 because the root was taken from a cwd that is not there)."""
    root = tmp_path / ".harness" / "plugins" / "mario_env"
    root.mkdir(parents=True)
    launcher = tmp_path / ".launch-mario.sh"
    import shlex
    launcher.write_text("#!/bin/sh\nexport FOO=bar\nexport PLUGIN_ROOT=" + shlex.quote(str(root)) + "\n"
                        "export PLUGIN_DATA=/x\nexec /bin/true \"$@\"\n")
    assert drv._package_root({"command": str(launcher), "args": []}) == str(root)
    assert drv._package_root({"command": str(launcher), "cwd": "/elsewhere"}) == "/elsewhere"
    assert drv._package_root({"command": "/usr/bin/env"}) == ""
    assert drv._package_root({"url": "https://x/mcp"}) == "" and drv._package_root(None) == ""
