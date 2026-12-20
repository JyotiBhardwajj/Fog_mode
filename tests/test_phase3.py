"""Unit tests for Phase 3: Plan B, Money Guard, and Telegram webhook flow."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from src.common.models import IST, StationStop, TrainStatus
from src.engine.money_guard import get_refund_guidance
from src.engine.plan_b import find_plan_b_options
from src.handlers.webhook import handle_update, verify_webhook_secret
from src.providers.mock import MockProvider
from src.providers.replay import ReplayProvider


class _FakeJourneysTable:
    def __init__(self, store: dict[str, dict[str, Any]]) -> None:
        self.store = store

    def update_item(self, Key: dict[str, Any], UpdateExpression: str, ExpressionAttributeValues: dict[str, Any]) -> None:
        item = self.store[Key["journey_id"]]
        if ":pc" in ExpressionAttributeValues:
            item["pickup_contacts"] = ExpressionAttributeValues[":pc"]


class _FakeRepo:
    def __init__(self) -> None:
        self.journeys: dict[str, dict[str, Any]] = {}
        self.convs: dict[str, dict[str, Any]] = {}
        self.user_langs: dict[str, str] = {}
        self.journeys_table = _FakeJourneysTable(self.journeys)

    def get_user_lang(self, chat_id: str) -> str:
        return self.user_langs.get(str(chat_id), "en")

    def set_user_lang(self, chat_id: str, lang: str) -> None:
        self.user_langs[str(chat_id)] = lang
        active = self.get_active_for_chat(chat_id)
        if active:
            active["lang"] = lang

    def create_journey(
        self,
        user_chat_id: str,
        leg_a: dict[str, Any],
        leg_b: dict[str, Any],
        ticket_mode: str = "unknown",
        transfer_profile: str = "backpack",
        lang: str = "en",
    ) -> dict[str, Any]:
        jid = f"tok_{len(self.journeys) + 1}"
        item = {
            "journey_id": jid,
            "user_chat_id": str(user_chat_id),
            "active": "1",
            "leg_a": leg_a,
            "leg_b": leg_b,
            "ticket_mode": ticket_mode,
            "transfer_profile": transfer_profile,
            "lang": lang,
            "pickup_contacts": [],
            "alert_state": {},
        }
        self.journeys[jid] = item
        return item

    def get_journey(self, journey_id: str) -> dict[str, Any] | None:
        return self.journeys.get(journey_id)

    def get_active_for_chat(self, user_chat_id: str) -> dict[str, Any] | None:
        for item in self.journeys.values():
            if item["user_chat_id"] == str(user_chat_id) and item["active"] == "1":
                return item
        return None

    def deactivate_journey(self, journey_id: str) -> None:
        if journey_id in self.journeys:
            self.journeys[journey_id]["active"] = "0"

    def update_journey_state(self, journey_id: str, verdict: Any, **kwargs: Any) -> None:
        self.journeys[journey_id]["latest_verdict"] = verdict.verdict

    def get_conv_state(self, chat_id: str) -> dict[str, Any] | None:
        return self.convs.get(str(chat_id))

    def save_conv_state(self, chat_id: str, step: str, draft: dict[str, Any]) -> None:
        self.convs[str(chat_id)] = {"step": step, "draft": draft}

    def clear_conv_state(self, chat_id: str) -> None:
        self.convs.pop(str(chat_id), None)

    def find_journey_by_invite_token(self, invite_token: str) -> dict[str, Any] | None:
        for item in self.journeys.values():
            if item["active"] == "1":
                for c in item.get("pickup_contacts", []):
                    if c.get("invite_token") == invite_token:
                        return item
        return None


def test_money_guard_linked_and_separate() -> None:
    arr = datetime(2026, 12, 20, 4, 30, tzinfo=IST)
    linked = get_refund_guidance("linked_pnr", expected_leg_a_arrival=arr)
    assert linked.tdr_deadline_ist == arr + timedelta(hours=3)
    assert "IRCTC" in linked.disclaimer

    sep = get_refund_guidance("separate", expected_leg_a_arrival=arr)
    assert sep.tdr_deadline_ist is None
    assert "NO missed-connection refund" in sep.summary
    assert ">3 hours late" in sep.action


def test_plan_b_filters_and_orders_by_live_delay() -> None:
    arr = datetime(2026, 12, 20, 2, 30, tzinfo=IST)
    # Earliest feasible departure = 02:30 + 15m = 02:45
    mock = MockProvider(
        {
            "12559": TrainStatus(
                train_no="12559",
                train_start_date=arr.date(),
                current_station="PRYJ",
                not_started=False,
                delay_minutes=20,  # 02:50 + 20m = 03:10
                next_station="CNB",
            ),
            "12303": TrainStatus(
                train_no="12303",
                train_start_date=arr.date(),
                current_station="PRYJ",
                not_started=False,
                delay_minutes=150,  # 00:40 + 150m = 03:10 -> actually 03:10; let's use 130m = 02:50
                next_station="CNB",
            ),
        }
    )
    mock.set_status(
        "12303",
        TrainStatus(
            train_no="12303",
            train_start_date=arr.date(),
            current_station="PRYJ",
            not_started=False,
            delay_minutes=130,  # 00:40 + 130m = 02:50 (earlier than 12559's 03:10!)
            next_station="CNB",
        ),
    )
    opts = find_plan_b_options("CNB", "NDLS", expected_arrival=arr, required_transfer_minutes=15, provider=mock)
    assert len(opts) >= 2
    assert opts[0].train_no == "12303"
    assert opts[1].train_no == "12559"


def test_webhook_secret_validation() -> None:
    assert verify_webhook_secret({"X-Telegram-Bot-Api-Secret-Token": "my-secret"}, "my-secret") is True
    assert verify_webhook_secret({"x-telegram-bot-api-secret-token": "wrong"}, "my-secret") is False
    assert verify_webhook_secret({}, "my-secret") is False


def test_guided_track_status_and_stop_flow() -> None:
    repo = _FakeRepo()
    provider = ReplayProvider(step_index=3)  # Frame where 12301 is +115m late (LIKELY_MISS)

    steps = [
        ("/track", "Step 1/7"),
        ("12301", "Step 2/7"),
        ("12417", "Step 3/7"),
        ("2026-12-20", "Step 4/7"),
        ("CNB", "Step 5/7"),
        ("NDLS", "Step 6/7"),
        ("2", "Step 7/7"),  # separate
        ("1", "Tracking started!"),  # backpack
    ]
    for text, expected in steps:
        res = handle_update({"message": {"chat": {"id": 999}, "text": text}}, repo, provider)
        assert res is not None
        assert expected in res[1]

    # /status includes Plan B and Money Guard
    res_status = handle_update({"message": {"chat": {"id": 999}, "text": "/status"}}, repo, provider)
    assert res_status is not None
    assert "Plan B" in res_status[1]
    assert "Money Guard" in res_status[1]

    # /stop deactivates
    res_stop = handle_update({"message": {"chat": {"id": 999}, "text": "/stop"}}, repo, provider)
    assert res_stop is not None
    assert "Tracking stopped" in res_stop[1]
    assert repo.get_active_for_chat("999") is None
