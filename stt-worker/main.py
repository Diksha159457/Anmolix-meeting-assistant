"""FastAPI + WebSocket sidecar running Silero VAD and CPU INT8 faster-whisper."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from stt_providers import SttProvider, build_stt_provider
from vad import SAMPLE_RATE, SileroVadSegmenter

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [stt-worker] %(levelname)s %(message)s",
)
logger = logging.getLogger("stt-worker")

_stt_provider: SttProvider = build_stt_provider()
_warmup_task: asyncio.Task[None] | None = None
_warmup_ready = False


async def _warmup_models() -> None:
    """Warm up Silero VAD and Whisper models in the background after port binding."""
    global _warmup_ready
    try:
        vad = SileroVadSegmenter()
        await asyncio.to_thread(vad.warmup)
        await asyncio.to_thread(_stt_provider.warmup)
        _warmup_ready = True
        logger.info("STT worker ready (provider=%s)", _stt_provider.name)
    except Exception:
        logger.exception("Background STT warmup failed")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Yield immediately so Render sees $PORT open, while models warm in background."""
    global _warmup_task
    _warmup_task = asyncio.create_task(_warmup_models())
    yield
    if _warmup_task and not _warmup_task.done():
        _warmup_task.cancel()


app = FastAPI(title="Anmolix STT & VAD Worker", version="0.1.0", lifespan=lifespan)


@app.get("/")
@app.head("/")
@app.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "ready": str(_warmup_ready).lower(),
        "provider": _stt_provider.name,
        "sample_rate": str(SAMPLE_RATE),
    }


@app.websocket("/ws/stt")
async def stt_websocket(websocket: WebSocket) -> None:
    await websocket.accept()
    if _warmup_task and not _warmup_task.done():
        await _warmup_task
    threshold = float(os.getenv("VAD_THRESHOLD", "0.5"))
    min_silence_ms = int(os.getenv("VAD_MIN_SILENCE_MS", "450"))
    segmenter = SileroVadSegmenter(
        threshold=threshold,
        min_silence_duration_ms=min_silence_ms,
    )
    await asyncio.to_thread(segmenter.warmup)

    language_hint: str | None = os.getenv("STT_DEFAULT_LANGUAGE") or None
    if language_hint == "auto":
        language_hint = None

    logger.info("Client connected to /ws/stt (vad_silence_ms=%d)", min_silence_ms)

    async def handle_speech_end(audio_f32, silence_ms: int) -> None:
        t0_epoch_ms = int(time.time() * 1000)
        t0_perf = time.perf_counter()
        await websocket.send_json(
            {
                "type": "speech_end",
                "t0_speech_end_epoch_ms": t0_epoch_ms,
                "vad_silence_ms": silence_ms,
            }
        )
        result = await asyncio.to_thread(
            _stt_provider.transcribe,
            audio_f32,
            SAMPLE_RATE,
            language_hint,
        )
        t1_epoch_ms = int(time.time() * 1000)
        stt_ms = (time.perf_counter() - t0_perf) * 1000.0
        await websocket.send_json(
            {
                "type": "transcript_final",
                "text": result.text,
                "language": result.language,
                "language_probability": result.language_probability,
                "audio_duration_ms": result.duration_ms,
                "vad_silence_ms": silence_ms,
                "t0_speech_end_epoch_ms": t0_epoch_ms,
                "t1_stt_done_epoch_ms": t1_epoch_ms,
                "stt_ms": round(stt_ms, 2),
            }
        )

    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break

            raw_bytes = message.get("bytes")
            if raw_bytes is not None:
                events = segmenter.push_pcm16(raw_bytes)
                for ev in events:
                    if ev.kind == "speech_start":
                        await websocket.send_json(
                            {
                                "type": "speech_start",
                                "ts_epoch_ms": int(time.time() * 1000),
                                "echo_guard_active": segmenter._echo_guard,
                            }
                        )
                    elif ev.kind == "speech_end" and ev.audio_f32 is not None:
                        await handle_speech_end(ev.audio_f32, ev.silence_ms)
                continue

            raw_text = message.get("text")
            if raw_text is not None:
                try:
                    cmd = json.loads(raw_text)
                except json.JSONDecodeError:
                    continue
                msg_type = cmd.get("type")
                if msg_type == "reset":
                    segmenter.reset()
                elif msg_type == "echo_guard":
                    segmenter.set_echo_guard(bool(cmd.get("active", False)))
                elif msg_type == "config":
                    lang = cmd.get("language")
                    language_hint = lang if lang in {"en", "hi"} else None
                elif msg_type == "flush":
                    ev = segmenter.flush()
                    if ev and ev.audio_f32 is not None:
                        await handle_speech_end(ev.audio_f32, ev.silence_ms)
    except WebSocketDisconnect:
        logger.info("Client disconnected from /ws/stt")
    except Exception:
        logger.exception("Unhandled error in /ws/stt")
        try:
            await websocket.close(code=1011)
        except Exception:
            pass
