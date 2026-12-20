"""MockProvider: deterministic in-memory DataProvider for tests and local dev."""

from __future__ import annotations

from datetime import date

from src.common.models import TrainStatus
from src.providers.base import DataProvider


class MockProvider(DataProvider):
    """Returns pre-configured TrainStatus objects keyed by train_no."""

    def __init__(self, statuses: dict[str, TrainStatus] | None = None) -> None:
        self._statuses: dict[str, TrainStatus] = dict(statuses or {})

    def set_status(self, train_no: str, status: TrainStatus) -> None:
        self._statuses[str(train_no)] = status

    def get_train_status(
        self,
        train_no: str,
        start_date: date | None = None,
        start_day: int = 0,
    ) -> TrainStatus:
        key = str(train_no)
        if key not in self._statuses:
            raise KeyError(f"MockProvider has no status for train {key!r}")
        return self._statuses[key]
