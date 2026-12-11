"""Domain models shared by the engine, API, workers, agent and frontends.

These are the contracts every component codes against (design doc sections 13 and 14).
Persistence models (SQLAlchemy) mirror them; API schemas wrap them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from interview_agent.core.levels import (
    Confidence,
    ExperienceBand,
    Grade,
    LadderAction,
    composite_score,
)
from interview_agent.core.modes import InterviewMode


def utcnow() -> datetime:
    return datetime.now(UTC)


class Region(StrEnum):
    AP_SOUTH_1 = "ap-south-1"
    EU_CENTRAL_1 = "eu-central-1"
    US_EAST_1 = "us-east-1"


class DomainModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=False)


# --------------------------------------------------------------------------------------
# Requisition, topic sheet, candidate, resume
# --------------------------------------------------------------------------------------


class RequisitionStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class Requisition(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    title: str
    band: ExperienceBand
    business_unit: str
    region: Region
    status: RequisitionStatus = RequisitionStatus.OPEN
    owner_id: UUID | None = None
    closing_script: str = (
        "Thank you for your time today. The team will review the conversation and be in touch "
        "within five working days."
    )
    created_at: datetime = Field(default_factory=utcnow)


class Topic(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    name: str
    subtopics: list[str] = Field(default_factory=list)
    weight: int = Field(default=3, ge=1, le=5)
    must_cover: bool = False
    target_depth: int = Field(default=3, ge=1, le=4)
    band_notes: str | None = None


class TopicSheet(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    requisition_id: UUID
    version: int = 1
    topics: list[Topic]
    source_file_key: str | None = None
    source_format: Literal["csv", "json", "docx", "manual"] = "manual"
    parsed_at: datetime = Field(default_factory=utcnow)

    @field_validator("topics")
    @classmethod
    def _non_empty(cls, v: list[Topic]) -> list[Topic]:
        if not v:
            raise ValueError("a topic sheet needs at least one topic")
        return v


class Candidate(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    region: Region
    full_name: str
    email: str
    phone: str | None = None
    resume_file_key: str | None = None
    stated_years: float | None = None
    created_at: datetime = Field(default_factory=utcnow)


ClaimKind = Literal["skill", "project", "role", "achievement"]


class ResumeClaim(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    kind: ClaimKind
    text: str
    evidence: str
    years: float | None = None
    technologies: list[str] = Field(default_factory=list)


class ResumeProfile(DomainModel):
    candidate_id: UUID
    stated_years: float | None = None
    claims: list[ResumeClaim] = Field(default_factory=list)
    summary: str = ""
    parsed_at: datetime = Field(default_factory=utcnow)


# --------------------------------------------------------------------------------------
# Plan
# --------------------------------------------------------------------------------------


class TopicOrigin(StrEnum):
    SHEET = "sheet"
    RESUME = "resume"
    BOTH = "both"


class Ladder(DomainModel):
    """One line of questioning on a topic: a seed question and up to four depth levels."""

    id: UUID = Field(default_factory=uuid4)
    topic_id: UUID
    title: str
    starting_level: int = Field(default=1, ge=1, le=4)
    max_level: int = Field(default=4, ge=1, le=4)
    seed_question: str
    context: str | None = None
    minutes: float = 6.0
    next_band_probe: str | None = None
    # Copilot format: what a strong answer covers and the public sources the question draws
    # on (titles or URLs the LLM cited; shown to the interviewer, never to the candidate).
    answer_guide: str | None = None
    references: list[str] = Field(default_factory=list)


class PlanItem(DomainModel):
    topic_id: UUID
    topic_name: str
    origin: TopicOrigin
    must_cover: bool
    weight: int = Field(ge=1, le=5)
    target_depth: int = Field(default=3, ge=1, le=4)
    minutes: float
    order: int
    ladders: list[Ladder] = Field(default_factory=list)
    resume_claim_ids: list[UUID] = Field(default_factory=list)
    pinned: bool = False
    excluded: bool = False
    cut_for_time: bool = False


class InterviewPlan(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    interview_id: UUID
    version: int = 1
    band: ExperienceBand
    minutes_total: float
    minutes_questioning: float
    items: list[PlanItem]
    band_mismatch_note: str | None = None
    generated_at: datetime = Field(default_factory=utcnow)
    generated_by: str = "planner"

    @property
    def active_items(self) -> list[PlanItem]:
        return sorted((i for i in self.items if not i.excluded), key=lambda i: i.order)


# --------------------------------------------------------------------------------------
# Live interview: transcript, evaluations, sidecar verdicts, checkpoint
# --------------------------------------------------------------------------------------


class InterviewState(StrEnum):
    SCHEDULED = "scheduled"
    LOBBY = "lobby"
    ID_CHECK = "id_check"
    INTRO = "intro"
    QUESTIONING = "questioning"
    CLOSING = "closing"
    ENDED = "ended"
    GRADING = "grading"
    IN_REVIEW = "in_review"
    PUBLISHED = "published"
    ABORTED = "aborted"


class Speaker(StrEnum):
    AGENT = "agent"
    CANDIDATE = "candidate"
    SYSTEM = "system"


class TranscriptSegment(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    interview_id: UUID
    speaker: Speaker
    text: str
    start_ms: int
    end_ms: int
    interrupted: bool = False
    stt_confidence: float | None = None
    created_at: datetime = Field(default_factory=utcnow)


class TurnEvaluation(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    interview_id: UUID
    segment_id: UUID
    topic_id: UUID
    ladder_id: UUID
    level: int
    correctness: float = Field(ge=0, le=1)
    depth: float = Field(ge=0, le=1)
    specificity: float = Field(ge=0, le=1)
    hedging: bool = False
    needs_clarification: bool = False
    evidence_quote: str = ""
    notes: str | None = None
    action: LadderAction
    created_at: datetime = Field(default_factory=utcnow)

    @property
    def composite(self) -> float:
        return composite_score(self.correctness, self.depth, self.specificity)


class CopilotQuestionOutput(DomainModel):
    """One curated question for the human interviewer (structured LLM output)."""

    title: str
    question: str
    answer_guide: str = ""
    references: list[str] = Field(default_factory=list)
    follow_up_angles: list[str] = Field(default_factory=list)


class CopilotQuestionSet(DomainModel):
    questions: list[CopilotQuestionOutput]


class AnswerScore(DomainModel):
    """Structured output of the answer-scorer sidecar."""

    correctness: float = Field(ge=0, le=1)
    depth: float = Field(ge=0, le=1)
    specificity: float = Field(ge=0, le=1)
    hedging: bool = False
    needs_clarification: bool = False
    evidence_quote: str = ""
    notes: str = ""

    @property
    def composite(self) -> float:
        return composite_score(self.correctness, self.depth, self.specificity)


class DriftLabel(StrEnum):
    ON_TOPIC = "on_topic"
    ADJACENT = "adjacent"
    OFF_TOPIC = "off_topic"


class DriftVerdict(DomainModel):
    label: DriftLabel
    confidence: float = Field(ge=0, le=1, default=0.8)
    rationale: str = ""


ClarificationKind = Literal["restate", "define_term", "scope", "example", "confirm", "none"]


class ClarificationVerdict(DomainModel):
    is_clarification_request: bool
    kind: ClarificationKind = "none"
    term: str | None = None


class DisclosureTier(StrEnum):
    A = "A"  # always shareable
    B = "B"  # shareable on request
    C = "C"  # never shareable


class DisclosureVerdict(DomainModel):
    allowed: bool
    tier: DisclosureTier | None = None
    reason: str = ""
    replacement: str | None = None


class RecentTurn(DomainModel):
    speaker: Speaker
    text: str


class Checkpoint(DomainModel):
    """Live state persisted to Redis after every turn so a replacement worker can resume."""

    interview_id: UUID
    state: InterviewState
    plan_version: int
    item_index: int = 0
    ladder_index: int = 0
    level: int = 1
    weak_count: int = 0
    lateral_used: int = 0
    clarifications_used: int = 0
    scored_answers_on_ladder: int = 0
    recent_turns: list[RecentTurn] = Field(default_factory=list)
    elapsed_ms: int = 0
    topic_started_ms: int = 0
    ladder_started_ms: int = 0
    idv_attempts: int = 0
    updated_at: datetime = Field(default_factory=utcnow)


# --------------------------------------------------------------------------------------
# Grades, report, overrides
# --------------------------------------------------------------------------------------

GradeSource = Literal["live", "post"]


class LineGrade(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    interview_id: UUID
    topic_id: UUID
    ladder_id: UUID
    ladder_title: str = ""
    deepest_level: int | None = None
    per_level_scores: dict[int, float] = Field(default_factory=dict)
    evidence_segment_ids: list[UUID] = Field(default_factory=list)
    scored_answers: int = 0
    notes: str = ""
    source: GradeSource = "live"


class TopicGrade(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    interview_id: UUID
    topic_id: UUID
    topic_name: str
    level: int | None = None
    grade: Grade
    confidence: Confidence = Confidence.LOW
    disagreement: bool = False
    strengths: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    narrative: str = ""
    evidence_segment_ids: list[UUID] = Field(default_factory=list)
    source: GradeSource = "live"


class BandFit(StrEnum):
    AT_BAND = "at_band"
    BELOW_BAND = "below_band"
    ABOVE_BAND = "above_band"
    UNDETERMINED = "undetermined"


class ReportStatus(StrEnum):
    DRAFT = "draft"
    IN_REVIEW = "in_review"
    PUBLISHED = "published"
    BLOCKED = "blocked"  # IDV unresolved
    INCOMPLETE = "incomplete"  # aborted interview


OverrideReason = Literal[
    "too_lenient", "too_strict", "missed_evidence", "transcript_error", "other"
]


class GradeOverride(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    report_id: UUID
    topic_id: UUID
    from_grade: Grade
    to_grade: Grade
    reason_category: OverrideReason
    reason: str
    reviewer_id: UUID
    created_at: datetime = Field(default_factory=utcnow)


class IdvVerdictKind(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    NEEDS_REVIEW = "needs_review"


class IdvResult(DomainModel):
    """What an IdvProvider returns. ``raw`` never leaves the worker; only its hash is stored."""

    provider: str
    verdict: IdvVerdictKind
    reason_codes: list[str] = Field(default_factory=list)
    match_score: float | None = None
    payload_hash: str = ""
    raw: dict[str, Any] = Field(default_factory=dict, exclude=True)


ReviewerDecision = Literal["confirmed", "rejected"]


class IdvCheck(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    interview_id: UUID
    attempt: int = 1
    provider: str
    verdict: IdvVerdictKind
    reason_codes: list[str] = Field(default_factory=list)
    match_score: float | None = None
    id_frame_key: str | None = None
    selfie_frame_key: str | None = None
    payload_hash: str = ""
    reviewer_decision: ReviewerDecision | None = None
    reviewer_id: UUID | None = None
    created_at: datetime = Field(default_factory=utcnow)


class IntegrityFlagKind(StrEnum):
    MULTIPLE_FACES = "multiple_faces"
    LEFT_FRAME = "left_frame"
    FOCUS_LOST = "focus_lost"
    SECOND_VOICE = "second_voice"
    READING_CADENCE = "reading_cadence"
    LIP_SYNC_MISMATCH = "lip_sync_mismatch"
    DISCLOSURE_BLOCKED = "disclosure_blocked"
    OFF_TOPIC_REDIRECT = "off_topic_redirect"


class IntegrityFlag(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    interview_id: UUID
    kind: IntegrityFlagKind
    start_ms: int
    end_ms: int
    confidence: float = Field(ge=0, le=1, default=0.5)
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)


class Report(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    interview_id: UUID
    version: int = 1
    status: ReportStatus = ReportStatus.DRAFT
    band: ExperienceBand
    summary: str = ""
    band_fit: BandFit = BandFit.UNDETERMINED
    band_fit_rationale: str = ""
    topic_grades: list[TopicGrade] = Field(default_factory=list)
    line_grades: list[LineGrade] = Field(default_factory=list)
    integrity_flags: list[IntegrityFlag] = Field(default_factory=list)
    idv: IdvCheck | None = None
    overrides: list[GradeOverride] = Field(default_factory=list)
    next_steps: str = ""
    model_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)
    published_by: UUID | None = None
    published_at: datetime | None = None


# --------------------------------------------------------------------------------------
# Interview aggregate and recording
# --------------------------------------------------------------------------------------


class Interview(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    requisition_id: UUID
    candidate_id: UUID
    topic_sheet_id: UUID
    region: Region
    band: ExperienceBand
    scheduled_at: datetime
    state: InterviewState = InterviewState.SCHEDULED
    room_name: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    language: str = "en"
    # Which interviewer runs the room; None means the deployment default (core.modes).
    interview_mode: InterviewMode | None = None
    created_at: datetime = Field(default_factory=utcnow)


class Recording(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    interview_id: UUID
    bucket: str
    object_key: str
    transcript_key: str | None = None
    duration_ms: int | None = None
    egress_id: str | None = None
    checksum: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class AuditEvent(DomainModel):
    id: UUID = Field(default_factory=uuid4)
    occurred_at: datetime = Field(default_factory=utcnow)
    actor_id: str
    actor_ip: str | None = None
    action: str
    resource_type: str
    resource_id: str
    region: Region | None = None
    decision: Literal["allow", "deny", "n/a"] = "n/a"
    details: dict[str, Any] = Field(default_factory=dict)
    prev_hash: str = ""
    hash: str = ""


# --------------------------------------------------------------------------------------
# Principal (from OIDC) used for Cerbos checks
# --------------------------------------------------------------------------------------


class Role(StrEnum):
    RECRUITER = "recruiter"
    REVIEWER = "reviewer"
    HIRING_MANAGER = "hiring_manager"
    INTERVIEWER = "interviewer"
    ADMIN = "admin"
    COMPLIANCE = "compliance"


class Clearance(StrEnum):
    PII = "pii"
    IDV = "idv"


class Principal(DomainModel):
    id: str
    email: str | None = None
    roles: list[Role] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)  # region codes or "global"
    business_units: list[str] = Field(default_factory=list)  # names or "all"
    clearances: list[Clearance] = Field(default_factory=list)
    assigned_requisitions: list[UUID] = Field(default_factory=list)

    @property
    def is_global(self) -> bool:
        return "global" in self.regions
