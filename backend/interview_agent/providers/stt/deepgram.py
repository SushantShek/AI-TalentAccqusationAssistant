"""Deepgram Nova-3 streaming STT over WebSocket.

Audio (PCM16 mono at ``sample_rate``) is pumped to ``wss://api.deepgram.com/v1/listen`` and
``Results`` messages are mapped to :class:`STTEvent` with interim results and word
timestamps. The ``websockets`` package (a transitive dependency of ``uvicorn[standard]``)
is imported lazily so this module is import-safe without it and without an API key;
``stream`` raises a clear error if either is missing.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlencode

from interview_agent.providers.base import STTEvent, STTProvider, STTWord

log = logging.getLogger(__name__)

DEEPGRAM_WS_URL = "wss://api.deepgram.com/v1/listen"
KEEPALIVE_INTERVAL_S = 5.0


def parse_deepgram_message(payload: dict[str, Any], *, language: str) -> STTEvent | None:
    """Map one Deepgram ``Results`` message to an STTEvent; None for other/empty messages."""
    if payload.get("type") != "Results":
        return None
    alternatives = (payload.get("channel") or {}).get("alternatives") or []
    if not alternatives:
        return None
    alt = alternatives[0]
    text = (alt.get("transcript") or "").strip()
    if not text:
        return None
    start_s = float(payload.get("start") or 0.0)
    duration_s = float(payload.get("duration") or 0.0)
    words = [
        STTWord(
            word=w.get("punctuated_word") or w.get("word") or "",
            start_ms=int(float(w.get("start", 0.0)) * 1000),
            end_ms=int(float(w.get("end", 0.0)) * 1000),
            confidence=w.get("confidence"),
        )
        for w in alt.get("words") or []
    ]
    return STTEvent(
        text=text,
        is_final=bool(payload.get("is_final")),
        start_ms=int(start_s * 1000),
        end_ms=int((start_s + duration_s) * 1000),
        confidence=alt.get("confidence"),
        words=words,
        language=language,
    )


async def _ws_connect(url: str, headers: dict[str, str]) -> Any:
    """Open a websocket with either the modern or the legacy ``websockets`` API."""
    try:
        from websockets.asyncio.client import connect as ws_connect

        return await ws_connect(url, additional_headers=headers, max_size=None)
    except ImportError:  # pragma: no cover - older websockets
        from websockets import connect as legacy_connect

        return await legacy_connect(url, extra_headers=headers, max_size=None)


class DeepgramSTT(STTProvider):
    name = "deepgram"

    def __init__(
        self,
        api_key: str | None,
        *,
        model: str = "nova-3",
        endpointing_ms: int = 300,
        url: str = DEEPGRAM_WS_URL,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._endpointing_ms = endpointing_ms
        self._url = url

    def _build_url(self, *, sample_rate: int, language: str) -> str:
        params = {
            "model": self._model,
            "encoding": "linear16",
            "sample_rate": str(sample_rate),
            "channels": "1",
            "interim_results": "true",
            "punctuate": "true",
            "smart_format": "true",
            "language": language,
            "endpointing": str(self._endpointing_ms),
            "vad_events": "false",
        }
        return f"{self._url}?{urlencode(params)}"

    async def stream(
        self, audio: AsyncIterator[bytes], *, sample_rate: int, language: str
    ) -> AsyncIterator[STTEvent]:
        if not self._api_key:
            raise RuntimeError("DEEPGRAM_API_KEY is not set")
        ws = await _ws_connect(
            self._build_url(sample_rate=sample_rate, language=language),
            {"Authorization": f"Token {self._api_key}"},
        )
        queue: asyncio.Queue[STTEvent | None] = asyncio.Queue()

        async def pump_audio() -> None:
            try:
                async for chunk in audio:
                    if chunk:
                        await ws.send(chunk)
            finally:
                with contextlib.suppress(Exception):
                    await ws.send(json.dumps({"type": "CloseStream"}))

        async def keepalive() -> None:
            while True:
                await asyncio.sleep(KEEPALIVE_INTERVAL_S)
                with contextlib.suppress(Exception):
                    await ws.send(json.dumps({"type": "KeepAlive"}))

        async def receive() -> None:
            try:
                async for raw in ws:
                    try:
                        payload = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    if payload.get("type") == "Error":
                        log.warning("deepgram error: %s", payload.get("description", "unknown"))
                        continue
                    event = parse_deepgram_message(payload, language=language)
                    if event is not None:
                        await queue.put(event)
            finally:
                await queue.put(None)

        tasks = [
            asyncio.create_task(pump_audio(), name="deepgram-send"),
            asyncio.create_task(keepalive(), name="deepgram-keepalive"),
            asyncio.create_task(receive(), name="deepgram-recv"),
        ]
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield event
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(BaseException):
                    await task
            with contextlib.suppress(Exception):
                await ws.close()
