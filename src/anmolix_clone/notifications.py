"""Fallback notification channel (Slack / Email DM) when guest chat is disabled or bot is blocked."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Protocol

logger = logging.getLogger(__name__)


class OwnerNotifier(Protocol):
    """Sends out-of-band alerts or DM fallbacks to the represented user."""

    def notify(
        self,
        owner_name: str,
        meeting_id: str,
        event_type: str,
        message: str,
    ) -> None:
        """Deliver a notification to the meeting owner."""
        ...


class SlackWebhookNotifier:
    """Posts fallback DMs/alerts to a Slack incoming webhook."""

    def __init__(self, webhook_url: str) -> None:
        self._webhook_url = webhook_url

    def notify(
        self,
        owner_name: str,
        meeting_id: str,
        event_type: str,
        message: str,
    ) -> None:
        if not self._webhook_url:
            logger.info(
                "Fallback notification (no Slack webhook configured) [%s/%s] %s: %s",
                meeting_id,
                event_type,
                owner_name,
                message,
            )
            return

        import httpx

        text = f"*[{event_type}]* `{meeting_id}` ({owner_name}): {message}"
        httpx.post(self._webhook_url, json={"text": text}, timeout=10.0)


@dataclass
class FakeNotifier:
    """In-memory notifier capturing DM/alert events for tests."""

    events: list[dict[str, str]] = field(default_factory=list)

    def notify(
        self,
        owner_name: str,
        meeting_id: str,
        event_type: str,
        message: str,
    ) -> None:
        self.events.append(
            {
                "owner_name": owner_name,
                "meeting_id": meeting_id,
                "event_type": event_type,
                "message": message,
            }
        )
