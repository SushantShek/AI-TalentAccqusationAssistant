"""Local TTS with Piper (``local-speech`` extra).

``piper-tts`` is imported lazily. Both Piper APIs are supported: the older
``synthesize_stream_raw`` (yields PCM16 per sentence) and the 1.3+ ``synthesize`` (yields
``AudioChunk`` objects). Piper voices are usually 22.05 kHz; output is resampled to the
24 kHz the :class:`TTSProvider` contract promises. The model path comes from the
constructor or ``PIPER_MODEL_PATH``.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from typing import Any

import numpy as np

from interview_agent.providers.base import TTSProvider

log = logging.getLogger(__name__)

DEFAULT_MODEL_PATH = "~/.local/share/piper/en_US-lessac-medium.onnx"


def resample_pcm16(pcm: bytes, src_rate: int, dst_rate: int) -> bytes:
    if src_rate == dst_rate or len(pcm) < 4:
        return pcm
    if len(pcm) % 2:
        pcm = pcm[:-1]
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
    duration = samples.size / src_rate
    n_out = max(1, round(duration * dst_rate))
    src_t = np.linspace(0.0, duration, samples.size, endpoint=False)
    dst_t = np.linspace(0.0, duration, n_out, endpoint=False)
    out = np.interp(dst_t, src_t, samples)
    return np.clip(np.round(out), -32768, 32767).astype("<i2").tobytes()


class PiperLocalTTS(TTSProvider):
    name = "piper_local"
    sample_rate = 24_000

    def __init__(self, *, model_path: str | None = None) -> None:
        self._model_path = Path(
            os.path.expanduser(model_path or os.environ.get("PIPER_MODEL_PATH", DEFAULT_MODEL_PATH))
        )
        self._voice: Any | None = None
        self._voice_rate = 22_050
        self._lock = asyncio.Lock()

    async def _load(self) -> Any:
        if self._voice is not None:
            return self._voice
        async with self._lock:
            if self._voice is None:
                try:
                    from piper import PiperVoice
                except ImportError as exc:  # pragma: no cover - depends on the extra
                    raise RuntimeError(
                        "piper-tts is not installed; run `uv sync --extra local-speech`"
                    ) from exc
                if not self._model_path.exists():
                    raise RuntimeError(f"piper voice model not found at {self._model_path}")
                # Piper looks for "<model>.onnx.json"; a download saved as model.onnx plus
                # config.json works too.
                paired = Path(f"{self._model_path}.json")
                sibling = self._model_path.with_name("config.json")
                config_path = None if paired.exists() or not sibling.exists() else sibling
                self._voice = await asyncio.to_thread(
                    PiperVoice.load,
                    str(self._model_path),
                    str(config_path) if config_path else None,
                )
                config = getattr(self._voice, "config", None)
                self._voice_rate = int(getattr(config, "sample_rate", self._voice_rate))
        return self._voice

    def _iter_chunks(self, voice: Any, text: str) -> Iterable[bytes]:
        if hasattr(voice, "synthesize_stream_raw"):
            yield from voice.synthesize_stream_raw(text)
            return
        for chunk in voice.synthesize(text):
            data = getattr(chunk, "audio_int16_bytes", None)
            if data is None:
                arr = getattr(chunk, "audio_int16_array", None)
                data = arr.tobytes() if arr is not None else bytes(chunk)
            yield data

    async def synthesize(
        self, text: str, *, voice: str | None = None, language: str = "en"
    ) -> AsyncIterator[bytes]:
        if not text.strip():
            return
        piper_voice = await self._load()
        queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def produce() -> None:
            try:
                for chunk in self._iter_chunks(piper_voice, text):
                    loop.call_soon_threadsafe(
                        queue.put_nowait, resample_pcm16(chunk, self._voice_rate, self.sample_rate)
                    )
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        task = asyncio.create_task(asyncio.to_thread(produce))
        try:
            while True:
                chunk = await queue.get()
                if chunk is None:
                    break
                if chunk:
                    yield chunk
        finally:
            await task
