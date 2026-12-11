"""Audit chain integrity, append-only guarantees, region scoping and RLS helper."""

from __future__ import annotations

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from interview_agent.core.models import AuditEvent, Candidate, Region, utcnow
from interview_agent.db.audit import AuditLog, append_event, compute_hash, verify_chain
from interview_agent.db.models import AuditEventRow
from interview_agent.db.repositories.base import RegionScope
from interview_agent.db.repositories.candidates import CandidateRepository
from interview_agent.db.session import region_scope_value, set_region_scope
from tests.api.conftest import Flow, compliance_headers, recruiter_headers


async def test_chain_hashes_link(db) -> None:  # type: ignore[no-untyped-def]
    audit = AuditLog(db)
    for i in range(5):
        await audit.record(
            actor_id="tester",
            action=f"test.{i}",
            resource_type="thing",
            resource_id=str(i),
            region="ap-south-1",
            details={"i": i},
        )
    async with db() as session:
        rows = (
            (await session.execute(select(AuditEventRow).order_by(AuditEventRow.seq)))
            .scalars()
            .all()
        )
        assert len(rows) == 5
        assert rows[0].prev_hash == ""
        prev = ""
        for row in rows:
            assert row.prev_hash == prev
            event = AuditEvent(
                id=row.id,
                occurred_at=row.occurred_at,
                actor_id=row.actor_id,
                actor_ip=row.actor_ip,
                action=row.action,
                resource_type=row.resource_type,
                resource_id=row.resource_id,
                region=Region(row.region) if row.region else None,
                decision=row.decision,
                details=row.details,
            )
            assert compute_hash(prev, event) == row.hash
            prev = row.hash
        result = await verify_chain(session)
        assert result.ok and result.checked == 5


async def test_tampering_is_detected_and_updates_are_blocked(db) -> None:  # type: ignore[no-untyped-def]
    audit = AuditLog(db)
    events = [
        await audit.record(actor_id="tester", action="test", resource_type="t", resource_id=str(i))
        for i in range(3)
    ]
    async with db() as session, session.begin():
        with pytest.raises(DBAPIError, match="append-only"):
            await session.execute(
                text("UPDATE audit_events SET actor_id = 'x' WHERE id = :id"), {"id": events[1].id}
            )
    async with db() as session, session.begin():
        with pytest.raises(DBAPIError, match="append-only"):
            await session.execute(
                text("DELETE FROM audit_events WHERE id = :id"), {"id": events[1].id}
            )
    # Simulate an attacker with DDL rights: disable the trigger, rewrite a row.
    async with db() as session, session.begin():
        await session.execute(
            text("ALTER TABLE audit_events DISABLE TRIGGER trg_audit_events_immutable")
        )
        await session.execute(
            text("UPDATE audit_events SET details = '{\"forged\": true}'::jsonb WHERE id = :id"),
            {"id": events[1].id},
        )
        await session.execute(
            text("ALTER TABLE audit_events ENABLE TRIGGER trg_audit_events_immutable")
        )
    async with db() as session:
        result = await verify_chain(session)
        assert not result.ok
        assert result.checked == 1 and result.broken_at == events[1].id


async def test_audit_verify_endpoint(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    r = await client.get("/api/v1/audit/verify", headers=compliance_headers())
    assert r.status_code == 200
    assert r.json()["ok"] is True and r.json()["checked"] > 10 and r.json()["broken_at"] is None
    assert (
        await client.get("/api/v1/audit/verify", headers=recruiter_headers())
    ).status_code == 403
    events = await client.get(
        "/api/v1/audit",
        params={"resource_type": "interview", "action": "interview.create"},
        headers=compliance_headers(),
    )
    assert events.status_code == 200 and len(events.json()) == 1
    event = events.json()[0]
    assert (
        event["actor_id"] == "recruiter-1"
        and event["region"] == "ap-south-1"
        and len(event["hash"]) == 64
    )
    single = await client.get(f"/api/v1/audit/events/{event['id']}", headers=compliance_headers())
    assert single.status_code == 200 and single.json()["hash"] == event["hash"]


async def test_concurrent_appends_keep_one_head(db) -> None:  # type: ignore[no-untyped-def]
    import asyncio

    audit = AuditLog(db)
    await asyncio.gather(
        *(
            audit.record(actor_id="t", action="parallel", resource_type="t", resource_id=str(i))
            for i in range(12)
        )
    )
    async with db() as session:
        result = await verify_chain(session)
        assert result.ok and result.checked == 12
        heads = (await session.execute(select(AuditEventRow.prev_hash))).scalars().all()
        assert len(set(heads)) == 12  # every event chained to a distinct predecessor


async def test_append_event_in_transaction(db) -> None:  # type: ignore[no-untyped-def]
    async with db() as session, session.begin():
        event = await append_event(
            session,
            AuditEvent(
                occurred_at=utcnow(), actor_id="w", action="a", resource_type="t", resource_id="1"
            ),
        )
        assert len(event.hash) == 64 and event.prev_hash == ""


async def test_repository_region_scope(db) -> None:  # type: ignore[no-untyped-def]
    async with db() as session, session.begin():
        repo = CandidateRepository(session)
        ap = await repo.create(
            Candidate(region=Region.AP_SOUTH_1, full_name="A P", email="ap@example.com")
        )
        eu = await repo.create(
            Candidate(region=Region.EU_CENTRAL_1, full_name="E U", email="eu@example.com")
        )
    async with db() as session:
        eu_only = CandidateRepository(session, RegionScope(["eu-central-1"]))
        assert await eu_only.get(ap.id) is None
        assert (await eu_only.get(eu.id)) is not None
        everything = CandidateRepository(session, RegionScope(["global"]))
        assert await everything.get(ap.id) is not None
        unrestricted = CandidateRepository(session, RegionScope.unrestricted())
        assert await unrestricted.get(eu.id) is not None


def test_region_scope_value() -> None:
    assert region_scope_value(None) == ""
    assert region_scope_value(["ap-south-1", "global"]) == "global"
    assert region_scope_value(["us-east-1", "ap-south-1", "ap-south-1"]) == "ap-south-1,us-east-1"
    scope = RegionScope(["ap-south-1"])
    assert scope.allows("ap-south-1") and not scope.allows("eu-central-1") and not scope.is_global


async def test_rls_helper_function(db) -> None:  # type: ignore[no-untyped-def]
    async with db() as session, session.begin():
        await set_region_scope(session, ["eu-central-1", "us-east-1"])
        value = (
            await session.execute(text("SELECT current_setting('app.regions', true)"))
        ).scalar_one()
        assert value == "eu-central-1,us-east-1"
        allowed = (
            await session.execute(
                text("SELECT app_region_allows('eu-central-1'), app_region_allows('ap-south-1')")
            )
        ).one()
        assert tuple(allowed) == (True, False)
        await set_region_scope(session, ["global"])
        assert (
            await session.execute(text("SELECT app_region_allows('ap-south-1')"))
        ).scalar_one() is True
        await set_region_scope(session, None)
        assert (
            await session.execute(text("SELECT app_region_allows('ap-south-1')"))
        ).scalar_one() is True
    async with db() as session:
        # Transaction-local: a new transaction starts unscoped.
        assert (
            await session.execute(text("SELECT coalesce(current_setting('app.regions', true), '')"))
        ).scalar_one() == ""
        policies = (
            (
                await session.execute(
                    text("SELECT tablename FROM pg_policies WHERE policyname LIKE '%_region_scope'")
                )
            )
            .scalars()
            .all()
        )
        assert {"candidates", "interviews", "transcript_segments", "idv_checks", "reports"} <= set(
            policies
        )
