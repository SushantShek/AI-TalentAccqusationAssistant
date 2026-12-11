"""Levelling model: experience bands, proficiency grades and the depth ladder.

A grade is always relative to the band the candidate applied for (design doc section 6).
The ladder level a candidate handles well maps to a grade (section 8).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, StrEnum


class ExperienceBand(StrEnum):
    SOFTWARE_ENGINEER = "software_engineer"
    SENIOR_SOFTWARE_ENGINEER = "senior_software_engineer"
    TECH_LEAD = "tech_lead"
    SENIOR_TECH_LEAD = "senior_tech_lead"
    ARCHITECT = "architect"
    SENIOR_ARCHITECT = "senior_architect"


@dataclass(frozen=True)
class BandProfile:
    band: ExperienceBand
    title: str
    min_years: float
    max_years: float | None
    starting_level: int
    expectations: tuple[str, ...]
    next_band: ExperienceBand | None

    @property
    def years_label(self) -> str:
        if self.max_years is None:
            return f"{int(self.min_years)}+ years"
        return f"{int(self.min_years)}-{int(self.max_years)} years"


BAND_PROFILES: dict[ExperienceBand, BandProfile] = {
    ExperienceBand.SOFTWARE_ENGINEER: BandProfile(
        band=ExperienceBand.SOFTWARE_ENGINEER,
        title="Software Engineer",
        min_years=0,
        max_years=3,
        starting_level=1,
        expectations=(
            "language and framework fundamentals",
            "data structures and algorithms in everyday use",
            "debugging and reading unfamiliar code",
            "writing clean, tested code",
            "understanding a design handed to them",
        ),
        next_band=ExperienceBand.SENIOR_SOFTWARE_ENGINEER,
    ),
    ExperienceBand.SENIOR_SOFTWARE_ENGINEER: BandProfile(
        band=ExperienceBand.SENIOR_SOFTWARE_ENGINEER,
        title="Senior Software Engineer",
        min_years=3,
        max_years=7,
        starting_level=1,
        expectations=(
            "owning a feature end to end",
            "module and API design",
            "performance tuning and profiling",
            "testing strategy beyond unit tests",
            "mentoring junior engineers",
        ),
        next_band=ExperienceBand.TECH_LEAD,
    ),
    ExperienceBand.TECH_LEAD: BandProfile(
        band=ExperienceBand.TECH_LEAD,
        title="Tech Lead",
        min_years=7,
        max_years=11,
        starting_level=2,
        expectations=(
            "technical direction for one team",
            "service-level system design",
            "operational ownership: SLOs, incidents, post-mortems",
            "trade-off reasoning under constraints",
            "code review and engineering culture",
        ),
        next_band=ExperienceBand.SENIOR_TECH_LEAD,
    ),
    ExperienceBand.SENIOR_TECH_LEAD: BandProfile(
        band=ExperienceBand.SENIOR_TECH_LEAD,
        title="Senior Tech Lead",
        min_years=11,
        max_years=15,
        starting_level=2,
        expectations=(
            "multi-team systems and their boundaries",
            "cross-cutting concerns: security, scalability, cost",
            "technical roadmaps and sequencing",
            "migration strategy for live systems",
            "raising the bar across several teams",
        ),
        next_band=ExperienceBand.ARCHITECT,
    ),
    ExperienceBand.ARCHITECT: BandProfile(
        band=ExperienceBand.ARCHITECT,
        title="Architect",
        min_years=15,
        max_years=19,
        starting_level=2,
        expectations=(
            "platform and enterprise architecture",
            "patterns that hold across domains",
            "non-functional governance: availability, compliance, cost",
            "build-versus-buy and vendor decisions",
            "reference architectures others can follow",
        ),
        next_band=ExperienceBand.SENIOR_ARCHITECT,
    ),
    ExperienceBand.SENIOR_ARCHITECT: BandProfile(
        band=ExperienceBand.SENIOR_ARCHITECT,
        title="Senior Architect",
        min_years=19,
        max_years=None,
        starting_level=2,
        expectations=(
            "organisation-wide architecture strategy and standards",
            "large-scale transformation programmes",
            "risk and compliance architecture",
            "influence across business units without authority",
            "developing other architects",
        ),
        next_band=None,
    ),
}


def band_profile(band: ExperienceBand) -> BandProfile:
    return BAND_PROFILES[band]


def band_for_years(years: float) -> ExperienceBand:
    """Band whose year range contains ``years`` (upper bound exclusive, last band open)."""
    for profile in BAND_PROFILES.values():
        in_upper = profile.max_years is None or years < profile.max_years
        if in_upper and years >= profile.min_years:
            return profile.band
    return ExperienceBand.SOFTWARE_ENGINEER


def band_mismatch(stated_years: float | None, band: ExperienceBand) -> str | None:
    """Human-readable mismatch note for the recruiter, or None when the resume fits the band."""
    if stated_years is None:
        return None
    inferred = band_for_years(stated_years)
    if inferred == band:
        return None
    return (
        f"Resume states about {stated_years:g} years, which maps to "
        f"{band_profile(inferred).title}; requisition band is {band_profile(band).title}."
    )


class Grade(StrEnum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    HIGH_INTERMEDIATE = "high_intermediate"
    ADVANCED = "advanced"
    NOT_ENOUGH_EVIDENCE = "not_enough_evidence"


GRADE_LABELS: dict[Grade, str] = {
    Grade.BEGINNER: "Beginner",
    Grade.INTERMEDIATE: "Intermediate",
    Grade.HIGH_INTERMEDIATE: "High Intermediate",
    Grade.ADVANCED: "Advanced",
    Grade.NOT_ENOUGH_EVIDENCE: "Not enough evidence",
}


class DepthLevel(IntEnum):
    RECALL = 1
    APPLY = 2
    ANALYSE = 3
    EVALUATE = 4
    NEXT_BAND_PROBE = 5


LEVEL_DESCRIPTIONS: dict[int, str] = {
    1: "Recall: define or name the concept",
    2: "Apply: use it correctly in a standard case and explain why",
    3: "Analyse: compare alternatives, find edge cases, state trade-offs",
    4: "Evaluate and extend: failure modes, scale, cost, evolution, real experience",
    5: "Next-band probe: one question written for the band above",
}


def grade_for_level(level: int | None) -> Grade:
    """Map the deepest level handled well to a grade (section 6)."""
    if level is None or level < 1:
        return Grade.NOT_ENOUGH_EVIDENCE
    if level == 1:
        return Grade.BEGINNER
    if level == 2:
        return Grade.INTERMEDIATE
    if level == 3:
        return Grade.HIGH_INTERMEDIATE
    return Grade.ADVANCED


class Confidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class LadderAction(StrEnum):
    CLIMB = "climb"
    HOLD = "hold"
    PIVOT = "pivot"


# Thresholds from design doc section 8.
CLIMB_THRESHOLD = 0.70
HOLD_THRESHOLD = 0.40
GOOD_ANSWER_THRESHOLD = 0.60
MIN_SCORED_ANSWERS_FOR_GRADE = 2
MAX_WEAK_ANSWERS_PER_LADDER = 2
MAX_LATERAL_PROBES_PER_LEVEL = 1
MAX_CLARIFICATIONS_PER_QUESTION = 2
MAX_LADDER_LEVEL = 4

COMPOSITE_WEIGHTS = {"correctness": 0.5, "depth": 0.3, "specificity": 0.2}


def composite_score(correctness: float, depth: float, specificity: float) -> float:
    return round(
        COMPOSITE_WEIGHTS["correctness"] * correctness
        + COMPOSITE_WEIGHTS["depth"] * depth
        + COMPOSITE_WEIGHTS["specificity"] * specificity,
        4,
    )


def ladder_action(composite: float) -> LadderAction:
    if composite >= CLIMB_THRESHOLD:
        return LadderAction.CLIMB
    if composite >= HOLD_THRESHOLD:
        return LadderAction.HOLD
    return LadderAction.PIVOT


def ladder_minutes(weight: int) -> float:
    """Time cap per ladder by topic weight: 6 to 8 minutes (section 8)."""
    weight = max(1, min(5, weight))
    return 6.0 + (weight - 1) * 0.5
