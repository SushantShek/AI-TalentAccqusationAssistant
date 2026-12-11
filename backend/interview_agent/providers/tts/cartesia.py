"""Cartesia Sonic streaming TTS (PCM16, 24 kHz).

Primary path is the WebSocket endpoint (lowest time-to-first-byte); when ``websockets``
is not importable it falls back to the HTTP ``/tts/bytes`` endpoint streamed with httpx,
which costs one extra round trip per sentence but needs no extra dependency. Imports of
``websockets`` are lazy so the module is import-safe without a key.
"""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx

from interview_agent.providers.base import TTSProvider

log = logging.getLogger(__name__)

CARTESIA_WS_URL = "wss://api.cartesia.ai/tts/websocket"
CARTESIA_HTTP_URL = "https://api.cartesia.ai/tts/bytes"
CARTESIA_VERSION = "2025-04-16"
# Cartesia's public example voice ("Barbershop Man"); override per deployment.
DEFAULT_VOICE_ID = "a0e99841-438c-4a64-b679-ae501e7d6091"


async def _ws_connect(url: str, headers: dict[str, str]) -> Any:
    try:
        from websockets.asyncio.client import connect as ws_connect

        return await ws_connect(url, additional_headers=headers, max_size=None)
    except ImportError:  # pragma: no cover - older websockets
        from websockets import connect as legacy_connect

        return await legacy_connect(url, extra_headers=headers, max_size=None)


class CartesiaTTS(TTSProvider):
    name = "cartesia"
    sample_rate = 24_000

    def __init__(
        self,
        api_key: str | None,
        *,
        model_id: str = "sonic-2",
        voice_id: str = DEFAULT_VOICE_ID,
        use_websocket: bool = True,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._model_id = model_id
        self._voice_id = voice_id
        self._use_websocket = use_websocket
        self._http = http_client

    def _request_body(self, text: str, *, voice: str | None, language: str) -> dict[str, Any]:
        return {
            "model_id": self._model_id,
            "transcript": text,
            "voice": {"mode": "id", "id": voice or self._voice_id},
            "output_format": {
                "container": "raw",
                "encoding": "pcm_s16le",
                "sample_rate": self.sample_rate,
            },
            "language": language,
        }

    async def synthesize(
        self, text: str, *, voice: str | None = None, language: str = "en"
    ) -> AsyncIterator[bytes]:
        if not self._api_key:
            raise RuntimeError("CARTESIA_API_KEY is not set")
        if not text.strip():
            return
        if self._use_websocket:
            try:
                async for chunk in self._synthesize_ws(text, voice=voice, language=language):
                    yield chunk
                return
            except ImportError:
                log.info("websockets unavailable; using Cartesia HTTP streaming")
        async for chunk in self._synthesize_http(text, voice=voice, language=language):
            yield chunk

    async def _synthesize_ws(
        self, text: str, *, voice: str | None, language: str
    ) -> AsyncIterator[bytes]:
        url = f"{CARTESIA_WS_URL}?api_key={self._api_key}&cartesia_version={CARTESIA_VERSION}"
        ws = await _ws_connect(url, {})
        context_id = uuid.uuid4().hex
        try:
            body = self._request_body(text, voice=voice, language=language)
            body["context_id"] = context_id
            body["continue"] = False
            await ws.send(json.dumps(body))
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                kind = msg.get("type")
                if kind == "chunk" and msg.get("data"):
                    yield base64.b64decode(msg["data"])
                elif kind == "error":
                    raise RuntimeError(f"cartesia error: {msg.get('error', 'unknown')}")
                if kind == "done" or msg.get("done"):
                    break
        finally:
            with contextlib.suppress(Exception):
                await ws.close()

    async def _synthesize_http(
        self, text: str, *, voice: str | None, language: str
    ) -> AsyncIterator[bytes]:
        headers = {
            "X-API-Key": self._api_key or "",
            "Cartesia-Version": CARTESIA_VERSION,
            "Content-Type": "application/json",
        }
        client = self._http or httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))
        try:
            async with client.stream(
                "POST",
                CARTESIA_HTTP_URL,
                headers=headers,
                json=self._request_body(text, voice=voice, language=language),
            ) as resp:
                resp.raise_for_status()
                async for chunk in resp.aiter_bytes(chunk_size=4800):
                    if chunk:
                        yield chunk
        finally:
            if self._http is None:
                await client.aclose()
