"""Unit tests for the Monte Carlo risk engine and ReplayProvider."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from src.common.models import IST, StationStop, TrainStatus
from src.engine.risk import evaluate_connection_risk
from src.providers.replay import ReplayProvider


def _make_train(
    train_no: str,
    current_station: str,
    delay_minutes: int,
    stops: list[tuple[str, datetime, datetime, bool]],
) -> TrainStatus:
    station_objs = [
        StationStop(
            station_code=code,
            scheduled_arrival=arr,
            scheduled_departure=dep,
            is_passed=passed,
        )
        for code, arr, dep, passed in stops
    ]
    return TrainStatus(
        train_no=train_no,
        train_start_date=stops[0][1].date(),
        current_station=current_station,
        not_started=not bool(current_station),
        delay_minutes=delay_minutes,
        next_station="",
        stations=station_objs,
    )


def test_a_on_time_is_safe() -> None:
    base = datetime(2026, 12, 19, 13, 0, tzinfo=IST)  # Daytime
    train_a = _make_train(
        "12301",
        current_station="GAYA",
        delay_minutes=0,
        stops=[
            ("GAYA", base, base + timedelta(minutes=5), False),
            ("DDU", base + timedelta(hours=2), base + timedelta(hours=2, minutes=5), False),
            ("CNB", base + timedelta(hours=4), base + timedelta(hours=4, minutes=5), False),
        ],
    )
    train_b = _make_train(
        "12417",
        current_station="",
        delay_minutes=0,
        stops=[
            ("CNB", base + timedelta(hours=5, minutes=15), base + timedelta(hours=5, minutes=20), False),
        ],
    )
    verdict = evaluate_connection_risk(train_a, train_b, "CNB", transfer_profile="backpack", seed=42)
    assert verdict.verdict == "SAFE"
    assert verdict.probability >= 80.0
    assert verdict.samples == 2000


def test_a_late_b_on_time_is_likely_miss() -> None:
    base = datetime(2026, 12, 19, 23, 0, tzinfo=IST)  # Fog hours
    train_a = _make_train(
        "12301",
        current_station="PRYJ",
        delay_minutes=110,
        stops=[
            ("PRYJ", base, base + timedelta(minutes=2), False),
            ("CNB", base + timedelta(hours=2), base + timedelta(hours=2, minutes=5), False),
        ],
    )
    train_b = _make_train(
        "12417",
        current_station="",
        delay_minutes=0,
        stops=[
            ("CNB", base + timedelta(hours=3, minutes=30), base + timedelta(hours=3, minutes=35), False),
        ],
    )
    verdict = evaluate_connection_risk(train_a, train_b, "CNB", transfer_profile="backpack", seed=42)
    assert verdict.verdict == "LIKELY_MISS"
    assert verdict.probability < 40.0


def test_a_late_b_also_late_recovers_connection() -> None:
    base = datetime(2026, 12, 19, 23, 0, tzinfo=IST)
    train_a = _make_train(
        "12301",
        current_station="PRYJ",
        delay_minutes=110,
        stops=[
            ("PRYJ", base, base + timedelta(minutes=2), False),
            ("CNB", base + timedelta(hours=2), base + timedelta(hours=2, minutes=5), False),
        ],
    )
    train_b = _make_train(
        "12417",
        current_station="PRYJ",
        delay_minutes=130,
        stops=[
            ("CNB", base + timedelta(hours=3, minutes=30), base + timedelta(hours=3, minutes=35), False),
        ],
    )
    verdict = evaluate_connection_risk(train_a, train_b, "CNB", transfer_profile="backpack", seed=42)
    assert verdict.probability >= 80.0
    assert verdict.verdict == "SAFE"


def test_fog_hour_variance_wider_than_daytime() -> None:
    day_base = datetime(2026, 12, 19, 13, 0, tzinfo=IST)
    fog_base = datetime(2026, 12, 20, 1, 0, tzinfo=IST)

    def run_for(start: datetime):
        train_a = _make_train(
            "12301",
            current_station="S1",
            delay_minutes=10,
            stops=[
                ("S1", start, start + timedelta(minutes=2), False),
                ("S2", start + timedelta(hours=1), start + timedelta(hours=1, minutes=2), False),
                ("S3", start + timedelta(hours=2), start + timedelta(hours=2, minutes=2), False),
                ("DEST", start + timedelta(hours=3), start + timedelta(hours=3, minutes=2), False),
            ],
        )
        train_b = _make_train(
            "12417",
            current_station="",
            delay_minutes=0,
            stops=[("DEST", start + timedelta(hours=3, minutes=45), start + timedelta(hours=3, minutes=50), False)],
        )
        return evaluate_connection_risk(train_a, train_b, "DEST", seed=7)

    day_v = run_for(day_base)
    fog_v = run_for(fog_base)

    day_spread = (day_v.arrival_p90 - day_v.arrival_p10).total_seconds()
    fog_spread = (fog_v.arrival_p90 - fog_v.arrival_p10).total_seconds()
    assert fog_spread > day_spread
    assert fog_v.probability < day_v.probability


def test_profile_buffer_affects_probability() -> None:
    base = datetime(2026, 12, 19, 14, 0, tzinfo=IST)
    train_a = _make_train(
        "12301",
        current_station="S1",
        delay_minutes=0,
        stops=[
            ("S1", base, base + timedelta(minutes=2), False),
            ("CNB", base + timedelta(hours=1), base + timedelta(hours=1, minutes=5), False),
        ],
    )
    train_b = _make_train(
        "12417",
        current_station="",
        delay_minutes=0,
        stops=[("CNB", base + timedelta(hours=1, minutes=20), base + timedelta(hours=1, minutes=25), False)],
    )
    backpack_v = evaluate_connection_risk(train_a, train_b, "CNB", transfer_profile="backpack", seed=99)
    wheelchair_v = evaluate_connection_risk(
        train_a, train_b, "CNB", transfer_profile="wheelchair_elderly", seed=99
    )
    assert backpack_v.required_transfer_minutes < wheelchair_v.required_transfer_minutes
    assert backpack_v.probability > wheelchair_v.probability


def test_replay_provider_progression() -> None:
    t0 = datetime(2026, 12, 19, 16, 0, tzinfo=timezone.utc)
    provider = ReplayProvider(time_compression=60.0, replay_start_utc=t0)

    a0 = provider.get_train_status("12301", now_utc=t0)
    b0 = provider.get_train_status("12417", now_utc=t0)
    v0 = evaluate_connection_risk(a0, b0, "CNB", seed=42)

    # 90 simulated minutes later = 1.5 real minutes at 60x compression
    t90 = t0 + timedelta(minutes=1.5)
    a90 = provider.get_train_status("12301", now_utc=t90)
    b90 = provider.get_train_status("12417", now_utc=t90)
    v90 = evaluate_connection_risk(a90, b90, "CNB", seed=42)

    # 150 simulated minutes later = 2.5 real minutes at 60x compression (B also delayed)
    t150 = t0 + timedelta(minutes=2.5)
    a150 = provider.get_train_status("12301", now_utc=t150)
    b150 = provider.get_train_status("12417", now_utc=t150)
    v150 = evaluate_connection_risk(a150, b150, "CNB", seed=42)

    assert v0.verdict == "SAFE"
    assert v90.verdict == "LIKELY_MISS"
    assert v150.probability > v90.probability
