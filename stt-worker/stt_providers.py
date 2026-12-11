"""Modular Speech-to-Text provider interface for the Anmolix STT sidecar."""

from __future__ import annotations

import logging
import os

# Avoid hf-xet high-memory Rust download buffers on 512 MB containers (e.g., Render free tier)
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
from dataclasses import dataclass
from typing import Protocol

import numpy as np

logger = logging.getLogger(__name__)

ALLOWED_AUTO_LANGUAGES = ("en", "hi")
DEFAULT_HINGLISH_PROMPT = (
    "Anmolix AI meeting conversation in Indian English and Hinglish. "
    "Domain vocabulary: Anmolix, tech stack, Bedrock, Polly, Llama, WebRTC, "
    "knowledge base, Diksha, Mumbai, Kajal, Silero VAD, faster-whisper."
)


@dataclass(frozen=True)
class SttResult:
    """Normalized transcription result."""

    text: str
    language: str
    language_probability: float
    duration_ms: float


class SttProvider(Protocol):
    """Pluggable STT engine interface (CPU Whisper default, AWS Transcribe optional)."""

    @property
    def name(self) -> str:
        ...

    def warmup(self) -> None:
        """Preload model weights so the first utterance does not cold-start."""
        ...

    def transcribe(
        self,
        audio_f32: np.ndarray,
        sample_rate: int = 16000,
        language: str | None = None,
    ) -> SttResult:
        """Transcribe 16 kHz mono float32 audio in [-1.0, 1.0]."""
        ...


class FasterWhisperSttProvider:
    """CPU-only INT8 quantized faster-whisper STT provider locked to en / hi."""

    def __init__(
        self,
        model_size: str = "base",
        compute_type: str = "int8",
        cpu_threads: int = 4,
        beam_size: int = 1,
        initial_prompt: str = DEFAULT_HINGLISH_PROMPT,
    ) -> None:
        self._model_size = model_size
        self._compute_type = compute_type
        self._cpu_threads = cpu_threads
        self._beam_size = beam_size
        self._initial_prompt = initial_prompt
        self._model = None

    @property
    def name(self) -> str:
        return f"faster-whisper:{self._model_size}:{self._compute_type}:cpu"

    def _get_model(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            logger.info(
                "Loading faster-whisper model=%s device=cpu compute_type=%s cpu_threads=%d",
                self._model_size,
                self._compute_type,
                self._cpu_threads,
            )
            self._model = WhisperModel(
                self._model_size,
                device="cpu",
                compute_type=self._compute_type,
                cpu_threads=self._cpu_threads,
                num_workers=1,
            )
        return self._model

    def warmup(self) -> None:
        self._get_model()

    def _detect_en_or_hi(self, model, audio_f32: np.ndarray) -> tuple[str, float]:
        """Restrict auto-detection strictly to English ('en') or Hindi ('hi')."""
        _, _, all_probs = model.detect_language(audio_f32)
        restricted = {
            lang: float(prob)
            for lang, prob in all_probs
            if lang in ALLOWED_AUTO_LANGUAGES
        }
        en_prob = restricted.get("en", 0.0)
        hi_prob = restricted.get("hi", 0.0)
        if hi_prob > en_prob:
            return "hi", round(hi_prob, 3)
        return "en", round(en_prob, 3)

    def transcribe(
        self,
        audio_f32: np.ndarray,
        sample_rate: int = 16000,
        language: str | None = None,
    ) -> SttResult:
        if audio_f32.size == 0:
            return SttResult(
                text="",
                language=language if language in ALLOWED_AUTO_LANGUAGES else "en",
                language_probability=0.0,
                duration_ms=0.0,
            )

        duration_ms = (len(audio_f32) / float(sample_rate)) * 1000.0
        model = self._get_model()

        if language in ALLOWED_AUTO_LANGUAGES:
            chosen_lang = language
            lang_prob = 1.0
        else:
            chosen_lang, lang_prob = self._detect_en_or_hi(model, audio_f32)

        # Silero VAD already segmented the speech, so disable internal VAD here.
        segments, info = model.transcribe(
            audio_f32,
            language=chosen_lang,
            initial_prompt=self._initial_prompt,
            beam_size=self._beam_size,
            best_of=1,
            temperature=0.0,
            condition_on_previous_text=False,
            no_speech_threshold=0.65,
            log_prob_threshold=-1.0,
            vad_filter=False,
            without_timestamps=True,
        )
        text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
        detected_lang = getattr(info, "language", None) or chosen_lang
        if detected_lang not in ALLOWED_AUTO_LANGUAGES:
            detected_lang = chosen_lang
        return SttResult(
            text=text,
            language=detected_lang,
            language_probability=lang_prob,
            duration_ms=round(duration_ms, 2),
        )


class TranscribeStreamingProvider:
    """Optional pluggable adapter stub for Amazon Transcribe Streaming.

    To enable in a future deployment, install `amazon-transcribe`, configure IAM
    credentials with `transcribe:StartStreamTranscription`, and set
    `STT_PROVIDER=transcribe`.
    """

    def __init__(self, region_name: str = "ap-south-1") -> None:
        self._region_name = region_name

    @property
    def name(self) -> str:
        return f"amazon-transcribe-streaming:{self._region_name}"

    def warmup(self) -> None:
        logger.info("TranscribeStreamingProvider configured (region=%s)", self._region_name)

    def transcribe(
        self,
        audio_f32: np.ndarray,
        sample_rate: int = 16000,
        language: str | None = None,
    ) -> SttResult:
        raise NotImplementedError(
            "Amazon Transcribe Streaming adapter is disabled in Step 1 (no IAM keys/package). "
            "Use default STT_PROVIDER=faster_whisper."
        )


def build_stt_provider() -> SttProvider:
    """Construct the configured STT provider from environment variables."""
    provider_name = os.getenv("STT_PROVIDER", "faster_whisper").strip().lower()
    if provider_name == "transcribe":
        region = os.getenv("AWS_DEFAULT_REGION", "ap-south-1")
        return TranscribeStreamingProvider(region_name=region)

    model_size = os.getenv("WHISPER_MODEL_SIZE", "base").strip() or "base"
    default_threads = "1" if os.getenv("RENDER") else "4"
    cpu_threads = int(os.getenv("WHISPER_CPU_THREADS", default_threads))
    beam_size = int(os.getenv("WHISPER_BEAM_SIZE", "1"))
    initial_prompt = os.getenv("WHISPER_INITIAL_PROMPT", DEFAULT_HINGLISH_PROMPT)
    return FasterWhisperSttProvider(
        model_size=model_size,
        compute_type="int8",
        cpu_threads=cpu_threads,
        beam_size=beam_size,
        initial_prompt=initial_prompt,
    )
