"""Детермінований вибір дії за правилами з decision_model.md.

Модуль не викликає модель, не читає мережу й не знає значень секретів.
На вхід приходять зібрані факти, на виході рішення з поясненням.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from zoneinfo import ZoneInfo

MASS_FAILURE_THRESHOLD = 5
MAX_RECHECKS = 3
MAX_REISSUES_PER_DAY = 2
CAUSES_BLOCKING_REISSUE = frozenset({"caa_forbidden", "dns_dead", "ca_rate_limited"})


class Action(StrEnum):
    SILENT = "SILENT"
    RECHECK = "RECHECK"
    DIGEST = "DIGEST"
    ACT_NOTIFY = "ACT_NOTIFY"
    APPROVAL = "APPROVAL"
    ESCALATE = "ESCALATE"


@dataclass(frozen=True)
class Operation:
    """Зміна, яку вміє виконати executor. Ризик задає код, а не модель."""

    error_cost: int
    reversibility: int
    allowlisted: bool = False
    reissues: bool = False
    disables_secret: bool = False


OPERATIONS = {
    "delete_order": Operation(1, 3, allowlisted=True, reissues=True),
    "create_db_user": Operation(1, 3, allowlisted=True),
    "delete_certificate": Operation(2, 1),
    "revoke_token": Operation(3, 1, disables_secret=True),
    "disable_old_user": Operation(3, 1, disables_secret=True),
}


@dataclass(frozen=True)
class Evidence:
    """Доказ щодо причини. Непрямий доказ лише робить її ймовірнішою."""

    source: str
    direct: bool = True
    supports: bool = True


@dataclass(frozen=True)
class Situation:
    now: datetime
    cause: str
    evidence: tuple[Evidence, ...] = ()
    proposed_operation: str | None = None
    days_left: float | None = None
    in_use: bool = True
    active_leak: bool = False
    outage: bool = False
    source_stale: bool = False
    inaction_cost: int = 1
    affected: int = 1
    rechecks: int = 0
    failed_operations: frozenset[str] = frozenset()
    reissues_last_day: int = 0
    secret_still_used_by: tuple[str, ...] = ()
    transient: bool = False
    external_owner: bool = False


@dataclass(frozen=True)
class Dimensions:
    U: int
    C: int
    E: int
    R: int | None
    H: int


@dataclass(frozen=True)
class Decision:
    action: Action
    rule: str
    reason: str
    dimensions: Dimensions
    delivery: str
    operation: str | None = None
    blocked: tuple[str, ...] = field(default=())


def urgency(s: Situation) -> int:
    if s.active_leak or s.outage:
        return 3
    if not s.in_use or s.days_left is None or s.days_left > 14:
        return 1
    return 3 if s.days_left < 3 else 2


def confidence(s: Situation) -> int:
    if s.source_stale or any(not e.supports for e in s.evidence):
        return 1
    direct = {e.source for e in s.evidence if e.direct}
    everyone = {e.source for e in s.evidence}
    if len(direct) >= 2:
        return 3
    return 2 if direct and len(everyone) >= 2 else 1


def attention_cost(now: datetime, tz: str) -> int:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(ZoneInfo(tz))
    if local.hour >= 22 or local.hour < 8:
        return 3
    return 1 if local.weekday() < 5 and 9 <= local.hour < 18 else 2


def _check_operation(s: Situation) -> tuple[str | None, bool, list[str]]:
    """Повертає дозволену до розгляду дію, ознаку очікування та причини блокування."""
    name = s.proposed_operation
    if name is None:
        return None, False, []
    op = OPERATIONS.get(name)
    if op is None:
        return None, False, ["невідома дія"]
    if op.reissues and s.cause in CAUSES_BLOCKING_REISSUE:
        return None, False, [f"{name}: причина {s.cause} не зникла"]
    if op.reissues and s.reissues_last_day >= MAX_REISSUES_PER_DAY:
        return None, False, [f"{name}: вичерпано добовий ліміт перевипусків"]
    if op.disables_secret and s.secret_still_used_by:
        users = ", ".join(s.secret_still_used_by)
        return name, True, [f"{name}: секретом ще користуються {users}"]
    return name, False, []


def decide(s: Situation, tz: str = "Europe/Kyiv") -> Decision:
    name, waiting, blocked = _check_operation(s)
    op = OPERATIONS[name] if name else None
    d = Dimensions(
        U=urgency(s),
        C=confidence(s),
        E=op.error_cost if op else s.inaction_cost,
        R=op.reversibility if op else None,
        H=attention_cost(s.now, tz),
    )
    tried = name in s.failed_operations
    auto = bool(
        op and op.allowlisted and not waiting and not tried and d.C == 3 and d.R == 3 and d.E <= 2
    )

    def result(action: Action, rule: str, reason: str) -> Decision:
        if action in (Action.ACT_NOTIFY, Action.APPROVAL):
            delivery = "now" if d.U == 3 or d.H == 1 else "next_working_hours"
        else:
            delivery = {
                Action.ESCALATE: "now",
                Action.DIGEST: "daily_digest",
            }.get(action, "journal")
        keeps_operation = action in (Action.ACT_NOTIFY, Action.APPROVAL, Action.ESCALATE)
        return Decision(
            action, rule, reason, d, delivery, name if keeps_operation else None, tuple(blocked)
        )

    if s.active_leak:
        return result(Action.ESCALATE, "1", "активний витік")
    if d.U == 3 and not auto:
        return result(Action.ESCALATE, "1", "терміново, безпечної автоматичної дії немає")
    if s.affected >= MASS_FAILURE_THRESHOLD:
        return result(Action.ESCALATE, "2", f"спільна причина для {s.affected} об'єктів")
    if d.C == 1 and s.rechecks < MAX_RECHECKS:
        return result(Action.RECHECK, "3", "замало даних для висновку")
    if d.C == 1:
        return result(Action.ESCALATE, "4", "повторні перевірки не дали відповіді")
    if tried:
        return result(Action.ESCALATE, "5", f"{name} вже пробували, не допомогло")
    if waiting and s.rechecks < MAX_RECHECKS:
        return result(Action.RECHECK, "5a", "старим секретом ще користуються")
    if waiting:
        return result(Action.DIGEST, "10", "користувачі старого секрету не змінилися")
    if op and (d.R == 1 or d.E == 3):
        return result(Action.APPROVAL, "6", "дія необоротна або помилка дорога")
    if auto:
        return result(Action.ACT_NOTIFY, "7", "дія безпечна, причина підтверджена")
    if op is None and d.U == 1 and s.transient:
        return result(Action.SILENT, "8", "тимчасовий стан, людина не потрібна")
    if s.external_owner and d.U <= 2:
        return result(Action.DIGEST, "9", "виправити може лише власник")
    return result(Action.DIGEST, "10", "жодне правило не дало сильнішої дії")
