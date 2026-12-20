"""Start or simulate a deterministic foggy-night replay for a journey.

Usage:
  1) Local deterministic walkthrough (prints all 6 replay frames + alert triggers):
     python scripts/start_replay.py

  2) Seed an active replay journey into DynamoDB (for live AWS PollerFunction demo):
     python scripts/start_replay.py --aws --table <JourneysTableName> --chat-id <TELEGRAM_CHAT_ID>
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.common.models import IST  # noqa: E402
from src.engine.alerts import AlertState, evaluate_alert_policy  # noqa: E402
from src.engine.money_guard import get_refund_guidance  # noqa: E402
from src.engine.plan_b import find_plan_b_options, format_plan_b_text  # noqa: E402
from src.engine.risk import evaluate_connection_risk  # noqa: E402
from src.providers.replay import ReplayProvider  # noqa: E402


def run_local_replay(profile: str = "backpack", ticket_mode: str = "separate") -> None:
    base = ReplayProvider()
    state = AlertState()
    print(f"=== Fog Mode Local Replay ({base.frame_count()} frames, profile={profile}, ticket={ticket_mode}) ===\n")

    for idx in range(base.frame_count()):
        provider = ReplayProvider(step_index=idx)
        st_a = provider.get_train_status("12301")
        st_b = provider.get_train_status("12417")
        sim_now = st_a.update_time or datetime.now(IST)
        now_utc = sim_now.astimezone(timezone.utc)

        verdict = evaluate_connection_risk(
            st_a, st_b, transfer_station="CNB", transfer_profile=profile, seed=42
        )
        decision = evaluate_alert_policy(verdict, state, now_utc=now_utc)

        print(
            f"[Frame {idx + 1}] {sim_now.strftime('%d %b %H:%M')} IST | "
            f"12301 @ {st_a.current_station or 'START'} (+{st_a.delay_minutes}m) | "
            f"12417 (+{st_b.delay_minutes}m) -> "
            f"{verdict.verdict} ({verdict.probability:.0f}%) | "
            f"Alert: {decision.should_alert} ({decision.reason})"
        )

        if decision.should_alert:
            state = AlertState(
                last_verdict=verdict.verdict,
                last_probability=verdict.probability,
                last_alert_at_utc=now_utc,
                decide_by_alerted=state.decide_by_alerted or decision.mark_decide_by_alerted,
            )
            if verdict.verdict in ("RISKY", "LIKELY_MISS"):
                opts = find_plan_b_options(
                    "CNB", "NDLS", verdict.expected_arrival, verdict.required_transfer_minutes, provider=provider, exclude_train_no="12417"
                )
                print("  " + format_plan_b_text(opts, "CNB", "NDLS").replace("\n", "\n  "))
                mg = get_refund_guidance(ticket_mode, verdict.expected_arrival)
                print("  " + mg.format_short().replace("\n", "\n  "))
        print()


def seed_aws_journey(table_name: str, chat_id: str, profile: str, ticket_mode: str, region: str) -> None:
    import boto3
    from src.common.db import JourneyRepository

    ddb = boto3.resource("dynamodb", region_name=region)
    repo = JourneyRepository(journeys_table_name=table_name, snapshots_table_name=table_name, dynamodb_resource=ddb)
    item = repo.create_journey(
        user_chat_id=chat_id,
        leg_a={"train_no": "12301", "date": "2026-12-20", "board": "GAYA", "transfer_station": "CNB"},
        leg_b={"train_no": "12417", "date": "2026-12-20", "transfer_station": "CNB", "dest": "NDLS"},
        ticket_mode=ticket_mode,
        transfer_profile=profile,
    )
    print(f"Seeded active journey in {table_name}:")
    print(f"  journey_id : {item['journey_id']}")
    print(f"  chat_id    : {chat_id}")
    print("PollerFunction (every 5 min) will now evaluate this journey in replay mode.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run or seed Fog Mode replay.")
    parser.add_argument("--aws", action="store_true", help="Seed journey into DynamoDB instead of local walkthrough")
    parser.add_argument("--table", default=os.environ.get("JOURNEYS_TABLE", ""), help="DynamoDB JourneysTable name")
    parser.add_argument("--chat-id", default="", help="Telegram chat_id to receive alerts")
    parser.add_argument("--region", default="ap-south-1", help="AWS region (default: ap-south-1)")
    parser.add_argument("--profile", default="backpack", choices=["backpack", "family_luggage", "wheelchair_elderly"])
    parser.add_argument("--ticket-mode", default="separate", choices=["linked_pnr", "separate", "unknown"])
    args = parser.parse_args()

    if args.aws:
        if not args.table or not args.chat_id:
            print("ERROR: --aws requires --table <JourneysTableName> and --chat-id <TelegramChatId>")
            return 2
        seed_aws_journey(args.table, args.chat_id, args.profile, args.ticket_mode, args.region)
        return 0

    run_local_replay(profile=args.profile, ticket_mode=args.ticket_mode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
