"""Template-based i18n loader for Fog Mode (en, hi, hinglish)."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from src.common.config import load_yaml_config

SUPPORTED_LANGUAGES = ("en", "hi", "hinglish")
DEFAULT_LANGUAGE = "en"


def normalize_lang(lang: str | None) -> str:
    val = (lang or DEFAULT_LANGUAGE).strip().lower()
    return val if val in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


@lru_cache(maxsize=1)
def _load_messages() -> dict[str, Any]:
    return load_yaml_config("messages.yaml")


def get_lang_bundle(lang: str | None = None, messages_config: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = messages_config if messages_config is not None else _load_messages()
    code = normalize_lang(lang)
    return cfg.get(code) or cfg.get(DEFAULT_LANGUAGE, {})
