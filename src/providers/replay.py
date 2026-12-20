"""ReplayProvider: deterministic playback of recorded or synthetic delay snapshots."""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from src.common.config import REPO_ROOT
from src.common.models import IST, TrainStatus
from src.providers.base import DataProvider
from src.providers.live import parse_live_payload

DEFAULT_REPLAY_FILE = REPO_ROOT / "data" / "replay_fog_night.json"


class ReplayProvider(DataProvider):
    """Plays back timed JSON delay snapshots with optional time compression."""

    def __init__(
        self,
        replay_path: Path | str = DEFAULT_REPLAY_FILE,
        time_compression: float = 1.0,
        replay_start_utc: datetime | None = None,
        step_index: int | None = None,
    ) -> None:
        self.replay_path = Path(replay_path)
        self.time_compression = max(0.01, float(time_compression))
        self.replay_start_utc = replay_start_utc or datetime.now(timezone.utc)
        self.step_index = step_index
        self._data = self._load_file(self.replay_path)

    @staticmethod
    def _load_file(path: Path) -> dict[str, Any]:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or "frames" not in data:
            raise ValueError(f"Invalid replay file {path}: expected top-level 'frames' list")
        return data

    @classmethod
    def from_env(cls) -> "ReplayProvider":
        path_str = os.environ.get("REPLAY_FILE", "").strip()
        replay_path = Path(path_str) if path_str else DEFAULT_REPLAY_FILE
        compression = float(os.environ.get("REPLAY_TIME_COMPRESSION", "60.0"))
        start_iso = os.environ.get("REPLAY_START_UTC", "").strip()
        start_dt = (
            datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
            if start_iso
            else datetime.now(timezone.utc)
        )
        step_env = os.environ.get("REPLAY_STEP_INDEX", "").strip()
        step_idx = int(step_env) if step_env else None
        return cls(
            replay_path=replay_path,
            time_compression=compression,
            replay_start_utc=start_dt,
            step_index=step_idx,
        )

    def _select_frame(self, now_utc: datetime | None = None) -> dict[str, Any]:
        frames: list[dict[str, Any]] = self._data["frames"]
        if not frames:
            raise ValueError("Replay dataset has no frames")

        if self.step_index is not None:
            idx = max(0, min(self.step_index, len(frames) - 1))
            return frames[idx]

        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        elapsed_real_minutes = max(0.0, (now - self.replay_start_utc).total_seconds() / 60.0)
        simulated_minutes = elapsed_real_minutes * self.time_compression

        chosen = frames[0]
        for frame in frames:
            if float(frame.get("offset_minutes", 0)) <= simulated_minutes:
                chosen = frame
            else:
                break
        return chosen

    def frame_count(self) -> int:
        return len(self._data.get("frames", []))

    def get_train_status(
        self,
        train_no: str,
        start_date: date | None = None,
        start_day: int = 0,
        now_utc: datetime | None = None,
    ) -> TrainStatus:
        frame = self._select_frame(now_utc=now_utc)
        trains = frame.get("trains", {})
        key = str(train_no)
        if key not in trains:
            raise KeyError(f"Train {key!r} not found in replay frame offset={frame.get('offset_minutes')}")

        payload = trains[key]
        sim_now = None
        if frame.get("simulated_time_ist"):
            sim_now = datetime.fromisoformat(frame["simulated_time_ist"]).astimezone(IST)
        return parse_live_payload(key, payload, now=sim_now)
