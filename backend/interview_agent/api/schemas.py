"""API request/response schemas (design doc section 14).

Frontends mirror these types. Domain models are re-used where the wire shape is the same.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from interview_agent.core.levels import ExperienceBand, Grade
from interview_agent.core.models import (
    BandFit,
    Candidate,
    GradeOverride,
    IdvCheck,
    IdvVerdictKind,
    IntegrityFlag,
    Interview,
    InterviewPlan,
    InterviewState,
    LineGrade,
    OverrideReason,
    PlanItem,
    Region,
    Report,
    ReportStatus,
    Requisition,
    RequisitionStatus,
    ResumeProfile,
    Role,
    Topic,
    TopicGrade,
    TopicSheet,
    TranscriptSegment,
)
from interview_agent.core.modes import InterviewMode

# ---- requisitions and topic sheets ----------------------------------------------------


class RequisitionCreate(BaseModel):
    title: str
    band: ExperienceBand
    business_unit: str
    region: Region
    closing_script: str | None = None


class RequisitionOut(Requisition):
    active_topic_sheet_id: UUID | None = None
    interview_count: int = 0


class TopicSheetOut(TopicSheet):
    pass


class TopicSheetManual(BaseModel):
    topics: list[Topic]


# ---- candidates -----------------------------------------------------------------------


class CandidateCreate(BaseModel):
    region: Region
    full_name: str
    email: str
    phone: str | None = None
    stated_years: float | None = None


class CandidateOut(Candidate):
    resume_parsed: bool = False


class ResumeProfileOut(ResumeProfile):
    pass


# ---- interviews -----------------------------------------------------------------------


class InterviewCreate(BaseModel):
    requisition_id: UUID
    candidate_id: UUID
    scheduled_at: datetime
    language: str = "en"
    # Which interviewer runs the room; omitted = the deployment default (INTERVIEW_MODE).
    interview_mode: InterviewMode | None = None


class InterviewOut(Interview):
    candidate_name: str | None = None
    requisition_title: str | None = None
    join_url: str | None = None  # only on creation / reissue
    report_id: UUID | None = None


class JoinLinkOut(BaseModel):
    interview_id: UUID
    join_url: str
    expires_at: datetime


class PlanPatch(BaseModel):
    pin_topic_ids: list[UUID] = Field(default_factory=list)
    exclude_topic_ids: list[UUID] = Field(default_factory=list)
    include_topic_ids: list[UUID] = Field(default_factory=list)


class PlanOut(InterviewPlan):
    pass


class LiveStatus(BaseModel):
    interview_id: UUID
    state: InterviewState
    elapsed_ms: int = 0
    current_topic: str | None = None
    current_level: int | None = None
    topics_done: int = 0
    topics_total: int = 0
    flags: list[IntegrityFlag] = Field(default_factory=list)
    last_agent_text: str | None = None
    updated_at: datetime


class TranscriptOut(BaseModel):
    interview_id: UUID
    segments: list[TranscriptSegment]


class PresignedUrlOut(BaseModel):
    url: str
    expires_in_seconds: int


# ---- IDV ------------------------------------------------------------------------------


class IdvCheckOut(IdvCheck):
    id_frame_url: str | None = None
    selfie_frame_url: str | None = None


class IdvDecisionIn(BaseModel):
    decision: Literal["confirmed", "rejected"]
    note: str | None = None


# ---- reports --------------------------------------------------------------------------


class TopicGradeOut(TopicGrade):
    effective_grade: Grade | None = None  # after overrides
    evidence: list[TranscriptSegment] = Field(default_factory=list)


class QAInterviewAnswerOut(BaseModel):
    position: int
    question_id: str
    question_text: str
    kind: Literal["concept", "screening"]
    answer_text: str
    definition_score: float
    why_score: float
    score: float
    red_flag: bool
    notes: str | None


class QAInterviewOut(BaseModel):
    started_at: datetime
    ended_at: datetime
    end_reason: Literal["completed", "time_limit", "candidate_left"]
    score_out_of_10: float
    answers: list[QAInterviewAnswerOut]


class ReportOut(BaseModel):
    id: UUID
    interview_id: UUID
    version: int
    status: ReportStatus
    band: ExperienceBand
    summary: str
    band_fit: BandFit
    band_fit_rationale: str
    next_steps: str
    topic_grades: list[TopicGradeOut]
    line_grades: list[LineGrade]
    integrity_flags: list[IntegrityFlag]
    idv: IdvCheckOut | None
    overrides: list[GradeOverride]
    publish_blockers: list[str] = Field(default_factory=list)
    qa_result: QAInterviewOut | None = None
    created_at: datetime
    published_by: UUID | None = None
    published_at: datetime | None = None

    @classmethod
    def from_report(cls, report: Report, **extra: Any) -> ReportOut:
        data = report.model_dump()
        data.pop("model_json", None)
        data["topic_grades"] = [TopicGradeOut(**tg.model_dump()) for tg in report.topic_grades]
        data["idv"] = IdvCheckOut(**report.idv.model_dump()) if report.idv else None
        data.update(extra)
        return cls(**data)


class OverrideIn(BaseModel):
    topic_id: UUID
    to_grade: Grade
    reason_category: OverrideReason
    reason: str = Field(min_length=10)


class PublishOut(BaseModel):
    report_id: UUID
    status: ReportStatus
    published_at: datetime | None


# ---- audit and identity ---------------------------------------------------------------


class AuditEventOut(BaseModel):
    id: UUID
    occurred_at: datetime
    actor_id: str
    action: str
    resource_type: str
    resource_id: str
    region: Region | None
    decision: str
    details: dict[str, Any]
    hash: str


class MeOut(BaseModel):
    id: str
    email: str | None
    roles: list[Role]
    regions: list[str]
    business_units: list[str]
    clearances: list[str]
    assigned_requisitions: list[UUID]
    supported_regions: list[str] = []
    feature_flags: dict[str, bool] = {}


# ---- candidate API --------------------------------------------------------------------


class CandidateJoinIn(BaseModel):
    token: str


class CandidateJoinOut(BaseModel):
    interview_id: UUID
    room_name: str
    livekit_url: str
    livekit_token: str
    candidate_first_name: str
    minutes_total: float
    recording_notice: str
    state: InterviewState


class CandidateConsentIn(BaseModel):
    recording: bool
    id_capture: bool


class CandidateEventIn(BaseModel):
    kind: Literal[
        "visibility_hidden", "visibility_visible", "focus_lost", "focus_gained", "device_change"
    ]
    at_ms: int
    details: dict[str, Any] = Field(default_factory=dict)


class CandidateStatusOut(BaseModel):
    interview_id: UUID
    state: Literal["not_started", "in_progress", "closed"]


# ---- agent / service API --------------------------------------------------------------


class AgentContextOut(BaseModel):
    """Everything the voice agent needs to run a room, fetched with a service token."""

    interview: Interview
    plan: InterviewPlan
    band: ExperienceBand
    candidate_first_name: str
    resume_summary: str
    closing_script: str
    language: str
    region: Region
    idv_attempts: int = 0
    interview_mode: InterviewMode = "plan"


class AgentQAContextOut(BaseModel):
    """What the question-bank interview needs; unlike the full context it needs no plan."""

    candidate_name: str
    candidate_first_name: str
    resume_text: str = ""
    language: str = "en"
    region: Region
    interview_state: str = "scheduled"
    closing_script: str = ""
    idv_attempts: int = 0
    interview_mode: InterviewMode = "question_bank"


class CopilotQuestionOut(BaseModel):
    """A curated question as the interviewer sees it (with the answer guide; never sent to
    a candidate)."""

    ladder_id: UUID
    topic_id: UUID
    topic_name: str
    title: str
    question: str
    level: int
    kind: Literal["seed", "follow_up"] = "seed"
    answer_guide: str | None = None
    references: list[str] = Field(default_factory=list)


class CopilotTopicOut(BaseModel):
    topic_id: UUID
    topic_name: str
    origin: str
    claims: list[str] = Field(default_factory=list)
    questions: list[CopilotQuestionOut]
    asked: int = 0


class CopilotExchangeOut(BaseModel):
    question: CopilotQuestionOut
    answer: str | None = None
    composite: float | None = None
    action: str | None = None
    at_ms: int = 0


class CopilotResumeClaimOut(BaseModel):
    kind: str
    text: str
    technologies: list[str] = Field(default_factory=list)
    years: float | None = None


class CopilotStateOut(BaseModel):
    interview_id: UUID
    interview_mode: InterviewMode
    state: InterviewState
    ready: bool
    candidate_name: str = ""
    resume_summary: str = ""
    resume_claims: list[CopilotResumeClaimOut] = Field(default_factory=list)
    topics: list[CopilotTopicOut]
    current: CopilotQuestionOut | None = None
    awaiting_answer: bool = False
    history: list[CopilotExchangeOut] = Field(default_factory=list)
    stt_provider: str = "mock"


class CopilotNextIn(BaseModel):
    choice: Literal["follow_up", "new_topic"]
    topic_id: UUID | None = None


class CopilotAnswerIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    source: Literal["typed", "transcribed"] = "typed"


class CopilotTranscriptOut(BaseModel):
    text: str
    confidence: float | None = None
    duration_ms: int = 0
    provider: str


class AgentModeOut(BaseModel):
    """Which flow the agent should run for a room, resolved by the API."""

    interview_id: UUID
    interview_mode: InterviewMode
    source: Literal["interview", "default"]


class AgentQAAnswerIn(BaseModel):
    position: int
    question_id: str
    question_text: str
    kind: Literal["concept", "screening"]
    answer_text: str = ""
    definition_score: float = Field(ge=0, le=1)
    why_score: float = Field(ge=0, le=1)
    score: float = Field(ge=0, le=2)
    red_flag: bool = False
    notes: str | None = None


class AgentQAResultIn(BaseModel):
    candidate_name: str
    started_at: datetime
    ended_at: datetime
    end_reason: Literal["completed", "time_limit", "candidate_left"]
    score_out_of_10: float = Field(ge=0, le=10)
    report_path: str | None = None
    answers: list[AgentQAAnswerIn]


class AgentBatchIn(BaseModel):
    segments: list[TranscriptSegment] = Field(default_factory=list)
    evaluations: list[dict[str, Any]] = Field(default_factory=list)
    flags: list[IntegrityFlag] = Field(default_factory=list)
    state: InterviewState | None = None
    checkpoint: dict[str, Any] | None = None
    last_agent_text: str | None = None


class AgentIdvIn(BaseModel):
    attempt: int
    provider: str
    verdict: IdvVerdictKind
    reason_codes: list[str] = Field(default_factory=list)
    match_score: float | None = None
    id_frame_key: str | None = None
    selfie_frame_key: str | None = None
    payload_hash: str = ""


class AgentRecordingIn(BaseModel):
    bucket: str
    object_key: str
    transcript_key: str | None = None
    duration_ms: int | None = None
    egress_id: str | None = None
    checksum: str | None = None


# ---- additive schemas (API implementation) -------------------------------------------


class AgentStateIn(BaseModel):
    """Body of ``POST /agent/v1/interviews/{id}/state``."""

    state: InterviewState


class RunStatusOut(BaseModel):
    """Returned (202) when a workflow task has not settled within the request budget."""

    run_id: str
    state: Literal["pending", "running", "succeeded", "failed", "unknown"]
    error: str | None = None


class AuditChainOut(BaseModel):
    ok: bool
    checked: int
    broken_at: UUID | None = None


class CandidateAckOut(BaseModel):
    ok: bool = True
    flags_created: int = 0


class CandidateRejoinIn(BaseModel):
    token: str


__all__ = [name for name in dir() if name[0].isupper()] + ["RequisitionStatus", "PlanItem"]
