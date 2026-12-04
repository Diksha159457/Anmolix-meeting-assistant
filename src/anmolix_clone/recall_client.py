"""Recall.ai client abstraction, HTTP implementation, and in-memory fake."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class RecallApiError(RuntimeError):
    """Raised when Recall.ai returns a non-success response."""


class RecallChatDisabledError(RecallApiError):
    """Raised when Google Meet / host settings disable guest chat."""


class RecallBotClient(Protocol):
    """Interface for joining meetings, sending chat, and leaving calls via Recall.ai."""

    def create_bot(
        self,
        meeting_url: str,
        bot_name: str,
        webhook_url: str = "",
    ) -> str:
        """Create a bot to join a meeting and return its bot_id."""
        ...

    def send_chat_message(self, bot_id: str, message: str) -> None:
        """Post a message into the meeting's chat."""
        ...

    def leave_call(self, bot_id: str) -> None:
        """Instruct the bot to leave the meeting or waiting room."""
        ...

    def send_audio_mp3(self, bot_id: str, mp3_bytes: bytes) -> None:
        """Play MP3 audio into the meeting call via Recall.ai output_audio."""
        ...


class HttpRecallClient:
    """Real Recall.ai v1 REST client using httpx."""

    def __init__(self, api_key: str, base_url: str) -> None:
        if not api_key:
            raise ValueError("RECALL_API_KEY must be set to use HttpRecallClient")
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Token {self._api_key}",
            "Content-Type": "application/json",
        }

    def create_bot(
        self,
        meeting_url: str,
        bot_name: str,
        webhook_url: str = "",
    ) -> str:
        import httpx

        payload: dict[str, Any] = {
            "meeting_url": meeting_url,
            "bot_name": bot_name,
            "recording_config": {
                "transcript": {
                    "provider": {"meeting_captions": {}},
                }
            },
        }
        if webhook_url:
            payload["recording_config"]["realtime_endpoints"] = [
                {
                    "type": "webhook",
                    "url": webhook_url,
                    "events": ["transcript.data"],
                }
            ]

        response = httpx.post(
            f"{self._base_url}/bot/",
            headers=self._headers(),
            json=payload,
            timeout=15.0,
        )
        if response.status_code >= 400:
            raise RecallApiError(
                f"Recall create_bot failed ({response.status_code}): {response.text}"
            )
        data = response.json()
        return str(data["id"])

    def send_chat_message(self, bot_id: str, message: str) -> None:
        import httpx

        response = httpx.post(
            f"{self._base_url}/bot/{bot_id}/send_chat_message/",
            headers=self._headers(),
            json={"message": message},
            timeout=10.0,
        )
        if response.status_code == 403 or "disabled" in response.text.lower():
            raise RecallChatDisabledError(
                f"Chat disabled for bot {bot_id} ({response.status_code}): {response.text}"
            )
        if response.status_code >= 400:
            raise RecallApiError(
                f"Recall send_chat_message failed ({response.status_code}): {response.text}"
            )

    def leave_call(self, bot_id: str) -> None:
        import httpx

        response = httpx.post(
            f"{self._base_url}/bot/{bot_id}/leave_call/",
            headers=self._headers(),
            timeout=10.0,
        )
        if response.status_code >= 400:
            raise RecallApiError(
                f"Recall leave_call failed ({response.status_code}): {response.text}"
            )

    def send_audio_mp3(self, bot_id: str, mp3_bytes: bytes) -> None:
        import base64
        import httpx

        encoded = base64.b64encode(mp3_bytes).decode("ascii")
        response = httpx.post(
            f"{self._base_url}/bot/{bot_id}/output_audio/",
            headers=self._headers(),
            json={"kind": "mp3", "b64_data": encoded},
            timeout=15.0,
        )
        if response.status_code >= 400:
            raise RecallApiError(
                f"Recall output_audio failed ({response.status_code}): {response.text}"
            )


@dataclass
class FakeRecallClient:
    """In-memory Recall.ai client for local development and tests."""

    created_bots: list[dict[str, str]] = field(default_factory=list)
    sent_messages: list[tuple[str, str]] = field(default_factory=list)
    sent_audio: list[tuple[str, bytes]] = field(default_factory=list)
    left_calls: list[str] = field(default_factory=list)
    chat_disabled_bots: set[str] = field(default_factory=set)
    _counter: int = 0

    def create_bot(
        self,
        meeting_url: str,
        bot_name: str,
        webhook_url: str = "",
    ) -> str:
        self._counter += 1
        bot_id = f"bot-fake-{self._counter}"
        self.created_bots.append(
            {
                "bot_id": bot_id,
                "meeting_url": meeting_url,
                "bot_name": bot_name,
                "webhook_url": webhook_url,
            }
        )
        return bot_id

    def send_chat_message(self, bot_id: str, message: str) -> None:
        if bot_id in self.chat_disabled_bots:
            raise RecallChatDisabledError(f"Guest chat disabled for {bot_id}")
        self.sent_messages.append((bot_id, message))

    def leave_call(self, bot_id: str) -> None:
        self.left_calls.append(bot_id)

    def send_audio_mp3(self, bot_id: str, mp3_bytes: bytes) -> None:
        self.sent_audio.append((bot_id, mp3_bytes))
