"""Step 5 tests: Svix/Recall webhook signature verification & end-to-end API Q&A."""

from __future__ import annotations

import base64
import json
import time

from fastapi.testclient import TestClient

from anmolix_clone.api import create_app
from anmolix_clone.bedrock_notes import FakeNotesSummarizer
from anmolix_clone.config import Settings
from anmolix_clone.context import InMemoryContextRetriever
from anmolix_clone.qa_engine import FakeQaResponder
from anmolix_clone.recall_client import FakeRecallClient
from anmolix_clone.voice import FakeTtsProvider
from anmolix_clone.webhook_auth import sign_svix_payload


def _make_whsec(raw: str = "super-secret-signing-key") -> str:
    return "whsec_" + base64.b64encode(raw.encode("utf-8")).decode("ascii")


def test_webhook_signature_enforced_and_end_to_end_voice_qa() -> None:
    secret = _make_whsec()
    recall = FakeRecallClient()
    tts = FakeTtsProvider()
    app = create_app(
        settings=Settings(
            owner_name="Diksha",
            company_name="Anmolix",
            recall_webhook_secret=secret,
            qa_cooldown_seconds=0,
        ),
        recall_client=recall,
        summarizer=FakeNotesSummarizer(),
        retriever=InMemoryContextRetriever(
            documents=["Anmolix runs in ap-south-1 using Claude Haiku 4.5 and Polly."]
        ),
        qa_responder=FakeQaResponder(),
        tts_provider=tts,
    )
    client = TestClient(app)

    join = client.post(
        "/meetings/host",
        json={"meeting_id": "mtg-sec-1", "meeting_url": "https://meet.google.com/sec-1"},
    )
    assert join.status_code == 200
    bot_id = join.json()["bot_id"]

    body = json.dumps(
        {
            "event": "transcript.data",
            "data": {
                "bot_id": bot_id,
                "speaker": "Pavan",
                "text": "Diksha AI, where does Anmolix run?",
            },
        }
    ).encode("utf-8")

    # 1. Missing headers -> 401
    missing = client.post("/webhooks/recall", content=body)
    assert missing.status_code == 401

    # 2. Bad signature -> 401
    bad_sig = client.post(
        "/webhooks/recall",
        content=body,
        headers={
            "webhook-id": "msg_1",
            "webhook-timestamp": str(int(time.time())),
            "webhook-signature": "v1,deadbeef",
        },
    )
    assert bad_sig.status_code == 401

    # 3. Stale timestamp (>300s) -> 401
    old_ts = str(int(time.time()) - 600)
    stale = client.post(
        "/webhooks/recall",
        content=body,
        headers={
            "webhook-id": "msg_2",
            "webhook-timestamp": old_ts,
            "webhook-signature": sign_svix_payload(secret, "msg_2", old_ts, body),
        },
    )
    assert stale.status_code == 401

    # 4. Valid signed webhook -> 200 & triggers voice Q&A via Polly -> Recall output_audio
    now_ts = str(int(time.time()))
    valid = client.post(
        "/webhooks/recall",
        content=body,
        headers={
            "webhook-id": "msg_3",
            "webhook-timestamp": now_ts,
            "webhook-signature": sign_svix_payload(secret, "msg_3", now_ts, body),
        },
    )
    assert valid.status_code == 200
    assert valid.json()["accepted"] is True
    assert len(recall.sent_audio) == 1

    session_resp = client.get("/meetings/mtg-sec-1")
    assert session_resp.status_code == 200
    assert session_resp.json()["qa_turns_count"] == 1
