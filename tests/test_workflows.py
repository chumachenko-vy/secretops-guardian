"""Поведінка IncidentWorkflow на справжньому Temporal dev server із короткими таймерами.

За замовчуванням SDK сам завантажує сервер. Щоб узяти локальний, задайте TEMPORAL_CLI.
"""

import asyncio
import os
from contextlib import asynccontextmanager
from uuid import uuid4

from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Replayer, Worker

from agent.activities import Activities
from agent.policy import Evidence
from agent.ports import Event, Findings
from agent.stubs import StubExecutor, StubInvestigator, StubMemory, StubOutbox
from agent.workflows import ApprovalResponse, IncidentInput, IncidentWorkflow, Timers

FAST = Timers(
    silent_s=0.3, recheck_s=0.3, verify_s=0.3, reminder_s=0.5, approval_s=30, escalation_s=30
)
SOURCES = [Evidence("cert-manager"), Evidence("probe")]


def stuck_order(**changes):
    facts = dict(cause="order_errored", evidence=SOURCES, days_left=12,
                 proposed_operation="delete_order")
    return Findings(**(facts | changes))


def orphan(**changes):
    facts = dict(cause="service_retired", evidence=SOURCES, in_use=False,
                 proposed_operation="delete_certificate")
    return Findings(**(facts | changes))


def event(number, type_="certificate.order_failed"):
    return Event("test", f"e-{number}", type_, "cert/a/b", "x")


class Lab:
    def __init__(self, client, answer, executor=None):
        self.client = client
        self.queue = f"test-{uuid4()}"
        self.memory, self.outbox = StubMemory(), StubOutbox()
        self.executor = executor or StubExecutor()
        self.investigator = StubInvestigator(lambda n: answer(n, self))
        self.activities = Activities(
            self.investigator, self.memory, self.executor, self.outbox
        )

    def worker(self):
        return Worker(
            self.client, task_queue=self.queue, workflows=[IncidentWorkflow],
            activities=self.activities.all(),
        )

    async def start(self, timers=FAST, events=()):
        return await self.client.start_workflow(
            IncidentWorkflow.run, IncidentInput("cert/a/b", timers), id=f"incident-{uuid4()}",
            task_queue=self.queue, start_signal="add_events",
            start_signal_args=[list(events) or [event(1)]],
        )

    @property
    def actions(self):
        return [str(d.action) for d in self.memory.decisions.values()]


@asynccontextmanager
async def temporal():
    path = os.environ.get("TEMPORAL_CLI")
    async with await WorkflowEnvironment.start_local(
        dev_server_existing_path=path, dev_server_log_level="error"
    ) as env:
        yield env.client


async def until(check, seconds=15):
    async with asyncio.timeout(seconds):
        while not await check():
            await asyncio.sleep(0.05)


async def waiting_approval(handle):
    async def check():
        return (await handle.query(IncidentWorkflow.status)).awaiting_approval is not None
    await until(check)
    return (await handle.query(IncidentWorkflow.status)).awaiting_approval


async def finish(handle):
    return await asyncio.wait_for(handle.result(), 30)


async def check_silent_when_it_resolves_itself(client):
    lab = Lab(client, lambda n, _: Findings(
        cause="dns_propagation", transient=True, resolved=n > 1,
        evidence=[Evidence("dns"), Evidence("cert-manager", direct=False)]))
    async with lab.worker():
        assert await finish(await lab.start()) == "resolved"
    assert lab.actions == ["SILENT"]
    assert lab.outbox.kinds == []


async def check_fix_survives_crash_after_apply(client):
    lab = Lab(client, lambda n, l: stuck_order(resolved=bool(l.executor.applied)),
              StubExecutor(crash_after_apply=True))
    async with lab.worker():
        handle = await lab.start()
        assert await finish(handle) == "resolved"
    assert lab.executor.applied == ["delete_order"]
    assert lab.outbox.kinds == ["fixed"]
    await Replayer(workflows=[IncidentWorkflow]).replay_workflow(await handle.fetch_history())


async def check_failed_fix_is_escalated_not_repeated(client):
    lab = Lab(client, lambda n, _: stuck_order())
    async with lab.worker():
        handle = await lab.start()

        async def escalated():
            return "escalation" in lab.outbox.kinds
        await until(escalated)
        await handle.terminate()
    assert lab.executor.applied == ["delete_order"]
    assert lab.actions == ["ACT_NOTIFY", "ESCALATE"]


async def check_nothing_happens_without_approval(client):
    timers = Timers(**(vars(FAST) | {"approval_s": 0.3}))
    lab = Lab(client, lambda n, _: orphan())
    async with lab.worker():
        handle = await lab.start(timers)

        async def reminded():
            return lab.outbox.kinds.count("approval") >= 2
        await until(reminded)
        await handle.terminate()
    assert lab.executor.applied == []


async def check_approval_survives_worker_restart(client):
    lab = Lab(client, lambda n, l: orphan(resolved=bool(l.executor.applied)))
    async with lab.worker():
        handle = await lab.start()
        approval_id = await waiting_approval(handle)
    await handle.signal(IncidentWorkflow.respond, ApprovalResponse(approval_id, True, "operator"))
    async with lab.worker():
        assert await finish(handle) == "resolved"
    assert lab.executor.applied == ["delete_certificate"]
    assert lab.outbox.kinds == ["approval", "fixed"]


async def check_denied_action_is_not_executed(client):
    lab = Lab(client, lambda n, _: orphan())
    async with lab.worker():
        handle = await lab.start()
        approval_id = await waiting_approval(handle)
        await handle.signal(
            IncidentWorkflow.respond, ApprovalResponse("another-plan", True, "operator"))
        await handle.signal(
            IncidentWorkflow.respond, ApprovalResponse(approval_id, False, "operator"))
        assert await finish(handle) == "declined"
    assert lab.executor.applied == []


async def check_approval_is_void_when_state_changed(client):
    changed = Findings(cause="dns_restored", evidence=SOURCES, days_left=30)
    lab = Lab(client, lambda n, _: orphan() if n == 1 else changed)
    async with lab.worker():
        handle = await lab.start()
        approval_id = await waiting_approval(handle)
        await handle.signal(
            IncidentWorkflow.respond, ApprovalResponse(approval_id, True, "operator"))

        async def noticed():
            return "plan_changed" in lab.outbox.kinds
        await until(noticed)
        await handle.terminate()
    assert lab.executor.applied == []


async def check_unreachable_source_is_rechecked_then_escalated(client):
    def fail(n, _):
        raise ConnectionError("source is down")
    lab = Lab(client, fail)
    async with lab.worker():
        handle = await lab.start()

        async def escalated():
            return "escalation" in lab.outbox.kinds
        await until(escalated, 30)
        await handle.terminate()
    assert lab.actions == ["RECHECK"] * 3 + ["ESCALATE"]


async def check_snooze_moves_deadline(client):
    lab = Lab(client, lambda n, _: Findings(
        cause="dns_propagation", transient=True, resolved=n > 1,
        evidence=[Evidence("dns"), Evidence("cert-manager", direct=False)]))
    async with lab.worker():
        handle = await lab.start(Timers(silent_s=3600))

        async def sleeping():
            return (await handle.query(IncidentWorkflow.status)).waiting_until is not None
        await until(sleeping)
        await handle.signal(IncidentWorkflow.snooze, 0.1)
        assert await finish(handle) == "resolved"


async def check_duplicate_event_is_stored_once(client):
    seen = []

    class Recorder(StubInvestigator):
        async def investigate(self, subject, events, context):
            seen.append([e.source_event_id for e in events])
            return Findings(cause="x", resolved=True)

    lab = Lab(client, lambda n, _: None)
    lab.activities._investigator = Recorder(lambda n: None)
    async with lab.worker():
        await finish(await lab.start(events=[event(1), event(1), event(2)]))
    assert seen == [["e-1", "e-2"]]


CHECKS = {name[6:]: fn for name, fn in list(globals().items()) if name.startswith("check_")}


def pytest_generate_tests(metafunc):
    metafunc.parametrize("name", CHECKS)


def test_incident(name, temporal_loop):
    loop, client = temporal_loop
    loop.run_until_complete(CHECKS[name](client))
