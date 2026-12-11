"""Application settings.

Every external dependency is selected by name here so the whole system runs with
mock providers and no credentials, and switches to real vendors by configuration.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

LLMProviderName = Literal["mock", "anthropic"]
STTProviderName = Literal["mock", "deepgram", "whisper_local", "windows_speech"]
TTSProviderName = Literal["mock", "cartesia", "elevenlabs", "piper_local", "windows_sapi"]
IdvProviderName = Literal["mock", "persona", "onfido", "inhouse_facematch"]
FaceProviderName = Literal["mock", "mediapipe"]
WorkflowRunnerName = Literal["inprocess", "celery"]
StorageProviderName = Literal["memory", "s3"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ---- application ---------------------------------------------------------
    app_env: Literal["dev", "test", "staging", "prod"] = "dev"
    api_base_url: str = "http://localhost:8000"
    log_level: str = "INFO"
    supported_regions: list[str] = Field(
        default_factory=lambda: ["ap-south-1", "eu-central-1", "us-east-1"]
    )
    default_region: str = "ap-south-1"
    # Feature flag. Off: the candidate form offers only the HR user's own region(s). On: it
    # offers every supported region (the server still enforces the user's region scope).
    feature_candidate_create_in_region: bool = False
    # Which interviewer runs in the live room. "question_bank": greet, explain, brief intro,
    # questions from the question bank, report with a score out of 10. "plan": the adaptive
    # topic-ladder interviewer built from the requisition's topic sheet.
    interview_mode: Literal["question_bank", "plan", "copilot"] = "question_bank"

    # ---- persistence ---------------------------------------------------------
    database_url: str = "postgresql+asyncpg://interview:interview@localhost:5432/interview"
    sync_database_url: str = "postgresql+psycopg://interview:interview@localhost:5432/interview"
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"
    workflow_runner: WorkflowRunnerName = "celery"

    # ---- object storage ------------------------------------------------------
    storage_provider: StorageProviderName = "s3"
    s3_endpoint_url: str | None = "http://localhost:9000"
    s3_access_key: str | None = "minioadmin"
    s3_secret_key: str | None = "minioadmin"
    s3_region_bucket_prefix: str = "recordings-"
    s3_idv_vault_prefix: str = "idv-vault-"
    s3_uploads_bucket: str = "uploads"
    presign_expiry_seconds: int = 300

    # ---- authn / authz -------------------------------------------------------
    # "oidc" validates bearer tokens against the IdP; "dev" accepts an X-Dev-Principal header
    # (JSON Principal) and is only honoured when app_env is dev or test.
    auth_mode: Literal["oidc", "dev"] = "oidc"
    oidc_issuer: str = "http://localhost:8080/realms/interview"
    oidc_audience: str = "api"
    oidc_jwks_url: str | None = None
    cerbos_url: str = "http://localhost:3592"
    # Interview-scoped candidate tokens and service-to-service tokens.
    candidate_token_secret: str = "dev-candidate-secret-change-me"
    candidate_token_ttl_seconds: int = 3 * 60 * 60
    service_token: str = "dev-service-token-change-me"

    # ---- real-time media -----------------------------------------------------
    livekit_url: str = "ws://localhost:7880"
    # What the candidate's browser connects to, when it differs from the in-network address.
    livekit_public_url: str | None = None
    livekit_api_key: str = "devkey"
    livekit_api_secret: str = "devsecret"

    # ---- llm -----------------------------------------------------------------
    llm_provider: LLMProviderName = "mock"
    anthropic_api_key: str | None = None
    llm_conversation_model: str = "claude-sonnet-5-5"
    llm_grading_model: str = "claude-opus-5-5"
    llm_sidecar_model: str = "claude-haiku-5-5"
    # Per-turn budget for the answer scorer, drift and clarification sidecars, and the
    # per-sentence budget for the disclosure guard. A scorer that misses its budget keeps
    # running: its evaluation is recorded on a later turn (it only loses its say on the
    # ladder), so the post-interview grader always has evidence. Raise these on slow
    # networks (through a proxy a Haiku call takes 1.5-3 s including one retry).
    sidecar_timeout_ms: int = 4000
    guard_timeout_ms: int = 4000

    # ---- speech --------------------------------------------------------------
    stt_provider: STTProviderName = "mock"
    deepgram_api_key: str | None = None
    tts_provider: TTSProviderName = "mock"
    cartesia_api_key: str | None = None
    elevenlabs_api_key: str | None = None
    interview_language: str = "en"

    # ---- identity verification / vision --------------------------------------
    idv_provider: IdvProviderName = "mock"
    idv_fallback_provider: IdvProviderName | None = None
    persona_api_key: str | None = None
    onfido_api_token: str | None = None
    face_detection_provider: FaceProviderName = "mock"
    face_match_threshold: float = 0.62

    # ---- observability -------------------------------------------------------
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str | None = None
    otel_exporter_otlp_endpoint: str | None = None
    sentry_dsn: str | None = None

    # ---- frontends -----------------------------------------------------------
    candidate_app_url: str = "http://localhost:3001"
    console_app_url: str = "http://localhost:3000"

    # ---- interview defaults --------------------------------------------------
    interview_minutes_total: float = 50.0
    interview_minutes_opening: float = 3.0
    interview_minutes_id_check: float = 3.0
    interview_minutes_closing: float = 4.0
    resume_only_budget_share: float = 0.25

    @property
    def jwks_url(self) -> str:
        return self.oidc_jwks_url or f"{self.oidc_issuer}/protocol/openid-connect/certs"

    @property
    def interview_minutes_questioning(self) -> float:
        return (
            self.interview_minutes_total
            - self.interview_minutes_opening
            - self.interview_minutes_id_check
            - self.interview_minutes_closing
        )

    def recordings_bucket(self, region: str) -> str:
        return f"{self.s3_region_bucket_prefix}{region}"

    def idv_vault_bucket(self, region: str) -> str:
        return f"{self.s3_idv_vault_prefix}{region}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
