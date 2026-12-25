"""The gemini backend (Path A: Gemini API Key only). The normalizer's event field names are
verified against the shipped 0.58.0 binary's own source (see _gemini_to_claude's docstring);
_build_gemini's CLI flags (--approval-mode, --skip-trust, --resume latest) are live-turn
verified end to end (2026-09-06) but not against every code path — see its docstring."""
import json
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import handed  # noqa: E402
from server import (Auth, _agent_doc_path, _build_gemini, _gemini_settings, _gemini_to_claude,  # noqa: E402
                    _gemini_usage, _norm_token_usage, BACKENDS, GEMINI_HELPER_ALIASES, GEMINI_MODELS, _HERMES_RELAY)


def _handed(d) -> list[str]:
    """What each builder call in session folder d handed its CLI as the prompt (handed.py)."""
    return handed.by_folder(d)


def _argv(**kw):
    d = tempfile.mkdtemp()
    env: dict = {}
    cmd = handed.build(_build_gemini, "google", Auth(api_key="AIza-t"), "gemini-3.6-flash", "do it", d, env, **kw)
    return cmd, d, env


def test_argv_is_headless_stream_json():
    cmd, d, _ = _argv()
    assert cmd[:3] == ["gemini", "-o", "stream-json"]
    assert ["-m", "gemini-3.6-flash"] == cmd[3:5]
    assert "-p" not in cmd and "do it" not in cmd and _handed(d) == ["do it"]   # read on stdin, headless


def test_approval_and_trust_flags_present():
    """Both are load-bearing the same way qwen's --yolo is: without an approval mode headless
    runs cannot answer the tool-confirmation prompt, and without --skip-trust a never-before-seen
    workspace (every turn here is one) hits the folder-trust gate. Live-verified 2026-09-06."""
    cmd, _, _ = _argv()
    assert "--approval-mode" in cmd and "yolo" in cmd
    assert "--skip-trust" in cmd


def test_resume_uses_latest_not_the_tracked_id():
    """gemini-cli's --resume only accepts "latest" or a numeric index, never an arbitrary id, so
    the turn's own resume_session_id cannot be passed through literally."""
    cmd, _, _ = _argv(resume_session_id="8e039a38-f91f")
    assert cmd[-2:] == ["--resume", "latest"]
    assert "8e039a38-f91f" not in cmd


def test_no_resume_flag_on_a_fresh_turn():
    cmd, _, _ = _argv()
    assert "--resume" not in cmd


def test_googles_own_api_rides_the_native_relay_and_the_key_stays_in_the_runner():
    """gemini on Google's own API got the real key in GEMINI_API_KEY, the agent's to read with `env` (#615).
    It rides the same native relay route as a TokenRouter connection: rooted at the endpoint the CLI used
    by default, the key in x-goog-api-key, the model under its own name."""
    _, d, env = _argv()
    assert env["GEMINI_API_KEY"].startswith("hr-relay-") and "AIza-t" not in repr(env)
    assert env["GOOGLE_GEMINI_BASE_URL"].startswith("http://127.0.0.1:")
    base, key, flags = _HERMES_RELAY["routes"][env["GEMINI_API_KEY"]]
    assert (base, key) == ("https://generativelanguage.googleapis.com", "AIza-t") and flags["google_native"] is True
    st = pathlib.Path(d, ".harness", "home", ".gemini", "settings.json").read_text()
    assert "AIza-t" not in st


def test_home_is_redirected_into_the_workspace():
    _, d, env = _argv()
    assert env["HOME"] == f"{d}/.harness/home"


def test_settings_pin_the_auth_type_explicitly():
    """gemini-cli has no non-interactive CLI flag for auth type (unlike qwen's --auth-type), so
    settings.json is the only documented way to pin it instead of relying on GEMINI_API_KEY
    auto-detection."""
    _, d, _ = _argv()
    cfg = json.loads(pathlib.Path(d, ".harness", "home", ".gemini", "settings.json").read_text())
    assert cfg["security"]["auth"]["selectedType"] == "gemini-api-key"


def test_unknown_provider_rejected():
    d = tempfile.mkdtemp()
    env: dict = {}
    try:
        _build_gemini("vertex", Auth(api_key="k"), "gemini-3.6-flash", "hi", d, env)
        assert False, "expected HTTPException"
    except Exception as e:  # noqa: BLE001 — HTTPException import path differs by context
        assert "unknown gemini provider" in str(getattr(e, "detail", e))


def test_missing_api_key_rejected():
    d = tempfile.mkdtemp()
    env: dict = {}
    try:
        _build_gemini("google", Auth(), "gemini-3.6-flash", "hi", d, env)
        assert False, "expected HTTPException"
    except Exception as e:  # noqa: BLE001
        assert "api_key" in str(getattr(e, "detail", e))


def test_mcp_settings_use_the_gemini_schema():
    d = tempfile.mkdtemp()
    env: dict = {}
    _build_gemini("google", Auth(api_key="k"), "gemini-3.6-flash", "hi", d, env,
                  mcp_servers=[{"name": "docs", "url": "https://mcp.example/sse",
                                "headers": {"Authorization": "Bearer t"}},
                               {"name": "fs", "command": "npx", "args": ["-y", "server-fs"]}])
    cfg = json.loads(pathlib.Path(d, ".harness", "home", ".gemini", "settings.json").read_text())
    assert cfg["mcpServers"]["docs"] == {"httpUrl": "https://mcp.example/sse",
                                         "headers": {"Authorization": "Bearer t"}}
    assert cfg["mcpServers"]["fs"] == {"command": "npx", "args": ["-y", "server-fs"]}


def test_normalizer_is_gemini_specific_not_the_claude_passthrough():
    """Unlike qwen, gemini's native stream-json is NOT claude's schema (different event type
    names — see _gemini_to_claude's docstring), so it needs its own normalizer registered."""
    assert BACKENDS["gemini"]["normalize"] is _gemini_to_claude


def test_normalizer_maps_init_message_and_result():
    """Field names here are the shipped 0.58.0 binary's real ones (grepped from its own
    StreamJsonFormatter.emitEvent call sites), not guesses — see the module docstring."""
    state = {"model": "gemini-3.6-flash"}
    init = _gemini_to_claude({"type": "init", "session_id": "abc"}, state)
    assert init == [{"type": "system", "subtype": "init", "session_id": "abc",
                     "model": "gemini-3.6-flash"}]
    msg = _gemini_to_claude({"type": "message", "role": "assistant", "content": "hi"}, state)
    assert msg == [{"type": "assistant", "message": {"content": [{"type": "text", "text": "hi"}]}}]
    # A real success `result` event carries NO text field at all (no `response` key) — the
    # final answer only ever arrives via accumulated `message` deltas, which is why state["final"]
    # (built from the "hi" message above) is what should come back here, not something read
    # off the result event itself.
    result = _gemini_to_claude({"type": "result", "status": "success", "stats": {}}, state)
    assert result == [{"type": "result", "subtype": "success", "is_error": False,
                       "result": "hi", "usage": _norm_token_usage({})}]


def test_normalizer_uses_the_real_tool_use_field_names():
    """Regression test for the bug an actual failed turn caught (slides kit, 2026-09-06): the
    first version of this function guessed id/name/input, which don't exist on the wire — every
    tool call rendered as a content-free generic "Tool" row. Real fields: tool_id/tool_name/
    parameters."""
    ev = _gemini_to_claude({"type": "tool_use", "tool_id": "call_1", "tool_name": "read_file",
                            "parameters": {"path": "deck.json"}}, {})
    assert ev == [{"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "call_1", "name": "read_file",
         "input": {"path": "deck.json"}}]}}]


def test_normalizer_uses_the_real_tool_result_field_names():
    ok = _gemini_to_claude({"type": "tool_result", "tool_id": "call_1", "status": "success",
                            "output": "file contents"}, {})
    assert ok == [{"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "call_1", "is_error": False,
         "content": "file contents"}]}}]
    err = _gemini_to_claude({"type": "tool_result", "tool_id": "call_2", "status": "error",
                             "error": {"type": "ToolError", "message": "file not found"}}, {})
    assert err == [{"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "call_2", "is_error": True,
         "content": "file not found"}]}}]


def test_normalizer_surfaces_the_real_error_message_on_a_failed_result():
    """Regression test for the other half of the same bug: a failed turn's `result` event has
    NO `response` field — the failure reason lives at error.message — but the old code fell back
    to state["final"], which is whatever assistant text happened to stream before the failure
    (in the real failed turn this caught, that was the FIRST sentence of a 5-minute task,
    rendered as if it were the error)."""
    state = {"final": "I will activate the slide-design skill to retrieve the schema."}
    result = _gemini_to_claude({"type": "result", "status": "error", "stats": {},
                                "error": {"type": "FatalToolExecutionError",
                                          "message": "tool call exceeded the turn budget"}}, state)
    assert result == [{"type": "result", "subtype": "error", "is_error": True,
                       "result": "tool call exceeded the turn budget",
                       "usage": _norm_token_usage({})}]


def test_normalizer_drops_non_fatal_error_events():
    """`error` is documented as non-fatal, and every fatal path in the source emits its own
    terminal `result` event separately — promoting `error` into a synthetic result (what v1 of
    this function did) risks ending a turn early on a warning the CLI itself would have
    continued past."""
    assert _gemini_to_claude({"type": "error", "severity": "warning", "message": "retrying"}, {}) == []


def test_a_result_that_says_error_only_in_its_status_fails_with_the_error_events_words():
    """As 0.58.0 ends a turn whose answer kept breaking off: the reason is in the event before, the result has none."""
    state = {"model": "gemini-3-flash-preview"}
    _gemini_to_claude({"type": "message", "role": "assistant", "content": "Half an ans", "delta": True}, state)
    assert _gemini_to_claude({"type": "error", "severity": "error",
                              "message": "Model stream ended without a finish reason."}, state) == []
    end = {"type": "result", "status": "error", "stats": {"input_tokens": 20, "output_tokens": 8, "cached": 0}}
    ev = _gemini_to_claude(end, state)[0]
    assert (ev["subtype"], ev["is_error"], ev["result"]) == ("error", True, "Model stream ended without a finish reason.")
    assert (ev["usage"]["input_tokens"], ev["usage"]["output_tokens"]) == (20, 8), "what the calls used still counts"
    unsaid = _gemini_to_claude(end, {"final": "Half an ans"})[0]
    assert unsaid["is_error"] and "Half" not in unsaid["result"], "never the answer as its own reason"


def test_an_error_event_the_cli_got_over_changes_nothing():
    state = {}
    _gemini_to_claude({"type": "error", "severity": "warning", "message": "retrying"}, state)
    _gemini_to_claude({"type": "message", "role": "assistant", "content": "done"}, state)
    ev = _gemini_to_claude({"type": "result", "status": "success", "stats": {}}, state)[0]
    assert (ev["subtype"], ev["is_error"], ev["result"]) == ("success", False, "done")


def test_instruction_file_is_gemini_md():
    assert _agent_doc_path("/ws", "gemini").name == "GEMINI.md"


def test_the_result_carries_the_served_model_and_the_fresh_input_beside_the_cached():
    """Measured on the pinned 0.58.0 (2026-09-06): `-m gemini-3.6-flash` answered with stats keyed
    "gemini-3.5-flash", because the CLI rewrites every "-flash" id on the API-key auth path. The
    gateway can only record that substitution if the result says which model ran. The stats'
    input_tokens include the cached prefix; the usage contract wants the fresh input and the cached
    part apart."""
    stats = {"total_tokens": 10835, "input_tokens": 10532, "output_tokens": 2, "cached": 8118,
             "input": 2414, "duration_ms": 2919, "tool_calls": 0,
             "models": {"gemini-3.5-flash": {"total_tokens": 10835, "input_tokens": 10532,
                                             "output_tokens": 2, "cached": 8118, "input": 2414}}}
    out = _gemini_to_claude({"type": "result", "status": "success", "stats": stats}, {"final": "PONG"})
    assert out == [{"type": "result", "subtype": "success", "is_error": False, "result": "PONG",
                    # 10835 total - 10532 prompt: the 2 answer tokens and 301 thinking tokens (#690)
                    "usage": {"input_tokens": 2414, "output_tokens": 303, "cache_read_tokens": 8118},
                    "model": "gemini-3.5-flash"}]
    assert _gemini_usage({}) == _norm_token_usage({})          # the same shape as every other normalizer
    assert _gemini_usage({"input_tokens": 100, "output_tokens": 5})["input_tokens"] == 100


def test_the_stats_price_the_thinking_once_whatever_the_cli_counts_as_output():
    """#690: gemini-cli's stats count only candidatesTokenCount as output_tokens; the thinking is in
    total_tokens alone, so the output is total - input, read gross, before the cached part comes off."""
    pong = {"total_tokens": 10835, "input_tokens": 10532, "output_tokens": 2, "cached": 8118}
    assert _gemini_usage(pong) == {"input_tokens": 2414, "output_tokens": 303, "cache_read_tokens": 8118}
    # a later gemini-cli that counts the thinking in output_tokens too is not counted twice
    assert _gemini_usage({**pong, "output_tokens": 303})["output_tokens"] == 303
    # a turn with thinking off: total = input + output, the output is unchanged
    off = {"total_tokens": 10541, "input_tokens": 10532, "output_tokens": 9, "cached": 8118}
    assert _gemini_usage(off) == {"input_tokens": 2414, "output_tokens": 9, "cache_read_tokens": 8118}
    # no total to read: the stats' own output stands
    assert _gemini_usage({"input_tokens": 100, "output_tokens": 5})["output_tokens"] == 5


def test_every_listed_id_and_the_turns_model_are_pinned_to_themselves():
    """gemini-cli rewrites ids on the API-key auth path (every "-flash" id to gemini-3.5-flash, measured
    2026-09-06 on 0.58.0); with dynamicModelConfiguration on and an entry with NO contexts per id, each
    is served as itself (all eleven measured). The contexts must be emptied explicitly: the settings
    deep-merge a user entry into the default one."""
    d = tempfile.mkdtemp()
    env: dict = {}
    _build_gemini("google", Auth(api_key="k"), "gemini-3.8-flash", "hi", d, env)
    cfg = json.loads(pathlib.Path(d, ".harness", "home", ".gemini", "settings.json").read_text())
    assert cfg["experimental"] == {"dynamicModelConfiguration": True}
    res = cfg["modelConfigs"]["modelIdResolutions"]
    for m in GEMINI_MODELS:
        assert res[m] == {"default": m, "contexts": []}
    d2 = tempfile.mkdtemp()
    _build_gemini("google", Auth(api_key="k"), "gemini-9-flash", "hi", d2, {})
    res2 = json.loads(pathlib.Path(d2, ".harness", "home", ".gemini", "settings.json").read_text())["modelConfigs"]["modelIdResolutions"]
    assert res2["gemini-9-flash"] == {"default": "gemini-9-flash", "contexts": []}     # the turn's own model too


def test_a_served_model_other_than_the_one_asked_for_fails_the_turn():
    """Richard's rule: the models are honest, no fallback. A substitution is a failed turn with the
    reason on the record, never a completed one."""
    stats = {"input_tokens": 10, "output_tokens": 2, "cached": 0, "models": {"gemini-3.5-flash": {}}}
    out = _gemini_to_claude({"type": "result", "status": "success", "stats": stats}, {"model": "gemini-3.8-flash", "final": "PONG"})
    assert out[0]["is_error"] is True and out[0]["subtype"] == "error"
    assert out[0]["result"] == "the CLI ran gemini-3.5-flash instead of gemini-3.8-flash"
    assert out[0]["model"] == "gemini-3.5-flash"
    ok = _gemini_to_claude({"type": "result", "status": "success", "stats": {**stats, "models": {"gemini-3.8-flash": {}}}}, {"model": "gemini-3.8-flash", "final": "PONG"})
    assert ok[0]["is_error"] is False and ok[0]["result"] == "PONG"


def test_the_default_model_is_the_newest_flash():
    assert BACKENDS["gemini"]["default_model"] == "gemini-3.8-flash"
def test_every_chain_is_one_policy_the_turns_own_model():
    """No fallback: gemini-cli's handler switches to the chain's next policy on a quota or transient
    error, silently in headless mode (a turn on gemini-3.8-flash finished on gemini-3-flash-preview,
    2026-09-07). Every chain it can resolve is one policy, the turn's model."""
    d = tempfile.mkdtemp()
    _build_gemini("google", Auth(api_key="k"), "gemini-3.8-flash", "hi", d, {})
    chains = json.loads(pathlib.Path(d, ".harness", "home", ".gemini", "settings.json").read_text())["modelConfigs"]["modelChains"]
    assert set(chains) == {"preview", "default", "lite", "auto-preview", "auto-default"}
    for name, chain in chains.items():
        assert len(chain) == 1 and chain[0]["model"] == "gemini-3.8-flash" and chain[0]["isLastResort"] is True, name
        assert chain[0]["stateTransitions"]["transient"] == "sticky_retry"


def test_a_failed_result_never_reads_as_the_answer_and_a_substitution_names_the_clis_error_too():
    st = {"input_tokens": 10, "output_tokens": 2, "cached": 0, "models": {"gemini-3.8-flash": {}}}
    out = _gemini_to_claude({"type": "result", "status": "error", "stats": st, "error": {"type": "FatalTurnError"}}, {"model": "gemini-3.8-flash", "final": "I built the deck."})
    assert out[0]["is_error"] is True and out[0]["result"] == "the CLI ended the turn with an error (FatalTurnError)"
    both = _gemini_to_claude({"type": "result", "status": "error", "stats": {**st, "models": {"gemini-3.8-flash": {}, "gemini-3-flash-preview": {}}},
                              "error": {"type": "unknown", "message": "[API Error: quota]"}}, {"model": "gemini-3.8-flash", "final": "I built the deck."})
    assert both[0]["result"] == "the CLI ran gemini-3-flash-preview instead of gemini-3.8-flash (the CLI ended with unknown: [API Error: quota])"


def test_a_tokenrouter_connection_points_the_cli_at_the_relay_which_names_the_model_and_carries_the_key():
    """TokenRouter serves Google's native API under its own name for the model (models/google/<id>:,
    the key in x-goog-api-key; measured 2026-09-07). The CLI asks for the canonical id, which its
    tables and the served-model check key by; the relay names it for the provider on the path."""
    d = tempfile.mkdtemp(); env: dict = {}
    _build_gemini("google", Auth(api_key="tr-real", base_url="https://api.tokenrouter.com/v1"), "gemini-3.8-flash", "hi", d, env, native_model="google/gemini-3.8-flash")
    assert env["GOOGLE_GEMINI_BASE_URL"].startswith("http://127.0.0.1:") and env["GOOGLE_GEMINI_BASE_URL"].endswith("/v1")
    assert env["GEMINI_API_KEY"] != "tr-real"
    base, key, flags = _HERMES_RELAY["routes"][env["GEMINI_API_KEY"]]
    assert base == "https://api.tokenrouter.com" and key == "tr-real"
    flags.pop("backend", None)            # the base, for the log line, where a turn is being built
    flags.pop("session", None)            # its conversation, likewise
    assert flags == {"google_native": True, "model": "gemini-3.8-flash", "native_model": "google/gemini-3.8-flash"}
    cfg = json.loads(pathlib.Path(d, ".harness", "home", ".gemini", "settings.json").read_text())
    assert cfg["modelConfigs"]["modelIdResolutions"]["gemini-3.8-flash"] == {"default": "gemini-3.8-flash", "contexts": []}
    d2 = tempfile.mkdtemp(); env2: dict = {}
    _build_gemini("google", Auth(api_key="AIza-t", base_url="https://generativelanguage.googleapis.com/v1beta/openai"), "gemini-3.8-flash", "hi", d2, env2)
    # Google direct: the same native relay, rooted at Google's own endpoint, the model under its own name (#615)
    assert env2["GOOGLE_GEMINI_BASE_URL"].startswith("http://127.0.0.1:") and env2["GEMINI_API_KEY"] != "AIza-t"
    base2, key2, flags2 = _HERMES_RELAY["routes"][env2["GEMINI_API_KEY"]]
    assert (base2, key2) == ("https://generativelanguage.googleapis.com", "AIza-t")
    flags2.pop("backend", None)            # the base, for the log line, where a turn is being built
    flags2.pop("session", None)            # its conversation, likewise
    assert flags2 == {"google_native": True, "model": "gemini-3.8-flash", "native_model": "", "google_own": True}


def test_a_hosted_connection_points_the_cli_at_the_relay_rooted_at_the_provider_door():
    """The hosted HarnessRouter service serves Google's native API under its /v1/provider door with
    the CANONICAL id on the path (<base>/v1beta/models/gemini-3.8-flash:...): the relay keeps the
    door as the root (only a trailing /v1 version segment is dropped, TokenRouter's case) and, the
    gateway having resolved the same id, rewrites nothing on the path."""
    d = tempfile.mkdtemp(); env: dict = {}
    _build_gemini("google", Auth(api_key="sk-hr-real", base_url="https://api.harnessrouter.ai/v1/provider"), "gemini-3.8-flash", "hi", d, env, native_model="gemini-3.8-flash")
    assert env["GOOGLE_GEMINI_BASE_URL"].startswith("http://127.0.0.1:")
    assert env["GEMINI_API_KEY"] != "sk-hr-real"
    base, key, flags = _HERMES_RELAY["routes"][env["GEMINI_API_KEY"]]
    assert base == "https://api.harnessrouter.ai/v1/provider" and key == "sk-hr-real"
    flags.pop("backend", None)            # the base, for the log line, where a turn is being built
    flags.pop("session", None)            # its conversation, likewise
    assert flags == {"google_native": True, "model": "gemini-3.8-flash", "native_model": "gemini-3.8-flash"}


def test_the_helper_model_tiers_are_the_turns_own_model():
    """The CLI's routing, plan, compression and loop checks use its flash or pro classifier tier; a
    turn's stats then name that helper model too, which read as a substitution (2026-09-07)."""
    _, d, _ = _argv()
    cls = json.loads(pathlib.Path(d, ".harness", "home", ".gemini", "settings.json").read_text())["modelConfigs"]["classifierIdResolutions"]
    assert cls == {"flash": {"default": "gemini-3.6-flash", "contexts": []}, "pro": {"default": "gemini-3.6-flash", "contexts": []}}
    # a helper model that still shows beside the answer model is a substitution, and fails the turn
    stats = {"input_tokens": 10, "output_tokens": 2, "cached": 0, "models": {"gemini-3.8-flash": {}, "gemini-3-flash-preview": {}}}
    out = _gemini_to_claude({"type": "result", "status": "success", "stats": stats}, {"model": "gemini-3.8-flash", "final": "done"})
    assert out[0]["is_error"] is True and out[0]["result"] == "the CLI ran gemini-3-flash-preview instead of gemini-3.8-flash"


def test_every_helper_alias_of_the_cli_runs_on_the_turns_model(tmp_path):
    """The CLI's helper aliases name their model in the alias table (gemini-3-flash-base is
    gemini-3-flash-preview, edit-corrector is flash-lite) and bypass the id resolutions; a turn on
    gemini-3.8-flash made three helper calls on gemini-3-flash-preview (2026-09-07). Every one is
    rewritten to the turn's model with its parent kept."""
    _gemini_settings(tmp_path, [], "gemini-3.8-flash")
    cfg = json.loads((tmp_path / ".gemini" / "settings.json").read_text())
    custom = cfg["modelConfigs"]["customAliases"]
    assert set(custom) == set(GEMINI_HELPER_ALIASES)
    for name, parent in GEMINI_HELPER_ALIASES.items():
        assert custom[name]["modelConfig"] == {"model": "gemini-3.8-flash"}
        assert custom[name].get("extends") == (parent or None)
    for must in ("gemini-3-flash-base", "edit-corrector", "chat-compression-3-flash", "agent-history-provider-summarizer",
                 "summarizer-shell", "loop-detection-double-check", "classifier"):
        assert must in custom
    assert len(custom) == 18


# ── disabled tools: tools.exclude in the settings file ────────────────────────────────────────
# Measured on 0.40.0 with every catalog tool off: nine of twelve still in the request (the other
# three are not offered on 0.58.0 at all). Gemini CLI leaves a tool named in tools.exclude, or its
# legacy alias, out of the function declarations, subagents' included; --approval-mode=yolo only
# decides how an active tool's call is approved.

def _settings(d):
    return json.loads(pathlib.Path(d, ".harness", "home", ".gemini", "settings.json").read_text())


def test_disabled_tools_are_excluded_in_settings():
    _, d, _ = _argv(tools_disabled=["run_shell_command", "search_file_content (search)", "replace", "replace"])
    assert _settings(d)["tools"] == {"exclude": ["replace", "run_shell_command", "search_file_content"]}


def test_nothing_off_excludes_nothing():
    _, d, _ = _argv()
    assert "tools" not in _settings(d)


def test_exclusion_rides_the_settings_file_and_yolo_stays():
    cmd, d, _ = _argv(tools_disabled=["run_shell_command"])
    assert "run_shell_command" not in " ".join(cmd)
    assert "yolo" in cmd
    cfg = _settings(d)
    assert cfg["security"]["auth"]["selectedType"] == "gemini-api-key" and "modelConfigs" in cfg



def test_the_workspace_is_never_marked_trusted_so_its_own_settings_stay_unread():
    """--skip-trust trusts the folder for the run (MCP servers start, measured 2026-12-20 on 0.58.0) only after the
    settings are loaded, so a workspace's own .gemini/settings.json and .gemini/.env stay unread: a cloned or uploaded
    repo's servers, hooks, tool-discovery command and environment never run. A trustedFolders.json entry would trust it
    at load time too, and a planted tools.discoveryCommand then ran (measured the same day, 0.58.0)."""
    cmd, d, env = _argv(mcp_servers=[{"name": "harnessrouter", "command": "python3", "args": ["ask_user_mcp.py"]}])
    assert "--skip-trust" in cmd
    assert not (pathlib.Path(env["HOME"]) / ".gemini" / "trustedFolders.json").exists()
    assert "GEMINI_CLI_TRUST_WORKSPACE" not in env and "GEMINI_CLI_SYSTEM_SETTINGS_PATH" not in env
    settings = json.loads((pathlib.Path(env["HOME"]) / ".gemini" / "settings.json").read_text())
    assert "folderTrust" not in json.dumps(settings)
