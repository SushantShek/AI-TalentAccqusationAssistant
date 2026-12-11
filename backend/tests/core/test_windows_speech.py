"""Windows built-in speech: speak a sentence with SAPI, then recognize it again."""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator

import pytest

from interview_agent.providers.windows_speech import (
    STT_SAMPLE_RATE,
    WindowsSapiTTS,
    WindowsSpeechSTT,
    _resample,
)

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows speech only")


async def _audio(pcm: bytes) -> AsyncIterator[bytes]:
    yield pcm


@pytest.mark.asyncio
async def test_sapi_speaks_and_the_windows_recognizer_hears_it_back() -> None:
    tts = WindowsSapiTTS()
    pcm = b"".join(
        [c async for c in tts.synthesize("The quick brown fox jumps over the lazy dog.")]
    )
    assert len(pcm) > tts.sample_rate  # more than half a second of 16-bit audio
    pcm16k = _resample(pcm, tts.sample_rate, STT_SAMPLE_RATE)
    events = [
        e
        async for e in WindowsSpeechSTT().stream(
            _audio(pcm16k), sample_rate=STT_SAMPLE_RATE, language="en"
        )
    ]
    assert events and events[0].is_final
    heard = events[0].text.lower()
    assert "fox" in heard and "dog" in heard


@pytest.mark.asyncio
async def test_empty_text_and_silence_produce_nothing() -> None:
    assert [c async for c in WindowsSapiTTS().synthesize("   ")] == []
    silence = bytes(STT_SAMPLE_RATE * 2)  # one second of zeros
    events = [
        e
        async for e in WindowsSpeechSTT().stream(
            _audio(silence), sample_rate=STT_SAMPLE_RATE, language="en"
        )
    ]
    assert events == []
