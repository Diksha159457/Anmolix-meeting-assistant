"""Step 2 tests: Google Meet Attendee case, lobby timeout, recording blocked, chat fallback, and removal."""

from __future__ import annotations

import unittest
from datetime import timedelta

from anmolix_clone.bedrock_notes import FakeNotesSummarizer
from anmolix_clone.config import Settings
from anmolix_clone.models import BotStatus, MeetingRole, utc_now
from anmolix_clone.notifications import FakeNotifier
from anmolix_clone.recall_client import FakeRecallClient
from anmolix_clone.service import MeetingCloneService
from anmolix_clone.storage import InMemoryMeetingStore


class TestStep2AttendeeLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(
            owner_name="Diksha",
            company_name="Anmolix",
            aws_region="ap-south-1",
            bedrock_model_id="meta.llama3-70b-instruct-v1:0",
            waiting_room_timeout_seconds=120,
        )
        self.recall = FakeRecallClient()
        self.notifier = FakeNotifier()
        self.store = InMemoryMeetingStore()
        self.service = MeetingCloneService(
            settings=self.settings,
            recall_client=self.recall,
            summarizer=FakeNotesSummarizer(),
            store=self.store,
            notifier=self.notifier,
        )

    def test_admin_and_attendee_naming_rules(self) -> None:
        host_session = self.service.start_host_meeting(
            meeting_url="https://meet.google.com/host-room-1",
            admin_name="Diksha",
            meeting_id="mtg-admin",
        )
        attendee_session = self.service.start_attendee_meeting(
            meeting_url="https://meet.google.com/guest-room-2",
            attendee_name="Rohan",
            meeting_id="mtg-guest",
        )

        self.assertEqual(host_session.role, MeetingRole.HOST)
        self.assertEqual(host_session.bot_display_name, "Diksha AI")
        self.assertEqual(host_session.wake_trigger, "Diksha AI")

        self.assertEqual(attendee_session.role, MeetingRole.ATTENDEE)
        self.assertEqual(attendee_session.bot_display_name, "Rohan AI")
        self.assertEqual(attendee_session.wake_trigger, "Rohan AI")

    def test_attendee_waits_in_lobby_then_recording_blocked_and_chat_disabled_fallback(
        self,
    ) -> None:
        session = self.service.start_attendee_meeting(
            meeting_url="https://meet.google.com/external-meet",
            attendee_name="Rohan",
            meeting_id="mtg-lobby-1",
        )
        # Simulate Google Meet disabling guest chat for this bot
        self.recall.chat_disabled_bots.add(session.bot_id)

        # 1. Enters Google Meet waiting room
        self.service.handle_recall_webhook(
            {
                "event": "bot.status_change",
                "data": {
                    "bot": {"id": session.bot_id},
                    "status": {"code": "in_waiting_room"},
                },
            }
        )
        self.assertEqual(session.status, BotStatus.IN_WAITING_ROOM)
        self.assertIsNotNone(session.waiting_room_entered_at)

        # 2. Admitted, but recording is not allowed + guest chat disabled
        self.service.handle_recall_webhook(
            {
                "event": "bot.status_change",
                "data": {
                    "bot": {"id": session.bot_id},
                    "status": {
                        "code": "in_call_not_recording",
                        "sub_code": "recording_permission_denied",
                    },
                },
            }
        )
        self.assertFalse(session.can_record)
        self.assertFalse(session.chat_enabled)
        self.assertFalse(session.disclosure_sent)

        event_types = [e["event_type"] for e in self.notifier.events]
        self.assertEqual(
            event_types,
            ["waiting_in_lobby", "recording_blocked", "chat_disabled_fallback"],
        )

    def test_attendee_removed_by_host_records_reason_and_notifies(self) -> None:
        session = self.service.start_attendee_meeting(
            meeting_url="https://meet.google.com/external-kick",
            attendee_name="Rohan",
            meeting_id="mtg-kick-1",
        )

        self.service.handle_recall_webhook(
            {
                "event": "bot.status_change",
                "data": {
                    "bot": {"id": session.bot_id},
                    "status": {
                        "code": "call_ended",
                        "sub_code": "bot_kicked_from_call",
                    },
                },
            }
        )

        self.assertEqual(session.status, BotStatus.CALL_ENDED)
        self.assertEqual(session.ended_reason, "removed_by_host")
        self.assertEqual(self.notifier.events[-1]["event_type"], "removed_by_host")

    def test_attendee_denied_in_lobby_marks_denied_reason(self) -> None:
        session = self.service.start_attendee_meeting(
            meeting_url="https://meet.google.com/external-deny",
            attendee_name="Rohan",
            meeting_id="mtg-deny-1",
        )

        self.service.handle_recall_webhook(
            {
                "event": "bot.status_change",
                "data": {
                    "bot": {"id": session.bot_id},
                    "status": {"code": "fatal", "sub_code": "bot_denied"},
                },
            }
        )

        self.assertEqual(session.status, BotStatus.FATAL)
        self.assertEqual(session.ended_reason, "denied_or_lobby_timeout")
        self.assertEqual(
            self.notifier.events[-1]["event_type"], "denied_or_lobby_timeout"
        )

    def test_waiting_room_timeout_leaves_call_and_notifies(self) -> None:
        session = self.service.start_attendee_meeting(
            meeting_url="https://meet.google.com/external-timeout",
            attendee_name="Rohan",
            meeting_id="mtg-timeout-1",
        )
        self.service.handle_recall_webhook(
            {
                "event": "bot.status_change",
                "data": {
                    "bot": {"id": session.bot_id},
                    "status": {"code": "in_waiting_room"},
                },
            }
        )

        future = utc_now() + timedelta(seconds=125)
        timed_out = self.service.check_waiting_room_timeouts(now=future)

        self.assertEqual(len(timed_out), 1)
        self.assertEqual(self.recall.left_calls, [session.bot_id])
        self.assertEqual(session.status, BotStatus.CALL_ENDED)
        self.assertEqual(session.ended_reason, "lobby_timeout")
        self.assertEqual(self.notifier.events[-1]["event_type"], "lobby_timeout")


if __name__ == "__main__":
    unittest.main()
