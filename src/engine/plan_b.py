"""Plan B finder: next connecting trains after expected arrival + transfer time."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from src.common.config import load_yaml_config
from src.common.i18n import get_lang_bundle
from src.common.models import IST
from src.providers.base import DataProvider


@dataclass(frozen=True)
class PlanBOption:
    train_no: str
    name: str
    scheduled_departure: datetime
    expected_departure: datetime
    delay_minutes: int
    seat_availability: str


def find_plan_b_options(
    transfer_station: str,
    dest: str,
    expected_arrival: datetime,
    required_transfer_minutes: int,
    provider: DataProvider | None = None,
    exclude_train_no: str | None = None,
    corridors_config: dict[str, Any] | None = None,
    limit: int = 3,
    lang: str = "en",
) -> list[PlanBOption]:
    """Return up to `limit` next trains departing after expected_arrival + transfer buffer."""
    cfg = corridors_config or load_yaml_config("plan_b_corridors.yaml")
    corridors = cfg.get("corridors", {})
    key = f"{transfer_station.strip().upper()}->{dest.strip().upper()}"
    candidates = corridors.get(key, [])
    if not candidates:
        return []

    bundle = get_lang_bundle(lang)
    default_seat = bundle.get("plan_b_seat_default", "Check IRCTC/NTES")

    earliest_dep = expected_arrival.astimezone(IST) + timedelta(minutes=required_transfer_minutes)
    anchor_date = earliest_dep.date()
    options: list[PlanBOption] = []

    for cand in candidates:
        t_no = str(cand["train_no"]).strip()
        if exclude_train_no and t_no == str(exclude_train_no).strip():
            continue

        hh, mm = map(int, str(cand["dep_hhmm"]).split(":"))
        sched_dep = datetime(anchor_date.year, anchor_date.month, anchor_date.day, hh, mm, tzinfo=IST)
        if sched_dep < earliest_dep - timedelta(hours=6):
            sched_dep += timedelta(days=1)

        delay_mins = 0
        seat_info = str(cand.get("seat_availability") or default_seat)
        if provider is not None:
            try:
                st = provider.get_train_status(t_no)
                delay_mins = max(0, st.delay_minutes)
            except Exception:
                delay_mins = 0

        exp_dep = sched_dep + timedelta(minutes=delay_mins)
        if exp_dep >= earliest_dep:
            options.append(
                PlanBOption(
                    train_no=t_no,
                    name=str(cand.get("name", t_no)),
                    scheduled_departure=sched_dep,
                    expected_departure=exp_dep,
                    delay_minutes=delay_mins,
                    seat_availability=seat_info,
                )
            )

    options.sort(key=lambda o: o.expected_departure)
    return options[:limit]


def format_plan_b_text(
    options: list[PlanBOption],
    transfer_station: str,
    dest: str,
    lang: str = "en",
) -> str:
    bundle = get_lang_bundle(lang)
    t_code = transfer_station.upper()
    d_code = dest.upper()
    if not options:
        return bundle["plan_b_none"].format(transfer=t_code, dest=d_code)

    lines = [bundle["plan_b_header"].format(transfer=t_code, dest=d_code)]
    for opt in options:
        delay_str = (
            bundle["plan_b_delay"].format(delay=opt.delay_minutes)
            if opt.delay_minutes > 0
            else bundle["plan_b_on_time"]
        )
        lines.append(
            bundle["plan_b_item"].format(
                train_no=opt.train_no,
                name=opt.name,
                exp_dep=opt.expected_departure.astimezone(IST).strftime("%H:%M"),
                delay_str=delay_str,
                seat_availability=opt.seat_availability,
            )
        )
    return "\n".join(lines)
