"""AnthropicLLM against a fake client: request shaping, caching, retries, structured output.

No network: the fake client stands in for ``anthropic.AsyncAnthropic``.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2 as httpx
import pytest
from pydantic import BaseModel

from interview_agent.providers.base import LLMMessage, LLMRequest
from interview_agent.providers.llm.anthropic import AnthropicLLM, is_retryable


class Out(BaseModel):
    answer: str
    confidence: float


def _message(text: str = "Hello there. How are you?", *, parsed: Any = None) -> SimpleNamespace:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=120, output_tokens=12, cache_read_input_tokens=100),
        model="claude-sonnet-5-5",
        stop_reason="end_turn",
        parsed_output=parsed,
    )


def _status_error(cls: type[anthropic.APIStatusError], status: int) -> anthropic.APIStatusError:
    response = httpx.Response(
        status, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    return cls("boom", response=response, body=None)


class FakeMessages:
    def __init__(
        self,
        *,
        fail_first: list[BaseException] | None = None,
        text: str = "Hello there. How are you?",
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self._failures = list(fail_first or [])
        self._text = text

    async def create(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(kwargs)
        if self._failures:
            raise self._failures.pop(0)
        return _message(self._text)

    async def parse(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(kwargs)
        if self._failures:
            raise self._failures.pop(0)
        schema = kwargs["output_format"]
        return _message(
            '{"answer": "42", "confidence": 0.9}', parsed=schema(answer="42", confidence=0.9)
        )

    def stream(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        text = self._text

        @asynccontextmanager
        async def manager() -> Any:
            async def deltas() -> Any:
                for part in text.split(" "):
                    yield part + " "

            async def final() -> SimpleNamespace:
                return _message(text)

            yield SimpleNamespace(text_stream=deltas(), get_final_message=final)

        return manager()


def _provider(messages: FakeMessages) -> AnthropicLLM:
    client = SimpleNamespace(messages=messages)
    provider = AnthropicLLM(api_key="test-key", client=client, max_attempts=3)
    # No waiting between retries in tests.
    provider._retrying = lambda: __import__("tenacity").AsyncRetrying(  # type: ignore[method-assign]
        stop=__import__("tenacity").stop_after_attempt(3),
        retry=__import__("tenacity").retry_if_exception(is_retryable),
        reraise=True,
    )
    return provider


def _request(**overrides: Any) -> LLMRequest:
    data: dict[str, Any] = {
        "model": "claude-sonnet-5-5",
        "system": "You are an interviewer.",
        "messages": [LLMMessage(role="user", content="hi")],
        "max_tokens": 50,
        "temperature": 0.4,
        "cache_system": True,
        "metadata": {"purpose": "question", "interview_id": "abc"},
    }
    data.update(overrides)
    return LLMRequest(**data)


def test_import_without_key_and_lazy_client() -> None:
    provider = AnthropicLLM(api_key=None)
    assert provider.name == "anthropic"
    assert provider._client is None, "no client is built until first use"


def test_build_kwargs_caches_system_and_omits_sampling() -> None:
    kwargs = AnthropicLLM.build_kwargs(_request())
    assert kwargs["system"] == [
        {"type": "text", "text": "You are an interviewer.", "cache_control": {"type": "ephemeral"}}
    ]
    assert kwargs["messages"] == [{"role": "user", "content": "hi"}]
    assert "temperature" not in kwargs and "metadata" not in kwargs
    uncached = AnthropicLLM.build_kwargs(_request(cache_system=False))
    assert "cache_control" not in uncached["system"][0]


async def test_complete_accounts_tokens_and_latency() -> None:
    messages = FakeMessages()
    response = await _provider(messages).complete(_request())
    assert response.text == "Hello there. How are you?"
    assert response.input_tokens == 120 and response.output_tokens == 12
    assert response.cached_input_tokens == 100
    assert response.stop_reason == "end_turn" and response.latency_ms >= 0
    assert messages.calls[0]["model"] == "claude-sonnet-5-5"


async def test_complete_retries_on_429_and_5xx() -> None:
    messages = FakeMessages(
        fail_first=[
            _status_error(anthropic.RateLimitError, 429),
            _status_error(anthropic.InternalServerError, 500),
        ]
    )
    response = await _provider(messages).complete(_request())
    assert response.text
    assert len(messages.calls) == 3


async def test_complete_does_not_retry_on_400() -> None:
    messages = FakeMessages(fail_first=[_status_error(anthropic.BadRequestError, 400)])
    with pytest.raises(anthropic.BadRequestError):
        await _provider(messages).complete(_request())
    assert len(messages.calls) == 1


def test_is_retryable_classification() -> None:
    assert is_retryable(_status_error(anthropic.RateLimitError, 429))
    assert is_retryable(_status_error(anthropic.InternalServerError, 500))
    assert not is_retryable(_status_error(anthropic.BadRequestError, 400))
    assert is_retryable(anthropic.APIConnectionError(request=httpx.Request("POST", "https://x")))
    assert not is_retryable(ValueError("x"))


async def test_structured_uses_parse_with_schema() -> None:
    messages = FakeMessages()
    out = await _provider(messages).structured(_request(cache_system=False), Out)
    assert out == Out(answer="42", confidence=0.9)
    assert messages.calls[0]["output_format"] is Out
    assert "tool_choice" not in messages.calls[0]


async def test_structured_truncated_output_is_a_clear_error() -> None:
    class Truncating(FakeMessages):
        async def parse(self, **kwargs: Any) -> SimpleNamespace:
            self.calls.append(kwargs)
            message = _message('{"answer": "42", "conf', parsed=None)
            message.stop_reason = "max_tokens"
            message.usage.output_tokens = 50
            return message

    with pytest.raises(RuntimeError, match="truncated at max_tokens=50"):
        await _provider(Truncating()).structured(_request(cache_system=False), Out)


async def test_stream_yields_deltas() -> None:
    messages = FakeMessages(text="one two three")
    chunks = [c async for c in _provider(messages).stream(_request())]
    assert "".join(chunks).strip() == "one two three"
    assert len(chunks) == 3
