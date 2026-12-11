"""Line grades, topic grades, reports and overrides."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select

from interview_agent.core.levels import Confidence, ExperienceBand, Grade
from interview_agent.core.models import (
    BandFit,
    GradeOverride,
    LineGrade,
    Report,
    ReportStatus,
    TopicGrade,
)
from interview_agent.db.models import (
    GradeOverrideRow,
    InterviewRow,
    LineGradeRow,
    ReportRow,
    TopicGradeRow,
)
from interview_agent.db.repositories.base import Repository


def row_to_line_grade(row: LineGradeRow) -> LineGrade:
    return LineGrade(
        id=row.id,
        interview_id=row.interview_id,
        topic_id=row.topic_id,
        ladder_id=row.ladder_id,
        ladder_title=row.ladder_title,
        deepest_level=row.deepest_level,
        per_level_scores={int(k): float(v) for k, v in (row.per_level_scores or {}).items()},
        evidence_segment_ids=list(row.evidence_segment_ids or []),
        scored_answers=row.scored_answers,
        notes=row.notes,
        source=row.source,
    )


def row_to_topic_grade(row: TopicGradeRow) -> TopicGrade:
    return TopicGrade(
        id=row.id,
        interview_id=row.interview_id,
        topic_id=row.topic_id,
        topic_name=row.topic_name,
        level=row.level,
        grade=Grade(row.grade),
        confidence=Confidence(row.confidence),
        disagreement=row.disagreement,
        strengths=list(row.strengths or []),
        gaps=list(row.gaps or []),
        narrative=row.narrative,
        evidence_segment_ids=list(row.evidence_segment_ids or []),
        source=row.source,
    )


def row_to_override(row: GradeOverrideRow) -> GradeOverride:
    return GradeOverride(
        id=row.id,
        report_id=row.report_id,
        topic_id=row.topic_id,
        from_grade=Grade(row.from_grade),
        to_grade=Grade(row.to_grade),
        reason_category=row.reason_category,
        reason=row.reason,
        reviewer_id=row.reviewer_id,
        created_at=row.created_at,
    )


def row_to_report(
    row: ReportRow,
    *,
    topic_grades: list[TopicGrade] | None = None,
    line_grades: list[LineGrade] | None = None,
    overrides: list[GradeOverride] | None = None,
) -> Report:
    return Report(
        id=row.id,
        interview_id=row.interview_id,
        version=row.version,
        status=ReportStatus(row.status),
        band=ExperienceBand(row.band),
        summary=row.summary,
        band_fit=BandFit(row.band_fit),
        band_fit_rationale=row.band_fit_rationale,
        topic_grades=topic_grades or [],
        line_grades=line_grades or [],
        overrides=overrides or [],
        next_steps=row.next_steps,
        model_json=row.model_json or {},
        created_at=row.created_at,
        published_by=row.published_by,
        published_at=row.published_at,
    )


class GradingRepository(Repository):
    # ---- grades -----------------------------------------------------------------------

    async def replace_line_grades(
        self,
        interview: InterviewRow,
        grades: list[LineGrade],
        *,
        source: str,
        topic_id: UUID | None = None,
    ) -> None:
        stmt = delete(LineGradeRow).where(
            LineGradeRow.interview_id == interview.id, LineGradeRow.source == source
        )
        if topic_id is not None:
            stmt = stmt.where(LineGradeRow.topic_id == topic_id)
        await self.session.execute(stmt)
        for g in grades:
            self.session.add(
                LineGradeRow(
                    id=g.id,
                    interview_id=interview.id,
                    region=interview.region,
                    topic_id=g.topic_id,
                    ladder_id=g.ladder_id,
                    ladder_title=g.ladder_title,
                    deepest_level=g.deepest_level,
                    per_level_scores={str(k): v for k, v in g.per_level_scores.items()},
                    evidence_segment_ids=list(g.evidence_segment_ids),
                    scored_answers=g.scored_answers,
                    notes=g.notes,
                    source=source,
                )
            )
        await self.session.flush()

    async def replace_topic_grades(
        self,
        interview: InterviewRow,
        grades: list[TopicGrade],
        *,
        source: str,
        topic_id: UUID | None = None,
    ) -> None:
        stmt = delete(TopicGradeRow).where(
            TopicGradeRow.interview_id == interview.id, TopicGradeRow.source == source
        )
        if topic_id is not None:
            stmt = stmt.where(TopicGradeRow.topic_id == topic_id)
        await self.session.execute(stmt)
        for g in grades:
            self.session.add(
                TopicGradeRow(
                    id=g.id,
                    interview_id=interview.id,
                    region=interview.region,
                    topic_id=g.topic_id,
                    topic_name=g.topic_name,
                    level=g.level,
                    grade=g.grade.value,
                    confidence=g.confidence.value,
                    disagreement=g.disagreement,
                    strengths=list(g.strengths),
                    gaps=list(g.gaps),
                    narrative=g.narrative,
                    evidence_segment_ids=list(g.evidence_segment_ids),
                    source=source,
                )
            )
        await self.session.flush()

    async def list_line_grades(
        self, interview_id: UUID, *, source: str | None = None
    ) -> list[LineGradeRow]:
        stmt = select(LineGradeRow).where(LineGradeRow.interview_id == interview_id)
        if source:
            stmt = stmt.where(LineGradeRow.source == source)
        return list((await self.session.execute(self._scoped(stmt, LineGradeRow.region))).scalars())

    async def list_topic_grades(
        self, interview_id: UUID, *, source: str | None = None
    ) -> list[TopicGradeRow]:
        stmt = select(TopicGradeRow).where(TopicGradeRow.interview_id == interview_id)
        if source:
            stmt = stmt.where(TopicGradeRow.source == source)
        return list(
            (await self.session.execute(self._scoped(stmt, TopicGradeRow.region))).scalars()
        )

    # ---- reports ----------------------------------------------------------------------

    async def get_report(self, report_id: UUID, *, for_update: bool = False) -> ReportRow | None:
        stmt = select(ReportRow).where(ReportRow.id == report_id)
        if for_update:
            stmt = stmt.with_for_update()
        return (
            await self.session.execute(self._scoped(stmt, ReportRow.region))
        ).scalar_one_or_none()

    async def latest_report(self, interview_id: UUID) -> ReportRow | None:
        stmt = (
            select(ReportRow)
            .where(ReportRow.interview_id == interview_id)
            .order_by(ReportRow.version.desc())
            .limit(1)
        )
        return (
            await self.session.execute(self._scoped(stmt, ReportRow.region))
        ).scalar_one_or_none()

    async def save_report(self, interview: InterviewRow, report: Report) -> ReportRow:
        current = (
            await self.session.execute(
                select(func.max(ReportRow.version)).where(ReportRow.interview_id == interview.id)
            )
        ).scalar_one()
        version = (current or 0) + 1
        report.version = version
        row = ReportRow(
            id=report.id,
            interview_id=interview.id,
            region=interview.region,
            version=version,
            status=report.status.value,
            band=report.band.value,
            summary=report.summary,
            band_fit=report.band_fit.value,
            band_fit_rationale=report.band_fit_rationale,
            next_steps=report.next_steps,
            model_json=report.model_json,
            published_by=report.published_by,
            published_at=report.published_at,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def add_override(self, report: ReportRow, override: GradeOverride) -> GradeOverrideRow:
        row = GradeOverrideRow(
            id=override.id,
            report_id=report.id,
            region=report.region,
            topic_id=override.topic_id,
            from_grade=override.from_grade.value,
            to_grade=override.to_grade.value,
            reason_category=override.reason_category,
            reason=override.reason,
            reviewer_id=override.reviewer_id,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_overrides(self, report_id: UUID) -> list[GradeOverrideRow]:
        stmt = (
            select(GradeOverrideRow)
            .where(GradeOverrideRow.report_id == report_id)
            .order_by(GradeOverrideRow.created_at)
        )
        return list(
            (await self.session.execute(self._scoped(stmt, GradeOverrideRow.region))).scalars()
        )

    async def load_report(self, row: ReportRow) -> Report:
        """Assemble the domain report from its rows (grades prefer ``post``, then ``live``)."""
        topic_rows = await self.list_topic_grades(row.interview_id)
        by_topic: dict[UUID, TopicGradeRow] = {}
        for tg in topic_rows:
            existing = by_topic.get(tg.topic_id)
            if existing is None or (existing.source == "live" and tg.source == "post"):
                by_topic[tg.topic_id] = tg
        merged = row.model_json.get("merged_topic_grades") if row.model_json else None
        topic_grades: list[TopicGrade]
        if isinstance(merged, list) and merged:
            topic_grades = [TopicGrade.model_validate(m) for m in merged]
        else:
            topic_grades = [row_to_topic_grade(tg) for tg in by_topic.values()]
        line_grades = [
            row_to_line_grade(lg) for lg in await self.list_line_grades(row.interview_id)
        ]
        overrides = [row_to_override(o) for o in await self.list_overrides(row.id)]
        return row_to_report(
            row, topic_grades=topic_grades, line_grades=line_grades, overrides=overrides
        )

    @staticmethod
    def effective_grades(report: Report) -> dict[UUID, Grade]:
        """Latest override per topic wins over the model grade."""
        effective: dict[UUID, Grade] = {tg.topic_id: tg.grade for tg in report.topic_grades}
        for override in sorted(report.overrides, key=lambda o: o.created_at):
            effective[override.topic_id] = override.to_grade
        return effective

    @staticmethod
    def as_json(value: Any) -> Any:
        return value
