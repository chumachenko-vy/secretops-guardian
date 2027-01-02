"""Один довгоживучий workflow на об'єкт: сертифікат, секрет або джерело подій."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from agent.activities import Activities, DecideRequest, ExecuteRequest
    from agent.policy import Action, Decision
    from agent.ports import Event, Findings, Message

TASK_QUEUE = "secretops-guardian"
URGENT_EVENTS = frozenset({"secret.leaked"})
MAX_BACKOFF_STEPS = 6

STEP = {
    "start_to_close_timeout": timedelta(seconds=60),
    "retry_policy": RetryPolicy(
        initial_interval=timedelta(milliseconds=500),
        maximum_attempts=3,
        non_retryable_error_types=["PermanentError"],
    ),
}
DELIVERY = {
    "start_to_close_timeout": timedelta(seconds=30),
    "retry_policy": RetryPolicy(maximum_interval=timedelta(minutes=5)),
}


@dataclass
class Timers:
    """Тривалості в секундах. Для демо передаються коротші значення."""

    silent_s: float = 30 * 60
    recheck_s: float = 5 * 60
    verify_s: float = 15 * 60
    reminder_s: float = 3 * 24 * 3600
    approval_s: float = 24 * 3600
    escalation_s: float = 15 * 60


@dataclass
class IncidentState:
    events: list[Event] = field(default_factory=list)
    decisions: int = 0
    rechecks: int = 0
    escalations: int = 0
    failed_operations: list[str] = field(default_factory=list)


@dataclass
class IncidentInput:
    subject: str
    timers: Timers = field(default_factory=Timers)
    state: IncidentState = field(default_factory=IncidentState)


@dataclass
class ApprovalResponse:
    approval_id: str
    approved: bool
    by: str


@dataclass
class IncidentStatus:
    subject: str
    last_action: str | None
    reason: str | None
    waiting_until: str | None
    awaiting_approval: str | None
    decisions: int


@workflow.defn
class IncidentWorkflow:
    @workflow.init
    def __init__(self, start: IncidentInput) -> None:
        self._subject = start.subject
        self._timers = start.timers
        self._state = start.state
        self._last: Decision | None = None
        self._deadline: datetime | None = None
        self._awaiting: str | None = None
        self._response: ApprovalResponse | None = None
        self._urgent = False
        self._id = f"{start.subject}#{workflow.info().first_execution_run_id[:8]}"

    @workflow.signal
    def add_events(self, events: list[Event]) -> None:
        known = {(e.source, e.source_event_id) for e in self._state.events}
        for event in events:
            if (event.source, event.source_event_id) in known:
                continue
            known.add((event.source, event.source_event_id))
            self._state.events.append(event)
            self._urgent = self._urgent or event.type in URGENT_EVENTS

    @workflow.signal
    def respond(self, response: ApprovalResponse) -> None:
        if response.approval_id == self._awaiting and self._response is None:
            self._response = response

    @workflow.signal
    def snooze(self, seconds: float) -> None:
        if self._deadline is not None:
            self._deadline = workflow.now() + timedelta(seconds=seconds)

    @workflow.query
    def status(self) -> IncidentStatus:
        return IncidentStatus(
            subject=self._subject,
            last_action=str(self._last.action) if self._last else None,
            reason=self._last.reason if self._last else None,
            waiting_until=self._deadline.isoformat() if self._deadline else None,
            awaiting_approval=self._awaiting,
            decisions=self._state.decisions,
        )

    @workflow.run
    async def run(self, start: IncidentInput) -> str:
        while True:
            findings = await self._investigate()
            if findings.resolved:
                if self._state.escalations:
                    await self._send("resolved", "Проблему усунено", "now")
                return "resolved"
            outcome = await self._handle(await self._decide(findings))
            if outcome:
                return outcome
            if workflow.info().is_continue_as_new_suggested():
                await workflow.wait_condition(workflow.all_handlers_finished)
                workflow.continue_as_new(
                    IncidentInput(self._subject, self._timers, self._state)
                )

    async def _investigate(self) -> Findings:
        self._urgent = False
        try:
            return await workflow.execute_activity_method(
                Activities.investigate, args=[self._subject, self._state.events], **STEP
            )
        except ActivityError:
            return Findings(cause="investigation_failed", source_stale=True, inaction_cost=2)

    async def _decide(self, findings: Findings) -> Decision:
        self._state.decisions += 1
        self._last = await workflow.execute_activity_method(
            Activities.decide_action,
            DecideRequest(
                incident_id=self._id,
                number=self._state.decisions,
                subject=self._subject,
                findings=findings,
                rechecks=self._state.rechecks,
                failed_operations=self._state.failed_operations,
            ),
            **STEP,
        )
        return self._last

    async def _handle(self, decision: Decision) -> str | None:
        timers = self._timers
        match decision.action:
            case Action.SILENT:
                await self._wait(timers.silent_s)
            case Action.RECHECK:
                self._state.rechecks += 1
                await self._wait(timers.recheck_s)
            case Action.DIGEST:
                await self._send("digest", decision.reason, decision.delivery)
                await self._wait(timers.reminder_s)
            case Action.ACT_NOTIFY:
                return await self._execute_and_verify(decision)
            case Action.APPROVAL:
                return await self._ask(decision, "approval", timers.approval_s)
            case Action.ESCALATE:
                step = min(self._state.escalations, MAX_BACKOFF_STEPS)
                self._state.escalations += 1
                return await self._ask(decision, "escalation", timers.escalation_s * 2**step)
        return None

    async def _ask(self, decision: Decision, kind: str, timeout_s: float) -> str | None:
        """Тайм-аут повертає до нового розбору і ніколи не означає згоди."""
        operation = decision.operation
        self._response = None
        self._awaiting = f"{self._id}:{operation}" if operation else None
        await self._send(kind, decision.reason, decision.delivery, self._awaiting)
        await self._wait(
            timeout_s, lambda: self._response is not None, wake_on_urgent=kind != "escalation"
        )
        response, self._response, self._awaiting = self._response, None, None
        if response is None:
            return None
        if not response.approved:
            return "declined"

        findings = await self._investigate()
        if findings.resolved:
            return "resolved"
        fresh = await self._decide(findings)
        if fresh.operation != operation or fresh.action not in (Action.APPROVAL, Action.ESCALATE):
            await self._send("plan_changed", "Стан змінився, схвалення недійсне", "now")
            return None
        return await self._execute_and_verify(fresh)

    async def _execute_and_verify(self, decision: Decision) -> str | None:
        operation = decision.operation
        assert operation is not None
        key = f"{self._id}:{self._state.decisions}:{operation}"
        try:
            await workflow.execute_activity_method(
                Activities.execute, ExecuteRequest(key, operation, self._subject), **STEP
            )
        except ActivityError:
            self._state.failed_operations.append(operation)
            return None
        await self._wait(self._timers.verify_s, wake_on_urgent=False)
        if (await self._investigate()).resolved:
            await self._send("fixed", f"Виконано й перевірено: {operation}", decision.delivery)
            return "resolved"
        self._state.failed_operations.append(operation)
        return None

    async def _send(
        self, kind: str, text: str, delivery: str, approval_id: str | None = None
    ) -> None:
        key = f"{self._id}:{self._state.decisions}:{kind}"
        await workflow.execute_activity_method(
            Activities.send_message,
            Message(key, self._subject, kind, text, delivery, approval_id),
            **DELIVERY,
        )

    async def _wait(
        self,
        seconds: float,
        until: Callable[[], bool] = lambda: False,
        wake_on_urgent: bool = True,
    ) -> None:
        """Очікування, яке можна подовжити чи скоротити сигналом snooze."""

        def awake() -> bool:
            return until() or (wake_on_urgent and self._urgent)

        self._deadline = workflow.now() + timedelta(seconds=seconds)
        while not awake():
            deadline = self._deadline
            remaining = deadline - workflow.now()
            if remaining <= timedelta(0):
                break
            try:
                await workflow.wait_condition(
                    lambda: awake() or self._deadline != deadline, timeout=remaining
                )
            except asyncio.TimeoutError:
                break
        self._deadline = None
