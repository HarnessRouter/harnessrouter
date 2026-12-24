"""The vimax base, as the runner sees it (runner/vimax_backend.py).

  the model's address and key in the turn's environment are the relay's and its placeholder, under the
      names ViMax's own client reads; the connection's key is in neither the environment nor the job
  ViMax's own switches and second keys are taken out of the environment a harness set
  ViMax has no MCP client: the job carries the servers' names and nothing else of them
  the gateway's media server is the exception: its address and the turn's credential go to the driver
  a provider this base cannot be pointed at, and a connection with no key, are refused before a process
  the session is found by its history file, and only by an id that is one
"""
import json
import pathlib
import sys
import types

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
pytest.importorskip("fastapi")

import vimax_backend as vb  # noqa: E402

KEY = "sk-the-connections-real-key"


WEATHER = {"name": "weather", "url": "https://mcp.example.com", "transport": "", "enabled": True, "disabled_tools": []}


def build(env=None, **kw):
    env = {} if env is None else env
    seen = {}

    def relay(base_url, api_key):
        seen["relay"] = (base_url, api_key)
        return "http://127.0.0.1:9/v1", "hr-relay-placeholder"

    def driver_cmd(python, driver, job, env_):
        seen["job"] = job
        return [python, driver]

    auth = types.SimpleNamespace(api_key=kw.pop("api_key", KEY), base_url=kw.pop("base_url", "https://api.example.com/v1"))
    cmd = vb.build(kw.pop("provider", "openai-api"), auth, "m1", "a film", "/ws", env, relay=relay, driver_cmd=driver_cmd, **kw)
    return cmd, env, seen


def test_the_turn_gets_the_relay_and_its_placeholder_and_never_the_key():
    cmd, env, seen = build()
    assert cmd == [vb.PYTHON, vb.DRIVER]
    assert seen["relay"] == ("https://api.example.com/v1", KEY)
    assert env["VIMAX_LLM_BASE_URL"] == "http://127.0.0.1:9/v1"
    assert env["VIMAX_LLM_API_KEY"] == "hr-relay-placeholder" and env["VIMAX_LLM_MODEL"] == "m1"
    assert KEY not in json.dumps(env) and KEY not in json.dumps(seen["job"])
    assert "hr-relay-placeholder" not in json.dumps(seen["job"])      # in the environment only, where the runner looks


def test_vimaxs_own_switches_and_second_keys_are_taken_out_of_the_environment():
    env = {name: "1" for name in vb._ENV_OFF}
    env["KEPT"] = "yes"
    _, env, _ = build(env=env)
    assert not [name for name in vb._ENV_OFF if name in env]
    assert env["KEPT"] == "yes"


def test_the_libraries_of_a_turn_start_one_thread_each_unless_the_harness_says_otherwise():
    _, env, _ = build(env={"OMP_NUM_THREADS": "3"})
    assert {name: env[name] for name in vb._ONE_THREAD} == {**dict.fromkeys(vb._ONE_THREAD, "1"), "OMP_NUM_THREADS": "3"}


def test_the_job_carries_an_mcp_servers_address_and_never_its_credential():
    """The address is the runner's relay by the time a job is built, and the relay holds the credential."""
    servers = [{"name": "weather", "url": "https://mcp.example.com", "auth": "Bearer secret-token",
                "headers": {"authorization": "Bearer secret-token"}}, {"name": "no address"}, "not a server"]
    _, _, seen = build(mcp_servers=servers, tools_disabled=["memory_write", ""], skills=[{"name": "pdf", "entry": "/x"}],
                       resume_session_id="s1", timeout_seconds=600, agent_doc="Be brief.")
    job = seen["job"]
    assert job["mcp_servers"] == [WEATHER]
    assert "secret-token" not in json.dumps(job)
    # a skill travels as the Realtime base's job carries one; the driver reads its entry only from inside the workspace
    assert job["tools_disabled"] == ["memory_write"] and job["skills"] == [{"name": "pdf", "desc": "", "entry": "/x"}]
    assert job["input_requests"] is False and build(input_requests=True)[2]["job"]["input_requests"] is True
    # a server that runs as a command has no address; one that is off, and a server's own disabled tools, are said
    local = build(mcp_servers=[{"name": "local", "command": "node", "args": ["x.js"], "enabled": False,
                                "disabledTools": ["drop"]}])[2]["job"]["mcp_servers"]
    assert local == [{"name": "local", "url": "", "transport": "", "enabled": False, "disabled_tools": ["drop"],
                      "command": "node", "args": ["x.js"], "env": {}}]
    # its command, its arguments and its own env travel as given; the driver starts it (vimax_tools.StdioServer)
    probe = build(mcp_servers=[{"name": "probe", "command": "python3", "args": ["/p/bin/probe.py", "--x"],
                                "env": {"PROBE_KEY": "own", "N": 3}}])[2]["job"]["mcp_servers"]
    assert probe == [{"name": "probe", "url": "", "transport": "", "enabled": True, "disabled_tools": [],
                      "command": "python3", "args": ["/p/bin/probe.py", "--x"], "env": {"PROBE_KEY": "own", "N": "3"}}]
    assert build(mcp_servers=[{"name": "old", "url": "http://127.0.0.1:1/t/sse", "transport": "sse"}])[2]["job"][
        "mcp_servers"][0]["transport"] == "sse"
    assert (job["resume_session_id"], job["timeout_seconds"], job["agent_doc"]) == ("s1", 600, "Be brief.")
    assert (job["cwd"], job["model"], job["prompt"], job["src"]) == ("/ws", "m1", "a film", vb.SRC)


def test_the_media_server_goes_to_the_driver_with_its_credential_and_is_not_one_the_turn_runs_without():
    media = {"name": "media", "id": "mcp.media", "url": "https://gateway.example/v1/mcp/media", "auth": "hrs_turn-credential"}
    servers = [{"name": "weather", "url": "https://mcp.example.com", "auth": "Bearer secret-token"}, media]
    cmd, env, seen = build(mcp_servers=servers)
    job = seen["job"]
    assert job["media"] == {"url": "https://gateway.example/v1/mcp/media",
                            "headers": {"Authorization": "Bearer hrs_turn-credential"}}
    assert job["mcp_servers"] == [WEATHER]
    assert "secret-token" not in json.dumps(job)
    assert "hrs_turn-credential" not in " ".join(cmd)      # the job travels in the environment, not the command line
    assert build(mcp_servers=servers[:1])[2]["job"]["media"] is None
    off = build(mcp_servers=[{**media, "enabled": False}])[2]["job"]     # switched off: not the driver's, and not a turn's
    assert off["media"] is None and [(s["name"], s["enabled"]) for s in off["mcp_servers"]] == [("media", False)]
    assert "hrs_turn-credential" not in json.dumps(off)


@pytest.mark.parametrize("kw", [{"provider": "bedrock"}, {"api_key": ""}, {"base_url": ""}])
def test_what_this_base_cannot_run_on_is_refused_before_a_process(kw):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        build(**kw)
    assert e.value.status_code == 400


def test_the_session_is_found_by_its_history_file(tmp_path):
    assert vb.session_present(str(tmp_path), [], "s1") is False
    path = vb.history_path(str(tmp_path), "s1")
    path.parent.mkdir(parents=True)
    path.write_text("[]", encoding="utf-8")
    assert vb.session_present(str(tmp_path), [], "s1") is True
    path.write_text('{"not": "a list"}', encoding="utf-8")
    assert vb.session_present(str(tmp_path), [], "s1") is False
    for bad in ("", "../s1", "s1\n", "a/b"):
        assert vb.session_present(str(tmp_path), [], bad) is False


def test_the_driver_and_the_backend_agree_on_where_the_history_is(tmp_path):
    import vimax_driver
    assert vimax_driver.history_path(tmp_path, "s1") == vb.history_path(str(tmp_path), "s1")


@pytest.mark.parametrize("provider", ["anthropic", "azure"])
def test_an_anthropic_or_azure_connection_runs_through_the_relay_like_the_others(provider):
    """ViMax's client always talks to the runner's relay, which reaches Anthropic's and Azure's chat-completions routes
    as it does for kimi, jiuwenswarm and fx (0.46.0 matrix, 2026-12-15: a person whose only key was one of these was
    offered none of the 67 models)."""
    assert provider in vb.PROVIDERS
    cmd, env, seen = build(provider=provider)
    assert cmd and seen["relay"] == ("https://api.example.com/v1", KEY)     # the connection goes to the relay
    assert KEY not in json.dumps(env) and env["VIMAX_LLM_BASE_URL"] == "http://127.0.0.1:9/v1"


def test_an_sse_server_reaches_the_driver_as_the_runners_bridge_and_a_streamable_one_as_its_address(tmp_path):
    """The plugin matrix's sse row said the server "could not be reached" (0.46.0-rc.6, 2026-12-15): the driver has
    no SSE client. The runner's bridge table turns the relayed SSE address into a launcher of mcp_bridge.py, the one
    the CLI bases without SSE get, and the driver starts it as a command (vimax_tools.StdioServer). The address in
    the launcher is the relay's, from the harness's config, never one a model gave."""
    server = pytest.importorskip("server")
    assert server._BRIDGED_TRANSPORTS["vimax"] == ("sse",)
    relayed = [{"name": "probe", "url": "http://127.0.0.1:5555/hr-mcp-abc/sse", "transport": "sse", "enabled": True},
               {"name": "weather", "url": "http://127.0.0.1:5555/hr-mcp-def/mcp", "enabled": True}]
    out = server._sse_bridges(str(tmp_path), relayed, "vimax")
    assert out[1] == relayed[1]                                 # streamable HTTP: the driver's own client
    bridged = vb._job_server(out[0])
    assert bridged["url"] == "" and bridged["args"] == [] and bridged["env"] == {}
    launcher = pathlib.Path(bridged["command"])
    assert launcher.parent == tmp_path / ".harness" / "mcp-bridge"
    text = launcher.read_text()
    assert "export HR_MCP_URL=http://127.0.0.1:5555/hr-mcp-abc/sse" in text and "HR_MCP_TRANSPORT=sse" in text
    assert text.rstrip().endswith(f"exec python3 {server._MCP_BRIDGE}")
