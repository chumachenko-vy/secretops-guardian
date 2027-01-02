"""Кроки, що торкаються зовнішнього світу. Можуть виконатися більше одного разу."""

from dataclasses import dataclass, field
from datetime import datetime, timezone

from temporalio import activity

from agent.policy import Decision, Situation, decide
from agent.ports import (
    ActionStatus,
    Event,
    Executor,
    Findings,
    Investigator,
    Memory,
    Message,
    Outbox,
)


@dataclass
class DecideRequest:
    incident_id: str
    number: int
    subject: str
    findings: Findings
    rechecks: int = 0
    failed_operations: list[str] = field(default_factory=list)


@dataclass
class ExecuteRequest:
    key: str
    operation: str
    subject: str


class Activities:
    def __init__(
        self,
        investigator: Investigator,
        memory: Memory,
        executor: Executor,
        outbox: Outbox,
        timezone_name: str = "Europe/Kyiv",
    ) -> None:
        self._investigator = investigator
        self._memory = memory
        self._executor = executor
        self._outbox = outbox
        self._timezone = timezone_name

    @activity.defn
    async def investigate(self, subject: str, events: list[Event]) -> Findings:
        context = await self._memory.load_context(subject)
        return await self._investigator.investigate(subject, events, context)

    @activity.defn
    async def decide_action(self, request: DecideRequest) -> Decision:
        context = await self._memory.load_context(request.subject)
        facts = dict(vars(request.findings))
        facts.pop("resolved")
        facts["evidence"] = tuple(facts["evidence"])
        facts["secret_still_used_by"] = tuple(facts["secret_still_used_by"])
        decision = decide(
            Situation(
                now=datetime.now(timezone.utc),
                rechecks=request.rechecks,
                failed_operations=frozenset(request.failed_operations),
                reissues_last_day=context.reissues_last_day,
                **facts,
            ),
            self._timezone,
        )
        await self._memory.save_decision(request.incident_id, request.number, decision)
        return decision

    @activity.defn
    async def execute(self, request: ExecuteRequest) -> str:
        if await self._memory.begin_action(request.key) == ActionStatus.DONE:
            return "already_done"
        if await self._executor.already_applied(request.operation, request.subject):
            result = "already_applied"
        else:
            await self._executor.apply(request.operation, request.subject, request.key)
            result = "applied"
        await self._memory.finish_action(request.key, result)
        return result

    @activity.defn
    async def send_message(self, message: Message) -> None:
        await self._outbox.send(message)

    def all(self) -> list:
        return [self.investigate, self.decide_action, self.execute, self.send_message]
