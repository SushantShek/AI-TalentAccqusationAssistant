"""Local STT with faster-whisper (``local-speech`` extra).

The adapter buffers the whole utterance it is handed (the voice pipeline opens one
``stream`` per VAD segment) and transcribes it when the audio iterator ends, so there are
no interim results: it yields one final :class:`STTEvent` with word timestamps. Audio is
resampled to 16 kHz with linear interpolation when needed. ``faster_whisper`` is imported
lazily on first use, so the module imports without the extra installed.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import numpy as np

from interview_agent.providers.base import STTEvent, STTProvider, STTWord

log = logging.getLogger(__name__)

WHISPER_SAMPLE_RATE = 16_000


def resample_linear(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate or samples.size == 0:
        return samples
    duration = samples.size / src_rate
    n_out = max(1, round(duration * dst_rate))
    src_t = np.linspace(0.0, duration, samples.size, endpoint=False)
    dst_t = np.linspace(0.0, duration, n_out, endpoint=False)
    return np.interp(dst_t, src_t, samples).astype(np.float32)


class WhisperLocalSTT(STTProvider):
    name = "whisper_local"
    # Transcribes one finished utterance at a time: the voice pipeline cuts the mic audio into
    # utterances with VAD instead of holding a long-lived stream open.
    utterance_mode = True

    def __init__(
        self,
        *,
        model_size: str | None = None,
        device: str = "cpu",
        compute_type: str = "int8",
        beam_size: int = 1,
    ) -> None:
        # A model name ("base") is fetched from Hugging Face on first use. A folder path holding
        # the converted model (model.bin, config.json, tokenizer.json, vocabulary.*) is loaded
        # offline: set WHISPER_MODEL to it when Hugging Face is blocked.
        self._model_size = model_size or os.environ.get("WHISPER_MODEL", "base")
        self._device = device
        self._compute_type = compute_type
        self._beam_size = beam_size
        self._model: Any | None = None
        self._lock = asyncio.Lock()

    async def _load(self) -> Any:
        if self._model is not None:
            return self._model
        async with self._lock:
            if self._model is None:
                try:
                    from faster_whisper import WhisperModel
                except ImportError as exc:  # pragma: no cover - depends on the extra
                    raise RuntimeError(
                        "faster-whisper is not installed; run `uv sync --extra local-speech`"
                    ) from exc
                self._model = await asyncio.to_thread(
                    WhisperModel,
                    os.path.expanduser(self._model_size),
                    device=self._device,
                    compute_type=self._compute_type,
                    local_files_only=Path(os.path.expanduser(self._model_size)).is_dir(),
                )
        return self._model

    async def stream(
        self, audio: AsyncIterator[bytes], *, sample_rate: int, language: str
    ) -> AsyncIterator[STTEvent]:
        buffer = bytearray()
        async for chunk in audio:
            buffer.extend(chunk)
        if len(buffer) < 2:
            return
        if len(buffer) % 2:
            del buffer[-1]
        samples = np.frombuffer(bytes(buffer), dtype="<i2").astype(np.float32) / 32768.0
        samples = resample_linear(samples, sample_rate, WHISPER_SAMPLE_RATE)
        model = await self._load()

        def _transcribe() -> list[Any]:
            segments, _info = model.transcribe(
                samples,
                language=language or None,
                beam_size=self._beam_size,
                word_timestamps=True,
                vad_filter=False,
            )
            return list(segments)

        segments = await asyncio.to_thread(_transcribe)
        words: list[STTWord] = []
        texts: list[str] = []
        for seg in segments:
            texts.append((seg.text or "").strip())
            for w in getattr(seg, "words", None) or []:
                words.append(
                    STTWord(
                        word=w.word.strip(),
                        start_ms=int(w.start * 1000),
                        end_ms=int(w.end * 1000),
                        confidence=getattr(w, "probability", None),
                    )
                )
        text = " ".join(t for t in texts if t)
        if not text:
            return
        end_ms = int(samples.size / WHISPER_SAMPLE_RATE * 1000)
        probs = [w.confidence for w in words if w.confidence is not None]
        yield STTEvent(
            text=text,
            is_final=True,
            start_ms=0,
            end_ms=end_ms,
            confidence=float(sum(probs) / len(probs)) if probs else None,
            words=words,
            language=language,
        )
