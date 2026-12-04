"""Storage abstraction for meeting sessions and notes."""

from __future__ import annotations

from typing import Protocol

from anmolix_clone.models import BotStatus, MeetingSession


class MeetingStore(Protocol):
    """Persistence interface (swapped for DynamoDB + S3 in Step 3)."""

    def save(self, session: MeetingSession) -> None:
        """Persist or update a meeting session."""
        ...

    def get_by_meeting_id(self, meeting_id: str) -> MeetingSession | None:
        """Fetch a session by internal meeting_id."""
        ...

    def get_by_bot_id(self, bot_id: str) -> MeetingSession | None:
        """Fetch a session by Recall.ai bot_id."""
        ...

    def list_waiting_room(self) -> list[MeetingSession]:
        """List all active sessions currently waiting in a meeting lobby."""
        ...


class InMemoryMeetingStore:
    """Thread-unsafe in-memory store for local development and tests."""

    def __init__(self) -> None:
        self._by_meeting_id: dict[str, MeetingSession] = {}
        self._bot_to_meeting: dict[str, str] = {}

    def save(self, session: MeetingSession) -> None:
        self._by_meeting_id[session.meeting_id] = session
        if session.bot_id:
            self._bot_to_meeting[session.bot_id] = session.meeting_id

    def get_by_meeting_id(self, meeting_id: str) -> MeetingSession | None:
        return self._by_meeting_id.get(meeting_id)

    def get_by_bot_id(self, bot_id: str) -> MeetingSession | None:
        meeting_id = self._bot_to_meeting.get(bot_id)
        if not meeting_id:
            return None
        return self._by_meeting_id.get(meeting_id)

    def list_waiting_room(self) -> list[MeetingSession]:
        return [
            session
            for session in self._by_meeting_id.values()
            if session.status == BotStatus.IN_WAITING_ROOM
        ]
