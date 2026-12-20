"""Pure-Python alert policy and cooldown logic (zero AWS dependencies)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from src.common.models import RiskVerdict

_VERDICT_RANK = {
    "LIKELY_MISS": 0,
    "RISKY": 1,
    "SAFE": 2,
}


@dataclass(frozen=True)
class AlertState:
    last_verdict: str | None = None
    last_probability: float | None = None
    last_alert_at_utc: datetime | None = None
    decide_by_alerted: bool = False


@dataclass(frozen=True)
class AlertDecision:
    should_alert: bool
    reason: str
    is_good_news: bool = False
    mark_decide_by_alerted: bool = False


def evaluate_alert_policy(
    verdict: RiskVerdict,
    state: AlertState,
    now_utc: datetime,
    prob_delta_threshold: float = 15.0,
    decide_by_window_minutes: int = 20,
    cooldown_minutes: int = 15,
) -> AlertDecision:
    """Decide whether to send a Telegram alert based on risk change, urgency, and cooldown."""
    if state.last_verdict is None:
        return AlertDecision(
            should_alert=True,
            reason="initial_status",
            is_good_news=(verdict.verdict == "SAFE"),
        )

    in_cooldown = False
    if state.last_alert_at_utc is not None:
        elapsed = now_utc - state.last_alert_at_utc
        in_cooldown = elapsed < timedelta(minutes=cooldown_minutes)

    # 1. Verdict category change (always notify immediately, even during cooldown)
    if verdict.verdict != state.last_verdict:
        old_rank = _VERDICT_RANK.get(state.last_verdict, 1)
        new_rank = _VERDICT_RANK.get(verdict.verdict, 1)
        return AlertDecision(
            should_alert=True,
            reason=f"verdict_changed:{state.last_verdict}->{verdict.verdict}",
            is_good_news=(new_rank > old_rank),
        )

    # 2. Decide-by deadline within 20 minutes (notify once when entering window)
    time_to_decide = (verdict.decide_by.astimezone(now_utc.tzinfo) - now_utc).total_seconds() / 60.0
    if not state.decide_by_alerted and time_to_decide <= decide_by_window_minutes:
        return AlertDecision(
            should_alert=True,
            reason="decide_by_within_20m",
            is_good_news=False,
            mark_decide_by_alerted=True,
        )

    # 3. Probability shifted by >= 15 points (respect cooldown)
    if state.last_probability is not None:
        prob_diff = verdict.probability - state.last_probability
        if abs(prob_diff) >= prob_delta_threshold:
            if in_cooldown:
                return AlertDecision(should_alert=False, reason="cooldown_active")
            return AlertDecision(
                should_alert=True,
                reason=f"probability_shift:{prob_diff:+.1f}",
                is_good_news=(prob_diff > 0),
            )

    return AlertDecision(should_alert=False, reason="no_material_change")


def should_notify_pickup(
    last_notified_eta_utc: datetime | None,
    new_eta_utc: datetime,
    min_shift_minutes: int = 20,
) -> bool:
    """Return True if pickup contact should be notified (first time or ETA shifted >= 20m)."""
    if last_notified_eta_utc is None:
        return True
    shift_mins = abs((new_eta_utc - last_notified_eta_utc).total_seconds()) / 60.0
    return shift_mins >= min_shift_minutes
