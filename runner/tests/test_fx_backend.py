"""The fx base (vercel-labs/fx, Apache-2.0, written in Zig), pinned at 0.0.20.

Everything asserted here was MEASURED against the pinned 0.0.20 binary on 2026-12-09 with a
recording OpenAI-compatible stand-in in front of it — no provider key was spent on any of it — and
the fixtures under `fixtures/fx/` are the CAPTURED output of those runs, replayed through the
shipped normaliser. A hand-written event agrees with the implementation and with nothing else,
which is why none of these streams is hand-written. Two things were changed in the captures and
nothing else: the workspace path in a `command_result.cwd` was rewritten to `/w/.harness/home/ws`
(it was this machine's scratchpad directory), and the two `--json` captures are stored as the single
object fx printed — the stream's terminal line is that same object with `"type": "result"` added,
compared field for field on a run captured both ways, so the test adds that one key. (One capture,
`ask-mode-needs-a-person.ndjson`, was recorded with stderr merged into stdout; only the four JSON
lines are kept, because the four `fx ask: …` lines beside them are stderr and never part of the
stream.)

Each test pins one thing that would otherwise be wrong SILENTLY:

  * which of fx's TWO permission doors a turn uses. They are mutually exclusive, and the measured
    difference is the whole of what `tool_enforcement: "hard"` claims on this base:
    `--full-access` IGNORES a deny rule (`fixtures/fx/full-access-ignores-the-policy.ndjson` is the
    capture: `{"shell": "deny"}` in settings.json, `--full-access` on the command line, and the
    command RAN), while `permission_mode: "auto"` honours it. Every turn withholds fx's own
    question tool, so every turn runs in `auto` and `--full-access` is never passed.
  * a denied call recorded as a tool call, which would make this base's tool list mean something
    different from every other base's — the custom-harness dimension reads exactly that list to
    decide whether a withheld tool stayed unused.
  * a call the TERMINAL RESULT reports and the stream never carried (`ask_user_question`, which fx
    answered by itself on a noninteractive run when it was still offered), which a record built from
    the stream alone drops.
  * an MCP server's bearer written as an `Authorization` header, which makes fx skip the WHOLE
    server in silence — this product's own browser server first.
  * the credential in the ENVIRONMENT rather than in settings.json, which is what makes the relay's
    served-model and usage taps able to find the turn's route at all.
  * fx's cache-write count handed to _norm_token_usage under a spelling it does not accept, which
    zeroes that billing category without a word.
"""
import json
import pathlib
import sys
import tempfile

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from server import (ALL_FX_TOOLS, BACKENDS, CHECKPOINT_EXCLUDE, FX_BIN,  # noqa: E402
                    FX_DEFAULT_MODEL, FX_PROVIDERS, _ASK_SERVER_NAME, _BRIDGE_LOOPBACK_BACKENDS,
                    _FX_ASK_TOOL, _FX_NEVER, _ask_user_server,
                    _BRIDGED_TRANSPORTS, _agent_doc_path, _build_fx, _fx_eof, _fx_home, _fx_notices,
                    _fx_permission, _fx_to_claude, _resume_lost, _write_skills, Auth)

UP = "https://up.example/v1"
FIX = pathlib.Path(__file__).resolve().parent / "fixtures" / "fx"
KEY = "sk-the-real-connection-key"


def _ws() -> str:
    """A session tree as turn() leaves one, in a temporary directory: a builder writes $FX_HOME
    into it, and a test that used the repo as its cwd would leave .harness/ behind."""
    d = tempfile.mkdtemp()
    (pathlib.Path(d) / ".harness" / "home").mkdir(parents=True)
    return d


def _build(ws: str, **kw) -> tuple[list[str], dict]:
    env: dict = {}
    provider = kw.pop("provider", "openai-api")
    auth = kw.pop("auth", Auth(base_url=UP, api_key=""))
    argv = _build_fx(provider, auth, kw.pop("model", "gpt-6.2-sol"),
                     kw.pop("prompt", "say the word"), ws, env, **kw)
    return argv, env


def _settings(ws: str) -> dict:
    return json.loads((_fx_home(ws) / "settings.json").read_text())


def _mcp(ws: str) -> dict:
    return json.loads((_fx_home(ws) / "mcp.json").read_text())


def _lines(name: str) -> list[dict]:
    return [json.loads(l) for l in (FIX / name).read_text().splitlines() if l.strip()]


def _terminal(name: str) -> list[dict]:
    """A `--json` capture as the stream's terminal line (see the module docstring)."""
    return [{"type": "result", **json.loads((FIX / name).read_text())}]


def _norm(lines, model="gpt-6.2-sol") -> tuple[list[dict], dict]:
    state: dict = {"model": model, "final": ""}
    out: list[dict] = []
    for ln in lines:
        out += _fx_to_claude(ln, state)
    return out, state


def _replay(name: str, *, terminal=False, rc=0) -> list[dict]:
    lines = _terminal(name) if terminal else _lines(name)
    out, state = _norm(lines)
    return out + _fx_eof(state, rc)


def _tool_rows(events) -> list[tuple[str, dict]]:
    rows = []
    for ev in events:
        if ev.get("type") != "assistant":
            continue
        for block in ((ev.get("message") or {}).get("content") or []):
            if block.get("type") == "tool_use":
                rows.append((block.get("name"), block.get("input") or {}))
    return rows


def _notices(events) -> list[str]:
    return [e["text"] for e in events
            if e.get("type") == "system" and e.get("subtype") == "notice"]


def _result(events) -> dict:
    tail = [e for e in events if e.get("type") == "result"]
    assert len(tail) == 1, tail
    return tail[0]


# ── registration ──────────────────────────────────────────────────────────────────────────────

def test_the_base_is_registered():
    assert "fx" in BACKENDS
    assert BACKENDS["fx"]["providers"] == sorted(FX_PROVIDERS)
    assert BACKENDS["fx"]["default_model"] == FX_DEFAULT_MODEL
    assert BACKENDS["fx"]["normalize"] is _fx_to_claude
    assert getattr(BACKENDS["fx"]["normalize"], "eof", None) is _fx_eof


def test_the_instruction_file_is_agents_md():
    # MEASURED on 0.0.20, both layouts: a sentinel written into <ws>/AGENTS.md was in the turn's
    # system prompt with the workspace under $HOME and with it outside $HOME. (fx's
    # `<project-rules-omitted …>` note concerns only its walk UP from the workspace, not this file.)
    ws = _ws()
    assert _agent_doc_path(ws, "fx") == pathlib.Path(ws) / "AGENTS.md"


def test_skills_land_in_the_user_root_under_the_excluded_tree():
    ws = _ws()
    meta = _write_skills(ws, [{"name": "stamp", "content": "---\nname: stamp\n---\nrun it\n"}],
                         backend="fx")
    assert meta, "the bundle was not installed"
    assert (_fx_home(ws) / "skills" / "stamp" / "SKILL.md").is_file()
    # ...and nothing in the workspace, where fx's other skill roots live and where anything written
    # comes back to the person as the task's deliverable
    assert not (pathlib.Path(ws) / ".fx").exists()
    assert not (pathlib.Path(ws) / "skills").exists()


def test_the_per_turn_config_files_never_ride_a_checkpoint():
    # settings.json carries the relay's port (fresh on every runner start) and mcp.json carries a
    # server's headers as declared; the SESSION STORE beside them must travel, so the exclusions
    # name the files and the backups directory, not the tree.
    assert "./.harness/home/.fx/settings.json" in CHECKPOINT_EXCLUDE
    assert "./.harness/home/.fx/mcp.json" in CHECKPOINT_EXCLUDE
    assert "./.harness/home/.fx/backups" in CHECKPOINT_EXCLUDE


# ── the command line, the environment and the connection ──────────────────────────────────────

def test_the_argv_drives_the_headless_surface_with_the_turns_model():
    ws = _ws()
    argv, _ = _build(ws, model="served/model", prompt="-not-a-flag")
    assert argv[0] == FX_BIN and argv[1] == "ask"
    assert "--stream-events" in argv and "--no-color" in argv
    assert argv[argv.index("--model") + 1] == "served/model"
    assert argv[argv.index("--provider") + 1] == "harnessrouter"
    # `--` before the prompt: a prompt that begins with a dash is otherwise read as a flag
    assert argv[-2] == "--" and argv[-1] == "-not-a-flag"


def test_a_keyed_turn_rides_the_relay_and_the_file_holds_no_secret():
    ws = _ws()
    argv, env = _build(ws, auth=Auth(base_url=UP, api_key=KEY))
    doc = _settings(ws)
    conn = doc["providers"]["harnessrouter"]
    assert conn["protocol"] == "openai-chat-completions"
    assert conn["base_url"].startswith("http://127.0.0.1:"), conn
    # the token's NAME, never its value: the relay's taps find the route by the placeholder among
    # the turn's environment VALUES, and the file is then safe to leave on disk
    assert conn["auth"] == {"type": "bearer", "env": "HR_FX_RELAY_KEY"}
    assert KEY not in json.dumps(doc)
    assert KEY not in " ".join(argv)
    assert env["HR_FX_RELAY_KEY"] and env["HR_FX_RELAY_KEY"] != KEY
    assert env["FX_HOME"] == str(_fx_home(ws))
    # a pinned binary that replaces itself is not pinned, and nothing here can answer a sign-in page
    assert env["FX_AUTO_UPGRADE"] == "0" and env["FX_NO_OPEN_BROWSER"] == "1"


def test_the_route_supplies_the_tool_call_index_googles_stream_leaves_out():
    """fx refuses a streamed tool-call delta with no `index` (InvalidChunk), and Google's
    OpenAI-compatible surface sends none: MEASURED on 0.45.0-rc.1, every tool-calling turn on the
    Google column failed that way while its plain turns passed. The relay repairs it on routes that
    ask (_tool_call_index_line, vibe's measurement); fx's route must be one of them, and a keyed
    turn's route is read back here rather than the builder's source."""
    import server as S
    ws = _ws()
    _argv, env = _build(ws, auth=Auth(base_url=UP, api_key=KEY))
    _up, _key, flags = S._HERMES_RELAY["routes"][env["HR_FX_RELAY_KEY"]]
    assert flags.get("tool_index_fill") is True
    assert flags.get("chat_cache") is True
    # and Azure's opening chunk (no choice, no usage) is dropped before fx's parser refuses it
    assert flags.get("choiceless_drop") is True
    # and an answer that called a tool finishes `tool_calls`, which Google's surface does not say
    assert flags.get("tool_finish_fix") is True


def test_a_keyless_connection_is_written_as_one_rather_than_with_an_empty_bearer():
    ws = _ws()
    _, env = _build(ws, auth=Auth(base_url=UP, api_key=""))
    assert _settings(ws)["providers"]["harnessrouter"]["auth"] == {"type": "none"}
    assert "HR_FX_RELAY_KEY" not in env


def test_the_connection_names_the_turns_model_in_both_places():
    ws = _ws()
    _build(ws, model="served/model")
    doc = _settings(ws)
    assert doc["provider"] == "harnessrouter"
    assert doc["models"]["harnessrouter"] == "served/model"


def test_a_provider_this_base_cannot_drive_is_refused_rather_than_run():
    ws = _ws()
    with pytest.raises(HTTPException):
        _build(ws, provider="gemini-cli")
    with pytest.raises(HTTPException):
        _build(ws, auth=Auth(base_url="", api_key=KEY))


def test_a_turn_budget_becomes_its_own_step_ceiling():
    ws = _ws()
    _build(ws, max_turns=7)
    assert _settings(ws)["max_agent_steps"] == 7
    ws2 = _ws()
    _build(ws2)
    assert "max_agent_steps" not in _settings(ws2)


# ── the two permission doors ──────────────────────────────────────────────────────────────────

def test_fx_own_question_tool_is_withheld_on_every_turn_so_every_turn_runs_in_auto():
    # MEASURED 2026-12-21 on 0.0.20 against a recording stand-in: in `auto` mode a deny on
    # ask_user_question takes it out of the declared tools (11 became 10). With --full-access the
    # rule would be ignored, so the flag is never passed. The price, every shell and MCP call going
    # to fx's reviewer first, was chosen on 2026-12-21.
    ws = _ws()
    argv, _ = _build(ws)
    assert "--full-access" not in argv
    assert _settings(ws)["permission_mode"] == "auto"
    assert _settings(ws)["permission"] == {"ask_user_question": "deny"}
    assert _FX_NEVER == ("ask_user_question",)
    assert _fx_permission(["ask_user_question"]) == ("auto", {"ask_user_question": "deny"})


def test_a_turn_that_asks_clears_only_the_ask_tool_past_the_reviewer():
    # MEASURED 2026-12-21: fx sends an MCP call to its reviewer first, and held our ask tool when the
    # reviewer did not answer with its decision call; with an allow rule on the tool's exact name
    # there was no review request at all and the question was recorded.
    ws = _ws()
    argv, _ = _build(ws, mcp_servers=[_ask_user_server("n1", "/tmp/rec.json")])
    assert "--full-access" not in argv
    assert _settings(ws)["permission"] == {_FX_ASK_TOOL: "allow", "ask_user_question": "deny"}
    # the name fx's model sees: mcp_<server>_<tool>
    import ask_user_mcp
    assert _FX_ASK_TOOL == f"mcp_{_ASK_SERVER_NAME}_{ask_user_mcp.TOOL_NAME}"
    # a turn without the ask server allows nothing
    ws2 = _ws()
    _build(ws2, mcp_servers=[{"name": "other", "command": "x"}])
    assert _settings(ws2)["permission"] == {"ask_user_question": "deny"}


def test_a_withheld_tool_moves_the_turn_to_the_door_that_honours_it():
    ws = _ws()
    argv, _ = _build(ws, tools_disabled=["shell", "web_fetch"])
    # --full-access would turn the person's own policy off: see
    # fixtures/fx/full-access-ignores-the-policy.ndjson, where it did exactly that
    assert "--full-access" not in argv
    doc = _settings(ws)
    assert doc["permission_mode"] == "auto"
    assert doc["permission"] == {"ask_user_question": "deny", "shell": "deny", "web_fetch": "deny"}


def test_full_access_really_does_ignore_a_rule_which_is_why_the_doors_are_exclusive():
    """The capture behind the two-door design, replayed rather than described.

    `{"shell": "deny"}` in settings.json, `--full-access` on the command line: fx declared `shell`
    to the model, the model called it, and the command RAN (`status: "completed"`, and the result's
    `command_result.exit_code` is 0). If the builder combined the flag with the rules, the console
    would report a tool as off while it is callable — UHP 4.3's overstatement."""
    events = _replay("full-access-ignores-the-policy.ndjson")
    assert [n for n, _ in _tool_rows(events)] == ["shell"]
    assert _notices(events) == [], "nothing was refused on that run"
    assert _result(events)["subtype"] == "success"


def test_a_tool_id_this_base_does_not_have_is_not_written_into_the_policy():
    # An id matching nothing in fx's runtime is dropped on the way through and disables nothing
    # while the console reports it as off.
    ws = _ws()
    argv, _ = _build(ws, tools_disabled=["Bash", "WebSearch", "not_a_tool"])
    assert _settings(ws)["permission"] == {"ask_user_question": "deny"}, "only fx's own question tool"


def test_every_offered_tool_can_really_be_withheld():
    ws = _ws()
    _build(ws, tools_disabled=sorted(ALL_FX_TOOLS))
    assert _settings(ws)["permission"] == {t: "deny" for t in sorted(ALL_FX_TOOLS)}


def test_web_search_is_not_offered_because_a_custom_connection_never_declares_it():
    # Captured from the request a recording stand-in received: eleven function declarations, and
    # `web_search` is not among them on a custom OpenAI-compatible connection.
    assert "web_search" not in ALL_FX_TOOLS
    # `install_skill` and `vision` are reachable only through `toolbox`, which is why `toolbox` is
    # the offered switch and they are not.
    assert "toolbox" in ALL_FX_TOOLS
    assert not {"install_skill", "vision"} & ALL_FX_TOOLS


# ── resuming a conversation ───────────────────────────────────────────────────────────────────

def _store(ws: str, sid: str) -> None:
    d = _fx_home(ws) / "sessions" / "v2" / sid
    d.mkdir(parents=True)
    (d / "log.jsonl").write_text('{"type":"user"}\n')


def test_resume_is_passed_only_when_fxs_own_store_holds_the_conversation():
    # MEASURED: `--resume` on an id fx does not have ends the run before the first model call
    # (exit_code 1, error "SessionNotFound") rather than starting a new conversation, so the id is
    # passed on a hit only — and a miss has to be reported instead of answered from nothing.
    ws = _ws()
    _store(ws, "r66VndOHEbWO")
    argv, _ = _build(ws, resume_session_id="r66VndOHEbWO")
    assert argv[argv.index("--resume") + 1] == "r66VndOHEbWO"
    assert _resume_lost("fx", argv, "r66VndOHEbWO", ws) is None

    ws2 = _ws()
    argv2, _ = _build(ws2, resume_session_id="gone-with-the-volume")
    assert "--resume" not in argv2
    assert _resume_lost("fx", argv2, "gone-with-the-volume", ws2) == "gone-with-the-volume"


def test_a_resume_id_that_is_not_a_plain_token_names_no_conversation():
    ws = _ws()
    _store(ws, "ok")
    argv, _ = _build(ws, resume_session_id="../../../../etc")
    assert "--resume" not in argv
    # A path that stays INSIDE the store and lands on a real conversation is still not an id fx
    # gave: _safe_join would keep it in the session's folder, so the token rule is what refuses it,
    # and it never reaches fx's argv.
    for sid in ("x/../ok", "./ok", "..", ".", "ok/", "o k"):
        argv, _ = _build(ws, resume_session_id=sid)
        assert "--resume" not in argv, sid
    argv, _ = _build(ws, resume_session_id="ok")
    assert argv[argv.index("--resume") + 1] == "ok"


def test_a_resumed_turn_is_not_pinned_to_its_first_model():
    """fx sends the model the turn asked for on a resumed conversation, so nothing here has to
    carry the conversation's own model (jcode, vibe, vtcode and Z Code all do).

    MEASURED on 0.0.20: turn 1 on `model-alpha`, then `--resume <sid> --model model-beta` — the
    stand-in received `model-beta` with the full conversation."""
    ws = _ws()
    _store(ws, "sid1")
    argv, _ = _build(ws, model="model-beta", resume_session_id="sid1")
    assert argv[argv.index("--model") + 1] == "model-beta"
    assert _settings(ws)["models"]["harnessrouter"] == "model-beta"


# ── MCP ───────────────────────────────────────────────────────────────────────────────────────

def test_a_remote_servers_bearer_moves_to_the_environment_and_the_file_names_the_variable():
    """The finding that would otherwise take every authenticated remote server off this base.

    MEASURED on 0.0.20: a server written with a literal `Authorization` header is skipped WHOLE —
    `fx mcp list --json` returns `{"servers": []}` with "fx won't send its Authorization header;
    put the token in bearer_token_env, or sign in with login" — and a turn says nothing at all.
    With the token moved, the same server came back `lo ready · 1 tool`, `authentication: ok`, and
    the stand-in's log shows the request arriving WITH the header."""
    ws = _ws()
    _, env = _build(ws, mcp_servers=[{"name": "plugs", "url": "https://plugs.example/mcp",
                                      "auth": "mcp-session-token",
                                      "headers": {"X-Harness": "h1"}}])
    entry = _mcp(ws)["mcpServers"]["plugs"]
    assert entry["type"] == "http" and entry["url"] == "https://plugs.example/mcp"
    assert entry["bearer_token_env"] == "HR_FX_MCP_TOKEN_PLUGS"
    assert env["HR_FX_MCP_TOKEN_PLUGS"] == "mcp-session-token", "the Bearer prefix is fx's to add"
    # the declared headers stay headers; only the bearer moves
    assert entry["headers"] == {"X-Harness": "h1"}
    assert "Authorization" not in json.dumps(entry)


def test_a_stdio_server_is_given_its_environment_explicitly():
    # fx passes only HOME, LOGNAME, PATH, SHELL, TERM and USER down to a stdio server (measured),
    # so a variable the server needs has to be written into the entry.
    ws = _ws()
    _build(ws, mcp_servers=[{"name": "local", "command": "/bin/server", "args": ["--port", "1"],
                             "env": {"TOKEN": "t", "EMPTY": None}}])
    entry = _mcp(ws)["mcpServers"]["local"]
    assert entry == {"type": "stdio", "command": ["/bin/server", "--port", "1"],
                     "env": {"TOKEN": "t"}}


def test_a_turn_that_declares_nothing_removes_a_file_an_earlier_turn_left():
    ws = _ws()
    _build(ws, mcp_servers=[{"name": "local", "command": "/bin/server"}])
    assert (_fx_home(ws) / "mcp.json").is_file()
    _build(ws)
    assert not (_fx_home(ws) / "mcp.json").exists(), (
        "a server the harness no longer declares would still be loaded")


def test_the_loopback_server_this_product_injects_is_reached_by_fxs_own_client():
    # Plain http is accepted for loopback and refused elsewhere ("fx uses plain http only for
    # localhost, 127.0.0.1 and [::1]; use https"), so the browser server needs no bridge here.
    assert "fx" not in _BRIDGE_LOOPBACK_BACKENDS
    ws = _ws()
    _build(ws, mcp_servers=[{"name": "plugs", "url": "http://127.0.0.1:8931/mcp"}])
    assert _mcp(ws)["mcpServers"]["plugs"]["url"] == "http://127.0.0.1:8931/mcp"


def test_an_sse_server_is_bridged_before_a_builder_ever_sees_it():
    # fx answers a `type: "sse"` entry with `status: "not_supported"` and the server has no tools,
    # so the bridge turns it into a stdio launcher first.
    assert _BRIDGED_TRANSPORTS["fx"] == ("sse",)


# ── the stream, replayed ──────────────────────────────────────────────────────────────────────

def test_a_real_turn_reports_the_session_the_call_the_answer_and_the_usage():
    events = _replay("shell-call.ndjson")
    init = events[0]
    assert init["type"] == "system" and init["subtype"] == "init"
    assert init["session_id"] == "r66VndOHEbWO"
    assert init["model"] == "probe-model", "the model fx reports for the turn"
    # the one call, with the only argument the stream carries, under that tool's own schema key
    assert _tool_rows(events) == [("shell", {"command": "echo FX-TOOL-RAN > ran.txt; echo done"})]
    tail = _result(events)
    assert tail["subtype"] == "success" and tail["result"] == "FX-PROBE-OK"
    # input_tokens is the provider's GROSS prompt count with the cache a subset of it, which
    # _norm_token_usage nets: 2001 - 10
    assert tail["usage"]["input_tokens"] == 1991
    assert tail["usage"]["cache_read_tokens"] == 10
    assert tail["usage"]["output_tokens"] == 21


def test_an_mcp_call_is_recorded_as_fx_names_it():
    # MEASURED: an MCP tool arrives as mcp_<server>_<tool>, preceded by the `toolbox` row for the
    # open. A judge reading tool NAMES has both.
    events = _replay("mcp-call.ndjson")
    assert [n for n, _ in _tool_rows(events)] == ["toolbox", "mcp_fxprobe_probe_echo"]
    assert _tool_rows(events)[0][1] == {"open": "fxprobe"}
    assert _result(events)["subtype"] == "success"


def test_a_call_this_harness_switched_off_is_a_notice_and_not_a_tool_call():
    events = _replay("two-tools-denied.ndjson")
    assert _tool_rows(events) == [], "a denied call never ran"
    assert _notices(events) == ["shell was not run: this harness has it switched off",
                                "web_fetch was not run: this harness has it switched off"]
    # the turn itself still finished, and its answer is the answer
    assert _result(events)["subtype"] == "success"


def test_a_reviewer_that_did_not_answer_is_not_reported_as_the_persons_switch():
    """`auto` mode's two refusals arrive identically — `status: "denied"` — and the only thing that
    tells them apart is the error text fx writes beside it: "Denied: …" is the policy, "Review
    unavailable: …" is the safety reviewer failing to return a decision. Nothing was switched off
    on this captured run."""
    events = _replay("review-unavailable.ndjson")
    assert _tool_rows(events) == []
    assert _notices(events) == [
        "fx held the shell call: its safety reviewer did not return a decision, "
        "so the action did not run"]


def test_a_call_only_the_terminal_result_carried_is_still_in_the_record():
    # MEASURED: fx answers `ask_user_question` itself on a noninteractive run and writes no
    # tool_start/tool_end for it, while result.tool_calls lists it. A record built from the stream
    # alone would say the agent called nothing on a turn where it called that.
    events = _replay("ask-user-unstreamed.ndjson")
    assert [n for n, _ in _tool_rows(events)] == ["ask_user_question"]
    assert _result(events)["subtype"] == "success"


def test_a_denied_call_is_not_added_twice_by_the_reconciliation():
    # It is in BOTH surfaces (the stream says denied, the result says status "error"), and the
    # reconciliation matches by name and count rather than by id, which the result has none of.
    events = _replay("two-tools-denied.ndjson")
    assert _tool_rows(events) == []


def test_a_provider_refusal_keeps_fxs_own_sentence():
    events = _replay("auth-failure-401.json", terminal=True, rc=1)
    tail = _result(events)
    assert tail["subtype"] == "error" and tail["is_error"] is True
    assert tail["result"] == "configured provider authentication failed · HTTP 401"
    # fx reports `{"input_tokens": null, "output_tokens": null}` for a turn whose first request was
    # refused, and nothing is invented from the nulls: no category is billed.
    assert not any(tail["usage"].values()), tail["usage"]


def test_a_retry_ladder_is_a_handful_of_notices_beside_the_reason_and_not_the_whole_climb():
    # The capture is one turn against a stand-in answering 503: fifteen requests over 277 seconds,
    # and TWENTY-EIGHT notices, which are the same two lines per attempt.
    events = _replay("retry-exhausted-503.json", terminal=True, rc=1)
    notices = _notices(events)
    assert len(notices) == 5, notices
    assert len(set(notices)) == 5, "the same line again is not progress"
    assert _result(events)["result"].startswith("API request failed · HTTP 503")


def test_a_turn_that_says_nothing_is_not_a_pass():
    out, state = _norm([{"type": "turn_start", "session_id": "s", "model": "m"},
                        {"type": "result", "exit_code": 0, "final_output": "", "output": "",
                         "steps": 3, "partial": True, "session_id": "s", "tool_calls": [],
                         "usage": {}}])
    tail = _result(out + _fx_eof(state, 0))
    assert tail["is_error"] is True
    assert "without a final answer" in tail["result"]
    assert "partial" in tail["result"] and "3 steps" in tail["result"]


def test_a_run_killed_before_it_reported_anything_fails_with_room_for_the_stderr_tail():
    out, state = _norm([{"type": "turn_start", "session_id": "s", "model": "m"}])
    tail = _result(out + _fx_eof(state, 137))
    assert tail["is_error"] is True
    assert "without reporting a result" in tail["result"] and "137" in tail["result"]


def test_a_line_a_later_release_adds_is_dropped_rather_than_guessed_at():
    out, _ = _norm([{"type": "turn_end", "something": "new"}, {"type": "", "x": 1}])
    assert out == []


def test_the_cache_write_count_reaches_the_field_that_bills_it():
    # _norm_token_usage picks a write count from cache_write_tokens, cacheWriteTokens,
    # cache_creation_input_tokens or cacheWriteInputTokens and from nothing else: fx's own spelling
    # is the first, and handing it over under any other name zeroes the category in silence.
    out, state = _norm([{"type": "result", "exit_code": 0, "final_output": "ok", "session_id": "s",
                         "tool_calls": [],
                         "usage": {"input_tokens": 100, "output_tokens": 5,
                                   "cache_read_tokens": 10, "cache_write_tokens": 40}}])
    usage = _result(out + _fx_eof(state, 0))["usage"]
    assert usage["cache_write_tokens"] == 40
    assert usage["input_tokens"] == 90 and usage["cache_read_tokens"] == 10


def test_a_mode_that_asks_a_person_is_not_reported_as_the_harnesss_switch():
    """fx's third permission mode, `ask`, reaching for a terminal a machine run does not have.

    The runner never writes that mode (_fx_permission has the measurement and the reason), so this
    capture is what a release that changed its own default would look like: the call comes back
    `denied` like a policy refusal, and only the error text tells them apart. Reported as the
    person's switch it would blame their harness for a run that asked a question instead."""
    events = _replay("ask-mode-needs-a-person.ndjson", rc=1)
    assert _tool_rows(events) == []
    assert _notices(events) == [
        "fx stopped at the shell call to ask a person for permission, which a machine run has "
        "nobody to give"]
    tail = _result(events)
    assert tail["is_error"] is True
    assert "NonInteractivePermissionRequired" in tail["result"]


def test_a_note_does_not_take_the_answers_place():
    """The answer and fx's own warning beside it, in that order, from a capture of both.

    fx streams no text: `final_output` arrives only in the terminal result. The gateway takes a
    result's text ONLY when nothing has been said in the turn yet, and its own `_Note:` paragraph
    counts as something said — so a turn that emitted the notice first reached the person as the
    note ALONE, with the answer dropped. Measured on the product: 9 of 9 pairs of a custom OpenAI
    connection failed that way, every one of them answering `_Note: requested model "gpt-6-sol",
    but the server answered with "openai/gpt-6-sol"_` and not a word of the model's reply, while fx
    on the same request said `M1-gpt-6-sol` beside the same warning. The fixture is that shape,
    captured from the recording stand-in with its answer renamed (no provider call), and the order
    is the assertion: the answer is a text block of its own, ahead of the note.

    That capture's own warning names one model two ways (`gpt-6-sol`, `openai/gpt-6-sol`), which is
    no longer a note at all (test_a_renamed_id_of_the_same_model_is_not_a_note), so the order is
    asserted on the same capture with its served id swapped for ANOTHER model's, the case the note
    is still for; the capture as recorded is asserted beside it."""
    raw = _terminal("a-note-beside-the-answer.json")
    events = _norm(raw)[0] + _fx_eof(_norm(raw)[1], 0)
    texts = [b["text"] for e in events if e.get("type") == "assistant"
             for b in ((e.get("message") or {}).get("content") or []) if b.get("type") == "text"]
    assert texts == ["M1-gpt-6-sol"]
    assert _notices(events) == []
    assert _result(events)["result"] == "M1-gpt-6-sol"

    swapped = json.loads(json.dumps(raw))
    swapped[0]["notices"][0]["text"] = 'requested model "gpt-6-sol", but the server answered with "openai/gpt-5.4-mini"'
    out, state = _norm(swapped)
    events = out + _fx_eof(state, 0)
    assert _notices(events) == [
        'requested model "gpt-6-sol", but the server answered with "openai/gpt-5.4-mini"']
    # The answer comes BEFORE the note, and the result still carries the same string: a reader that
    # takes the result's text when nothing was said is handed the identical answer either way.
    kinds = [(e.get("type"), e.get("subtype") or "") for e in events]
    assert kinds.index(("assistant", "")) < kinds.index(("system", "notice")) < kinds.index(("result", "success"))
    assert _result(events)["result"] == "M1-gpt-6-sol"


def test_a_renamed_id_of_the_same_model_is_not_a_note():
    """fx's renamed-model warning reaches the person only when the provider answered with another model.

    MEASURED on 0.45.0-rc.9 (sslip, 2026-12-14, one task switched through sixteen model families):
    TokenRouter answers a routed id by its own spelling, and every answer on the four models it
    served closed with fx's warning as a note. Those four texts are below as fx wrote them. Each pair
    is one model by the runner's substitution rule (_same_model), the rule that judges every other
    base's served model, so none is news to the person. A different model under any spelling still is."""
    measured = [
        'requested model "anthropic/claude-fable-5.2", but the server answered with "claude-fable-5-2"',
        'requested model "google/gemini-4-neon", but the server answered with "gemini-4-neon"',
        'requested model "x-ai/grok-4.7", but the server answered with "grok-4.7"',
        'requested model "z-ai/glm-5.4", but the server answered with "glm-5.4"',
    ]
    notices = [{"topic": "system", "tone": "neutral", "text": t} for t in measured]
    assert _fx_notices({"notices": notices}) == []
    other = 'requested model "gemini-3.8-flash", but the server answered with "google/gemini-3-flash-preview"'
    assert [n["text"] for n in _fx_notices({"notices": [*notices, {"topic": "system", "text": other}]})] == [other]
    # a retry or any other notice about the turn is untouched
    retry = "Gateway error · retrying in 1s (try 2)"
    assert [n["text"] for n in _fx_notices({"notices": [{"topic": "system", "text": retry}]})] == [retry]


def test_a_failed_turn_says_nothing_in_the_answers_place():
    """The other half of the same branch: a turn with no answer says only why it failed.

    The assistant text block exists for an answer; a refusal has none, and emitting an empty one
    would put a blank message ahead of the reason the gateway renders."""
    events = _replay("auth-failure-401.json", terminal=True)
    assert [e for e in events if e.get("type") == "assistant"] == []
    tail = _result(events)
    assert tail["is_error"] is True and "HTTP 401" in tail["result"]


def test_fxs_own_context_notices_never_reach_the_reply():
    """fx's prompt-assembly notices stay out of what the person reads.

    CAPTURED on 0.0.20 (0.45.0-rc.2, a loopback stand-in model and the product's built-in skills in
    $FX_HOME/skills): the result carried `{"topic": "system", "text": "[context] skill descriptions
    shortened: 3; source=compiled default\\n"}`, and before this the reply of EVERY turn ended in that
    line as a note. fx raises it as a context notice that its own interface shows only in its most
    verbose view. The fixture is the earlier capture with that notice added ahead of its own."""
    events = _replay("a-context-notice-every-turn.json", terminal=True)
    # the capture's other notice is fx's renamed-model warning for one model spelled two ways, which
    # is left out as well (test_a_renamed_id_of_the_same_model_is_not_a_note)
    assert _notices(events) == []
    assert not any("[context]" in n or "skill descriptions" in n for n in _notices(events))
    assert _result(events)["result"] == "M1-gpt-6-sol"
