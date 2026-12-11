"""Streaming Silero VAD (ONNX) speech segmenter with echo-guard energy gating."""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import onnxruntime as ort

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
WINDOW_SAMPLES = 512  # Silero VAD requires 512 samples (32 ms) at 16 kHz
SILERO_ONNX_PATH = Path(__file__).resolve().parent / "silero_vad.onnx"

_SHARED_ORT_SESSION: ort.InferenceSession | None = None


def _get_ort_session() -> ort.InferenceSession:
    """Lazily create a single shared ONNX Runtime CPU session for Silero VAD."""
    global _SHARED_ORT_SESSION
    if _SHARED_ORT_SESSION is None:
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        _SHARED_ORT_SESSION = ort.InferenceSession(
            str(SILERO_ONNX_PATH),
            providers=["CPUExecutionProvider"],
            sess_options=opts,
        )
    return _SHARED_ORT_SESSION


class _SileroOnnxIterator:
    """Pure NumPy + ONNX Runtime Silero VAD iterator (no PyTorch dependency)."""

    def __init__(
        self,
        session: ort.InferenceSession,
        threshold: float = 0.5,
        sampling_rate: int = SAMPLE_RATE,
        min_silence_duration_ms: int = 100,
        speech_pad_ms: int = 30,
    ) -> None:
        self._session = session
        self.threshold = threshold
        self.neg_threshold = max(threshold - 0.15, 0.01)
        self.sampling_rate = sampling_rate
        self.min_silence_samples = sampling_rate * min_silence_duration_ms / 1000
        self.speech_pad_samples = sampling_rate * speech_pad_ms / 1000
        self._context_size = 64 if sampling_rate == 16000 else 32
        self._sr_arr = np.array(sampling_rate, dtype=np.int64)
        self.reset_states()

    def reset_states(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, self._context_size), dtype=np.float32)
        self.triggered = False
        self.temp_end = 0
        self.current_sample = 0
        self.last_speech_end = 0

    def __call__(self, frame: np.ndarray, return_seconds: bool = False) -> dict[str, int | float] | None:
        del return_seconds  # Caller passes return_seconds=False
        x = np.asarray(frame, dtype=np.float32).reshape(1, -1)
        window_size_samples = x.shape[1]
        self.current_sample += window_size_samples

        model_input = np.concatenate([self._context, x], axis=1)
        ort_inputs = {
            "input": model_input,
            "state": self._state,
            "sr": self._sr_arr,
        }
        out, next_state = self._session.run(None, ort_inputs)
        self._state = next_state
        self._context = model_input[:, -self._context_size :]
        speech_prob = float(np.asarray(out).reshape(-1)[0])

        if (speech_prob >= self.threshold) and self.temp_end:
            self.temp_end = 0

        if (speech_prob >= self.threshold) and not self.triggered:
            self.triggered = True
            speech_start = max(
                self.last_speech_end,
                self.current_sample - self.speech_pad_samples - window_size_samples,
            )
            return {"start": int(speech_start)}

        if (speech_prob < self.neg_threshold) and self.triggered:
            if not self.temp_end:
                self.temp_end = self.current_sample
            if self.current_sample - self.temp_end < self.min_silence_samples:
                return None
            speech_end = self.temp_end + self.speech_pad_samples - window_size_samples
            self.temp_end = 0
            self.triggered = False
            self.last_speech_end = speech_end
            return {"end": int(speech_end)}

        return None


@dataclass(frozen=True)
class VadEvent:
    """Event emitted by the streaming VAD segmenter."""

    kind: str  # "speech_start" | "speech_end"
    audio_f32: np.ndarray | None = None
    silence_ms: int = 0


class SileroVadSegmenter:
    """Detects speech onset and trailing pause using Silero VAD ONNX."""

    def __init__(
        self,
        threshold: float = 0.55,
        min_silence_duration_ms: int = 450,
        speech_pad_ms: int = 200,
        max_utterance_seconds: float = 15.0,
        min_utterance_ms: int = 320,
        normal_rms_threshold: float = 0.008,
        echo_guard_rms_threshold: float = 0.05,
        echo_guard_min_frames: int = 3,
    ) -> None:
        self._threshold = threshold
        self._min_silence_ms = min_silence_duration_ms
        self._speech_pad_ms = speech_pad_ms
        self._max_samples = int(max_utterance_seconds * SAMPLE_RATE)
        self._min_samples = int((min_utterance_ms / 1000.0) * SAMPLE_RATE)
        self._normal_rms_threshold = normal_rms_threshold
        self._echo_guard_rms_threshold = echo_guard_rms_threshold
        self._echo_guard_min_frames = echo_guard_min_frames

        self._model = None
        self._iterator = None
        self._echo_guard = False
        self._loud_frames_during_echo = 0

        self._pending = np.empty(0, dtype=np.float32)
        pre_roll_chunks = max(1, speech_pad_ms // 32)
        self._pre_roll: deque[np.ndarray] = deque(maxlen=pre_roll_chunks)
        self._speech_chunks: list[np.ndarray] = []
        self._speech_samples = 0
        self._in_speech = False

    def set_echo_guard(self, active: bool) -> None:
        """Raise speech onset energy threshold while assistant audio is playing."""
        next_state = bool(active)
        if next_state == self._echo_guard:
            return
        self._echo_guard = next_state
        self._loud_frames_during_echo = 0
        if not next_state and not self._in_speech:
            # Clear pre-roll tail buffered during speaker playback so echo isn't prepended.
            self._pre_roll.clear()
            if self._iterator is not None:
                self._iterator.reset_states()

    def warmup(self) -> None:
        """Load the Silero VAD ONNX model and iterator eagerly."""
        if self._iterator is None:
            logger.info(
                "Loading Silero VAD (onnx=True, torch=False, threshold=%.2f, min_silence_ms=%d)",
                self._threshold,
                self._min_silence_ms,
            )
            session = _get_ort_session()
            self._model = session
            self._iterator = _SileroOnnxIterator(
                session,
                threshold=self._threshold,
                sampling_rate=SAMPLE_RATE,
                min_silence_duration_ms=self._min_silence_ms,
                speech_pad_ms=self._speech_pad_ms,
            )

    def reset(self) -> None:
        """Reset streaming state between turns or client disconnects."""
        self._pending = np.empty(0, dtype=np.float32)
        self._pre_roll.clear()
        self._speech_chunks.clear()
        self._speech_samples = 0
        self._in_speech = False
        self._loud_frames_during_echo = 0
        if self._iterator is not None:
            self._iterator.reset_states()

    def flush(self) -> VadEvent | None:
        """Force-emit any buffered speech (e.g. when client triggers manual stop)."""
        if not self._in_speech or not self._speech_chunks:
            self.reset()
            return None
        audio = np.concatenate(self._speech_chunks)
        self.reset()
        if len(audio) < self._min_samples:
            return None
        return VadEvent(kind="speech_end", audio_f32=audio, silence_ms=0)

    def push_pcm16(self, pcm16_bytes: bytes) -> list[VadEvent]:
        """Ingest raw 16 kHz mono signed 16-bit PCM bytes and return any VAD events."""
        self.warmup()
        assert self._iterator is not None

        if not pcm16_bytes:
            return []

        pcm_i16 = np.frombuffer(pcm16_bytes, dtype=np.int16)
        chunk_f32 = pcm_i16.astype(np.float32) / 32768.0
        self._pending = np.concatenate([self._pending, chunk_f32])

        events: list[VadEvent] = []
        offset = 0
        total = len(self._pending)

        while offset + WINDOW_SAMPLES <= total:
            frame = self._pending[offset : offset + WINDOW_SAMPLES]
            offset += WINDOW_SAMPLES

            frame_rms = float(np.sqrt(np.mean(frame * frame)))

            # While assistant audio is playing from speakers, ignore low-energy bleed/echo.
            # Only sustained high-energy close-mic speech (3 frames = ~96ms) triggers barge-in.
            if self._echo_guard and not self._in_speech:
                if frame_rms < self._echo_guard_rms_threshold:
                    self._loud_frames_during_echo = 0
                    continue
                self._loud_frames_during_echo += 1
                if self._loud_frames_during_echo < self._echo_guard_min_frames:
                    self._pre_roll.append(frame.copy())
                    continue

            result = self._iterator(frame.copy(), return_seconds=False)

            if result and "start" in result and not self._in_speech:
                min_rms = (
                    self._echo_guard_rms_threshold
                    if self._echo_guard
                    else self._normal_rms_threshold
                )
                if frame_rms < min_rms:
                    self._iterator.reset_states()
                    continue
                self._in_speech = True
                self._speech_chunks = list(self._pre_roll)
                self._speech_samples = sum(len(c) for c in self._speech_chunks)
                events.append(VadEvent(kind="speech_start"))
            elif (
                self._echo_guard
                and not self._in_speech
                and self._loud_frames_during_echo >= self._echo_guard_min_frames
                and getattr(self._iterator, "triggered", False)
            ):
                # VADIterator already opened earlier during pre-roll; emit onset now
                # once sustained high-energy speech confirms barge-in.
                self._in_speech = True
                self._speech_chunks = list(self._pre_roll)
                self._speech_samples = sum(len(c) for c in self._speech_chunks)
                events.append(VadEvent(kind="speech_start"))

            if self._in_speech:
                self._speech_chunks.append(frame.copy())
                self._speech_samples += len(frame)

                hit_silence_end = bool(result and "end" in result)
                hit_max_len = self._speech_samples >= self._max_samples
                if hit_silence_end or hit_max_len:
                    audio = np.concatenate(self._speech_chunks)
                    self._in_speech = False
                    self._speech_chunks.clear()
                    self._speech_samples = 0
                    self._pre_roll.clear()
                    self._loud_frames_during_echo = 0
                    if hit_max_len:
                        self._iterator.reset_states()
                    utterance_rms = float(np.sqrt(np.mean(audio * audio)))
                    if len(audio) >= self._min_samples and utterance_rms >= self._normal_rms_threshold:
                        events.append(
                            VadEvent(
                                kind="speech_end",
                                audio_f32=audio,
                                silence_ms=self._min_silence_ms if hit_silence_end else 0,
                            )
                        )
            else:
                self._pre_roll.append(frame.copy())

        self._pending = self._pending[offset:].copy()
        return events
