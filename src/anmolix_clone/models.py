"""Domain models for meeting sessions, transcripts, and structured notes."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


def utc_now() -> datetime:
    """Return current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class MeetingRole(str, Enum):
    """Whether the user is hosting the meeting (admin) or joining as a guest (attendee)."""

    HOST = "host"
    ATTENDEE = "attendee"


class BotStatus(str, Enum):
    """Normalized Recall.ai bot lifecycle states."""

    CREATED = "created"
    JOINING_CALL = "joining_call"
    IN_WAITING_ROOM = "in_waiting_room"
    IN_CALL_NOT_RECORDING = "in_call_not_recording"
    IN_CALL_RECORDING = "in_call_recording"
    CALL_ENDED = "call_ended"
    DONE = "done"
    FATAL = "fatal"
    UNKNOWN = "unknown"

    @classmethod
    def from_recall_code(cls, code: str) -> BotStatus:
        """Parse a Recall.ai status code without crashing on unseen values."""
        try:
            return cls(code)
        except ValueError:
            return cls.UNKNOWN

    @property
    def is_in_call(self) -> bool:
        """True once the bot has entered the active meeting room."""
        return self in {BotStatus.IN_CALL_RECORDING, BotStatus.IN_CALL_NOT_RECORDING}

    @property
    def is_terminal(self) -> bool:
        """True when the meeting has ended or failed."""
        return self in {BotStatus.CALL_ENDED, BotStatus.DONE, BotStatus.FATAL}


@dataclass(frozen=True)
class TranscriptUtterance:
    """Single finalized speaker utterance from the live transcript stream."""

    speaker: str
    text: str
    timestamp_ms: int = 0
    is_final: bool = True

    def format_line(self) -> str:
        """Format utterance for prompt input."""
        seconds = self.timestamp_ms // 1000
        minutes, secs = divmod(seconds, 60)
        return f"[{minutes:02d}:{secs:02d}] {self.speaker}: {self.text}"


@dataclass(frozen=True)
class MeetingNotes:
    """Structured notes generated after or during a meeting."""

    meeting_id: str
    summary: str
    key_points: list[str] = field(default_factory=list)
    action_items: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    model_id: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    generated_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True)
class QaTurn:
    """Single Q&A interaction when the clone was addressed in a meeting."""

    speaker: str
    question: str
    answer: str
    delivery_channel: str
    grounded: bool
    blocked_commitment: bool = False
    latency_ms: float = 0.0
    created_at: datetime = field(default_factory=utc_now)


@dataclass
class MeetingSession:
    """State for a single Google Meet session attended by the clone."""

    meeting_id: str
    meeting_url: str
    bot_id: str
    owner_name: str = "Anmolix User"
    bot_display_name: str = "Anmolix User AI"
    role: MeetingRole = MeetingRole.HOST
    status: BotStatus = BotStatus.CREATED
    status_sub_code: str = ""
    disclosure_sent: bool = False
    can_record: bool = True
    chat_enabled: bool = True
    waiting_room_entered_at: datetime | None = None
    ended_reason: str = ""
    utterances: list[TranscriptUtterance] = field(default_factory=list)
    qa_turns: list[QaTurn] = field(default_factory=list)
    last_qa_at: datetime | None = None
    notes: MeetingNotes | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    @property
    def wake_trigger(self) -> str:
        """Name used in speech/chat to address this clone."""
        return self.bot_display_name

    def add_utterance(self, utterance: TranscriptUtterance) -> None:
        """Append a finalized non-empty utterance."""
        cleaned = utterance.text.strip()
        if not cleaned or not utterance.is_final:
            return
        self.utterances.append(
            TranscriptUtterance(
                speaker=utterance.speaker.strip() or "Unknown",
                text=cleaned,
                timestamp_ms=utterance.timestamp_ms,
                is_final=True,
            )
        )
        self.updated_at = utc_now()
