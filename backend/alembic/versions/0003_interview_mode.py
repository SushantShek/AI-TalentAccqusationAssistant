"""Per-interview mode: ``question_bank`` or ``plan``.

Revision ID: 0003_interview_mode
Revises: 0002_qa_interviews
Create Date: 2026-12-04 00:00:00 UTC

Nullable: rows created before this column follow the deployment default
(``Settings.interview_mode``), exactly as they did before.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_interview_mode"
down_revision: str | None = "0002_qa_interviews"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("interviews", sa.Column("interview_mode", sa.String(length=20), nullable=True))
    op.create_check_constraint(
        "ck_interviews_interview_mode",
        "interviews",
        "interview_mode IS NULL OR interview_mode IN ('question_bank', 'plan')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_interviews_interview_mode", "interviews", type_="check")
    op.drop_column("interviews", "interview_mode")
