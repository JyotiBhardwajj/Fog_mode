"""Configuration loader for YAML rules and environment settings."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_DIR = REPO_ROOT / "config"


def load_yaml_config(filename: str, config_dir: Path | None = None) -> dict[str, Any]:
    """Load a YAML config file from config/ (or custom directory)."""
    base = config_dir or CONFIG_DIR
    path = base / filename
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}
