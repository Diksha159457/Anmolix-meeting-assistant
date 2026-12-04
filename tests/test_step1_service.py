"""Step 1 unit & vertical-slice tests (zero external deps; works with unittest & pytest)."""

from __future__ import annotations

import json
import unittest
from typing import Any

from anmolix_clone.bedrock_notes import BedrockConverseSummarizer, FakeNotesSummarizer
from anmolix_clone.config import Settings
from anmolix_clone.models import BotStatus, MeetingRole, TranscriptUtterance
from anmolix_clone.recall_client import FakeRecallClient
from anmolix_clone.service import MeetingCloneService
from anmolix_clone.storage import InMemoryMeetingStore


class FakeBedrockRuntimeClient:
    """Mimics boto3 bedrock-runtime `converse_stream` for contract verification."""

    def __init__(self, stream_events: list[dict[str, Any]]) -> None:
        self._stream_events = stream_events
        self.calls: list[dict[str, Any]] = []

    def converse_stream(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"stream": iter(self._stream_events)}


class TestStep1HostNotesFlow(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(
            owner_name="Diksha",
            company_name="Anmolix",
            aws_region="ap-south-1",
            bedrock_model_id="meta.llama3-70b-instruct-v1:0",
            public_webhook_base_url="https://example.ngrok.io",
        )
        self.recall = FakeRecallClient()
        self.store = InMemoryMeetingStore()
        self.service = MeetingCloneService(
            settings=self.settings,
            recall_client=self.recall,
            summarizer=FakeNotesSummarizer(),
            store=self.store,
        )

    def test_host_join_discloses_ai_identity_and_buffers_transcript_to_notes(self) -> None:
        session = self.service.start_host_meeting(
            meeting_url="https://meet.google.com/abc-defg-hij",
            meeting_id="mtg-host-1",
        )

        self.assertEqual(session.role, MeetingRole.HOST)
        self.assertEqual(session.status, BotStatus.JOINING_CALL)
        self.assertEqual(len(self.recall.created_bots), 1)
        created = self.recall.created_bots[0]
        self.assertEqual(created["bot_name"], "Diksha AI")
        self.assertEqual(session.wake_trigger, "Diksha AI")
        self.assertEqual(
            created["webhook_url"], "https://example.ngrok.io/webhooks/recall"
        )

        # Bot enters call -> sends disclosure message once
        self.service.handle_recall_webhook(
            {
                "event": "bot.status_change",
                "data": {
                    "bot": {"id": session.bot_id},
                    "status": {"code": "in_call_recording"},
                },
            }
        )
        # Duplicate active status event must not resend disclosure
        self.service.handle_recall_webhook(
            {
                "event": "bot.status_change",
                "data": {
                    "bot": {"id": session.bot_id},
                    "status": {"code": "in_call_recording"},
                },
            }
        )
        self.assertEqual(len(self.recall.sent_messages), 1)
        sent_bot_id, msg = self.recall.sent_messages[0]
        self.assertEqual(sent_bot_id, session.bot_id)
        self.assertIn("AI meeting stand-in", msg)
        self.assertIn("Diksha", msg)
        self.assertTrue(session.disclosure_sent)

        # Partial non-final transcript should be ignored
        self.service.handle_recall_webhook(
            {
                "event": "transcript.data",
                "data": {
                    "bot": {"id": session.bot_id},
                    "data": {
                        "is_final": False,
                        "participant": {"name": "Rohan"},
                        "words": [{"text": "Let's", "start_timestamp": {"relative": 1.0}}],
                    },
                },
            }
        )
        self.assertEqual(len(session.utterances), 0)

        # Finalized Recall.ai words payload
        self.service.handle_recall_webhook(
            {
                "event": "transcript.data",
                "data": {
                    "bot": {"id": session.bot_id},
                    "data": {
                        "is_final": True,
                        "participant": {"name": "Rohan"},
                        "words": [
                            {"text": "Let's", "start_timestamp": {"relative": 12.4}},
                            {"text": "ship", "start_timestamp": {"relative": 12.8}},
                            {"text": "v1", "start_timestamp": {"relative": 13.1}},
                            {"text": "notes.", "start_timestamp": {"relative": 13.4}},
                        ],
                    },
                },
            }
        )
        self.assertEqual(len(session.utterances), 1)
        self.assertEqual(session.utterances[0].speaker, "Rohan")
        self.assertEqual(session.utterances[0].text, "Let's ship v1 notes.")
        self.assertEqual(session.utterances[0].timestamp_ms, 12400)

        # Call ends -> auto-generates notes
        self.service.handle_recall_webhook(
            {
                "event": "bot.status_change",
                "data": {
                    "bot": {"id": session.bot_id},
                    "status": {"code": "call_ended"},
                },
            }
        )
        updated = self.service.get_session("mtg-host-1")
        self.assertEqual(updated.status, BotStatus.CALL_ENDED)
        self.assertIsNotNone(updated.notes)
        assert updated.notes is not None
        self.assertIn("Rohan", updated.notes.summary)

    def test_unknown_bot_webhook_is_safely_ignored(self) -> None:
        result = self.service.handle_recall_webhook(
            {
                "event": "bot.status_change",
                "data": {"bot": {"id": "bot-does-not-exist"}, "status": {"code": "done"}},
            }
        )
        self.assertIsNone(result)

    def test_bedrock_converse_stream_parses_fenced_json_and_usage(self) -> None:
        payload_json = json.dumps(
            {
                "summary": "The team aligned on launching Anmolix Step 1.",
                "key_points": ["Use Recall.ai for transcripts", "Use Bedrock Converse"],
                "action_items": ["Diksha: verify host case"],
                "open_questions": ["Which AWS region to pick?"],
            }
        )
        fake_bedrock = FakeBedrockRuntimeClient(
            stream_events=[
                {"contentBlockDelta": {"delta": {"text": "```json\n"}}},
                {"contentBlockDelta": {"delta": {"text": payload_json}}},
                {"contentBlockDelta": {"delta": {"text": "\n```"}}},
                {"metadata": {"usage": {"inputTokens": 140, "outputTokens": 65}}},
            ]
        )
        summarizer = BedrockConverseSummarizer(
            model_id="us.anthropic.claude-3-7-sonnet-20250219-v1:0",
            region_name="us-east-1",
            bedrock_client=fake_bedrock,
        )

        notes = summarizer.summarize(
            meeting_id="mtg-42",
            utterances=[
                TranscriptUtterance(
                    speaker="Rohan",
                    text="Let's use Recall.ai and Bedrock Converse.",
                    timestamp_ms=5000,
                )
            ],
            owner_name="Diksha",
        )

        self.assertEqual(len(fake_bedrock.calls), 1)
        call = fake_bedrock.calls[0]
        self.assertEqual(call["modelId"], "us.anthropic.claude-3-7-sonnet-20250219-v1:0")
        self.assertIn("Diksha", call["system"][0]["text"])
        self.assertEqual(notes.summary, "The team aligned on launching Anmolix Step 1.")
        self.assertEqual(notes.action_items, ["Diksha: verify host case"])
        self.assertEqual(notes.input_tokens, 140)
        self.assertEqual(notes.output_tokens, 65)

    def test_bedrock_summarizer_skips_call_when_transcript_empty(self) -> None:
        fake_bedrock = FakeBedrockRuntimeClient(stream_events=[])
        summarizer = BedrockConverseSummarizer(
            model_id="us.anthropic.claude-3-7-sonnet-20250219-v1:0",
            bedrock_client=fake_bedrock,
        )
        notes = summarizer.summarize("mtg-empty", [], "Diksha")
        self.assertEqual(len(fake_bedrock.calls), 0)
        self.assertIn("No transcript utterances", notes.summary)

    def test_bedrock_summarizer_handles_prose_around_json_and_plain_text_fallback(self) -> None:
        wrapped = (
            "Here are the notes:\n"
            '{"summary": "Aligned on launch.", "key_points": [], "action_items": [], "open_questions": []}'
            "\nLet me know if you need edits."
        )
        s1 = BedrockConverseSummarizer(
            model_id="in.anthropic.claude-haiku-4-5-20251001-v1:0",
            bedrock_client=FakeBedrockRuntimeClient(
                [{"contentBlockDelta": {"delta": {"text": wrapped}}}]
            ),
        )
        notes1 = s1.summarize(
            "mtg-prose",
            [TranscriptUtterance(speaker="Pavan", text="Launch tomorrow.")],
            "Diksha",
        )
        self.assertEqual(notes1.summary, "Aligned on launch.")

        s2 = BedrockConverseSummarizer(
            model_id="in.anthropic.claude-haiku-4-5-20251001-v1:0",
            bedrock_client=FakeBedrockRuntimeClient(
                [{"contentBlockDelta": {"delta": {"text": "Plain text summary without JSON."}}}]
            ),
        )
        notes2 = s2.summarize(
            "mtg-plain",
            [TranscriptUtterance(speaker="Pavan", text="Launch tomorrow.")],
            "Diksha",
        )
        self.assertEqual(notes2.summary, "Plain text summary without JSON.")


if __name__ == "__main__":
    unittest.main()
