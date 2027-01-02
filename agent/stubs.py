"""Заглушки в пам'яті процесу: для тестів і демо, доки немає справжніх модулів."""

from collections.abc import Callable

from agent.policy import Decision
from agent.ports import ActionStatus, Context, Event, Findings, Message


class StubMemory:
    def __init__(self, context: Context | None = None) -> None:
        self.context = context or Context()
        self.decisions: dict[tuple[str, int], Decision] = {}
        self.actions: dict[str, ActionStatus] = {}

    async def load_context(self, subject: str) -> Context:
        return self.context

    async def save_decision(self, incident_id: str, number: int, decision: Decision) -> None:
        self.decisions[incident_id, number] = decision

    async def begin_action(self, key: str) -> ActionStatus:
        status = self.actions.get(key, ActionStatus.NEW)
        if status == ActionStatus.NEW:
            self.actions[key] = ActionStatus.STARTED
        return status

    async def finish_action(self, key: str, result: str) -> None:
        self.actions[key] = ActionStatus.DONE


class StubExecutor:
    """crash_after_apply імітує падіння після зміни, але до запису результату."""

    def __init__(self, crash_after_apply: bool = False) -> None:
        self.applied: list[str] = []
        self._crash = crash_after_apply

    async def already_applied(self, operation: str, subject: str) -> bool:
        return operation in self.applied

    async def apply(self, operation: str, subject: str, key: str) -> None:
        self.applied.append(operation)
        if self._crash:
            self._crash = False
            raise RuntimeError("worker crashed after apply")


class StubOutbox:
    def __init__(self) -> None:
        self.messages: dict[str, Message] = {}

    async def send(self, message: Message) -> None:
        self.messages.setdefault(message.key, message)

    @property
    def kinds(self) -> list[str]:
        return [m.kind for m in self.messages.values()]


class StubInvestigator:
    """Відповідає функцією, яку передав тест, і рахує виклики."""

    def __init__(self, answer: Callable[[int], Findings]) -> None:
        self._answer = answer
        self.calls = 0

    async def investigate(
        self, subject: str, events: list[Event], context: Context
    ) -> Findings:
        self.calls += 1
        return self._answer(self.calls)
