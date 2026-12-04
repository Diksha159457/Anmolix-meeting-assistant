"""Step 4 tests: Wake trigger `{Owner} AI`, KB grounding, Bedrock Guardrails, anti-commitment, Polly switcher, and fallback."""

from __future__ import annotations

import io
import unittest
from typing import Any

from anmolix_clone.bedrock_notes import FakeNotesSummarizer
from anmolix_clone.config import Settings
from anmolix_clone.context import BedrockKnowledgeBaseRetriever, InMemoryContextRetriever
from anmolix_clone.notifications import FakeNotifier
from anmolix_clone.observability import CloudWatchEmfLogger
from anmolix_clone.qa_engine import (
    BedrockQaResponder,
    FakeQaResponder,
    MeetingQaCoordinator,
    contains_forbidden_commitment,
    is_addressed_to_clone,
)
from anmolix_clone.recall_client import FakeRecallClient, RecallApiError
from anmolix_clone.service import MeetingCloneService
from anmolix_clone.storage import InMemoryMeetingStore
from anmolix_clone.voice import FakeTtsProvider, PollyTtsProvider


class FakePollyClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def synthesize_speech(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"AudioStream": io.BytesIO(b"MP3-BYTES")}


class FakeAgentRuntimeClient:
    def __init__(self, texts: list[str]) -> None:
        self._texts = texts
        self.calls: list[dict[str, Any]] = []

    def retrieve(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {
            "retrievalResults": [
                {"content": {"text": t}} for t in self._texts
            ]
        }


class FakeBedrockQaStreamClient:
    def __init__(self, reply_text: str) -> None:
        self._reply = reply_text
        self.calls: list[dict[str, Any]] = []

    def converse_stream(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {
            "stream": iter(
                [
                    {"contentBlockDelta": {"delta": {"text": self._reply}}},
                    {"metadata": {"usage": {"inputTokens": 90, "outputTokens": 24}}},
                ]
            )
        }


class FailingAudioRecallClient(FakeRecallClient):
    def send_audio_mp3(self, bot_id: str, mp3_bytes: bytes) -> None:
        raise RecallApiError("output_audio blocked")


class TestStep4VoiceQaAndGuardrails(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(
            owner_name="Diksha",
            company_name="Anmolix",
            aws_region="ap-south-1",
            bedrock_model_id="in.anthropic.claude-haiku-4-5-20251001-v1:0",
            qa_cooldown_seconds=0,
        )
        self.recall = FakeRecallClient()
        self.notifier = FakeNotifier()
        self.tts = FakeTtsProvider()
        self.retriever = InMemoryContextRetriever(
            documents=[
                "Anmolix supports Google Meet note-taking and voice Q&A on AWS Bedrock.",
                "Diksha is leading the Anmolix meeting clone rollout.",
            ]
        )
        self.responder = FakeQaResponder()
        self.metrics = CloudWatchEmfLogger(sink=lambda _: None)
        self.qa = MeetingQaCoordinator(
            retriever=self.retriever,
            responder=self.responder,
            tts=self.tts,
            recall_client=self.recall,
            notifier=self.notifier,
            metrics=self.metrics,
            cooldown_seconds=0,
            voice_gender="female",
            voice_language="en",
        )
        self.service = MeetingCloneService(
            settings=self.settings,
            recall_client=self.recall,
            summarizer=FakeNotesSummarizer(),
            store=InMemoryMeetingStore(),
            notifier=self.notifier,
            metrics=self.metrics,
            qa_coordinator=self.qa,
        )

    def test_ignores_unaddressed_utterances_and_self_echo(self) -> None:
        self.assertTrue(is_addressed_to_clone("Hey Diksha AI, what is Anmolix?", "Diksha AI"))
        self.assertFalse(is_addressed_to_clone("Diksha mentioned the roadmap.", "Diksha AI"))

        session = self.service.start_host_meeting("https://meet.google.com/qa-1", meeting_id="mtg-qa-1")
        self.service.handle_recall_webhook(
            {
                "event": "transcript.data",
                "data": {"bot_id": session.bot_id, "speaker": "Pavan", "text": "Let's review sprint tasks."},
            }
        )
        self.service.handle_recall_webhook(
            {
                "event": "transcript.data",
                "data": {"bot_id": session.bot_id, "speaker": "Diksha AI", "text": "Diksha AI testing echo"},
            }
        )
        self.assertEqual(len(self.recall.sent_audio), 0)
        self.assertEqual(len(session.qa_turns), 0)

    def test_addressed_with_known_context_speaks_via_polly_and_recall_output_audio(self) -> None:
        session = self.service.start_attendee_meeting(
            "https://meet.google.com/qa-2",
            attendee_name="Rohan",
            meeting_id="mtg-qa-2",
        )
        self.service.handle_recall_webhook(
            {
                "event": "transcript.data",
                "data": {
                    "bot_id": session.bot_id,
                    "speaker": "Pavan",
                    "text": "Rohan AI, what does Anmolix support?",
                },
            }
        )
        self.assertEqual(len(self.recall.sent_audio), 1)
        bot_id, audio_bytes = self.recall.sent_audio[0]
        self.assertEqual(bot_id, session.bot_id)
        self.assertEqual(audio_bytes, b"FAKE-MP3-AUDIO")
        self.assertEqual(len(session.qa_turns), 1)
        self.assertEqual(session.qa_turns[0].delivery_channel, "voice")
        self.assertTrue(session.qa_turns[0].grounded)
        self.assertIn("Google Meet", session.qa_turns[0].answer)

    def test_unknown_context_triggers_check_with_owner_without_calling_llm(self) -> None:
        session = self.service.start_host_meeting("https://meet.google.com/qa-3", meeting_id="mtg-qa-3")
        self.service.handle_recall_webhook(
            {
                "event": "transcript.data",
                "data": {
                    "bot_id": session.bot_id,
                    "speaker": "Pavan",
                    "text": "Diksha AI, what is our secret Series B valuation?",
                },
            }
        )
        self.assertEqual(len(self.responder.calls), 0)
        self.assertEqual(len(session.qa_turns), 1)
        self.assertFalse(session.qa_turns[0].grounded)
        self.assertIn("I'll check with Diksha", session.qa_turns[0].answer)

    def test_anti_commitment_blocks_dates_money_and_decisions(self) -> None:
        self.assertTrue(contains_forbidden_commitment("Yes, we confirm and will deliver by Friday."))
        self.assertTrue(contains_forbidden_commitment("Budget of $5000 approved for this quarter."))

        bad_responder = FakeQaResponder(canned_reply="We commit to shipping by Friday for $5000.")
        qa = MeetingQaCoordinator(
            retriever=self.retriever,
            responder=bad_responder,
            tts=self.tts,
            recall_client=self.recall,
            notifier=self.notifier,
            metrics=self.metrics,
            cooldown_seconds=0,
        )
        service = MeetingCloneService(
            settings=self.settings,
            recall_client=self.recall,
            summarizer=FakeNotesSummarizer(),
            store=InMemoryMeetingStore(),
            notifier=self.notifier,
            metrics=self.metrics,
            qa_coordinator=qa,
        )
        session = service.start_host_meeting("https://meet.google.com/qa-4", meeting_id="mtg-qa-4")
        service.handle_recall_webhook(
            {
                "event": "transcript.data",
                "data": {
                    "bot_id": session.bot_id,
                    "speaker": "Client",
                    "text": "Diksha AI, can Anmolix approve $5000 by Friday?",
                },
            }
        )
        self.assertTrue(session.qa_turns[0].blocked_commitment)
        self.assertIn("can't commit", session.qa_turns[0].answer)
        self.assertIn("I'll check with Diksha", session.qa_turns[0].answer)

    def test_voice_and_chat_failure_falls_back_to_slack_dm(self) -> None:
        failing_recall = FailingAudioRecallClient()
        qa = MeetingQaCoordinator(
            retriever=self.retriever,
            responder=self.responder,
            tts=self.tts,
            recall_client=failing_recall,
            notifier=self.notifier,
            metrics=self.metrics,
            cooldown_seconds=0,
        )
        service = MeetingCloneService(
            settings=self.settings,
            recall_client=failing_recall,
            summarizer=FakeNotesSummarizer(),
            store=InMemoryMeetingStore(),
            notifier=self.notifier,
            metrics=self.metrics,
            qa_coordinator=qa,
        )
        session = service.start_attendee_meeting(
            "https://meet.google.com/qa-5", attendee_name="Diksha", meeting_id="mtg-qa-5"
        )
        failing_recall.chat_disabled_bots.add(session.bot_id)
        service.handle_recall_webhook(
            {
                "event": "transcript.data",
                "data": {
                    "bot_id": session.bot_id,
                    "speaker": "Host",
                    "text": "Diksha AI, does Anmolix support Google Meet?",
                },
            }
        )
        self.assertEqual(session.qa_turns[0].delivery_channel, "dm_fallback")
        self.assertFalse(session.chat_enabled)
        self.assertEqual(self.notifier.events[-1]["event_type"], "qa_dm_fallback")

    def test_polly_gender_language_switcher_and_bedrock_kb_guardrail_config(self) -> None:
        polly_client = FakePollyClient()
        polly = PollyTtsProvider(
            region_name="ap-south-1",
            person_genders={"Rahul": "male", "Priya": "female"},
            polly_client=polly_client,
        )
        polly.synthesize_mp3("Namaste", language="hi", speaker_name="Priya")
        polly.synthesize_mp3("Hello", language="en", speaker_name="Rahul")
        self.assertEqual(polly_client.calls[0]["VoiceId"], "Kajal")
        self.assertEqual(polly_client.calls[0]["LanguageCode"], "hi-IN")
        self.assertEqual(polly_client.calls[1]["VoiceId"], "Gregory")
        self.assertEqual(polly_client.calls[1]["LanguageCode"], "en-US")

        kb = BedrockKnowledgeBaseRetriever(
            knowledge_base_id="KB12345",
            agent_client=FakeAgentRuntimeClient(["Anmolix uses Bedrock in ap-south-1."]),
        )
        chunks = kb.retrieve("Where does Anmolix run?", "Diksha")
        self.assertEqual(chunks, ["Anmolix uses Bedrock in ap-south-1."])

        bedrock_stream = FakeBedrockQaStreamClient("Anmolix runs on AWS Bedrock in ap-south-1.")
        responder = BedrockQaResponder(
            model_id="in.anthropic.claude-haiku-4-5-20251001-v1:0",
            guardrail_id="gr-anmolix",
            guardrail_version="1",
            bedrock_client=bedrock_stream,
        )
        ans = responder.answer(
            question="Where does Anmolix run?",
            speaker="Pavan",
            owner_name="Diksha",
            bot_name="Diksha AI",
            company_name="Anmolix",
            context_chunks=chunks,
            recent_utterances=[],
        )
        self.assertEqual(
            bedrock_stream.calls[0]["guardrailConfig"],
            {"guardrailIdentifier": "gr-anmolix", "guardrailVersion": "1"},
        )
        self.assertEqual(ans.input_tokens, 90)
        self.assertIn("ap-south-1", ans.text)


if __name__ == "__main__":
    unittest.main()
