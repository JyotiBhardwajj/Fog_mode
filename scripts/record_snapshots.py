"""Phase 0: Poll TRAIN_A and TRAIN_B every 5 minutes and append timestamped JSONL to data/recorded/."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from probe_provider import load_dotenv  # noqa: E402
from src.providers.live import LiveProvider  # noqa: E402


def main() -> int:
    load_dotenv(REPO_ROOT / ".env")

    parser = argparse.ArgumentParser(description="Record live train snapshots every 5 minutes.")
    parser.add_argument("--trains", nargs="+", help="Train numbers to poll")
    parser.add_argument("--start-day", type=int, default=0, help="start_day query param (default: 0)")
    parser.add_argument("--interval", type=int, default=300, help="Seconds between polls (default: 300)")
    parser.add_argument("--iterations", type=int, default=0, help="Max poll cycles (0 = run until Ctrl+C)")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "data" / "recorded"), help="Output directory")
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

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    session_stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_file = out_dir / f"snapshots_{session_stamp}.jsonl"

    print(f"Recording trains {trains} (start_day={args.start_day}) every {args.interval}s -> {out_file}")
    cycle = 0
    try:
        while True:
            cycle += 1
            now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
            with out_file.open("a", encoding="utf-8") as fh:
                for idx, train_no in enumerate(trains):
                    if idx > 0:
                        time.sleep(2.0)

                    res = provider.fetch_raw(train_no, start_day=args.start_day)
                    record = {
                        "recorded_at_utc": now_iso,
                        "cycle": cycle,
                        "train_no": train_no,
                        "start_day": args.start_day,
                        "ok": res.get("ok"),
                        "status": res.get("status"),
                        "latency_ms": res.get("latency_ms"),
                        "rate_limit_headers": res.get("rate_limit_headers"),
                        "payload": res.get("payload"),
                        "error": res.get("error"),
                    }
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                    print(
                        f"[{now_iso}] cycle={cycle} train={train_no} "
                        f"status={res.get('status')} latency={res.get('latency_ms')}ms ok={res.get('ok')}"
                    )

            if args.iterations and cycle >= args.iterations:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped by user.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
