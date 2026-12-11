"""Providers that buffer a whole utterance must say so, or the voice pipeline keeps one stream
open for the whole call and never gets a transcript (the pipeline reads ``utterance_mode``)."""

from interview_agent.providers.stt.whisper_local import WhisperLocalSTT
from interview_agent.providers.windows_speech import WindowsSpeechSTT


def test_buffering_providers_are_utterance_mode() -> None:
    assert WhisperLocalSTT.utterance_mode is True
    assert WindowsSpeechSTT.utterance_mode is True
