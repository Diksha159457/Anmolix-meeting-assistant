"""Core meeting clone orchestration logic for Host and Attendee Google Meet cases."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from anmolix_clone.bedrock_notes import NotesSummarizer
from anmolix_clone.config import Settings
from anmolix_clone.models import (
    BotStatus,
    MeetingNotes,
    MeetingRole,
    MeetingSession,
    TranscriptUtterance,
    utc_now,
)
from anmolix_clone.notifications import OwnerNotifier, SlackWebhookNotifier
from anmolix_clone.observability import CloudWatchEmfLogger
from anmolix_clone.recall_client import RecallBotClient, RecallChatDisabledError
from anmolix_clone.storage import MeetingStore

if TYPE_CHECKING:
    from anmolix_clone.qa_engine import MeetingQaCoordinator

logger = logging.getLogger(__name__)

_REMOVED_SUBCODES = {
    "bot_kicked_from_call",
    "removed_from_call",
    "kicked",
}

_DENIED_OR_TIMEOUT_SUBCODES = {
    "timeout_exceeded_waiting_room",
    "waiting_room_timeout",
    "call_ended_before_bot_joined",
    "bot_denied",
    "permission_denied",
}

_RECORDING_BLOCKED_SUBCODES = {
    "recording_permission_denied",
    "host_denied_recording",
}


def _extract_bot_id(payload: dict[str, Any]) -> str:
    """Extract bot_id across Recall.ai webhook payload variants."""
    data = payload.get("data", {})
    if isinstance(data.get("bot"), dict) and data["bot"].get("id"):
        return str(data["bot"]["id"])
    if data.get("bot_id"):
        return str(data["bot_id"])
    if payload.get("bot_id"):
        return str(payload["bot_id"])
    return ""


def _parse_transcript_utterance(payload: dict[str, Any]) -> TranscriptUtterance | None:
    """Normalize Recall.ai `transcript.data` webhook events into a TranscriptUtterance."""
    data = payload.get("data", {})
    inner = data.get("data", data)

    if "words" in inner and isinstance(inner["words"], list):
        words = [
            str(word.get("text", "")).strip()
            for word in inner["words"]
            if isinstance(word, dict)
        ]
        text = " ".join(w for w in words if w).strip()
        participant = inner.get("participant") or {}
        speaker = str(participant.get("name") or "Unknown")
        first_word = inner["words"][0] if inner["words"] else {}
        start_ts = first_word.get("start_timestamp", {})
        rel_sec = start_ts.get("relative", 0) if isinstance(start_ts, dict) else 0
        timestamp_ms = int(float(rel_sec) * 1000)
        is_final = bool(inner.get("is_final", True))
        return TranscriptUtterance(
            speaker=speaker,
            text=text,
            timestamp_ms=timestamp_ms,
            is_final=is_final,
        )

    if "text" in inner:
        return TranscriptUtterance(
            speaker=str(inner.get("speaker") or "Unknown"),
            text=str(inner.get("text") or ""),
            timestamp_ms=int(inner.get("timestamp_ms") or 0),
            is_final=bool(inner.get("is_final", True)),
        )

    return None


def _classify_ended_reason(status: BotStatus, sub_code: str) -> str:
    normalized = sub_code.strip().lower()
    if normalized in _REMOVED_SUBCODES:
        return "removed_by_host"
    if normalized in _DENIED_OR_TIMEOUT_SUBCODES:
        return "denied_or_lobby_timeout"
    if status == BotStatus.FATAL:
        return "fatal_error"
    return "normal_end"


class MeetingCloneService:
    """Orchestrates host & attendee meeting join, disclosure, transcript capture, and notes."""

    def __init__(
        self,
        settings: Settings,
        recall_client: RecallBotClient,
        summarizer: NotesSummarizer,
        store: MeetingStore,
        notifier: OwnerNotifier | None = None,
        metrics: CloudWatchEmfLogger | None = None,
        qa_coordinator: MeetingQaCoordinator | None = None,
    ) -> None:
        self._settings = settings
        self._recall = recall_client
        self._summarizer = summarizer
        self._store = store
        self._notifier: OwnerNotifier = notifier or SlackWebhookNotifier(
            settings.slack_webhook_url
        )
        self._metrics = metrics or CloudWatchEmfLogger()
        self._qa = qa_coordinator

    def _emit_alert(
        self, session: MeetingSession, event_type: str, message: str
    ) -> None:
        self._notifier.notify(
            owner_name=session.owner_name,
            meeting_id=session.meeting_id,
            event_type=event_type,
            message=message,
        )
        self._metrics.record_lifecycle_event(
            meeting_id=session.meeting_id,
            role=session.role.value,
            event_type=event_type,
        )

    def start_meeting(
        self,
        meeting_url: str,
        role: MeetingRole = MeetingRole.HOST,
        owner_name: str | None = None,
        meeting_id: str | None = None,
    ) -> MeetingSession:
        """Create a Recall bot for either Admin/Host or Attendee/Guest Google Meet session."""
        if not meeting_url.strip():
            raise ValueError("meeting_url cannot be empty")

        resolved_owner = (owner_name or self._settings.owner_name).strip()
        bot_display_name = self._settings.bot_name_for(resolved_owner)
        resolved_id = meeting_id or f"mtg-{uuid4().hex[:10]}"
        webhook_url = (
            f"{self._settings.public_webhook_base_url.rstrip('/')}/webhooks/recall"
            if self._settings.public_webhook_base_url
            else ""
        )
        bot_id = self._recall.create_bot(
            meeting_url=meeting_url,
            bot_name=bot_display_name,
            webhook_url=webhook_url,
        )
        session = MeetingSession(
            meeting_id=resolved_id,
            meeting_url=meeting_url,
            bot_id=bot_id,
            owner_name=resolved_owner,
            bot_display_name=bot_display_name,
            role=role,
            status=BotStatus.JOINING_CALL,
        )
        self._store.save(session)
        logger.info(
            "Started %s meeting session meeting_id=%s bot_id=%s name=%s",
            role.value,
            resolved_id,
            bot_id,
            bot_display_name,
        )
        return session

    def start_host_meeting(
        self,
        meeting_url: str,
        meeting_id: str | None = None,
        admin_name: str | None = None,
    ) -> MeetingSession:
        """Convenience wrapper for Admin/Host meetings (`{Admin's Name} AI`)."""
        return self.start_meeting(
            meeting_url=meeting_url,
            role=MeetingRole.HOST,
            owner_name=admin_name,
            meeting_id=meeting_id,
        )

    def start_attendee_meeting(
        self,
        meeting_url: str,
        meeting_id: str | None = None,
        attendee_name: str | None = None,
    ) -> MeetingSession:
        """Convenience wrapper for Attendee/Guest meetings (`{Attendee's Name} AI`)."""
        return self.start_meeting(
            meeting_url=meeting_url,
            role=MeetingRole.ATTENDEE,
            owner_name=attendee_name,
            meeting_id=meeting_id,
        )

    def handle_recall_webhook(self, payload: dict[str, Any]) -> MeetingSession | None:
        """Process a Recall.ai `bot.status_change` or `transcript.data` webhook."""
        event = str(payload.get("event", ""))
        bot_id = _extract_bot_id(payload)
        if not bot_id:
            return None

        session = self._store.get_by_bot_id(bot_id)
        if session is None:
            logger.warning("Ignoring webhook for unknown bot_id=%s", bot_id)
            return None

        if event == "bot.status_change":
            self._handle_status_change(session, payload)
        elif event == "transcript.data":
            utterance = _parse_transcript_utterance(payload)
            if utterance is not None:
                before_count = len(session.utterances)
                session.add_utterance(utterance)
                if len(session.utterances) > before_count and self._qa is not None:
                    self._qa.maybe_answer(session, session.utterances[-1])
                self._store.save(session)

        return session

    def _handle_status_change(
        self, session: MeetingSession, payload: dict[str, Any]
    ) -> None:
        status_block = payload.get("data", {}).get("status", {})
        code = str(status_block.get("code", ""))
        sub_code = str(status_block.get("sub_code") or "")
        new_status = BotStatus.from_recall_code(code)

        session.status = new_status
        session.status_sub_code = sub_code
        session.updated_at = utc_now()

        if new_status == BotStatus.IN_WAITING_ROOM:
            if session.waiting_room_entered_at is None:
                session.waiting_room_entered_at = utc_now()
                self._emit_alert(
                    session,
                    "waiting_in_lobby",
                    f"{session.bot_display_name} is waiting in the Google Meet lobby to be admitted.",
                )

        if (
            new_status == BotStatus.IN_CALL_NOT_RECORDING
            or sub_code.lower() in _RECORDING_BLOCKED_SUBCODES
        ):
            if session.can_record:
                session.can_record = False
                self._emit_alert(
                    session,
                    "recording_blocked",
                    "Recording is not permitted in this meeting; continuing in non-recording / metadata-safe mode.",
                )

        if new_status.is_in_call and not session.disclosure_sent:
            disclosure = self._settings.join_disclosure_message(session.owner_name)
            try:
                self._recall.send_chat_message(session.bot_id, disclosure)
                session.disclosure_sent = True
            except RecallChatDisabledError:
                session.chat_enabled = False
                self._emit_alert(
                    session,
                    "chat_disabled_fallback",
                    "Google Meet guest chat is disabled; could not post AI disclosure in chat. Fallback DM active.",
                )

        if new_status.is_terminal:
            if not session.ended_reason:
                session.ended_reason = _classify_ended_reason(new_status, sub_code)
            if session.ended_reason != "normal_end":
                self._emit_alert(
                    session,
                    session.ended_reason,
                    f"{session.bot_display_name} ended early (reason={session.ended_reason}, sub_code={sub_code or 'none'}).",
                )

        self._store.save(session)

        if (
            new_status in {BotStatus.CALL_ENDED, BotStatus.DONE}
            and session.notes is None
            and session.utterances
        ):
            self.finalize_notes(session.meeting_id)

    def check_waiting_room_timeouts(
        self, now: datetime | None = None
    ) -> list[MeetingSession]:
        """Leave any Google Meet lobby where the bot waited past the configured timeout."""
        current = now or utc_now()
        cutoff = timedelta(seconds=self._settings.waiting_room_timeout_seconds)
        timed_out: list[MeetingSession] = []

        for session in self._store.list_waiting_room():
            if session.waiting_room_entered_at is None:
                continue
            if current - session.waiting_room_entered_at >= cutoff:
                self._recall.leave_call(session.bot_id)
                session.status = BotStatus.CALL_ENDED
                session.ended_reason = "lobby_timeout"
                session.updated_at = current
                self._store.save(session)
                self._emit_alert(
                    session,
                    "lobby_timeout",
                    f"{session.bot_display_name} timed out in the lobby after {self._settings.waiting_room_timeout_seconds}s and left.",
                )
                timed_out.append(session)

        return timed_out

    def finalize_notes(self, meeting_id: str) -> MeetingNotes:
        """Generate and store structured notes for a meeting session."""
        session = self._store.get_by_meeting_id(meeting_id)
        if session is None:
            raise KeyError(f"Unknown meeting_id: {meeting_id}")

        started = time.perf_counter()
        notes = self._summarizer.summarize(
            meeting_id=session.meeting_id,
            utterances=session.utterances,
            owner_name=session.owner_name,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        session.notes = notes
        session.updated_at = utc_now()
        self._store.save(session)
        self._metrics.record_notes_generated(
            meeting_id=session.meeting_id,
            role=session.role.value,
            model_id=notes.model_id,
            latency_ms=elapsed_ms,
            input_tokens=notes.input_tokens,
            output_tokens=notes.output_tokens,
        )
        return notes

    def get_session(self, meeting_id: str) -> MeetingSession:
        """Return an existing meeting session or raise KeyError."""
        session = self._store.get_by_meeting_id(meeting_id)
        if session is None:
            raise KeyError(f"Unknown meeting_id: {meeting_id}")
        return session
