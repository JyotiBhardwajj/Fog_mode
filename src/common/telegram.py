"""Minimal Telegram Bot API sender using Python stdlib."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any


def send_telegram_message(
    chat_id: str | int,
    text: str,
    bot_token: str | None = None,
    timeout: int = 10,
) -> dict[str, Any]:
    """Send a plain-text message to a Telegram chat."""
    token = (bot_token or os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
    if not token:
        return {"ok": False, "skipped": True, "reason": "missing_bot_token"}

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({"chat_id": str(chat_id), "text": text}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        return {"ok": False, "status": exc.code, "error": body}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
