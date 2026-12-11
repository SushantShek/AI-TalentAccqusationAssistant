"""Third interview format: ``copilot`` (human interviewer with the console copilot).

Revision ID: 0004_copilot_mode
Revises: 0003_interview_mode
Create Date: 2026-12-04 12:00:00 UTC

Only the check constraint on ``interviews.interview_mode`` changes; the curated question
list is an ``interview_plans`` row (JSONB) and the live state is ``interviews.last_checkpoint``.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0004_copilot_mode"
down_revision: str | None = "0003_interview_mode"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_interviews_interview_mode", "interviews", type_="check")
    op.create_check_constraint(
        "ck_interviews_interview_mode",
        "interviews",
        "interview_mode IS NULL OR interview_mode IN ('question_bank', 'plan', 'copilot')",
    )


def downgrade() -> None:
    op.execute("UPDATE interviews SET interview_mode = NULL WHERE interview_mode = 'copilot'")
    op.drop_constraint("ck_interviews_interview_mode", "interviews", type_="check")
    op.create_check_constraint(
        "ck_interviews_interview_mode",
        "interviews",
        "interview_mode IS NULL OR interview_mode IN ('question_bank', 'plan')",
    )
