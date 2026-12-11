"""Question-bank interview results (``interview_agent.qa_interview``).

Revision ID: 0002_qa_interviews
Revises: 0001_initial
Create Date: 2026-11-26 00:00:00 UTC

Two tables: one row per finished interview and one per asked question. They hold candidate
data, so they carry ``region`` and get the same region row-level-security policy as the
tables in ``0001_initial`` (``app_region_allows`` is created there).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_qa_interviews"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RLS_TABLES = ("qa_interviews", "qa_interview_answers")


def upgrade() -> None:
    op.create_table(
        "qa_interviews",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "interview_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("interviews.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("region", sa.String(length=32), nullable=False),
        sa.Column("candidate_name", sa.String(length=200), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_reason", sa.String(length=20), nullable=False),
        sa.Column("score_out_of_10", sa.Float(), nullable=False),
        sa.Column("report_path", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "end_reason IN ('completed', 'time_limit', 'candidate_left')",
            name="ck_qa_interviews_end_reason",
        ),
        sa.CheckConstraint(
            "score_out_of_10 >= 0 AND score_out_of_10 <= 10", name="ck_qa_interviews_score"
        ),
    )
    op.create_index("ix_qa_interviews_region", "qa_interviews", ["region"])
    op.create_index("ix_qa_interviews_interview_id", "qa_interviews", ["interview_id"])
    op.create_index("ix_qa_interviews_started_at", "qa_interviews", ["started_at"])

    op.create_table(
        "qa_interview_answers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "qa_interview_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("qa_interviews.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("region", sa.String(length=32), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("question_id", sa.String(length=80), nullable=False),
        sa.Column("question_text", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("answer_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("definition_score", sa.Float(), nullable=False),
        sa.Column("why_score", sa.Float(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("red_flag", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.UniqueConstraint("qa_interview_id", "position", name="uq_qa_interview_answers_pos"),
        sa.CheckConstraint("kind IN ('concept', 'screening')", name="ck_qa_answers_kind"),
    )
    op.create_index(
        "ix_qa_interview_answers_qa_interview_id", "qa_interview_answers", ["qa_interview_id"]
    )
    op.create_index("ix_qa_interview_answers_region", "qa_interview_answers", ["region"])

    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_region_scope ON {table} FOR ALL "
            f"USING (app_region_allows(region)) WITH CHECK (app_region_allows(region))"
        )


def downgrade() -> None:
    for table in reversed(RLS_TABLES):
        op.execute(f"DROP POLICY IF EXISTS {table}_region_scope ON {table}")
    op.drop_table("qa_interview_answers")
    op.drop_table("qa_interviews")
