"""Anthropic LLM provider on the official ``anthropic`` SDK (1.x, async client).

* The client is constructed lazily so importing this module never needs a key.
* ``cache_system=True`` puts ``cache_control: {"type": "ephemeral"}`` on the system block so
  the conversational prefix stays cached for the whole interview (design doc section 10).
* ``structured`` uses the SDK's structured-output path (``messages.parse`` with the Pydantic
  schema, i.e. ``output_config.format``) rather than a forced ``tool_choice``: the current
  generation of models rejects forced tool use with a 400, and the parse helper validates
  the JSON against the schema for us.
* Sampling parameters are not sent: the current API version rejects ``temperature``.
* Retries with ``tenacity`` on 429, 5xx and connection errors; the SDK's own retries are
  disabled so there is exactly one retry policy.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any, TypeVar

import structlog
from pydantic import BaseModel, ValidationError
from tenacity import (
    AsyncRetrying,
    RetryCallState,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

from interview_agent.providers.base import LLMProvider, LLMRequest, LLMResponse

log = structlog.get_logger(__name__)

T = TypeVar("T", bound=BaseModel)

DEFAULT_MAX_ATTEMPTS = 4
DEFAULT_TIMEOUT_S = 60.0


def is_retryable(exc: BaseException) -> bool:
    """429, 5xx and connection errors are retried; other API errors are not."""
    try:
        import anthropic
    except ImportError:  # pragma: no cover - dependency is installed
        return False
    if isinstance(exc, anthropic.RateLimitError):
        return True
    if isinstance(exc, anthropic.APIStatusError):
        return exc.status_code >= 500
    return isinstance(exc, anthropic.APIConnectionError)


def _log_retry(state: RetryCallState) -> None:
    exc = state.outcome.exception() if state.outcome else None
    log.warning(
        "anthropic.retry",
        attempt=state.attempt_number,
        error=type(exc).__name__ if exc else None,
    )


class AnthropicLLM(LLMProvider):
    name = "anthropic"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        client: Any | None = None,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self._api_key = api_key
        self._client = client
        self._max_attempts = max(1, max_attempts)
        self._timeout_s = timeout_s

    # ---- client -------------------------------------------------------------------
    @property
    def client(self) -> Any:
        if self._client is None:
            import anthropic

            kwargs: dict[str, Any] = {"max_retries": 0, "timeout": self._timeout_s}
            if self._api_key:
                kwargs["api_key"] = self._api_key
            self._client = anthropic.AsyncAnthropic(**kwargs)
        return self._client

    def _retrying(self) -> AsyncRetrying:
        return AsyncRetrying(
            stop=stop_after_attempt(self._max_attempts),
            wait=wait_exponential_jitter(initial=0.5, max=8.0),
            retry=retry_if_exception(is_retryable),
            before_sleep=_log_retry,
            reraise=True,
        )

    # ---- request shaping ------------------------------------------------------------
    @staticmethod
    def build_kwargs(request: LLMRequest) -> dict[str, Any]:
        """Translate an :class:`LLMRequest` into ``messages.create`` keyword arguments."""
        system_block: dict[str, Any] = {"type": "text", "text": request.system}
        if request.cache_system:
            system_block["cache_control"] = {"type": "ephemeral"}
        messages = [{"role": m.role, "content": m.content} for m in request.messages]
        return {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "system": [system_block],
            "messages": messages,
        }

    @staticmethod
    def _response(message: Any, request: LLMRequest, started: float) -> LLMResponse:
        text = "".join(
            getattr(block, "text", "")
            for block in getattr(message, "content", []) or []
            if getattr(block, "type", "") == "text"
        )
        usage = getattr(message, "usage", None)
        return LLMResponse(
            text=text,
            model=getattr(message, "model", None) or request.model,
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            cached_input_tokens=int(getattr(usage, "cache_read_input_tokens", 0) or 0),
            latency_ms=int((time.monotonic() - started) * 1000),
            stop_reason=getattr(message, "stop_reason", None),
        )

    # ---- LLMProvider ----------------------------------------------------------------
    async def complete(self, request: LLMRequest) -> LLMResponse:
        kwargs = self.build_kwargs(request)
        started = time.monotonic()
        async for attempt in self._retrying():
            with attempt:
                message = await self.client.messages.create(**kwargs)
        response = self._response(message, request, started)
        log.info(
            "anthropic.complete",
            purpose=request.metadata.get("purpose"),
            model=response.model,
            input_tokens=response.input_tokens,
            cached_input_tokens=response.cached_input_tokens,
            output_tokens=response.output_tokens,
            latency_ms=response.latency_ms,
            stop_reason=response.stop_reason,
        )
        return response

    async def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        kwargs = self.build_kwargs(request)
        started = time.monotonic()
        yielded = False
        async for attempt in self._retrying():
            with attempt:
                if yielded:
                    break
                async with self.client.messages.stream(**kwargs) as stream:
                    async for delta in stream.text_stream:
                        yielded = True
                        yield delta
                    final = await stream.get_final_message()
                usage = getattr(final, "usage", None)
                log.info(
                    "anthropic.stream",
                    purpose=request.metadata.get("purpose"),
                    model=getattr(final, "model", request.model),
                    input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
                    cached_input_tokens=int(getattr(usage, "cache_read_input_tokens", 0) or 0),
                    output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
                    latency_ms=int((time.monotonic() - started) * 1000),
                )

    async def structured(self, request: LLMRequest, schema: type[T]) -> T:
        kwargs = self.build_kwargs(request)
        started = time.monotonic()
        try:
            async for attempt in self._retrying():
                with attempt:
                    message = await self.client.messages.parse(output_format=schema, **kwargs)
        except ValidationError as exc:
            # The parse helper validates the JSON itself; with structured outputs the only
            # way it fails is a response cut off by max_tokens.
            raise RuntimeError(
                f"structured output for {schema.__name__} did not parse (most likely "
                f"truncated at max_tokens={request.max_tokens}): {exc.error_count()} error(s)"
            ) from exc
        parsed = getattr(message, "parsed_output", None)
        response = self._response(message, request, started)
        log.info(
            "anthropic.structured",
            purpose=request.metadata.get("purpose"),
            schema=schema.__name__,
            model=response.model,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            latency_ms=response.latency_ms,
        )
        if isinstance(parsed, schema):
            return parsed
        if parsed is not None:
            return schema.model_validate(parsed)
        # The parse helper did not populate the output (e.g. a refusal): fall back to the text.
        if response.stop_reason == "refusal":
            raise RuntimeError(f"model refused structured request for {schema.__name__}")
        if response.stop_reason == "max_tokens":
            # Cut-off JSON never validates; say so instead of surfacing a JSONDecodeError.
            raise RuntimeError(
                f"structured output for {schema.__name__} truncated at "
                f"max_tokens={request.max_tokens} ({response.output_tokens} tokens)"
            )
        return schema.model_validate(json.loads(response.text))
