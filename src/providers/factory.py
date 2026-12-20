"""Provider factory selected by DATA_PROVIDER env var."""

from __future__ import annotations

import os

from src.providers.base import DataProvider
from src.providers.live import LiveProvider
from src.providers.mock import MockProvider
from src.providers.replay import ReplayProvider


def get_provider(mode: str | None = None) -> DataProvider:
    selected = (mode or os.environ.get("DATA_PROVIDER", "replay")).strip().lower()
    if selected == "live":
        return LiveProvider.from_env()
    if selected == "replay":
        return ReplayProvider.from_env()
    if selected == "mock":
        return MockProvider()
    raise ValueError(f"Unknown DATA_PROVIDER: {selected!r} (expected live, replay, or mock)")
