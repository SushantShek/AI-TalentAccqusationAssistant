"""Fixtures for the API test-suite.

Needs Postgres (and optionally Redis / MinIO). Start them with
``podman compose up -d postgres redis`` from the repository root. When Postgres is not
reachable every test that needs it is skipped with a clear message.

A dedicated ``interview_test`` database is created at session start, migrated with Alembic
and truncated between tests. Settings are forced to ``auth_mode=dev``,
``storage_provider=memory``, ``workflow_runner=inprocess`` and ``llm_provider=mock``.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import text

from interview_agent.core.levels import Confidence, ExperienceBand, Grade
from interview_agent.core.models import (
    BandFit,
    InterviewPlan,
    Ladder,
    LineGrade,
    PlanItem,
    Report,
    Requisition,
    ResumeClaim,
    ResumeProfile,
    Topic,
    TopicGrade,
    TopicOrigin,
    TopicSheet,
    TranscriptSegment,
)
from interview_agent.providers.base import LLMProvider

BACKEND_DIR = Path(__file__).resolve().parents[2]
TEST_DB_NAME = "interview_test"
SERVICE_TOKEN = "test-service-token"
CANDIDATE_SECRET = "test-candidate-secret"

_BASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://interview:interview@localhost:5432/interview"
)


def _with_database(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{name}", parts.query, parts.fragment))


def _sync_url(url: str) -> str:
    return re.sub(r"^postgresql\+\w+://", "postgresql://", url)


TEST_DATABASE_URL = _with_database(_BASE_URL, TEST_DB_NAME)

# Settings are read once per process; set them before any application import.
os.environ.update(
    {
        "APP_ENV": "test",
        "AUTH_MODE": "dev",
        "STORAGE_PROVIDER": "memory",
        "WORKFLOW_RUNNER": "inprocess",
        "LLM_PROVIDER": "mock",
        "DATABASE_URL": TEST_DATABASE_URL,
        "SYNC_DATABASE_URL": _sync_url(TEST_DATABASE_URL).replace(
            "postgresql://", "postgresql+psycopg://"
        ),
        "SERVICE_TOKEN": SERVICE_TOKEN,
        "CANDIDATE_TOKEN_SECRET": CANDIDATE_SECRET,
        "LIVEKIT_API_KEY": "devkey",
        "LIVEKIT_API_SECRET": "devsecret",
        "CANDIDATE_APP_URL": "http://candidate.test",
        "LOG_LEVEL": "WARNING",
    }
)


# ---- database bootstrap ------------------------------------------------------------------


def _ensure_test_database() -> None:
    import psycopg

    admin_url = _sync_url(_BASE_URL)
    try:
        conn = psycopg.connect(admin_url, connect_timeout=3, autocommit=True)
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(
            f"Postgres not reachable ({type(exc).__name__}: {exc}). Start it with "
            "`podman compose up -d postgres redis` from the repository root."
        )
    with conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB_NAME,)
        ).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    with psycopg.connect(_sync_url(TEST_DATABASE_URL), autocommit=True) as test_conn:
        test_conn.execute("DROP SCHEMA public CASCADE")
        test_conn.execute("CREATE SCHEMA public")


def _run_migrations() -> None:
    """Alembic's env.py uses ``asyncio.run``; run it in a thread without an event loop."""
    errors: list[BaseException] = []

    def _target() -> None:
        try:
            from alembic import command
            from alembic.config import Config

            cfg = Config(str(BACKEND_DIR / "alembic.ini"))
            cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
            cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
            os.environ["DATABASE_URL"] = TEST_DATABASE_URL
            command.upgrade(cfg, "head")
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=_target, name="alembic-upgrade")
    thread.start()
    thread.join()
    if errors:
        raise errors[0]


@pytest.fixture(scope="session")
def test_database_url() -> str:
    _ensure_test_database()
    _run_migrations()
    from interview_agent.config import get_settings
    from interview_agent.providers.registry import default_llm, default_object_store

    get_settings.cache_clear()
    default_object_store.cache_clear()
    default_llm.cache_clear()
    return TEST_DATABASE_URL


@pytest_asyncio.fixture
async def db(test_database_url: str) -> AsyncIterator[Any]:
    """Truncate every table before each test and hand out the session factory."""
    from interview_agent.db.base import Base
    from interview_agent.db.session import dispose_engines, get_sessionmaker

    maker = get_sessionmaker()
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    async with maker() as session, session.begin():
        await session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield maker
    await dispose_engines()


# ---- engine fakes --------------------------------------------------------------------------


def fake_parse_topic_sheet(data: bytes, filename: str) -> list[Topic]:
    text_data = data.decode("utf-8-sig")
    if filename.endswith(".json"):
        return [Topic.model_validate(t) for t in json.loads(text_data)]
    topics: list[Topic] = []
    for row in csv.DictReader(io.StringIO(text_data)):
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


async def fake_parse_resume(
    data: bytes, filename: str, *, candidate_id: UUID, llm: LLMProvider
) -> ResumeProfile:
    body = data.decode("utf-8", errors="ignore")
    years_match = re.search(r"(\d+)\+?\s+years", body)
    claims = [
        ResumeClaim(kind="project", text=line.strip(), evidence=line.strip())
        for line in body.splitlines()
        if line.strip() and not line.lower().startswith("name")
    ]
    return ResumeProfile(
        candidate_id=candidate_id,
        stated_years=float(years_match.group(1)) if years_match else None,
        claims=claims,
        summary=f"Fake summary of {filename} with {len(claims)} claims.",
    )


class FakePlanner:
    async def generate_plan(
        self,
        *,
        interview_id: UUID,
        requisition: Requisition,
        sheet: TopicSheet,
        resume: ResumeProfile,
        llm: LLMProvider,
        minutes_total: float = 50.0,
    ) -> InterviewPlan:
        questioning = minutes_total - 10.0
        per_topic = round(questioning / max(1, len(sheet.topics)), 1)
        items = [
            PlanItem(
                topic_id=topic.id,
                topic_name=topic.name,
                origin=TopicOrigin.BOTH if resume.claims else TopicOrigin.SHEET,
                must_cover=topic.must_cover,
                weight=topic.weight,
                target_depth=topic.target_depth,
                minutes=per_topic,
                order=index,
                ladders=[
                    Ladder(
                        topic_id=topic.id,
                        title=f"{topic.name} ladder",
                        seed_question=f"Tell me about your experience with {topic.name}.",
                        starting_level=2,
                    )
                ],
            )
            for index, topic in enumerate(sheet.topics)
        ]
        return InterviewPlan(
            interview_id=interview_id,
            band=requisition.band,
            minutes_total=minutes_total,
            minutes_questioning=questioning,
            items=items,
        )

    async def generate_copilot_plan(
        self,
        *,
        interview_id: UUID,
        requisition: Requisition,
        sheet: TopicSheet | None,
        resume: ResumeProfile,
        llm: LLMProvider,
        questions_per_topic: int = 2,
        max_topics: int = 12,
    ) -> InterviewPlan:
        """One topic per resume claim (or per sheet topic), two curated questions each."""
        sources: list[tuple[UUID, str, TopicOrigin]] = [
            (uuid4(), claim.text[:60], TopicOrigin.RESUME)
            for claim in resume.claims
            if claim.kind != "role"
        ][:max_topics]
        if not sources and sheet is not None:
            sources = [(topic.id, topic.name, TopicOrigin.SHEET) for topic in sheet.topics]
        items = [
            PlanItem(
                topic_id=topic_id,
                topic_name=name,
                origin=origin,
                must_cover=False,
                weight=2,
                target_depth=3,
                minutes=6.0,
                order=index,
                ladders=[
                    Ladder(
                        topic_id=topic_id,
                        title=f"{name} q{n}",
                        seed_question=f"Walk me through {name}, part {n}?",
                        starting_level=2,
                        answer_guide=f"Names the system behind {name} and one decision they made.",
                        references=["Designing Data-Intensive Applications"] if n == 1 else [],
                    )
                    for n in range(1, questions_per_topic + 1)
                ],
            )
            for index, (topic_id, name, origin) in enumerate(sources)
        ]
        return InterviewPlan(
            interview_id=interview_id,
            band=requisition.band,
            minutes_total=6.0 * max(1, len(items)),
            minutes_questioning=6.0 * max(1, len(items)),
            items=items,
            generated_by="copilot",
        )

    def replan(self, plan: InterviewPlan, *, item_index: int, minutes_left: float) -> InterviewPlan:
        return plan


class FakeGrader:
    def __init__(self) -> None:
        self.graded: list[UUID] = []

    async def grade_topic(
        self,
        *,
        interview_id: UUID,
        topic_id: UUID,
        topic_name: str,
        band: ExperienceBand,
        ladders: list[dict[str, str]],
        segments: list[TranscriptSegment],
        llm: LLMProvider,
    ) -> tuple[list[LineGrade], TopicGrade]:
        self.graded.append(topic_id)
        evidence = [s.id for s in segments if s.speaker.value == "candidate"][:2]
        lines = [
            LineGrade(
                interview_id=interview_id,
                topic_id=topic_id,
                ladder_id=UUID(ladder["id"]) if ladder.get("id") else uuid4(),
                ladder_title=ladder.get("title", ""),
                deepest_level=3,
                per_level_scores={2: 0.8, 3: 0.7},
                evidence_segment_ids=evidence,
                scored_answers=2,
                source="post",
            )
            for ladder in (ladders or [{"id": str(uuid4()), "title": "default"}])
        ]
        topic = TopicGrade(
            interview_id=interview_id,
            topic_id=topic_id,
            topic_name=topic_name,
            level=3,
            grade=Grade.HIGH_INTERMEDIATE,
            confidence=Confidence.MEDIUM,
            strengths=["clear trade-offs"],
            gaps=["no production incident story"],
            narrative="Fake narrative.",
            evidence_segment_ids=evidence,
            source="post",
        )
        return lines, topic

    def merge_live_and_post(
        self, live: list[TopicGrade], post: list[TopicGrade]
    ) -> list[TopicGrade]:
        live_by_topic = {tg.topic_id: tg for tg in live}
        merged: list[TopicGrade] = []
        for tg in post:
            copy = tg.model_copy()
            live_tg = live_by_topic.get(tg.topic_id)
            if live_tg and live_tg.level is not None and tg.level is not None:
                copy.disagreement = abs(live_tg.level - tg.level) > 1
                if copy.disagreement:
                    copy.confidence = Confidence.LOW
            merged.append(copy)
        return merged

    async def synthesise_report(
        self,
        *,
        interview_id: UUID,
        band: ExperienceBand,
        live_topic_grades: list[TopicGrade],
        post_topic_grades: list[TopicGrade],
        line_grades: list[LineGrade],
        llm: LLMProvider,
    ) -> Report:
        return Report(
            interview_id=interview_id,
            band=band,
            summary="Fake summary.",
            band_fit=BandFit.AT_BAND,
            band_fit_rationale="Handled level 3 on every topic.",
            topic_grades=post_topic_grades or live_topic_grades,
            line_grades=line_grades,
            next_steps="Proceed to the panel round.",
            model_json={"model": "fake"},
        )


@pytest.fixture
def fake_grader() -> FakeGrader:
    return FakeGrader()


@pytest.fixture(autouse=True)
def fake_engine(monkeypatch: pytest.MonkeyPatch, fake_grader: FakeGrader) -> None:
    from interview_agent.workers import tasks

    monkeypatch.setattr(tasks, "load_topic_sheet_parser", lambda: fake_parse_topic_sheet)
    monkeypatch.setattr(tasks, "load_resume_parser", lambda: fake_parse_resume)
    monkeypatch.setattr(tasks, "load_planner", lambda: FakePlanner())
    monkeypatch.setattr(tasks, "load_grader", lambda: fake_grader)


# ---- app and client --------------------------------------------------------------------------


@pytest_asyncio.fixture
async def app(db: Any) -> AsyncIterator[FastAPI]:
    from interview_agent.api.main import create_app

    application = create_app()
    yield application
    await application.state.live.aclose()


@pytest_asyncio.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


# ---- principals ---------------------------------------------------------------------------------


def dev_headers(**principal: Any) -> dict[str, str]:
    return {"X-Dev-Principal": json.dumps(principal, default=str)}


def recruiter_headers(
    *,
    region: str = "ap-south-1",
    business_unit: str = "Digital",
    clearances: list[str] | None = None,
) -> dict[str, str]:
    return dev_headers(
        id="recruiter-1",
        email="recruiter@interview.local",
        roles=["recruiter"],
        regions=[region],
        business_units=[business_unit],
        clearances=clearances if clearances is not None else ["idv", "pii"],
    )


def reviewer_headers(
    *assigned: UUID | str,
    region: str = "ap-south-1",
    business_unit: str = "Digital",
    clearances: list[str] | None = None,
) -> dict[str, str]:
    return dev_headers(
        id="reviewer-1",
        email="reviewer@interview.local",
        roles=["reviewer"],
        regions=[region],
        business_units=[business_unit],
        clearances=clearances if clearances is not None else ["pii", "idv"],
        assigned_requisitions=[str(a) for a in assigned],
    )


def compliance_headers(clearances: list[str] | None = None) -> dict[str, str]:
    return dev_headers(
        id="compliance-1",
        email="compliance@interview.local",
        roles=["compliance"],
        regions=["global"],
        business_units=["all"],
        clearances=clearances if clearances is not None else [],
    )


def service_headers() -> dict[str, str]:
    return {"X-Service-Token": SERVICE_TOKEN}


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

RESUME_TEXT = """Name: Asha Rao
Led the migration of the billing service to Kafka with exactly-once semantics.
Deep Java concurrency work: lock-free queues and reactive streams.
Cut AWS spend by 30% through rightsizing and savings plans.
9 years of experience as an engineer and tech lead.
"""


class Flow:
    """A requisition with a parsed sheet, a candidate with a resume and a scheduled interview."""

    def __init__(self) -> None:
        self.requisition: dict[str, Any] = {}
        self.sheet: dict[str, Any] = {}
        self.candidate: dict[str, Any] = {}
        self.profile: dict[str, Any] = {}
        self.interview: dict[str, Any] = {}

    @property
    def requisition_id(self) -> str:
        return str(self.requisition["id"])

    @property
    def interview_id(self) -> str:
        return str(self.interview["id"])

    @property
    def join_token(self) -> str:
        return str(self.interview["join_url"]).rsplit("/join/", 1)[1]


async def build_flow(client: httpx.AsyncClient) -> Flow:
    flow = Flow()
    headers = recruiter_headers()
    r = await client.post(
        "/api/v1/requisitions",
        json={
            "title": "Tech Lead",
            "band": "tech_lead",
            "business_unit": "Digital",
            "region": "ap-south-1",
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    flow.requisition = r.json()
    r = await client.post(
        f"/api/v1/requisitions/{flow.requisition_id}/topic-sheets",
        files={"file": ("sheet.csv", TOPIC_SHEET_CSV.encode(), "text/csv")},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    flow.sheet = r.json()
    r = await client.post(
        "/api/v1/candidates",
        json={"region": "ap-south-1", "full_name": "Asha Rao", "email": "asha@example.com"},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    flow.candidate = r.json()
    r = await client.post(
        f"/api/v1/candidates/{flow.candidate['id']}/resume",
        files={"file": ("resume.txt", RESUME_TEXT.encode(), "text/plain")},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    flow.profile = r.json()
    r = await client.post(
        "/api/v1/interviews",
        json={
            "requisition_id": flow.requisition_id,
            "candidate_id": flow.candidate["id"],
            "scheduled_at": "2030-01-01T10:00:00Z",
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    flow.interview = r.json()
    return flow


@pytest_asyncio.fixture
async def flow(client: httpx.AsyncClient) -> Flow:
    return await build_flow(client)


@pytest.fixture
def redis_available() -> Iterator[bool]:
    import socket

    from interview_agent.config import get_settings

    parts = urlsplit(get_settings().redis_url)
    try:
        with socket.create_connection(
            (parts.hostname or "localhost", parts.port or 6379), timeout=1
        ):
            yield True
    except OSError:
        yield False
