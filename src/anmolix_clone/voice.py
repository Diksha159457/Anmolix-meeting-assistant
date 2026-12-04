"""Voice output port (Amazon Polly gender/language switcher -> Recall output_audio)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol
from botocore.config import Config

@dataclass(frozen=True)
class VoiceProfile:
    """Valid Polly voice + language + engine tuple."""

    voice_id: str
    language_code: str
    engine: str = "neural"


# Note: Polly's `Kajal` supports both `hi-IN` and `en-IN` neural.
# For Hindi male, Polly does not currently offer a dedicated native hi-IN neural male voice,
# so `Matthew` (en-US neural) is used as fallback unless overridden.
DEFAULT_VOICE_MAP: dict[tuple[str, str], VoiceProfile] = {
    ("male", "en"): VoiceProfile(voice_id="Gregory", language_code="en-US", engine="neural"),
    ("male", "hi"): VoiceProfile(voice_id="Matthew", language_code="en-US", engine="neural"),
    ("female", "en"): VoiceProfile(voice_id="Joanna", language_code="en-US", engine="neural"),
    ("female", "hi"): VoiceProfile(voice_id="Kajal", language_code="hi-IN", engine="neural"),
}


class TextToSpeechProvider(Protocol):
    """Synthesizes reply text into MP3 bytes for Recall.ai output_audio."""

    def synthesize_mp3(
        self,
        text: str,
        gender: str = "female",
        language: str = "en",
        speaker_name: str | None = None,
    ) -> bytes:
        """Convert text into MP3 audio bytes in memory."""
        ...


class PollyTtsProvider:
    """Amazon Polly TTS adapter with gender/language switcher and separate credentials."""

    def __init__(
        self,
        region_name: str = "ap-south-1",
        aws_access_key_id: str = "",
        aws_secret_access_key: str = "",
        default_gender: str = "female",
        default_language: str = "en",
        person_genders: dict[str, str] | None = None,
        polly_client: Any | None = None,
    ) -> None:
        self._region_name = region_name
        self._aws_access_key_id = aws_access_key_id
        self._aws_secret_access_key = aws_secret_access_key
        self._default_gender = default_gender
        self._default_language = default_language
        self._person_genders = {
            k.strip().lower(): v.strip().lower()
            for k, v in (person_genders or {}).items()
        }
        self._client = polly_client

    def _get_client(self) -> Any:
        if self._client is None:
            import boto3

            kwargs: dict[str, Any] = {"region_name": self._region_name}
            if self._aws_access_key_id and self._aws_secret_access_key:
                kwargs["aws_access_key_id"] = self._aws_access_key_id
                kwargs["aws_secret_access_key"] = self._aws_secret_access_key
            kwargs["config"] = Config(connect_timeout=3, read_timeout=10,
                          retries={"max_attempts": 1, "mode": "standard"})

            self._client = boto3.client("polly", **kwargs)
        return self._client

    def resolve_gender(self, gender: str | None, speaker_name: str | None) -> str:
        """Resolve gender by explicit person mapping first, then explicit/default gender."""
        if speaker_name:
            mapped = self._person_genders.get(speaker_name.strip().lower())
            if mapped in {"male", "female"}:
                return mapped
        normalized = (gender or self._default_gender).strip().lower()
        return normalized if normalized in {"male", "female"} else self._default_gender

    def resolve_voice(self, gender: str, language: str) -> VoiceProfile:
        """Return a valid Polly VoiceProfile for the gender/language pair."""
        lang = language.strip().lower()
        if lang not in {"en", "hi"}:
            lang = self._default_language if self._default_language in {"en", "hi"} else "en"
        return DEFAULT_VOICE_MAP[(gender, lang)]

    def synthesize_mp3(
        self,
        text: str,
        gender: str = "",
        language: str = "",
        speaker_name: str | None = None,
    ) -> bytes:
        resolved_gender = self.resolve_gender(gender or None, speaker_name)
        resolved_lang = language or self._default_language
        profile = self.resolve_voice(resolved_gender, resolved_lang)

        resp = self._get_client().synthesize_speech(
            Text=text,
            OutputFormat="mp3",
            VoiceId=profile.voice_id,
            Engine=profile.engine,
            LanguageCode=profile.language_code,
        )
        return bytes(resp["AudioStream"].read())


@dataclass
class FakeTtsProvider:
    """In-memory TTS stub for tests."""

    synthesized: list[dict[str, str]] = field(default_factory=list)

    def synthesize_mp3(
        self,
        text: str,
        gender: str = "female",
        language: str = "en",
        speaker_name: str | None = None,
    ) -> bytes:
        self.synthesized.append(
            {
                "text": text,
                "gender": gender,
                "language": language,
                "speaker_name": speaker_name or "",
            }
        )
        return b"FAKE-MP3-AUDIO"
