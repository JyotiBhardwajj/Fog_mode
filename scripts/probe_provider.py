"""Phase 0: Probe the configured live train-status API for TRAIN_A and TRAIN_B.

Uses LiveProvider (/api/LiveTrainApi/?trainnumber=...&start_day=0, 45s timeout,
1 retry, 2s delay between trains) and prints normalized summary fields.
Never prints API keys.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.providers.live import LiveProvider, parse_live_payload  # noqa: E402


def load_dotenv(env_path: Path) -> None:
    """Load key=value pairs from .env into os.environ if not already set."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def main() -> int:
    load_dotenv(REPO_ROOT / ".env")

    parser = argparse.ArgumentParser(description="Probe live train status API.")
    parser.add_argument("--trains", nargs="+", help="Train numbers to probe")
    parser.add_argument("--start-day", type=int, default=0, help="start_day query param (default: 0)")
    args = parser.parse_args()

    trains = args.trains or [
        t for t in (os.environ.get("TRAIN_A", "").strip(), os.environ.get("TRAIN_B", "").strip()) if t
    ]
    if not trains:
        print("ERROR: Provide --trains or set TRAIN_A and TRAIN_B in .env.")
        return 2

    try:
        provider = LiveProvider.from_env()
    except ValueError as exc:
        print(f"ERROR: {exc}")
        return 2

    for idx, train_no in enumerate(trains):
        if idx > 0:
            time.sleep(2.0)

        print(f"\n=== Probing train {train_no} (start_day={args.start_day}) ===")
        res = provider.fetch_raw(train_no, start_day=args.start_day)
        print(f"HTTP Status       : {res.get('status')}")
        print(f"Latency           : {res.get('latency_ms')} ms")
        print(f"Rate Limits       : {res.get('rate_limit_headers') or 'none reported in headers'}")

        if not res.get("ok"):
            print(f"Error             : {res.get('error')}")
            continue

        try:
            status = parse_live_payload(train_no, res["payload"])
        except Exception as exc:
            print(f"Parse Error       : {exc}")
            continue

        curr_display = status.current_station or "(not started)"
        stale_display = (
            f"{status.staleness_minutes} min" if status.staleness_minutes is not None else "unknown"
        )
        print(f"Train             : {status.train_no}")
        print(f"Start Date        : {status.train_start_date}")
        print(f"Delay             : {status.delay_minutes} min")
        print(f"Current Station   : {curr_display}")
        print(f"Next Stop         : {status.next_station or '(none)'}")
        print(f"Staleness Minutes : {stale_display}")
        print("First 3 Upcoming Stations:")
        if not status.upcoming_stations:
            print("  (none)")
        else:
            for stop in status.upcoming_stations[:3]:
                sched_arr = (
                    stop.scheduled_arrival.strftime("%Y-%m-%d %H:%M")
                    if stop.scheduled_arrival
                    else "-"
                )
                print(
                    f"  - {stop.station_code}: sta={stop.sta_hhmm} etd={stop.etd_hhmm} "
                    f"halt={stop.halt_minutes}m resolved_arr={sched_arr}"
                )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
