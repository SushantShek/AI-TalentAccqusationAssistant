from __future__ import annotations

import numpy as np
import pytest

from interview_agent.providers.stt.deepgram import DeepgramSTT, parse_deepgram_message
from interview_agent.providers.stt.whisper_local import WhisperLocalSTT, resample_linear
from interview_agent.providers.tts.cartesia import CartesiaTTS
from interview_agent.providers.tts.elevenlabs import ElevenLabsTTS
from interview_agent.providers.tts.piper_local import PiperLocalTTS, resample_pcm16


def test_parse_deepgram_results():
    msg = {
        "type": "Results",
        "start": 1.5,
        "duration": 0.8,
        "is_final": True,
        "channel": {
            "alternatives": [
                {
                    "transcript": "hello there",
                    "confidence": 0.97,
                    "words": [
                        {
                            "word": "hello",
                            "punctuated_word": "Hello",
                            "start": 1.5,
                            "end": 1.9,
                            "confidence": 0.99,
                        },
                        {"word": "there", "start": 1.95, "end": 2.3, "confidence": 0.95},
                    ],
                }
            ]
        },
    }
    event = parse_deepgram_message(msg, language="en")
    assert event is not None and event.is_final and event.text == "hello there"
    assert (event.start_ms, event.end_ms) == (1500, 2300)
    assert [w.word for w in event.words] == ["Hello", "there"]
    assert event.words[0].start_ms == 1500 and event.confidence == 0.97
    assert parse_deepgram_message({"type": "Metadata"}, language="en") is None
    assert (
        parse_deepgram_message(
            {"type": "Results", "channel": {"alternatives": [{"transcript": ""}]}}, language="en"
        )
        is None
    )


def test_deepgram_url_and_missing_key():
    stt = DeepgramSTT(None)
    url = stt._build_url(sample_rate=16000, language="en")
    assert url.startswith("wss://api.deepgram.com/v1/listen?")
    assert "model=nova-3" in url and "interim_results=true" in url and "sample_rate=16000" in url


@pytest.mark.asyncio
async def test_adapters_require_keys_and_are_import_safe():
    async def audio():
        yield b"\x00\x00" * 160

    with pytest.raises(RuntimeError, match="DEEPGRAM_API_KEY"):
        async for _ in DeepgramSTT(None).stream(audio(), sample_rate=16000, language="en"):
            pass
    with pytest.raises(RuntimeError, match="CARTESIA_API_KEY"):
        async for _ in CartesiaTTS(None).synthesize("hi"):
            pass
    with pytest.raises(RuntimeError, match="ELEVENLABS_API_KEY"):
        async for _ in ElevenLabsTTS(None).synthesize("hi"):
            pass
    assert [c async for c in CartesiaTTS("k").synthesize("   ")] == []
    assert WhisperLocalSTT().name == "whisper_local"
    assert PiperLocalTTS().sample_rate == 24000


def test_resamplers():
    samples = np.sin(np.linspace(0, 10, 48000)).astype(np.float32)
    out = resample_linear(samples, 48000, 16000)
    assert abs(len(out) - 16000) <= 1
    pcm = (np.sin(np.linspace(0, 10, 22050)) * 10000).astype("<i2").tobytes()
    assert len(resample_pcm16(pcm, 22050, 24000)) // 2 == 24000
    assert resample_pcm16(pcm, 24000, 24000) is pcm
