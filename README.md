# Fog Mode

**Notification-first winter rail connection assistant (Telegram + AWS Serverless)**

Fog Mode answers three questions for an Indian rail traveller with a two-train connection during North-Indian winter fog:
1. **Will I make my connection?** (2,000-sample Monte Carlo risk engine with fog-hour and fog-corridor variance)
2. **If not, what do I do now?** (Plan B next connecting trains ordered by live/replayed delay)
3. **Will I get my money back?** (Config-driven IRCTC TDR / >3h late refund guidance)

---

## Architecture

```mermaid
flowchart LR
    U[Traveller on Telegram] -->|"/track, /status, /pickup, /stop"| APIGW[API Gateway HTTP API]
    P[Pickup Contact] -->|"/start invite_token"| APIGW
    APIGW -->|"POST /telegram/webhook (secret validated)"| WH[TelegramWebhookFunction]
    APIGW -->|"GET /, /verdict.html, /api/verdict?token="| VAPI[VerdictApiFunction]

    EB[EventBridge Scheduler<br/>rate 5 minutes] --> POLL[PollerFunction]

    WH <--> DDB[(DynamoDB<br/>JourneysTable)]
    VAPI --> DDB
    POLL <--> DDB
    POLL -->|"Append history"| SNAP[(DynamoDB<br/>SnapshotsTable)]

    POLL --> DP{DataProvider<br/>DATA_PROVIDER}
    WH --> DP
    VAPI --> DP
    DP -->|live| LIVE[LiveProvider<br/>RapidAPI LiveTrainApi]
    DP -->|replay| REP[ReplayProvider<br/>data/replay_fog_night.json]
    DP -->|mock| MOCK[MockProvider]

    POLL -->|"Verdict / >=15pt / <=20m decide_by / >=20m pickup ETA"| TG[Telegram Bot API]
```

---

## Quick Start (Local Tests & Replay)

```powershell
cd C:\Users\jyoti\.gemini\antigravity\scratch\fog-mode
python -m pip install pytest -r requirements.txt
python -m pytest -v
python scripts/start_replay.py
```

---

## Deploy with AWS SAM (Python 3.12)

1. Build and deploy interactively:
   ```powershell
   sam build
   sam deploy --guided
   ```
   Or deploy non-interactively once AWS CLI is authenticated (`aws login` or `aws configure`):
   ```powershell
   sam deploy --stack-name fog-mode --resolve-s3 --capabilities CAPABILITY_IAM --region ap-south-1 `
     --parameter-overrides DataProviderMode=replay TelegramBotToken=<BOT_TOKEN> TelegramWebhookSecret=<SECRET> TelegramBotUsername=<BOT_USERNAME> VerdictBaseUrl=<HTTP_API_URL>
   ```

2. Register the Telegram webhook (using `TelegramWebhookUrl` from stack outputs):
   ```powershell
   Invoke-RestMethod -Method Post -Uri "https://api.telegram.org/bot<BOT_TOKEN>/setWebhook" `
     -ContentType "application/json" `
     -Body '{"url":"<TelegramWebhookUrl>","secret_token":"<SECRET>"}'
   ```

---

## Environment Variables

| Variable | Purpose | Default |
|---|---|---|
| `DATA_PROVIDER` | `live`, `replay`, or `mock` | `replay` |
| `TRAIN_API_BASE_URL` | Base URL of live train API wrapper | `""` |
| `TRAIN_API_STATUS_PATH` | Live status endpoint path | `/api/LiveTrainApi/` |
| `TRAIN_API_KEY` | API key (stored in `.env` locally, parameter/env in AWS; never commit) | `unset` |
| `TRAIN_API_HOST` | RapidAPI host header | `""` |
| `TELEGRAM_BOT_TOKEN` | Telegram bot token from `@BotFather` | `unset` |
| `TELEGRAM_WEBHOOK_SECRET` | Secret token checked via `X-Telegram-Bot-Api-Secret-Token` | `unset` |
| `TELEGRAM_BOT_USERNAME` | Bot username (for `/pickup` deep links) | `unset` |
| `VERDICT_BASE_URL` | Deployed `HttpApiUrl` for verdict card links | `""` |
| `REPLAY_TIME_COMPRESSION` | Replay speed multiplier (`60.0` = 1s real = 1m sim) | `60.0` |

---

## Running Replay Mode

- **Local 6-frame walkthrough:** `python scripts/start_replay.py`
- **Seed DynamoDB for AWS PollerFunction:**
  ```powershell
  python scripts/start_replay.py --aws --table <JourneysTableName> --chat-id <YOUR_TELEGRAM_CHAT_ID>
  ```
- **Record real snapshots (Phase 0 tool):** `python scripts/record_snapshots.py --interval 3600` (respecting free-tier rate limits).

---

## Honest Limitations

1. **Heuristic risk model:** Segment delay distributions in [fog_corridors.yaml](config/fog_corridors.yaml) are hand-tuned heuristics, not yet calibrated against a full winter season of historical delay logs (which is why `SnapshotsTable` archives every poll for future calibration).
2. **Unofficial live data & rate limits:** The probed RapidAPI `LiveTrainApi` free tier allows **30 requests/month** (`x-ratelimit-requests-limit: 30`), making continuous 5-minute live polling impossible without a paid tier or official NTES feed. `ReplayProvider` is used for deterministic demos.
3. **Plan B seat availability:** Candidate connecting trains in [plan_b_corridors.yaml](config/plan_b_corridors.yaml) use scheduled corridor timetables + live/replayed delays; real-time berth availability still requires checking IRCTC.
4. **Refund rules:** [refund_rules.yaml](config/refund_rules.yaml) summarizes common IRCTC TDR / >3-hour late rules as a starting guide only—always verify exact eligibility and deadlines on IRCTC before cancelling.
