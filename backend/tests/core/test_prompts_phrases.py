"""Prompt templates and phrase banks."""

from __future__ import annotations

import random
import re

import pytest

from interview_agent.core.levels import ExperienceBand, band_profile
from interview_agent.core.phrases import PhraseBank, available_languages
from interview_agent.prompts import (
    PROMPT_VERSION,
    SAFE_FALLBACK,
    TIER_C_RULE,
    prompt_names,
    render,
)


def test_prompt_version_format() -> None:
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}\.\d+", PROMPT_VERSION)


def test_render_embeds_band_expectations() -> None:
    profile = band_profile(ExperienceBand.TECH_LEAD)
    text = render("answer_scorer", band=ExperienceBand.TECH_LEAD, question="q", topic="t", level=3)
    assert profile.title in text
    assert profile.expectations[0] in text
    assert "Analyse" in text, "level description is embedded for the scorer"
    with pytest.raises(KeyError):
        render("does_not_exist")


def test_conversational_prompts_forbid_tier_c() -> None:
    system = render(
        "conversation_system",
        band=ExperienceBand.SENIOR_TECH_LEAD,
        candidate_first_name="Asha",
        plan_summary="- x",
        resume_summary="- y",
        language="en",
    )
    assert TIER_C_RULE in system
    assert SAFE_FALLBACK in system
    closing_answer = render("closing_answer", question="q", closing_script="s")
    assert "Never reveal" in closing_answer
    for name in prompt_names():
        text = render(name, band=ExperienceBand.TECH_LEAD)
        assert "reveal the level" not in text.lower()
        assert "tell the candidate their score" not in text.lower()


def test_render_leaves_no_dangling_placeholders() -> None:
    text = render("follow_up", topic="Kafka", instruction="climb")
    assert "$" not in text


def test_phrase_bank_is_seedable_and_names_topic() -> None:
    a = PhraseBank("en", random.Random(7))
    b = PhraseBank("en", random.Random(7))
    assert [a.acknowledgement() for _ in range(5)] == [b.acknowledgement() for _ in range(5)]
    redirect = a.redirect("partitioning")
    assert "partitioning" in redirect
    assert "digress" not in redirect.lower() and "off topic" not in redirect.lower()
    assert "Ada" in a.opening("Asha", 40) and "recorded" in a.opening("Asha", 40)
    closing = a.closing("Asha", "The team will be in touch within five working days")
    assert "five working days." in closing and closing.endswith("?")
    assert a.closing("Asha", "Thank you for coming. We will write.").count("Thank you") == 1
    assert available_languages() == ["en"]
    assert PhraseBank("fr").language == "en", "unknown languages fall back to English"
