"""Provider interfaces (design doc section 14).

Every external dependency is reached through one of these abstract classes. Each has a
mock implementation so the system runs without credentials; real adapters are selected
by configuration in :mod:`interview_agent.providers.registry`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, Field

from interview_agent.core.models import IdvResult

T = TypeVar("T", bound=BaseModel)


# ---- LLM ------------------------------------------------------------------------------


class LLMMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class LLMRequest(BaseModel):
    model: str
    system: str
    messages: list[LLMMessage]
    max_tokens: int = 512
    temperature: float = 0.4
    cache_system: bool = True
    # Free-form tags for tracing (interview_id, purpose, prompt_version ...). Never PII.
    metadata: dict[str, str] = Field(default_factory=dict)


class LLMResponse(BaseModel):
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    latency_ms: int = 0
    stop_reason: str | None = None


class LLMProvider(ABC):
    name: str = "base"

    @abstractmethod
    async def complete(self, request: LLMRequest) -> LLMResponse: ...

    @abstractmethod
    def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        """Yield text deltas as they arrive."""
        ...

    @abstractmethod
    async def structured(self, request: LLMRequest, schema: type[T]) -> T:
        """Return a validated instance of ``schema`` (JSON output)."""
        ...


# ---- Speech ---------------------------------------------------------------------------


class STTWord(BaseModel):
    word: str
    start_ms: int
    end_ms: int
    confidence: float | None = None


class STTEvent(BaseModel):
    text: str
    is_final: bool
    start_ms: int
    end_ms: int
    confidence: float | None = None
    words: list[STTWord] = Field(default_factory=list)
    language: str | None = None


class STTProvider(ABC):
    name: str = "base"

    @abstractmethod
    def stream(
        self, audio: AsyncIterator[bytes], *, sample_rate: int, language: str
    ) -> AsyncIterator[STTEvent]: ...


class TTSProvider(ABC):
    name: str = "base"
    sample_rate: int = 24000

    @abstractmethod
    def synthesize(
        self, text: str, *, voice: str | None = None, language: str = "en"
    ) -> AsyncIterator[bytes]:
        """Yield PCM16 mono audio chunks at ``sample_rate``."""
        ...


# ---- Identity verification and vision -------------------------------------------------


class IdvProvider(ABC):
    name: str = "base"

    @abstractmethod
    async def verify(self, id_frame: bytes, selfie_frame: bytes, *, region: str) -> IdvResult: ...


class Face(BaseModel):
    x: float
    y: float
    width: float
    height: float
    confidence: float = 1.0


class FaceDetector(ABC):
    name: str = "base"

    @abstractmethod
    async def detect(self, frame: bytes) -> list[Face]:
        """Detect faces in a JPEG/PNG frame; coordinates are relative (0..1)."""
        ...

    async def embed(self, frame: bytes) -> list[float] | None:
        """Optional face embedding used by the in-house face match; None if unsupported."""
        return None


# ---- Object storage -------------------------------------------------------------------


class StoredObject(BaseModel):
    bucket: str
    key: str
    size: int
    content_type: str
    checksum_sha256: str


class ObjectStore(ABC):
    name: str = "base"

    @abstractmethod
    async def put(
        self, bucket: str, key: str, data: bytes, *, content_type: str = "application/octet-stream"
    ) -> StoredObject: ...

    @abstractmethod
    async def get(self, bucket: str, key: str) -> bytes: ...

    @abstractmethod
    async def exists(self, bucket: str, key: str) -> bool: ...

    @abstractmethod
    async def presign_get(self, bucket: str, key: str, *, expires_seconds: int = 300) -> str: ...

    @abstractmethod
    async def delete(self, bucket: str, key: str) -> None: ...


# ---- Workflow runner (Celery now, Temporal later) -------------------------------------


class WorkflowStatus(BaseModel):
    run_id: str
    state: Literal["pending", "running", "succeeded", "failed", "unknown"]
    result: dict[str, Any] | None = None
    error: str | None = None


class WorkflowRunner(ABC):
    """Submits named tasks. Implementations: in-process (tests, dev), Celery, later Temporal."""

    name: str = "base"

    @abstractmethod
    async def submit(
        self, task_name: str, payload: dict[str, Any], *, idempotency_key: str | None = None
    ) -> str: ...

    @abstractmethod
    async def fan_out(
        self,
        task_name: str,
        payloads: list[dict[str, Any]],
        *,
        join_task: str | None = None,
        join_payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> str: ...

    @abstractmethod
    async def status(self, run_id: str) -> WorkflowStatus: ...
