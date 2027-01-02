"""What a turn of every base is built with when it takes a question, when it does not, and when it is autonomous
(#476, UEP #944, contract §4 and §5).

Asking: every base that takes MCP servers gets the question server as one more stdio server, with the turn's nonce,
and the configuration its CLI reads (or its driver's job) carries it; some drivers have the tool built in; the
bases in _CANNOT_ASK take none. The base's own question tool is withheld. Off: nothing of the kind. Autonomous: no
question server whatever else the request says, the own question tool withheld all the same, and one line in the
instructions the base already reads. Each turn is started for real through _start_turn; nothing runs."""
import json
import shlex
import pathlib
import re
import sys
import tempfile

import pytest
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402

BUILTIN = {"realtime", "vimax", "deeptutor", "tradingagents", "browser-use"}
SERVED = sorted(set(server.BACKENDS) - set(server._CANNOT_ASK) - BUILTIN)
AUTONOMOUS = server._AUTONOMOUS_LINE


def _jw_template() -> str:
    d = tempfile.mkdtemp()
    p = pathlib.Path(d) / "config.yaml"
    p.write_text(yaml.safe_dump({
        "progressive_tool_enabled": True,
        "modes": {"code": {"tools": ["web_fetch_webpage", "user_todos", "skill_toolkit"]}},
        "models": {"defaults": [{"model_client_config": {"api_base": "${API_BASE}", "api_key": "${API_KEY}",
                                                         "model_name": "${MODEL_NAME}",
                                                         "client_provider": "${MODEL_PROVIDER}"}}]}}))
    return str(p)


@pytest.fixture
def start(tmp_path, tmp_path_factory, monkeypatch):
    """Start a turn of a base; nothing runs. → (the turn's record, every text the base would read: the files the
    runner wrote into the session, its command line and its environment, where a driver's job travels), and the
    withheld tools as the builders were given them (_disabled_tools_note sees the final list for every base)."""
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    monkeypatch.setenv("HR_JIUWENSWARM_CONFIG_TEMPLATE", _jw_template())
    bundle = tmp_path_factory.mktemp("tradingagents") / "driver.cjs"
    bundle.touch()
    monkeypatch.setattr(server.tradingagents_backend, "BUNDLE", str(bundle))
    seen: dict = {}

    def fake_bg(turn_id, cmd, *a, **k):
        seen["launch"] = json.dumps([cmd, a[0] if a else {}], default=str)
    monkeypatch.setattr(server, "_run_turn_bg", fake_bg)
    monkeypatch.setattr(server, "_run_hermes_bg", lambda *a, **k: seen.__setitem__("launch", json.dumps(a, default=str)))
    monkeypatch.setattr(server, "_run_codex_appserver_bg", lambda *a, **k: None)
    real_pipe = server._prompt_pipe

    def pipe(cwd, text):        # a job handed over on a pipe is in no file and on no command line
        seen["piped"] = text
        return real_pipe(cwd, text)
    monkeypatch.setattr(server, "_prompt_pipe", pipe)
    # A turn's start ends what the turn before left running. With a machine per task that is every process of this user, and here
    # that would be the machine the tests run on.
    monkeypatch.setattr(server, "_sweep_uid", lambda ws: None)
    real_note = server._disabled_tools_note

    def note(backend, tools_disabled):
        seen["tools_disabled"] = list(tools_disabled or [])
        return real_note(backend, tools_disabled)
    monkeypatch.setattr(server, "_disabled_tools_note", note)

    def go(backend: str, **kw):
        seen.clear()
        ws = tmp_path / f"ws-{backend}-{len(list(tmp_path.iterdir()))}"
        spec = server.BACKENDS[backend]
        monkeypatch.setattr(server, "_SANDBOX_PER_SESSION", backend == "dassi")      # it starts only where a task has a user or a box of its own
        if backend == "browser-use":
            monkeypatch.setattr(server.browser_use_backend, "PYTHON", sys.executable)
            kw["mcp_servers"] = [{"name": "plugs", "url": "https://plugs.example/mcp"}]
        req = server.TurnReq(backend=backend, provider=(spec.get("providers") or ["openai"])[0], model="m",
                             prompt="hi", cwd=str(ws), auth=server.Auth(api_key="k", base_url="https://api.example/v1"),
                             **kw)
        out = server._start_turn(req, f"sess-{ws.name}")
        rec = server._turns.pop(out["turn_id"])
        texts = [seen.get("launch") or "", seen.get("piped") or ""]
        for p in ws.rglob("*"):
            if p.is_file() and not p.is_symlink():
                try:
                    texts.append(p.read_text(errors="ignore"))
                except OSError:
                    pass
        return rec, "\n".join(texts), list(seen.get("tools_disabled") or [])
    return go


@pytest.mark.parametrize("backend", SERVED)
def test_a_turn_that_asks_hands_the_base_the_question_server_with_its_nonce(start, backend):
    rec, text, _ = start(backend, input_requests=True)
    assert rec["asks"] is True
    nonce = rec["ask_nonce"]
    assert len(nonce) == 32 and nonce in text, f"{backend}: the question server never reached its configuration"
    assert "ask_user_mcp.py" in text
    assert f"/.harness/ask/{nonce}.json" in text
    assert AUTONOMOUS not in text


def test_a_turn_starts_with_no_earlier_record(start, tmp_path):
    old = tmp_path / "ws-claude-1" / ".harness" / "ask" / "old.json"
    old.parent.mkdir(parents=True)
    old.write_text("{}")
    start("claude", input_requests=True)
    assert not old.exists() and (tmp_path / "ws-claude-1" / ".harness").is_dir()


@pytest.mark.parametrize("backend", SERVED)
def test_a_turn_that_does_not_ask_gets_no_question_server(start, backend):
    rec, text, _ = start(backend)
    assert rec["asks"] is False and rec["ask_nonce"] == "" and "ask_user_mcp.py" not in text


@pytest.mark.parametrize("backend", sorted(set(server.BACKENDS) - BUILTIN))
def test_an_autonomous_turn_asks_nothing_and_is_told_to_choose(start, backend):
    rec, text, _ = start(backend, input_requests=True, autonomous=True)
    assert rec["asks"] is False and rec["ask_nonce"] == ""
    assert "ask_user_mcp.py" not in text
    assert AUTONOMOUS in text or json.dumps(AUTONOMOUS)[1:-1] in text, f"{backend}: the instructions lack the line"


@pytest.mark.parametrize("backend", sorted(BUILTIN))
def test_an_autonomous_turn_of_a_built_in_driver_is_told_so_in_its_job(start, backend):
    """Built-in drivers add the line themselves, so the runner says
    `autonomous` in the job and does not add it to the agent doc as well."""
    rec, text, _ = start(backend, input_requests=True, autonomous=True)
    assert rec["asks"] is False
    assert re.search(r'autonomous\\*": true', text) and re.search(r'input_requests\\*": false', text)
    assert AUTONOMOUS not in text and json.dumps(AUTONOMOUS)[1:-1] not in text, "said once, by the driver"


def test_browser_use_without_questions_keeps_its_builtin_tool_off(start):
    rec, text, _ = start("browser-use")
    assert rec["asks"] is False and rec["ask_nonce"] == "" and "ask_user_mcp.py" not in text
    assert re.search(r'input_requests\\*": false', text)


def test_the_bases_with_the_tool_built_in_are_told_so_and_given_no_server(start):
    assert BUILTIN == server._ASK_BUILTIN
    for backend in sorted(BUILTIN):
        rec, text, _ = start(backend, input_requests=True)
        assert rec["asks"] is True and rec["ask_nonce"] == "" and "ask_user_mcp.py" not in text
        assert re.search(r'input_requests\\*": true', text), backend      # in the job, JSON inside JSON


@pytest.mark.parametrize("backend", sorted(server._CANNOT_ASK))
def test_a_base_that_cannot_ask_takes_no_question(start, backend):
    rec, text, _ = start(backend, input_requests=True)
    assert rec["asks"] is False and rec["ask_nonce"] == "" and "ask_user_mcp.py" not in text
    assert server._CANNOT_ASK[backend]


@pytest.mark.parametrize("backend", sorted(server._OWN_QUESTION_TOOLS))
def test_the_bases_own_question_tool_is_withheld_when_asking_and_when_autonomous(start, backend):
    own = set(server._OWN_QUESTION_TOOLS[backend])
    _, _, off = start(backend, input_requests=True, tools_disabled=["web_fetch"])
    assert own <= set(off) and "web_fetch" in off
    _, _, off = start(backend, autonomous=True)
    assert own <= set(off)
    _, _, off = start(backend)
    assert not own & set(off), "a turn that neither asks nor is autonomous keeps the base as it was"


def test_the_withheld_tool_reaches_the_cli_as_its_own_switch(start):
    """Read back from what the CLI reads, for the bases whose switch is a file of the runner's."""
    _, text, _ = start("claude", input_requests=True)
    assert '"AskUserQuestion"' in text
    rec, text, _ = start("opencode", autonomous=True)
    assert '"question": "deny"' in text
    for kw in ({"input_requests": True}, {"autonomous": True}):
        _, text, _ = start("opensquilla", **kw)
        assert 'deny = ["cron", "request_user_input"]' in text, "opensquilla's global deny list takes it out of the list"
        assert "Disabled tools" not in text, "and the agent is never told it exists"
    _, text, _ = start("opensquilla")
    assert 'deny = ["cron"]' in text and "request_user_input" not in text
    for kw in ({"input_requests": True}, {"autonomous": True}):
        _, text, _ = start("hermes", **kw)
        assert re.search(r"disabled_toolsets:\n(\s*- \S+\n)*\s*- clarify\n", text), "hermes switches toolsets"
    _, text, _ = start("hermes")
    assert not re.search(r"- clarify\n", text), "a turn that neither asks nor is autonomous keeps hermes' own"


def test_every_own_question_tool_is_a_name_its_base_knows():
    assert set(server._OWN_QUESTION_TOOLS["claude"]) <= set(server.CLAUDE_TOOLS)
    assert set(server._OWN_QUESTION_TOOLS["kimi"]) <= set(server._KIMI_TOOLS)
    assert set(server._OWN_QUESTION_TOOLS["grok"]) <= set(server._GROK_TOOL_POLICY_IDS)
    assert set(server._OWN_QUESTION_TOOLS["opensquilla"]) <= set(server.OPENSQUILLA_TOOLS)
    assert set(server._OWN_QUESTION_TOOLS["cheetahclaws"]) <= set(server.CHEETAHCLAWS_TOOLS)
    # hermes 0.19.0's toolsets.py: "clarify": {"tools": ["clarify"]}
    assert server._hermes_toolsets_off(list(server._OWN_QUESTION_TOOLS["hermes"])) == ["clarify"]
    assert "opensquilla" in server._TOOLS_OFF_BY_REQUEST
    assert set(server._OWN_QUESTION_TOOLS) <= set(server.BACKENDS)


def test_the_asking_bases_are_every_base_but_those_that_cannot():
    assert server._ASKING_BASES == set(server.BACKENDS) - set(server._CANNOT_ASK)
    assert set(server._CANNOT_ASK) == {"qoder", "systemone", "jiuwenswarm", "qwen", "dassi"}
    assert "jiuwenswarm" not in server._OWN_QUESTION_TOOLS, "its own is withheld on every turn without MCP"


def test_the_server_entry_carries_the_nonce_and_record_on_its_command_line():
    srv = server._ask_user_server("abc", "/ws/.harness/ask/abc.json")
    assert srv["name"] == "harnessrouter" and srv["command"] == sys.executable
    assert srv["args"][1:] == ["--turn", "abc", "--record", "/ws/.harness/ask/abc.json"]
    assert "env" not in srv, "fx passes a stdio server six names of the environment, so nothing rides there"
    assert server._ask_record_path("/ws", "abc") == "/ws/.harness/ask/abc.json"


@pytest.mark.parametrize("backend", SERVED)
def test_a_turn_that_asks_tells_the_agent_to_ask_through_the_tool(start, backend):
    """A model that never reads the tool's description, or a base that lists MCP tools only behind a search (codex),
    asked in plain text and ended the turn as done (0.46.0-rc.14): the instructions name the tool."""
    _rec, texts, _ = start(backend, input_requests=True)
    assert server._asking_line(backend) in texts and AUTONOMOUS not in texts


@pytest.mark.parametrize("backend", SERVED)
def test_a_turn_that_does_not_ask_is_not_told_to(start, backend):
    _rec, texts, _ = start(backend)
    assert "ends your turn until they answer" not in texts


def test_codex_never_sees_its_own_question_tool_asking_or_autonomous(start):
    """codex 0.154 registers request_user_input unless `[tools.experimental_request_user_input] enabled = false`, and
    its Default mode then refused the call: the model told the person it could not use "the question tool in this
    mode" (0.46.0-rc.18, asking on and off). Now it is out of the tools codex builds, and the agent is never told of it."""
    assert "ask with the ask_user tool" in server._asking_line("codex")
    assert "request_user_input" not in server._asking_line("codex") and "`" not in server._asking_line("claude")
    for kw in ({"input_requests": True}, {"autonomous": True}):
        _, text, off = start("codex", **kw)
        assert "request_user_input" in off
        assert "[tools.experimental_request_user_input]\nenabled = false\n" in text, kw
        assert "Disabled tools" not in text, f"{kw}: the question tool is named to the agent"
    _, text, _ = start("codex")
    assert "experimental_request_user_input" not in text, "a turn that neither asks nor is autonomous keeps codex as it was"


@pytest.mark.parametrize("backend", sorted(server._OWN_QUESTION_TOOLS))
def test_a_withheld_question_tool_is_never_named_to_the_agent(backend):
    """Withheld by its base's own switch, not asked off: a line naming it tells the agent the tool exists."""
    own = list(server._OWN_QUESTION_TOOLS[backend])
    assert server._disabled_tools_note(backend, own) == ""
    if backend in server._TOOLS_OFF_BY_REQUEST:
        note = server._disabled_tools_note(backend, own + ["web_fetch"])
        assert "web_fetch" in note and not any(n in note for n in own)



def test_gemini_is_served_the_tool_under_a_name_it_does_not_remove(start):
    """Headless Gemini CLI 0.58.0 removes its own interactive ask_user by name, and an MCP tool of that name with it."""
    rec, text, _ = start("gemini", input_requests=True)
    assert "--name" in text and "ask_person" in text and server._asking_line("gemini").count("ask_person") == 1
    rec, text, _ = start("claude", input_requests=True)
    assert "--name" not in text and "ask_person" not in text


def test_the_server_answers_under_the_name_it_was_given(tmp_path):
    import io
    import ask_user_mcp
    import contextlib
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "ask_user", "arguments": {"prompt": "A?"}}},
             {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ask_person", "arguments": {"prompt": "A?"}}}]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ask_user_mcp.serve(io.StringIO("\n".join(json.dumps(x) for x in lines) + "\n"), turn="n" * 32, name="ask_person")
    got = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [t["name"] for t in got[0]["result"]["tools"]] == ["ask_person"]
    assert got[1]["error"]["message"] == "unknown tool"
    assert json.loads(got[2]["result"]["content"][0]["text"])["status"] == "input_required"
    assert ask_user_mcp._args(["--turn", "t", "--name", "ask_person"]) == ("t", "", "ask_person")


def test_dcode_starts_through_its_launcher_with_its_own_ask_user_never_built(start, monkeypatch):
    """deepagents-code 0.2.1 has no switch for its ask_user, which cannot work over ACP and failed the turn when called:
    dcode starts through dcode_launch.py, which builds every agent with enable_ask_user=False."""
    import types
    rec, text, _ = start("dcode", autonomous=True)
    # the job travels as JSON inside JSON: the launcher's line is read with its quotes escaped any number of times
    assert re.search(r'dcode-venv/bin/python\\*", \\*"-P\\*", \\*"[^"\\]*/dcode_launch\.py', text), "not started through it"
    seen = {}
    agent = types.ModuleType("deepagents_code.agent")
    agent.create_cli_agent = lambda *a, **k: seen.update(k) or ("graph", "backend")
    pkg = types.ModuleType("deepagents_code")
    pkg.agent = agent
    # cli_main stands in for dcode's ACP path: it builds the agent through the module's name, as main.py does
    pkg.cli_main = lambda: (agent.create_cli_agent("m", assistant_id="a", enable_ask_user=True), None)[1]
    monkeypatch.setitem(sys.modules, "deepagents_code", pkg)
    monkeypatch.setitem(sys.modules, "deepagents_code.agent", agent)
    import importlib
    launch = importlib.import_module("dcode_launch")
    assert "deepagents_code" not in launch.__dict__ and not seen, "nothing of dcode's is imported until it runs"
    assert launch.main() == 0
    assert seen["enable_ask_user"] is False and seen["assistant_id"] == "a"


def test_plan_mode_whose_exit_waits_for_the_person_is_never_offered_asking_or_autonomous(start):
    """gemini, grok and cheetahclaws named their plan-mode tools to the model with asking off (0.46.0-rc.22): the
    exit waits for the person to approve a plan, as kimi's does, so it goes with the question tool."""
    for backend, names in (("gemini", {"enter_plan_mode", "exit_plan_mode"}),
                           ("cheetahclaws", {"EnterPlanMode", "ExitPlanMode"})):
        for kw in ({"input_requests": True}, {"autonomous": True}):
            _, _, off = start(backend, **kw)
            assert names <= set(off), (backend, kw)
    # grok's go together on every turn: exit_plan_mode requires enter_plan_mode, so neither is a switch of its own.
    assert {"enter_plan_mode", "exit_plan_mode"} <= set(server._GROK_ALWAYS_WITHHELD)
    assert not {"enter_plan_mode", "exit_plan_mode"} & set(server._GROK_TOOL_POLICY_IDS)


def test_fx_is_told_its_question_tool_is_in_its_toolbox():
    """fx lists a config file's MCP servers in its toolbox, never with the tools it sends, and gpt-5.5 told the person
    "the ask_user tool is not available in this run" (0.46.0-rc.22). The line says where it is, by fx's own name."""
    line = server._asking_line("fx")
    assert "toolbox" in line and server._ASK_SERVER_NAME in line and line.endswith(server._FX_ASK_TOOL + ".")
    assert "toolbox" not in server._asking_line("claude") and "hr-mcp" not in server._asking_line("codex")


def test_aider_is_told_the_command_its_gate_reads_as_the_question_tool():
    """aider reaches an MCP server only through `hr-mcp call`, and claude-haiku-5.5 wrote the call out as text instead
    (0.46.0-rc.22). The command it is shown is one the driver's gate reads as a call of the platform's ask_user."""
    import aider_driver
    line = server._asking_line("aider")
    cmd = line[line.index("hr-mcp call"):]
    m = aider_driver._HR_MCP_CALL.search(cmd)
    assert m and (m.group(1), m.group(2)) == (server._ASK_SERVER_NAME, "ask_user")
    assert json.loads(shlex.split(cmd.split(" (write", 1)[0])[-1])["kind"] == "choice"
    # an apostrophe written as the line says stays inside the shell's quotes and reads back as one
    assert "\\u0027" in line and json.loads(shlex.split("--params '{\"q\": \"What\\u0027s it?\"}'")[-1])["q"] == "What's it?"


def test_a_mimo_turn_is_not_an_interactive_client(tmp_path):
    """mimo registers its own `question` tool only for an interactive client (app, cli or desktop; cli when unset), and
    that tool waits for a terminal nobody is at. A runner turn names a client of its own."""
    env: dict = {"HOME": str(tmp_path / ".harness" / "home")}
    server._build_mimo("openai-api", server.Auth(api_key="k", base_url="http://127.0.0.1:9/v1"), "m", "hi",
                       str(tmp_path), env)
    assert env.get("MIMOCODE_CLIENT") not in (None, "", "app", "cli", "desktop")


def test_qwen_declares_the_question_tool_up_front_and_the_harness_servers_keep_the_default(tmp_path):
    """Qwen Code keeps MCP tools behind its tool_search bridge unless the server says alwaysLoadTools: our question
    server says it, a harness's own server does not."""
    ask = server._ask_user_server("n" * 32, str(tmp_path / "rec.json"))
    server._qwen_settings(tmp_path, [{"name": "docs", "url": "https://mcp.example/mcp"},
                                     {"name": "fs", "command": sys.executable, "args": ["-m", "fs"]}, ask])
    cfg = json.loads((tmp_path / ".qwen" / "settings.json").read_text())["mcpServers"]
    assert cfg[server._ASK_SERVER_NAME].get("alwaysLoadTools") is True
    assert "alwaysLoadTools" not in cfg["docs"] and "alwaysLoadTools" not in cfg["fs"]
