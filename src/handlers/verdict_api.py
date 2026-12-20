"""Verdict API & static HTML Lambda: serves /, /verdict.html, and GET /api/verdict?token=..."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from src.common.config import REPO_ROOT
from src.common.db import JourneyRepository
from src.engine.money_guard import get_refund_guidance
from src.engine.plan_b import find_plan_b_options
from src.engine.risk import evaluate_connection_risk
from src.providers.base import DataProvider
from src.providers.factory import get_provider

WEB_DIR = REPO_ROOT / "web"


def _html_response(filename: str) -> dict[str, Any]:
    path = WEB_DIR / filename
    if not path.exists():
        return {"statusCode": 404, "body": "Not found"}
    return {
        "statusCode": 200,
        "headers": {"Content-Type": "text/html; charset=utf-8"},
        "body": path.read_text(encoding="utf-8"),
    }


def _json_response(status: int, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json; charset=utf-8"},
        "body": json.dumps(payload, ensure_ascii=False),
    }


def build_verdict_payload(
    journey: dict[str, Any],
    provider: DataProvider | None = None,
) -> dict[str, Any]:
    """Assemble sanitized verdict card payload (never exposes chat IDs)."""
    leg_a = journey["leg_a"]
    leg_b = journey["leg_b"]
    lang = journey.get("lang", "en")
    verdict_data = dict(journey.get("latest_verdict") or {})

    # Compute on-demand if poller hasn't run yet and a provider is available
    if not verdict_data and provider is not None:
        st_a = provider.get_train_status(leg_a["train_no"])
        st_b = provider.get_train_status(leg_b["train_no"])
        v = evaluate_connection_risk(
            st_a,
            st_b,
            transfer_station=leg_a["transfer_station"],
            transfer_profile=journey.get("transfer_profile", "backpack"),
            lang=lang,
        )
        verdict_data = {
            "probability": v.probability,
            "verdict": v.verdict,
            "expected_arrival_ist": v.expected_arrival.isoformat(),
            "arrival_p10_ist": v.arrival_p10.isoformat(),
            "arrival_p90_ist": v.arrival_p90.isoformat(),
            "expected_b_departure_ist": v.expected_b_departure.isoformat(),
            "required_transfer_minutes": v.required_transfer_minutes,
            "decide_by_ist": v.decide_by.isoformat(),
            "reason": v.reason,
        }

    exp_arr = None
    if verdict_data.get("expected_arrival_ist"):
        exp_arr = datetime.fromisoformat(str(verdict_data["expected_arrival_ist"]))

    plan_b_items: list[dict[str, Any]] = []
    if verdict_data.get("verdict") in ("RISKY", "LIKELY_MISS") and exp_arr is not None:
        req_mins = int(verdict_data.get("required_transfer_minutes", 15))
        opts = find_plan_b_options(
            transfer_station=leg_a["transfer_station"],
            dest=leg_b["dest"],
            expected_arrival=exp_arr,
            required_transfer_minutes=req_mins,
            provider=provider,
            exclude_train_no=leg_b["train_no"],
            lang=lang,
        )
        plan_b_items = [
            {
                "train_no": o.train_no,
                "name": o.name,
                "expected_departure_ist": o.expected_departure.isoformat(),
                "delay_minutes": o.delay_minutes,
                "seat_availability": o.seat_availability,
            }
            for o in opts
        ]

    mg = get_refund_guidance(
        journey.get("ticket_mode", "unknown"),
        expected_leg_a_arrival=exp_arr,
        lang=lang,
    )

    return {
        "journey_id": journey["journey_id"],
        "active": journey.get("active") == "1",
        "leg_a": leg_a,
        "leg_b": leg_b,
        "transfer_profile": journey.get("transfer_profile", "backpack"),
        "ticket_mode": journey.get("ticket_mode", "unknown"),
        "verdict": verdict_data,
        "plan_b": plan_b_items,
        "money_guard": {
            "title": mg.title,
            "summary": mg.summary,
            "action": mg.action,
            "tdr_deadline_ist": mg.tdr_deadline_ist.isoformat() if mg.tdr_deadline_ist else None,
            "disclaimer": mg.disclaimer,
        },
    }


def handle_verdict_request(
    event: dict[str, Any],
    repo: JourneyRepository | None = None,
    provider: DataProvider | None = None,
) -> dict[str, Any]:
    raw_path = str(event.get("rawPath") or event.get("path") or "/").strip()
    if raw_path in ("/", "/index.html"):
        return _html_response("index.html")
    if raw_path == "/verdict.html":
        return _html_response("verdict.html")

    if raw_path == "/api/verdict":
        params = event.get("queryStringParameters") or {}
        token = str(params.get("token") or "").strip()
        if not token or token.startswith("conv:"):
            return _json_response(400, {"error": "Missing or invalid journey token"})

        active_repo = repo or JourneyRepository()
        journey = active_repo.get_journey(token)
        if not journey or "leg_a" not in journey:
            return _json_response(404, {"error": "Journey not found"})

        active_provider = provider or get_provider()
        payload = build_verdict_payload(journey, provider=active_provider)
        return _json_response(200, payload)

    return _json_response(404, {"error": "Not found"})


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return handle_verdict_request(event)
