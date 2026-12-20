"""Amazon Polly voice synthesis and Telegram sendAudio helper."""

from __future__ import annotations

import json
import os
import urllib.request
import uuid
from typing import Any

try:
    import boto3
except ImportError:
    boto3 = None  # type: ignore[assignment]


def synthesize_verdict_audio(
    text: str,
    lang: str = "hi",
    polly_client: Any = None,
) -> bytes:
    """Synthesize short verdict text into MP3 bytes using Amazon Polly (Aditi for hi/en-IN)."""
    client = polly_client
    if client is None:
        if boto3 is None:
            raise RuntimeError("boto3 is required for Amazon Polly")
        client = boto3.client("polly")

    voice_id = "Aditi" if lang in ("hi", "hinglish", "en") else "Aditi"
    lang_code = "hi-IN" if lang == "hi" else "en-IN"
    resp = client.synthesize_speech(
        Text=text[:1500],
        OutputFormat="mp3",
        VoiceId=voice_id,
        LanguageCode=lang_code,
    )
    return resp["AudioStream"].read()


def send_telegram_audio(
    chat_id: str | int,
    audio_bytes: bytes,
    filename: str = "fog_mode_verdict.mp3",
    caption: str = "",
    bot_token: str | None = None,
    timeout: int = 15,
) -> dict[str, Any]:
    """Send MP3 bytes to Telegram via sendAudio multipart/form-data."""
    token = (bot_token or os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
    if not token:
        return {"ok": False, "skipped": True, "reason": "missing_bot_token"}

    boundary = f"----FogMode{uuid.uuid4().hex}"
    parts: list[bytes] = []

    def add_field(name: str, value: str) -> None:
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )

    add_field("chat_id", str(chat_id))
    if caption:
        add_field("caption", caption[:200])

    parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="audio"; filename="{filename}"\r\n'
        f"Content-Type: audio/mpeg\r\n\r\n".encode("utf-8")
        + audio_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    url = f"https://api.telegram.org/bot{token}/sendAudio"
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))
