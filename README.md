# Anmolix AI Meeting Clone (Steps 1–5 Complete)

Google Meet AI meeting stand-in built on **Recall.ai**, **AWS Bedrock (`in.anthropic.claude-haiku-4-5-20251001-v1:0` in `ap-south-1`)**, **Amazon Polly**, **DynamoDB + S3**, **Bedrock Knowledge Bases + Guardrails**, and **CloudWatch EMF**.

## Project Layout

- `src/anmolix_clone/config.py`: Environment settings (`Settings`).
- `src/anmolix_clone/models.py`: `MeetingSession`, `TranscriptUtterance`, `QaTurn`, `MeetingNotes`, `BotStatus`, `MeetingRole`.
- `src/anmolix_clone/recall_client.py`: Recall.ai v1 REST client (`create_bot`, `send_chat_message`, `send_audio_mp3`, `leave_call`) + `FakeRecallClient`.
- `src/anmolix_clone/bedrock_notes.py`: Bedrock `converse_stream` structured meeting note summarizer.
- `src/anmolix_clone/context.py`: `BedrockKnowledgeBaseRetriever` + `InMemoryContextRetriever`.
- `src/anmolix_clone/qa_engine.py`: `{Name} AI` wake detector, Bedrock Guardrails Q&A, anti-commitment filter, and voice → chat → DM fallback delivery.
- `src/anmolix_clone/voice.py`: Amazon Polly gender/language switcher (`PollyTtsProvider`) using dedicated Polly credentials in `.env`.
- `src/anmolix_clone/notifications.py`: Out-of-band Slack/DM fallback notifier (`SlackWebhookNotifier`).
- `src/anmolix_clone/storage.py` / `storage_aws.py`: `InMemoryMeetingStore` and `AwsDynamoS3MeetingStore`.
- `src/anmolix_clone/observability.py`: `CloudWatchEmfLogger` for ECS/Lambda CloudWatch metrics.
- `src/anmolix_clone/webhook_auth.py`: Svix / Recall.ai webhook signature & replay verification.
- `src/anmolix_clone/api.py`: FastAPI orchestrator.
- `scripts/smoke_e2e.py`: Local Host/Attendee simulator and live Google Meet bot dispatcher.
- `Dockerfile`: ECS Fargate container image.

## Local Quick Start & Tests

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest -v
```

## Live Google Meet E2E Smoke Checklist

1. Copy `.env.example` to `.env` and fill `RECALL_API_KEY`, `RECALL_WEBHOOK_SECRET`, `PUBLIC_WEBHOOK_BASE_URL` (e.g. ngrok), `POLLY_AWS_ACCESS_KEY_ID`, `POLLY_AWS_SECRET_ACCESS_KEY`, and AWS Bedrock credentials (`ap-south-1`).
2. Start the server:
   ```bash
   set -a && source .env && set +a
   uvicorn anmolix_clone.api:create_app --factory --host 0.0.0.0 --port 8000
   ```
3. **Case 1 (Admin/Host):** Dispatch to your own Google Meet call:
   ```bash
   python scripts/smoke_e2e.py --mode live --role host --name Diksha --url "https://meet.google.com/xxx-yyyy-zzz"
   ```
   Verify: joins as `Diksha AI`, posts AI stand-in disclosure, responds via Polly when addressed as `Diksha AI`, refuses commitments/unknowns, and saves notes on `call_ended`.
4. **Case 2 (Attendee/Guest):** Dispatch to someone else's Google Meet call:
   ```bash
   python scripts/smoke_e2e.py --mode live --role attendee --name Rohan --url "https://meet.google.com/aaa-bbbb-ccc"
   ```
   Verify: handles waiting room (`in_waiting_room` alert & timeout), handles disabled guest chat (DM fallback), handles `in_call_not_recording`, and handles denial or host removal (`removed_by_host`).

## Container Build (ECS Fargate)

```bash
docker build -t anmolix-meeting-clone .
docker run --rm -p 8000:8000 --env-file .env anmolix-meeting-clone
```
