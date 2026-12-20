"""LiveProvider: HTTP client & parser for RapidAPI LiveTrainApi."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time as dt_time, timedelta
from typing import Any

from src.common.models import IST, StationStop, TrainStatus
from src.providers.base import DataProvider

_HHMM_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def _parse_int(value: Any, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _parse_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_hhmm(value: Any) -> tuple[int, int] | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    m = _HHMM_RE.match(text)
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute
    return None


def _parse_halt_minutes(value: Any) -> int:
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    text = str(value).strip()
    m = re.search(r"(\d+)", text)
    return int(m.group(1)) if m else 0


def parse_start_date(value: Any) -> date | None:
    if not value:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%Y%m%d", "%d %b %Y", "%d %B %Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_update_time(value: Any, anchor_date: date | None = None, now: datetime | None = None) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=IST)

    text = str(value).strip()
    if not text:
        return None

    # ISO-8601
    try:
        iso_text = text.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(iso_text)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=IST)
        return parsed.astimezone(IST)
    except ValueError:
        pass

    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%d %b %Y %H:%M",
        "%d %b %Y, %H:%M",
    ):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=IST)
        except ValueError:
            continue

    hhmm = _parse_hhmm(text)
    if hhmm is not None:
        base_date = anchor_date or (now.astimezone(IST).date() if now else datetime.now(IST).date())
        return datetime.combine(base_date, dt_time(hhmm[0], hhmm[1]), tzinfo=IST)

    return None


def _build_station_stops(
    raw_stations: list[dict[str, Any]],
    anchor_date: date,
    is_passed: bool,
    current_date: date,
    prev_minutes: int | None,
) -> tuple[list[StationStop], date, int | None]:
    stops: list[StationStop] = []
    for item in raw_stations:
        if not isinstance(item, dict):
            continue
        code = str(item.get("station_code") or "").strip()
        sta_str = item.get("sta") or None
        eta_str = item.get("eta") or None
        etd_str = item.get("etd") or None
        halt_mins = _parse_halt_minutes(item.get("halt"))

        # Note: eta for future stations is only the schedule, not a forecast.
        arr_hhmm = _parse_hhmm(sta_str) or _parse_hhmm(eta_str) or _parse_hhmm(etd_str)
        dep_hhmm = _parse_hhmm(etd_str)

        sched_arr: datetime | None = None
        sched_dep: datetime | None = None

        if arr_hhmm is not None:
            arr_mins = arr_hhmm[0] * 60 + arr_hhmm[1]
            if prev_minutes is not None and arr_mins < prev_minutes:
                current_date = current_date + timedelta(days=1)
            prev_minutes = arr_mins
            sched_arr = datetime.combine(current_date, dt_time(arr_hhmm[0], arr_hhmm[1]), tzinfo=IST)

        if dep_hhmm is not None:
            dep_mins = dep_hhmm[0] * 60 + dep_hhmm[1]
            dep_date = current_date
            if prev_minutes is not None and dep_mins < prev_minutes:
                dep_date = current_date + timedelta(days=1)
                current_date = dep_date
            prev_minutes = dep_mins
            sched_dep = datetime.combine(dep_date, dt_time(dep_hhmm[0], dep_hhmm[1]), tzinfo=IST)
        elif sched_arr is not None:
            sched_dep = sched_arr + timedelta(minutes=halt_mins)

        stops.append(
            StationStop(
                station_code=code,
                scheduled_arrival=sched_arr,
                scheduled_departure=sched_dep,
                sta_hhmm=str(sta_str).strip() if sta_str else None,
                eta_hhmm=str(eta_str).strip() if eta_str else None,
                etd_hhmm=str(etd_str).strip() if etd_str else None,
                halt_minutes=halt_mins,
                arrival_delay=_parse_int(item.get("arrival_delay")),
                departure_delay=_parse_int(item.get("departure_delay")),
                lat=_parse_float(item.get("station_lat")),
                lng=_parse_float(item.get("station_lng")),
                is_passed=is_passed,
            )
        )
    return stops, current_date, prev_minutes


def parse_live_payload(
    train_no: str,
    payload: dict[str, Any],
    now: datetime | None = None,
) -> TrainStatus:
    """Parse RapidAPI LiveTrainApi JSON payload into a normalized TrainStatus."""
    now_ist = (now or datetime.now(IST)).astimezone(IST)
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        raise ValueError("Unexpected live API payload: missing 'data' object")

    start_date = parse_start_date(data.get("train_start_date"))
    anchor_date = start_date or now_ist.date()

    current_station = str(data.get("current_station_code") or "").strip()
    not_started = not bool(current_station)
    delay_minutes = _parse_int(data.get("delay"), default=0) or 0

    next_info = data.get("next_stoppage_info")
    if not isinstance(next_info, dict):
        next_info = {}
    next_station = str(next_info.get("next_stoppage") or "").strip()
    next_time_diff = next_info.get("next_stoppage_time_diff")
    next_delay = _parse_int(next_info.get("next_stoppage_delay"))

    raw_prev = data.get("previous_stations") or []
    raw_up = data.get("upcoming_stations") or []

    prev_stops, cur_date, prev_mins = _build_station_stops(
        raw_prev if isinstance(raw_prev, list) else [],
        anchor_date=anchor_date,
        is_passed=True,
        current_date=anchor_date,
        prev_minutes=None,
    )
    up_stops, _, _ = _build_station_stops(
        raw_up if isinstance(raw_up, list) else [],
        anchor_date=anchor_date,
        is_passed=False,
        current_date=cur_date,
        prev_minutes=prev_mins,
    )

    if not next_station and up_stops:
        next_station = up_stops[0].station_code

    update_dt = parse_update_time(data.get("update_time"), anchor_date=now_ist.date(), now=now_ist)
    staleness_minutes: float | None = None
    if update_dt is not None:
        staleness_minutes = max(0.0, round((now_ist - update_dt).total_seconds() / 60.0, 1))

    return TrainStatus(
        train_no=str(train_no),
        train_start_date=start_date,
        current_station=current_station,
        not_started=not_started,
        delay_minutes=delay_minutes,
        next_station=next_station,
        next_stoppage_time_diff=next_time_diff,
        next_stoppage_delay=next_delay,
        update_time=update_dt,
        status_as_of=str(data.get("status_as_of") or "").strip() or None,
        staleness_minutes=staleness_minutes,
        previous_stations=prev_stops,
        upcoming_stations=up_stops,
        stations=prev_stops + up_stops,
        raw_payload=payload,
    )


class LiveProvider(DataProvider):
    """Live train status provider backed by RapidAPI LiveTrainApi."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        api_host: str = "",
        status_path: str = "/api/LiveTrainApi/",
        key_header: str = "x-rapidapi-key",
        timeout: int = 45,
        retries: int = 1,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.api_host = api_host
        self.status_path = "/" + status_path.lstrip("/")
        self.key_header = key_header
        self.timeout = timeout
        self.retries = retries

    @classmethod
    def from_env(cls) -> "LiveProvider":
        base_url = os.environ.get("TRAIN_API_BASE_URL", "").strip()
        api_key = os.environ.get("TRAIN_API_KEY", "").strip()
        api_host = os.environ.get("TRAIN_API_HOST", "").strip()
        status_path = os.environ.get("TRAIN_API_STATUS_PATH", "/api/LiveTrainApi/").strip() or "/api/LiveTrainApi/"
        key_header = os.environ.get("TRAIN_API_KEY_HEADER", "x-rapidapi-key").strip() or "x-rapidapi-key"
        if not base_url or not api_key:
            raise ValueError("TRAIN_API_BASE_URL and TRAIN_API_KEY must be set for LiveProvider")
        return cls(
            base_url=base_url,
            api_key=api_key,
            api_host=api_host,
            status_path=status_path,
            key_header=key_header,
        )

    def build_url(self, train_no: str, start_day: int = 0) -> str:
        query = urllib.parse.urlencode({"trainnumber": str(train_no), "start_day": int(start_day)})
        return f"{self.base_url}{self.status_path}?{query}"

    def fetch_raw(self, train_no: str, start_day: int = 0) -> dict[str, Any]:
        """Execute HTTP GET with 45s timeout and 1 retry on transient failure."""
        url = self.build_url(train_no, start_day=start_day)
        headers = {
            "Accept": "application/json",
            "User-Agent": "fog-mode/1.0",
            self.key_header: self.api_key,
        }
        if self.api_host:
            headers["x-rapidapi-host"] = self.api_host

        last_result: dict[str, Any] = {}
        for attempt in range(self.retries + 1):
            req = urllib.request.Request(url, headers=headers, method="GET")
            t0 = time.perf_counter()
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                    rate_headers = {
                        k: v
                        for k, v in resp_headers.items()
                        if "ratelimit" in k or "rate-limit" in k or k == "retry-after"
                    }
                    try:
                        payload = json.loads(raw)
                    except json.JSONDecodeError:
                        payload = {"_raw_text": raw[:500]}
                    return {
                        "ok": True,
                        "status": resp.status,
                        "latency_ms": elapsed_ms,
                        "rate_limit_headers": rate_headers,
                        "payload": payload,
                    }
            except urllib.error.HTTPError as exc:
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                body = exc.read().decode("utf-8", errors="replace")[:500]
                resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
                rate_headers = {
                    k: v
                    for k, v in resp_headers.items()
                    if "ratelimit" in k or "rate-limit" in k or k == "retry-after"
                }
                last_result = {
                    "ok": False,
                    "status": exc.code,
                    "latency_ms": elapsed_ms,
                    "rate_limit_headers": rate_headers,
                    "error": body,
                }
                retryable = exc.code in (429, 500, 502, 503, 504)
            except Exception as exc:
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                last_result = {
                    "ok": False,
                    "status": None,
                    "latency_ms": elapsed_ms,
                    "rate_limit_headers": {},
                    "error": str(exc),
                }
                retryable = True

            if attempt < self.retries and retryable:
                time.sleep(2.0)
            else:
                break

        return last_result

    def get_train_status(
        self,
        train_no: str,
        start_date: date | None = None,
        start_day: int = 0,
    ) -> TrainStatus:
        res = self.fetch_raw(train_no, start_day=start_day)
        if not res.get("ok"):
            raise RuntimeError(
                f"LiveProvider failed for train {train_no} "
                f"(status={res.get('status')}): {res.get('error')}"
            )
        return parse_live_payload(train_no, res["payload"])
