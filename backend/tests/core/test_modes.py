"""Interview mode resolution: per-interview choice, deployment default, agent flow."""

from __future__ import annotations

import pytest

from interview_agent.config import Settings
from interview_agent.core.models import Interview
from interview_agent.core.modes import (
    DEFAULT_INTERVIEW_MODE,
    INTERVIEW_MODES,
    agent_flow,
    effective_interview_mode,
)


def test_modes_match_settings_literal() -> None:
    assert set(INTERVIEW_MODES) == {"question_bank", "plan", "copilot"}
    assert Settings(_env_file=None).interview_mode in INTERVIEW_MODES  # type: ignore[call-arg]
    assert DEFAULT_INTERVIEW_MODE in INTERVIEW_MODES


@pytest.mark.parametrize(
    ("stored", "default", "expected"),
    [
        ("plan", "question_bank", "plan"),
        ("question_bank", "plan", "question_bank"),
        (None, "plan", "plan"),
        (None, "question_bank", "question_bank"),
        ("nonsense", "plan", "plan"),
        (None, None, DEFAULT_INTERVIEW_MODE),
    ],
)
def test_interview_choice_wins_over_default(
    stored: str | None, default: str | None, expected: str
) -> None:
    assert effective_interview_mode(stored, default) == expected


def test_agent_flow_per_mode_and_speech() -> None:
    assert agent_flow("plan", text_mode=True) == "plan"
    assert agent_flow("plan", text_mode=False) == "plan"
    assert agent_flow("question_bank", text_mode=True) == "question_bank_text"
    assert agent_flow("question_bank", text_mode=False) == "question_bank_voice"


def test_interview_model_defaults_to_no_choice() -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from interview_agent.core.levels import ExperienceBand
    from interview_agent.core.models import Region

    interview = Interview(
        requisition_id=uuid4(),
        candidate_id=uuid4(),
        topic_sheet_id=uuid4(),
        region=Region.AP_SOUTH_1,
        band=ExperienceBand.TECH_LEAD,
        scheduled_at=datetime.now(UTC),
    )
    assert interview.interview_mode is None, "None means: follow the deployment default"
    assert (
        Interview.model_validate(
            {**interview.model_dump(), "interview_mode": "plan"}
        ).interview_mode
        == "plan"
    )
    with pytest.raises(ValueError):
        Interview.model_validate({**interview.model_dump(), "interview_mode": "freestyle"})
