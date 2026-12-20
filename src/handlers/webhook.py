"""Telegram Webhook Lambda: validates secret token and handles /start, /track, /status, /pickup, /lang, /stop."""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
from datetime import datetime, timezone
from typing import Any

from src.common.db import JourneyRepository
from src.common.i18n import SUPPORTED_LANGUAGES, get_lang_bundle, normalize_lang
from src.common.models import IST
from src.common.telegram import send_telegram_message
from src.engine.claim_pack import build_claim_pack
from src.engine.money_guard import get_refund_guidance
from src.engine.plan_b import find_plan_b_options, format_plan_b_text
from src.engine.risk import evaluate_connection_risk
from src.engine.ticket_parser import parse_ticket_text
from src.engine.voice import send_telegram_audio, synthesize_verdict_audio
from src.providers.base import DataProvider
from src.providers.factory import get_provider

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

_TICKET_MODE_MAP = {
    "1": "linked_pnr",
    "linked": "linked_pnr",
    "linked_pnr": "linked_pnr",
    "2": "separate",
    "separate": "separate",
    "3": "unknown",
    "unknown": "unknown",
}

_PROFILE_MAP = {
    "1": "backpack",
    "backpack": "backpack",
    "2": "family_luggage",
    "family": "family_luggage",
    "family_luggage": "family_luggage",
    "3": "wheelchair_elderly",
    "wheelchair": "wheelchair_elderly",
    "wheelchair_elderly": "wheelchair_elderly",
}


def verify_webhook_secret(headers: dict[str, Any], expected_secret: str | None = None) -> bool:
    """Validate Telegram's X-Telegram-Bot-Api-Secret-Token header."""
    secret = (expected_secret if expected_secret is not None else os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")).strip()
    if not secret or secret == "unset":
        return True
    lowered = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    provided = lowered.get("x-telegram-bot-api-secret-token", "").strip()
    return hmac.compare_digest(provided, secret)


def _format_status_reply(
    journey: dict[str, Any],
    provider: DataProvider,
    repo: JourneyRepository,
    lang: str,
) -> str:
    bundle = get_lang_bundle(lang)
    leg_a = journey["leg_a"]
    leg_b = journey["leg_b"]
    transfer = leg_a["transfer_station"]
    dest = leg_b["dest"]
    profile = journey.get("transfer_profile", "backpack")
    ticket_mode = journey.get("ticket_mode", "unknown")

    status_a = provider.get_train_status(leg_a["train_no"])
    status_b = provider.get_train_status(leg_b["train_no"])
    verdict = evaluate_connection_risk(
        train_a=status_a,
        train_b=status_b,
        transfer_station=transfer,
        transfer_profile=profile,
        lang=lang,
    )
    repo.update_journey_state(journey["journey_id"], verdict=verdict)

    badge = bundle.get("verdict_badges", {}).get(verdict.verdict, verdict.verdict)
    lines = [
        bundle["alert_header"].format(
            prefix="",
            badge=badge,
            prob=f"{verdict.probability:.0f}",
            train_a=leg_a["train_no"],
            train_b=leg_b["train_no"],
            transfer=transfer,
        ),
        bundle["alert_times"].format(
            p10=verdict.arrival_p10.astimezone(IST).strftime("%H:%M"),
            p90=verdict.arrival_p90.astimezone(IST).strftime("%H:%M"),
            b_dep=verdict.expected_b_departure.astimezone(IST).strftime("%H:%M"),
        ),
        bundle["alert_decide_by"].format(
            decide_by=verdict.decide_by.astimezone(IST).strftime("%H:%M")
        ),
        verdict.reason,
    ]

    if verdict.verdict in ("RISKY", "LIKELY_MISS"):
        opts = find_plan_b_options(
            transfer_station=transfer,
            dest=dest,
            expected_arrival=verdict.expected_arrival,
            required_transfer_minutes=verdict.required_transfer_minutes,
            provider=provider,
            exclude_train_no=leg_b["train_no"],
            lang=lang,
        )
        lines.append("")
        lines.append(format_plan_b_text(opts, transfer, dest, lang=lang))

    guidance = get_refund_guidance(
        ticket_mode, expected_leg_a_arrival=verdict.expected_arrival, lang=lang
    )
    lines.append("")
    lines.append(guidance.format_short(lang=lang))

    verdict_base = os.environ.get("VERDICT_BASE_URL", "").strip().rstrip("/")
    if verdict_base:
        url = f"{verdict_base}/verdict.html?token={journey['journey_id']}"
        lines.append(bundle["alert_card"].format(url=url))
    return "\n".join(lines)


def _finalize_journey(
    chat_id: str,
    draft: dict[str, Any],
    repo: JourneyRepository,
    provider: DataProvider,
    lang: str,
) -> str:
    bundle = get_lang_bundle(lang)
    bot = bundle["bot"]
    journey = repo.create_journey(
        user_chat_id=chat_id,
        leg_a={
            "train_no": draft["train_a"],
            "date": draft["date"],
            "board": draft.get("board", ""),
            "transfer_station": draft["transfer_station"],
        },
        leg_b={
            "train_no": draft["train_b"],
            "date": draft["date"],
            "transfer_station": draft["transfer_station"],
            "dest": draft["dest"],
        },
        ticket_mode=draft["ticket_mode"],
        transfer_profile=draft["transfer_profile"],
        lang=lang,
    )
    repo.clear_conv_state(chat_id)
    try:
        status_text = _format_status_reply(journey, provider, repo, lang=lang)
        return bot["track_started"].format(status=status_text)
    except Exception as exc:
        return bot["track_saved_poll_later"].format(
            train_a=draft["train_a"],
            train_b=draft["train_b"],
            transfer=draft["transfer_station"],
            err=exc,
        )


def handle_update(
    update: dict[str, Any],
    repo: JourneyRepository,
    provider: DataProvider,
) -> tuple[str, str] | None:
    """Process a Telegram Update and return (chat_id, reply_text), or None if ignored."""
    msg = update.get("message") or update.get("edited_message")
    if not isinstance(msg, dict):
        return None
    chat = msg.get("chat") or {}
    chat_id = str(chat.get("id") or "").strip()
    text = str(msg.get("text") or "").strip()
    if not chat_id or not text:
        return None

    lang = normalize_lang(repo.get_user_lang(chat_id))
    bundle = get_lang_bundle(lang)
    bot = bundle["bot"]

    # /lang en|hi|hinglish
    if text.startswith("/lang"):
        parts = text.split(maxsplit=1)
        if len(parts) < 2 or parts[1].strip().lower() not in SUPPORTED_LANGUAGES:
            return chat_id, bot["lang_usage"].format(lang=lang)
        new_lang = parts[1].strip().lower()
        repo.set_user_lang(chat_id, new_lang)
        new_bot = get_lang_bundle(new_lang)["bot"]
        return chat_id, new_bot["lang_updated"]

    # /start or /start <invite_token>
    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        if len(parts) == 2 and parts[1].strip():
            token = parts[1].strip()
            journey = repo.find_journey_by_invite_token(token)
            if not journey:
                return chat_id, bot["invite_invalid"]
            contacts = list(journey.get("pickup_contacts", []))
            contact_name = "Pickup contact"
            for c in contacts:
                if c.get("invite_token") == token:
                    c["chat_id"] = chat_id
                    c["opted_in"] = True
                    c["lang"] = lang
                    contact_name = c.get("name", contact_name)
            repo.journeys_table.update_item(
                Key={"journey_id": journey["journey_id"]},
                UpdateExpression="SET pickup_contacts = :pc, updated_at_utc = :u",
                ExpressionAttributeValues={
                    ":pc": contacts,
                    ":u": datetime.now(timezone.utc).isoformat(),
                },
            )
            leg_a = journey["leg_a"]
            return (
                chat_id,
                bot["pickup_opted_in"].format(name=contact_name, train_no=leg_a["train_no"]),
            )

        return chat_id, bot["welcome"]

    if text.startswith("/stop"):
        repo.clear_conv_state(chat_id)
        active = repo.get_active_for_chat(chat_id)
        if not active:
            return chat_id, bot["no_active_stop"]
        repo.deactivate_journey(active["journey_id"])
        return chat_id, bot["stopped"]

    if text.startswith("/status"):
        active = repo.get_active_for_chat(chat_id)
        if not active:
            return chat_id, bot["no_active_status"]
        try:
            return chat_id, _format_status_reply(active, provider, repo, lang=lang)
        except Exception as exc:
            return chat_id, bot["status_error"].format(err=exc)

    if text.startswith("/claimpack"):
        active = repo.get_active_for_chat(chat_id)
        if not active:
            return chat_id, bot["no_active_status"]
        snaps = repo.list_snapshots(active["journey_id"])
        return chat_id, build_claim_pack(active, snaps, lang=lang)

    if text.startswith("/voice"):
        active = repo.get_active_for_chat(chat_id)
        if not active:
            return chat_id, bot["no_active_status"]
        try:
            status_text = _format_status_reply(active, provider, repo, lang=lang)
            first_lines = "\n".join(status_text.splitlines()[:4])
            audio = synthesize_verdict_audio(first_lines, lang=lang)
            send_telegram_audio(chat_id, audio, caption="Fog Mode Voice Verdict")
            return None
        except Exception as exc:
            return chat_id, f"Voice synthesis unavailable: {exc}"

    if text.startswith("/pickup"):
        active = repo.get_active_for_chat(chat_id)
        if not active:
            return chat_id, bot["pickup_need_track"]
        name = text[len("/pickup") :].strip() or "Family"
        invite_token = secrets.token_urlsafe(12)
        contacts = list(active.get("pickup_contacts", []))
        contacts.append(
            {
                "name": name,
                "invite_token": invite_token,
                "chat_id": None,
                "opted_in": False,
                "lang": "en",
                "last_notified_eta_utc": None,
            }
        )
        repo.journeys_table.update_item(
            Key={"journey_id": active["journey_id"]},
            UpdateExpression="SET pickup_contacts = :pc, updated_at_utc = :u",
            ExpressionAttributeValues={
                ":pc": contacts,
                ":u": datetime.now(timezone.utc).isoformat(),
            },
        )
        bot_user = os.environ.get("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")
        if bot_user and bot_user != "unset":
            link = f"https://t.me/{bot_user}?start={invite_token}"
            return chat_id, bot["pickup_link"].format(name=name, link=link)
        return chat_id, bot["pickup_code"].format(name=name, token=invite_token)

    if text.startswith("/track"):
        args = text.split()[1:]
        if len(args) >= 7:
            draft = {
                "train_a": args[0],
                "train_b": args[1],
                "date": args[2],
                "transfer_station": args[3].upper(),
                "dest": args[4].upper(),
                "ticket_mode": _TICKET_MODE_MAP.get(args[5].lower(), "unknown"),
                "transfer_profile": _PROFILE_MAP.get(args[6].lower(), "backpack"),
            }
            return chat_id, _finalize_journey(chat_id, draft, repo, provider, lang=lang)

        repo.save_conv_state(chat_id, step="train_a", draft={})
        return chat_id, bot["step_1"]

    # Guided /track conversation state machine
    conv = repo.get_conv_state(chat_id)
    if conv and conv.get("step"):
        step = conv["step"]
        draft = dict(conv.get("draft") or {})

        if step == "train_a":
            draft["train_a"] = text.upper()
            repo.save_conv_state(chat_id, "train_b", draft)
            return chat_id, bot["step_2"]

        if step == "train_b":
            draft["train_b"] = text.upper()
            repo.save_conv_state(chat_id, "date", draft)
            return chat_id, bot["step_3"]

        if step == "date":
            draft["date"] = text
            repo.save_conv_state(chat_id, "transfer_station", draft)
            return chat_id, bot["step_4"]

        if step == "transfer_station":
            draft["transfer_station"] = text.upper()
            repo.save_conv_state(chat_id, "dest", draft)
            return chat_id, bot["step_5"]

        if step == "dest":
            draft["dest"] = text.upper()
            repo.save_conv_state(chat_id, "ticket_mode", draft)
            return chat_id, bot["step_6"]

        if step == "ticket_mode":
            draft["ticket_mode"] = _TICKET_MODE_MAP.get(text.lower(), "unknown")
            repo.save_conv_state(chat_id, "transfer_profile", draft)
            return chat_id, bot["step_7"]

        if step == "transfer_profile":
            draft["transfer_profile"] = _PROFILE_MAP.get(text.lower(), "backpack")
            return chat_id, _finalize_journey(chat_id, draft, repo, provider, lang=lang)

    parsed = parse_ticket_text(text)
    if parsed is not None:
        t_a = parsed.trains[0]
        t_b = parsed.trains[1] if len(parsed.trains) > 1 else "<TRAIN_B>"
        dt_str = parsed.date or "2026-12-20"
        dest_str = parsed.dest or "NDLS"
        return (
            chat_id,
            f"Detected ticket details (Train {', '.join(parsed.trains)}). "
            f"Send this to start tracking:\n/track {t_a} {t_b} {dt_str} <TRANSFER_STN> {dest_str} separate backpack",
        )

    return chat_id, bot["unknown_cmd"]


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    headers = event.get("headers") or {}
    if not verify_webhook_secret(headers):
        return {"statusCode": 403, "body": json.dumps({"error": "invalid_secret_token"})}

    try:
        body = event.get("body") or "{}"
        update = json.loads(body) if isinstance(body, str) else body
    except json.JSONDecodeError:
        return {"statusCode": 400, "body": json.dumps({"error": "invalid_json"})}

    repo = JourneyRepository()
    provider = get_provider()
    result = handle_update(update, repo, provider)
    if result is not None:
        chat_id, reply_text = result
        send_telegram_message(chat_id, reply_text)

    return {"statusCode": 200, "body": json.dumps({"ok": True})}
