"""Generic round-level agent loop scheduler, independent of any runtime or provider.

Drives a host that executes one round at a time (LLM call, tool dispatch, finish checks,
bounded settlement, recovery) through a single `host.invoke(operation, args, state)` boundary.
The host owns messages, credentials, and tool effects; this module owns round counters,
phase transitions, budgets, cancellation, and explicit terminal reasons.

Invariants:
  * Stdlib only — zero runtime-specific imports. Backend exceptions are classified by the caller
    via `HostError` or a `classify_error` callback.
  * Outer request bounds (`max_steps`, `max_cost_usd`, `timeout_seconds`, `cancel_event`) are
    checked before each round and enforced on in-flight host calls.
  * Non-normal exits always report `status="incomplete"` (or `"cancelled"`) with a specific
    `reason`: a forced finish, rejected finish, budget hit, or unresolved pause never reads as
    `completed`.
  * Full scheduler state (counters plus internal phase/guard flags) serializes via
    `LoopCheckpoint` and is strictly validated on load (`from_dict`), since checkpoints inside a
    session workspace are treated as untrusted input.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import inspect
import math
import time
from collections.abc import Callable, Mapping
from typing import Any, Literal, Protocol

__all__ = [
    "HostError",
    "LoopCheckpoint",
    "LoopConfig",
    "LoopContractError",
    "LoopEvent",
    "LoopHost",
    "LoopResult",
    "LoopStatus",
    "run_round_loop",
]

_MAX_BUDGET = 100_000
_CHECKPOINT_VERSION = 1
_MISSING = object()

_COUNTER_KEYS = (
    "rounds",
    "exploration_rounds",
    "settlement_rounds",
    "tool_steps",
    "reasoning_budget_recoveries",
)
_BOOL_FIELDS: dict[str, tuple[str, ...]] = {
    "prepare_recovery": ("available", "rejected"),
    "call_round": ("hasTools", "hasText", "truncated", "reasoningBudgetExhausted"),
    "check_finish": ("redirect", "override"),
    "dispatch_tools": ("pause",),
    "after_tools": ("override", "terminate"),
}
_VOID_OPS = frozenset({
    "begin_settlement",
    "continue_truncated",
    "recover_empty",
    "redirect_finish",
    "reject_finish",
    "finish",
    "terminate",
})

LoopStatus = Literal["completed", "incomplete", "cancelled"]


class LoopContractError(ValueError):
    """Raised when config, checkpoint data, or a host result violates the loop contract."""


class HostError(Exception):
    """Host-classified failure from `call_round`.

    `fatal=True` (e.g. a missing prerequisite) and `partial_response=True` (visible output already
    streamed) propagate instead of triggering a salvage `forced_finish`.
    """

    def __init__(
        self,
        message: str,
        *,
        fatal: bool = False,
        partial_response: bool = False,
        cause: BaseException | None = None,
    ) -> None:
        super().__init__(message)
        self.fatal = bool(fatal)
        self.partial_response = bool(partial_response)
        self.cause = cause


class LoopHost(Protocol):
    async def invoke(self, operation: str, args: dict[str, Any], state: dict[str, int]) -> Any: ...


@dataclasses.dataclass(frozen=True, slots=True)
class LoopConfig:
    """Budgets governing a single turn's loop."""

    exploration_budget: int
    settlement_budget: int = 3
    empty_recovery_budget: int = 2
    # Per-call hard ceiling on rounds executed in this invocation (on a fresh turn, equals total
    # rounds; on a resumed turn after input_required/recycle, bounds rounds spent by this request
    # rather than immediately deadlocking when initial_state.rounds >= max_steps).
    max_steps: int | None = None
    max_cost_usd: float | None = None
    timeout_seconds: float | None = None

    def __post_init__(self) -> None:
        _check_int("exploration_budget", self.exploration_budget, 1, _MAX_BUDGET)
        _check_int("settlement_budget", self.settlement_budget, 0, _MAX_BUDGET)
        _check_int("empty_recovery_budget", self.empty_recovery_budget, 1, _MAX_BUDGET)
        if self.max_steps is not None:
            _check_int("max_steps", self.max_steps, 1, _MAX_BUDGET)
        if self.max_cost_usd is not None:
            _check_positive_float("max_cost_usd", self.max_cost_usd)
        if self.timeout_seconds is not None:
            _check_positive_float("timeout_seconds", self.timeout_seconds)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> LoopConfig:
        """Accept either snake_case or DeepTutor's camelCase budget keys."""
        if not isinstance(raw, Mapping):
            raise LoopContractError("Missing loop config")

        def pick(snake: str, camel: str, default: Any = _MISSING) -> Any:
            if snake in raw:
                return raw[snake]
            if camel in raw:
                return raw[camel]
            if default is not _MISSING:
                return default
            raise LoopContractError(f"Invalid loop budget: {snake}")

        return cls(
            exploration_budget=pick("exploration_budget", "explorationBudget"),
            settlement_budget=pick("settlement_budget", "settlementBudget", 3),
            empty_recovery_budget=pick("empty_recovery_budget", "emptyRecoveryBudget", 2),
            max_steps=pick("max_steps", "maxSteps", None),
            max_cost_usd=pick("max_cost_usd", "maxCostUsd", None),
            timeout_seconds=pick("timeout_seconds", "timeoutSeconds", None),
        )


@dataclasses.dataclass(slots=True)
class LoopCheckpoint:
    """Serializable scheduler state persisted across sandbox recycles and `input_required` pauses."""

    rounds: int = 0
    exploration_rounds: int = 0
    settlement_rounds: int = 0
    tool_steps: int = 0
    reasoning_budget_recoveries: int = 0
    settlement_started: bool = False
    empty_recoveries: int = 0
    finish_redirect_used: bool = False
    recovery_used: bool = False

    def counters(self) -> dict[str, int]:
        return {k: getattr(self, k) for k in _COUNTER_KEYS}

    def copy(self) -> LoopCheckpoint:
        return dataclasses.replace(self)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": _CHECKPOINT_VERSION,
            **self.counters(),
            "settlement_started": self.settlement_started,
            "empty_recoveries": self.empty_recoveries,
            "finish_redirect_used": self.finish_redirect_used,
            "recovery_used": self.recovery_used,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> LoopCheckpoint:
        """Strictly validate a persisted checkpoint (treated as untrusted workspace data)."""
        if not isinstance(raw, Mapping):
            raise LoopContractError("Invalid loop checkpoint: expected mapping")
        version = raw.get("version")
        if not _is_int(version) or version != _CHECKPOINT_VERSION:
            raise LoopContractError(f"Unsupported loop checkpoint version: {version!r}")

        limit = _MAX_BUDGET * 10
        ints: dict[str, int] = {}
        for key in (*_COUNTER_KEYS, "empty_recoveries"):
            val = raw.get(key)
            _check_int(f"checkpoint.{key}", val, 0, limit)
            ints[key] = val

        bools: dict[str, bool] = {}
        for key in ("settlement_started", "finish_redirect_used", "recovery_used"):
            val = raw.get(key)
            if not isinstance(val, bool):
                raise LoopContractError(f"Invalid loop checkpoint flag: {key}")
            bools[key] = val

        if ints["exploration_rounds"] + ints["settlement_rounds"] > ints["rounds"]:
            raise LoopContractError("Invalid loop checkpoint: phase rounds exceed total rounds")
        if ints["tool_steps"] > ints["rounds"]:
            raise LoopContractError("Invalid loop checkpoint: tool steps exceed total rounds")
        return cls(**ints, **bools)


@dataclasses.dataclass(frozen=True, slots=True)
class LoopEvent:
    """Structured scheduler event emitted for turn traces."""

    kind: str
    round_index: int
    settling: bool
    detail: dict[str, Any] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True, slots=True)
class LoopResult:
    """Terminal outcome of `run_round_loop`."""

    state: dict[str, int]
    checkpoint: LoopCheckpoint
    status: LoopStatus
    reason: str
    error: str = ""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_int(name: str, value: Any, low: int, high: int) -> None:
    if not _is_int(value) or value < low or value > high:
        raise LoopContractError(f"Invalid loop budget: {name}")


def _check_positive_float(name: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LoopContractError(f"Invalid loop budget: {name}")
    if not math.isfinite(value) or value <= 0:
        raise LoopContractError(f"Invalid loop budget: {name}")


def _validate_output(operation: str, value: Any) -> Any:
    """Validate host return shapes at the boundary (parity with DeepTutor's contracts.ts)."""
    if operation in _BOOL_FIELDS:
        if not isinstance(value, Mapping):
            raise LoopContractError(f"Invalid result for {operation}")
        for field in _BOOL_FIELDS[operation]:
            if not isinstance(value.get(field), bool):
                raise LoopContractError(f"Invalid result for {operation}: {field}")
        if operation == "call_round" and "recoveryRejected" in value:
            if not isinstance(value["recoveryRejected"], bool):
                raise LoopContractError("Invalid result for call_round: recoveryRejected")
        return value
    if operation == "resolve_pause":
        if not isinstance(value, bool):
            raise LoopContractError("Invalid pause result")
        return value
    if operation == "forced_finish":
        if not isinstance(value, Mapping):
            raise LoopContractError("Invalid forced-finish accounting")
        extra = value.get("extraRounds")
        if not _is_int(extra) or extra not in (0, 1):
            raise LoopContractError("Invalid forced-finish accounting")
        return value
    if operation == "raise_reasoning_budget":
        raise LoopContractError("Budget exhaustion must terminate with an error")
    if operation in _VOID_OPS:
        if value is not None:
            raise LoopContractError(f"Unexpected result for {operation}")
        return None
    raise LoopContractError(f"Unknown host operation: {operation}")


class _LoopHalt(Exception):
    def __init__(self, status: LoopStatus, reason: str) -> None:
        super().__init__(reason)
        self.status: LoopStatus = status
        self.reason = reason


async def _maybe_await(cb: Callable[..., Any] | None, arg: Any) -> None:
    if cb is None:
        return
    res = cb(arg)
    if inspect.isawaitable(res):
        await res


async def _cancel_task(task: asyncio.Task[Any] | None) -> None:
    if task is None or task.done():
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task


class _LoopRunner:
    def __init__(
        self,
        host: LoopHost,
        config: LoopConfig,
        checkpoint: LoopCheckpoint,
        *,
        cancel_event: asyncio.Event | None,
        cost_spent: Callable[[], float] | None,
        classify_error: Callable[[Exception], HostError | None] | None,
        on_event: Callable[[LoopEvent], Any] | None,
        on_checkpoint: Callable[[LoopCheckpoint], Any] | None,
        clock: Callable[[], float],
    ) -> None:
        self.host = host
        self.config = config
        self.cp = checkpoint
        self.cancel_event = cancel_event
        self.cost_spent = cost_spent
        self.classify_error = classify_error
        self.on_event = on_event
        self.on_checkpoint = on_checkpoint
        self.clock = clock
        self.start_rounds = checkpoint.rounds
        self.deadline = (
            clock() + config.timeout_seconds if config.timeout_seconds is not None else None
        )

    async def _emit(self, kind: str, settling: bool, **detail: Any) -> None:
        await _maybe_await(
            self.on_event,
            LoopEvent(kind=kind, round_index=self.cp.rounds, settling=settling, detail=detail),
        )

    async def _save_checkpoint(self) -> None:
        await _maybe_await(self.on_checkpoint, self.cp.copy())

    async def _stop(
        self, status: LoopStatus, reason: str, settling: bool, error: str = ""
    ) -> LoopResult:
        await self._emit("stopped", settling, status=status, reason=reason, error=error)
        await self._save_checkpoint()
        snap = self.cp.copy()
        return LoopResult(snap.counters(), snap, status, reason, error)

    def _check_cancel_or_deadline(self) -> None:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise _LoopHalt("cancelled", "cancelled")
        if self.deadline is not None and self.clock() >= self.deadline:
            raise _LoopHalt("incomplete", "timeout")

    def _rounds_this_run(self) -> int:
        return self.cp.rounds - self.start_rounds

    def _check_budget_limits(self) -> str | None:
        if self.config.max_steps is not None and self._rounds_this_run() >= self.config.max_steps:
            return "max_steps"
        if self.config.max_cost_usd is not None and self.cost_spent is not None:
            spent = self.cost_spent()
            if isinstance(spent, bool) or not isinstance(spent, (int, float)) or not math.isfinite(spent):
                raise LoopContractError("Invalid cost_spent value")
            if spent >= self.config.max_cost_usd:
                return "cost_limit"
        return None

    async def _invoke(self, operation: str, **args: Any) -> Any:
        self._check_cancel_or_deadline()
        state = self.cp.counters()

        if self.cancel_event is None and self.deadline is None:
            return _validate_output(operation, await self.host.invoke(operation, args, state))

        remaining = None if self.deadline is None else max(0.0, self.deadline - self.clock())
        invoke_task = asyncio.create_task(self.host.invoke(operation, args, state))
        cancel_task = (
            asyncio.create_task(self.cancel_event.wait()) if self.cancel_event is not None else None
        )
        waiters = {invoke_task} | ({cancel_task} if cancel_task is not None else set())

        try:
            done, _ = await asyncio.wait(
                waiters, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
            )
            if invoke_task not in done:
                await _cancel_task(invoke_task)
                if self.cancel_event is not None and self.cancel_event.is_set():
                    raise _LoopHalt("cancelled", "cancelled")
                raise _LoopHalt("incomplete", "timeout")
            if self.cancel_event is not None and self.cancel_event.is_set():
                with contextlib.suppress(BaseException):
                    invoke_task.result()
                raise _LoopHalt("cancelled", "cancelled")
            value = invoke_task.result()
        finally:
            await _cancel_task(invoke_task)
            await _cancel_task(cancel_task)

        self._check_cancel_or_deadline()
        return _validate_output(operation, value)

    async def _force_finish(
        self, reason: Literal["budget", "error"] = "budget", error: str = "", *, settling: bool
    ) -> LoopResult:
        res = await self._invoke("forced_finish", reason=reason, error=error)
        self.cp.rounds += res["extraRounds"]
        stop_reason = "forced_finish_error" if reason == "error" else "forced_finish_budget"
        return await self._stop("incomplete", stop_reason, settling, error=error)

    async def _prepare_settlement(self) -> LoopResult | None:
        if self.cp.settlement_rounds >= self.config.settlement_budget:
            if self.cp.recovery_used:
                await self._invoke("reject_finish")
                return await self._stop("incomplete", "finish_rejected", True)
            recovery = await self._invoke("prepare_recovery")
            await self._emit(
                "recovery_prepare",
                True,
                available=recovery["available"],
                rejected=recovery["rejected"],
            )
            if recovery["rejected"]:
                await self._invoke("reject_finish")
                return await self._stop("incomplete", "finish_rejected", True)
            if not recovery["available"]:
                return await self._force_finish("budget", settling=True)
            self.cp.recovery_used = True

        if not self.cp.settlement_started:
            await self._invoke("begin_settlement")
            self.cp.settlement_started = True
            await self._emit("settlement_begin", True)
        return None

    async def _handle_no_tools(
        self, round_facts: Mapping[str, Any], *, settling: bool
    ) -> LoopResult | None:
        if round_facts["truncated"] or round_facts["reasoningBudgetExhausted"]:
            if round_facts["reasoningBudgetExhausted"]:
                if self.cp.reasoning_budget_recoveries >= 1:
                    await self._invoke("raise_reasoning_budget")
                self.cp.reasoning_budget_recoveries += 1
            await self._invoke("continue_truncated")
            await self._emit(
                "continue_truncated",
                settling,
                reasoning_budget_exhausted=round_facts["reasoningBudgetExhausted"],
            )
            await self._save_checkpoint()
            return None

        if not round_facts["hasText"]:
            self.cp.empty_recoveries += 1
            force = self.cp.empty_recoveries >= self.config.empty_recovery_budget
            await self._invoke("recover_empty", force=force)
            await self._emit("recover_empty", settling, force=force)
            if force:
                budget_hit = self._check_budget_limits()
                if budget_hit is not None:
                    return await self._stop("incomplete", budget_hit, settling)
                return await self._force_finish("budget", settling=settling)
            await self._save_checkpoint()
            return None

        decision = await self._invoke("check_finish")
        if decision["redirect"]:
            if self.cp.finish_redirect_used:
                await self._invoke("reject_finish")
                return await self._stop("incomplete", "finish_rejected", settling)
            self.cp.finish_redirect_used = True
            await self._invoke("redirect_finish")
            await self._emit("redirect_finish", settling)
            await self._save_checkpoint()
            return None

        await self._invoke("finish", override=decision["override"])
        return await self._stop("completed", "completed", settling)

    async def _handle_tools(self, *, settling: bool) -> LoopResult | None:
        dispatch = await self._invoke("dispatch_tools")
        self.cp.tool_steps += 1
        await self._emit("tools_dispatched", settling, pause=dispatch["pause"])

        if dispatch["pause"]:
            if await self._invoke("resolve_pause"):
                await self._save_checkpoint()
                return None
            return await self._stop("incomplete", "input_required", settling)

        decision = await self._invoke("after_tools")
        if decision["override"]:
            await self._invoke("finish", override=True)
            return await self._stop("completed", "completed", settling)
        if decision["terminate"]:
            await self._invoke("terminate")
            return await self._stop("completed", "terminated", settling)

        await self._save_checkpoint()
        return None

    async def run(self) -> LoopResult:
        settling = False
        try:
            while True:
                self._check_cancel_or_deadline()
                budget_hit = self._check_budget_limits()
                if budget_hit is not None:
                    return await self._stop("incomplete", budget_hit, settling)

                settling = self.cp.exploration_rounds >= self.config.exploration_budget
                if settling:
                    early = await self._prepare_settlement()
                    if early is not None:
                        return early

                await self._emit("round_start", settling, first=self.cp.rounds == 0)
                try:
                    round_facts = await self._invoke(
                        "call_round", settling=settling, first=self.cp.rounds == 0
                    )
                except (_LoopHalt, LoopContractError):
                    raise
                except Exception as exc:
                    self._check_cancel_or_deadline()
                    classified = (
                        exc
                        if isinstance(exc, HostError)
                        else (self.classify_error(exc) if self.classify_error else None)
                    )
                    if (
                        classified is None
                        or classified.fatal
                        or classified.partial_response
                        or self.cp.rounds == 0
                    ):
                        raise
                    budget_hit = self._check_budget_limits()
                    if budget_hit is not None:
                        return await self._stop("incomplete", budget_hit, settling)
                    return await self._force_finish("error", str(classified), settling=settling)

                self.cp.rounds += 1
                if settling:
                    self.cp.settlement_rounds += 1
                else:
                    self.cp.exploration_rounds += 1

                if round_facts.get("recoveryRejected"):
                    await self._invoke("reject_finish")
                    return await self._stop("incomplete", "finish_rejected", settling)

                done = (
                    await self._handle_no_tools(round_facts, settling=settling)
                    if not round_facts["hasTools"]
                    else await self._handle_tools(settling=settling)
                )
                if done is not None:
                    return done
        except _LoopHalt as halt:
            return await self._stop(halt.status, halt.reason, settling)


async def run_round_loop(
    host: LoopHost,
    config: LoopConfig | Mapping[str, Any],
    *,
    initial_state: LoopCheckpoint | Mapping[str, Any] | None = None,
    cancel_event: asyncio.Event | None = None,
    cost_spent: Callable[[], float] | None = None,
    classify_error: Callable[[Exception], HostError | None] | None = None,
    on_event: Callable[[LoopEvent], Any] | None = None,
    on_checkpoint: Callable[[LoopCheckpoint], Any] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> LoopResult:
    """Run a round-level agent loop over `host` under HarnessRouter's budgets and stop rules."""
    cfg = config if isinstance(config, LoopConfig) else LoopConfig.from_mapping(config)
    if initial_state is None:
        cp = LoopCheckpoint()
    elif isinstance(initial_state, LoopCheckpoint):
        cp = initial_state.copy()
    else:
        cp = LoopCheckpoint.from_dict(initial_state)

    return await _LoopRunner(
        host,
        cfg,
        cp,
        cancel_event=cancel_event,
        cost_spent=cost_spent,
        classify_error=classify_error,
        on_event=on_event,
        on_checkpoint=on_checkpoint,
        clock=clock,
    ).run()
