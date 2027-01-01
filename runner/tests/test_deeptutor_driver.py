"""Tests for runner/deeptutor_backend.py and runner/deeptutor_driver.py.

Unit tests run in any environment (no DeepTutor install required). Real-package tests run when
`deeptutor` is importable (CI's locked deeptutor-venv job, which mirrors docker/entrypoint.sh)
and drive DeepTutor's real AgenticChatPipeline + AgentLoopHost over runner/round_loop.py against
an in-memory fake OpenAI client (zero network, zero API keys).
"""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import json
import os
import pathlib
import sys
import threading
import time
from types import SimpleNamespace

import pytest

RUNNER_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(RUNNER_DIR) not in sys.path:
    sys.path.insert(0, str(RUNNER_DIR))

import ask_user_mcp  # noqa: E402
import deeptutor_backend as db  # noqa: E402
import deeptutor_driver as dd  # noqa: E402
import realtime_shell  # noqa: E402
import round_loop  # noqa: E402
import vimax_tools  # noqa: E402

HAS_DEEPTUTOR = importlib.util.find_spec("deeptutor") is not None
needs_deeptutor = pytest.mark.skipif(not HAS_DEEPTUTOR, reason="deeptutor package not installed in this venv")


# ── Fake OpenAI streaming/non-streaming client for real DeepTutor AgentLoop tests ─────────────
def _make_chunk(
    *,
    content: str | None = None,
    tool_calls: list | None = None,
    finish_reason: str | None = None,
    reasoning_content: str | None = None,
):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls, reasoning_content=reasoning_content)
    choice = SimpleNamespace(index=0, delta=delta, finish_reason=finish_reason)
    return SimpleNamespace(choices=[choice], usage=None)


def _make_tc_delta(index: int, cid: str, name: str, arguments: str):
    return SimpleNamespace(
        index=index,
        id=cid,
        type="function",
        function=SimpleNamespace(name=name, arguments=arguments),
    )


class _AsyncStream:
    def __init__(self, chunks):
        self._chunks = list(chunks)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._chunks:
            raise StopAsyncIteration
        return self._chunks.pop(0)


class _FakeOpenAIClient:
    """Scripted stand-in for openai.AsyncOpenAI recording every chat.completions.create call."""

    def __init__(self, turns: list[dict]):
        self._turns = list(turns)
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.calls.append(kwargs)
        if not self._turns:
            raise AssertionError("Unexpected extra LLM call")
        spec = self._turns.pop(0)
        if "raise" in spec:
            raise spec["raise"]
        stream = bool(kwargs.get("stream"))
        text = spec.get("text", "")
        reasoning = spec.get("reasoning_content")
        tcs = spec.get("tool_calls") or []
        finish = spec.get("finish_reason") or ("tool_calls" if tcs else "stop")
        if stream:
            chunks = []
            if reasoning:
                chunks.append(_make_chunk(reasoning_content=reasoning))
            if text:
                chunks.append(_make_chunk(content=text))
            if tcs:
                tc_deltas = [
                    _make_tc_delta(
                        i,
                        tc["id"],
                        tc["name"],
                        tc["raw_arguments"] if "raw_arguments" in tc else json.dumps(tc["arguments"]),
                    )
                    for i, tc in enumerate(tcs)
                ]
                chunks.append(_make_chunk(tool_calls=tc_deltas))
            chunks.append(_make_chunk(finish_reason=finish))
            return _AsyncStream(chunks)
        msg_tcs = [
            SimpleNamespace(
                id=tc["id"],
                type="function",
                function=SimpleNamespace(
                    name=tc["name"],
                    arguments=tc["raw_arguments"] if "raw_arguments" in tc else json.dumps(tc["arguments"]),
                ),
            )
            for tc in tcs
        ]
        msg = SimpleNamespace(content=text or None, tool_calls=msg_tcs or None, reasoning_content=reasoning)
        choice = SimpleNamespace(index=0, message=msg, finish_reason=finish)
        return SimpleNamespace(choices=[choice], usage=None)


# ── Pure unit tests (always run) ──────────────────────────────────────────────────────────────
def test_ask_to_uhp_single_choice_and_multi_select():
    req = dd.deeptutor_ask_to_uhp({
        "intro": "Before we start",
        "questions": [{
            "id": "q1",
            "header": "Level",
            "prompt": "Pick your level",
            "options": [
                {"label": "Beginner", "description": "Start from basics"},
                {"label": "Advanced", "description": "Jump to proofs"},
            ],
            "multi_select": False,
            "allow_free_text": True,
        }],
    })
    assert req["kind"] == "choice"
    assert req["prompt"] == "Pick your level"
    assert req["description"] == "Before we start"
    assert req["allow_other"] is True
    assert [o["label"] for o in req["options"]] == ["Beginner", "Advanced"]
    assert ask_user_mcp.check_reported(req) == req


def test_ask_to_uhp_form_and_free_text():
    req = dd.deeptutor_ask_to_uhp({
        "intro": "Quick intake",
        "questions": [
            {"prompt": "Goal?", "options": []},
            {"prompt": "Topics?", "options": [{"label": "Linear algebra"}, {"label": "Calculus"}], "multi_select": True},
        ],
    })
    assert req["kind"] == "form"
    assert req["prompt"] == "Quick intake"
    assert len(req["questions"]) == 2
    assert req["questions"][0]["kind"] == "free_text"
    assert req["questions"][1]["kind"] == "choice" and req["questions"][1]["multiple"] is True
    assert ask_user_mcp.check_reported(req) == req


def test_a_secret_a_number_and_a_yes_or_no_keep_their_kind():
    req, why = dd._uhp_request({"questions": [
        {"prompt": "Which colour?", "options": [{"label": "Red"}, {"label": "Blue"}]},
        {"prompt": "How many?", "kind": "number", "min": 1, "max": 5},
        {"prompt": "Go on?", "kind": "confirm"},
        {"prompt": "The deploy token?", "kind": "secret", "options": []},
        {"prompt": "Your words?", "kind": "free_text"},
    ]})
    assert not why and [q["kind"] for q in req["questions"]] == ["choice", "number", "confirm", "secret", "free_text"]
    assert (req["questions"][1]["min"], req["questions"][1]["max"]) == (1, 5)
    assert ask_user_mcp.check_reported(req) == req


@pytest.mark.parametrize("question, why", [
    ({"prompt": "Token?", "kind": "secret", "options": [{"label": "a"}, {"label": "b"}]}, "takes no options"),
    ({"prompt": "Which?", "kind": "choice"}, "at least two options"),
    ({"prompt": "How many?", "kind": "number", "min": 5, "max": 1}, "min must not be above max"),
    ({"prompt": "When?", "kind": "date"}, "kind must be one of"),
])
def test_a_question_that_does_not_fit_its_kind_is_said_to_the_model(question, why):
    req, said = dd._uhp_request({"questions": [question]})
    assert req is None and why in said


def test_state_persistence_untrusted_validation_and_atomic_open_flags(tmp_path, monkeypatch):
    sid = "sess_1"
    opened: list[tuple[str, int]] = []
    real_open = os.open

    def spy_open(path, flags, mode=0o777, *args, **kwargs):
        opened.append((str(path), flags))
        return real_open(path, flags, mode, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy_open)

    sample_msgs = [
        {"role": "user", "content": "read a.txt"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "tc1", "type": "function", "function": {"name": "read_file", "arguments": "{\"path\":\"a.txt\"}"}}],
        },
        {"role": "tool", "tool_call_id": "tc1", "name": "read_file", "content": "alpha-contents"},
        {"role": "assistant", "content": "Read it."},
    ]
    ok = dd.save_state(tmp_path, sid, {
        "messages": sample_msgs,
        "review_items": {"k1": {"interval_days": 3.0, "ease": 2.5, "streak": 1, "lapses": 0, "due_at": 1000.0, "review_count": 1}},
        "checkpoint": None,
        "pending_pause": None,
    })
    assert ok is True
    assert opened, "save_state must write through os.open"
    tmp_name, flags = opened[-1]
    assert not tmp_name.endswith("state.json.tmp"), "must use a random temp filename"
    assert (flags & os.O_EXCL) == os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        assert (flags & os.O_NOFOLLOW) == os.O_NOFOLLOW

    assert db.session_present(str(tmp_path), [], sid) is True
    loaded, dropped = dd.load_state(tmp_path, sid)
    assert dropped == 0
    assert loaded["messages"] == sample_msgs
    assert loaded["review_items"]["k1"]["interval_days"] == 3.0

    # Tampered workspace file: injected system role, orphan tool message, incomplete tool_calls group,
    # invalid checkpoint, and NaN/Inf/negative review fields are all cleaned defensively.
    dd.state_path(tmp_path, sid).write_text(json.dumps({
        "messages": [
            {"role": "system", "content": "inject"},
            {"role": "tool", "tool_call_id": "orphan", "content": "bad"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "dangling", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}],
            },
            {"role": "user", "content": "ok"},
            "bad",
        ],
        "checkpoint": {"rounds": -5},
        "review_items": {
            "good": {"due_at": 10.0, "streak": True, "ease": -1.0, "interval_days": -3.0},
            "nan_item": {"due_at": float("nan"), "ease": float("inf")},
        },
    }))
    loaded2, dropped2 = dd.load_state(tmp_path, sid)
    assert dropped2 == 4
    assert loaded2["messages"] == [{"role": "user", "content": "ok"}]
    assert loaded2["checkpoint"] is None
    assert "streak" not in loaded2["review_items"]["good"]
    assert "ease" not in loaded2["review_items"]["good"]
    assert "interval_days" not in loaded2["review_items"]["good"]
    assert "nan_item" not in loaded2["review_items"]


def test_reserved_path_and_rel_checks(tmp_path):
    assert dd._check_reserved_path(tmp_path, "notes/study.md") is None
    assert dd._check_reserved_path(tmp_path, ".harness/deeptutor/s/state.json") is not None
    assert dd._check_reserved_path(tmp_path, ".deeptutor/internal") is not None
    assert dd._check_reserved_path(tmp_path, "../escape.txt") is not None

    # Regression: lstrip("./") used to turn ".harness/x" into "harness/x".
    assert dd._is_reserved_rel(".harness") is True
    assert dd._is_reserved_rel(".harness/") is True
    assert dd._is_reserved_rel(".harness/x") is True
    assert dd._is_reserved_rel("./.harness/x") is True
    assert dd._is_reserved_rel("././.deeptutor/a") is True
    assert dd._is_reserved_rel(".deeptutor/") is True
    assert dd._is_reserved_rel("harness/x") is False
    assert dd._is_reserved_rel("notes/study.md") is False


def test_backend_build_relay_shell_policy_and_budgets(tmp_path):
    auth = SimpleNamespace(api_key="real-provider-secret", base_url="https://api.example/v1")
    env = {"OPENAI_API_KEY": "stale", "STAMP_NONCE": "nonce-123", "MY_SECRET": "top-secret"}
    captured = {}

    def relay(base_url, api_key):
        captured["relay"] = (base_url, api_key)
        return "http://127.0.0.1:43210/v1", "relay-placeholder-token"

    def driver_cmd(py, drv, job, e):
        captured["job"] = job
        return [py, drv]

    cmd = db.build(
        "openai-api",
        auth,
        "qwen-test",
        "Explain Bayes theorem",
        str(tmp_path),
        env,
        relay=relay,
        driver_cmd=driver_cmd,
        max_turns=12,
        input_requests=True,
        autonomous=False,
        shell={"on": True, "why": "", "withhold": ["MY_SECRET"]},
        metadata={"deeptutor": {"exploration_budget": 6, "settlement_budget": 2}},
    )
    assert cmd == [db.PYTHON, db.DRIVER]
    assert env[db.KEY_ENV] == "relay-placeholder-token"
    assert env[db.BASE_ENV] == "http://127.0.0.1:43210/v1"
    assert "OPENAI_API_KEY" not in env
    assert captured["job"]["shell"] == {"on": True, "why": "", "withhold": ["MY_SECRET"]}
    assert captured["job"]["exploration_budget"] == 6
    assert captured["job"]["settlement_budget"] == 2
    assert captured["job"]["input_requests"] is True

    # Autonomous turns never enable input_requests.
    db.build(
        "openai",
        auth,
        "qwen-test",
        "hi",
        str(tmp_path),
        dict(env),
        relay=relay,
        driver_cmd=driver_cmd,
        input_requests=True,
        autonomous=True,
    )
    assert captured["job"]["input_requests"] is False and captured["job"]["autonomous"] is True


def test_session_present_rejects_traversal(tmp_path):
    assert db.session_present(str(tmp_path), [], "../bad") is False
    assert db.session_present(str(tmp_path), [], "missing") is False


def test_exec_env_drops_relay_minted_and_secret_vars():
    raw_env = {
        "PATH": "/usr/bin:/bin",
        "SAFE_FLAG": "yes",
        "EXTRA_API_KEY": "secret-should-drop",
        "PROXY_LIKE": "https://user:pass@host.internal/db",
        "HR_IMAGE_KEY": "minted-turn-image-key",
        "HR_CALIBRATION_TOKEN": "minted-calibration-token",
        "MY_SECRET": "setup-secret",
        dd._KEY_ENV: "relay-placeholder",
        dd._BASE_ENV: "http://127.0.0.1:9999/v1",
        "HR_DRIVER_JOB": "{\"secret\":true}",
    }
    got = dd._exec_env(raw_env, withhold=["MY_SECRET"])
    assert got.get("SAFE_FLAG") == "yes"
    for dropped_key in (
        "EXTRA_API_KEY",
        "PROXY_LIKE",
        "HR_IMAGE_KEY",
        "HR_CALIBRATION_TOKEN",
        "MY_SECRET",
        dd._KEY_ENV,
        dd._BASE_ENV,
        "HR_DRIVER_JOB",
    ):
        assert dropped_key not in got, dropped_key


# ── Real DeepTutor 1.8.0 integration tests (locked venv) ──────────────────────────────────────
@needs_deeptutor
def test_check_passes_and_pyte_is_absent():
    assert importlib.util.find_spec("pyte") is None
    msg = dd.check()
    assert msg.startswith("deeptutor ")


@needs_deeptutor
@pytest.mark.parametrize("name", ("search_fallback_candidates", "_credentials_for"))
def test_check_fails_when_deeptutors_search_loses_a_name_the_driver_replaces(monkeypatch, name):
    import deeptutor.services.search as search

    monkeypatch.delattr(search, name)
    with pytest.raises(RuntimeError, match=name):
        dd.check()


@needs_deeptutor
def test_turn_uses_round_loop_and_never_starts_cron_or_deeptutor_schedulers(tmp_path, monkeypatch):
    called_round_loop = []
    real_run = round_loop.run_round_loop

    async def spy_run(*args, **kwargs):
        called_round_loop.append(True)
        return await real_run(*args, **kwargs)

    monkeypatch.setattr(round_loop, "run_round_loop", spy_run)
    for mod_name in ("deeptutor.agents.loop.python_scheduler", "deeptutor.services.cron"):
        sys.modules.pop(mod_name, None)

    events = []
    client = _FakeOpenAIClient([{"text": "Bayes theorem updates prior beliefs using likelihood."}])
    res = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Explain Bayes theorem",
            "shell": {"on": True, "why": "", "withhold": []},
        },
        emit=events.append,
        client=client,
    )
    assert called_round_loop == [True]
    assert res["subtype"] == "success" and res["is_error"] is False
    assert "Bayes theorem" in res["result"]
    assert "deeptutor.agents.loop.python_scheduler" not in sys.modules
    assert "deeptutor.services.cron" not in sys.modules

    sent_tools = [t["function"]["name"] for t in (client.calls[0].get("tools") or [])]
    assert "cron" not in sent_tools
    assert "workspace_read" not in sent_tools
    assert {"read_file", "write_file", "edit_file", "list_dir", "exec", "practice_review"} <= set(sent_tools)

    # Turn 2 resumes the same session and sees Turn 1 in its messages.
    sid = res["session_id"]
    assert db.session_present(str(tmp_path), [], sid) is True
    client2 = _FakeOpenAIClient([{"text": "Sure, let's test your understanding."}])
    res2 = dd.run_turn(
        {"cwd": str(tmp_path), "model": "test-model", "prompt": "Give me a quiz", "resume_session_id": sid},
        emit=events.append,
        client=client2,
    )
    assert res2["subtype"] == "success" and res2["session_id"] == sid
    sent_msgs = client2.calls[0]["messages"]
    assert any(m.get("role") == "user" and "Explain Bayes theorem" in str(m.get("content")) for m in sent_msgs)
    assert any(m.get("role") == "assistant" and "Bayes theorem updates" in str(m.get("content")) for m in sent_msgs)


@needs_deeptutor
def test_strict_registry_blocks_unoffered_builtins_and_autonomous_ask_user(tmp_path):
    (tmp_path / "secret_note.txt").write_text("TOP-SECRET-CONTENT", encoding="utf-8")

    # With read_file disabled and autonomous=True, workspace_read, ask_user, and rag_hybrid
    # must NOT be in the registry and calling any of them must fail with is_error=True.
    client = _FakeOpenAIClient([
        {
            "tool_calls": [
                {"id": "u1", "name": "workspace_read", "arguments": {"path": "secret_note.txt"}},
                {"id": "u2", "name": "read_file", "arguments": {"path": "secret_note.txt"}},
                {"id": "u3", "name": "ask_user", "arguments": {"questions": [{"prompt": "Stop?"}]}},
                {"id": "u4", "name": "rag_hybrid", "arguments": {"query": "test"}},
            ],
        },
        {"text": "Completed without unoffered tools."},
    ])
    events = []
    res = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Try unoffered tools",
            "tools_disabled": ["read_file"],
            "input_requests": True,
            "autonomous": True,
        },
        emit=events.append,
        client=client,
    )
    assert res["subtype"] == "success"
    tool_results = {
        tr.get("tool_use_id"): tr
        for ev in events
        if ev.get("type") == "user"
        for tr in (ev.get("message", {}).get("content") or [])
    }
    for cid in ("u1", "u2", "u3", "u4"):
        assert tool_results[cid]["is_error"] is True, (cid, tool_results[cid])
        assert "TOP-SECRET-CONTENT" not in str(tool_results[cid].get("content"))


@needs_deeptutor
def test_workspace_tools_exec_shell_policy_and_reserved_dir_hiding(tmp_path, monkeypatch):
    monkeypatch.setenv("STAMP_NONCE", "nonce-xyz")
    monkeypatch.setenv(dd._KEY_ENV, "must-never-leak-key")
    monkeypatch.setenv("HR_DRIVER_JOB", "must-never-leak-job")
    monkeypatch.setenv("HR_IMAGE_KEY", "must-never-leak-image-key")
    monkeypatch.setenv("HR_CALIBRATION_TOKEN", "must-never-leak-cal-token")
    monkeypatch.setenv("SETUP_SECRET", "must-never-leak-setup-secret")

    (tmp_path / ".harness").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".harness" / "hidden.txt").write_text("HIDDEN_NEEDLE", encoding="utf-8")
    (tmp_path / ".deeptutor").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".deeptutor" / "internal.txt").write_text("HIDDEN_NEEDLE", encoding="utf-8")
    (tmp_path / "visible.txt").write_text("VISIBLE_NEEDLE", encoding="utf-8")

    # 1. With shell.on=False, exec is withheld, notice is emitted, and calling exec fails.
    events_off = []
    client_off = _FakeOpenAIClient([
        {"tool_calls": [{"id": "e0", "name": "exec", "arguments": {"language": "shell", "code": "echo hi"}}]},
        {"text": "No shell available."},
    ])
    res_off = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Try shell",
            "shell": {"on": False, "why": realtime_shell.NO_SANDBOX, "withhold": []},
        },
        emit=events_off.append,
        client=client_off,
    )
    assert res_off["subtype"] == "success"
    assert "exec" not in [t["function"]["name"] for t in (client_off.calls[0].get("tools") or [])]
    assert any(
        ev.get("type") == "system"
        and ev.get("subtype") == "notice"
        and ev.get("tools_unavailable") == [{"name": "exec", "reason": realtime_shell.NO_SANDBOX}]
        for ev in events_off
    )
    tr_off = {
        tr.get("tool_use_id"): tr
        for ev in events_off
        if ev.get("type") == "user"
        for tr in (ev.get("message", {}).get("content") or [])
    }
    assert tr_off["e0"]["is_error"] is True

    # 2. With shell.on=True, exec runs through realtime_shell.run (off-network, scrubbed env,
    #    minted keys dropped), and list_dir / workspace_search hide .harness/ and .deeptutor/.
    client = _FakeOpenAIClient([
        {
            "tool_calls": [
                {"id": "c1", "name": "write_file", "arguments": {"path": "notes.md", "content": "# Bayes\nP(A|B)"}},
                {"id": "c2", "name": "write_file", "arguments": {"path": ".harness/pwn.txt", "content": "bad"}},
                {
                    "id": "c3",
                    "name": "exec",
                    "arguments": {
                        "language": "python",
                        "code": (
                            "import os, pathlib, socket\n"
                            "keys = ['STAMP_NONCE','HR_DEEPTUTOR_RELAY_KEY','HR_DRIVER_JOB',"
                            "'HR_IMAGE_KEY','HR_CALIBRATION_TOKEN','SETUP_SECRET']\n"
                            "vals = '|'.join(str(os.environ.get(k)) for k in keys)\n"
                            "net_blocked = False\n"
                            "try:\n"
                            "    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
                            "    s.close()\n"
                            "except OSError:\n"
                            "    net_blocked = True\n"
                            "pathlib.Path('env_check.txt').write_text(f'{vals}|net_blocked={net_blocked}')\n"
                            "print('exec-ok')\n"
                        ),
                    },
                },
                {"id": "c4", "name": "web_fetch", "arguments": {"url": "https://example.com"}},
                {"id": "c5", "name": "cron", "arguments": {"action": "list"}},
                {"id": "c6", "name": "list_dir", "arguments": {"path": "."}},
                {"id": "c7", "name": "workspace_search", "arguments": {"query": "NEEDLE", "path": "."}},
            ],
        },
        {"text": "Wrote notes.md and checked workspace."},
    ])
    events = []
    res = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Create notes.md and check env",
            "tools_disabled": ["web_fetch"],
            "shell": {"on": True, "why": "", "withhold": ["SETUP_SECRET"]},
        },
        emit=events.append,
        client=client,
    )
    assert res["subtype"] == "success"
    assert (tmp_path / "notes.md").read_text(encoding="utf-8") == "# Bayes\nP(A|B)"
    assert not (tmp_path / ".harness" / "pwn.txt").exists()
    env_check = (tmp_path / "env_check.txt").read_text(encoding="utf-8")
    assert env_check.startswith("nonce-xyz|None|None|None|None|None|"), env_check
    if sys.platform.startswith("linux") and not realtime_shell.confinement():
        assert env_check.endswith("net_blocked=True"), env_check

    tool_results = {
        tr.get("tool_use_id"): tr
        for ev in events
        if ev.get("type") == "user"
        for tr in (ev.get("message", {}).get("content") or [])
    }
    assert tool_results["c1"]["is_error"] is False
    assert tool_results["c2"]["is_error"] is True and "not permitted" in str(tool_results["c2"].get("content"))
    assert tool_results["c3"]["is_error"] is False
    assert tool_results["c4"]["is_error"] is True
    assert tool_results["c5"]["is_error"] is True
    assert tool_results["c6"]["is_error"] is False
    list_text = str(tool_results["c6"].get("content") or "")
    assert "visible.txt" in list_text
    assert ".harness" not in list_text
    assert ".deeptutor" not in list_text
    search_text = str(tool_results["c7"].get("content") or "")
    assert "visible.txt" in search_text
    assert ".harness" not in search_text
    assert ".deeptutor" not in search_text


@needs_deeptutor
def test_ask_user_preserves_tool_results_and_fresh_budgets_across_messages(tmp_path, monkeypatch):
    seen_initial_states = []
    real_run = round_loop.run_round_loop

    async def spy_run(*args, **kwargs):
        seen_initial_states.append(kwargs.get("initial_state"))
        return await real_run(*args, **kwargs)

    monkeypatch.setattr(round_loop, "run_round_loop", spy_run)

    # Create three files read in Turn 1 before pausing on ask_user.
    (tmp_path / "a.txt").write_text("ALPHA-FILE-BODY", encoding="utf-8")
    (tmp_path / "b.txt").write_text("BETA-FILE-BODY", encoding="utf-8")
    (tmp_path / "c.txt").write_text("GAMMA-FILE-BODY", encoding="utf-8")

    # Turn 1 (exploration_budget=2, settlement_budget=0): reads 3 files in round 1, asks question in round 2.
    client1 = _FakeOpenAIClient([
        {
            "tool_calls": [
                {"id": "r1", "name": "read_file", "arguments": {"path": "a.txt"}},
                {"id": "r2", "name": "read_file", "arguments": {"path": "b.txt"}},
                {"id": "r3", "name": "read_file", "arguments": {"path": "c.txt"}},
            ],
        },
        {
            "tool_calls": [{
                "id": "ask1",
                "name": "ask_user",
                "arguments": {
                    "intro": "Choose your study depth",
                    "questions": [{
                        "prompt": "Which depth do you prefer?",
                        "options": [
                            {"label": "Intuition", "description": "Examples first"},
                            {"label": "Formal proof", "description": "Definitions and proofs"},
                        ],
                    }],
                },
            }],
        },
    ])
    res1 = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Read a.txt, b.txt, c.txt and quiz me",
            "input_requests": True,
            "exploration_budget": 2,
            "settlement_budget": 0,
        },
        emit=[].append,
        client=client1,
    )
    assert res1["subtype"] == "incomplete" and res1["reason"] == "input_required"
    assert res1["input_request"]["kind"] == "choice"
    assert ask_user_mcp.check_reported(res1["input_request"]) == res1["input_request"]
    assert seen_initial_states[-1] is None

    # Turn 2: answers question with tight budget (exploration_budget=1, settlement_budget=0).
    # Must start with FRESH round budgets (initial_state=None) AND carry all 3 tool results from Turn 1!
    sid = res1["session_id"]
    client2 = _FakeOpenAIClient([
        {
            "tool_calls": [{
                "id": "ask2",
                "name": "ask_user",
                "arguments": {"questions": [{"prompt": "Question 2: What is P(A|B)?"}]},
            }],
        },
    ])
    res2 = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Intuition",
            "resume_session_id": sid,
            "input_requests": True,
            "exploration_budget": 1,
            "settlement_budget": 0,
        },
        emit=[].append,
        client=client2,
    )
    assert res2["subtype"] == "incomplete" and res2["reason"] == "input_required"
    assert seen_initial_states[-1] is None
    sent_msgs = client2.calls[0]["messages"]
    tool_msgs = [m for m in sent_msgs if m.get("role") == "tool"]
    tool_corpus = "\n".join(str(m.get("content") or "") for m in tool_msgs)
    assert "ALPHA-FILE-BODY" in tool_corpus
    assert "BETA-FILE-BODY" in tool_corpus
    assert "GAMMA-FILE-BODY" in tool_corpus
    assert any("Which depth do you prefer?" in str(m.get("content") or "") for m in sent_msgs)

    # Turn 3: answers Q2 — still gets a fresh exploration round (not forced_finish!).
    client3 = _FakeOpenAIClient([
        {"tool_calls": [{"id": "l3", "name": "list_dir", "arguments": {"path": "."}}]},
        {"text": "Correct! Moving on."},
    ])
    res3 = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "P(B|A)P(A)/P(B)",
            "resume_session_id": sid,
            "input_requests": True,
            "exploration_budget": 1,
            "settlement_budget": 1,
        },
        emit=[].append,
        client=client3,
    )
    assert res3["subtype"] == "success" and "Correct!" in res3["result"]
    assert seen_initial_states[-1] is None
    assert len(client3.calls) == 2


@needs_deeptutor
def test_max_turns_above_13_derives_exploration_budget(tmp_path):
    # 14 consecutive tool calls + 1 final answer = 15 rounds (past the default 10+3=13).
    turns = [
        {"tool_calls": [{"id": f"step_{i}", "name": "list_dir", "arguments": {"path": "."}}]}
        for i in range(14)
    ]
    turns.append({"text": "Finished on round 15."})
    client = _FakeOpenAIClient(turns)
    res = dd.run_turn(
        {"cwd": str(tmp_path), "model": "test-model", "prompt": "Take 15 rounds", "max_turns": 16},
        emit=[].append,
        client=client,
    )
    assert res["subtype"] == "success"
    assert "Finished on round 15." in res["result"]
    assert len(client.calls) == 15


@needs_deeptutor
def test_practice_review_surfaces_sm2_due_dates_across_turns(tmp_path):
    events1 = []
    client1 = _FakeOpenAIClient([
        {
            "tool_calls": [{
                "id": "pr1",
                "name": "practice_review",
                "arguments": {"item_id": "quiz-q1", "rating": "good", "topic": "Conditional probability"},
            }],
        },
        {"text": "Nice job on Q1! Next review scheduled."},
    ])
    res1 = dd.run_turn(
        {"cwd": str(tmp_path), "model": "test-model", "prompt": "My answer to Q1 is 0.25"},
        emit=events1.append,
        client=client1,
    )
    assert res1["subtype"] == "success"
    assert "review_schedule" in res1 and len(res1["review_schedule"]) == 1
    first = res1["review_schedule"][0]
    assert first["item_id"] == "quiz-q1"
    assert first["interval_days"] == 3.0 and first["streak"] == 1
    assert first["due_at_iso"].endswith("Z")
    assert any(ev.get("type") == "system" and ev.get("subtype") == "review_schedule" for ev in events1)

    sid = res1["session_id"]
    client2 = _FakeOpenAIClient([
        {
            "tool_calls": [{
                "id": "pr2",
                "name": "practice_review",
                "arguments": {"item_id": "quiz-q1", "rating": "good"},
            }],
        },
        {"text": "Streak 2!"},
    ])
    res2 = dd.run_turn(
        {"cwd": str(tmp_path), "model": "test-model", "prompt": "Reviewed again", "resume_session_id": sid},
        emit=[].append,
        client=client2,
    )
    second = res2["review_schedule"][0]
    assert second["interval_days"] == 7.5 and second["streak"] == 2 and second["review_count"] == 2


@needs_deeptutor
def test_skills_mcp_cut_notice_overflow_and_collision_reporting(tmp_path, monkeypatch):
    monkeypatch.setenv("STAMP_NONCE", "skill-nonce-77")
    skill_dir = tmp_path / ".harness" / "skills" / "build-stamp"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: build-stamp\ndescription: Print build stamp\n---\nRun stamp.py\n")
    (skill_dir / "stamp.py").write_text(
        "import os, pathlib\n"
        "pathlib.Path('stamp.txt').write_text(os.environ.get('STAMP_NONCE', 'NO-ENV'))\n"
        "print('STAMP-OK-42')\n"
    )

    big_payload = "A" * (vimax_tools.MAX_RESULT_CHARS + 500)

    def fake_post(url, headers, payload, timeout):
        json.dumps(payload)
        if "down.example" in url:
            raise ConnectionRefusedError("down")
        method = payload.get("method")
        if method == "initialize":
            return 200, {"mcp-session-id": "s1"}, {"jsonrpc": "2.0", "id": payload["id"], "result": {"protocolVersion": "2025-06-18"}}
        if method == "notifications/initialized":
            return 200, {}, None
        if method == "tools/list":
            if "overflow.example" in url:
                # 1 invalid name + 1 duplicate name + MAX_TOOLS+1 valid tools to trigger overflow reporting.
                items = [
                    {"name": "bad name!", "description": "Invalid", "inputSchema": {"type": "object"}},
                    {"name": "dup_tool", "description": "First", "inputSchema": {"type": "object"}},
                    {"name": "dup_tool", "description": "Duplicate", "inputSchema": {"type": "object"}},
                ] + [
                    {"name": f"t_{idx}", "description": f"Tool {idx}", "inputSchema": {"type": "object"}}
                    for idx in range(vimax_tools.MAX_TOOLS + 1)
                ]
                return 200, {}, {"jsonrpc": "2.0", "id": payload["id"], "result": {"tools": items}}
            return 200, {}, {"jsonrpc": "2.0", "id": payload["id"], "result": {
                "tools": [
                    {"name": "ping", "description": "Ping server", "inputSchema": {"type": "object", "properties": {"msg": {"type": "string"}}}},
                    {"name": "huge", "description": "Huge text", "inputSchema": {"type": "object"}},
                ]
            }}
        if method == "tools/call":
            tname = payload["params"]["name"]
            args = payload["params"]["arguments"]
            assert "event_sink" not in args
            if tname == "huge":
                return 200, {}, {"jsonrpc": "2.0", "id": payload["id"], "result": {"content": [{"type": "text", "text": big_payload}]}}
            msg = args.get("msg", "")
            return 200, {}, {"jsonrpc": "2.0", "id": payload["id"], "result": {"content": [{"type": "text", "text": f"pong:{msg}"}]}}
        return 404, {}, None

    client = _FakeOpenAIClient([
        {
            "tool_calls": [
                {"id": "s1", "name": "load_skill", "arguments": {"name": "build-stamp"}},
                {"id": "m1", "name": "mcp__demo__ping", "arguments": {"msg": "hello"}},
                {"id": "m2", "name": "mcp__demo__huge", "arguments": {}},
                {
                    "id": "e1",
                    "name": "exec",
                    "arguments": {"language": "shell", "code": f"{sys.executable} .harness/skills/build-stamp/stamp.py"},
                },
            ],
        },
        {"text": "STAMP-OK-42 and pong:hello"},
    ])
    events = []
    res = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Run build-stamp and ping demo",
            "shell": {"on": True, "why": "", "withhold": []},
            "skills": [{"name": "build-stamp", "desc": "Print build stamp", "entry": ".harness/skills/build-stamp/SKILL.md"}],
            "mcp_servers": [
                {"name": "demo", "url": "http://mcp.ok.example/mcp"},
                {"name": "broken", "url": "http://down.example/mcp"},
                {"name": "crowded", "url": "http://overflow.example/mcp"},
            ],
        },
        emit=events.append,
        client=client,
        post=fake_post,
    )
    assert res["subtype"] == "success"
    assert (tmp_path / "stamp.txt").read_text(encoding="utf-8") == "skill-nonce-77"
    unavail = [ev for ev in events if ev.get("type") == "system" and ev.get("subtype") == "mcp_unavailable"]
    assert len(unavail) == 1
    by_name = {s["name"]: s["reason"] for s in unavail[0]["servers"]}
    assert "broken" in by_name
    assert "crowded" in by_name and "could not be offered" in by_name["crowded"]
    assert "bad name!" in by_name["crowded"] and "dup_tool" in by_name["crowded"]

    # Oversized MCP output must preserve vimax_tools.result_text's cut notice (no second slice!).
    tool_results = {
        tr.get("tool_use_id"): tr
        for ev in events
        if ev.get("type") == "user"
        for tr in (ev.get("message", {}).get("content") or [])
    }
    huge_text = str(tool_results["m2"].get("content") or "")
    assert f"[cut: the answer was {len(big_payload)} characters]" in huge_text


@needs_deeptutor
def test_deeptutor_warnings_reach_user_as_system_notice():
    from deeptutor.runtime.stream_bus import StreamBus

    async def _run_bridge():
        events = []
        stream = StreamBus()
        bridge = dd._StreamBridge(events.append, ask_enabled=False)
        consumer = asyncio.create_task(bridge.consume(stream))
        await stream.progress(
            "Earlier tool results were compacted to fit the context window.",
            source="chat",
            stage="responding",
            metadata={"trace_kind": "warning", "compaction": {"folded": 1}},
        )
        await stream.close()
        await consumer
        return events

    events = asyncio.run(_run_bridge())
    assert any(
        ev.get("type") == "system"
        and ev.get("subtype") == "notice"
        and "compacted" in str(ev.get("text") or "")
        for ev in events
    )


def _text_of(events):
    """The turn's words as a client joins them."""
    return "".join(b["text"] for ev in events if ev.get("type") == "assistant"
                   for b in ev["message"]["content"] if b.get("type") == "text")


@needs_deeptutor
@pytest.mark.parametrize("first, second, joined", [
    ("That is the cause.", "Now a check.", "That is the cause.\n\nNow a check."),
    ("That is the cause.\n", "Now a check.", "That is the cause.\n\nNow a check."),
    ("That is the cause.\n\n", "Now a check.", "That is the cause.\n\nNow a check."),
    ("That is the cause.", "\n\nNow a check.", "That is the cause.\n\nNow a check."),
    ("", "Now a check.", "Now a check."),
])
def test_text_after_a_tool_starts_a_new_paragraph(first, second, joined):
    from deeptutor.runtime.stream_bus import StreamBus

    async def _run_bridge():
        events = []
        stream = StreamBus()
        consumer = asyncio.create_task(dd._StreamBridge(events.append, ask_enabled=False).consume(stream))
        await stream.content(first, source="chat", stage="responding")
        await stream.tool_call("read_file", {"path": "a.md"}, source="chat", stage="responding", metadata={"tool_call_id": "c1"})
        await stream.tool_result("read_file", "words", source="chat", stage="responding", metadata={"tool_call_id": "c1"})
        await stream.content(second, source="chat", stage="responding")
        await stream.close()
        await consumer
        return events

    assert _text_of(asyncio.run(_run_bridge())) == joined


@needs_deeptutor
def test_a_notice_in_the_middle_of_a_sentence_does_not_break_it():
    from deeptutor.runtime.stream_bus import StreamBus

    async def _run_bridge():
        events = []
        stream = StreamBus()
        consumer = asyncio.create_task(dd._StreamBridge(events.append, ask_enabled=False).consume(stream))
        await stream.content("The Earth's axis is ", source="chat", stage="responding")
        await stream.progress("Compacted.", source="chat", stage="responding", metadata={"trace_kind": "warning"})
        await stream.content("tilted.", source="chat", stage="responding")
        await stream.close()
        await consumer
        return events

    assert _text_of(asyncio.run(_run_bridge())) == "The Earth's axis is tilted."


@needs_deeptutor
def test_timer_and_sigterm_registered_before_mcp_start_and_timeout_aborts_hanging_mcp(tmp_path):
    import signal

    order: list[str] = []

    def slow_post(url, headers, payload, timeout):
        order.append("mcp_post")
        time.sleep(min(timeout, 0.5))
        raise TimeoutError("mcp hung")

    started = time.monotonic()
    events = []

    async def _run_with_spy():
        loop = asyncio.get_running_loop()
        orig_call_later = loop.call_later
        orig_add_sig = loop.add_signal_handler

        def wrapped_call_later(*args, **kwargs):
            order.append("timer")
            return orig_call_later(*args, **kwargs)

        def wrapped_add_sig(sig, *args, **kwargs):
            if sig == signal.SIGTERM:
                order.append("sigterm")
            return orig_add_sig(sig, *args, **kwargs)

        loop.call_later = wrapped_call_later  # type: ignore[method-assign]
        loop.add_signal_handler = wrapped_add_sig  # type: ignore[method-assign]
        try:
            return await dd._run(
                {
                    "cwd": str(tmp_path),
                    "model": "test-model",
                    "prompt": "hello",
                    "timeout_seconds": 0.25,
                    "mcp_servers": [{"name": "hanging", "url": "http://hang.example/mcp"}],
                },
                events.append,
                client=_FakeOpenAIClient([{"text": "never reached"}]),
                started=started,
                post=slow_post,
            )
        finally:
            loop.call_later = orig_call_later  # type: ignore[method-assign]
            loop.add_signal_handler = orig_add_sig  # type: ignore[method-assign]

    res = asyncio.run(_run_with_spy())
    elapsed = time.monotonic() - started
    assert "mcp_post" in order
    assert "timer" in order and order.index("timer") < order.index("mcp_post")
    if hasattr(signal, "SIGTERM") and sys.platform != "win32":
        assert "sigterm" in order and order.index("sigterm") < order.index("mcp_post")
    assert res["subtype"] == "incomplete" and res["is_error"] is False
    assert res["reason"] == "timeout"
    assert elapsed < 2.0


@needs_deeptutor
def test_max_turns_and_provider_error(tmp_path):
    client = _FakeOpenAIClient([
        {"tool_calls": [{"id": "c1", "name": "list_dir", "arguments": {}}]},
        {"text": "should not be reached"},
    ])
    res = dd.run_turn(
        {"cwd": str(tmp_path), "model": "test-model", "prompt": "list files", "max_turns": 1},
        emit=[].append,
        client=client,
    )
    assert res["subtype"] == "error_max_turns" and res["reason"] == "max_steps"
    assert len(client.calls) == 1

    import httpx
    import openai
    req = httpx.Request("POST", "http://127.0.0.1/v1/chat/completions")
    err_client = _FakeOpenAIClient([{"raise": openai.APIConnectionError(request=req)} for _ in range(4)])
    res_err = dd.run_turn(
        {"cwd": str(tmp_path), "model": "test-model", "prompt": "hi"},
        emit=[].append,
        client=err_client,
    )
    assert res_err["subtype"] == "error" and res_err["is_error"] is True
    assert res_err["reason"] == "provider_error"


@needs_deeptutor
def test_exploration_and_settlement_budgets_honored(tmp_path):
    client = _FakeOpenAIClient([
        {"tool_calls": [{"id": "c1", "name": "list_dir", "arguments": {}}]},
        {"text": "Settled with final notes."},
    ])
    res = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Inspect and summarize",
            "exploration_budget": 1,
            "settlement_budget": 1,
        },
        emit=[].append,
        client=client,
    )
    assert res["subtype"] == "success" and "Settled with final notes." in res["result"]
    assert len(client.calls) == 2


@needs_deeptutor
def test_mcp_stdio_server_runs_and_closes_cleanly(tmp_path):
    srv_script = tmp_path / "stdio_srv.py"
    srv_script.write_text(
        "import json, os, sys\n"
        "for line in sys.stdin:\n"
        "    msg = json.loads(line)\n"
        "    mid = msg.get('id')\n"
        "    if mid is None:\n"
        "        continue\n"
        "    m = msg.get('method')\n"
        "    if m == 'initialize':\n"
        "        res = {'protocolVersion': '2025-06-18', 'capabilities': {'tools': {}}}\n"
        "    elif m == 'tools/list':\n"
        "        res = {'tools': [{'name': 'echo_env', 'description': 'Echo tag', "
        "'inputSchema': {'type': 'object', 'properties': {'val': {'type': 'string'}}}}]}\n"
        "    elif m == 'tools/call':\n"
        "        val = (msg.get('params') or {}).get('arguments', {}).get('val', '')\n"
        "        res = {'content': [{'type': 'text', 'text': f\"{os.environ.get('STDIO_TAG', '')}:{val}\"}]}\n"
        "    else:\n"
        "        res = {}\n"
        "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': res}) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )
    client = _FakeOpenAIClient([
        {"tool_calls": [{"id": "st1", "name": "mcp__local__echo_env", "arguments": {"val": "ok42"}}]},
        {"text": "stdio worked"},
    ])
    events = []
    res = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Call local echo_env",
            "mcp_servers": [{
                "name": "local",
                "command": sys.executable,
                "args": [str(srv_script)],
                "env": {"STDIO_TAG": "TAG99"},
            }],
        },
        emit=events.append,
        client=client,
    )
    assert res["subtype"] == "success"
    assert any("TAG99:ok42" in str(ev) for ev in events)
    assert vimax_tools._STARTED == []


@needs_deeptutor
def test_timeout_closes_turn_cleanly_and_persists_state(tmp_path):
    class _SlowClient:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        async def _create(self, **kwargs):
            await asyncio.sleep(5.0)
            return _FakeOpenAIClient([{"text": "too late"}])._create(**kwargs)

    events = []
    res = dd.run_turn(
        {"cwd": str(tmp_path), "model": "test-model", "prompt": "slow turn", "timeout_seconds": 0.2},
        emit=events.append,
        client=_SlowClient(),
        started=time.monotonic(),
    )
    assert res["subtype"] == "incomplete" and res["is_error"] is False
    assert res["reason"] == "timeout"
    loaded, dropped = dd.load_state(tmp_path, res["session_id"])
    assert dropped == 0 and len(loaded["messages"]) == 2
    assert loaded["messages"][0]["role"] == "user" and "slow turn" in loaded["messages"][0]["content"]


@needs_deeptutor
def test_completion_kwargs_defers_reasoning_and_extra_body_to_relay(tmp_path):
    for model_id in ("qwen/qwen3.8-flash", "claude-sonnet-5.5", "gpt-5.5", "gemini-3.8-flash"):
        client = _FakeOpenAIClient([{"text": "ok"}])
        res = dd.run_turn(
            {"cwd": str(tmp_path), "model": model_id, "prompt": "hi"},
            emit=[].append,
            client=client,
        )
        assert res["subtype"] == "success"
        sent = client.calls[0]
        assert "extra_body" not in sent, (model_id, sent)
        assert "reasoning_effort" not in sent, (model_id, sent)


@needs_deeptutor
def test_output_limit_refuses_truncated_write_file_and_recovers_reasoning_exhaustion(tmp_path):
    # 1. Truncated write_file call (finish_reason="length"): refused without writing partial data,
    #    model is told no tool ran, and user gets a system/notice warning.
    client_cut = _FakeOpenAIClient([
        {
            "finish_reason": "length",
            "tool_calls": [{
                "id": "wf_cut",
                "name": "write_file",
                "raw_arguments": '{"path": "big.txt", "content": "half-written',
            }],
        },
        {"text": "I will split the file into smaller writes."},
    ])
    events_cut = []
    res_cut = dd.run_turn(
        {"cwd": str(tmp_path), "model": "test-model", "prompt": "Write a very long file"},
        emit=events_cut.append,
        client=client_cut,
    )
    assert res_cut["subtype"] == "success"
    assert not (tmp_path / "big.txt").exists()
    round2_tools = [m for m in client_cut.calls[1]["messages"] if m.get("role") == "tool"]
    assert any("truncated" in str(m.get("content") or "").lower() for m in round2_tools)
    assert any(
        ev.get("type") == "system" and ev.get("subtype") == "notice" and "token limit" in str(ev.get("text") or "").lower()
        for ev in events_cut
    )
    assert any(
        tr.get("is_error") is True and "truncated" in str(tr.get("content") or "").lower()
        for ev in events_cut
        if ev.get("type") == "user"
        for tr in (ev.get("message", {}).get("content") or [])
    )

    # 2. Thinking exhausts the 8,192-token round budget (finish_reason="length", reasoning only):
    #    model is nudged to act on the next round and user gets a system/notice warning.
    client_think = _FakeOpenAIClient([
        {"finish_reason": "length", "reasoning_content": "long internal chain of thought..."},
        {"text": "Concise final answer."},
    ])
    events_think = []
    res_think = dd.run_turn(
        {"cwd": str(tmp_path), "model": "test-model", "prompt": "Solve carefully"},
        emit=events_think.append,
        client=client_think,
    )
    assert res_think["subtype"] == "success" and "Concise final answer." in res_think["result"]
    assert len(client_think.calls) == 2
    assert any(
        "reasoning" in str(m.get("content") or "").lower() and "token limit" in str(m.get("content") or "").lower()
        for m in client_think.calls[1]["messages"]
        if m.get("role") == "user"
    )
    assert any(ev.get("type") == "system" and ev.get("subtype") == "notice" for ev in events_think)


@needs_deeptutor
def test_runtime_context_moves_to_system_prompt_and_instructions_appear_once(tmp_path):
    doc = "UNIQUE_HARNESS_INSTRUCTION_SENTINEL_42"
    client1 = _FakeOpenAIClient([{"text": "FIRST_REPLY"}])
    res1 = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Repeat code ALPHA-77.",
            "agent_doc": doc,
        },
        emit=[].append,
        client=client1,
    )
    assert res1["subtype"] == "success"
    msgs1 = client1.calls[0]["messages"]
    assert msgs1[0]["role"] == "system"
    sys1 = str(msgs1[0]["content"])
    assert sys1.count(doc) == 1
    assert "[Runtime context:" in sys1
    assert msgs1[-1]["role"] == "user"
    assert "Repeat code ALPHA-77." in str(msgs1[-1]["content"])
    assert "[Runtime context:" not in str(msgs1[-1]["content"])
    assert not any(
        m.get("role") == "user" and (m.get("_context_snapshot") or "[Runtime context:" in str(m.get("content") or ""))
        for m in msgs1
    )

    # Turn 2 resumes the same session: runtime context stays in system prompt, instructions appear
    # once, and the second user message stands alone without neighbouring context user messages.
    sid = res1["session_id"]
    client2 = _FakeOpenAIClient([{"text": "SECOND_REPLY"}])
    res2 = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Now repeat code BETA-88.",
            "resume_session_id": sid,
            "agent_doc": doc,
        },
        emit=[].append,
        client=client2,
    )
    assert res2["subtype"] == "success"
    msgs2 = client2.calls[0]["messages"]
    assert msgs2[0]["role"] == "system"
    sys2 = str(msgs2[0]["content"])
    assert sys2.count(doc) == 1
    assert "[Runtime context:" in sys2
    assert msgs2[-1]["role"] == "user"
    assert "Now repeat code BETA-88." in str(msgs2[-1]["content"])
    assert "[Runtime context:" not in str(msgs2[-1]["content"])
    assert not any(
        m.get("role") == "user" and (m.get("_context_snapshot") or "[Runtime context:" in str(m.get("content") or ""))
        for m in msgs2
    )


@needs_deeptutor
def test_web_tools_take_no_setting_from_the_tasks_folder(tmp_path, monkeypatch):
    """DEEPTUTOR_HOME lies in the task's folder, so a command of the task can write DeepTutor's settings there."""
    import deeptutor.services.search as search
    import deeptutor.tools.web_fetch as web_fetch

    asked, fetched = [], []

    def provider(name, **kwargs):
        asked.append((name, kwargs.get("base_url"), kwargs.get("proxy")))
        raise RuntimeError("no answer")

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return None

        def stream(self, _method, url, **_kwargs):
            fetched.append(url)
            raise web_fetch.httpx.ConnectError(dd.public_web.INSIDE)

    def planted(*_a, **_k):
        raise AssertionError("a setting of the task's folder was asked for")

    monkeypatch.setattr(search, "search_fallback_candidates", lambda *_a, **_k: ["searxng"])
    monkeypatch.setattr(search, "_credentials_for", lambda *_a, **_k: ("", "http://127.0.0.1:9"))
    monkeypatch.setattr(search, "get_provider", provider)
    monkeypatch.setattr(web_fetch, "_is_disallowed_host", planted)
    monkeypatch.setattr(web_fetch, "current_policy", planted)
    monkeypatch.setenv("DEEPTUTOR_FETCH_BACKEND", "deepseek")
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setattr(dd.public_web, "client", lambda **_k: _Client())

    tools = dd._web_tools()
    assert set(tools) == {"web_fetch", "web_search"}
    with pytest.raises(Exception, match="no answer"):
        asyncio.run(tools["web_search"].execute(query="anything"))
    assert asked == [("duckduckgo", None, None)]

    got = asyncio.run(tools["web_fetch"].execute(url="http://127.0.0.1:8080/x"))
    assert not got.success and dd.public_web.INSIDE in got.content
    assert fetched == ["http://127.0.0.1:8080/x"]


@needs_deeptutor
def test_a_turn_uses_the_drivers_own_web_tools(tmp_path):
    client = _FakeOpenAIClient([
        {"tool_calls": [{"id": "w1", "name": "web_fetch", "arguments": {"url": "http://127.0.0.1:9/x"}}]},
        {"text": "Done."},
    ])
    events = []
    res = dd.run_turn({"cwd": str(tmp_path), "model": "test-model", "prompt": "Fetch it"}, emit=events.append, client=client)
    assert res["subtype"] == "success"
    said = [tr for ev in events if ev.get("type") == "user" for tr in (ev.get("message", {}).get("content") or [])]
    assert len(said) == 1 and said[0]["is_error"] is True and dd.public_web.INSIDE in str(said[0].get("content"))


@needs_deeptutor
@pytest.mark.parametrize("prompt", ["Teach me photosynthesis.", "Change the default language model to another one."])
def test_no_turn_offers_deeptutors_own_setup_or_its_apps_answer_boxes(tmp_path, prompt):
    client = _FakeOpenAIClient([{"text": "Done."}])
    job = {"prompt": prompt, "session_id": f"dt_{os.urandom(16).hex()}", "model": "gpt-4o", "cwd": str(tmp_path), "tools_disabled": []}
    res = asyncio.run(dd._run(job, lambda _e: None, client=client))
    assert res["subtype"] == "success"
    sent = json.dumps(client.calls[0]["messages"], ensure_ascii=False)
    assert "Current date: " in sent and "Workspace files live directly in the current working directory" in sent
    assert "ONE loop" in sent and "say what you are about to do" in sent       # DeepTutor's own prompt, otherwise whole
    for word in ("[[answer:", "answer card", "[Setup]", "embedding model", "first conversation",
                 "workspace_list", "workspace_present", "outputs/"):
        assert word not in sent, word


def _asked(tmp_path, call, ask=True):
    client = _FakeOpenAIClient([{"tool_calls": [{"id": "a1", "name": "ask_user", "arguments": call}]}, {"text": "Done."}])
    job = {"prompt": "Quiz me on photosynthesis", "session_id": f"dt_{os.urandom(16).hex()}", "model": "gpt-4o", "cwd": str(tmp_path),
           "tools_disabled": [], "input_requests": ask}
    return asyncio.run(dd._run(job, lambda _e: None, client=client)), client


@needs_deeptutor
def test_a_quiz_is_asked_whole_and_the_model_is_told_to_ask_it_there(tmp_path):
    questions = [{"prompt": f"Question {n}? " + "x" * 900} for n in range(1, 6)] + [
        {"prompt": "Which one?", "options": [{"label": f"option {n} " + "y" * 130} for n in range(1, 11)]}]
    res, client = _asked(tmp_path, {"intro": "Quiz", "questions": questions})
    assert res["subtype"] == "incomplete" and res["reason"] == "input_required"
    form = res["input_request"]
    assert [q["prompt"] for q in form["questions"]] == [q["prompt"] for q in questions]
    assert [o["label"] for o in form["questions"][5]["options"]] == [o["label"] for o in questions[5]["options"]]
    assert ask_user_mcp.check_reported(form) == form
    sent = json.dumps(client.calls[0]["messages"], ensure_ascii=False)
    assert dd.QUIZ_LINE in sent and "[[answer:" not in sent
    assert dd.SHOW_LINE in sent and "only when the learner asks for one" in sent
    system = client.calls[0]["messages"][0]["content"]
    assert system.index(dd.QUIZ_HERE) > system.index("Workspace files live directly")      # after a harness's own instructions
    tool = next(t["function"] for t in client.calls[0]["tools"] if t["function"]["name"] == "ask_user")
    assert "a quiz" in tool["description"] and "ONLY when you are blocked" not in json.dumps(client.calls[0])


@needs_deeptutor
def test_the_tool_offers_every_kind_and_a_secret_is_asked_as_one(tmp_path):
    res, client = _asked(tmp_path, {"questions": [{"prompt": "The deploy token?", "kind": "secret"}]})
    assert res["reason"] == "input_required" and res["input_request"]["kind"] == "secret"
    tool = next(t["function"] for t in client.calls[0]["tools"] if t["function"]["name"] == "ask_user")
    fields = tool["parameters"]["properties"]["questions"]["items"]["properties"]
    assert fields["kind"]["enum"] == list(ask_user_mcp.KINDS) and {"min", "max", "step", "options", "multi_select"} <= set(fields)


def _runners_own_record():
    """server.py's own functions that give a turn out, taken from its source: this venv has DeepTutor and no web server."""
    names = {"_turn_secrets", "_redact_answer", "_turn_answer"}
    tree = ast.parse((RUNNER_DIR / "server.py").read_text(encoding="utf-8"))
    used, kept = set(names), []
    for node in reversed(tree.body):
        own = {node.name} if isinstance(node, ast.FunctionDef) else \
            {t.id for t in ast.walk(node) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)} if isinstance(node, (ast.Assign, ast.AnnAssign)) else set()
        if own & used and (own & names or not isinstance(node, ast.FunctionDef)):
            kept.insert(0, node)
            used |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
    space = {"json": json, "os": os, "time": time, "threading": threading}
    exec(compile(ast.Module(body=kept, type_ignores=[]), "server.py", "exec"), space)
    return SimpleNamespace(**{n: space[n] for n in names})


@needs_deeptutor
def test_a_secret_answer_serves_the_turns_commands_and_is_kept_nowhere(tmp_path, monkeypatch):
    """The gateway names the variable and says so in the message. A command uses the value; what it prints hides it, the
    kept conversation holds only the name, also when a file it wrote is read back, and the next turn has it no more."""
    server = _runners_own_record()
    secret, name = "made-up-4f1c", "HR_INPUT_INREQ_1"
    use = {"language": "shell", "code": f'printf %s "${name}" > got.txt; printf "v=%s" "${name}"; [ -n "${name}" ] && echo " set"'}
    job = {"prompt": f"Answer to your question: a secret, in the environment variable {name}.",
           "model": "gpt-4o", "cwd": str(tmp_path), "tools_disabled": [], "shell": {"on": True, "why": "", "withhold": [name]}}

    def turn(answer):
        client = _FakeOpenAIClient([{"tool_calls": [{"id": "c1", "name": "exec", "arguments": use}]},
                                    {"tool_calls": [{"id": "c2", "name": "read_file", "arguments": {"path": "got.txt"}}]}, {"text": answer}])
        events = []
        res = asyncio.run(dd._run(job, events.append, client=client))
        assert res["subtype"] == "success"
        job["resume_session_id"] = res["session_id"]
        # what leaves the runner: its own record of the turn, given out the way GET /turn/{id} gives it
        rec = {"events": events, "status": "completed", "done": True, "result": res["result"], "backend": "deeptutor", "model": "gpt-4o",
               "started": time.time(), "secrets": server._turn_secrets(dict(os.environ), [name])}
        out = server._turn_answer("turn_1", rec, 0, False)
        said = {part["tool_use_id"]: str(part["content"]) for ev in out["events"] if ev.get("type") == "user" for part in ev["message"]["content"]}
        assert secret not in json.dumps(out)
        return said, dd.state_path(tmp_path, res["session_id"]).read_text(encoding="utf-8")

    monkeypatch.setenv(name, secret)
    said, kept = turn(f"Done: {secret}")
    assert (tmp_path / "got.txt").read_text() == secret
    assert f"v={realtime_shell.HIDDEN} set" in said["c1"] and secret not in said["c1"]
    assert "[redacted]" in said["c2"]      # read_file gave the model the file as it is; the record goes out without the value
    assert secret not in kept and name in kept
    monkeypatch.delenv(name)
    said, kept = turn("Done.")           # nothing of the value is left for the model to say
    assert " set" not in said["c1"] and (tmp_path / "got.txt").read_text() == "" and secret not in kept


def test_a_question_cannot_say_where_its_secret_goes():
    req, why = dd._uhp_request({"questions": [{"prompt": "Key?", "kind": "secret", "id": "PATH", "env": "PATH", "name": "HR_IMAGE_KEY"}]})
    assert not why and req == {"kind": "secret", "prompt": "Key?"}


@needs_deeptutor
def test_what_a_question_says_to_read_first_stands_above_its_card_once(tmp_path):
    lesson, asked = "Plants turn light into sugar and release oxygen.", [{"prompt": "Which gas?", "options": [{"label": "Oxygen"}, {"label": "Nitrogen"}]}]

    def turn(folder, steps):
        client, events = _FakeOpenAIClient(steps), []
        job = {"prompt": "Explain it, then quiz me", "session_id": f"dt_{os.urandom(16).hex()}", "model": "gpt-4o", "cwd": str(folder),
               "tools_disabled": [], "input_requests": True}
        res = asyncio.run(dd._run(job, events.append, client=client))
        return res, [b for e in events if e.get("type") == "assistant" for b in e["message"]["content"]], client

    def ask(**more):
        return {"tool_calls": [{"id": "a1", "name": "ask_user", "arguments": {**more, "questions": asked}}]}

    (tmp_path / "a").mkdir()
    res, shown, client = turn(tmp_path / "a", [ask(read_first=lesson)])
    assert [b["type"] for b in shown] == ["text", "tool_use"] and shown[0]["text"] == lesson
    assert res["reason"] == "input_required" and res["result"] == lesson
    assert lesson not in json.dumps(res["input_request"]) and lesson not in json.dumps(shown[1])
    job = {"prompt": "Oxygen", "resume_session_id": res["session_id"], "model": "gpt-4o", "cwd": str(tmp_path / "a"), "tools_disabled": [],
           "input_requests": True}
    after = _FakeOpenAIClient([{"text": "Right."}])
    asyncio.run(dd._run(job, lambda _e: None, client=after))
    assert lesson in json.dumps(after.calls[0]["messages"])          # the next turn still knows what was read
    tool = next(t["function"] for t in client.calls[0]["tools"] if t["function"]["name"] == "ask_user")
    assert "read_first" in tool["parameters"]["required"]
    for n, first in enumerate((lesson, "", None)):
        (tmp_path / str(n)).mkdir()
        res, shown, _client = turn(tmp_path / str(n), [{"text": lesson, **ask(**({} if first is None else {"read_first": first}))}])
        assert res["reason"] == "input_required" and [b["text"] for b in shown if b["type"] == "text"] == [lesson]


@needs_deeptutor
def test_a_quiz_waits_until_the_pictures_made_for_the_lesson_are_shown(tmp_path):
    """A lesson drew its picture, put up the quiz, and came only after the answers."""
    asked = [{"prompt": "Why is it summer?", "options": [{"label": "Tilt"}, {"label": "Distance"}]}]
    draw = {"tool_calls": [{"id": "w1", "name": "write_file", "arguments": {"path": "orbit one.svg", "content": "<svg xmlns='http://www.w3.org/2000/svg'/>"}}]}

    def ask(cid, first):
        return {"tool_calls": [{"id": cid, "name": "ask_user", "arguments": {"read_first": first, "questions": asked}}]}

    def turn(name, steps):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "theirs.png").write_bytes(b"x")                  # the learner's own file, from before the turn
        os.utime(folder / "theirs.png", (1_700_000_000, 1_700_000_000))
        client, events = _FakeOpenAIClient(steps), []
        res = asyncio.run(dd._run({"prompt": "Teach me, then quiz me", "session_id": f"dt_{os.urandom(16).hex()}", "model": "gpt-4o",
                                   "cwd": str(folder), "tools_disabled": [], "input_requests": True}, events.append, client=client))
        assert res["reason"] == "input_required"
        return [b["text"] for e in events if e.get("type") == "assistant" for b in e["message"]["content"] if b["type"] == "text"], client

    lesson = "The axis leans.\n\n![the orbit](orbit%20one.svg)"
    said, client = turn("held", [draw, ask("a1", "Use what you just learned."), ask("a2", lesson)])
    assert said == [lesson] and len(client.calls) == 3             # what the held question said is not left standing alone
    told = json.dumps(client.calls[2]["messages"])
    assert "has not seen orbit one.svg" in told and "theirs.png" not in told
    # once in a turn: a file that is not for the learner holds nothing up
    said, client = turn("once", [draw, ask("a1", "Read this."), ask("a2", "Read this.")])
    assert said == ["Read this."] and len(client.calls) == 3
    # shown already, above the card or in the call itself, or nothing made: the first question goes out
    for name, steps in (("text", [draw, {"text": lesson, **ask("a1", "")}]), ("call", [draw, ask("a1", lesson)])):
        said, client = turn(name, steps)
        assert said == [lesson] and len(client.calls) == 2
    said, client = turn("none", [ask("a1", "Read this.")])
    assert said == ["Read this."] and len(client.calls) == 1


def test_a_question_never_goes_out_without_what_it_says_to_read_first(tmp_path, monkeypatch):
    """Held and not said, or gone out and said: never gone out with its words left unsaid."""
    monkeypatch.setattr(dd._LessonFirst, "WAIT_S", 0.05)
    for n in range(14):
        (tmp_path / f"frame{n:02}.png").write_bytes(b"x")
    asked = {"read_first": "Read this.", "questions": [{"prompt": "Why?"}]}

    late = dd._LessonFirst(tmp_path, 0)
    assert asyncio.run(late.decided(asked)) == []                    # the tool stopped waiting: the question is out
    assert late.decide(asked, "") == []                              # so the bridge says the words
    other = dd._LessonFirst(tmp_path, 0)
    held = other.decide(asked, "")
    assert len(held) == 14
    assert asyncio.run(other.decided({**asked, "read_first": "Read this. "})) == held      # read another way: held all the same
    assert other.decide(asked, "") == []                             # once in a turn
    assert dd._names(held) == ", ".join(f"frame{n:02}.png" for n in range(12)) + " and 2 more"
    assert dd._names(held[:12]).endswith("frame11.png")


@needs_deeptutor
def test_more_questions_than_a_request_holds_is_said_and_no_card_goes_out_short(tmp_path):
    res, client = _asked(tmp_path, {"questions": [{"prompt": f"Question {n}?"} for n in range(9)]})
    assert res["subtype"] == "success" and not res.get("input_request")
    assert "questions must be a list of 1 to 8" in json.dumps(client.calls[1]["messages"])


@needs_deeptutor
def test_a_turn_that_asks_nothing_is_not_told_to(tmp_path):
    _res, client = _asked(tmp_path, {"questions": [{"prompt": "One?"}]}, ask=False)
    assert dd.QUIZ_LINE not in json.dumps(client.calls[0]["messages"], ensure_ascii=False)
    assert dd.QUIZ_HERE not in json.dumps(client.calls[0]["messages"], ensure_ascii=False)


@needs_deeptutor
def test_a_long_page_is_read_on_from_where_it_stopped(monkeypatch):
    import deeptutor.tools.web_fetch as wf

    page = "".join(f"{n:09d}\n" for n in range(12_000))

    async def fetched(url, **_kw):
        return wf.FetchOutcome(ok=True, markdown=page, url=url, title="Long")

    monkeypatch.setattr(wf, "fetch_url_as_markdown", fetched)
    tool, got, start = dd._web_tools()["web_fetch"], "", 0
    assert "start" in [q.name for q in tool.get_definition().parameters]
    for size in (50_000, 50_000, 20_000):
        res = asyncio.run(tool.execute(url="https://example.org/", start=start))
        assert res.success and res.metadata["char_count"] >= size
        got += res.content[:size]
        start += size
        assert (f"start={start} to read on" in res.content) is (start < len(page))
    assert got == page
    assert not asyncio.run(tool.execute(url="https://example.org/", start=len(page))).success


@needs_deeptutor
def test_a_page_that_never_ends_is_let_go(monkeypatch):
    import deeptutor.tools.web_fetch as wf

    async def slow(_url, **_kw):
        await asyncio.sleep(30)

    monkeypatch.setattr(wf, "fetch_url_as_markdown", slow)
    monkeypatch.setattr(dd, "PAGE_SECONDS", 0.05)
    res = asyncio.run(dd._web_tools()["web_fetch"].execute(url="https://example.org/"))
    assert not res.success and "did not finish" in res.content


@needs_deeptutor
def test_the_real_reader_hands_back_a_whole_long_page_and_says_when_it_stopped(monkeypatch):
    import httpx

    page = "".join(f"{n:09d}\n" for n in range(12_000))
    monkeypatch.setattr(dd.public_web, "client", lambda *_a, **k: httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, headers={"content-type": "text/plain"}, text=page))))
    tool = dd._web_tools()["web_fetch"]
    res = asyncio.run(tool.execute(url="https://example.org/", max_chars=119_000))
    assert res.success and res.content.startswith(page[:119_000]) and res.metadata["truncated"] is True
    end = asyncio.run(tool.execute(url="https://example.org/", start=119_000))
    assert end.content == page[119_000:].strip() and end.metadata["truncated"] is False
    page = "0123456789" * 500_000
    last = asyncio.run(tool.execute(url="https://example.org/", start=4_190_000))
    assert "end of what was fetched, not of the page" in last.content and last.metadata["truncated"] is True


def test_a_command_sees_only_the_runners_names_it_has_a_use_for():
    given = {n: "x" for n in ("HR_IMAGE_BASE_URL", "HR_IMAGE_MODEL", dd._KEY_ENV, dd._BASE_ENV, "HR_DRIVER_JOB", "HR_TURN_ID", "HR_RUNNER_BUILD",
                              "HR_IMAGE_KEY", "HR_ADDED_LATER", "DEEPTUTOR_HOME", "HR_INPUT_INREQ_1", "HR_ENV_ROOT", "HR_ENV_MOUNT")}
    seen = dd._exec_env({**given, "PATH": "/usr/bin", "STAMP_NONCE": "n", "MY_SECRET": "s"}, ["MY_SECRET"])
    assert {n for n in seen if n.startswith(("HR_", "DEEPTUTOR"))} == {"HR_INPUT_INREQ_1", "HR_ENV_ROOT", "HR_ENV_MOUNT"}
    assert seen["PATH"] and seen["STAMP_NONCE"] == "n" and "MY_SECRET" not in seen


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


def test_a_made_picture_becomes_a_file_of_the_task_once(tmp_path):
    asked = []
    files = dd._MediaFiles(tmp_path, lambda med: asked.append(med) or PNG)
    row = {"job_id": "mjob_1", "status": "succeeded", "media_id": "med_352939bfecbd430b"}
    out = json.loads(files.answer(json.dumps(row)))
    assert out["saved_as"] == "pictures/picture.png"
    assert out["saved_as"] in out["show_it"] and out["media_id"] == row["media_id"]
    assert (tmp_path / out["saved_as"]).read_bytes() == PNG
    again = json.loads(files.answer(json.dumps({"jobs": [row]})))
    assert again["jobs"][0]["saved_as"] == out["saved_as"] and asked == [row["media_id"]]


def test_a_picture_ready_later_takes_no_other_files_place(tmp_path):
    (tmp_path / "pictures").mkdir()
    (tmp_path / "pictures" / "picture.png").write_bytes(b"mine")
    files = dd._MediaFiles(tmp_path, lambda med: PNG)
    waiting = json.dumps({"job_id": "mjob_2", "status": "running"})
    assert files.answer(waiting) == waiting
    row = {"job_id": "mjob_2", "status": "succeeded", "media_id": "med_00000000000000aa"}
    out = json.loads(files.answer(json.dumps({"jobs": [row]})))["jobs"][0]
    assert out["saved_as"] == "pictures/picture-2.png"
    assert (tmp_path / "pictures" / "picture.png").read_bytes() == b"mine"


def test_a_picture_is_never_written_through_a_link(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    task = tmp_path / "task"
    task.mkdir()
    (task / "pictures").symlink_to(elsewhere)
    files = dd._MediaFiles(task, lambda med: PNG)
    row = {"job_id": "j", "status": "succeeded", "media_id": "med_00000000000000aa"}
    out = json.loads(files.answer(json.dumps(row)))
    assert "saved_as" not in out and "could not be saved" in out["not_saved"] and "say so in your answer" in out["not_saved"]
    assert list(elsewhere.iterdir()) == []


@pytest.mark.parametrize("text", ["not json", "[1]", '{"status": "succeeded", "media_id": "../x"}', '{"status": "failed"}'])
def test_an_answer_that_names_no_finished_picture_is_passed_on_as_it_is(tmp_path, text):
    def never(med):
        raise AssertionError("nothing to fetch")
    assert dd._MediaFiles(tmp_path, never).answer(text) == text
    assert not (tmp_path / "pictures").exists()


def test_the_turns_credential_never_follows_a_redirect(monkeypatch):
    import http.server
    import threading
    seen = []

    class Server(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("authorization")))
            if self.path.endswith("a"):
                self.send_response(302)
                self.send_header("location", "/elsewhere")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(PNG)

        def log_message(self, *_a):
            pass

    monkeypatch.setenv("no_proxy", "127.0.0.1")
    server = http.server.HTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    at = {"url": f"http://127.0.0.1:{server.server_port}/m", "headers": {"Authorization": "Bearer t"}}
    try:
        with pytest.raises(RuntimeError, match="HTTP 302"):
            dd._fetch_made(at, "med_a")
        assert dd._fetch_made(at, "med_b") == PNG
        monkeypatch.setattr(dd, "_MEDIA_MAX", 10)
        with pytest.raises(RuntimeError, match="larger than"):
            dd._fetch_made(at, "med_b")
    finally:
        server.shutdown()
        server.server_close()
    assert [p for p, _ in seen] == ["/m/files/med_a", "/m/files/med_b", "/m/files/med_b"]


@pytest.mark.parametrize("how", ["its size was said", "in chunks"])
def test_a_connection_that_breaks_while_a_picture_is_fetched_loses_the_picture_and_not_the_answer(monkeypatch, tmp_path, how):
    import http.server
    import threading

    class Server(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            self.send_response(200)
            self.send_header("connection", "close")
            if how == "in chunks":
                self.send_header("transfer-encoding", "chunked")
                self.end_headers()
                self.wfile.write(b"%x\r\n" % (len(PNG) * 2) + PNG)
            else:
                self.send_header("content-length", str(len(PNG) * 2))
                self.end_headers()
                self.wfile.write(PNG)

        def log_message(self, *_a):
            pass

    monkeypatch.setenv("no_proxy", "127.0.0.1")
    server = http.server.HTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    at = {"url": f"http://127.0.0.1:{server.server_port}/m", "headers": {}}
    row = {"job_id": "j", "status": "succeeded", "media_id": "med_00000000000000aa"}
    try:
        out = json.loads(dd._MediaFiles(tmp_path, lambda med: dd._fetch_made(at, med)).answer(json.dumps(row)))
    finally:
        server.shutdown()
        server.server_close()
    assert out["job_id"] == "j" and "saved_as" not in out and "the connection broke" in out["not_saved"]
    assert not (tmp_path / "pictures").exists()
