"""Interview aggregate: interviews, join tokens, plans, transcript, evaluations, flags,
recordings and candidate browser events."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from interview_agent.core.levels import ExperienceBand, LadderAction
from interview_agent.core.models import (
    IntegrityFlag,
    IntegrityFlagKind,
    Interview,
    InterviewPlan,
    InterviewState,
    PlanItem,
    Recording,
    Region,
    Speaker,
    TranscriptSegment,
    TurnEvaluation,
    utcnow,
)
from interview_agent.core.state import assert_transition
from interview_agent.db.models import (
    CandidateEventRow,
    IntegrityFlagRow,
    InterviewPlanRow,
    InterviewRow,
    JoinTokenRow,
    RecordingRow,
    TranscriptSegmentRow,
    TurnEvaluationRow,
)
from interview_agent.db.repositories.base import Repository


def row_to_interview(row: InterviewRow) -> Interview:
    return Interview(
        id=row.id,
        requisition_id=row.requisition_id,
        candidate_id=row.candidate_id,
        topic_sheet_id=row.topic_sheet_id,
        region=Region(row.region),
        band=ExperienceBand(row.band),
        scheduled_at=row.scheduled_at,
        state=InterviewState(row.state),
        room_name=row.room_name,
        started_at=row.started_at,
        ended_at=row.ended_at,
        language=row.language,
        interview_mode=row.interview_mode,  # type: ignore[arg-type,unused-ignore]
        created_at=row.created_at,
    )


def row_to_plan(row: InterviewPlanRow) -> InterviewPlan:
    return InterviewPlan(
        id=row.id,
        interview_id=row.interview_id,
        version=row.version,
        band=ExperienceBand(row.band),
        minutes_total=row.minutes_total,
        minutes_questioning=row.minutes_questioning,
        items=[PlanItem.model_validate(i) for i in row.items or []],
        band_mismatch_note=row.band_mismatch_note,
        generated_at=row.generated_at,
        generated_by=row.generated_by,
    )


def row_to_segment(row: TranscriptSegmentRow) -> TranscriptSegment:
    return TranscriptSegment(
        id=row.id,
        interview_id=row.interview_id,
        speaker=Speaker(row.speaker),
        text=row.text,
        start_ms=row.start_ms,
        end_ms=row.end_ms,
        interrupted=row.interrupted,
        stt_confidence=row.stt_confidence,
        created_at=row.created_at,
    )


def row_to_flag(row: IntegrityFlagRow) -> IntegrityFlag:
    return IntegrityFlag(
        id=row.id,
        interview_id=row.interview_id,
        kind=IntegrityFlagKind(row.kind),
        start_ms=row.start_ms,
        end_ms=row.end_ms,
        confidence=row.confidence,
        details=row.details or {},
        created_at=row.created_at,
    )


def row_to_recording(row: RecordingRow) -> Recording:
    return Recording(
        id=row.id,
        interview_id=row.interview_id,
        bucket=row.bucket,
        object_key=row.object_key,
        transcript_key=row.transcript_key,
        duration_ms=row.duration_ms,
        egress_id=row.egress_id,
        checksum=row.checksum,
        created_at=row.created_at,
    )


def row_to_evaluation(row: TurnEvaluationRow) -> TurnEvaluation:
    return TurnEvaluation(
        id=row.id,
        interview_id=row.interview_id,
        segment_id=row.segment_id,
        topic_id=row.topic_id,
        ladder_id=row.ladder_id,
        level=row.level,
        correctness=row.correctness,
        depth=row.depth,
        specificity=row.specificity,
        hedging=row.hedging,
        needs_clarification=row.needs_clarification,
        evidence_quote=row.evidence_quote,
        notes=row.notes,
        action=LadderAction(row.action),
        created_at=row.created_at,
    )


class InterviewRepository(Repository):
    # ---- interviews -------------------------------------------------------------------

    async def create(self, interview: Interview) -> InterviewRow:
        row = InterviewRow(
            id=interview.id,
            requisition_id=interview.requisition_id,
            candidate_id=interview.candidate_id,
            topic_sheet_id=interview.topic_sheet_id,
            region=interview.region.value,
            band=interview.band.value,
            scheduled_at=interview.scheduled_at,
            state=interview.state.value,
            room_name=interview.room_name,
            language=interview.language,
            interview_mode=interview.interview_mode,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get(self, interview_id: UUID, *, for_update: bool = False) -> InterviewRow | None:
        stmt = select(InterviewRow).where(InterviewRow.id == interview_id)
        if for_update:
            stmt = stmt.with_for_update()
        return (
            await self.session.execute(self._scoped(stmt, InterviewRow.region))
        ).scalar_one_or_none()

    async def list_all(
        self,
        *,
        requisition_id: UUID | None = None,
        candidate_id: UUID | None = None,
        state: str | None = None,
        limit: int = 100,
    ) -> list[InterviewRow]:
        stmt = select(InterviewRow).order_by(InterviewRow.scheduled_at.desc()).limit(limit)
        if requisition_id:
            stmt = stmt.where(InterviewRow.requisition_id == requisition_id)
        if candidate_id:
            stmt = stmt.where(InterviewRow.candidate_id == candidate_id)
        if state:
            stmt = stmt.where(InterviewRow.state == state)
        return list((await self.session.execute(self._scoped(stmt, InterviewRow.region))).scalars())

    async def transition(self, row: InterviewRow, target: InterviewState) -> InterviewRow:
        """Move the interview to ``target``; raises :class:`InvalidTransition` otherwise."""
        current = InterviewState(row.state)
        if current == target:
            return row
        assert_transition(current, target)
        row.state = target.value
        now = utcnow()
        if target == InterviewState.LOBBY and row.started_at is None:
            row.started_at = now
        if target in {InterviewState.ENDED, InterviewState.ABORTED} and row.ended_at is None:
            row.ended_at = now
        await self.session.flush()
        return row

    # ---- join tokens --------------------------------------------------------------------

    async def add_join_token(
        self, interview: InterviewRow, token_hash: str, expires_at: datetime
    ) -> JoinTokenRow:
        row = JoinTokenRow(
            interview_id=interview.id,
            region=interview.region,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get_join_token(
        self, token_hash: str, *, for_update: bool = False
    ) -> JoinTokenRow | None:
        stmt = select(JoinTokenRow).where(JoinTokenRow.token_hash == token_hash)
        if for_update:
            stmt = stmt.with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def revoke_join_tokens(self, interview_id: UUID) -> None:
        await self.session.execute(
            update(JoinTokenRow)
            .where(JoinTokenRow.interview_id == interview_id, JoinTokenRow.used_at.is_(None))
            .values(revoked=True)
        )

    # ---- plans ----------------------------------------------------------------------------

    async def latest_plan(self, interview_id: UUID) -> InterviewPlanRow | None:
        stmt = (
            select(InterviewPlanRow)
            .where(InterviewPlanRow.interview_id == interview_id)
            .order_by(InterviewPlanRow.version.desc())
            .limit(1)
        )
        return (
            await self.session.execute(self._scoped(stmt, InterviewPlanRow.region))
        ).scalar_one_or_none()

    async def save_plan(self, interview: InterviewRow, plan: InterviewPlan) -> InterviewPlanRow:
        current = (
            await self.session.execute(
                select(func.max(InterviewPlanRow.version)).where(
                    InterviewPlanRow.interview_id == interview.id
                )
            )
        ).scalar_one()
        version = (current or 0) + 1
        plan.version = version
        row = InterviewPlanRow(
            id=plan.id,
            interview_id=interview.id,
            region=interview.region,
            version=version,
            band=plan.band.value,
            minutes_total=plan.minutes_total,
            minutes_questioning=plan.minutes_questioning,
            items=[i.model_dump(mode="json") for i in plan.items],
            band_mismatch_note=plan.band_mismatch_note,
            generated_by=plan.generated_by,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    # ---- transcript, evaluations, flags -------------------------------------------------

    async def add_segments(self, interview: InterviewRow, segments: list[TranscriptSegment]) -> int:
        """Idempotent insert (segment ids come from the agent)."""
        if not segments:
            return 0
        values = [
            {
                "id": s.id,
                "interview_id": interview.id,
                "region": interview.region,
                "speaker": s.speaker.value,
                "text": s.text,
                "start_ms": s.start_ms,
                "end_ms": s.end_ms,
                "interrupted": s.interrupted,
                "stt_confidence": s.stt_confidence,
                "created_at": s.created_at,
            }
            for s in segments
        ]
        stmt = (
            insert(TranscriptSegmentRow)
            .values(values)
            .on_conflict_do_nothing(index_elements=["id"])
        )
        result = await self.session.execute(stmt)
        return int(getattr(result, "rowcount", 0) or 0)

    async def list_segments(self, interview_id: UUID) -> list[TranscriptSegmentRow]:
        stmt = (
            select(TranscriptSegmentRow)
            .where(TranscriptSegmentRow.interview_id == interview_id)
            .order_by(TranscriptSegmentRow.start_ms, TranscriptSegmentRow.created_at)
        )
        return list(
            (await self.session.execute(self._scoped(stmt, TranscriptSegmentRow.region))).scalars()
        )

    async def add_evaluations(
        self, interview: InterviewRow, evaluations: list[TurnEvaluation]
    ) -> int:
        if not evaluations:
            return 0
        values = [
            {
                "id": e.id,
                "interview_id": interview.id,
                "region": interview.region,
                "segment_id": e.segment_id,
                "topic_id": e.topic_id,
                "ladder_id": e.ladder_id,
                "level": e.level,
                "correctness": e.correctness,
                "depth": e.depth,
                "specificity": e.specificity,
                "composite": e.composite,
                "hedging": e.hedging,
                "needs_clarification": e.needs_clarification,
                "evidence_quote": e.evidence_quote,
                "notes": e.notes,
                "action": e.action.value,
                "created_at": e.created_at,
            }
            for e in evaluations
        ]
        stmt = (
            insert(TurnEvaluationRow).values(values).on_conflict_do_nothing(index_elements=["id"])
        )
        result = await self.session.execute(stmt)
        return int(getattr(result, "rowcount", 0) or 0)

    async def list_evaluations(self, interview_id: UUID) -> list[TurnEvaluationRow]:
        stmt = (
            select(TurnEvaluationRow)
            .where(TurnEvaluationRow.interview_id == interview_id)
            .order_by(TurnEvaluationRow.created_at)
        )
        return list(
            (await self.session.execute(self._scoped(stmt, TurnEvaluationRow.region))).scalars()
        )

    async def add_flags(self, interview: InterviewRow, flags: list[IntegrityFlag]) -> int:
        if not flags:
            return 0
        values = [
            {
                "id": f.id,
                "interview_id": interview.id,
                "region": interview.region,
                "kind": f.kind.value,
                "start_ms": f.start_ms,
                "end_ms": f.end_ms,
                "confidence": f.confidence,
                "details": f.details,
                "created_at": f.created_at,
            }
            for f in flags
        ]
        stmt = insert(IntegrityFlagRow).values(values).on_conflict_do_nothing(index_elements=["id"])
        result = await self.session.execute(stmt)
        return int(getattr(result, "rowcount", 0) or 0)

    async def list_flags(self, interview_id: UUID) -> list[IntegrityFlagRow]:
        stmt = (
            select(IntegrityFlagRow)
            .where(IntegrityFlagRow.interview_id == interview_id)
            .order_by(IntegrityFlagRow.start_ms)
        )
        return list(
            (await self.session.execute(self._scoped(stmt, IntegrityFlagRow.region))).scalars()
        )

    # ---- recordings -----------------------------------------------------------------------

    async def get_recording(self, interview_id: UUID) -> RecordingRow | None:
        stmt = select(RecordingRow).where(RecordingRow.interview_id == interview_id)
        return (
            await self.session.execute(self._scoped(stmt, RecordingRow.region))
        ).scalar_one_or_none()

    async def upsert_recording(self, interview: InterviewRow, recording: Recording) -> RecordingRow:
        row = await self.get_recording(interview.id)
        if row is None:
            row = RecordingRow(id=recording.id, interview_id=interview.id, region=interview.region)
            self.session.add(row)
        row.bucket = recording.bucket
        row.object_key = recording.object_key
        row.transcript_key = recording.transcript_key
        row.duration_ms = recording.duration_ms
        row.egress_id = recording.egress_id
        row.checksum = recording.checksum
        await self.session.flush()
        return row

    # ---- candidate browser events -------------------------------------------------------

    async def add_candidate_event(
        self, interview: InterviewRow, kind: str, at_ms: int, details: dict[str, Any]
    ) -> CandidateEventRow:
        row = CandidateEventRow(
            interview_id=interview.id,
            region=interview.region,
            kind=kind,
            at_ms=at_ms,
            details=details,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def last_candidate_event(
        self, interview_id: UUID, kinds: tuple[str, ...]
    ) -> CandidateEventRow | None:
        stmt = (
            select(CandidateEventRow)
            .where(
                CandidateEventRow.interview_id == interview_id, CandidateEventRow.kind.in_(kinds)
            )
            .order_by(CandidateEventRow.at_ms.desc(), CandidateEventRow.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()
