"""Every agent/provider module imports without the voice/vision/local-speech extras."""

from __future__ import annotations

import importlib
import sys

import pytest

MODULES = [
    "interview_agent.agent.main",
    "interview_agent.agent.session",
    "interview_agent.agent.pipeline",
    "interview_agent.agent.text_mode",
    "interview_agent.agent.id_check",
    "interview_agent.agent.api_client",
    "interview_agent.agent.recording",
    "interview_agent.agent.redis_checkpoint",
    "interview_agent.agent.frames",
    "interview_agent.integrity.face_monitor",
    "interview_agent.integrity.audio_anomaly",
    "interview_agent.integrity.collector",
    "interview_agent.providers.stt.deepgram",
    "interview_agent.providers.stt.whisper_local",
    "interview_agent.providers.tts.cartesia",
    "interview_agent.providers.tts.elevenlabs",
    "interview_agent.providers.tts.piper_local",
    "interview_agent.providers.idv.persona",
    "interview_agent.providers.idv.onfido",
    "interview_agent.providers.idv.inhouse",
    "interview_agent.providers.idv.fallback",
    "interview_agent.providers.face.mediapipe",
]


@pytest.mark.parametrize("name", MODULES)
def test_module_imports(name):
    assert importlib.import_module(name) is not None


def test_registry_builds_every_real_adapter_without_keys():
    from interview_agent.config import Settings
    from interview_agent.providers import registry

    for stt in ("deepgram", "whisper_local"):
        assert registry.build_stt(Settings(_env_file=None, stt_provider=stt)).name == stt
    for tts in ("cartesia", "elevenlabs", "piper_local"):
        assert registry.build_tts(Settings(_env_file=None, tts_provider=tts)).name == tts
    for idv in ("persona", "onfido", "inhouse_facematch"):
        assert registry.build_idv(Settings(_env_file=None, idv_provider=idv)).name == idv
    combo = registry.build_idv(
        Settings(_env_file=None, idv_provider="persona", idv_fallback_provider="inhouse_facematch")
    )
    assert combo.name == "persona+inhouse_facematch"
    assert (
        registry.build_face_detector(
            Settings(_env_file=None, face_detection_provider="mediapipe")
        ).name
        == "mediapipe"
    )


def test_text_mode_detection():
    from interview_agent.agent.main import is_text_mode
    from interview_agent.config import Settings

    assert is_text_mode(Settings(_env_file=None))
    assert is_text_mode(Settings(_env_file=None, stt_provider="deepgram", tts_provider="mock"))
    assert not is_text_mode(
        Settings(_env_file=None, stt_provider="deepgram", tts_provider="cartesia")
    )


def test_main_without_livekit_explains(monkeypatch, capsys):
    import interview_agent.agent.main as main

    monkeypatch.setitem(sys.modules, "livekit.agents", None)
    monkeypatch.setitem(sys.modules, "livekit", None)
    with pytest.raises(SystemExit) as exc:
        main.main()
    assert exc.value.code == 2
    assert "uv sync --extra voice" in capsys.readouterr().err


@pytest.mark.asyncio
async def test_livekit_adapters_bridge_our_providers(interview_id):
    pytest.importorskip("livekit.agents")
    from livekit import rtc

    from interview_agent.agent.pipeline import ProviderSTTAdapter, ProviderTTSAdapter
    from interview_agent.providers.stt.mock import MockSTT
    from interview_agent.providers.tts.mock import MockTTS

    tts = ProviderTTSAdapter(MockTTS(), language="en")
    assert tts.sample_rate == 24000 and tts.num_channels == 1
    stream = tts.synthesize("Hello there.")
    frame = await stream.collect()
    assert frame.sample_rate == 24000 and frame.samples_per_channel > 0
    await stream.aclose()

    stt = ProviderSTTAdapter(MockSTT(), language="en", streaming=False)
    text = b"typed answer"
    audio = rtc.AudioFrame(
        data=text + b"\x00" * (len(text) % 2),
        sample_rate=16000,
        num_channels=1,
        samples_per_channel=(len(text) + 1) // 2,
    )
    event = await stt.recognize(audio)
    assert event.alternatives[0].text == "typed answer"
