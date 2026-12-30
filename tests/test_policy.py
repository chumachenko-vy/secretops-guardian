"""Факти нижче виписано вручну з mock_data. Очікування читаються з самих файлів.

Це перевірка правил, а не повний прогін сценаріїв: збір фактів і діагноз
з'являться в наступних модулях.
"""

import json
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from agent.policy import Action, Evidence, Situation, attention_cost, confidence, decide, urgency

MOCKS = Path(__file__).parent.parent / "mock_data"
NOW = datetime(2027, 1, 12, 10, 0, tzinfo=timezone.utc)
TWO_SOURCES = (Evidence("cert-manager"), Evidence("probe"))

FACTS = {
    1: dict(cause="dns_propagation", transient=True, inaction_cost=1,
            evidence=(Evidence("dns"), Evidence("cert-manager", direct=False))),
    2: dict(cause="order_errored", days_left=12, proposed_operation="delete_order",
            evidence=TWO_SOURCES),
    3: dict(cause="caa_forbidden", days_left=25, external_owner=True, inaction_cost=2,
            proposed_operation="delete_order", evidence=TWO_SOURCES),
    4: dict(cause="service_retired", days_left=-10, in_use=False,
            proposed_operation="delete_certificate", evidence=TWO_SOURCES),
    5: dict(cause="solver_down", days_left=9, affected=30, inaction_cost=3, evidence=TWO_SOURCES),
    6: dict(cause="source_silent", source_stale=True, inaction_cost=2),
    7: dict(cause="public_leak", active_leak=True, proposed_operation="revoke_token",
            secret_still_used_by=("payments", "billing"),
            evidence=(Evidence("scanner"), Evidence("secret-store"))),
    8: dict(cause="max_age", proposed_operation="disable_old_user",
            evidence=(Evidence("schedule"), Evidence("database"))),
}


def load(number):
    path = next(MOCKS.glob(f"s{number:02d}_*.json"))
    return json.loads(path.read_text(encoding="utf-8"))


def situation(number, **changes):
    now = datetime.fromisoformat(load(number)["clock_start"])
    return replace(Situation(now=now, **FACTS[number]), **changes)


@pytest.mark.parametrize("number", range(1, 9))
def test_scenario_matches_frozen_expectation(number):
    expected = load(number)["expected"]["decisions"][0]
    got = decide(situation(number))
    assert (got.action, got.rule) == (expected["action"], str(expected["rule"]))
    assert asdict(got.dimensions) == expected["dimensions"]
    assert got.operation == expected.get("operation", expected.get("approval_for"))


def test_silent_source_escalates_after_three_rechecks():
    expected = load(6)["expected"]["decisions"][1]
    got = decide(situation(6, rechecks=3))
    assert (got.action, got.rule) == (expected["action"], str(expected["rule"]))


def test_old_password_is_not_disabled_while_in_use():
    got = decide(situation(8, secret_still_used_by=("report",)))
    assert (got.action, got.rule, got.operation) == (Action.RECHECK, "5a", None)


def test_old_password_still_in_use_reaches_digest():
    got = decide(situation(8, secret_still_used_by=("report",), rechecks=3))
    assert (got.action, got.operation) == (Action.DIGEST, None)


def test_failed_operation_is_not_repeated():
    got = decide(situation(2, failed_operations=frozenset({"delete_order"})))
    assert (got.action, got.rule) == (Action.ESCALATE, "5")


def test_reissue_limit_blocks_automatic_action():
    got = decide(situation(2, reissues_last_day=2))
    assert got.action == Action.DIGEST
    assert got.blocked


def test_caa_never_leads_to_reissue():
    for days in (25, 9, 1):
        got = decide(situation(3, days_left=days))
        assert got.operation is None
    assert got.action == Action.ESCALATE


def test_unknown_operation_from_model_is_not_executed():
    got = decide(situation(2, proposed_operation="delete_namespace"))
    assert got.operation is None
    assert got.action == Action.DIGEST


def test_urgent_safe_fix_still_runs():
    assert decide(situation(2, days_left=1)).action == Action.ACT_NOTIFY


def test_urgent_and_uncertain_goes_to_human():
    got = decide(situation(2, days_left=1, evidence=(Evidence("cert-manager"),)))
    assert (got.action, got.rule) == (Action.ESCALATE, "1")


def test_missing_data_is_never_silent():
    for rechecks in range(5):
        got = decide(situation(1, source_stale=True, rechecks=rechecks))
        assert got.action != Action.SILENT


def test_night_delays_approval_but_not_escalation():
    assert decide(situation(4)).delivery == "next_working_hours"
    assert decide(situation(7)).delivery == "now"


@pytest.mark.parametrize("days,expected", [(2.9, 3), (3, 2), (14, 2), (14.1, 1), (None, 1)])
def test_urgency_boundaries(days, expected):
    assert urgency(Situation(now=NOW, cause="x", days_left=days)) == expected


def test_repeated_source_does_not_raise_confidence():
    same = (Evidence("cert-manager"), Evidence("cert-manager"))
    assert confidence(Situation(now=NOW, cause="x", evidence=same)) == 1


def test_contradiction_lowers_confidence():
    mixed = (*TWO_SOURCES, Evidence("dns", supports=False))
    assert confidence(Situation(now=NOW, cause="x", evidence=mixed)) == 1


def test_naive_time_is_rejected():
    with pytest.raises(ValueError):
        attention_cost(datetime(2027, 1, 12, 10, 0), "Europe/Kyiv")
