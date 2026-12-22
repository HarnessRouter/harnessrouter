"""What server.py writes for a Z Code turn, and why each part of it is there.

This CLI has no --model flag and no base-url or key environment variable: ONE file,
$HOME/.zcode/v2/provider_config.json, is both the endpoint and the model. The bundle validates it
with a strict schema and, when validation fails, discards it IN SILENCE — measured 2026-12-04 on
CLI 0.18.3, an unsupported schemaVersion, one unrecognised key and a file that is not JSON at all
all produce the same single line, "Error: Select a model before sending a message", with nothing
under --verbose, nothing with ZCODE_DEBUG=1 and nothing in the CLI's own JSONL log, while the file
is read and rejected six times per run. So a drift in this writer does not read as a wiring bug; it
reads as a base that cannot run at all and will not say why. These tests pin the shape.
"""
import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402

KEY = "sk-real-key-0123456789abcdef"


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    d = tmp_path / "ws"
    d.mkdir()
    return d


def _built(ws, provider="openai-api", base="https://up.example/v1", key=KEY, model="served/model",
           **kw) -> dict:
    env: dict = {}
    auth = server.Auth(api_key=key, base_url=base)
    cmd = server._build_zcode(provider, auth, model, "hi", str(ws), env, **kw)
    job = json.loads(env["HR_DRIVER_JOB"])
    pc = json.loads((ws / server._ZCODE_PROVIDER_CONFIG).read_text())
    cfg = json.loads((ws / server._ZCODE_USER_CONFIG).read_text())
    return {"cmd": cmd, "env": env, "job": job, "provider_config": pc, "config": cfg}


def _rule(pc: dict) -> dict:
    return pc["config"]["providerConfigRules"]["providerRules"][0]["config"]


# ── the endpoint and the model ────────────────────────────────────────────────────────────────
def test_an_openai_connection_gets_the_chat_completions_wire_on_the_relay(ws):
    out = _built(ws)
    rule = _rule(out["provider_config"])
    assert rule["api"]["type"] == "openai-chat-completions"
    # the relay's /v1 base, which this wire joins /chat/completions onto
    assert rule["api"]["baseUrl"].startswith("http://127.0.0.1:") and rule["api"]["baseUrl"].endswith("/v1")
    assert set(rule["access"]) == {"type", "apiKey"} and rule["access"]["type"] == "api-key"


def test_an_anthropic_connection_gets_the_messages_wire_on_the_relays_origin(ws):
    rule = _rule(_built(ws, provider="anthropic", base="https://api.anthropic.com/v1")["provider_config"])
    assert rule["api"]["type"] == "anthropic-messages"
    # the ORIGIN: this wire appends /v1/messages itself, so the base must not already carry /v1
    assert rule["api"]["baseUrl"].startswith("http://127.0.0.1:") and not rule["api"]["baseUrl"].endswith("/v1")


def test_a_custom_endpoint_declared_anthropic_takes_the_messages_wire_too(ws):
    auth = server.Auth(api_key=KEY, base_url="https://host.example/anthropic", api_format="anthropic")
    env: dict = {}
    server._build_zcode("openai-api", auth, "m", "hi", str(ws), env)
    pc = json.loads((ws / server._ZCODE_PROVIDER_CONFIG).read_text())
    assert _rule(pc)["api"]["type"] == "anthropic-messages"


def test_the_model_is_named_in_the_three_places_the_cli_reads_it(ws):
    pc = _built(ws)["provider_config"]
    rule = _rule(pc)
    assert rule["personalModelIds"] == ["served/model"] and rule["modelOrder"] == ["served/model"]
    manual = pc["config"]["modelConfigRules"]["manualProviderModelRules"]
    assert [m["modelId"] for m in manual] == ["served/model"]
    # the field that stands in for the --model flag this CLI does not have
    assert pc["config"]["defaultModelSelection"]["modelId"] == "served/model"
    assert pc["config"]["defaultModelSelection"]["providerId"] == server._ZCODE_PROVIDER_ID


def test_the_file_carries_only_the_keys_the_strict_schema_takes(ws):
    """One key the schema does not know rejects the WHOLE file, with the same silent symptom as a
    missing one, so the set is pinned rather than left to drift."""
    pc = _built(ws)["provider_config"]
    assert set(pc) == {"schemaVersion", "config"} and pc["schemaVersion"] == 1
    assert set(pc["config"]) == {"providerOrder", "providerConfigRules", "modelConfigRules",
                                 "defaultModelSelection"}
    rule = _rule(pc)
    assert set(rule) == {"group", "access", "api", "personalModelIds", "modelOrder"}
    manual = pc["config"]["modelConfigRules"]["manualProviderModelRules"][0]
    assert set(manual) == {"modelId", "providerId", "config"}
    assert set(manual["config"]) == {"enabled", "properties", "optionSpecs"}
    assert set(manual["config"]["properties"]) == {"contextWindow", "supportsJsonSchemaOutput",
                                                   "supportsNativeWebSearch",
                                                   "supportsMidConversationSystem", "inputFormat"}
    assert set(manual["config"]["optionSpecs"]) == {"reasoningLevel", "maxOutputTokens"}


# ── the key ───────────────────────────────────────────────────────────────────────────────────
def test_the_connections_real_key_is_never_what_the_file_holds(ws):
    out = _built(ws)
    held = _rule(out["provider_config"])["access"]["apiKey"]
    assert held.startswith("hr-relay-") and KEY not in json.dumps(out["provider_config"])
    assert KEY not in json.dumps(out["cmd"]) and KEY not in json.dumps(out["env"])


def test_a_keyless_connection_rides_the_relay_too(ws):
    """The relay is what carries a switched model to the provider (`model_as`), and a keyless
    connection switches models as a keyed one does, so its turn rides the relay too, with no key
    behind the placeholder."""
    out = _built(ws, key="")
    held = _rule(out["provider_config"])["access"]["apiKey"]
    assert held.startswith("hr-relay-")
    assert _rule(out["provider_config"])["api"]["baseUrl"].startswith("http://127.0.0.1:")
    upstream, key, flags = server._HERMES_RELAY["routes"][held]
    assert upstream == "https://up.example/v1" and key == ""


def test_both_files_are_private_to_the_session(ws):
    _built(ws)
    for rel in (server._ZCODE_PROVIDER_CONFIG, server._ZCODE_USER_CONFIG):
        assert (ws / rel).stat().st_mode & 0o077 == 0, rel


def test_both_files_are_kept_out_of_the_checkpoint_tarball(ws):
    """They are rewritten every turn and carry the turn's relay placeholder and any MCP header, and
    the session DATABASE beside them must travel — so the exclusion is per file."""
    for rel in (server._ZCODE_PROVIDER_CONFIG, server._ZCODE_USER_CONFIG):
        assert f"./{rel}" in server.CHECKPOINT_EXCLUDE, rel
    assert not any(str(x).rstrip("/").endswith(".zcode") for x in server.CHECKPOINT_EXCLUDE)


def test_the_clis_own_churn_is_not_checkpointed_but_its_session_database_is():
    """Its JSONL log and v2 runtime scratch are written at every start and are not part of any
    conversation, so they go in _REBUILT_CACHES (which is also git-ignored — the .git history
    travels in the tarball). cli/db is the session database `--resume` reads: it must travel, so it
    is deliberately absent from both lists."""
    assert ".harness/home/.zcode/cli/log" in server._REBUILT_CACHES
    assert ".harness/home/.zcode/v2/runtime" in server._REBUILT_CACHES
    assert not any("/.zcode/cli/db" in str(x) for x in server._REBUILT_CACHES)
    assert not any("/.zcode/cli/db" in str(x) for x in server.CHECKPOINT_EXCLUDE)


# ── the user config: MCP, and the CLI's own memory ────────────────────────────────────────────
def test_an_mcp_server_of_each_transport_is_written_in_the_shape_the_schema_takes(ws):
    out = _built(ws, mcp_servers=[
        {"name": "local", "command": "python3", "args": ["-m", "srv"], "env": {"T": "1"}},
        {"name": "remote", "url": "https://mcp.example/mcp"},
        {"name": "evented", "url": "https://mcp.example/sse", "transport": "sse"},
    ])
    servers = out["config"]["mcp"]["servers"]
    assert servers["local"] == {"type": "stdio", "command": "python3", "args": ["-m", "srv"],
                                "env": {"T": "1"}}
    assert servers["remote"] == {"type": "http", "url": "https://mcp.example/mcp"}
    assert servers["evented"] == {"type": "sse", "url": "https://mcp.example/sse"}


def test_the_cli_s_own_memory_is_switched_off_only_when_the_platform_s_is_attached(ws):
    assert "features" not in _built(ws)["config"]
    cfg = _built(ws, own_memory_off=True)["config"]
    assert cfg["features"]["memory"] is False and cfg["memory"]["use"] is False


def test_the_clis_bundled_plugins_are_off_on_every_turn(ws):
    """Measured on CLI 0.18.4 (Z Code 4.2.0): with its bundled plugins on, a turn was offered 21
    tools nobody configured, among them mcp__node_repl__js, a JavaScript REPL that runs code with
    the shell switched off, so a switched-off shell would not have been off. Off, the request
    carries exactly ALL_ZCODE_TOOLS, and the turn's own MCP servers are unaffected."""
    assert _built(ws)["config"]["plugins"] == {"enabled": False}
    assert _built(ws, own_memory_off=True)["config"]["plugins"] == {"enabled": False}


# ── the command line ──────────────────────────────────────────────────────────────────────────
def test_the_turn_runs_the_headless_surface_with_the_mode_pinned(ws):
    job = _built(ws)["job"]
    argv = job["zcode"], job["prompt"]
    assert argv == (server.ZCODE_BIN, "hi")
    assert job["home"] == str(ws / server._ZCODE_HOME)


def test_every_tool_the_runner_never_offers_is_withheld_on_every_turn(ws):
    off = set(_built(ws)["job"]["tools_disabled"])
    assert set(server._ZCODE_NEVER) <= off
    # and what is left is exactly the catalog's list
    assert off & set(server.ALL_ZCODE_TOOLS) == set()


def test_a_withheld_tool_rides_beside_them(ws):
    off = _built(ws, tools_disabled=["Bash", "WebFetch (fetch a page)"])["job"]["tools_disabled"]
    assert "Bash" in off and "WebFetch" in off and "WebFetch (fetch a page)" not in off


def test_an_unknown_session_id_is_not_passed_as_resume(ws):
    """--resume on an id the store does not hold is a hard exit 1 with no model request, never a
    new conversation (measured on 0.18.3), so the builder asks the store first."""
    assert _built(ws, resume_session_id="sess_nope")["job"]["resume_session_id"] == ""


# ── what the first live column found: two things the file alone could not carry ───────────────
def test_the_relay_placeholder_rides_the_environment_as_well_as_the_file(ws):
    """_relay_served_model and _relay_usage find a turn's route by scanning the turn's ENV values
    for the placeholder bearer. A token that lived only in provider_config.json left every turn of
    the first live column (2026-12-05, vercel x gpt-5.4) with no served model and no token split:
    four turns, all `unlabelled`, input and cache_read 0, matrix rule 2 unanswerable."""
    out = _built(ws)
    placeholder = _rule(out["provider_config"])["access"]["apiKey"]
    assert placeholder.startswith("hr-relay-")
    assert placeholder in out["env"].values(), out["env"].keys()
    # and the REAL key is in neither (#615)
    assert KEY not in json.dumps(out["env"]) and KEY not in json.dumps(out["provider_config"])
    # the variable this CLI never reads is prefixed so a stdio MCP server does not start with it; NODE_OPTIONS carries only
    # the preload, which takes its own option back out at the CLI's start (zcode_preload.cjs)
    assert all(k.startswith("HR_") or k in ("HOME", "NODE_OPTIONS") for k in out["env"]), out["env"].keys()
    assert out["env"]["NODE_OPTIONS"] == f"--require {server.ZCODE_PRELOAD_CJS}"


def test_the_turns_route_sends_the_model_the_turn_asked_for(ws):
    out = _built(ws, model="served/model")
    flags = server._HERMES_RELAY["routes"][out["env"]["HR_ZCODE_RELAY_TOKEN"]][2]
    assert flags["model_as"] == "served/model" and flags["stream_usage"] is True


def test_whether_a_conversation_is_there_is_asked_of_the_store_not_of_argv():
    """The job travels in HR_DRIVER_JOB, never in argv (_driver_cmd), so _argv_session_present —
    which answers `session_id in cmd` — says "not there" for EVERY driver-backed turn. It was the
    entry here, and the first live column showed what that costs: the CLI had resumed correctly
    (one row in its session table, one conversation's worth of messages) while the product put
    "the earlier conversation could not be restored" at the top of every reply after the first."""
    assert server._SESSION_PRESENT["zcode"] is server._zcode_session_present
    assert server._SESSION_PRESENT["zcode"] is not server._argv_session_present


def test_a_resumed_turn_carries_the_id_nowhere_a_command_line_can_see(ws):
    db = ws / server._ZCODE_SESSION_DB
    db.parent.mkdir(parents=True)
    import sqlite3
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE session (id TEXT, time_deleted INTEGER)")
    con.execute("INSERT INTO session VALUES ('sess_known', NULL)")
    con.commit()
    con.close()
    out = _built(ws, resume_session_id="sess_known")
    assert out["job"]["resume_session_id"] == "sess_known"
    assert "sess_known" not in " ".join(out["cmd"])
    assert server._zcode_session_present(str(ws), [], "sess_known") is True
    assert server._zcode_session_present(str(ws), [], "sess_other") is False


# ── a Z Code conversation owns its model (the first column's switch scenario) ─────────────────
def _session_row(ws, sid: str, model_id: str | None) -> None:
    import sqlite3
    db = ws / server._ZCODE_SESSION_DB
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE IF NOT EXISTS session (id TEXT, time_deleted INTEGER)")
    con.execute("CREATE TABLE IF NOT EXISTS session_entry (session_id TEXT, type TEXT, data TEXT)")
    con.execute("INSERT INTO session VALUES (?, NULL)", (sid,))
    if model_id is not None:
        con.execute("INSERT INTO session_entry VALUES (?, ?, ?)",
                    (sid, "runtime/model_selection",
                     json.dumps({"modelSelection": {"providerId": "harnessrouter", "modelId": model_id}})))
    con.commit()
    con.close()


def _route_flags(out: dict) -> dict:
    return server._HERMES_RELAY["routes"][out["env"]["HR_ZCODE_RELAY_TOKEN"]][2]


def test_a_turn_on_the_model_the_conversation_owns_resumes(ws):
    _session_row(ws, "sess_a", "openai/gpt-5.4")
    out = _built(ws, model="openai/gpt-5.4", resume_session_id="sess_a")
    assert out["job"]["resume_session_id"] == "sess_a"
    assert out["provider_config"]["config"]["defaultModelSelection"]["modelId"] == "openai/gpt-5.4"
    assert _route_flags(out)["model_as"] == "openai/gpt-5.4"
    assert server._zcode_session_present(str(ws), [], "sess_a") is True


def test_a_switch_keeps_the_conversation_and_the_relay_asks_for_the_new_model(ws):
    """MEASURED on 0.18.3: a Z Code conversation is bound to the model it started on. Resumed with
    only the new model in the provider config the CLI answers "Select a model before sending a
    message" and asks nothing; resumed with the old one listed it runs the old one. So the config
    keeps naming the conversation's own model, --resume carries the whole thread, and the turn's
    relay route sends every request as the model the person switched to (`model_as`): never a
    fresh conversation, never the old model on the wire."""
    _session_row(ws, "sess_b", "openai/gpt-5.4")
    out = _built(ws, model="anthropic/claude-sonnet-5.5", resume_session_id="sess_b")
    assert out["job"]["resume_session_id"] == "sess_b"
    assert out["job"]["model"] == "anthropic/claude-sonnet-5.5"
    sel = out["provider_config"]["config"]["defaultModelSelection"]
    assert sel["modelId"] == "openai/gpt-5.4"
    assert _rule(out["provider_config"])["personalModelIds"] == ["openai/gpt-5.4"]
    assert _route_flags(out)["model_as"] == "anthropic/claude-sonnet-5.5"
    assert server._zcode_session_present(str(ws), [], "sess_b") is True
    # and nothing tells the gateway the conversation was lost
    assert server._resume_lost("zcode", out["cmd"], "sess_b", str(ws)) is None


def test_a_conversation_with_no_model_record_is_still_resumed(ws):
    """Not every store has that row (an older schema, a session that never completed a turn), and a
    conversation is not dropped over a question it cannot answer: the config names the turn's
    model, as for a conversation that never switched."""
    _session_row(ws, "sess_c", None)
    assert server._zcode_session_present(str(ws), [], "sess_c") is True
    out = _built(ws, model="anthropic/claude-sonnet-5.5", resume_session_id="sess_c")
    assert out["job"]["resume_session_id"] == "sess_c"
    assert server._zcode_turn_model(str(ws)) == "anthropic/claude-sonnet-5.5"


def test_a_new_conversation_starts_on_the_turns_model(ws):
    out = _built(ws, model="anthropic/claude-sonnet-5.5", resume_session_id="sess_gone")
    assert out["job"]["resume_session_id"] == ""
    assert server._zcode_turn_model(str(ws)) == "anthropic/claude-sonnet-5.5"
    assert _route_flags(out)["model_as"] == "anthropic/claude-sonnet-5.5"
