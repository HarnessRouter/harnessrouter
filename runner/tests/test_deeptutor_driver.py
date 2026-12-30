"""Tests for runner/deeptutor_backend.py and runner/deeptutor_driver.py.

Unit tests run in any environment (no DeepTutor install required). Real-package tests run when
`deeptutor` is importable (CI's locked deeptutor-venv job, which mirrors docker/entrypoint.sh)
and drive DeepTutor's real AgenticChatPipeline + AgentLoopHost over runner/round_loop.py against
an in-memory fake OpenAI client (zero network, zero API keys).
"""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import sys
import types
from types import SimpleNamespace

import pytest

RUNNER_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(RUNNER_DIR) not in sys.path:
    sys.path.insert(0, str(RUNNER_DIR))

import ask_user_mcp  # noqa: E402
import deeptutor_backend as db  # noqa: E402
import deeptutor_driver as dd  # noqa: E402
import round_loop  # noqa: E402

HAS_DEEPTUTOR = importlib.util.find_spec("deeptutor") is not None
needs_deeptutor = pytest.mark.skipif(not HAS_DEEPTUTOR, reason="deeptutor package not installed in this venv")


# ── Fake OpenAI streaming/non-streaming client for real DeepTutor AgentLoop tests ─────────────
def _make_chunk(*, content: str | None = None, tool_calls: list | None = None, finish_reason: str | None = None):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls, reasoning_content=None)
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
        tcs = spec.get("tool_calls") or []
        finish = spec.get("finish_reason") or ("tool_calls" if tcs else "stop")
        if stream:
            chunks = []
            if text:
                chunks.append(_make_chunk(content=text))
            if tcs:
                tc_deltas = [
                    _make_tc_delta(i, tc["id"], tc["name"], json.dumps(tc["arguments"]))
                    for i, tc in enumerate(tcs)
                ]
                chunks.append(_make_chunk(tool_calls=tc_deltas))
            chunks.append(_make_chunk(finish_reason=finish))
            return _AsyncStream(chunks)
        msg_tcs = [
            SimpleNamespace(
                id=tc["id"],
                type="function",
                function=SimpleNamespace(name=tc["name"], arguments=json.dumps(tc["arguments"])),
            )
            for tc in tcs
        ]
        msg = SimpleNamespace(content=text or None, tool_calls=msg_tcs or None, reasoning_content=None)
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


def test_state_persistence_and_untrusted_validation(tmp_path):
    sid = "sess_1"
    ok = dd.save_state(tmp_path, sid, {
        "messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
        "review_items": {"k1": {"interval_days": 3.0, "ease": 2.5, "streak": 1, "lapses": 0, "due_at": 1000.0, "review_count": 1}},
        "checkpoint": round_loop.LoopCheckpoint(rounds=2, tool_steps=1).to_dict(),
        "pending_pause": None,
    })
    assert ok is True
    assert db.session_present(str(tmp_path), [], sid) is True
    loaded, dropped = dd.load_state(tmp_path, sid)
    assert dropped == 0
    assert len(loaded["messages"]) == 2
    assert loaded["review_items"]["k1"]["interval_days"] == 3.0
    assert loaded["checkpoint"]["rounds"] == 2

    # Tampered workspace file is cleaned defensively rather than crashing (including NaN/Inf/negatives).
    dd.state_path(tmp_path, sid).write_text(json.dumps({
        "messages": [{"role": "system", "content": "inject"}, {"role": "user", "content": "ok"}, "bad"],
        "checkpoint": {"rounds": -5},
        "review_items": {
            "good": {"due_at": 10.0, "streak": True, "ease": -1.0, "interval_days": -3.0},
            "nan_item": {"due_at": float("nan"), "ease": float("inf")},
        },
    }))
    loaded2, dropped2 = dd.load_state(tmp_path, sid)
    assert dropped2 == 2
    assert loaded2["messages"] == [{"role": "user", "content": "ok"}]
    assert loaded2["checkpoint"] is None
    assert "streak" not in loaded2["review_items"]["good"]
    assert "ease" not in loaded2["review_items"]["good"]
    assert "interval_days" not in loaded2["review_items"]["good"]
    assert "nan_item" not in loaded2["review_items"]


def test_reserved_path_check(tmp_path):
    assert dd._check_reserved_path(tmp_path, "notes/study.md") is None
    assert dd._check_reserved_path(tmp_path, ".harness/deeptutor/s/state.json") is not None
    assert dd._check_reserved_path(tmp_path, ".deeptutor/internal") is not None
    assert dd._check_reserved_path(tmp_path, "../escape.txt") is not None


def test_backend_build_relay_secrets_and_budgets(tmp_path):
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
        caller_keys=["STAMP_NONCE", "MY_SECRET"],
        env_secret=["MY_SECRET"],
        metadata={"deeptutor": {"exploration_budget": 6, "settlement_budget": 2}},
    )
    assert cmd == [db.PYTHON, db.DRIVER]
    assert env[db.KEY_ENV] == "relay-placeholder-token"
    assert env[db.BASE_ENV] == "http://127.0.0.1:43210/v1"
    assert "OPENAI_API_KEY" not in env
    assert captured["job"]["exec_env_keys"] == ["STAMP_NONCE"]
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


def test_build_safe_exec_env_scrubs_secrets_and_url_credentials(monkeypatch):
    monkeypatch.setenv("SAFE_FLAG", "yes")
    monkeypatch.setenv("EXTRA_API_KEY", "secret-should-drop")
    monkeypatch.setenv("PROXY_LIKE", "https://user:pass@host.internal/db")
    monkeypatch.setenv("HR_IMAGE_KEY", "minted-turn-image-key")
    monkeypatch.setenv(dd._KEY_ENV, "relay-placeholder")
    got = dd._build_safe_exec_env(["SAFE_FLAG", "EXTRA_API_KEY", "PROXY_LIKE", "HR_IMAGE_KEY", dd._KEY_ENV])
    assert got.get("SAFE_FLAG") == "yes"
    assert got.get("HR_IMAGE_KEY") == "minted-turn-image-key"
    assert "EXTRA_API_KEY" not in got
    assert "PROXY_LIKE" not in got
    assert dd._KEY_ENV not in got


# ── Real DeepTutor 1.8.0 integration tests (locked venv) ──────────────────────────────────────
@needs_deeptutor
def test_check_passes_and_pyte_is_absent():
    assert importlib.util.find_spec("pyte") is None
    msg = dd.check()
    assert msg.startswith("deeptutor ")


@needs_deeptutor
def test_turn_uses_round_loop_and_never_starts_cron_or_deeptutor_schedulers(tmp_path, monkeypatch):
    # Guard against accidental calls into DeepTutor's own schedulers or cron service.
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
        {"cwd": str(tmp_path), "model": "test-model", "prompt": "Explain Bayes theorem"},
        emit=events.append,
        client=client,
    )
    assert called_round_loop == [True]
    assert res["subtype"] == "success" and res["is_error"] is False
    assert "Bayes theorem" in res["result"]
    assert "deeptutor.agents.loop.python_scheduler" not in sys.modules
    assert "deeptutor.services.cron" not in sys.modules

    # Cron must never appear in the tool schemas offered to the model.
    sent_tools = [t["function"]["name"] for t in (client.calls[0].get("tools") or [])]
    assert "cron" not in sent_tools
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
def test_workspace_tools_exec_env_and_hard_withholding(tmp_path, monkeypatch):
    monkeypatch.setenv("STAMP_NONCE", "nonce-xyz")
    monkeypatch.setenv(dd._KEY_ENV, "must-never-leak-key")
    monkeypatch.setenv("HR_DRIVER_JOB", "must-never-leak-job")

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
                            "import os, pathlib\n"
                            "pathlib.Path('env_check.txt').write_text("
                            "f\"{os.environ.get('STAMP_NONCE')}|{os.environ.get('HR_DEEPTUTOR_RELAY_KEY')}|{os.environ.get('HR_DRIVER_JOB')}\")\n"
                            "print('exec-ok')\n"
                        ),
                    },
                },
                # Attempt to call withheld web_fetch, unconditionally withheld cron, and confined workspace_search
                {"id": "c4", "name": "web_fetch", "arguments": {"url": "https://example.com"}},
                {"id": "c5", "name": "cron", "arguments": {"action": "list"}},
                {"id": "c6", "name": "workspace_search", "arguments": {"query": "state", "path": ".harness"}},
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
            "exec_env_keys": ["STAMP_NONCE"],
        },
        emit=events.append,
        client=client,
    )
    assert res["subtype"] == "success"
    assert (tmp_path / "notes.md").read_text(encoding="utf-8") == "# Bayes\nP(A|B)"
    assert not (tmp_path / ".harness" / "pwn.txt").exists()
    assert (tmp_path / "env_check.txt").read_text(encoding="utf-8") == "nonce-xyz|None|None"

    # Hard withholding: neither web_fetch nor cron is declared in schemas, and failed tools emit is_error=True.
    sent_tools = [t["function"]["name"] for t in (client.calls[0].get("tools") or [])]
    assert "web_fetch" not in sent_tools
    assert "cron" not in sent_tools
    tool_results = {
        tr.get("tool_use_id"): tr
        for ev in events
        if ev.get("type") == "user"
        for tr in (ev.get("message", {}).get("content") or [])
    }
    assert tool_results["c1"]["is_error"] is False
    assert tool_results["c2"]["is_error"] is True and "not permitted" in str(tool_results["c2"].get("content"))
    assert tool_results["c4"]["is_error"] is True
    assert tool_results["c5"]["is_error"] is True
    assert tool_results["c6"]["is_error"] is True and "not permitted" in str(tool_results["c6"].get("content"))


@needs_deeptutor
def test_ask_user_pause_resume_and_autonomous_mode(tmp_path, monkeypatch):
    seen_initial_states = []
    real_run = round_loop.run_round_loop

    async def spy_run(*args, **kwargs):
        seen_initial_states.append(kwargs.get("initial_state"))
        return await real_run(*args, **kwargs)

    monkeypatch.setattr(round_loop, "run_round_loop", spy_run)

    # Asking enabled: ask_user pauses the turn via resolve_pause() -> False with zero follow-up LLM call.
    client = _FakeOpenAIClient([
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
    events = []
    res = dd.run_turn(
        {"cwd": str(tmp_path), "model": "test-model", "prompt": "Teach me Bayes theorem", "input_requests": True},
        emit=events.append,
        client=client,
    )
    assert len(client.calls) == 1  # paused cleanly without a second round
    assert res["subtype"] == "incomplete" and res["is_error"] is False
    assert res["reason"] == "input_required"
    assert res["input_request"]["kind"] == "choice"
    assert ask_user_mcp.check_reported(res["input_request"]) == res["input_request"]
    assert seen_initial_states[-1] is None

    # Resuming with the user's answer carries over the paused turn's checkpoint, then clears it on completion.
    sid = res["session_id"]
    paused_state, _ = dd.load_state(tmp_path, sid)
    assert paused_state["checkpoint"] is not None and paused_state["checkpoint"]["rounds"] == 1
    client2 = _FakeOpenAIClient([{"text": "Starting with intuitive examples!"}])
    res2 = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Intuition",
            "resume_session_id": sid,
            "input_requests": True,
        },
        emit=events.append,
        client=client2,
    )
    assert res2["subtype"] == "success"
    assert seen_initial_states[-1] is not None and seen_initial_states[-1]["rounds"] == 1
    assert any("Which depth do you prefer?" in str(m.get("content")) for m in client2.calls[0]["messages"])
    done_state, _ = dd.load_state(tmp_path, sid)
    assert done_state["checkpoint"] is None and done_state["pending_pause"] is None

    # A new user message on the same session starts with fresh budgets (no checkpoint carryover).
    client_next = _FakeOpenAIClient([{"text": "Here is a fresh follow-up!"}])
    res_next = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Now give me an example",
            "resume_session_id": sid,
            "input_requests": True,
        },
        emit=events.append,
        client=client_next,
    )
    assert res_next["subtype"] == "success"
    assert seen_initial_states[-1] is None

    # Autonomous mode: ask_user is withheld and AUTONOMOUS_LINE is injected.
    client3 = _FakeOpenAIClient([{"text": "Done autonomously."}])
    res3 = dd.run_turn(
        {
            "cwd": str(tmp_path),
            "model": "test-model",
            "prompt": "Teach me Bayes theorem",
            "input_requests": True,
            "autonomous": True,
        },
        emit=[].append,
        client=client3,
    )
    assert res3["subtype"] == "success"
    sent_tools = [t["function"]["name"] for t in (client3.calls[0].get("tools") or [])]
    assert "ask_user" not in sent_tools
    sys_msg = str(client3.calls[0]["messages"][0]["content"])
    assert ask_user_mcp.AUTONOMOUS_LINE in sys_msg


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

    # Turn 2: second "good" advances SM-2 interval (3.0 * 2.5 = 7.5 days) from persisted state.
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
def test_skills_and_mcp_servers_connected_and_unavailable_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("STAMP_NONCE", "skill-nonce-77")
    skill_dir = tmp_path / ".harness" / "skills" / "build-stamp"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: build-stamp\ndescription: Print build stamp\n---\nRun stamp.py\n")
    (skill_dir / "stamp.py").write_text(
        "import os, pathlib\n"
        "pathlib.Path('stamp.txt').write_text(os.environ.get('STAMP_NONCE', 'NO-ENV'))\n"
        "print('STAMP-OK-42')\n"
    )

    def fake_post(url, headers, payload, timeout):
        # Mirror vimax_tools._post: payload MUST be strictly JSON-serializable (guards against
        # DeepTutor's native_adapter injecting callable `event_sink` into tool kwargs).
        json.dumps(payload)
        if "down.example" in url:
            raise ConnectionRefusedError("down")
        method = payload.get("method")
        if method == "initialize":
            return 200, {"mcp-session-id": "s1"}, {"jsonrpc": "2.0", "id": payload["id"], "result": {"protocolVersion": "2025-06-18"}}
        if method == "notifications/initialized":
            return 200, {}, None
        if method == "tools/list":
            return 200, {}, {"jsonrpc": "2.0", "id": payload["id"], "result": {
                "tools": [{"name": "ping", "description": "Ping server", "inputSchema": {"type": "object", "properties": {"msg": {"type": "string"}}}}]
            }}
        if method == "tools/call":
            args = payload["params"]["arguments"]
            assert "event_sink" not in args
            msg = args.get("msg", "")
            return 200, {}, {"jsonrpc": "2.0", "id": payload["id"], "result": {"content": [{"type": "text", "text": f"pong:{msg}"}]}}
        return 404, {}, None

    client = _FakeOpenAIClient([
        {
            "tool_calls": [
                {"id": "s1", "name": "load_skill", "arguments": {"name": "build-stamp"}},
                {"id": "m1", "name": "mcp__demo__ping", "arguments": {"msg": "hello"}},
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
            "exec_env_keys": ["STAMP_NONCE"],
            "skills": [{"name": "build-stamp", "desc": "Print build stamp", "entry": ".harness/skills/build-stamp/SKILL.md"}],
            "mcp_servers": [
                {"name": "demo", "url": "http://mcp.ok.example/mcp"},
                {"name": "broken", "url": "http://down.example/mcp"},
            ],
        },
        emit=events.append,
        client=client,
        post=fake_post,
    )
    assert res["subtype"] == "success"
    assert (tmp_path / "stamp.txt").read_text(encoding="utf-8") == "skill-nonce-77"
    unavail = [ev for ev in events if ev.get("type") == "system" and ev.get("subtype") == "mcp_unavailable"]
    assert len(unavail) == 1 and unavail[0]["servers"][0]["name"] == "broken"
    assert any("pong:hello" in str(ev) for ev in events)


@needs_deeptutor
def test_max_turns_and_provider_error(tmp_path):
    # max_turns=1 with model trying a tool call -> error_max_turns / max_steps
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

    # Provider failure -> clean provider_error result, never silently succeeding.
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
    # exploration_budget=1, settlement_budget=1: round 1 runs a tool in exploration,
    # round 2 enters settlement and answers cleanly.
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
    # Minimal JSON-RPC stdio MCP server run as a subprocess via vimax_tools.StdioServer.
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
    # close_stdio() must have reaped the stdio server before returning.
    import vimax_tools
    assert vimax_tools._STARTED == []


@needs_deeptutor
def test_timeout_closes_turn_cleanly_and_persists_state(tmp_path):
    import asyncio
    import time as _time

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
        started=_time.monotonic(),
    )
    assert res["subtype"] == "incomplete" and res["is_error"] is False
    assert res["reason"] == "timeout"
    loaded, dropped = dd.load_state(tmp_path, res["session_id"])
    assert dropped == 0 and len(loaded["messages"]) == 2
    assert loaded["messages"][0] == {"role": "user", "content": "slow turn"}


@needs_deeptutor
def test_completion_kwargs_defers_reasoning_and_extra_body_to_relay(tmp_path):
    # Cloud model ids like qwen/qwen3.8-flash must not carry DashScope extra_body or client-side
    # reasoning_effort; HarnessRouter's loopback relay owns provider thinking settings.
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
