"""The LiveKit worker picks the flow per room from the API, never from a restart."""

from __future__ import annotations

from uuid import uuid4

from interview_agent.agent.main import resolve_interview_mode
from interview_agent.api.schemas import AgentModeOut
from interview_agent.config import Settings


class _Api:
    def __init__(self, mode: str | None = None, *, fail: bool = False) -> None:
        self._mode = mode
        self._fail = fail
        self.calls = 0

    async def fetch_mode(self) -> AgentModeOut:
        self.calls += 1
        if self._fail:
            raise ConnectionError("api down")
        assert self._mode is not None
        return AgentModeOut(interview_id=uuid4(), interview_mode=self._mode, source="interview")  # type: ignore[arg-type]


def _settings(default: str) -> Settings:
    return Settings(_env_file=None, interview_mode=default)  # type: ignore[call-arg]


async def test_interview_mode_comes_from_the_api_per_room() -> None:
    settings = _settings("question_bank")
    assert await resolve_interview_mode(_Api("plan"), settings) == "plan"  # type: ignore[arg-type]
    assert await resolve_interview_mode(_Api("question_bank"), _settings("plan")) == "question_bank"  # type: ignore[arg-type]


async def test_api_failure_falls_back_to_the_deployment_default() -> None:
    api = _Api(fail=True)
    assert await resolve_interview_mode(api, _settings("plan")) == "plan"  # type: ignore[arg-type]
    assert await resolve_interview_mode(api, _settings("question_bank")) == "question_bank"  # type: ignore[arg-type]
    assert api.calls == 2
