"""Mock TTS: yields silence sized to the text so timing code can run without a vendor."""

from __future__ import annotations

from collections.abc import AsyncIterator

from interview_agent.providers.base import TTSProvider


class MockTTS(TTSProvider):
    name = "mock"
    sample_rate = 24000

    async def synthesize(
        self, text: str, *, voice: str | None = None, language: str = "en"
    ) -> AsyncIterator[bytes]:
        # ~60 ms of audio per character at a brisk speaking rate, in 20 ms frames.
        total_ms = max(200, len(text) * 60)
        frame = b"\x00\x00" * (self.sample_rate // 50)
        for _ in range(total_ms // 20):
            yield frame
