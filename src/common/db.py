"""DynamoDB repository for Fog Mode journeys and delay snapshots."""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

try:
    import boto3
    from boto3.dynamodb.conditions import Key  # noqa: E402 (guarded above)
except ImportError:  # Allows local unit tests without boto3 installed
    boto3 = None  # type: ignore[assignment]
    Key = None  # type: ignore[assignment]

from src.common.models import RiskVerdict
from src.engine.alerts import AlertState


def _to_ddb(obj: Any) -> Any:
    """Convert floats to Decimal for DynamoDB."""
    if isinstance(obj, float):
        return Decimal(str(round(obj, 4)))
    if isinstance(obj, dict):
        return {k: _to_ddb(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [_to_ddb(v) for v in obj]
    return obj


def _from_ddb(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    if isinstance(obj, dict):
        return {k: _from_ddb(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_from_ddb(v) for v in obj]
    return obj


class JourneyRepository:
    """Thin DynamoDB wrapper for JourneysTable and SnapshotsTable."""

    def __init__(
        self,
        journeys_table_name: str | None = None,
        snapshots_table_name: str | None = None,
        dynamodb_resource: Any = None,
    ) -> None:
        ddb = dynamodb_resource or boto3.resource("dynamodb")
        self.journeys_table = ddb.Table(
            journeys_table_name or os.environ["JOURNEYS_TABLE"]
        )
        self.snapshots_table = ddb.Table(
            snapshots_table_name or os.environ["SNAPSHOTS_TABLE"]
        )

    def create_journey(
        self,
        user_chat_id: str,
        leg_a: dict[str, Any],
        leg_b: dict[str, Any],
        ticket_mode: str = "unknown",
        transfer_profile: str = "backpack",
        lang: str = "en",
    ) -> dict[str, Any]:
        # Deactivate any prior active journey for this user
        for existing in self.list_active_for_chat(user_chat_id):
            self.deactivate_journey(existing["journey_id"])

        now_iso = datetime.now(timezone.utc).isoformat()
        item = {
            "journey_id": secrets.token_urlsafe(16),
            "user_chat_id": str(user_chat_id),
            "active": "1",
            "leg_a": leg_a,
            "leg_b": leg_b,
            "ticket_mode": ticket_mode,
            "transfer_profile": transfer_profile,
            "lang": lang,
            "pickup_contacts": [],
            "alert_state": {},
            "created_at_utc": now_iso,
            "updated_at_utc": now_iso,
        }
        self.journeys_table.put_item(Item=_to_ddb(item))
        return item

    def get_journey(self, journey_id: str) -> dict[str, Any] | None:
        resp = self.journeys_table.get_item(Key={"journey_id": journey_id})
        item = resp.get("Item")
        return _from_ddb(item) if item else None

    def get_active_for_chat(self, user_chat_id: str) -> dict[str, Any] | None:
        items = self.list_active_for_chat(user_chat_id)
        return items[0] if items else None

    def list_active_for_chat(self, user_chat_id: str) -> list[dict[str, Any]]:
        resp = self.journeys_table.query(
            IndexName="user_chat_id-index",
            KeyConditionExpression=Key("user_chat_id").eq(str(user_chat_id)),
        )
        items = [_from_ddb(i) for i in resp.get("Items", [])]
        return [i for i in items if i.get("active") == "1"]

    def list_active_journeys(self) -> list[dict[str, Any]]:
        resp = self.journeys_table.query(
            IndexName="active-index",
            KeyConditionExpression=Key("active").eq("1"),
        )
        return [_from_ddb(i) for i in resp.get("Items", [])]

    def deactivate_journey(self, journey_id: str) -> None:
        self.journeys_table.update_item(
            Key={"journey_id": journey_id},
            UpdateExpression="SET active = :a, updated_at_utc = :u",
            ExpressionAttributeValues={
                ":a": "0",
                ":u": datetime.now(timezone.utc).isoformat(),
            },
        )

    def update_journey_state(
        self,
        journey_id: str,
        verdict: RiskVerdict,
        alert_state: AlertState | None = None,
        pickup_contacts: list[dict[str, Any]] | None = None,
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        latest_verdict = {
            "probability": verdict.probability,
            "verdict": verdict.verdict,
            "expected_arrival_ist": verdict.expected_arrival.isoformat(),
            "arrival_p10_ist": verdict.arrival_p10.isoformat(),
            "arrival_p90_ist": verdict.arrival_p90.isoformat(),
            "expected_b_departure_ist": verdict.expected_b_departure.isoformat(),
            "required_transfer_minutes": verdict.required_transfer_minutes,
            "decide_by_ist": verdict.decide_by.isoformat(),
            "reason": verdict.reason,
            "evaluated_at_utc": now_iso,
        }
        expr = "SET latest_verdict = :lv, updated_at_utc = :u"
        values: dict[str, Any] = {
            ":lv": _to_ddb(latest_verdict),
            ":u": now_iso,
        }
        if alert_state is not None:
            state_dict = {
                "last_verdict": alert_state.last_verdict,
                "last_probability": alert_state.last_probability,
                "last_alert_at_utc": (
                    alert_state.last_alert_at_utc.isoformat()
                    if alert_state.last_alert_at_utc
                    else None
                ),
                "decide_by_alerted": alert_state.decide_by_alerted,
            }
            expr += ", alert_state = :as"
            values[":as"] = _to_ddb(state_dict)
        if pickup_contacts is not None:
            expr += ", pickup_contacts = :pc"
            values[":pc"] = _to_ddb(pickup_contacts)

        self.journeys_table.update_item(
            Key={"journey_id": journey_id},
            UpdateExpression=expr,
            ExpressionAttributeValues=values,
        )

    def put_snapshot(
        self,
        journey_id: str,
        train_a_no: str,
        train_a_delay: int,
        train_a_station: str,
        train_b_no: str,
        train_b_delay: int,
        train_b_station: str,
        verdict: RiskVerdict,
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        item = {
            "journey_id": journey_id,
            "recorded_at_utc": now_iso,
            "train_a_no": train_a_no,
            "train_a_delay": train_a_delay,
            "train_a_station": train_a_station,
            "train_b_no": train_b_no,
            "train_b_delay": train_b_delay,
            "train_b_station": train_b_station,
            "probability": verdict.probability,
            "verdict": verdict.verdict,
        }
        self.snapshots_table.put_item(Item=_to_ddb(item))

    def list_snapshots(self, journey_id: str, limit: int = 50) -> list[dict[str, Any]]:
        resp = self.snapshots_table.query(
            KeyConditionExpression=Key("journey_id").eq(journey_id),
            ScanIndexForward=True,
            Limit=limit,
        )
        return [_from_ddb(i) for i in resp.get("Items", [])]

    def get_conv_state(self, chat_id: str) -> dict[str, Any] | None:
        return self.get_journey(f"conv:{chat_id}")

    def save_conv_state(self, chat_id: str, step: str, draft: dict[str, Any]) -> None:
        item = {
            "journey_id": f"conv:{chat_id}",
            "user_chat_id": str(chat_id),
            "active": "0",
            "step": step,
            "draft": draft,
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        self.journeys_table.put_item(Item=_to_ddb(item))

    def clear_conv_state(self, chat_id: str) -> None:
        self.journeys_table.delete_item(Key={"journey_id": f"conv:{chat_id}"})

    def find_journey_by_invite_token(self, invite_token: str) -> dict[str, Any] | None:
        """Scan active journeys for a matching pickup invite_token."""
        for journey in self.list_active_journeys():
            for contact in journey.get("pickup_contacts", []):
                if contact.get("invite_token") == invite_token:
                    return journey
        return None

    def get_user_lang(self, chat_id: str) -> str:
        item = self.get_journey(f"user:{chat_id}")
        if item and item.get("lang"):
            return str(item["lang"])
        return "en"

    def set_user_lang(self, chat_id: str, lang: str) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        self.journeys_table.put_item(
            Item=_to_ddb(
                {
                    "journey_id": f"user:{chat_id}",
                    "user_chat_id": str(chat_id),
                    "active": "0",
                    "lang": lang,
                    "updated_at_utc": now_iso,
                }
            )
        )
        active = self.get_active_for_chat(chat_id)
        if active:
            self.journeys_table.update_item(
                Key={"journey_id": active["journey_id"]},
                UpdateExpression="SET lang = :l, updated_at_utc = :u",
                ExpressionAttributeValues={":l": lang, ":u": now_iso},
            )

