"""Build providers from settings. Imports are lazy so optional extras are not required."""

from __future__ import annotations

from functools import lru_cache

from interview_agent.config import Settings, get_settings
from interview_agent.providers.base import (
    FaceDetector,
    IdvProvider,
    LLMProvider,
    ObjectStore,
    STTProvider,
    TTSProvider,
    WorkflowRunner,
)


def build_llm(settings: Settings | None = None) -> LLMProvider:
    s = settings or get_settings()
    if s.llm_provider == "anthropic":
        from interview_agent.providers.llm.anthropic import AnthropicLLM

        return AnthropicLLM(api_key=s.anthropic_api_key)
    from interview_agent.providers.llm.mock import MockLLM

    return MockLLM()


def build_stt(settings: Settings | None = None) -> STTProvider:
    s = settings or get_settings()
    if s.stt_provider == "deepgram":
        from interview_agent.providers.stt.deepgram import DeepgramSTT

        return DeepgramSTT(api_key=s.deepgram_api_key)
    if s.stt_provider == "whisper_local":
        from interview_agent.providers.stt.whisper_local import WhisperLocalSTT

        return WhisperLocalSTT()
    if s.stt_provider == "windows_speech":
        from interview_agent.providers.windows_speech import WindowsSpeechSTT

        return WindowsSpeechSTT()
    from interview_agent.providers.stt.mock import MockSTT

    return MockSTT()


def build_tts(settings: Settings | None = None) -> TTSProvider:
    s = settings or get_settings()
    if s.tts_provider == "cartesia":
        from interview_agent.providers.tts.cartesia import CartesiaTTS

        return CartesiaTTS(api_key=s.cartesia_api_key)
    if s.tts_provider == "elevenlabs":
        from interview_agent.providers.tts.elevenlabs import ElevenLabsTTS

        return ElevenLabsTTS(api_key=s.elevenlabs_api_key)
    if s.tts_provider == "piper_local":
        from interview_agent.providers.tts.piper_local import PiperLocalTTS

        return PiperLocalTTS()
    if s.tts_provider == "windows_sapi":
        from interview_agent.providers.windows_speech import WindowsSapiTTS

        return WindowsSapiTTS()
    from interview_agent.providers.tts.mock import MockTTS

    return MockTTS()


def _build_idv_by_name(name: str, s: Settings) -> IdvProvider:
    if name == "persona":
        from interview_agent.providers.idv.persona import PersonaIdv

        return PersonaIdv(api_key=s.persona_api_key)
    if name == "onfido":
        from interview_agent.providers.idv.onfido import OnfidoIdv

        return OnfidoIdv(api_token=s.onfido_api_token)
    if name == "inhouse_facematch":
        from interview_agent.providers.idv.inhouse import InHouseFaceMatchIdv

        return InHouseFaceMatchIdv(
            face_detector=build_face_detector(s), threshold=s.face_match_threshold
        )
    from interview_agent.providers.idv.mock import MockIdv

    return MockIdv()


def build_idv(settings: Settings | None = None) -> IdvProvider:
    s = settings or get_settings()
    primary = _build_idv_by_name(s.idv_provider, s)
    if s.idv_fallback_provider and s.idv_fallback_provider != s.idv_provider:
        from interview_agent.providers.idv.fallback import FallbackIdv

        return FallbackIdv(primary, _build_idv_by_name(s.idv_fallback_provider, s))
    return primary


def build_face_detector(settings: Settings | None = None) -> FaceDetector:
    s = settings or get_settings()
    if s.face_detection_provider == "mediapipe":
        from interview_agent.providers.face.mediapipe import MediaPipeFaceDetector

        return MediaPipeFaceDetector()
    from interview_agent.providers.face.mock import MockFaceDetector

    return MockFaceDetector()


def build_object_store(settings: Settings | None = None) -> ObjectStore:
    s = settings or get_settings()
    if s.storage_provider == "s3":
        from interview_agent.providers.storage.s3 import S3ObjectStore

        return S3ObjectStore(
            endpoint_url=s.s3_endpoint_url,
            access_key=s.s3_access_key,
            secret_key=s.s3_secret_key,
            default_region=s.default_region,
        )
    from interview_agent.providers.storage.memory import MemoryObjectStore

    return MemoryObjectStore()


def build_workflow_runner(settings: Settings | None = None) -> WorkflowRunner:
    s = settings or get_settings()
    if s.workflow_runner == "celery":
        from interview_agent.providers.workflow.celery_runner import CeleryWorkflowRunner

        return CeleryWorkflowRunner()
    from interview_agent.providers.workflow.inprocess import InProcessWorkflowRunner

    return InProcessWorkflowRunner()


@lru_cache
def default_object_store() -> ObjectStore:
    return build_object_store()


@lru_cache
def default_llm() -> LLMProvider:
    return build_llm()
