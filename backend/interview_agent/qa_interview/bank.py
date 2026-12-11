"""Question bank and resume-aware random selection."""

from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

DEFAULT_BANK = Path(__file__).with_name("questions.json")

# Each resume keyword match multiplies a question's chance of being drawn; the cap keeps a
# keyword-heavy resume from making the draw deterministic.
MATCH_WEIGHT = 2.0
MAX_MATCHES = 4


class BankQuestion(BaseModel):
    """One interview question.

    ``concept`` questions have a two-part reference answer (definition + why it matters).
    ``screening`` questions are experience checks with a description of a good answer and,
    optionally, the red flags that mean the candidate should not be scheduled.
    """

    id: str
    question: str
    kind: Literal["concept", "screening"] = "concept"
    #: concept: part one of the reference answer.
    definition: str = ""
    #: concept: part two of the reference answer ("why it matters"); asked as the follow-up.
    why: str = ""
    #: screening: what a good answer sounds like.
    good_answer: str = ""
    #: screening: red flag / do not schedule. Empty when the guide gives none.
    red_flags: str = ""
    #: Lower-case resume keywords that make this question relevant to a candidate.
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _reference_present(self) -> BankQuestion:
        if self.kind == "concept" and not (self.definition and self.why):
            raise ValueError(f"{self.id}: concept questions need definition and why")
        if self.kind == "screening" and not self.good_answer:
            raise ValueError(f"{self.id}: screening questions need good_answer")
        return self


def load_bank(path: Path = DEFAULT_BANK) -> list[BankQuestion]:
    items = json.loads(path.read_text(encoding="utf-8"))
    bank = [BankQuestion.model_validate(i) for i in items]
    ids = [q.id for q in bank]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate question ids in the bank")
    return bank


def resume_matches(question: BankQuestion, resume_text: str) -> int:
    """Number of the question's tags that appear in the resume (case-insensitive)."""
    text = re.sub(r"\s+", " ", resume_text.lower())
    return sum(1 for tag in question.tags if tag.lower() in text)


def _weighted_draw(
    pool: list[BankQuestion], resume_text: str, n: int, rng: random.Random
) -> list[BankQuestion]:
    """Draw ``n`` distinct questions, each pick weighted by resume matches (order = draw order)."""
    pool = list(pool)
    weights = [1.0 + MATCH_WEIGHT * min(resume_matches(q, resume_text), MAX_MATCHES) for q in pool]
    chosen: list[BankQuestion] = []
    for _ in range(min(n, len(pool))):
        pick = rng.choices(range(len(pool)), weights=weights, k=1)[0]
        chosen.append(pool.pop(pick))
        weights.pop(pick)
    return chosen


def select_questions(
    bank: list[BankQuestion],
    resume_text: str = "",
    *,
    count: int = 5,
    screening: int = 2,
    rng: random.Random | None = None,
) -> list[BankQuestion]:
    """Pick the interview: ``screening`` screening questions, then concept questions.

    Both groups are drawn at random, weighted toward the resume. The screening questions
    come first, in the (random) order they were drawn. Every question stays possible
    (weight >= 1) so the interview is never fully predictable and a thin or unreadable
    resume degrades to a uniform random draw. If a group has too few questions the other
    group fills the remaining slots.
    """
    rng = rng or random.Random()
    count = min(count, len(bank))
    screen_pool = [q for q in bank if q.kind == "screening"]
    concept_pool = [q for q in bank if q.kind == "concept"]
    chosen = _weighted_draw(screen_pool, resume_text, min(screening, count), rng)
    chosen += _weighted_draw(concept_pool, resume_text, count - len(chosen), rng)
    if len(chosen) < count:  # concept pool exhausted: top up with remaining screening
        left = [q for q in screen_pool if q not in chosen]
        chosen += _weighted_draw(left, resume_text, count - len(chosen), rng)
    return chosen
