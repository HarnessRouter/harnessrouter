"""The agentzero backend (Agent Zero v2.13, MIT, driven in process by runner/agentzero_driver.py).

What was measured against the pinned v2.13 (2026-09-26/27) and is pinned here:

  a provider failure is STRUCTURAL — with a wrong key (401) and a dead base url the task raised
      HandledException and the only text was an `error` log item; no response-tool text at all.
      So the answer that merely mentions an error is an ordinary answer.
  a config.json REPLACES a plugin's defaults — with only {"ssh_enabled": false} the terminal lost
      every prompt pattern and waited out its 15 s no-output timeout on each command.
  `input` types into the terminal — a model denied code_execution_tool could run commands through it.
  the terminal is spawned with start_new_session=True — out of the group the runner kills.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import agentzero_driver as drv  # noqa: E402


# ── the tool policy ──
def test_the_tools_that_cannot_run_here_are_always_blocked():
    pol = drv.tool_policy([])
    assert pol["mode"] == "custom" and pol["default"] == "allow"
    for tid in ("local:search_engine", "local:document_query", "local:scheduler",
                "local:notify_user", "local:a2a_chat"):
        assert tid in pol["blocked"]


def test_disabling_the_shell_withholds_input_too():
    """input.py calls CodeExecution with runtime=terminal and the keyboard text as the command, so
    leaving it allowed would leave the shell allowed."""
    blocked = drv.tool_policy(["code_execution_tool"])["blocked"]
    assert "plugin:_code_execution:code_execution_tool" in blocked
    assert "plugin:_code_execution:input" in blocked


def test_a_disabled_tool_is_blocked_by_the_canonical_id_the_policy_keys_on():
    blocked = drv.tool_policy(["text_editor", "call_subordinate", "goal"])["blocked"]
    assert {"plugin:_text_editor:text_editor", "local:call_subordinate",
            "plugin:_goal:goal"} <= set(blocked)


def test_an_unknown_name_blocks_nothing_extra():
    assert drv.tool_policy(["WebSearch"])["blocked"] == list(drv.ALWAYS_BLOCKED)


# ── MCP ──
def test_a_url_server_carries_its_declared_transport():
    cfg = json.loads(drv.mcp_config([{"name": "probe", "url": "https://x/sse", "transport": "sse"},
                                      {"name": "h", "url": "https://x/mcp", "transport": "http"}]))
    assert cfg["mcpServers"]["probe"] == {"url": "https://x/sse", "type": "sse"}
    assert cfg["mcpServers"]["h"]["type"] == "streamable-http"


def test_a_stdio_server_is_command_and_args():
    cfg = json.loads(drv.mcp_config([{"name": "s", "command": ["node", "srv.js"], "args": ["-v"],
                                      "env": {"A": "1"}}]))
    assert cfg["mcpServers"]["s"] == {"command": "node", "args": ["srv.js", "-v"], "env": {"A": "1"}}


def test_a_disabled_mcp_tool_goes_to_the_servers_own_disabled_tools():
    """Agent Zero's MCP client hides a server's disabled_tools from the prompt and refuses them at
    call time; a built-in name must not land there."""
    cfg = json.loads(drv.mcp_config([{"name": "probe", "url": "https://x", "transport": "sse"}],
                                    ["probe_sse", "code_execution_tool"]))
    assert cfg["mcpServers"]["probe"]["disabled_tools"] == ["probe_sse"]


def test_no_servers_is_an_empty_config():
    assert json.loads(drv.mcp_config(None)) == {"mcpServers": {}}


# ── the model ──
def test_the_model_is_provider_other_through_the_given_base():
    p = drv.presets("openai/gpt-5.4", "http://127.0.0.1:1/v1")
    assert p[0]["name"] == "Default"
    for slot in ("chat", "utility"):
        assert p[0][slot]["provider"] == "other"
        assert p[0][slot]["name"] == "openai/gpt-5.4"
        assert p[0][slot]["api_base"] == "http://127.0.0.1:1/v1"
    assert "api_key" not in json.dumps(p)


def test_every_provider_call_is_bounded_and_retried_once():
    """MEASURED: with no timeout an endpoint that never answers held a turn past 900 s, and with a
    5 s timeout but the three nested retry ladders the reason came after 110 s; with these, 29 s."""
    kw = drv.presets("m", "http://r/v1", 300)[0]["chat"]["kwargs"]
    assert kw["timeout"] == 300 and kw["stream_timeout"] == 300
    assert kw["max_retries"] == 0 and kw["a0_retry_attempts"] == 1


# ── the terminal ──
def _fake_src(tmp: pathlib.Path) -> pathlib.Path:
    src = tmp / "src"
    (src / "plugins" / "_code_execution").mkdir(parents=True)
    (src / "plugins" / "_code_execution" / "default_config.yaml").write_text(
        "ssh_enabled: auto\ncode_exec_max_exec_timeout: 240\nprompt_patterns: |\n  root@[^:]+:[^#]+# ?$\n")
    for d in ("helpers", "plugins", "prompts", "conf"):
        (src / d).mkdir(exist_ok=True)
    (src / "agent.py").write_text("")
    (src / "usr").mkdir()
    return src


def test_the_terminal_config_keeps_upstreams_defaults(tmp_path):
    import pytest
    pytest.importorskip("yaml")   # the driver runs in Agent Zero's venv, which has it
    cfg = drv.code_execution_config(_fake_src(tmp_path))
    assert cfg["ssh_enabled"] is False
    assert cfg["code_exec_max_exec_timeout"] == 240
    assert "root@" in cfg["prompt_patterns"] and drv._BARE_BASH_PROMPT in cfg["prompt_patterns"]


def test_the_bare_bash_prompt_matches():
    import re
    assert re.search(drv._BARE_BASH_PROMPT, "bash-5.2$ ")
    assert re.search(drv._BARE_BASH_PROMPT, "bash-3.2$")


def test_the_terminal_stays_in_the_drivers_process_group():
    import asyncio
    seen = {}

    async def fake(cmd, *a, **k):
        seen.update(k)

    real = asyncio.create_subprocess_shell
    asyncio.create_subprocess_shell = fake
    try:
        drv.keep_children_in_group()
        asyncio.run(asyncio.create_subprocess_shell("bash", start_new_session=True))
    finally:
        asyncio.create_subprocess_shell = real
    assert seen["start_new_session"] is False


# ── the base ──
def test_the_base_links_code_and_keeps_state_its_own(tmp_path):
    src = _fake_src(tmp_path)
    ws = tmp_path / "ws"
    base = drv.prepare_base(src, ws / ".harness" / "agentzero", ws / "tmp" / "agentzero")
    assert (base / "helpers").is_symlink() and (base / "agent.py").is_symlink()
    assert (base / "usr").is_dir() and not (base / "usr").is_symlink()
    assert (base / "tmp").is_symlink()
    # a second call repairs a link to an old install and is otherwise a no-op
    (base / "helpers").unlink(); (base / "helpers").symlink_to(tmp_path)
    drv.prepare_base(src, ws / ".harness" / "agentzero", ws / "tmp" / "agentzero")
    assert (base / "helpers").resolve() == (src / "helpers").resolve()


def test_the_config_files_land_where_agent_zero_reads_them(tmp_path):
    import pytest
    pytest.importorskip("yaml")
    src = _fake_src(tmp_path)
    ws = tmp_path / "ws"
    base = drv.prepare_base(src, ws / ".harness" / "agentzero", ws / "tmp" / "agentzero")
    drv.write_config(base, {"cwd": str(ws), "model": "m", "base_url": "http://r/v1",
                            "tools_disabled": ["text_editor"], "api_key": "hr-relay-x"}, src)
    usr = base / "usr"
    assert (usr / "plugins" / "_model_config" / "presets.yaml").is_file()
    assert (usr / "plugins" / "_memory" / ".toggle-0").is_file()
    pol = json.loads((usr / "plugins" / "_tool_access" / "config.json").read_text())
    assert "plugin:_text_editor:text_editor" in pol["blocked"]
    inc = json.loads((usr / "plugins" / "_promptinclude" / "config.json").read_text())
    assert inc["name_pattern"] == "AGENTS.md"
    env = (usr / "prompts" / "agent.system.main.environment.md").read_text()
    assert str(ws) in env and "/a0" not in env
    assert "hr-relay-x" not in "".join(p.read_text() for p in usr.rglob("*") if p.is_file())


def test_the_workdir_tree_hides_the_harness_state(tmp_path):
    assert ".harness/**" in drv._workdir_gitignore(_fake_src(tmp_path))


# ── what the support matrix found, and what fixed it (2026-09-28) ──
def test_the_turn_runs_in_the_workspace_not_in_the_frameworks_base():
    """The two defects the matrix found were both about WHERE something lands.

    A tool that takes a path from the model resolves it against the PROCESS cwd: text_editor writes
    with a bare open(path) (plugins/_text_editor/helpers/file_ops.write_file). With the cwd left at
    Agent Zero's base — where the framework has to be imported from — a model that asked for
    "hello-agentzero.txt" had its file written inside .harness/, the prefix /produced excludes, so
    the turn delivered nothing while its card said "Edited a file". Measured on the support matrix:
    every artifact failure was a model that passed a RELATIVE path, which is why it read as
    intermittent. The chdir must happen after the framework is importable and before the turn."""
    src = pathlib.Path(drv.__file__).read_text()
    on_path = src.index("sys.path.insert(0, str(base))")
    into_ws = src.index("os.chdir(str(cwd))")
    run = src.index("asyncio.run(_run(job))")
    assert on_path < into_ws < run
    # and the base is still what the framework computes its own paths from
    assert src.index("os.chdir(str(base))") < into_ws


def test_the_conversation_starts_with_the_users_own_first_message(tmp_path):
    """Agent Zero opens a fresh conversation with a FABRICATED exchange — a user message "Hello!"
    and an assistant greeting — so its web UI never starts empty. In a harness that is a lie about
    the user. Measured: asked "what exact word did I ask you to reply with in my very first
    message", five model/run pairs on the matrix answered the INJECTED message back ("Hello",
    "Hello!", "none", "you did not ask me to reply with any specific word") while the real first
    message sat in the same prompt.

    The override is by FILE NAME (helpers/extension._get_extension_classes merges by file name,
    first occurrence winning, and usr/extensions comes first), so the name is load-bearing: this
    test is what fails if a pin bump renames the bundled extension."""
    base = drv.prepare_base(_fake_src(tmp_path), tmp_path / "ws" / ".harness" / "agentzero",
                            tmp_path / "ws" / "tmp")
    drv.install_hooks(base)
    f = base / "usr" / "extensions" / "python" / "agent_init" / "_10_initial_message.py"
    assert f.is_file()
    body = f.read_text()
    assert "class InitialMessage(Extension)" in body   # the bundled class's name, by contract
    assert "return" in body.split("def execute")[1]


def test_the_model_is_told_to_name_files_the_way_the_reader_sees_them():
    """The workdir is an absolute sandbox path (/data/workspaces/hsess…), and a model that repeats
    it in its answer shows the reader a path that means nothing to them. A nudge, not a guarantee:
    the turn's cwd is the workspace, so a relative path is all the agent needs."""
    env = drv.environment_prompt("/data/workspaces/hsess1/x")
    assert "relative to the working directory" in env


def test_a_per_turn_file_is_replaced_whole(tmp_path):
    """Two turns of one session can run at once — the gateway starts the next without stopping a
    turn still in flight (measured 2026-10-01: a second turn completed in 3.9 s while the first was
    still running, and the orphan lived to the runner's own cap). Both drivers then write this
    workspace's config and hook files, and a truncate-then-write would let the other one import an
    EMPTY extension module and lose that turn's tool cards silently."""
    f = tmp_path / "x.py"
    f.write_text("old")
    drv.write_atomic(f, "new")
    assert f.read_text() == "new"
    assert [p.name for p in tmp_path.iterdir()] == ["x.py"]   # no .tmp left behind


def test_the_console_log_is_this_turns_own():
    """A shared name opened O_TRUNC lets a newcomer empty the log of the turn still writing it —
    the 0-byte console.log a hung turn left behind on the family tour."""
    src = pathlib.Path(drv.__file__).read_text()
    assert 'f"console-{os.getpid()}.log"' in src


# ── the event hooks ──
def test_the_response_tool_is_the_answer_not_a_card(capsys):
    drv._STATE.update({"pending": {}, "final": ""})
    lines = []
    drv._emit, real = (lambda m, p: lines.append((m, p))), drv._emit
    try:
        agent = type("A", (), {"number": 0})()
        drv.on_tool_before(agent, "response", {"text": "done"})
        drv.on_tool_after(agent, "response", type("R", (), {"message": "done"})())
        drv.on_tool_before(agent, "code_execution_tool", {"code": "ls"})
        drv.on_tool_after(agent, "code_execution_tool", type("R", (), {"message": "a b"})())
    finally:
        drv._emit = real
    assert drv._STATE["final"] == "done"
    assert [m for m, _ in lines] == ["tool_call", "tool_result"]
    assert lines[0][1]["id"] == lines[1][1]["id"]


def test_a_subordinates_response_is_not_the_answer():
    drv._STATE.update({"pending": {}, "final": ""})
    drv.on_tool_after(type("A", (), {"number": 1})(), "response",
                      type("R", (), {"message": "to superior"})())
    assert drv._STATE["final"] == ""


def test_the_step_budget_ends_the_turn():
    drv._STATE.update({"steps": 0, "max_turns": 2})
    agent = type("A", (), {"number": 0})()
    drv.on_loop_start(agent, None); drv.on_loop_start(agent, None)
    import pytest
    with pytest.raises(RuntimeError, match="step budget"):
        drv.on_loop_start(agent, None)
    drv._STATE.update({"steps": 0, "max_turns": None})


def test_the_error_reason_is_cut_at_the_traceback():
    item = type("I", (), {"type": "error",
                          "content": "litellm.AuthenticationError: bad key\n\nTraceback (most recent call last):\n  x"})()
    ctx = type("C", (), {"log": type("L", (), {"logs": [item]})()})()
    assert drv._error_reason(ctx, Exception("x")) == "litellm.AuthenticationError: bad key"


def test_the_diagnostic_keeps_what_the_reason_cuts():
    """#546: the reason is one line for the record; the diagnostic is the same log item whole, frames
    included, for the trace's error_detail."""
    whole = "litellm.AuthenticationError: bad key\n\nTraceback (most recent call last):\n  File \"x.py\", line 3"
    item = type("I", (), {"type": "error", "content": whole})()
    ctx = type("C", (), {"log": type("L", (), {"logs": [item]})()})()
    assert drv._error_reason(ctx, Exception("x")) == "litellm.AuthenticationError: bad key"
    assert drv._error_diagnostic(ctx, Exception("x")) == whole


def test_with_no_log_item_the_diagnostic_is_the_exceptions_own_traceback():
    ctx = type("C", (), {"log": type("L", (), {"logs": []})()})()
    try:
        raise RuntimeError("the step budget ran out")
    except RuntimeError as e:
        text = drv._error_diagnostic(ctx, e)
    assert "RuntimeError: the step budget ran out" in text and "Traceback" in text
    assert "test_with_no_log_item_the_diagnostic_is_the_exceptions_own_traceback" in text   # its frame


def test_a_long_diagnostic_keeps_the_message_and_the_innermost_frames():
    """Agent Zero writes the message first and the traceback after it, innermost frame last. Cut from
    the front, the frames that name where it failed were the ones lost (measured: a dead endpoint's
    4,000 characters ended mid-frame). Both ends are kept, and the runner's cap is never exceeded."""
    frames = "".join(f'  File "/a0/m{i}.py", line {i}, in f{i}\n    call()\n' for i in range(400))
    whole = "BadGatewayError: the provider did not answer\n\nTraceback (most recent call last):\n" + frames \
        + "litellm.BadGatewayError: the provider did not answer"
    item = type("I", (), {"type": "error", "content": whole})()
    ctx = type("C", (), {"log": type("L", (), {"logs": [item]})()})()
    text = drv._error_diagnostic(ctx, Exception("x"))
    assert len(text) <= drv._DIAGNOSTIC_MAX
    assert text.startswith("BadGatewayError: the provider did not answer\n…\n")
    assert text.endswith("litellm.BadGatewayError: the provider did not answer")
    assert 'File "/a0/m399.py", line 399' in text          # the innermost frame
    assert 'File "/a0/m0.py", line 0' not in text           # the outermost goes first


# ── the runner side ──
from server import (Auth, _agent_doc_path, _agentzero_to_claude, _build_agentzero,  # noqa: E402
                    _resume_lost, BACKENDS, CHECKPOINT_EXCLUDE)


def _norm(lines):
    state = {"model": "m"}
    out = []
    for ln in lines:
        out += _agentzero_to_claude(ln, state)
    return out, state


def test_init_announces_the_conversation_the_next_turn_resumes():
    out, _ = _norm([{"m": "init", "p": {"session_id": "harness"}}])
    assert out[0]["type"] == "system" and out[0]["subtype"] == "init"
    assert out[0]["session_id"] == "harness"


def test_a_provider_failure_fails_the_turn_with_its_reason():
    out, _ = _norm([{"m": "result", "p": {"ok": False, "final": "",
                                          "error": "litellm.AuthenticationError: 401"}}])
    assert out[-1]["is_error"] is True and "401" in out[-1]["result"]
    assert not any(e["type"] == "assistant" for e in out)


def test_an_answer_that_mentions_an_error_is_an_answer():
    text = "API Error: litellm.AuthenticationError: that is what your log shows."
    out, _ = _norm([{"m": "result", "p": {"ok": True, "final": text, "error": ""}}])
    assert out[-1]["subtype"] == "success" and out[-1]["result"] == text
    assert out[0]["message"]["content"][0]["text"] == text


def test_a_shell_call_renders_as_a_shell_card_with_its_command():
    out, _ = _norm([{"m": "tool_call", "p": {"id": "a0-1", "name": "code_execution_tool",
                                             "input": {"runtime": "terminal", "code": "ls"}}},
                    {"m": "tool_result", "p": {"id": "a0-1", "output": "a.txt"}}])
    use = out[0]["message"]["content"][0]
    assert use["name"] == "Shell" and use["input"]["command"] == "ls"
    res = out[1]["message"]["content"][0]
    assert res["tool_use_id"] == "a0-1" and res["content"] == "a.txt" and res["is_error"] is False


def test_an_mcp_tool_keeps_its_own_name():
    out, _ = _norm([{"m": "tool_call", "p": {"id": "a0-2", "name": "probe.probe_sse", "input": {}}}])
    assert out[0]["message"]["content"][0]["name"] == "probe.probe_sse"


def test_a_crash_before_the_result_is_a_failure():
    _, state = _norm([{"m": "init", "p": {}}])
    eof = _agentzero_to_claude.eof(state, 1)
    assert eof[0]["is_error"] is True


def test_the_relay_token_rides_the_environment_and_the_key_never_does():
    d = tempfile.mkdtemp(); env: dict = {}
    cmd = _build_agentzero("openai-api", Auth(api_key="sk-real", base_url="https://up.example/v1"),
                           "openai/gpt-5.4", "hi", d, env, tools_disabled=["text_editor"],
                           max_turns=7)
    job = json.loads(env["HR_AGENTZERO_JOB"])
    assert env["OTHER_API_KEY"].startswith("hr-relay-") and "api_key" not in job
    assert "sk-real" not in json.dumps(cmd) and "sk-real" not in json.dumps(env)
    # argv is readable by every uid in the container: it names the interpreter and the driver, and
    # neither the relay route's token nor anything else of the job
    assert len(cmd) == 2 and env["OTHER_API_KEY"] not in json.dumps(cmd)
    assert job["model"] == "openai/gpt-5.4" and job["base_url"].startswith("http://127.0.0.1:")
    assert job["tools_disabled"] == ["text_editor"] and job["max_turns"] == 7


def _started(tmp_path, monkeypatch, base="https://up.example/v1", **turn):
    """The environment and job of a turn as the runner starts it from the gateway's request."""
    import server
    got = {}
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    monkeypatch.setattr(server, "_run_turn_bg", lambda _id, cmd, env, *a, **k: got.update(env))
    started = server._start_turn(server.TurnReq(backend="agentzero", provider="openai-api", model="m", prompt="hi", cwd=str(tmp_path / "ws"),
                                                auth=Auth(api_key="sk-real", base_url=base), **turn), "s1")
    server._turns.pop(started["turn_id"], None)
    return got, json.loads(got["HR_AGENTZERO_JOB"])


def test_a_turn_takes_pictures_where_the_gateway_says_its_model_does_and_nowhere_else(tmp_path, monkeypatch):
    for said, vision in (({"vision": True}, True), ({"vision": False}, False), ({}, False)):
        _, job = _started(tmp_path, monkeypatch, **said)
        assert job["vision"] is vision, said
        base = tmp_path / f"base{len(said)}{vision}"
        drv.write_config(base, job, _fake_src(tmp_path / f"s{len(said)}{vision}"))
        preset = json.loads((base / "usr/plugins/_model_config/presets.yaml").read_text())[0]
        assert preset["chat"]["vision"] is vision and "vision" not in preset["utility"], said


def _vision_load_says(tmp_path, vision, path="a.png"):
    """What vision_load answers and would attach, asked where the driver has made Agent Zero ready: a stand-in with the real
    one's names, whose own tool says that it loaded the picture."""
    src = _fake_src(tmp_path)
    for name, text in {
            "helpers/__init__.py": "", "helpers/files.py": "", "helpers/persist_chat.py": "",
            "helpers/runtime.py": "def initialize(): pass\n", "helpers/dotenv.py": "def load_dotenv(): pass\n",
            "helpers/history.py": "class History: pass\n", "helpers/images.py": "",
            "helpers/media_artifacts.py": "class ArtifactTooLarge(ValueError):\n    size, limit = 30 << 20, 25 << 20\n",
            "helpers/tool.py": "class Response:\n    def __init__(self, message, break_loop): self.message = message\n",
            "agent.py": "from helpers.tool import Response\nAgentContext = AgentContextType = UserMessage = None\n"
                        "from helpers.media_artifacts import ArtifactTooLarge\n"
                        "class Tool:\n    images_dict = None\n    def _store_local_image(self, path, preferred_name=''):\n"
                        "        if 'large' in path: raise ArtifactTooLarge()\n"
                        "    async def execute(self, paths=(), **k):\n        for path in paths:\n"
                        "            try: self._store_local_image(path, preferred_name=path)\n            except ValueError: continue\n"
                        "        self.images_dict = {'a': 1}\n        return Response('Loaded images (1)', False)\n"
                        "class Agent:\n    def get_tool(self, name, method=None): return Tool()\n",
            "initialize.py": "import json\nfrom agent import Agent\ndef initialize_migration():\n    out = {}\n"
                             "    for name in ('vision_load', 'other'):\n        tool = Agent().get_tool(name=name, method=None)\n"
                             f"        try: tool.execute(paths=['{path}']).send(None)\n"
                             "        except StopIteration as e: out[name] = [e.value.message, tool.images_dict]\n"
                             "    raise RuntimeError(json.dumps(out))\n"}.items():
        (src / name).write_text(text)
    ws = tmp_path / "ws"
    ws.mkdir()
    job = {"cwd": str(ws), "a0_src": str(src), "model": "m", "base_url": "http://r/v1", "prompt": "hi", "vision": vision}
    r = subprocess.run([sys.executable, drv.__file__], cwd=ws, capture_output=True, text=True,
                       env={"PATH": os.environ["PATH"], "HR_AGENTZERO_JOB": json.dumps(job)})
    return json.loads(json.loads(r.stdout.splitlines()[-1])["p"]["error"].removeprefix("RuntimeError: "))


def test_where_the_model_takes_no_pictures_vision_load_does_not_say_it_loaded_one(tmp_path):
    says = _vision_load_says(tmp_path, False)
    assert says["vision_load"] == [drv.NO_PICTURES, {}] and "Loaded images" not in drv.NO_PICTURES
    assert says["other"] == ["Loaded images (1)", {"a": 1}]          # no other tool is touched


def test_where_the_model_takes_pictures_vision_load_is_agent_zeros_own(tmp_path):
    assert _vision_load_says(tmp_path, True)["vision_load"] == ["Loaded images (1)", {"a": 1}]


def test_vision_load_names_a_file_that_is_too_large_to_load(tmp_path):
    says = _vision_load_says(tmp_path, True, "large.png")
    assert says["vision_load"][0] == ("Loaded images (1)\n\nNot loaded, too large: large.png (30 MB, at most 25 MB). "
                                      "Save a smaller copy and load that.")
    assert says["other"][0] == "Loaded images (1)"


# ── how much of a conversation's pictures one call carries ──

MB = 1024 * 1024


class _Message:
    """A message of Agent Zero's history, by the names bound_pictures reads."""
    def __init__(self, *urls, summary=""):
        self.content = {"raw_content": [{"type": "image_url", "image_url": {"url": u}} for u in urls]} if urls else "text"
        self.summary = summary

    def set_summary(self, summary):
        self.summary = summary


class _Topic:
    def __init__(self, *messages, summary=""):
        self.messages, self.summary = list(messages), summary


class _Bulk:
    def __init__(self, *records, summary=""):
        self.records, self.summary = list(records), summary


def _bounded(tmp_path, *sizes, current=(), topics=(), bulks=()):
    """A conversation with one picture of each size, oldest first, as Agent Zero holds it: files, named by path."""
    import types

    class History:
        pass
    drv.bound_pictures(types.SimpleNamespace(History=History), types.SimpleNamespace(resolve_ref=pathlib.Path))
    h = History()
    messages = []
    for i, size in enumerate(sizes):
        f = tmp_path / f"p{i}.png"
        with f.open("wb") as out:
            out.truncate(size)
        messages += [_Message(), _Message(str(f))]
    h.current, h.topics, h.bulks = _Topic(*messages, *current), list(topics), list(bulks)
    return h, [m for m in messages if m.content != "text"]


def _notices(capsys):
    return [x["p"]["text"] for x in map(json.loads, capsys.readouterr().out.splitlines()) if x["m"] == "notice"]


def _said(why, n=10):
    return tuple(words.format(n=n) for words in drv.PICTURES_OUT[why])


@pytest.fixture
def out(monkeypatch):
    """The driver writes its events to the stdout it was started with; here, to this test's."""
    class Now:
        write = staticmethod(lambda text: sys.stdout.write(text))
        flush = staticmethod(lambda: sys.stdout.flush())
    monkeypatch.setattr(drv, "_OUT", Now)


def test_one_picture_of_ten_mb_goes_out_with_every_call(tmp_path, capsys, out):
    h, (picture,) = _bounded(tmp_path, 10 * MB)
    assert h.trim_embeds(10) == 0 and h.trim_embeds(10) == 0
    assert picture.summary == "" and _notices(capsys) == []


def test_five_pictures_of_ten_mb_keep_the_newest_two_and_both_sides_are_told(tmp_path, capsys, out):
    h, pictures = _bounded(tmp_path, *[10 * MB] * 5)
    to_model, to_person = _said("size")
    assert h.trim_embeds(10) == 3
    assert [p.summary for p in pictures] == [to_model, to_model, to_model, "", ""]
    assert h.trim_embeds(10) == 0
    assert _notices(capsys) == [to_person]                            # said once a turn, not at every call


@pytest.mark.parametrize("why", ["count", "size", "refused", "none"])
def test_text_beside_a_picture_stays_when_the_picture_goes(tmp_path, capsys, out, why):
    """One of Agent Zero's own tools (computer_use_remote) writes its answer and its screenshot into one message, and there
    only; a picture that vision_load or an MCP tool adds has a message of its own, and what a person wrote is never beside one."""
    h, (picture, newer) = _bounded(tmp_path, *([20 * MB] * 2 if why == "size" else [10] * 2))
    pic = picture.content["raw_content"][0]
    picture.content["raw_content"] = [{"type": "text", "text": "Clicked Save."}, pic, {"type": "text", "text": ""},
                                      {"type": "text", "text": "The dialog closed."}]
    if why == "refused":
        h.remove_all_embeds()
    else:
        h.trim_embeds({"count": 1, "size": 10, "none": 0}[why])
    assert picture.summary == "Clicked Save.\n\nThe dialog closed.\n\n" + _said(why, 1 if why == "count" else 10)[0]
    assert newer.summary == ("" if why in ("count", "size") else _said(why)[0])


def test_what_goes_out_fits_a_model_call_with_room_for_the_text(tmp_path, capsys, out):
    import server
    assert drv.PICTURES_MAX + 4 * MB <= server._RELAY_MAX_BODY
    size = drv.PICTURES_MAX // 4 * 3
    assert _bounded(tmp_path, size)[0].trim_embeds(10) == 0
    assert _bounded(tmp_path, size + 3)[0].trim_embeds(10) == 1


def test_pictures_loaded_together_are_counted_together(tmp_path, capsys, out):
    data = "data:image/png;base64," + "A" * (13 * MB)
    batch, one = _Message(*[data] * 4), _Message(data)
    h, _ = _bounded(tmp_path, current=(batch, one))
    assert h.trim_embeds(10) == 4
    assert batch.summary == _said("size")[0] and one.summary == ""


def test_agent_zeros_own_count_is_kept_and_said(tmp_path, capsys, out):
    h, pictures = _bounded(tmp_path, *[10] * 4)
    assert h.trim_embeds(-1) == 0                                     # no limit
    assert h.trim_embeds(3) == 1
    assert [bool(p.summary) for p in pictures] == [True, False, False, False]
    assert (pictures[0].summary, *_notices(capsys)) == _said("count", 3)


def test_a_refused_request_and_a_model_without_pictures_are_said_for_what_they_are(tmp_path, capsys, out):
    h, (picture,) = _bounded(tmp_path, 10)
    assert h.remove_all_embeds() == 1
    assert (picture.summary, *_notices(capsys)) == _said("refused")
    h, (picture,) = _bounded(tmp_path, 10)
    assert h.trim_embeds(0) == 1
    assert (picture.summary, *_notices(capsys)) == _said("none")


def test_the_whole_history_is_read_newest_first_and_a_summarized_stretch_sends_nothing(tmp_path, capsys, out):
    data = "data:image/png;base64," + "A" * (12 * MB)
    old, older, gone = _Message(data), _Message(data), _Message(data)
    h, _ = _bounded(tmp_path, current=(_Message(data),), topics=[_Topic(gone, summary="s"), _Topic(old)], bulks=[_Bulk(_Topic(older))])
    assert h.trim_embeds(10) == 1
    assert (old.summary, older.summary, gone.summary) == ("", _said("size")[0], "")


def test_a_picture_whose_file_is_gone_does_not_stop_the_count(tmp_path, capsys, out):
    h, _ = _bounded(tmp_path, current=(_Message(str(tmp_path / "gone.png")),))
    assert h.trim_embeds(10) == 0


def test_the_persons_sentence_is_a_note_on_the_reply():
    out, _ = _norm([{"m": "notice", "p": {"text": "Said."}}])
    assert out == [{"type": "system", "subtype": "notice", "text": "Said."}]


def test_a_picture_goes_out_as_what_its_bytes_are_whatever_its_file_is_called(tmp_path, monkeypatch):
    """Agent Zero names a picture's type after its file, and Anthropic refuses a JPEG that is called a PNG."""
    import base64
    import http.server
    import threading
    import urllib.request
    seen = []

    class Provider(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    provider = http.server.HTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=provider.serve_forever, daemon=True).start()
    try:
        env, job = _started(tmp_path, monkeypatch, base=f"http://127.0.0.1:{provider.server_port}/v1", vision=True)
        jpeg = base64.b64encode(b"\xff\xd8\xff\xe0" + os.urandom(10 * 1024 * 1024)).decode()      # ten MB, whole
        body = {"model": "m", "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + jpeg}}]}]}
        urllib.request.urlopen(urllib.request.Request(job["base_url"] + "/chat/completions", json.dumps(body).encode(), {
            "Authorization": "Bearer " + env["OTHER_API_KEY"], "Content-Type": "application/json"}), timeout=20).read()
    finally:
        provider.shutdown()
    assert seen[0]["messages"][0]["content"][0]["image_url"]["url"] == "data:image/jpeg;base64," + jpeg


def test_an_unknown_provider_is_refused():
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        _build_agentzero("bedrock", Auth(api_key="k", base_url="https://x/v1"), "m", "p",
                         tempfile.mkdtemp(), {})


def test_registration():
    assert BACKENDS["agentzero"]["normalize"] is _agentzero_to_claude
    assert _agent_doc_path("/w", "agentzero").name == "AGENTS.md"
    assert "./.harness/agentzero/base/usr/.env" in CHECKPOINT_EXCLUDE
    assert "./.harness/agentzero/base/usr/secrets.env" in CHECKPOINT_EXCLUDE


def test_a_lost_conversation_is_reported(tmp_path):
    d = str(tmp_path)
    assert _resume_lost("agentzero", ["py"], "harness", d) == "harness"
    chat = tmp_path / ".harness" / "agentzero" / "base" / "usr" / "chats" / "harness" / "chat.json"
    chat.parent.mkdir(parents=True)
    chat.write_text(json.dumps({"agents": [{"history": ""}]}))
    assert _resume_lost("agentzero", ["py"], "harness", d) == "harness"
    chat.write_text(json.dumps({"agents": [{"history": "{\"x\": 1}"}]}))
    assert _resume_lost("agentzero", ["py"], "harness", d) is None


def test_skills_land_in_agent_zeros_user_skills_root(tmp_path):
    from server import _write_skills
    _write_skills(str(tmp_path), [{"name": "demo", "content": "---\nname: demo\ndescription: d\n---\nx"}],
                  backend="agentzero")
    assert (tmp_path / ".harness" / "agentzero" / "base" / "usr" / "skills" / "demo" / "SKILL.md").is_file()


def test_the_base_is_not_committed_to_the_workspace_repo(tmp_path):
    from server import _git_ensure
    _git_ensure(str(tmp_path))
    assert ".harness/agentzero/" in (tmp_path / ".gitignore").read_text().splitlines()


def test_a_servers_auth_reaches_agent_zero_as_its_authorization_header_and_never_argv():
    """The plugs server (browser, GitHub) carries `auth` and no headers. A writer that copied
    `headers` alone handed Agent Zero a url with no credential, and the base had no browser."""
    import agentzero_driver as drv
    d = tempfile.mkdtemp(); env: dict = {}
    cmd = _build_agentzero("openai-api", Auth(api_key="sk-real", base_url="https://up.example/v1"),
                           "gpt-5.4", "hi", d, env,
                           mcp_servers=[{"name": "plugs", "url": "https://gw.example/mcp",
                                         "transport": "http", "auth": "tok-123"},
                                        {"name": "bare", "url": "https://x.example/mcp"}])
    assert "tok-123" not in json.dumps(cmd)
    job = json.loads(env["HR_AGENTZERO_JOB"])
    cfg = json.loads(drv.mcp_config(job["mcp_servers"]))
    servers = cfg.get("mcpServers", cfg)
    assert servers["plugs"]["headers"] == {"Authorization": "Bearer tok-123"}
    assert servers["plugs"]["type"] == "streamable-http"
    # an undeclared transport is streamable HTTP here, whatever Agent Zero's own default is
    assert servers["bare"]["type"] == "streamable-http"
