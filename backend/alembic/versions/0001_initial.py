"""Initial schema: design doc section 13, row-level security by region, audit chain.

Revision ID: 0001_initial
Revises:
Create Date: 2026-10-29 00:00:00 UTC

Row-level security (best effort, documented here):

* ``app.regions`` is a transaction-local session variable set by the API from the caller's
  region claims (``set_config('app.regions', 'ap-south-1,eu-central-1', true)``). ``global``
  or an unset/empty value disables filtering (service token, workers, migrations, seeds).
* :func:`app_region_allows` reads it with ``current_setting('app.regions', true)`` (the
  ``true`` makes a missing setting return NULL instead of raising) and every table that can
  hold candidate data gets a ``FOR ALL`` policy using it for both ``USING`` and ``WITH CHECK``.
* Policies are enabled and forced, but Postgres superusers and roles with ``BYPASSRLS`` are
  never subject to RLS. The docker-compose user ``interview`` is a superuser, so locally the
  application-level region filter in the repositories is the effective boundary; in staging
  and production the API must connect as a non-superuser role that owns no ``BYPASSRLS``.
* The ``vector`` extension (pgvector) is created when the server ships it; the embedding
  columns are plain ``double precision[]`` so the schema also loads where it is absent.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PII_TABLES = (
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


def _uuid() -> postgresql.UUID:
    return postgresql.UUID(as_uuid=True)


def _ts() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def _region() -> sa.Column:
    return sa.Column("region", sa.String(length=32), nullable=False)


def _interview_fk(name: str = "interview_id") -> sa.Column:
    return sa.Column(
        name, _uuid(), sa.ForeignKey("interviews.id", ondelete="CASCADE"), nullable=False
    )


def upgrade() -> None:
    # ---- extensions -------------------------------------------------------------------
    op.execute(
        """
        DO $$
        BEGIN
            CREATE EXTENSION IF NOT EXISTS vector;
        EXCEPTION WHEN OTHERS THEN
            RAISE NOTICE 'pgvector extension unavailable on this server; embeddings stay float[]';
        END
        $$;
        """
    )
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")

    # ---- requisitions, topic sheets, topics -------------------------------------------
    op.create_table(
        "requisitions",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("band", sa.String(length=40), nullable=False),
        sa.Column("business_unit", sa.String(length=120), nullable=False),
        _region(),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="open"),
        sa.Column("owner_id", _uuid(), nullable=True),
        sa.Column("closing_script", sa.Text(), nullable=False, server_default=""),
        sa.Column("active_topic_sheet_id", _uuid(), nullable=True),
        sa.Column("created_at", _ts(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_requisitions_region", "requisitions", ["region"])

    op.create_table(
        "topic_sheets",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "requisition_id",
            _uuid(),
            sa.ForeignKey("requisitions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        _region(),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("source_file_key", sa.String(length=512), nullable=True),
        sa.Column("source_format", sa.String(length=10), nullable=False, server_default="manual"),
        sa.Column("parsed_at", _ts(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("requisition_id", "version", name="uq_topic_sheets_requisition_id"),
    )
    op.create_index("ix_topic_sheets_requisition_id", "topic_sheets", ["requisition_id"])
    op.create_index("ix_topic_sheets_region", "topic_sheets", ["region"])

    op.create_table(
        "topics",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "topic_sheet_id",
            _uuid(),
            sa.ForeignKey("topic_sheets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("subtopics", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"),
        sa.Column("weight", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("must_cover", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("target_depth", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("band_notes", sa.Text(), nullable=True),
        sa.Column("embedding", postgresql.ARRAY(sa.Float()), nullable=True),
    )
    op.create_index("ix_topics_topic_sheet_id", "topics", ["topic_sheet_id"])

    # ---- candidates -------------------------------------------------------------------
    op.create_table(
        "candidates",
        sa.Column("id", _uuid(), primary_key=True),
        _region(),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("phone", sa.String(length=40), nullable=True),
        sa.Column("resume_file_key", sa.String(length=512), nullable=True),
        sa.Column("stated_years", sa.Float(), nullable=True),
        sa.Column("created_at", _ts(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_candidates_region", "candidates", ["region"])
    op.create_index("ix_candidates_email", "candidates", ["email"])

    op.create_table(
        "resume_profiles",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "candidate_id",
            _uuid(),
            sa.ForeignKey("candidates.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        _region(),
        sa.Column("stated_years", sa.Float(), nullable=True),
        sa.Column("claims", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("parsed_at", _ts(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_resume_profiles_region", "resume_profiles", ["region"])

    # ---- interviews -------------------------------------------------------------------
    op.create_table(
        "interviews",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "requisition_id",
            _uuid(),
            sa.ForeignKey("requisitions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "candidate_id",
            _uuid(),
            sa.ForeignKey("candidates.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "topic_sheet_id",
            _uuid(),
            sa.ForeignKey("topic_sheets.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        _region(),
        sa.Column("band", sa.String(length=40), nullable=False),
        sa.Column("scheduled_at", _ts(), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False, server_default="scheduled"),
        sa.Column("room_name", sa.String(length=120), nullable=True),
        sa.Column("started_at", _ts(), nullable=True),
        sa.Column("ended_at", _ts(), nullable=True),
        sa.Column("language", sa.String(length=10), nullable=False, server_default="en"),
        sa.Column("consent_recording", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("consent_id_capture", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("consent_at", _ts(), nullable=True),
        sa.Column("last_checkpoint", postgresql.JSONB(), nullable=True),
        sa.Column("last_agent_text", sa.Text(), nullable=True),
        sa.Column("created_at", _ts(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_interviews_requisition_id", "interviews", ["requisition_id"])
    op.create_index("ix_interviews_candidate_id", "interviews", ["candidate_id"])
    op.create_index("ix_interviews_region", "interviews", ["region"])

    op.create_table(
        "join_tokens",
        sa.Column("id", _uuid(), primary_key=True),
        _interview_fk(),
        _region(),
        sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("issued_at", _ts(), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", _ts(), nullable=False),
        sa.Column("used_at", _ts(), nullable=True),
        sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_join_tokens_interview_id", "join_tokens", ["interview_id"])

    op.create_table(
        "interview_plans",
        sa.Column("id", _uuid(), primary_key=True),
        _interview_fk(),
        _region(),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("band", sa.String(length=40), nullable=False),
        sa.Column("minutes_total", sa.Float(), nullable=False),
        sa.Column("minutes_questioning", sa.Float(), nullable=False),
        sa.Column("items", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("band_mismatch_note", sa.Text(), nullable=True),
        sa.Column("generated_at", _ts(), nullable=False, server_default=sa.func.now()),
        sa.Column("generated_by", sa.String(length=40), nullable=False, server_default="planner"),
        sa.UniqueConstraint("interview_id", "version", name="uq_interview_plans_interview_id"),
    )
    op.create_index("ix_interview_plans_interview_id", "interview_plans", ["interview_id"])

    op.create_table(
        "transcript_segments",
        sa.Column("id", _uuid(), primary_key=True),
        _interview_fk(),
        _region(),
        sa.Column("speaker", sa.String(length=12), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column("interrupted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("stt_confidence", sa.Float(), nullable=True),
        sa.Column("created_at", _ts(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_transcript_segments_interview_start",
        "transcript_segments",
        ["interview_id", "start_ms"],
    )

    op.create_table(
        "turn_evaluations",
        sa.Column("id", _uuid(), primary_key=True),
        _interview_fk(),
        _region(),
        sa.Column("segment_id", _uuid(), nullable=False),
        sa.Column("topic_id", _uuid(), nullable=False),
        sa.Column("ladder_id", _uuid(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("correctness", sa.Float(), nullable=False),
        sa.Column("depth", sa.Float(), nullable=False),
        sa.Column("specificity", sa.Float(), nullable=False),
        sa.Column("composite", sa.Float(), nullable=False),
        sa.Column("hedging", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("needs_clarification", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("evidence_quote", sa.Text(), nullable=False, server_default=""),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("action", sa.String(length=10), nullable=False),
        sa.Column("created_at", _ts(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_turn_evaluations_interview_id", "turn_evaluations", ["interview_id"])

    # ---- grades and reports -----------------------------------------------------------
    op.create_table(
        "line_grades",
        sa.Column("id", _uuid(), primary_key=True),
        _interview_fk(),
        _region(),
        sa.Column("topic_id", _uuid(), nullable=False),
        sa.Column("ladder_id", _uuid(), nullable=False),
        sa.Column("ladder_title", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("deepest_level", sa.Integer(), nullable=True),
        sa.Column("per_level_scores", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column(
            "evidence_segment_ids", postgresql.ARRAY(_uuid()), nullable=False, server_default="{}"
        ),
        sa.Column("scored_answers", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("source", sa.String(length=10), nullable=False, server_default="live"),
    )
    op.create_index("ix_line_grades_interview_id", "line_grades", ["interview_id"])

    op.create_table(
        "topic_grades",
        sa.Column("id", _uuid(), primary_key=True),
        _interview_fk(),
        _region(),
        sa.Column("topic_id", _uuid(), nullable=False),
        sa.Column("topic_name", sa.String(length=255), nullable=False),
        sa.Column("level", sa.Integer(), nullable=True),
        sa.Column("grade", sa.String(length=24), nullable=False),
        sa.Column("confidence", sa.String(length=10), nullable=False, server_default="low"),
        sa.Column("disagreement", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("strengths", postgresql.ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("gaps", postgresql.ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("narrative", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "evidence_segment_ids", postgresql.ARRAY(_uuid()), nullable=False, server_default="{}"
        ),
        sa.Column("source", sa.String(length=10), nullable=False, server_default="live"),
    )
    op.create_index("ix_topic_grades_interview_id", "topic_grades", ["interview_id"])

    op.create_table(
        "reports",
        sa.Column("id", _uuid(), primary_key=True),
        _interview_fk(),
        _region(),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(length=12), nullable=False, server_default="draft"),
        sa.Column("band", sa.String(length=40), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("band_fit", sa.String(length=16), nullable=False, server_default="undetermined"),
        sa.Column("band_fit_rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column("next_steps", sa.Text(), nullable=False, server_default=""),
        sa.Column("model_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", _ts(), nullable=False, server_default=sa.func.now()),
        sa.Column("published_by", _uuid(), nullable=True),
        sa.Column("published_at", _ts(), nullable=True),
        sa.UniqueConstraint("interview_id", "version", name="uq_reports_interview_id"),
    )
    op.create_index("ix_reports_interview_id", "reports", ["interview_id"])

    op.create_table(
        "grade_overrides",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "report_id", _uuid(), sa.ForeignKey("reports.id", ondelete="CASCADE"), nullable=False
        ),
        _region(),
        sa.Column("topic_id", _uuid(), nullable=False),
        sa.Column("from_grade", sa.String(length=24), nullable=False),
        sa.Column("to_grade", sa.String(length=24), nullable=False),
        sa.Column("reason_category", sa.String(length=24), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("reviewer_id", _uuid(), nullable=False),
        sa.Column("created_at", _ts(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_grade_overrides_report_id", "grade_overrides", ["report_id"])

    # ---- idv, integrity, recordings ---------------------------------------------------
    op.create_table(
        "idv_checks",
        sa.Column("id", _uuid(), primary_key=True),
        _interview_fk(),
        _region(),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column(
            "reason_codes", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"
        ),
        sa.Column("match_score", sa.Float(), nullable=True),
        sa.Column("id_frame_key", sa.String(length=512), nullable=True),
        sa.Column("selfie_frame_key", sa.String(length=512), nullable=True),
        sa.Column("payload_hash", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("reviewer_decision", sa.String(length=12), nullable=True),
        sa.Column("reviewer_id", _uuid(), nullable=True),
        sa.Column("reviewer_note", sa.Text(), nullable=True),
        sa.Column("created_at", _ts(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_idv_checks_interview_id", "idv_checks", ["interview_id"])

    op.create_table(
        "integrity_flags",
        sa.Column("id", _uuid(), primary_key=True),
        _interview_fk(),
        _region(),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("details", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", _ts(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_integrity_flags_interview_id", "integrity_flags", ["interview_id"])

    op.create_table(
        "recordings",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "interview_id",
            _uuid(),
            sa.ForeignKey("interviews.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        _region(),
        sa.Column("bucket", sa.String(length=120), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column("transcript_key", sa.String(length=512), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("egress_id", sa.String(length=120), nullable=True),
        sa.Column("checksum", sa.String(length=128), nullable=True),
        sa.Column("created_at", _ts(), nullable=False, server_default=sa.func.now()),
    )

    # ---- audit, users, candidate events -----------------------------------------------
    op.create_table(
        "audit_events",
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=False), nullable=False, unique=True),
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("occurred_at", _ts(), nullable=False),
        sa.Column("actor_id", sa.String(length=255), nullable=False),
        sa.Column("actor_ip", sa.String(length=64), nullable=True),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("resource_type", sa.String(length=40), nullable=False),
        sa.Column("resource_id", sa.String(length=255), nullable=False),
        sa.Column("region", sa.String(length=32), nullable=True),
        sa.Column("decision", sa.String(length=6), nullable=False, server_default="n/a"),
        sa.Column("details", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("prev_hash", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("hash", sa.String(length=64), nullable=False),
    )
    op.create_index("ix_audit_events_actor_id", "audit_events", ["actor_id"])
    op.create_index("ix_audit_events_action", "audit_events", ["action"])
    op.create_index("ix_audit_events_occurred_at", "audit_events", ["occurred_at"])
    # Append-only: no UPDATE or DELETE on the chain, even for the application role.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit_events_immutable() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only';
        END
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_audit_events_immutable
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION audit_events_immutable();
        """
    )

    op.create_table(
        "users",
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column("oidc_subject", sa.String(length=255), nullable=True, unique=True),
        sa.Column("email", sa.String(length=320), nullable=True, unique=True),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column("roles", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"),
        sa.Column("regions", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"),
        sa.Column(
            "business_units", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"
        ),
        sa.Column("clearances", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"),
        sa.Column(
            "assigned_requisitions",
            postgresql.ARRAY(_uuid()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("created_at", _ts(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", _ts(), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "candidate_events",
        sa.Column("id", _uuid(), primary_key=True),
        _interview_fk(),
        _region(),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("at_ms", sa.Integer(), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", _ts(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_candidate_events_interview_id", "candidate_events", ["interview_id"])

    # ---- row-level security by region --------------------------------------------------
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app_region_allows(row_region text) RETURNS boolean
        LANGUAGE sql STABLE AS $$
            SELECT coalesce(nullif(current_setting('app.regions', true), ''), 'global') = 'global'
                OR row_region = ANY(string_to_array(current_setting('app.regions', true), ','));
        $$;
        """
    )
    for table in PII_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_region_scope ON {table} FOR ALL "
            f"USING (app_region_allows(region)) WITH CHECK (app_region_allows(region))"
        )


def downgrade() -> None:
    for table in PII_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_region_scope ON {table}")
    op.execute("DROP FUNCTION IF EXISTS app_region_allows(text)")
    op.execute("DROP TRIGGER IF EXISTS trg_audit_events_immutable ON audit_events")
    op.execute("DROP FUNCTION IF EXISTS audit_events_immutable()")
    for table in (
        "candidate_events",
        "users",
        "audit_events",
        "recordings",
        "integrity_flags",
        "idv_checks",
        "grade_overrides",
        "reports",
        "topic_grades",
        "line_grades",
        "turn_evaluations",
        "transcript_segments",
        "interview_plans",
        "join_tokens",
        "interviews",
        "resume_profiles",
        "candidates",
        "topics",
        "topic_sheets",
        "requisitions",
    ):
        op.drop_table(table)
