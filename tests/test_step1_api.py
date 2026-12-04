"""FastAPI endpoint tests for Step 1 (requires fastapi, httpx, pytest)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from anmolix_clone.api import create_app
from anmolix_clone.bedrock_notes import FakeNotesSummarizer
from anmolix_clone.config import Settings
from anmolix_clone.recall_client import FakeRecallClient


def test_host_meeting_http_lifecycle() -> None:
    recall = FakeRecallClient()
    app = create_app(
        settings=Settings(owner_name="Diksha", company_name="Anmolix"),
        recall_client=recall,
        summarizer=FakeNotesSummarizer(),
    )
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    join = client.post(
        "/meetings/host",
        json={
            "meeting_id": "mtg-api-1",
            "meeting_url": "https://zoom.us/j/123456789",
        },
    )
    assert join.status_code == 200
    bot_id = join.json()["bot_id"]

    # Simulate bot joining call -> disclosure message posted
    status_resp = client.post(
        "/webhooks/recall",
        json={
            "event": "bot.status_change",
            "data": {"bot": {"id": bot_id}, "status": {"code": "in_call_recording"}},
        },
    )
    assert status_resp.status_code == 200
    assert status_resp.json()["accepted"] is True
    assert len(recall.sent_messages) == 1

    # Simulate utterance
    tx_resp = client.post(
        "/webhooks/recall",
        json={
            "event": "transcript.data",
            "data": {
                "bot_id": bot_id,
                "speaker": "Asha",
                "text": "Review Anmolix Q2 roadmap tomorrow.",
                "timestamp_ms": 15000,
                "is_final": True,
            },
        },
    )
    assert tx_resp.status_code == 200

    notes_resp = client.post("/meetings/mtg-api-1/notes")
    assert notes_resp.status_code == 200
    assert "Asha" in notes_resp.json()["summary"]

    session_resp = client.get("/meetings/mtg-api-1")
    assert session_resp.status_code == 200
    assert session_resp.json()["disclosure_sent"] is True
    assert session_resp.json()["utterance_count"] == 1
    assert session_resp.json()["bot_display_name"] == "Diksha AI"

    attendee_join = client.post(
        "/meetings/attendee",
        json={
            "meeting_id": "mtg-api-attendee",
            "meeting_url": "https://meet.google.com/xyz-1234-abc",
            "owner_name": "Rohan",
        },
    )
    assert attendee_join.status_code == 200
    assert attendee_join.json()["role"] == "attendee"
    assert attendee_join.json()["bot_display_name"] == "Rohan AI"
