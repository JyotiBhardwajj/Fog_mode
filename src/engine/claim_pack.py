"""Post-journey Fog Claim Pack generator from logged SnapshotsTable history."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from src.common.models import IST
from src.engine.money_guard import get_refund_guidance


def build_claim_pack(
    journey: dict[str, Any],
    snapshots: list[dict[str, Any]],
    lang: str = "en",
) -> str:
    """Build a plain-text summary of logged delays and IRCTC refund guidance."""
    leg_a = journey["leg_a"]
    leg_b = journey["leg_b"]
    ticket_mode = journey.get("ticket_mode", "unknown")

    max_a_delay = max((int(s.get("train_a_delay", 0)) for s in snapshots), default=0)
    max_b_delay = max((int(s.get("train_b_delay", 0)) for s in snapshots), default=0)

    lines = [
        f"FOG CLAIM PACK ({leg_a['train_no']} -> {leg_b['train_no']} @ {leg_a['transfer_station']})",
        f"Journey ID: {journey['journey_id']}",
        f"Snapshots logged: {len(snapshots)} | Max Train A delay: +{max_a_delay}m | Max Train B delay: +{max_b_delay}m",
    ]

    if snapshots:
        lines.append("Recent delay log:")
        for snap in snapshots[-5:]:
            ts_raw = str(snap.get("recorded_at_utc", ""))
            try:
                ts_ist = datetime.fromisoformat(ts_raw).astimezone(IST).strftime("%d %b %H:%M")
            except ValueError:
                ts_ist = ts_raw[:16]
            lines.append(
                f"- {ts_ist} IST: A@{snap.get('train_a_station') or '-'} (+{snap.get('train_a_delay', 0)}m), "
                f"B (+{snap.get('train_b_delay', 0)}m) -> {snap.get('verdict', '-')}"
            )

    mg = get_refund_guidance(ticket_mode, lang=lang)
    lines.append("")
    lines.append(mg.format_short(lang=lang))
    return "\n".join(lines)
