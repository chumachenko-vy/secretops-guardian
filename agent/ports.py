"""Контракти між workflow та рештою модулів.

Workflow знає лише ці інтерфейси. Пам'ять, executor і outbox реалізуються
окремо, а до того їх замінюють заглушки з stubs.py.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from agent.policy import Decision, Evidence


@dataclass
class Event:
    source: str
    source_event_id: str
    type: str
    subject: str
    signature: str
    data: dict = field(default_factory=dict)


@dataclass
class Findings:
    """Зібрані факти й діагноз. Значень секретів тут бути не може."""

    cause: str
    resolved: bool = False
    evidence: list[Evidence] = field(default_factory=list)
    proposed_operation: str | None = None
    days_left: float | None = None
    in_use: bool = True
    active_leak: bool = False
    outage: bool = False
    source_stale: bool = False
    inaction_cost: int = 1
    affected: int = 1
    secret_still_used_by: list[str] = field(default_factory=list)
    transient: bool = False
    external_owner: bool = False


@dataclass
class Context:
    """Що вже відомо про об'єкт з попередніх інцидентів."""

    reissues_last_day: int = 0
    facts: list[dict] = field(default_factory=list)


@dataclass
class Message:
    key: str
    subject: str
    kind: str
    text: str
    delivery: str
    approval_id: str | None = None


class ActionStatus(StrEnum):
    NEW = "new"
    STARTED = "started"
    DONE = "done"


class Investigator(Protocol):
    async def investigate(
        self, subject: str, events: list[Event], context: Context
    ) -> Findings: ...


class Memory(Protocol):
    """Усі методи мають бути безпечними до повторного виклику з тими самими даними."""

    async def load_context(self, subject: str) -> Context: ...
    async def save_decision(self, incident_id: str, number: int, decision: Decision) -> None: ...
    async def begin_action(self, key: str) -> ActionStatus: ...
    async def finish_action(self, key: str, result: str) -> None: ...


class Executor(Protocol):
    async def already_applied(self, operation: str, subject: str) -> bool: ...
    async def apply(self, operation: str, subject: str, key: str) -> None: ...


class Outbox(Protocol):
    """Повторне повідомлення з тим самим key не надсилається."""

    async def send(self, message: Message) -> None: ...
