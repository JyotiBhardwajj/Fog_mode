"""Core domain models for Fog Mode."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30))


@dataclass(frozen=True)
class StationStop:
    station_code: str
    scheduled_arrival: datetime | None = None
    scheduled_departure: datetime | None = None
    sta_hhmm: str | None = None
    eta_hhmm: str | None = None
    etd_hhmm: str | None = None
    halt_minutes: int = 0
    arrival_delay: int | None = None
    departure_delay: int | None = None
    lat: float | None = None
    lng: float | None = None
    is_passed: bool = False


@dataclass
class TrainStatus:
    train_no: str
    train_start_date: date | None
    current_station: str
    not_started: bool
    delay_minutes: int
    next_station: str
    next_stoppage_time_diff: str | int | None = None
    next_stoppage_delay: int | None = None
    update_time: datetime | None = None
    status_as_of: str | None = None
    staleness_minutes: float | None = None
    previous_stations: list[StationStop] = field(default_factory=list)
    upcoming_stations: list[StationStop] = field(default_factory=list)
    stations: list[StationStop] = field(default_factory=list)
    raw_payload: dict[str, Any] | None = None


@dataclass(frozen=True)
class RiskVerdict:
    probability: float
    verdict: str  # SAFE | RISKY | LIKELY_MISS
    expected_arrival: datetime
    arrival_p10: datetime
    arrival_p90: datetime
    expected_b_departure: datetime
    required_transfer_minutes: int
    decide_by: datetime
    reason: str
    samples: int = 2000

