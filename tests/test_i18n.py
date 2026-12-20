"""Unit tests for per-user language settings (en, hi, hinglish) and template consistency."""

from __future__ import annotations

from src.common.models import IST
from src.engine.risk import evaluate_connection_risk
from src.handlers.poller import format_alert_message
from src.handlers.webhook import handle_update
from src.providers.replay import ReplayProvider
from tests.test_phase3 import _FakeRepo


def _run_verdict_for_lang(lang: str):
    provider = ReplayProvider(step_index=2)
    st_a = provider.get_train_status("12301")
    st_b = provider.get_train_status("12417")
    verdict = evaluate_connection_risk(
        st_a, st_b, transfer_station="CNB", transfer_profile="backpack", seed=123, lang=lang
    )
    journey = {
        "journey_id": "tok_lang_test",
        "leg_a": {"train_no": "12301", "transfer_station": "CNB"},
        "leg_b": {"train_no": "12417", "dest": "NDLS"},
        "lang": lang,
    }
    msg = format_alert_message(journey, verdict, is_good_news=False, reason_tag="initial_status", lang=lang)
    return verdict, msg


def test_verdict_message_en() -> None:
    v_en, msg_en = _run_verdict_for_lang("en")
    assert "chance (12301 -> 12417 @ CNB)" in msg_en
    assert "2000-run estimate, not a guarantee" in msg_en
    assert f"{v_en.probability:.0f}%" in msg_en


def test_verdict_message_hi() -> None:
    v_en, _ = _run_verdict_for_lang("en")
    v_hi, msg_hi = _run_verdict_for_lang("hi")
    assert v_hi.probability == v_en.probability
    assert v_hi.expected_arrival == v_en.expected_arrival
    assert v_hi.expected_b_departure == v_en.expected_b_departure
    assert v_hi.decide_by == v_en.decide_by
    assert "संभावना (12301 -> 12417 @ CNB)" in msg_hi
    assert "2000-रन अनुमान है, गारंटी नहीं" in msg_hi


def test_verdict_message_hinglish() -> None:
    v_en, _ = _run_verdict_for_lang("en")
    v_hg, msg_hg = _run_verdict_for_lang("hinglish")
    assert v_hg.probability == v_en.probability
    assert v_hg.expected_arrival == v_en.expected_arrival
    assert v_hg.expected_b_departure == v_en.expected_b_departure
    assert v_hg.decide_by == v_en.decide_by
    assert "chance (12301 -> 12417 @ CNB)" in msg_hg
    assert "Yeh 2000-run estimate hai, guarantee nahi" in msg_hg


def test_lang_command_persists_per_user() -> None:
    repo = _FakeRepo()
    provider = ReplayProvider(step_index=3)

    # Default is English
    res_start = handle_update({"message": {"chat": {"id": 501}, "text": "/start"}}, repo, provider)
    assert res_start is not None
    assert "Welcome to Fog Mode" in res_start[1]

    # Switch to Hindi
    res_hi = handle_update({"message": {"chat": {"id": 501}, "text": "/lang hi"}}, repo, provider)
    assert res_hi is not None
    assert "हिंदी" in res_hi[1]
    assert repo.get_user_lang("501") == "hi"

    # Switch to Hinglish
    res_hg = handle_update({"message": {"chat": {"id": 501}, "text": "/lang hinglish"}}, repo, provider)
    assert res_hg is not None
    assert "Hinglish" in res_hg[1]
    assert repo.get_user_lang("501") == "hinglish"
