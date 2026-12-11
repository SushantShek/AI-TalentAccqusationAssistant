"""ElevenLabs Flash v2.5 streaming TTS over HTTP (PCM16, 24 kHz).

Uses ``POST /v1/text-to-speech/{voice}/stream?output_format=pcm_24000`` streamed with
httpx; Flash v2.5 returns the first audio bytes in well under 200 ms, which fits the
latency budget without the input-streaming WebSocket protocol. Import-safe without a key.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

import httpx

from interview_agent.providers.base import TTSProvider

log = logging.getLogger(__name__)

ELEVENLABS_BASE_URL = "https://api.elevenlabs.io/v1"
DEFAULT_VOICE_ID = "21m00Tcm4TlvDq8ikWAM"  # "Rachel", the public default voice


class ElevenLabsTTS(TTSProvider):
    name = "elevenlabs"
    sample_rate = 24_000

    def __init__(
        self,
        api_key: str | None,
        *,
        model_id: str = "eleven_flash_v2_5",
        voice_id: str = DEFAULT_VOICE_ID,
        base_url: str = ELEVENLABS_BASE_URL,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._model_id = model_id
        self._voice_id = voice_id
        self._base_url = base_url.rstrip("/")
        self._http = http_client

    async def synthesize(
        self, text: str, *, voice: str | None = None, language: str = "en"
    ) -> AsyncIterator[bytes]:
        if not self._api_key:
            raise RuntimeError("ELEVENLABS_API_KEY is not set")
        if not text.strip():
            return
        url = f"{self._base_url}/text-to-speech/{voice or self._voice_id}/stream"
        body = {
            "text": text,
            "model_id": self._model_id,
            "language_code": language,
            "voice_settings": {"stability": 0.5, "similarity_boost": 0.75, "speed": 1.0},
        }
        headers = {"xi-api-key": self._api_key, "Content-Type": "application/json"}
        client = self._http or httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))
        try:
            async with client.stream(
                "POST",
                url,
                params={"output_format": f"pcm_{self.sample_rate}"},
                headers=headers,
                json=body,
            ) as resp:
                resp.raise_for_status()
                async for chunk in resp.aiter_bytes(chunk_size=4800):
                    if chunk:
                        yield chunk
        finally:
            if self._http is None:
                await client.aclose()
