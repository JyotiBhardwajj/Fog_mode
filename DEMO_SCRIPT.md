# Fog Mode — 3-Minute Hackathon Demo Script

## 0:00 – 0:45 | The 3 AM Scenario
- **Hook:** "It's 2:30 AM in January near Kanpur. Your Train A (`12301`) is creeping through dense fog—already 115 minutes late. Your connecting Train B (`12417`) leaves Kanpur at 06:15. You have 2% signal on a moving train."
- **Problem:** "Train tracking apps show you a raw delay number. They don't tell you whether you'll actually make your connection, what your next train is if you miss it, or whether you'll lose ₹2,000 on a separate ticket."

## 0:45 – 1:15 | Who It's For
- "Fog Mode is built for Indian rail travellers making winter connections—students, families with luggage, and elderly/wheelchair passengers who need different transfer buffers (8m / 15m / 25m)."
- "It is **not** a dashboard. It's a notification-first Telegram bot: low-bandwidth, Hinglish-friendly, and silent unless something actually changes."

## 1:15 – 2:25 | Live Demo (Replay + AWS)
1. **Local deterministic replay (`python scripts/start_replay.py`):**
   - Frame 1 (`22:35`): `SAFE (95%+)` — silent after initial check.
   - Frame 3 (`23:35`): `RISKY` — alert fires because verdict category changed.
   - Frame 4 (`00:05`): `LIKELY_MISS` — bot immediately attaches **Plan B** (`12559 Shiv Ganga`, `12417`) and **Money Guard** (separate ticket = no connection refund, check >3h boarding rule; linked PNR = 3h TDR deadline).
   - Frame 5 (`00:35`): Train B also hits fog (`+95m`) -> **Good-news alert** (`RISKY` again!).
2. **Telegram & Verdict Card:**
   - Show `/track` guided flow in Telegram and `/pickup Papa` opt-in deep link (family only gets `"Train 12301 is running 3h10m late. Leave home at 06:10."` when ETA shifts by >=20 min).
   - Open the mobile-first Verdict Card (`https://r7nk7tx1lj.execute-api.ap-south-1.amazonaws.com/verdict.html?token=<journey_id>`) using an unguessable token, not a chat ID.

## 2:25 – 3:00 | Where AWS Fits & Honest Limitations
- **AWS Serverless (`ap-south-1`):**
  - **EventBridge Scheduler** triggers **Poller Lambda** every 5 min.
  - **DynamoDB** stores active journeys + every delay snapshot in `SnapshotsTable` for future model calibration.
  - **API Gateway HTTP API + Lambda** handles the Telegram webhook (with `X-Telegram-Bot-Api-Secret-Token` validation) and serves the Verdict Card.
- **Honest Limitations:** Heuristic Monte Carlo distributions (ready to calibrate from `SnapshotsTable`), 30 req/month cap on the free RapidAPI train wrapper, and IRCTC TDR rules must be verified on IRCTC.
