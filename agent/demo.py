"""Сценарій 2 на локальному Temporal: зависла видача сертифіката.

Потрібен сервер на localhost:7233. Запуск: python -m agent.demo
"""

import asyncio

from temporalio.client import Client
from temporalio.worker import Worker

from agent.activities import Activities
from agent.policy import Evidence
from agent.ports import Event, Findings
from agent.stubs import StubExecutor, StubInvestigator, StubMemory, StubOutbox
from agent.workflows import TASK_QUEUE, IncidentInput, IncidentWorkflow, Timers

SUBJECT = "cert/shop/web-tls"


async def main() -> None:
    client = await Client.connect("localhost:7233")
    memory, outbox = StubMemory(), StubOutbox()
    executor = StubExecutor(crash_after_apply=True)

    def answer(_: int) -> Findings:
        return Findings(
            cause="order_errored",
            resolved="delete_order" in executor.applied,
            evidence=[Evidence("cert-manager"), Evidence("http01-probe")],
            proposed_operation="delete_order",
            days_left=12,
        )

    activities = Activities(StubInvestigator(answer), memory, executor, outbox)
    event = Event("cert-manager", "cm-2001", "certificate.order_failed", SUBJECT, "order_errored")
    async with Worker(
        client, task_queue=TASK_QUEUE, workflows=[IncidentWorkflow], activities=activities.all()
    ):
        handle = await client.start_workflow(
            IncidentWorkflow.run,
            IncidentInput(SUBJECT, Timers(verify_s=10)),
            id=f"incident-{SUBJECT}",
            task_queue=TASK_QUEUE,
            start_signal="add_events",
            start_signal_args=[[event]],
        )
        print(f"Запущено {handle.id}, перевірка результату через 10 с")
        print("Підсумок:", await handle.result())

    for (_, number), d in memory.decisions.items():
        print(f"Рішення {number}: {d.action} (правило {d.rule}): {d.reason}")
    print("Виконано дій:", len(executor.applied), executor.applied)
    for message in outbox.messages.values():
        print(f"Повідомлення [{message.kind}]: {message.text}")


if __name__ == "__main__":
    asyncio.run(main())
