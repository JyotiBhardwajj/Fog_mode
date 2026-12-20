"""Pure-Python Monte Carlo connection risk engine (zero AWS dependencies)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Any

from src.common.config import load_yaml_config
from src.common.i18n import get_lang_bundle
from src.common.models import IST, RiskVerdict, StationStop, TrainStatus


def is_fog_hour(dt: datetime, start_hour: int = 22, end_hour: int = 10) -> bool:
    """Return True if dt (in IST) falls within winter fog hours (e.g., 22:00-10:00)."""
    hour = dt.astimezone(IST).hour
    if start_hour > end_hour:
        return hour >= start_hour or hour < end_hour
    return start_hour <= hour < end_hour


def _find_station_index(stations: list[StationStop], station_code: str) -> int | None:
    target = station_code.strip().upper()
    for idx, stop in enumerate(stations):
        if stop.station_code.strip().upper() == target:
            return idx
    return None


def _resolve_current_index(train: TrainStatus, transfer_idx: int) -> int:
    if train.not_started or not train.current_station:
        return 0
    idx = _find_station_index(train.stations, train.current_station)
    if idx is not None:
        return min(idx, transfer_idx)
    for i, stop in enumerate(train.stations):
        if not stop.is_passed:
            return min(i, transfer_idx)
    return 0


def evaluate_connection_risk(
    train_a: TrainStatus,
    train_b: TrainStatus,
    transfer_station: str,
    transfer_profile: str = "backpack",
    platform_change: bool = True,
    now: datetime | None = None,
    n_samples: int = 2000,
    seed: int | None = None,
    transfer_config: dict[str, Any] | None = None,
    fog_config: dict[str, Any] | None = None,
    lang: str = "en",
) -> RiskVerdict:
    """Run 2,000-sample Monte Carlo simulation for a two-train connection."""
    t_cfg = transfer_config or load_yaml_config("transfer_profiles.yaml")
    f_cfg = fog_config or load_yaml_config("fog_corridors.yaml")

    profiles = t_cfg.get("profiles", {"backpack": 8, "family_luggage": 15, "wheelchair_elderly": 25})
    if transfer_profile not in profiles:
        raise ValueError(f"Unknown transfer_profile: {transfer_profile!r}")
    extra_platform = int(t_cfg.get("platform_change_extra_minutes", 7)) if platform_change else 0
    required_transfer = int(profiles[transfer_profile]) + extra_platform

    a_idx = _find_station_index(train_a.stations, transfer_station)
    if a_idx is None:
        raise ValueError(f"Transfer station {transfer_station!r} not found on Train {train_a.train_no}")
    b_idx = _find_station_index(train_b.stations, transfer_station)
    if b_idx is None:
        raise ValueError(f"Transfer station {transfer_station!r} not found on Train {train_b.train_no}")

    a_stop = train_a.stations[a_idx]
    b_stop = train_b.stations[b_idx]
    a_sched_arr = a_stop.scheduled_arrival or a_stop.scheduled_departure
    b_sched_dep = b_stop.scheduled_departure or b_stop.scheduled_arrival
    if a_sched_arr is None or b_sched_dep is None:
        raise ValueError(f"Missing scheduled time at transfer station {transfer_station!r}")

    curr_idx = _resolve_current_index(train_a, a_idx)
    remaining_stops = train_a.stations[curr_idx : a_idx + 1]
    remaining_segments = max(0, len(remaining_stops) - 1)

    fog_hours_cfg = f_cfg.get("fog_hours_ist", {"start_hour": 22, "end_hour": 10})
    fog_start_h = int(fog_hours_cfg.get("start_hour", 22))
    fog_end_h = int(fog_hours_cfg.get("end_hour", 10))
    fog_stations = {str(s).strip().upper() for s in f_cfg.get("fog_corridor_stations", [])}

    seg_cfg = f_cfg.get("segment_delay_delta_minutes", {})
    base_mean = float(seg_cfg.get("base_mean", -1.0))
    base_std = float(seg_cfg.get("base_std", 4.0))
    fog_h_mean = float(seg_cfg.get("fog_hour_mean_add", 7.0))
    fog_h_std_mult = float(seg_cfg.get("fog_hour_std_mult", 2.2))
    fog_c_mean = float(seg_cfg.get("fog_corridor_mean_add", 5.0))
    fog_c_std_mult = float(seg_cfg.get("fog_corridor_std_mult", 1.5))
    min_delta = float(seg_cfg.get("min_delta", -6.0))

    # Precompute (mean, std) for each remaining segment
    segment_params: list[tuple[float, float]] = []
    fog_hour_segments = 0
    fog_corridor_segments = 0

    for i in range(remaining_segments):
        u = remaining_stops[i]
        v = remaining_stops[i + 1]
        ref_dt = v.scheduled_arrival or u.scheduled_departure or a_sched_arr
        est_dt = ref_dt + timedelta(minutes=train_a.delay_minutes)
        in_fog_h = is_fog_hour(est_dt, fog_start_h, fog_end_h)
        in_fog_c = (
            u.station_code.strip().upper() in fog_stations
            or v.station_code.strip().upper() in fog_stations
        )
        if in_fog_h:
            fog_hour_segments += 1
        if in_fog_c:
            fog_corridor_segments += 1

        mean = base_mean + (fog_h_mean if in_fog_h else 0.0) + (fog_c_mean if in_fog_c else 0.0)
        std = base_std * (fog_h_std_mult if in_fog_h else 1.0) * (fog_c_std_mult if in_fog_c else 1.0)
        segment_params.append((mean, std))

    b_cfg = f_cfg.get("train_b_departure_uncertainty_minutes", {})
    b_base_std = float(b_cfg.get("base_std", 5.0))
    b_fog_mult = float(b_cfg.get("fog_hour_std_mult", 1.8))
    allow_early_b = bool(b_cfg.get("allow_early_departure", False))
    b_est_dep = b_sched_dep + timedelta(minutes=train_b.delay_minutes)
    b_std = b_base_std * (b_fog_mult if is_fog_hour(b_est_dep, fog_start_h, fog_end_h) else 1.0)

    rng = random.Random(seed)
    a_arrivals: list[datetime] = []
    b_departures: list[datetime] = []
    made_count = 0

    for _ in range(n_samples):
        delta_sum = 0.0
        for mean, std in segment_params:
            delta_sum += max(min_delta, rng.gauss(mean, std))
        a_arr = a_sched_arr + timedelta(minutes=train_a.delay_minutes + delta_sum)

        b_delta = rng.gauss(0.0, b_std)
        b_dep = b_sched_dep + timedelta(minutes=train_b.delay_minutes + b_delta)
        if not allow_early_b and b_dep < b_sched_dep:
            b_dep = b_sched_dep

        a_arrivals.append(a_arr)
        b_departures.append(b_dep)
        if a_arr + timedelta(minutes=required_transfer) <= b_dep:
            made_count += 1

    a_arrivals.sort()
    b_departures.sort()

    probability = round((made_count / n_samples) * 100.0, 1)
    if probability >= 80.0:
        verdict = "SAFE"
    elif probability >= 40.0:
        verdict = "RISKY"
    else:
        verdict = "LIKELY_MISS"

    p10 = a_arrivals[int(0.10 * (n_samples - 1))]
    p50 = a_arrivals[int(0.50 * (n_samples - 1))]
    p90 = a_arrivals[int(0.90 * (n_samples - 1))]
    b_p50 = b_departures[int(0.50 * (n_samples - 1))]

    # Decide at least 30 mins before the latest feasible transfer window
    decide_by = b_p50 - timedelta(minutes=required_transfer + 30)

    bundle = get_lang_bundle(lang)
    fog_note = bundle["fog_note"] if (fog_hour_segments > 0 or fog_corridor_segments > 0) else ""
    reason = bundle["risk_reason"].format(
        train_a=train_a.train_no,
        delay_a=train_a.delay_minutes,
        remaining_stops=remaining_segments,
        fog_note=fog_note,
        transfer=transfer_station.upper(),
        p10=p10.strftime("%H:%M"),
        p90=p90.strftime("%H:%M"),
        p50=p50.strftime("%H:%M"),
        train_b=train_b.train_no,
        b_dep=b_p50.strftime("%H:%M"),
        delay_b=train_b.delay_minutes,
        required_transfer=required_transfer,
    )

    return RiskVerdict(
        probability=probability,
        verdict=verdict,
        expected_arrival=p50,
        arrival_p10=p10,
        arrival_p90=p90,
        expected_b_departure=b_p50,
        required_transfer_minutes=required_transfer,
        decide_by=decide_by,
        reason=reason,
        samples=n_samples,
    )
