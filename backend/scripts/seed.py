"""Idempotent development seed.

    cd backend && uv run python scripts/seed.py

Creates (or reuses) a Tech Lead requisition in ``ap-south-1`` for business unit "Digital"
with the five-topic sheet from design doc section 7, one candidate (Asha Rao) with a
pre-built resume profile, user rows for the five Keycloak dev users (reviewer assigned to
the requisition) and one interview scheduled ten minutes from now. A fresh one-time join
link is issued on every run and printed to stdout.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from interview_agent.api.auth import issue_candidate_token
from interview_agent.config import Settings, get_settings
from interview_agent.core.levels import ExperienceBand
from interview_agent.core.models import (
    Candidate,
    Interview,
    Region,
    Requisition,
    ResumeClaim,
    ResumeProfile,
    Topic,
    utcnow,
)
from interview_agent.db.repositories.candidates import CandidateRepository
from interview_agent.db.repositories.interviews import InterviewRepository
from interview_agent.db.repositories.requisitions import RequisitionRepository
from interview_agent.db.repositories.topic_sheets import TopicSheetRepository
from interview_agent.db.repositories.users import UserRepository
from interview_agent.db.session import dispose_engines, session_scope

BACKEND_DIR = Path(__file__).resolve().parents[1]
REALM_EXPORT = BACKEND_DIR.parent / "infra" / "keycloak" / "realm-export.json"

REQUISITION_TITLE = "Tech Lead"
BUSINESS_UNIT = "Digital"
REGION = Region.AP_SOUTH_1
CANDIDATE_EMAIL = "asha.rao@example.com"

# Design doc section 7.
TOPIC_SHEET_CSV = "\n".join(
    [
        "topic,subtopics,weight,must_cover,target_depth,band_notes",
        'Distributed systems,"consistency;partitioning;idempotency",5,true,4,'
        '"TL+: expect production incident stories"',
        'Java and JVM,"concurrency;GC;memory model",4,true,3,"SE: fundamentals; Sr SE: tuning"',
        'Cloud architecture (AWS),"IAM;networking;cost",3,false,3,',
        'Testing strategy,"unit;contract;chaos",2,true,2,',
        'System design,"capacity;caching;queues",5,true,4,"Architect: multi-region"',
        "",
    ]
)

RESUME_CLAIMS = [
    ResumeClaim(
        kind="project",
        text="Led the migration of the billing service from a nightly batch to Kafka.",
        evidence=(
            "Led the migration of the billing service from a nightly batch to Kafka with "
            "exactly-once consumers and idempotent producers (2022-2023)."
        ),
        years=1.5,
        technologies=["Kafka", "Java", "PostgreSQL"],
    ),
    ResumeClaim(
        kind="skill",
        text="Java concurrency: lock-free queues, ForkJoin, reactive streams.",
        evidence=(
            "Deep Java concurrency experience: lock-free queues, ForkJoin pools and reactive "
            "streams for a 40k req/s pricing engine."
        ),
        years=7,
        technologies=["Java", "JVM"],
    ),
    ResumeClaim(
        kind="achievement",
        text="Cut AWS spend by 30% across three accounts.",
        evidence=(
            "Cut AWS spend by 30% across three accounts through rightsizing, Savings Plans "
            "and moving cold data to S3 Glacier."
        ),
        technologies=["AWS", "EC2", "S3"],
    ),
    ResumeClaim(
        kind="role",
        text="Nine years as a backend engineer, the last three as tech lead of a team of six.",
        evidence="9 years of experience as a backend engineer; tech lead for the last 3 years.",
        years=9,
    ),
]

RESUME_SUMMARY = (
    "Backend engineer with about nine years of experience, currently a tech lead. Claims a "
    "Kafka migration of a billing service, deep Java concurrency work on a pricing engine "
    "and a 30% AWS cost reduction."
)

# Clearances are console-managed (not in Keycloak); the dev defaults make the demo flow work.
CLEARANCES_BY_ROLE = {
    "recruiter": ["idv"],
    "reviewer": ["pii", "idv"],
    "hiring_manager": [],
    "admin": [],
    "compliance": ["pii", "idv"],
}

FALLBACK_USERS: list[dict[str, Any]] = [
    {
        "email": "recruiter@interview.local",
        "display_name": "Riya Recruiter",
        "roles": ["recruiter"],
        "regions": ["ap-south-1"],
        "business_units": ["Digital"],
    },
    {
        "email": "reviewer@interview.local",
        "display_name": "Rahul Reviewer",
        "roles": ["reviewer"],
        "regions": ["ap-south-1"],
        "business_units": ["Digital"],
    },
    {
        "email": "hiring_manager@interview.local",
        "display_name": "Hanna Manager",
        "roles": ["hiring_manager"],
        "regions": ["eu-central-1"],
        "business_units": ["Cloud"],
    },
    {
        "email": "admin@interview.local",
        "display_name": "Ada Admin",
        "roles": ["admin"],
        "regions": ["global"],
        "business_units": ["all"],
    },
    {
        "email": "interviewer@interview.local",
        "display_name": "Isha Interviewer",
        "roles": ["interviewer"],
        "regions": ["ap-south-1"],
        "business_units": ["Digital"],
    },
    {
        "email": "compliance@interview.local",
        "display_name": "Cara Compliance",
        "roles": ["compliance"],
        "regions": ["global"],
        "business_units": ["all"],
    },
]


def keycloak_users() -> list[dict[str, Any]]:
    """Read the dev realm export so emails, roles and attributes stay in sync with Keycloak."""
    if not REALM_EXPORT.exists():
        return FALLBACK_USERS
    realm = json.loads(REALM_EXPORT.read_text())
    users: list[dict[str, Any]] = []
    for user in realm.get("users", []):
        attributes = user.get("attributes", {})
        users.append(
            {
                "email": user["email"],
                "display_name": f"{user.get('firstName', '')} {user.get('lastName', '')}".strip(),
                "roles": list(user.get("realmRoles", [])),
                "regions": list(attributes.get("region", [])),
                "business_units": list(attributes.get("business_unit", [])),
            }
        )
    return users or FALLBACK_USERS


def _fallback_parse_csv(data: bytes) -> list[Topic]:
    topics: list[Topic] = []
    for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig"))):
        topics.append(
            Topic(
                name=row["topic"].strip(),
                subtopics=[s.strip() for s in (row.get("subtopics") or "").split(";") if s.strip()],
                weight=int(row.get("weight") or 3),
                must_cover=(row.get("must_cover") or "").strip().lower() in {"true", "yes", "1"},
                target_depth=int(row.get("target_depth") or 3),
                band_notes=(row.get("band_notes") or "").strip() or None,
            )
        )
    return topics


def parse_topic_sheet(data: bytes, filename: str) -> list[Topic]:
    """Prefer the engine's parser; fall back to a plain CSV reader while it is being built."""
    try:
        from interview_agent.core.parsers.topic_sheet import parse_topic_sheet as engine_parse

        topics = engine_parse(data, filename)
        if topics:
            return list(topics)
    except Exception as exc:
        print(
            f"  (engine topic-sheet parser unavailable: {type(exc).__name__}; using CSV fallback)"
        )
    return _fallback_parse_csv(data)


async def seed(settings: Settings) -> dict[str, Any]:
    async with session_scope(settings) as session:
        # ---- requisition and topic sheet -------------------------------------------------
        requisitions = RequisitionRepository(session)
        requisition = await requisitions.find_by_title(
            title=REQUISITION_TITLE, business_unit=BUSINESS_UNIT, region=REGION.value
        )
        if requisition is None:
            requisition = await requisitions.create(
                Requisition(
                    title=REQUISITION_TITLE,
                    band=ExperienceBand.TECH_LEAD,
                    business_unit=BUSINESS_UNIT,
                    region=REGION,
                    closing_script=(
                        "Thank you for your time today. The Digital hiring team will review the "
                        "conversation and be in touch within five working days."
                    ),
                )
            )
        sheets = TopicSheetRepository(session)
        sheet = await sheets.active_for_requisition(requisition.id)
        if sheet is None:
            topics = parse_topic_sheet(TOPIC_SHEET_CSV.encode(), "tech-lead-topics.csv")
            sheet = await sheets.create_version(
                requisition, topics, source_file_key=None, source_format="csv"
            )

        # ---- candidate and resume profile -----------------------------------------------
        candidates = CandidateRepository(session)
        candidate = await candidates.find_by_email(CANDIDATE_EMAIL, REGION.value)
        if candidate is None:
            candidate = await candidates.create(
                Candidate(
                    region=REGION,
                    full_name="Asha Rao",
                    email=CANDIDATE_EMAIL,
                    phone="+91 98765 43210",
                    stated_years=9,
                )
            )
        if await candidates.get_profile(candidate.id) is None:
            await candidates.upsert_profile(
                candidate,
                ResumeProfile(
                    candidate_id=candidate.id,
                    stated_years=9,
                    claims=RESUME_CLAIMS,
                    summary=RESUME_SUMMARY,
                ),
            )

        # ---- users (Keycloak dev realm) -------------------------------------------------
        users = UserRepository(session)
        seeded_users: list[str] = []
        for user in keycloak_users():
            primary_role = user["roles"][0] if user["roles"] else ""
            existing = await users.get_by_email(user["email"])
            assigned = list(existing.assigned_requisitions) if existing else []
            if primary_role in ("reviewer", "interviewer") and requisition.id not in assigned:
                assigned.append(requisition.id)
            await users.upsert(
                email=user["email"],
                display_name=user["display_name"],
                roles=user["roles"],
                regions=user["regions"],
                business_units=user["business_units"],
                clearances=CLEARANCES_BY_ROLE.get(primary_role, []) if existing is None else None,
                assigned_requisitions=assigned,
            )
            seeded_users.append(user["email"])

        # ---- interview and join link ----------------------------------------------------
        interviews = InterviewRepository(session)
        scheduled = [
            i
            for i in await interviews.list_all(
                requisition_id=requisition.id, candidate_id=candidate.id
            )
            if i.state == "scheduled"
        ]
        scheduled_at = utcnow() + timedelta(minutes=10)
        if scheduled:
            interview = scheduled[0]
            interview.scheduled_at = scheduled_at
        else:
            domain = Interview(
                requisition_id=requisition.id,
                candidate_id=candidate.id,
                topic_sheet_id=sheet.id,
                region=REGION,
                band=ExperienceBand(requisition.band),
                scheduled_at=scheduled_at,
            )
            domain.room_name = f"interview-{domain.id}"
            interview = await interviews.create(domain)
        await interviews.revoke_join_tokens(interview.id)
        issued = issue_candidate_token(interview.id, settings)
        await interviews.add_join_token(interview, issued.token_hash, issued.expires_at)

        return {
            "requisition_id": str(requisition.id),
            "topic_sheet_id": str(sheet.id),
            "topic_sheet_version": sheet.version,
            "candidate_id": str(candidate.id),
            "interview_id": str(interview.id),
            "room_name": interview.room_name,
            "scheduled_at": interview.scheduled_at.isoformat(),
            "users": seeded_users,
            "join_token": issued.token,
            "join_url": f"{settings.candidate_app_url.rstrip('/')}/join/{issued.token}",
            "join_expires_at": issued.expires_at.isoformat(),
        }


async def _main() -> int:
    settings = get_settings()
    try:
        result = await seed(settings)
    finally:
        await dispose_engines()
    print("Seed complete.")
    for key in (
        "requisition_id",
        "topic_sheet_id",
        "topic_sheet_version",
        "candidate_id",
        "interview_id",
        "room_name",
        "scheduled_at",
        "join_expires_at",
    ):
        print(f"  {key:>22}: {result[key]}")
    print(f"  {'users':>22}: {', '.join(result['users'])}")
    print(f"  {'join_token':>22}: {result['join_token']}")
    print(f"  {'join_url':>22}: {result['join_url']}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
