"""Unit tests for stretch features: ticket parser, fog claim pack, and Polly voice synthesis."""

from __future__ import annotations

import io
from typing import Any

from src.engine.claim_pack import build_claim_pack
from src.engine.ticket_parser import parse_ticket_text
from src.engine.voice import synthesize_verdict_audio
from src.handlers.webhook import handle_update
from src.providers.replay import ReplayProvider
from tests.test_phase3 import _FakeRepo


def test_parse_ticket_text_extracts_trains_date_route_pnr() -> None:
    sms = "PNR: 2345678901, Train: 12301 GAYA-CNB DOJ: 20-12-2026; connecting 12417 CNB-NDLS"
    parsed = parse_ticket_text(sms)
    assert parsed is not None
    assert parsed.trains == ["12301", "12417"]
    assert parsed.date == "2026-12-20"
    assert parsed.pnrs == ["2345678901"]


def test_webhook_ticket_paste_returns_prefilled_track() -> None:
    repo = _FakeRepo()
    provider = ReplayProvider(step_index=0)
    res = handle_update(
        {"message": {"chat": {"id": 888}, "text": "IRCTC PNR 1234567890 Train 12301 DOJ 20-12-2026 CNB-NDLS"}},
        repo,
        provider,
    )
    assert res is not None
    assert "/track 12301" in res[1]
    assert "2026-12-20" in res[1]


def test_build_claim_pack_summarizes_snapshots() -> None:
    journey = {
        "journey_id": "tok_claim_1",
        "leg_a": {"train_no": "12301", "transfer_station": "CNB"},
        "leg_b": {"train_no": "12417", "dest": "NDLS"},
        "ticket_mode": "separate",
    }
    snaps = [
        {
            "recorded_at_utc": "2026-12-19T18:00:00+00:00",
            "train_a_station": "DDU",
            "train_a_delay": 70,
            "train_b_delay": 10,
            "verdict": "RISKY",
        },
        {
            "recorded_at_utc": "2026-12-19T18:30:00+00:00",
            "train_a_station": "PRYJ",
            "train_a_delay": 145,
            "train_b_delay": 15,
            "verdict": "LIKELY_MISS",
        },
    ]
    pack = build_claim_pack(journey, snaps, lang="en")
    assert "FOG CLAIM PACK" in pack
    assert "Max Train A delay: +145m" in pack
    assert "Money Guard" in pack


def test_synthesize_verdict_audio_uses_polly_client() -> None:
    class _FakePolly:
        def synthesize_speech(self, **kwargs: Any) -> dict[str, Any]:
            assert kwargs["VoiceId"] == "Aditi"
            assert kwargs["OutputFormat"] == "mp3"
            return {"AudioStream": io.BytesIO(b"FAKE_MP3")}

    audio = synthesize_verdict_audio("Test verdict", lang="hi", polly_client=_FakePolly())
    assert audio == b"FAKE_MP3"
