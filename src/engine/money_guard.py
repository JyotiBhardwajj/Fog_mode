"""Config-driven Money Guard (IRCTC refund / TDR guidance, zero AWS dependencies)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from src.common.config import load_yaml_config
from src.common.i18n import get_lang_bundle
from src.common.models import IST


@dataclass(frozen=True)
class RefundGuidance:
    ticket_mode: str
    title: str
    summary: str
    action: str
    tdr_deadline_ist: datetime | None
    disclaimer: str
    lang: str = "en"

    def format_short(self, lang: str | None = None) -> str:
        bundle = get_lang_bundle(lang or self.lang)
        lines = [
            bundle["money_guard_header"].format(title=self.title),
            self.summary,
            self.action,
        ]
        if self.tdr_deadline_ist is not None:
            lines.append(
                bundle["money_guard_tdr_deadline"].format(
                    deadline=self.tdr_deadline_ist.astimezone(IST).strftime("%d %b %H:%M")
                )
            )
        lines.append(bundle["money_guard_note"].format(disclaimer=self.disclaimer))
        return "\n".join(lines)


def get_refund_guidance(
    ticket_mode: str,
    expected_leg_a_arrival: datetime | None = None,
    refund_config: dict[str, Any] | None = None,
    lang: str = "en",
) -> RefundGuidance:
    """Return config-driven refund/TDR guidance for linked_pnr, separate, or unknown."""
    cfg = refund_config or load_yaml_config("refund_rules.yaml")
    rules = cfg.get("rules", {})

    mode = (ticket_mode or "unknown").strip().lower()
    if mode not in rules:
        mode = "unknown"
    rule = rules[mode]

    bundle = get_lang_bundle(lang)
    loc_rules = bundle.get("money_guard_rules", {})
    loc_rule = loc_rules.get(mode, {})

    tdr_deadline: datetime | None = None
    if mode == "linked_pnr" and expected_leg_a_arrival is not None:
        hours = int(rule.get("tdr_deadline_hours_after_leg_a_arrival", 3))
        tdr_deadline = expected_leg_a_arrival.astimezone(IST) + timedelta(hours=hours)

    return RefundGuidance(
        ticket_mode=mode,
        title=str(loc_rule.get("title") or rule.get("title", mode)),
        summary=str(loc_rule.get("summary") or rule.get("summary", "")),
        action=str(loc_rule.get("action") or rule.get("action", "")),
        tdr_deadline_ist=tdr_deadline,
        disclaimer=str(bundle.get("money_guard_disclaimer") or cfg.get("disclaimer", "")),
        lang=lang,
    )
