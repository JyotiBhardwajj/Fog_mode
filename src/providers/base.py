"""DataProvider interface for train status and schedule lookups."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

from src.common.models import TrainStatus


class DataProvider(ABC):
    """Abstract interface implemented by LiveProvider, ReplayProvider, and MockProvider."""

    @abstractmethod
    def get_train_status(
        self,
        train_no: str,
        start_date: date | None = None,
        start_day: int = 0,
    ) -> TrainStatus:
        """Return normalized live/replayed status for a train."""
        raise NotImplementedError
