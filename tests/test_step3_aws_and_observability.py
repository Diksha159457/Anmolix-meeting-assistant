"""Step 3 tests: DynamoDB + S3 persistence, CloudWatch EMF metrics, and TTS output port."""

from __future__ import annotations

import io
import json
import unittest
from typing import Any

from anmolix_clone.bedrock_notes import FakeNotesSummarizer
from anmolix_clone.config import Settings
from anmolix_clone.models import BotStatus, MeetingNotes, MeetingRole, MeetingSession, TranscriptUtterance
from anmolix_clone.notifications import FakeNotifier
from anmolix_clone.observability import CloudWatchEmfLogger
from anmolix_clone.recall_client import FakeRecallClient
from anmolix_clone.service import MeetingCloneService
from anmolix_clone.storage_aws import AwsDynamoS3MeetingStore
from anmolix_clone.voice import FakeTtsProvider, PollyTtsProvider


class FakeDynamoTable:
    """In-memory mock matching boto3 DynamoDB Table operations used by AwsDynamoS3MeetingStore."""

    def __init__(self) -> None:
        self.items: dict[str, dict[str, Any]] = {}

    def put_item(self, Item: dict[str, Any]) -> None:
        self.items[Item["meeting_id"]] = dict(Item)

    def get_item(self, Key: dict[str, Any]) -> dict[str, Any]:
        item = self.items.get(Key["meeting_id"])
        return {"Item": dict(item)} if item else {}

    def query(self, **kwargs: Any) -> dict[str, Any]:
        index_name = kwargs.get("IndexName")
        values = kwargs.get("ExpressionAttributeValues", {})
        if index_name == "bot_id-index":
            target = values[":b"]
            matches = [dict(i) for i in self.items.values() if i.get("bot_id") == target]
            return {"Items": matches[:1]}
        if index_name == "status-index":
            target = values[":st"]
            matches = [dict(i) for i in self.items.values() if i.get("status") == target]
            return {"Items": matches}
        return {"Items": []}


class FakeS3Client:
    """In-memory mock matching boto3 S3 put_object / get_object."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(self, Bucket: str, Key: str, Body: bytes, **_kwargs: Any) -> None:
        self.objects[(Bucket, Key)] = Body

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}


class FakePollyClient:
    """In-memory mock matching boto3 polly synthesize_speech."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def synthesize_speech(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"AudioStream": io.BytesIO(b"ID3-FAKE-POLLY-MP3")}


class TestStep3AwsAndObservability(unittest.TestCase):
    def test_dynamo_and_s3_store_round_trip(self) -> None:
        table = FakeDynamoTable()
        s3 = FakeS3Client()
        store = AwsDynamoS3MeetingStore(
            table_name="anmolix-meetings",
            bucket_name="anmolix-artifacts",
            region_name="ap-south-1",
            dynamodb_table=table,
            s3_client=s3,
        )

        session = MeetingSession(
            meeting_id="mtg-aws-1",
            meeting_url="https://meet.google.com/abc-defg-hij",
            bot_id="bot-aws-1",
            owner_name="Diksha",
            bot_display_name="Diksha AI",
            role=MeetingRole.ATTENDEE,
            status=BotStatus.IN_WAITING_ROOM,
            can_record=False,
        )
        session.add_utterance(
            TranscriptUtterance(speaker="Pavan", text="Use Polly or TTS keys", timestamp_ms=3000)
        )
        session.notes = MeetingNotes(
            meeting_id="mtg-aws-1",
            summary="Discussed TTS and STT wiring.",
            key_points=["Use Bedrock key for STT"],
            action_items=["Pavan: share TTS key"],
            open_questions=[],
            model_id="in.anthropic.claude-haiku-4-5-20251001-v1:0",
            input_tokens=50,
            output_tokens=20,
        )

        store.save(session)

        # Verify S3 artifacts (transcript JSONL, notes JSON, notes Markdown)
        self.assertIn(("anmolix-artifacts", "meetings/mtg-aws-1/transcript.jsonl"), s3.objects)
        self.assertIn(("anmolix-artifacts", "meetings/mtg-aws-1/notes.json"), s3.objects)
        md_bytes = s3.objects[("anmolix-artifacts", "meetings/mtg-aws-1/notes.md")]
        self.assertIn(b"## Action Items", md_bytes)
        self.assertIn(b"Pavan: share TTS key", md_bytes)

        # Verify lookup by meeting_id, bot_id, and waiting room GSI
        by_id = store.get_by_meeting_id("mtg-aws-1")
        by_bot = store.get_by_bot_id("bot-aws-1")
        waiting = store.list_waiting_room()

        self.assertIsNotNone(by_id)
        self.assertIsNotNone(by_bot)
        self.assertEqual(len(waiting), 1)
        assert by_id is not None
        self.assertEqual(by_id.bot_display_name, "Diksha AI")
        self.assertFalse(by_id.can_record)
        self.assertEqual(len(by_id.utterances), 1)
        self.assertEqual(by_id.utterances[0].speaker, "Pavan")
        assert by_id.notes is not None
        self.assertEqual(by_id.notes.input_tokens, 50)

    def test_cloudwatch_emf_metrics_emitted_for_lifecycle_and_notes(self) -> None:
        emitted: list[dict[str, Any]] = []
        emf = CloudWatchEmfLogger(sink=lambda line: emitted.append(json.loads(line)))
        recall = FakeRecallClient()
        table = FakeDynamoTable()
        s3 = FakeS3Client()
        store = AwsDynamoS3MeetingStore(
            table_name="anmolix-meetings",
            bucket_name="anmolix-artifacts",
            dynamodb_table=table,
            s3_client=s3,
        )
        service = MeetingCloneService(
            settings=Settings(owner_name="Diksha", aws_region="ap-south-1"),
            recall_client=recall,
            summarizer=FakeNotesSummarizer(),
            store=store,
            notifier=FakeNotifier(),
            metrics=emf,
        )

        session = service.start_attendee_meeting(
            meeting_url="https://meet.google.com/emf-room",
            attendee_name="Diksha",
            meeting_id="mtg-emf-1",
        )
        service.handle_recall_webhook(
            {
                "event": "bot.status_change",
                "data": {"bot": {"id": session.bot_id}, "status": {"code": "in_waiting_room"}},
            }
        )
        service.handle_recall_webhook(
            {
                "event": "transcript.data",
                "data": {"bot_id": session.bot_id, "speaker": "Pavan", "text": "Ready for Step 3."},
            }
        )
        service.finalize_notes("mtg-emf-1")

        self.assertEqual(len(emitted), 2)
        lobby_metric, notes_metric = emitted
        self.assertEqual(lobby_metric["_aws"]["CloudWatchMetrics"][0]["Namespace"], "Anmolix/MeetingClone")
        self.assertEqual(lobby_metric["EventType"], "waiting_in_lobby")
        self.assertEqual(lobby_metric["LifecycleEventCount"], 1)
        self.assertEqual(notes_metric["event"], "notes_generated")
        self.assertIn("NotesGenerationLatencyMs", notes_metric)

    def test_tts_provider_and_recall_output_audio_port(self) -> None:
        fake_polly = FakePollyClient()
        polly = PollyTtsProvider(
            region_name="ap-south-1",
            default_gender="female",
            default_language="hi",
            polly_client=fake_polly,
        )
        mp3 = polly.synthesize_mp3("Hi, this is Diksha AI. I will check with Diksha and follow up.")
        self.assertEqual(mp3, b"ID3-FAKE-POLLY-MP3")
        self.assertEqual(fake_polly.calls[0]["OutputFormat"], "mp3")
        self.assertEqual(fake_polly.calls[0]["VoiceId"], "Kajal")
        self.assertEqual(fake_polly.calls[0]["LanguageCode"], "hi-IN")

        fake_tts = FakeTtsProvider()
        recall = FakeRecallClient()
        audio_bytes = fake_tts.synthesize_mp3("Hello")
        recall.send_audio_mp3("bot-1", audio_bytes)
        self.assertEqual(recall.sent_audio, [("bot-1", b"FAKE-MP3-AUDIO")])


if __name__ == "__main__":
    unittest.main()
