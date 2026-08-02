"""Tests for the dispatcher and the execution engine."""

from __future__ import annotations

import pytest

from core.dispatcher import Dispatcher, ExecutionContext, build_default_dispatcher
from core.executor import (
    AutoApproveConfirmation,
    DenyAllConfirmation,
    ExecutionEngine,
)
from core.models import (
    Action,
    ActionResult,
    ActionType,
    ExecutionError,
    Plan,
    SecurityViolationError,
)


def action(action_type: ActionType = ActionType.SPEAK, **kwargs: object) -> Action:
    parameters = kwargs.pop("parameters", {"text": "hello"})
    return Action(
        action_type=action_type,
        parameters=parameters,  # type: ignore[arg-type]
        description=str(kwargs.pop("description", "test action")),
        **kwargs,  # type: ignore[arg-type]
    )


def engine_with(context: ExecutionContext, dispatcher: Dispatcher) -> ExecutionEngine:
    return ExecutionEngine(dispatcher, context, confirmations=AutoApproveConfirmation())


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------


def test_dispatcher_routes_to_the_registered_handler(context: ExecutionContext) -> None:
    seen: list[Action] = []

    def handler(act: Action, ctx: ExecutionContext) -> ActionResult:
        seen.append(act)
        return ActionResult.ok(act, "done")

    dispatcher = Dispatcher().register(ActionType.SPEAK, handler)
    result = dispatcher.dispatch(action(), context)

    assert result.success and len(seen) == 1


def test_dispatcher_rejects_unregistered_action_types(context: ExecutionContext) -> None:
    with pytest.raises(ExecutionError, match="No handler registered"):
        Dispatcher().dispatch(action(), context)


def test_default_dispatcher_covers_every_action_type() -> None:
    """Every member of the whitelist must have an audited handler."""
    registered = set(build_default_dispatcher().registered_types)
    assert registered == set(ActionType)


# ---------------------------------------------------------------------------
# Execution engine
# ---------------------------------------------------------------------------


def test_executes_actions_in_order(context: ExecutionContext) -> None:
    order: list[str] = []

    def handler(act: Action, ctx: ExecutionContext) -> ActionResult:
        order.append(act.description)
        return ActionResult.ok(act)

    engine = engine_with(context, Dispatcher().register(ActionType.SPEAK, handler))
    report = engine.execute(
        Plan.of([action(description="first"), action(description="second")])
    )

    assert order == ["first", "second"]
    assert report.succeeded and len(report) == 2


def test_empty_plan_is_a_no_op(engine: ExecutionEngine) -> None:
    report = engine.execute(Plan.empty())
    assert len(report) == 0 and report.succeeded


def test_records_duration_for_every_action(context: ExecutionContext) -> None:
    dispatcher = Dispatcher().register(
        ActionType.SPEAK, lambda act, ctx: ActionResult.ok(act)
    )
    report = engine_with(context, dispatcher).execute(Plan.of([action()]))
    assert report.results[0].duration >= 0.0
    assert report.duration >= 0.0


def test_non_critical_failure_continues(context: ExecutionContext) -> None:
    calls: list[str] = []

    def handler(act: Action, ctx: ExecutionContext) -> ActionResult:
        calls.append(act.description)
        if act.description == "bad":
            return ActionResult.fail(act, "nope")
        return ActionResult.ok(act)

    engine = engine_with(context, Dispatcher().register(ActionType.SPEAK, handler))
    report = engine.execute(
        Plan.of([action(description="bad"), action(description="good")])
    )

    assert calls == ["bad", "good"]
    assert not report.succeeded
    assert len(report.failures) == 1


def test_critical_failure_aborts_the_plan(context: ExecutionContext) -> None:
    calls: list[str] = []

    def handler(act: Action, ctx: ExecutionContext) -> ActionResult:
        calls.append(act.description)
        return ActionResult.fail(act, "nope")

    engine = engine_with(context, Dispatcher().register(ActionType.SPEAK, handler))
    report = engine.execute(
        Plan.of(
            [
                action(description="critical", critical=True),
                action(description="never runs"),
            ]
        )
    )

    assert calls == ["critical"]
    assert report.aborted


def test_stop_on_failure_policy_aborts(context: ExecutionContext) -> None:
    from dataclasses import replace

    context.config = replace(
        context.config, execution=replace(context.config.execution, stop_on_failure=True)
    )
    dispatcher = Dispatcher().register(
        ActionType.SPEAK, lambda act, ctx: ActionResult.fail(act, "nope")
    )
    report = engine_with(context, dispatcher).execute(
        Plan.of([action(description="one"), action(description="two")])
    )
    assert len(report) == 1 and report.aborted


def test_handler_exceptions_become_failed_results(context: ExecutionContext) -> None:
    """A crashing handler must never take the assistant down."""

    def handler(act: Action, ctx: ExecutionContext) -> ActionResult:
        raise RuntimeError("boom")

    engine = engine_with(context, Dispatcher().register(ActionType.SPEAK, handler))
    report = engine.execute(Plan.of([action()]))

    assert not report.succeeded
    assert isinstance(report.results[0].exception, RuntimeError)
    assert "boom" in report.results[0].message


def test_security_violations_are_reported_not_raised(context: ExecutionContext) -> None:
    def handler(act: Action, ctx: ExecutionContext) -> ActionResult:
        raise SecurityViolationError("not allowed")

    engine = engine_with(context, Dispatcher().register(ActionType.RUN_COMMAND, handler))
    report = engine.execute(Plan.of([action(ActionType.RUN_COMMAND)]))

    assert not report.succeeded
    assert "not allowed" in report.results[0].message


def test_the_engine_never_speaks(context: ExecutionContext, speaker) -> None:
    """Failures are logged here and spoken once, centrally, by the assistant."""
    dispatcher = Dispatcher().register(
        ActionType.SPEAK, lambda act, ctx: ActionResult.fail(act, "the port never opened")
    )
    report = engine_with(context, dispatcher).execute(Plan.of([action()]))

    assert not report.succeeded
    assert speaker.said == []


def test_unregistered_action_is_a_failure_not_a_crash(context: ExecutionContext) -> None:
    report = engine_with(context, Dispatcher()).execute(Plan.of([action()]))
    assert not report.succeeded
    assert "No handler registered" in report.results[0].message


# ---------------------------------------------------------------------------
# Confirmation
# ---------------------------------------------------------------------------


def test_destructive_actions_require_confirmation(context: ExecutionContext) -> None:
    executed: list[Action] = []
    dispatcher = Dispatcher().register(
        ActionType.GIT_PULL,
        lambda act, ctx: (executed.append(act), ActionResult.ok(act))[1],
    )
    engine = ExecutionEngine(dispatcher, context, confirmations=DenyAllConfirmation())

    report = engine.execute(
        Plan.of([action(ActionType.GIT_PULL, requires_confirmation=True)])
    )

    assert executed == []
    assert report.aborted
    assert "not confirmed" in report.results[0].message


def test_confirmation_can_be_disabled_by_policy(context: ExecutionContext) -> None:
    from dataclasses import replace

    context.config = replace(
        context.config,
        security=replace(context.config.security, confirm_destructive=False),
    )
    executed: list[Action] = []
    dispatcher = Dispatcher().register(
        ActionType.GIT_PULL,
        lambda act, ctx: (executed.append(act), ActionResult.ok(act))[1],
    )
    engine = ExecutionEngine(dispatcher, context, confirmations=DenyAllConfirmation())
    engine.execute(Plan.of([action(ActionType.GIT_PULL, requires_confirmation=True)]))

    assert len(executed) == 1


# ---------------------------------------------------------------------------
# Dry run
# ---------------------------------------------------------------------------


def test_dry_run_executes_nothing(context: ExecutionContext) -> None:
    calls: list[Action] = []
    dispatcher = Dispatcher().register(
        ActionType.SPEAK, lambda act, ctx: (calls.append(act), ActionResult.ok(act))[1]
    )
    context.dry_run = True

    report = engine_with(context, dispatcher).execute(Plan.of([action()]))

    assert calls == []
    assert report.succeeded
    assert "[dry run]" in report.results[0].message
