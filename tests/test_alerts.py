"""Unit tests for the alert policy and cooldown behaviour."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.common.models import IST, RiskVerdict
from src.engine.alerts import AlertState, evaluate_alert_policy, should_notify_pickup


def _verdict(
    prob: float,
    label: str,
    now_utc: datetime,
    decide_in_minutes: int = 60,
) -> RiskVerdict:
    now_ist = now_utc.astimezone(IST)
    return RiskVerdict(
        probability=prob,
        verdict=label,
        expected_arrival=now_ist + timedelta(hours=2),
        arrival_p10=now_ist + timedelta(hours=1, minutes=40),
        arrival_p90=now_ist + timedelta(hours=2, minutes=20),
        expected_b_departure=now_ist + timedelta(hours=2, minutes=30),
        required_transfer_minutes=15,
        decide_by=now_ist + timedelta(minutes=decide_in_minutes),
        reason="test",
    )


def test_initial_status_alerts() -> None:
    now = datetime(2026, 12, 19, 18, 0, tzinfo=timezone.utc)
    d = evaluate_alert_policy(_verdict(90.0, "SAFE", now), AlertState(), now_utc=now)
    assert d.should_alert is True
    assert d.reason == "initial_status"


def test_cooldown_blocks_probability_shift_within_window() -> None:
    now = datetime(2026, 12, 19, 18, 0, tzinfo=timezone.utc)
    state = AlertState(
        last_verdict="RISKY",
        last_probability=70.0,
        last_alert_at_utc=now - timedelta(minutes=5),
    )
    d = evaluate_alert_policy(_verdict(50.0, "RISKY", now), state, now_utc=now)
    assert d.should_alert is False
    assert d.reason == "cooldown_active"


def test_probability_shift_after_cooldown_and_good_news() -> None:
    now = datetime(2026, 12, 19, 18, 0, tzinfo=timezone.utc)
    state = AlertState(
        last_verdict="RISKY",
        last_probability=45.0,
        last_alert_at_utc=now - timedelta(minutes=20),
    )
    d = evaluate_alert_policy(_verdict(65.0, "RISKY", now), state, now_utc=now)
    assert d.should_alert is True
    assert d.is_good_news is True


def test_verdict_change_bypasses_cooldown() -> None:
    now = datetime(2026, 12, 19, 18, 0, tzinfo=timezone.utc)
    state = AlertState(
        last_verdict="LIKELY_MISS",
        last_probability=30.0,
        last_alert_at_utc=now - timedelta(minutes=2),
    )
    d = evaluate_alert_policy(_verdict(55.0, "RISKY", now), state, now_utc=now)
    assert d.should_alert is True
    assert d.is_good_news is True
    assert d.reason == "verdict_changed:LIKELY_MISS->RISKY"


def test_decide_by_within_20_minutes_alerts_once() -> None:
    now = datetime(2026, 12, 19, 18, 0, tzinfo=timezone.utc)
    state = AlertState(
        last_verdict="RISKY",
        last_probability=55.0,
        last_alert_at_utc=now - timedelta(minutes=5),
        decide_by_alerted=False,
    )
    d1 = evaluate_alert_policy(_verdict(55.0, "RISKY", now, decide_in_minutes=15), state, now_utc=now)
    assert d1.should_alert is True
    assert d1.mark_decide_by_alerted is True

    state2 = AlertState(
        last_verdict="RISKY",
        last_probability=55.0,
        last_alert_at_utc=now,
        decide_by_alerted=True,
    )
    d2 = evaluate_alert_policy(_verdict(55.0, "RISKY", now + timedelta(minutes=5), decide_in_minutes=10), state2, now_utc=now + timedelta(minutes=5))
    assert d2.should_alert is False


def test_pickup_eta_shift_threshold() -> None:
    t0 = datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc)
    assert should_notify_pickup(None, t0) is True
    assert should_notify_pickup(t0, t0 + timedelta(minutes=15)) is False
    assert should_notify_pickup(t0, t0 + timedelta(minutes=25)) is True
