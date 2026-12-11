"""Mock STT: treats each incoming audio chunk as UTF-8 text (used by text-mode tests)."""

from __future__ import annotations

from collections.abc import AsyncIterator

from interview_agent.providers.base import STTEvent, STTProvider


class MockSTT(STTProvider):
    name = "mock"

    async def stream(
        self, audio: AsyncIterator[bytes], *, sample_rate: int, language: str
    ) -> AsyncIterator[STTEvent]:
        clock = 0
        async for chunk in audio:
            text = chunk.decode("utf-8", errors="ignore").strip()
            if not text:
                continue
            duration = max(500, len(text) * 60)
            yield STTEvent(
                text=text,
                is_final=False,
                start_ms=clock,
                end_ms=clock + duration // 2,
                language=language,
            )
            yield STTEvent(
                text=text,
                is_final=True,
                start_ms=clock,
                end_ms=clock + duration,
                confidence=0.95,
                language=language,
            )
            clock += duration
