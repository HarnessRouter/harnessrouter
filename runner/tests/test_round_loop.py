"""runner/round_loop.py — generic round-level agent loop scheduler (#895).

Exercises:
  * All 18 state-machine contract cases from DeepTutor's `packages/chat-engine/test/run-loop.test.ts`
    against a fake host (zero external dependencies, zero DeepTutor imports).
  * HarnessRouter outer controls: `max_steps`, `max_cost_usd`, `timeout_seconds` (both between-round
    and in-flight), `cancel_event` (between-round and in-flight) and external `asyncio.Task.cancel()`.
  * Explicit non-completed reporting: `forced_finish` (budget & error), `reject_finish`, and
    unresolved `resolve_pause` (`input_required`) all end `status="incomplete"` with a specific reason.
  * Round-boundary checkpoints and resume across sandbox recycles and `input_required` pauses,
    including defensive rejection of corrupted or agent-tampered checkpoint JSON.
"""
from __future__ import annotations

import ast
import asyncio
import json
import pathlib
import sys
from typing import Any

import pytest

RUNNER_DIR = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RUNNER_DIR))

import round_loop as rl  # noqa: E402

ANSWER = {"hasTools": False, "hasText": True, "truncated": False, "reasoningBudgetExhausted": False}
TOOLS = {**ANSWER, "hasTools": True}
EMPTY = {**ANSWER, "hasText": False}
DEFAULT_CFG = {"explorationBudget": 2, "settlementBudget": 3, "emptyRecoveryBudget": 2}


class ScriptHost:
    """Deterministic fake host mirroring DeepTutor's `run-loop.test.ts` Script harness."""

    def __init__(self, rounds: list[dict[str, Any] | Exception]) -> None:
        self.rounds = list(rounds)
        self.calls: list[tuple[str, dict[str, Any], dict[str, int]]] = []
        self.recovery = False
        self.recovery_rejected = False
        self.redirect = False
        self.override = False
        self.pause = False
        self.resumed = True
        self.terminate = False
        self.forced_extra_rounds = 1
        self.cancel_event: asyncio.Event | None = None
        self.cancel_at: str | None = None
        self.bad_output: dict[str, Any] = {}
        self.on_call_round: Any = None

    async def invoke(
        self, operation: str, args: dict[str, Any], state: dict[str, int]
    ) -> Any:
        self.calls.append((operation, dict(args), dict(state)))
        if self.cancel_event is not None and operation == self.cancel_at:
            self.cancel_event.set()
        if operation in self.bad_output:
            return self.bad_output[operation]
        if operation == "call_round":
            if self.on_call_round is not None:
                res = self.on_call_round(args, state)
                if asyncio.iscoroutine(res):
                    await res
            if not self.rounds:
                raise AssertionError("Unexpected model call")
            item = self.rounds.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        if operation == "prepare_recovery":
            return {"available": self.recovery, "rejected": self.recovery_rejected}
        if operation == "check_finish":
            return {"redirect": self.redirect, "override": self.override}
        if operation == "dispatch_tools":
            return {"pause": self.pause}
        if operation == "resolve_pause":
            return self.resumed
        if operation == "after_tools":
            return {"override": self.override, "terminate": self.terminate}
        if operation == "forced_finish":
            return {"extraRounds": self.forced_extra_rounds}
        if operation == "raise_reasoning_budget":
            raise rl.HostError("reasoning budget exhausted")
        return None

    def operations(self) -> list[str]:
        return [op for op, _, _ in self.calls]


# ── Module boundary ───────────────────────────────────────────────────────────

def test_round_loop_has_only_stdlib_imports() -> None:
    """The generic loop module must never import deeptutor or third-party packages."""
    tree = ast.parse((RUNNER_DIR / "round_loop.py").read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "deeptutor" not in imported
    assert imported <= set(sys.stdlib_module_names)


# ── Parity with DeepTutor packages/chat-engine/test/run-loop.test.ts ─────────

async def test_plain_answer_takes_one_round_without_tools() -> None:
    host = ScriptHost([ANSWER])
    res = await rl.run_round_loop(host, DEFAULT_CFG)
    assert res.status == "completed"
    assert res.reason == "completed"
    assert res.state["rounds"] == 1
    assert host.operations() == ["call_round", "check_finish", "finish"]


async def test_tools_finish_before_next_model_call_and_track_tool_steps() -> None:
    host = ScriptHost([TOOLS, ANSWER])
    res = await rl.run_round_loop(host, DEFAULT_CFG)
    assert res.status == "completed"
    assert res.state["tool_steps"] == 1
    assert res.state["rounds"] == 2
    assert host.operations() == [
        "call_round",
        "dispatch_tools",
        "after_tools",
        "call_round",
        "check_finish",
        "finish",
    ]


async def test_budget_allows_bounded_settlement_then_one_forced_finish_reported_incomplete() -> None:
    host = ScriptHost([TOOLS] * 5)
    res = await rl.run_round_loop(host, DEFAULT_CFG)
    assert res.status == "incomplete"
    assert res.reason == "forced_finish_budget"
    assert res.state == {
        "rounds": 6,
        "exploration_rounds": 2,
        "settlement_rounds": 3,
        "tool_steps": 5,
        "reasoning_budget_recoveries": 0,
    }
    assert host.operations().count("begin_settlement") == 1
    assert host.operations()[-1] == "forced_finish"


async def test_zero_settlement_budget_immediately_hard_finishes_after_exploration() -> None:
    host = ScriptHost([TOOLS])
    res = await rl.run_round_loop(
        host, {"explorationBudget": 1, "settlementBudget": 0, "emptyRecoveryBudget": 2}
    )
    assert res.status == "incomplete"
    assert res.reason == "forced_finish_budget"
    assert res.state["rounds"] == 2
    assert "begin_settlement" not in host.operations()


async def test_pause_resumes_in_protocol_without_after_tools() -> None:
    host = ScriptHost([TOOLS, ANSWER])
    host.pause = True
    res = await rl.run_round_loop(host, DEFAULT_CFG)
    assert res.status == "completed"
    assert host.operations() == [
        "call_round",
        "dispatch_tools",
        "resolve_pause",
        "call_round",
        "check_finish",
        "finish",
    ]


async def test_unresolved_pause_ends_incomplete_input_required_without_extra_round() -> None:
    host = ScriptHost([TOOLS])
    host.pause = True
    host.resumed = False
    res = await rl.run_round_loop(host, DEFAULT_CFG)
    assert res.status == "incomplete"
    assert res.reason == "input_required"
    assert res.state["rounds"] == 1
    assert res.state["tool_steps"] == 1
    assert host.operations()[-1] == "resolve_pause"


async def test_truncated_answer_continues_under_total_round_budget() -> None:
    host = ScriptHost([{**ANSWER, "truncated": True}, ANSWER])
    res = await rl.run_round_loop(host, DEFAULT_CFG)
    assert res.status == "completed"
    assert res.state["rounds"] == 2
    assert host.operations()[1] == "continue_truncated"


async def test_repeated_reasoning_budget_exhaustion_raises_instead_of_empty_success() -> None:
    exhausted = {**EMPTY, "reasoningBudgetExhausted": True}
    host = ScriptHost([exhausted, exhausted])
    with pytest.raises(rl.HostError, match="reasoning budget"):
        await rl.run_round_loop(host, DEFAULT_CFG)
    assert "finish" not in host.operations()
    assert "forced_finish" not in host.operations()


async def test_two_empty_rounds_force_finish_and_report_incomplete() -> None:
    host = ScriptHost([EMPTY, EMPTY])
    res = await rl.run_round_loop(host, DEFAULT_CFG)
    assert res.status == "incomplete"
    assert res.reason == "forced_finish_budget"
    assert res.state["rounds"] == 3
    assert host.operations()[-1] == "forced_finish"


async def test_capability_guard_redirects_once_then_rejects_as_incomplete() -> None:
    host = ScriptHost([ANSWER, ANSWER])
    host.redirect = True
    res = await rl.run_round_loop(host, DEFAULT_CFG)
    assert res.status == "incomplete"
    assert res.reason == "finish_rejected"
    assert host.operations().count("redirect_finish") == 1
    assert host.operations()[-1] == "reject_finish"


async def test_capability_override_precedes_terminator_after_tools() -> None:
    host = ScriptHost([TOOLS])
    host.override = True
    host.terminate = True
    res = await rl.run_round_loop(host, DEFAULT_CFG)
    assert res.status == "completed"
    assert res.reason == "completed"
    assert host.operations()[-1] == "finish"
    assert host.calls[-1][1] == {"override": True}


async def test_terminator_ends_completed_without_another_model_call() -> None:
    host = ScriptHost([TOOLS])
    host.terminate = True
    res = await rl.run_round_loop(host, DEFAULT_CFG)
    assert res.status == "completed"
    assert res.reason == "terminated"
    assert host.operations()[-1] == "terminate"


async def test_first_round_host_error_propagates_without_salvage() -> None:
    err = rl.HostError("provider unavailable")
    host = ScriptHost([err])
    with pytest.raises(rl.HostError) as exc_info:
        await rl.run_round_loop(host, DEFAULT_CFG)
    assert exc_info.value is err
    assert host.operations() == ["call_round"]


async def test_later_round_recoverable_error_salvages_and_reports_incomplete() -> None:
    host = ScriptHost([TOOLS, rl.HostError("provider unavailable")])
    res = await rl.run_round_loop(host, DEFAULT_CFG)
    assert res.status == "incomplete"
    assert res.reason == "forced_finish_error"
    assert res.error == "provider unavailable"
    assert res.state["rounds"] == 2
    assert host.calls[-1][1] == {"reason": "error", "error": "provider unavailable"}


async def test_partial_visible_output_error_never_salvages() -> None:
    err = rl.HostError("partial stream", partial_response=True)
    host = ScriptHost([TOOLS, err])
    with pytest.raises(rl.HostError) as exc_info:
        await rl.run_round_loop(host, DEFAULT_CFG)
    assert exc_info.value is err
    assert "forced_finish" not in host.operations()


async def test_fatal_host_error_propagates_without_salvage() -> None:
    err = rl.HostError("source unavailable", fatal=True)
    host = ScriptHost([TOOLS, err])
    with pytest.raises(rl.HostError) as exc_info:
        await rl.run_round_loop(host, DEFAULT_CFG)
    assert exc_info.value is err
    assert "forced_finish" not in host.operations()


async def test_custom_error_classifier_decouples_backend_exceptions() -> None:
    class BackendTransientError(RuntimeError):
        pass

    class BackendPrerequisiteError(RuntimeError):
        pass

    def classify(exc: Exception) -> rl.HostError | None:
        if isinstance(exc, BackendPrerequisiteError):
            return rl.HostError(str(exc), fatal=True, cause=exc)
        if isinstance(exc, BackendTransientError):
            return rl.HostError(str(exc), cause=exc)
        return None

    host1 = ScriptHost([TOOLS, BackendTransientError("503 upstream")])
    res1 = await rl.run_round_loop(host1, DEFAULT_CFG, classify_error=classify)
    assert res1.status == "incomplete"
    assert res1.reason == "forced_finish_error"
    assert res1.error == "503 upstream"

    host2 = ScriptHost([TOOLS, BackendPrerequisiteError("missing kb")])
    with pytest.raises(BackendPrerequisiteError, match="missing kb"):
        await rl.run_round_loop(host2, DEFAULT_CFG, classify_error=classify)
    assert "forced_finish" not in host2.operations()


async def test_source_recovery_gets_one_restricted_delivery_round() -> None:
    host = ScriptHost([TOOLS, TOOLS, ANSWER])
    host.recovery = True
    res = await rl.run_round_loop(
        host, {"explorationBudget": 1, "settlementBudget": 1, "emptyRecoveryBudget": 2}
    )
    assert res.status == "completed"
    assert res.state["rounds"] == 3
    assert host.operations()[-1] == "finish"
    assert "forced_finish" not in host.operations()


@pytest.mark.parametrize("rejected", [False, True])
async def test_recovery_cannot_reopen_exploration_or_dispatch_rejected_batch(rejected: bool) -> None:
    host = ScriptHost([TOOLS, TOOLS, {**TOOLS, "recoveryRejected": rejected}])
    host.recovery = True
    res = await rl.run_round_loop(
        host, {"explorationBudget": 1, "settlementBudget": 1, "emptyRecoveryBudget": 2}
    )
    assert res.status == "incomplete"
    assert res.reason == "finish_rejected"
    assert res.state["rounds"] == 3
    assert res.state["tool_steps"] == (2 if rejected else 3)
    assert host.operations()[-1] == "reject_finish"
    assert "forced_finish" not in host.operations()


async def test_prepare_recovery_rejected_ends_incomplete_finish_rejected() -> None:
    host = ScriptHost([TOOLS, TOOLS])
    host.recovery_rejected = True
    res = await rl.run_round_loop(
        host, {"explorationBudget": 1, "settlementBudget": 1, "emptyRecoveryBudget": 2}
    )
    assert res.status == "incomplete"
    assert res.reason == "finish_rejected"
    assert host.operations()[-1] == "reject_finish"


# ── Cancellation, outer budgets, and contract validation ─────────────────────

@pytest.mark.parametrize("cancel_at", ["call_round", "dispatch_tools", "resolve_pause"])
async def test_cancel_during_operation_never_starts_another_effect(cancel_at: str) -> None:
    cancel = asyncio.Event()
    host = ScriptHost([TOOLS, ANSWER])
    host.pause = True
    host.cancel_event = cancel
    host.cancel_at = cancel_at
    res = await rl.run_round_loop(host, DEFAULT_CFG, cancel_event=cancel)
    assert res.status == "cancelled"
    assert res.reason == "cancelled"
    assert host.operations()[-1] == cancel_at
    assert "forced_finish" not in host.operations()


async def test_cancel_cancels_in_flight_model_call_and_never_salvages() -> None:
    cancel = asyncio.Event()
    entered = asyncio.Event()
    aborted = False

    async def slow_round(_args: dict[str, Any], _state: dict[str, int]) -> None:
        nonlocal aborted
        entered.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            aborted = True
            raise

    host = ScriptHost([TOOLS, ANSWER])
    call_idx = 0

    async def maybe_slow(args: dict[str, Any], state: dict[str, int]) -> None:
        nonlocal call_idx
        call_idx += 1
        if call_idx == 2:
            await slow_round(args, state)

    host.on_call_round = maybe_slow
    task = asyncio.create_task(rl.run_round_loop(host, DEFAULT_CFG, cancel_event=cancel))
    await entered.wait()
    cancel.set()
    res = await task
    assert aborted is True
    assert res.status == "cancelled"
    assert res.reason == "cancelled"
    assert res.state["rounds"] == 1
    assert "forced_finish" not in host.operations()


async def test_external_task_cancel_propagates_and_cancels_in_flight_call() -> None:
    entered = asyncio.Event()
    aborted = False

    async def slow_round(_args: dict[str, Any], _state: dict[str, int]) -> None:
        nonlocal aborted
        entered.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            aborted = True
            raise

    host = ScriptHost([ANSWER])
    host.on_call_round = slow_round
    task = asyncio.create_task(rl.run_round_loop(host, DEFAULT_CFG))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert aborted is True
    assert "forced_finish" not in host.operations()


async def test_max_steps_bounds_rounds_and_stops_incomplete() -> None:
    host = ScriptHost([TOOLS, TOOLS, TOOLS, ANSWER])
    cfg = rl.LoopConfig(exploration_budget=10, settlement_budget=3, max_steps=2)
    res = await rl.run_round_loop(host, cfg)
    assert res.status == "incomplete"
    assert res.reason == "max_steps"
    assert res.state["rounds"] == 2
    assert res.state["tool_steps"] == 2
    assert "forced_finish" not in host.operations()


async def test_cost_limit_stops_before_next_round() -> None:
    spent = [0.0]

    def charge(_args: dict[str, Any], _state: dict[str, int]) -> None:
        spent[0] += 0.30

    host = ScriptHost([TOOLS, TOOLS, ANSWER])
    host.on_call_round = charge
    cfg = rl.LoopConfig(exploration_budget=10, max_cost_usd=0.50)
    res = await rl.run_round_loop(host, cfg, cost_spent=lambda: spent[0])
    assert res.status == "incomplete"
    assert res.reason == "cost_limit"
    assert res.state["rounds"] == 2


async def test_timeout_stops_in_flight_model_call_as_incomplete_timeout() -> None:
    aborted = False

    async def hang(_args: dict[str, Any], _state: dict[str, int]) -> None:
        nonlocal aborted
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            aborted = True
            raise

    host = ScriptHost([ANSWER])
    host.on_call_round = hang
    cfg = rl.LoopConfig(exploration_budget=3, timeout_seconds=0.05)
    res = await rl.run_round_loop(host, cfg)
    assert aborted is True
    assert res.status == "incomplete"
    assert res.reason == "timeout"
    assert res.state["rounds"] == 0


@pytest.mark.parametrize("bad_budget", [0, -1, True, False, 1.5, 100_001, "2", None])
async def test_invalid_budgets_rejected_before_invoking_host(bad_budget: Any) -> None:
    host = ScriptHost([ANSWER])
    with pytest.raises(rl.LoopContractError, match="Invalid loop budget"):
        await rl.run_round_loop(
            host,
            {"explorationBudget": bad_budget, "settlementBudget": 1, "emptyRecoveryBudget": 1},
        )
    assert host.calls == []


async def test_invalid_host_output_raises_contract_error() -> None:
    host = ScriptHost([TOOLS])
    host.bad_output["forced_finish"] = {"extraRounds": 2}
    with pytest.raises(rl.LoopContractError, match="forced-finish"):
        await rl.run_round_loop(
            host, {"explorationBudget": 1, "settlementBudget": 0, "emptyRecoveryBudget": 2}
        )

    host2 = ScriptHost([ANSWER])
    host2.bad_output["finish"] = "not-none"
    with pytest.raises(rl.LoopContractError, match="Unexpected result"):
        await rl.run_round_loop(host2, DEFAULT_CFG)


# ── Pause/resume, sandbox recycle checkpoints, and observability ─────────────

async def test_input_required_pause_and_resume_across_turns_preserves_phase_and_budget() -> None:
    saved_snapshots: list[dict[str, Any]] = []
    events: list[rl.LoopEvent] = []

    # Turn 1: round 1 runs tools -> ask_user pauses -> driver returns False from resolve_pause
    host1 = ScriptHost([TOOLS])
    host1.pause = True
    host1.resumed = False
    cfg = rl.LoopConfig(exploration_budget=2, settlement_budget=1, empty_recovery_budget=2)
    res1 = await rl.run_round_loop(
        host1,
        cfg,
        on_checkpoint=lambda cp: saved_snapshots.append(cp.to_dict()),
        on_event=events.append,
    )
    assert res1.status == "incomplete"
    assert res1.reason == "input_required"
    assert saved_snapshots
    persisted = json.loads(json.dumps(saved_snapshots[-1]))

    # Turn 2: fresh process after user supplies input_response; resumes from persisted checkpoint.
    # Notice `first` must be False on the resumed round, and exploration_rounds continues from 1 -> 2.
    host2 = ScriptHost([TOOLS, ANSWER])
    res2 = await rl.run_round_loop(host2, cfg, initial_state=persisted)
    assert res2.status == "completed"
    assert res2.state["rounds"] == 3
    assert res2.state["exploration_rounds"] == 2
    assert res2.state["settlement_rounds"] == 1
    assert res2.state["tool_steps"] == 2
    assert host2.calls[0] == (
        "call_round",
        {"settling": False, "first": False},
        {
            "rounds": 1,
            "exploration_rounds": 1,
            "settlement_rounds": 0,
            "tool_steps": 1,
            "reasoning_budget_recoveries": 0,
        },
    )
    assert "begin_settlement" in host2.operations()
    assert any(
        ev.kind == "stopped" and ev.detail["status"] == "incomplete" and ev.detail["reason"] == "input_required"
        for ev in events
    )


async def test_recycle_resume_preserves_internal_guards_like_finish_redirect_used() -> None:
    """If a sandbox recycles after one finish redirect, the resumed turn must NOT allow a second."""
    snapshots: list[dict[str, Any]] = []
    cancel = asyncio.Event()

    # Turn 1: round 1 gets redirected once, checkpointed, then turn is recycled/stopped before round 2
    host1 = ScriptHost([ANSWER, ANSWER])
    host1.redirect = True
    cfg = rl.LoopConfig(exploration_budget=3, settlement_budget=1)

    def stop_after_first_checkpoint(cp: rl.LoopCheckpoint) -> None:
        snapshots.append(cp.to_dict())
        cancel.set()

    res1 = await rl.run_round_loop(
        host1, cfg, cancel_event=cancel, on_checkpoint=stop_after_first_checkpoint
    )
    assert res1.status == "cancelled"
    assert snapshots[-1]["finish_redirect_used"] is True

    # Turn 2: resumed from disk after recycle; a second redirect must immediately reject_finish
    host2 = ScriptHost([ANSWER])
    host2.redirect = True
    res2 = await rl.run_round_loop(host2, cfg, initial_state=snapshots[-1])
    assert res2.status == "incomplete"
    assert res2.reason == "finish_rejected"
    assert host2.operations() == ["call_round", "check_finish", "reject_finish"]


async def test_cancel_wins_when_cancelled_host_raises_non_cancelled_error() -> None:
    """If a host call raises RuntimeError while being cancelled, stop reason and checkpoint win."""
    cancel = asyncio.Event()
    checkpoints: list[rl.LoopCheckpoint] = []

    class _RaiseOnCancelHost:
        async def invoke(self, operation: str, args: dict[str, Any], state: dict[str, int]) -> Any:
            if operation == "call_round":
                return dict(TOOLS)
            if operation == "dispatch_tools":
                try:
                    cancel.set()
                    await asyncio.sleep(5)
                except asyncio.CancelledError as exc:
                    raise RuntimeError("subprocess already gone") from exc
            raise AssertionError(f"unexpected operation: {operation}")

    res = await rl.run_round_loop(
        _RaiseOnCancelHost(),
        rl.LoopConfig(exploration_budget=3, settlement_budget=1),
        cancel_event=cancel,
        on_checkpoint=checkpoints.append,
    )
    assert res.status == "cancelled"
    assert res.reason == "cancelled"
    assert checkpoints and checkpoints[-1].rounds == 1


async def test_empty_recovery_exhaustion_stops_at_cost_limit_without_forced_finish() -> None:
    """An empty round that reaches max_cost_usd must not trigger an extra forced_finish call."""
    spent = 0.0

    class _CostHost(ScriptHost):
        async def invoke(self, operation: str, args: dict[str, Any], state: dict[str, int]) -> Any:
            nonlocal spent
            if operation == "call_round":
                spent += 1.0
            return await super().invoke(operation, args, state)

    host = _CostHost([EMPTY])
    res = await rl.run_round_loop(
        host,
        rl.LoopConfig(exploration_budget=3, settlement_budget=1, empty_recovery_budget=1, max_cost_usd=1.0),
        cost_spent=lambda: spent,
    )
    assert res.status == "incomplete"
    assert res.reason == "cost_limit"
    assert spent == 1.0
    assert "forced_finish" not in host.operations()


@pytest.mark.parametrize(
    "bad_cp",
    [
        "not-a-dict",
        {"version": 99},
        {
            "version": 1,
            "rounds": -1,
            "exploration_rounds": 0,
            "settlement_rounds": 0,
            "tool_steps": 0,
            "reasoning_budget_recoveries": 0,
            "empty_recoveries": 0,
            "settlement_started": False,
            "finish_redirect_used": False,
            "recovery_used": False,
        },
        {
            "version": 1,
            "rounds": True,
            "exploration_rounds": 0,
            "settlement_rounds": 0,
            "tool_steps": 0,
            "reasoning_budget_recoveries": 0,
            "empty_recoveries": 0,
            "settlement_started": False,
            "finish_redirect_used": False,
            "recovery_used": False,
        },
        {
            "version": 1,
            "rounds": 1,
            "exploration_rounds": 1,
            "settlement_rounds": 1,
            "tool_steps": 0,
            "reasoning_budget_recoveries": 0,
            "empty_recoveries": 0,
            "settlement_started": False,
            "finish_redirect_used": False,
            "recovery_used": False,
        },
        {
            "version": 1,
            "rounds": 1,
            "exploration_rounds": 1,
            "settlement_rounds": 0,
            "tool_steps": 2,
            "reasoning_budget_recoveries": 0,
            "empty_recoveries": 0,
            "settlement_started": False,
            "finish_redirect_used": False,
            "recovery_used": False,
        },
        {
            "version": 1,
            "rounds": 0,
            "exploration_rounds": 0,
            "settlement_rounds": 0,
            "tool_steps": 0,
            "reasoning_budget_recoveries": 0,
            "empty_recoveries": 0,
            "settlement_started": "yes",
            "finish_redirect_used": False,
            "recovery_used": False,
        },
    ],
)
def test_checkpoint_from_dict_rejects_corrupted_or_tampered_data(bad_cp: Any) -> None:
    with pytest.raises(rl.LoopContractError):
        rl.LoopCheckpoint.from_dict(bad_cp)


async def test_max_steps_blocks_empty_recovery_forced_finish_past_cap() -> None:
    host = ScriptHost([EMPTY, EMPTY])
    cfg = rl.LoopConfig(exploration_budget=5, empty_recovery_budget=2, max_steps=2)
    res = await rl.run_round_loop(host, cfg)
    assert res.status == "incomplete"
    assert res.reason == "max_steps"
    assert res.state["rounds"] == 2
    assert "forced_finish" not in host.operations()


async def test_resumed_turn_max_steps_applies_to_current_request_without_deadlocking() -> None:
    saved = rl.LoopCheckpoint(rounds=3, exploration_rounds=3, tool_steps=3).to_dict()
    host = ScriptHost([TOOLS, ANSWER])
    cfg = rl.LoopConfig(exploration_budget=10, settlement_budget=2, max_steps=2)
    res = await rl.run_round_loop(host, cfg, initial_state=saved)
    assert res.status == "completed"
    assert res.state["rounds"] == 5
    assert res.state["tool_steps"] == 4


async def test_contract_error_on_later_round_propagates_with_catch_all_classifier() -> None:
    host = ScriptHost([TOOLS, {"hasTools": "not-a-bool"}])
    with pytest.raises(rl.LoopContractError, match="call_round"):
        await rl.run_round_loop(
            host,
            DEFAULT_CFG,
            classify_error=lambda exc: rl.HostError(str(exc), cause=exc),
        )
    assert "forced_finish" not in host.operations()


async def test_raise_reasoning_budget_returning_normally_raises_contract_error() -> None:
    exhausted = {**EMPTY, "reasoningBudgetExhausted": True}
    host = ScriptHost([exhausted, exhausted])
    host.bad_output["raise_reasoning_budget"] = None
    with pytest.raises(rl.LoopContractError, match="terminate with an error"):
        await rl.run_round_loop(host, DEFAULT_CFG)


async def test_cost_spent_nan_raises_contract_error() -> None:
    host = ScriptHost([ANSWER])
    cfg = rl.LoopConfig(exploration_budget=2, max_cost_usd=1.0)
    with pytest.raises(rl.LoopContractError, match="cost_spent"):
        await rl.run_round_loop(host, cfg, cost_spent=lambda: float("nan"))


async def test_async_event_and_checkpoint_callbacks_are_awaited() -> None:
    seen_events: list[str] = []
    seen_cps: list[int] = []

    async def on_ev(ev: rl.LoopEvent) -> None:
        await asyncio.sleep(0)
        seen_events.append(ev.kind)

    async def on_cp(cp: rl.LoopCheckpoint) -> None:
        await asyncio.sleep(0)
        seen_cps.append(cp.rounds)

    host = ScriptHost([TOOLS, ANSWER])
    res = await rl.run_round_loop(host, DEFAULT_CFG, on_event=on_ev, on_checkpoint=on_cp)
    assert res.status == "completed"
    assert "round_start" in seen_events and seen_events[-1] == "stopped"
    assert seen_cps == [1, 2]


async def test_host_mutating_state_dict_does_not_corrupt_scheduler_counters() -> None:
    class MutatingHost(ScriptHost):
        async def invoke(self, operation: str, args: dict[str, Any], state: dict[str, int]) -> Any:
            state["rounds"] = 999
            state["tool_steps"] = -5
            return await super().invoke(operation, args, state)

    host = MutatingHost([TOOLS, ANSWER])
    res = await rl.run_round_loop(host, DEFAULT_CFG)
    assert res.status == "completed"
    assert res.state["rounds"] == 2
    assert res.state["tool_steps"] == 1

