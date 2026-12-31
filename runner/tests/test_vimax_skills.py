"""Skills and run_command on the vimax base (runner/vimax_skills.py): the Realtime base's two modules,
in ViMax's registry.

  a skill is a line in the instructions and a `load_skill` tool with the schema the module gives; its
      reference files are read with `read_skill_resource`
  run_command is offered on the runner's word that the turn has a sandbox, and only then; its reason
      is said when the runner gave one, and nothing is said when the harness switched it off
  a skill that carries scripts is offered with run_command, names its folder, and is left out with the
      reason where the turn has none
  a command's environment has no credential, no job and none of the setup's secret variables; the
      layer's variables stay
  the driver is made undumpable before a command is offered, and not otherwise
  a name ViMax's registry already holds keeps its tool
  a refusal is the tool's own words, as an error result
  through the driver: the model is offered the tools, the instructions carry the list after the
      harness's own, a disable takes a tool out, and what the turn runs without is named

The module's own tests use a stand-in for ViMax's registry. No command is run here: realtime_shell's
own tests run them (Linux), and `run` is replaced by a record of what it was asked.
"""
import asyncio
import dataclasses
import json
import os
import pathlib
import sys
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import realtime_shell  # noqa: E402
import realtime_skills  # noqa: E402
import vimax_driver as drv  # noqa: E402
import vimax_skills as vs  # noqa: E402

SRC = os.environ.get("HR_VIMAX_SRC", "") or drv.source_dir()
vimax = pytest.mark.skipif(not SRC or not (pathlib.Path(SRC) / "agent_runtime" / "loop.py").is_file(),
                           reason="ViMax is not here: it is installed in a venv of its own (or name a tree in HR_VIMAX_SRC)")
STYLE = "---\nname: house-style\ndescription: How this studio's films look.\n---\n\n# House style\n\nMuted colours, long takes.\n"
SUBS = "---\nname: subtitles\ndescription: Burn subtitles into a film.\n---\n\n# Subtitles\n\nRun scripts/burn.sh on the film.\n"
ON = {"on": True, "why": ""}


def put(cwd: pathlib.Path, name: str, files: dict, desc: str = "") -> dict:
    """A skill as the runner writes it, and the entry it hands the driver."""
    root = cwd / ".harness" / "skills" / name
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))
    return {"name": name, "desc": desc, "entry": f".harness/skills/{name}/SKILL.md"}


@dataclasses.dataclass
class Spec:
    name: str
    description: str
    handler: object
    schema: dict | None = None
    json_schema: dict | None = None


@dataclasses.dataclass
class Result:
    name: str
    ok: bool
    content: str
    metadata: dict = dataclasses.field(default_factory=dict)


class Registry:
    def __init__(self, *names):
        self._specs = {n: Spec(n, "ViMax's own", None) for n in names}

    def register(self, spec):
        self._specs[spec.name] = spec


def connect(cwd, registry=None, guard=None, env=None, **job):
    registry = registry or Registry("read_file", "vimax_render_video")
    guarded = []
    got = vs.connect(registry, {"cwd": str(cwd), **job}, cwd, Spec, Result,
                     env={"PATH": "/usr/bin"} if env is None else env, guard=guard or (lambda: guarded.append(1)))
    return registry, got, guarded


def call(registry, tool, /, **arguments):
    return asyncio.run(registry._specs[tool].handler(arguments, None))


@pytest.fixture
def ran(monkeypatch):
    """Every command the shell was asked to run, in place of running it."""
    seen = []

    def run(command, *, cwd, env, timeout_s, stop=None, hide=(), tokens=None):
        seen.append({"command": command, "cwd": cwd, "env": dict(env), "timeout_s": timeout_s})
        return {"exit_code": 0, "duration_ms": 3, "stdout": "ok\n", "stderr": "", "timed_out": False, "stopped": False, "cut": {}}

    monkeypatch.setattr(realtime_shell, "run", run)
    return seen


# ── skills ────────────────────────────────────────────────────────────────────────────────────
def test_a_skill_is_a_line_in_the_instructions_and_a_tool_that_loads_it(tmp_path):
    style = put(tmp_path, "house-style", {"SKILL.md": STYLE, "palette.md": "grey, ochre"}, "How this studio's films look.")
    registry, got, guarded = connect(tmp_path, skills=[style], agent_doc="Make short films.")
    assert got["skills"] == ["house-style"] and got["skills_unavailable"] == [] and got["tools_unavailable"] == []
    assert got["shell"] is False and guarded == [] and vs.RUN not in registry._specs
    # the harness's own instructions first, then the list, in the words the Realtime base uses
    assert got["instructions"].startswith("Make short films.") and realtime_skills.INTRO in got["instructions"]
    assert "house-style" in got["instructions"] and "How this studio's films look." in got["instructions"]
    assert got["instructions"] == realtime_skills.with_catalog("Make short films.", realtime_skills.read(tmp_path, [style])[0])
    # the tool is the module's own function, schema and all
    load = registry._specs[vs.LOAD]
    assert load.description == realtime_skills.LOAD_DESCRIPTION and load.schema is None
    assert load.json_schema["properties"]["name"]["enum"] == ["house-style"] and load.json_schema["required"] == ["name"]
    loaded = call(registry, vs.LOAD, name="house-style")
    assert loaded.ok is True and "Muted colours, long takes." in loaded.content and "palette.md" in loaded.content
    assert "run_command" not in loaded.content                       # no shell on this turn: no folder to run in
    assert call(registry, vs.READ, name="house-style", path="palette.md").content == "grey, ochre"
    # ViMax's own tools are as they were
    assert registry._specs["read_file"].description == "ViMax's own"


def test_no_skills_and_no_word_on_a_shell_adds_nothing_and_says_nothing(tmp_path):
    registry, got, guarded = connect(tmp_path, agent_doc="Make short films.")
    assert sorted(registry._specs) == ["read_file", "vimax_render_video"] and guarded == []
    assert got == {"instructions": "Make short films.", "skills": [], "skills_unavailable": [], "tools_unavailable": [],
                   "shell": False}


def test_a_refusal_is_the_tools_own_words_as_an_error(tmp_path):
    registry, _got, _ = connect(tmp_path, skills=[put(tmp_path, "house-style", {"SKILL.md": STYLE})])
    got = call(registry, vs.LOAD, name="nothing")
    assert got.ok is False and got.content == "no skill of that name; the skills are house-style"
    assert got.metadata == {"error_type": "refused"}
    assert call(registry, vs.LOAD, name="house-style", part=9).ok is False


def test_a_skill_that_cannot_be_read_is_named_and_the_others_are_offered(tmp_path):
    style = put(tmp_path, "house-style", {"SKILL.md": STYLE})
    gone = {"name": "gone", "desc": "", "entry": ".harness/skills/gone/SKILL.md"}
    _registry, got, _ = connect(tmp_path, skills=[style, gone, {"name": "pdf"}])
    assert got["skills"] == ["house-style"]
    assert got["skills_unavailable"] == [{"name": "gone", "reason": realtime_skills.NO_ENTRY},
                                         {"name": "pdf", "reason": realtime_skills.NO_ENTRY}]


# ── run_command ───────────────────────────────────────────────────────────────────────────────
def test_run_command_is_offered_on_the_runners_word_and_runs_in_the_workspace_with_no_credential(tmp_path, ran):
    env = {"PATH": "/layer/bin:/usr/bin", "VIRTUAL_ENV": "/layer", "VIMAX_LLM_API_KEY": "hr-relay-placeholder",
           "VIMAX_LLM_BASE_URL": "http://127.0.0.1:9/v1", "HR_DRIVER_JOB": "{}", "HARNESS_INTERNAL_KEY": "k",
           "STUDIO_NAME": "Kerb", "STUDIO_HANDLE": "from-a-secret", "DATABASE": "postgres://u:p@db/x"}
    registry, got, guarded = connect(tmp_path, env=env, shell={**ON, "withhold": ["STUDIO_HANDLE"]})
    assert got["shell"] is True and got["tools_unavailable"] == [] and guarded == [1]
    spec = registry._specs[vs.RUN]
    assert spec.description == realtime_shell.DESCRIPTION
    assert spec.json_schema == realtime_shell.parameters(realtime_shell.MAX_TIMEOUT_S)
    out = call(registry, vs.RUN, command="ffmpeg -version", timeout_seconds=20)
    assert out.ok is True and json.loads(out.content)["stdout"] == "ok\n"
    assert ran == [{"command": "ffmpeg -version", "cwd": str(tmp_path), "timeout_s": 20,
                    # the layer's variables and the setup's plain ones; no key, no job, no secret variable, no password
                    "env": {"PATH": "/layer/bin:/usr/bin", "VIRTUAL_ENV": "/layer", "STUDIO_NAME": "Kerb",
                            "VIMAX_LLM_BASE_URL": "http://127.0.0.1:9/v1"}}]
    assert call(registry, vs.RUN, command="").ok is False and len(ran) == 1          # refused, in the tool's words


def test_without_a_sandbox_no_command_runs_and_the_reason_is_said(tmp_path, ran):
    subs = put(tmp_path, "subtitles", {"SKILL.md": SUBS, "scripts/burn.sh": "#!/bin/sh"})
    style = put(tmp_path, "house-style", {"SKILL.md": STYLE})
    registry, got, guarded = connect(tmp_path, skills=[subs, style], shell={"on": False, "why": realtime_shell.NO_SANDBOX})
    assert vs.RUN not in registry._specs and got["shell"] is False and guarded == [] and ran == []
    assert got["tools_unavailable"] == [{"name": "run_command", "reason": realtime_shell.NO_SANDBOX}]
    # the skill that runs scripts is not offered half; the one that only says how is
    assert got["skills"] == ["house-style"]
    assert got["skills_unavailable"] == [{"name": "subtitles", "reason": realtime_skills.HAS_SCRIPTS}]
    assert registry._specs[vs.LOAD].json_schema["properties"]["name"]["enum"] == ["house-style"]


def test_a_skill_with_scripts_is_offered_with_run_command_and_says_where_it_is(tmp_path, ran):
    subs = put(tmp_path, "subtitles", {"SKILL.md": SUBS, "scripts/burn.sh": "#!/bin/sh"})
    registry, got, _ = connect(tmp_path, skills=[subs], shell=ON)
    assert got["skills"] == ["subtitles"] and got["skills_unavailable"] == []
    loaded = call(registry, vs.LOAD, name="subtitles").content
    assert "Run scripts/burn.sh on the film." in loaded
    assert realtime_skills.folder_line(".harness/skills/subtitles") in loaded


def test_a_harness_that_switches_a_tool_off_is_not_told_why_it_is_missing(tmp_path, ran):
    subs = put(tmp_path, "subtitles", {"SKILL.md": SUBS, "scripts/burn.sh": "#!/bin/sh"})
    style = put(tmp_path, "house-style", {"SKILL.md": STYLE})
    registry, got, guarded = connect(tmp_path, skills=[subs, style], shell=ON, tools_disabled=["run_command"])
    assert vs.RUN not in registry._specs and guarded == [] and got["tools_unavailable"] == []
    assert got["skills"] == ["house-style"]
    assert got["skills_unavailable"] == [{"name": "subtitles", "reason": realtime_skills.HAS_SCRIPTS}]
    registry, got, _ = connect(tmp_path, skills=[style], shell=ON, tools_disabled=["load_skill"])
    assert vs.LOAD not in registry._specs and got["skills"] == [] and realtime_skills.INTRO not in got["instructions"]
    assert got["skills_unavailable"] == [{"name": "house-style", "reason": realtime_skills.SWITCHED_OFF}]
    assert vs.RUN in registry._specs


def test_a_name_the_registry_already_holds_keeps_its_tool(tmp_path, ran):
    subs = put(tmp_path, "subtitles", {"SKILL.md": SUBS, "scripts/burn.sh": "#!/bin/sh"})
    registry, got, guarded = connect(tmp_path, registry=Registry("run_command", "load_skill"), skills=[subs], shell=ON)
    assert registry._specs["run_command"].description == "ViMax's own" and registry._specs["load_skill"].description == "ViMax's own"
    assert got["shell"] is False and guarded == [] and got["skills"] == []
    assert got["tools_unavailable"] == [{"name": "run_command", "reason": realtime_shell.NAME_TAKEN}]
    assert got["skills_unavailable"] == [{"name": "subtitles", "reason": realtime_skills.NAME_TAKEN.format(name="load_skill")}]


def test_a_command_is_given_no_more_time_than_the_turn_has(tmp_path, ran):
    registry = Registry()
    vs.connect(registry, {"shell": ON}, tmp_path, Spec, Result, env={}, left=lambda: 40.5, guard=lambda: None)
    assert registry._specs[vs.RUN].json_schema["properties"]["timeout_seconds"]["maximum"] == 40
    registry = Registry()
    vs.connect(registry, {"shell": ON}, tmp_path, Spec, Result, env={}, left=lambda: 0.2, guard=lambda: None)
    got = call(registry, vs.RUN, command="sleep 1")
    assert got.ok is False and got.content == "the turn has no time left to run a command" and ran == []


def test_the_guard_is_the_realtime_drivers_and_does_nothing_off_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert vs.undumpable() is None
    src = (pathlib.Path(vs.__file__).parent / "realtime_driver.py").read_text(encoding="utf-8")
    assert "ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)" in src and "ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)" in \
        pathlib.Path(vs.__file__).read_text(encoding="utf-8")


def test_the_job_carries_the_skills_and_the_runners_word_as_the_realtime_bases_does(monkeypatch):
    fastapi = pytest.importorskip("fastapi")
    del fastapi
    import vimax_backend as vb
    seen = {}

    class Auth:
        api_key, base_url = "sk-real", "https://provider.example/v1"

    def driver_cmd(python, driver, job, env):
        seen.update(job=job, env=env)
        return [python, driver]

    skill = {"name": "house-style", "desc": "How films look.", "entry": ".harness/skills/house-style/SKILL.md", "title": "House style",
             "body": "not sent"}
    vb.build("openai-api", Auth, "m", "hello", "/w", {}, relay=lambda b, k: ("http://127.0.0.1:9/v1", "hr-relay-placeholder"),
             driver_cmd=driver_cmd, skills=[skill], shell={"on": True, "why": "", "withhold": ["STUDIO_HANDLE", ""], "more": 1})
    assert seen["job"]["skills"] == [{"name": "house-style", "desc": "How films look.",
                                      "entry": ".harness/skills/house-style/SKILL.md", "title": "House style"}]
    assert seen["job"]["shell"] == {"on": True, "why": "", "withhold": ["STUDIO_HANDLE"]}
    vb.build("openai-api", Auth, "m", "hello", "/w", {}, relay=lambda b, k: ("http://127.0.0.1:9/v1", "p"), driver_cmd=driver_cmd)
    assert "shell" not in seen["job"] and seen["job"]["skills"] == []       # no word: the driver offers no command


# ── through the driver, on ViMax's own loop ───────────────────────────────────────────────────
def turn(tmp_path, llm, **job):
    events: list[dict] = []
    job = {"cwd": str(tmp_path), "src": SRC, "model": "test-model", "prompt": "hello", **job}
    result = drv.run_turn(job, emit=events.append, llm=llm, started=time.monotonic())
    return events, result


@vimax
def test_through_the_driver_the_model_is_told_of_the_skills_and_loads_one(tmp_path):
    from test_vimax_driver import Script, system_prompt
    style = put(tmp_path, "house-style", {"SKILL.md": STYLE}, "How this studio's films look.")
    subs = put(tmp_path, "subtitles", {"SKILL.md": SUBS, "scripts/burn.sh": "#!/bin/sh"}, "Burn subtitles into a film.")
    llm = Script(("call", "load_skill", {"name": "house-style"}), "Muted it is.")
    events, result = turn(tmp_path, llm, skills=[style, subs], agent_doc="Make short films for the studio.")
    assert result["subtype"] == "success" and result["result"] == "Muted it is."
    prompt = system_prompt(llm)
    # the harness's instructions, then the list: after ViMax's own parts, as before
    assert prompt.index("Make short films for the studio.") < prompt.index(realtime_skills.INTRO.strip().splitlines()[0])
    assert "house-style" in prompt and "subtitles" not in prompt
    assert "load_skill" in llm.seen[0]["tools"] and "run_command" not in llm.seen[0]["tools"] and "run_shell" not in llm.seen[0]["tools"]
    said = next(m["content"] for m in llm.seen[1]["messages"] if m["role"] == "tool")
    assert "Muted colours, long takes." in said
    # the skill that needs a shell is named, with the reason; no shell was promised, so no notice about one
    assert next(e for e in events if e.get("subtype") == "skills_unavailable")["skills"] == \
        [{"name": "subtitles", "reason": realtime_skills.HAS_SCRIPTS}]
    assert not [e for e in events if e.get("tools_unavailable")]


@vimax
def test_through_the_driver_a_command_runs_where_the_runner_says_it_may_and_is_said_where_it_may_not(tmp_path, ran, monkeypatch):
    from test_vimax_driver import Script
    monkeypatch.setenv("VIMAX_LLM_API_KEY", "hr-relay-placeholder")
    monkeypatch.setenv("HR_DRIVER_JOB", "{}")
    subs = put(tmp_path, "subtitles", {"SKILL.md": SUBS, "scripts/burn.sh": "#!/bin/sh"})
    llm = Script(("call", "run_command", {"command": "sh .harness/skills/subtitles/scripts/burn.sh"}), "Burned.")
    events, result = turn(tmp_path, llm, skills=[subs], shell=ON, timeout_seconds=600)
    assert result["subtype"] == "success" and "run_command" in llm.seen[0]["tools"] and "load_skill" in llm.seen[0]["tools"]
    assert [r["command"] for r in ran] == ["sh .harness/skills/subtitles/scripts/burn.sh"]
    assert pathlib.Path(ran[0]["cwd"]) == tmp_path.resolve()
    assert "VIMAX_LLM_API_KEY" not in ran[0]["env"] and "HR_DRIVER_JOB" not in ran[0]["env"] and "PATH" in ran[0]["env"]
    assert not [e for e in events if e.get("subtype") == "skills_unavailable" or e.get("tools_unavailable")]
    # the harness switched it off: not offered, a call to it by name runs nothing
    ran.clear()
    llm = Script(("call", "run_command", {"command": "id"}), "No shell here.")
    events, result = turn(tmp_path, llm, shell=ON, tools_disabled=["run_command"])
    assert "run_command" not in llm.seen[0]["tools"] and ran == []
    assert "Unknown tool" in next(m["content"] for m in llm.seen[1]["messages"] if m["role"] == "tool")
    # no sandbox: said once, in the words the Realtime base says it
    llm = Script("ok")
    events, result = turn(tmp_path, llm, shell={"on": False, "why": realtime_shell.NO_SANDBOX})
    notice = next(e for e in events if e.get("tools_unavailable"))
    assert notice["tools_unavailable"] == [{"name": "run_command", "reason": realtime_shell.NO_SANDBOX}]
    assert notice["text"] == f"the run_command tool was not offered on this reply: {realtime_shell.NO_SANDBOX}."
    assert "run_command" not in llm.seen[0]["tools"]
