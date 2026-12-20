"""EventBridge 5-minute Poller Lambda: fetches train status, stores snapshots, and dispatches alerts."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

from src.common.db import JourneyRepository
from src.common.i18n import get_lang_bundle
from src.common.models import IST, RiskVerdict
from src.common.telegram import send_telegram_message
from src.engine.alerts import AlertState, evaluate_alert_policy, should_notify_pickup
from src.engine.risk import evaluate_connection_risk
from src.providers.factory import get_provider

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _parse_alert_state(raw: dict[str, Any] | None) -> AlertState:
    if not raw:
        return AlertState()
    last_at = None
    if raw.get("last_alert_at_utc"):
        last_at = datetime.fromisoformat(str(raw["last_alert_at_utc"]))
    return AlertState(
        last_verdict=raw.get("last_verdict"),
        last_probability=float(raw["last_probability"]) if raw.get("last_probability") is not None else None,
        last_alert_at_utc=last_at,
        decide_by_alerted=bool(raw.get("decide_by_alerted", False)),
    )


def format_alert_message(
    journey: dict[str, Any],
    verdict: RiskVerdict,
    is_good_news: bool,
    reason_tag: str,
    lang: str | None = None,
) -> str:
    active_lang = lang or journey.get("lang", "en")
    bundle = get_lang_bundle(active_lang)
    leg_a = journey["leg_a"]
    leg_b = journey["leg_b"]
    transfer = leg_a["transfer_station"]
    badge = bundle.get("verdict_badges", {}).get(verdict.verdict, verdict.verdict)

    prefix = (
        bundle["alert_good_news_prefix"]
        if is_good_news and reason_tag != "initial_status"
        else ""
    )
    lines = [
        bundle["alert_header"].format(
            prefix=prefix,
            badge=badge,
            prob=f"{verdict.probability:.0f}",
            train_a=leg_a["train_no"],
            train_b=leg_b["train_no"],
            transfer=transfer,
        ),
        bundle["alert_times"].format(
            p10=verdict.arrival_p10.astimezone(IST).strftime("%H:%M"),
            p90=verdict.arrival_p90.astimezone(IST).strftime("%H:%M"),
            b_dep=verdict.expected_b_departure.astimezone(IST).strftime("%H:%M"),
        ),
        bundle["alert_decide_by"].format(
            decide_by=verdict.decide_by.astimezone(IST).strftime("%H:%M")
        ),
        verdict.reason,
    ]
    verdict_base = os.environ.get("VERDICT_BASE_URL", "").strip().rstrip("/")
    if verdict_base:
        url = f"{verdict_base}/verdict.html?token={journey['journey_id']}"
        lines.append(bundle["alert_card"].format(url=url))
    return "\n".join(lines)


def _format_delay_hhmm(delay_minutes: int, lang: str = "en") -> str:
    bundle = get_lang_bundle(lang)
    if delay_minutes <= 0:
        return bundle["delay_on_time"]
    hours, mins = divmod(delay_minutes, 60)
    if hours and mins:
        return bundle["delay_hm"].format(h=hours, m=mins)
    if hours:
        return bundle["delay_h"].format(h=hours)
    return bundle["delay_m"].format(m=mins)


def dispatch_pickup_updates(
    journey: dict[str, Any],
    verdict: RiskVerdict,
    delay_minutes: int,
    send_fn: Any = send_telegram_message,
    repo: JourneyRepository | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Notify opted-in pickup contacts in their own language when ETA shifts by >=20 minutes."""
    contacts = [dict(c) for c in journey.get("pickup_contacts", [])]
    if not contacts:
        return contacts, 0

    new_eta_utc = verdict.expected_arrival.astimezone(timezone.utc)
    arr_ist = verdict.expected_arrival.astimezone(IST)
    leave_home_ist = arr_ist - timedelta(minutes=30)
    leg_a = journey["leg_a"]
    transfer = leg_a["transfer_station"]

    sent_count = 0
    changed = False
    for contact in contacts:
        if not contact.get("opted_in") or not contact.get("chat_id"):
            continue
        last_raw = contact.get("last_notified_eta_utc")
        last_eta = datetime.fromisoformat(str(last_raw)) if last_raw else None
        if should_notify_pickup(last_eta, new_eta_utc, min_shift_minutes=20):
            c_lang = contact.get("lang") or "en"
            if repo is not None:
                c_lang = repo.get_user_lang(str(contact["chat_id"]))
            bundle = get_lang_bundle(c_lang)
            delay_str = _format_delay_hhmm(delay_minutes, lang=c_lang)
            msg = bundle["pickup_update"].format(
                train_no=leg_a["train_no"],
                delay_str=delay_str,
                transfer=transfer,
                arr_hhmm=arr_ist.strftime("%H:%M"),
                leave_hhmm=leave_home_ist.strftime("%H:%M"),
            )
            send_fn(contact["chat_id"], msg)
            contact["last_notified_eta_utc"] = new_eta_utc.isoformat()
            sent_count += 1
            changed = True

    return contacts, sent_count if changed else 0


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    repo = JourneyRepository()
    provider = get_provider()
    now_utc = datetime.now(timezone.utc)

    journeys = repo.list_active_journeys()
    processed = 0
    alerted = 0
    errors = 0

    for journey in journeys:
        jid = journey["journey_id"]
        leg_a = journey["leg_a"]
        leg_b = journey["leg_b"]
        transfer = leg_a["transfer_station"]
        profile = journey.get("transfer_profile", "backpack")
        j_lang = journey.get("lang") or repo.get_user_lang(journey["user_chat_id"])

        try:
            status_a = provider.get_train_status(leg_a["train_no"])
            status_b = provider.get_train_status(leg_b["train_no"])
            verdict = evaluate_connection_risk(
                train_a=status_a,
                train_b=status_b,
                transfer_station=transfer,
                transfer_profile=profile,
                now=now_utc,
                lang=j_lang,
            )

            repo.put_snapshot(
                journey_id=jid,
                train_a_no=leg_a["train_no"],
                train_a_delay=status_a.delay_minutes,
                train_a_station=status_a.current_station,
                train_b_no=leg_b["train_no"],
                train_b_delay=status_b.delay_minutes,
                train_b_station=status_b.current_station,
                verdict=verdict,
            )

            state = _parse_alert_state(journey.get("alert_state"))
            decision = evaluate_alert_policy(verdict, state, now_utc=now_utc)
            new_state: AlertState | None = None

            if decision.should_alert:
                msg = format_alert_message(
                    journey, verdict, decision.is_good_news, decision.reason, lang=j_lang
                )
                send_telegram_message(journey["user_chat_id"], msg)
                alerted += 1
                new_state = AlertState(
                    last_verdict=verdict.verdict,
                    last_probability=verdict.probability,
                    last_alert_at_utc=now_utc,
                    decide_by_alerted=state.decide_by_alerted or decision.mark_decide_by_alerted,
                )

            updated_contacts, pickup_sent = dispatch_pickup_updates(
                journey, verdict, status_a.delay_minutes, repo=repo
            )
            repo.update_journey_state(
                jid,
                verdict=verdict,
                alert_state=new_state,
                pickup_contacts=updated_contacts if pickup_sent > 0 else None,
            )
            processed += 1
        except Exception as exc:
            errors += 1
            logger.exception("Failed polling journey %s: %s", jid, exc)

    return {"processed": processed, "alerted": alerted, "errors": errors}
