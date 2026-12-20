"""Unit tests for Phase 4: Telegram pickup opt-in, ETA-shift alerts, and Verdict API."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from src.common.models import IST, RiskVerdict
from src.handlers.poller import dispatch_pickup_updates
from src.handlers.verdict_api import handle_verdict_request
from src.handlers.webhook import handle_update
from src.providers.replay import ReplayProvider
from tests.test_phase3 import _FakeRepo


def _sample_verdict(arr_ist: datetime, label: str = "RISKY") -> RiskVerdict:
    return RiskVerdict(
        probability=55.0,
        verdict=label,
        expected_arrival=arr_ist,
        arrival_p10=arr_ist - timedelta(minutes=20),
        arrival_p90=arr_ist + timedelta(minutes=25),
        expected_b_departure=arr_ist + timedelta(minutes=25),
        required_transfer_minutes=15,
        decide_by=arr_ist - timedelta(minutes=15),
        reason="Test reason",
    )


def test_pickup_opt_in_and_20min_eta_shift_only() -> None:
    repo = _FakeRepo()
    provider = ReplayProvider(step_index=3)

    # Traveller sets up journey
    handle_update(
        {"message": {"chat": {"id": 111}, "text": "/track 12301 12417 2026-12-20 CNB NDLS separate backpack"}},
        repo,
        provider,
    )
    journey = repo.get_active_for_chat("111")
    assert journey is not None

    # Traveller creates pickup invite
    res_invite = handle_update({"message": {"chat": {"id": 111}, "text": "/pickup Papa"}}, repo, provider)
    assert res_invite is not None
    invite_token = journey["pickup_contacts"][0]["invite_token"]

    # Before opt-in, no messages should be sent
    sent: list[tuple[str, str]] = []
    arr0 = datetime(2026, 12, 20, 6, 40, tzinfo=IST)
    _, count_before = dispatch_pickup_updates(
        journey,
        _sample_verdict(arr0),
        delay_minutes=190,
        send_fn=lambda cid, txt: sent.append((str(cid), txt)),
    )
    assert count_before == 0
    assert sent == []

    # Contact opts in via /start <invite_token>
    res_optin = handle_update(
        {"message": {"chat": {"id": 222}, "text": f"/start {invite_token}"}},
        repo,
        provider,
    )
    assert res_optin is not None
    assert "opted in" in res_optin[1]

    # First update after opt-in sends message in English (default)
    updated, count1 = dispatch_pickup_updates(
        journey,
        _sample_verdict(arr0),
        delay_minutes=190,
        send_fn=lambda cid, txt: sent.append((str(cid), txt)),
        repo=repo,
    )
    assert count1 == 1
    assert sent[-1][0] == "222"
    assert "3h10m late" in sent[-1][1]
    assert "Leave home at 06:10" in sent[-1][1]

    # Small ETA shift (<20m) does NOT send
    journey["pickup_contacts"] = updated
    updated2, count2 = dispatch_pickup_updates(
        journey,
        _sample_verdict(arr0 + timedelta(minutes=10)),
        delay_minutes=200,
        send_fn=lambda cid, txt: sent.append((str(cid), txt)),
        repo=repo,
    )
    assert count2 == 0

    # Pickup contact switches to Hindi (/lang hi); >=20m ETA shift sends in Hindi
    handle_update({"message": {"chat": {"id": 222}, "text": "/lang hi"}}, repo, provider)
    journey["pickup_contacts"] = updated2
    _, count3 = dispatch_pickup_updates(
        journey,
        _sample_verdict(arr0 + timedelta(minutes=30)),
        delay_minutes=220,
        send_fn=lambda cid, txt: sent.append((str(cid), txt)),
        repo=repo,
    )
    assert count3 == 1
    assert "ट्रेन 12301" in sent[-1][1]
    assert "06:40" in sent[-1][1]


def test_verdict_api_pages_and_token_security() -> None:
    repo = _FakeRepo()
    provider = ReplayProvider(step_index=3)
    handle_update(
        {"message": {"chat": {"id": 777}, "text": "/track 12301 12417 2026-12-20 CNB NDLS linked_pnr backpack"}},
        repo,
        provider,
    )
    journey = repo.get_active_for_chat("777")
    assert journey is not None
    # Clear latest_verdict string from fake repo so build_verdict_payload computes dict on demand
    journey.pop("latest_verdict", None)

    home = handle_verdict_request({"rawPath": "/"}, repo=repo, provider=provider)
    assert home["statusCode"] == 200
    assert "Fog Mode" in home["body"]

    page = handle_verdict_request({"rawPath": "/verdict.html"}, repo=repo, provider=provider)
    assert page["statusCode"] == 200
    assert "Verdict Card" in page["body"]

    bad = handle_verdict_request({"rawPath": "/api/verdict", "queryStringParameters": {"token": "conv:777"}}, repo=repo, provider=provider)
    assert bad["statusCode"] == 400

    missing = handle_verdict_request({"rawPath": "/api/verdict", "queryStringParameters": {"token": "nope"}}, repo=repo, provider=provider)
    assert missing["statusCode"] == 404

    ok = handle_verdict_request(
        {"rawPath": "/api/verdict", "queryStringParameters": {"token": journey["journey_id"]}},
        repo=repo,
        provider=provider,
    )
    assert ok["statusCode"] == 200
    body = json.loads(ok["body"])
    assert body["journey_id"] == journey["journey_id"]
    assert "user_chat_id" not in body
    assert body["money_guard"]["tdr_deadline_ist"] is not None
