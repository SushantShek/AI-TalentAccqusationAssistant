"""SQLAlchemy 2.x models mirroring design doc section 13.

Every table that can hold candidate data carries a ``region`` column; row-level security
policies in the initial migration use it together with the ``app.regions`` session variable
set by :func:`interview_agent.db.session.set_region_scope`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from interview_agent.db.base import Base, created_at_col, uuid_pk

REGION_LEN = 32


class RequisitionRow(Base):
    __tablename__ = "requisitions"

    id: Mapped[uuid.UUID] = uuid_pk()
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    band: Mapped[str] = mapped_column(String(40), nullable=False)
    business_unit: Mapped[str] = mapped_column(String(120), nullable=False)
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")
    owner_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    closing_script: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active_topic_sheet_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = created_at_col()

    topic_sheets: Mapped[list[TopicSheetRow]] = relationship(
        back_populates="requisition", cascade="all, delete-orphan"
    )


class TopicSheetRow(Base):
    __tablename__ = "topic_sheets"
    __table_args__ = (UniqueConstraint("requisition_id", "version"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    requisition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("requisitions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    source_file_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_format: Mapped[str] = mapped_column(String(10), nullable=False, default="manual")
    parsed_at: Mapped[datetime] = created_at_col()

    requisition: Mapped[RequisitionRow] = relationship(back_populates="topic_sheets")
    topics: Mapped[list[TopicRow]] = relationship(
        back_populates="sheet", cascade="all, delete-orphan", order_by="TopicRow.position"
    )


class TopicRow(Base):
    __tablename__ = "topics"

    id: Mapped[uuid.UUID] = uuid_pk()
    topic_sheet_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("topic_sheets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    subtopics: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default=list)
    weight: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    must_cover: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    target_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    band_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # pgvector embedding for the planner's matching step. Stored as a float array so the
    # schema loads where the ``vector`` extension is unavailable; see migration 0001.
    embedding: Mapped[list[float] | None] = mapped_column(ARRAY(Float), nullable=True)

    sheet: Mapped[TopicSheetRow] = relationship(back_populates="topics")


class CandidateRow(Base):
    __tablename__ = "candidates"

    id: Mapped[uuid.UUID] = uuid_pk()
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    resume_file_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    stated_years: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = created_at_col()

    resume_profile: Mapped[ResumeProfileRow | None] = relationship(
        back_populates="candidate", uselist=False, cascade="all, delete-orphan"
    )


class ResumeProfileRow(Base):
    __tablename__ = "resume_profiles"

    id: Mapped[uuid.UUID] = uuid_pk()
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False, index=True)
    stated_years: Mapped[float | None] = mapped_column(Float, nullable=True)
    claims: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    parsed_at: Mapped[datetime] = created_at_col()

    candidate: Mapped[CandidateRow] = relationship(back_populates="resume_profile")


class InterviewRow(Base):
    __tablename__ = "interviews"

    id: Mapped[uuid.UUID] = uuid_pk()
    requisition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("requisitions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    topic_sheet_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("topic_sheets.id", ondelete="RESTRICT"), nullable=False
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False, index=True)
    band: Mapped[str] = mapped_column(String(40), nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="scheduled")
    room_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    language: Mapped[str] = mapped_column(String(10), nullable=False, default="en")
    # "question_bank" | "plan"; NULL = deployment default (see core.modes).
    interview_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    consent_recording: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consent_id_capture: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Last checkpoint posted by the agent; the DB fallback for the live view snapshot.
    last_checkpoint: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    last_agent_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = created_at_col()


class JoinTokenRow(Base):
    __tablename__ = "join_tokens"

    id: Mapped[uuid.UUID] = uuid_pk()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    issued_at: Mapped[datetime] = created_at_col()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class InterviewPlanRow(Base):
    __tablename__ = "interview_plans"
    __table_args__ = (UniqueConstraint("interview_id", "version"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    band: Mapped[str] = mapped_column(String(40), nullable=False)
    minutes_total: Mapped[float] = mapped_column(Float, nullable=False)
    minutes_questioning: Mapped[float] = mapped_column(Float, nullable=False)
    items: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    band_mismatch_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    generated_at: Mapped[datetime] = created_at_col()
    generated_by: Mapped[str] = mapped_column(String(40), nullable=False, default="planner")


class TranscriptSegmentRow(Base):
    __tablename__ = "transcript_segments"
    __table_args__ = (Index("ix_transcript_segments_interview_start", "interview_id", "start_ms"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False)
    speaker: Mapped[str] = mapped_column(String(12), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    interrupted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    stt_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = created_at_col()


class TurnEvaluationRow(Base):
    __tablename__ = "turn_evaluations"

    id: Mapped[uuid.UUID] = uuid_pk()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False)
    segment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    topic_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ladder_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    correctness: Mapped[float] = mapped_column(Float, nullable=False)
    depth: Mapped[float] = mapped_column(Float, nullable=False)
    specificity: Mapped[float] = mapped_column(Float, nullable=False)
    composite: Mapped[float] = mapped_column(Float, nullable=False)
    hedging: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    needs_clarification: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_quote: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    action: Mapped[str] = mapped_column(String(10), nullable=False)
    created_at: Mapped[datetime] = created_at_col()


class LineGradeRow(Base):
    __tablename__ = "line_grades"

    id: Mapped[uuid.UUID] = uuid_pk()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False)
    topic_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ladder_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ladder_title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    deepest_level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    per_level_scores: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    evidence_segment_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=False, default=list
    )
    scored_answers: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="live")


class TopicGradeRow(Base):
    __tablename__ = "topic_grades"

    id: Mapped[uuid.UUID] = uuid_pk()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False)
    topic_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    topic_name: Mapped[str] = mapped_column(String(255), nullable=False)
    level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    grade: Mapped[str] = mapped_column(String(24), nullable=False)
    confidence: Mapped[str] = mapped_column(String(10), nullable=False, default="low")
    disagreement: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    strengths: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    gaps: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    narrative: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence_segment_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=False, default=list
    )
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="live")


class ReportRow(Base):
    __tablename__ = "reports"
    __table_args__ = (UniqueConstraint("interview_id", "version"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="draft")
    band: Mapped[str] = mapped_column(String(40), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    band_fit: Mapped[str] = mapped_column(String(16), nullable=False, default="undetermined")
    band_fit_rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    next_steps: Mapped[str] = mapped_column(Text, nullable=False, default="")
    model_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = created_at_col()
    published_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class GradeOverrideRow(Base):
    __tablename__ = "grade_overrides"

    id: Mapped[uuid.UUID] = uuid_pk()
    report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reports.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False)
    topic_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    from_grade: Mapped[str] = mapped_column(String(24), nullable=False)
    to_grade: Mapped[str] = mapped_column(String(24), nullable=False)
    reason_category: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    reviewer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = created_at_col()


class IdvCheckRow(Base):
    __tablename__ = "idv_checks"

    id: Mapped[uuid.UUID] = uuid_pk()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default=list)
    match_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    id_frame_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    selfie_frame_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    payload_hash: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    reviewer_decision: Mapped[str | None] = mapped_column(String(12), nullable=True)
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reviewer_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = created_at_col()


class IntegrityFlagRow(Base):
    __tablename__ = "integrity_flags"

    id: Mapped[uuid.UUID] = uuid_pk()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = created_at_col()


class RecordingRow(Base):
    __tablename__ = "recordings"

    id: Mapped[uuid.UUID] = uuid_pk()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False)
    bucket: Mapped[str] = mapped_column(String(120), nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    transcript_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    egress_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = created_at_col()


class AuditEventRow(Base):
    __tablename__ = "audit_events"

    # ``seq`` gives the chain a total order independent of clock skew.
    seq: Mapped[int] = mapped_column(
        BigInteger, Identity(always=False), nullable=False, unique=True
    )
    id: Mapped[uuid.UUID] = uuid_pk()
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    actor_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(40), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(255), nullable=False)
    region: Mapped[str | None] = mapped_column(String(REGION_LEN), nullable=True)
    decision: Mapped[str] = mapped_column(String(6), nullable=False, default="n/a")
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    hash: Mapped[str] = mapped_column(String(64), nullable=False)


class UserRow(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = uuid_pk()
    oidc_subject: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True, unique=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    roles: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default=list)
    regions: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default=list)
    business_units: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default=list)
    clearances: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default=list)
    assigned_requisitions: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=False, default=list
    )
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default="now()", onupdate=datetime.now
    )


class CandidateEventRow(Base):
    __tablename__ = "candidate_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    at_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = created_at_col()


# Tables that can hold candidate data (row-level security is enabled on these).
PII_TABLES: tuple[str, ...] = (
    "candidates",
    "resume_profiles",
    "interviews",
    "join_tokens",
    "interview_plans",
    "transcript_segments",
    "turn_evaluations",
    "line_grades",
    "topic_grades",
    "reports",
    "grade_overrides",
    "idv_checks",
    "integrity_flags",
    "recordings",
    "candidate_events",
)


class QAInterviewRow(Base):
    """A finished question-bank interview (``interview_agent.qa_interview``)."""

    __tablename__ = "qa_interviews"

    id: Mapped[uuid.UUID] = uuid_pk()
    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False, index=True)
    candidate_name: Mapped[str] = mapped_column(String(200), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_reason: Mapped[str] = mapped_column(String(20), nullable=False)
    score_out_of_10: Mapped[float] = mapped_column(Float, nullable=False)
    report_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = created_at_col()

    answers: Mapped[list[QAInterviewAnswerRow]] = relationship(
        back_populates="interview",
        cascade="all, delete-orphan",
        order_by="QAInterviewAnswerRow.position",
    )


class QAInterviewAnswerRow(Base):
    __tablename__ = "qa_interview_answers"
    __table_args__ = (
        UniqueConstraint("qa_interview_id", "position", name="uq_qa_interview_answers_pos"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    qa_interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("qa_interviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(REGION_LEN), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    question_id: Mapped[str] = mapped_column(String(80), nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    answer_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    definition_score: Mapped[float] = mapped_column(Float, nullable=False)
    why_score: Mapped[float] = mapped_column(Float, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    red_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    interview: Mapped[QAInterviewRow] = relationship(back_populates="answers")
