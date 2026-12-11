"""Hash-chained, append-only audit log (design doc section 12).

``hash = sha256(prev_hash + canonical_json(event))`` where ``event`` is every field except
``prev_hash`` and ``hash``. Writers serialise on a transaction-level advisory lock so the
chain has exactly one head; :func:`verify_chain` recomputes it end to end.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from interview_agent.core.models import AuditEvent, Region, utcnow
from interview_agent.db.models import AuditEventRow

AUDIT_CHAIN_LOCK_KEY = 7_201_993_041


def canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=_json_default)


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if hasattr(value, "value"):
        return value.value
    return str(value)


def event_payload(event: AuditEvent) -> dict[str, Any]:
    return {
        "id": str(event.id),
        "occurred_at": event.occurred_at.isoformat(),
        "actor_id": event.actor_id,
        "actor_ip": event.actor_ip,
        "action": event.action,
        "resource_type": event.resource_type,
        "resource_id": event.resource_id,
        "region": event.region.value if isinstance(event.region, Region) else event.region,
        "decision": event.decision,
        "details": event.details,
    }


def compute_hash(prev_hash: str, event: AuditEvent) -> str:
    return hashlib.sha256((prev_hash + canonical_json(event_payload(event))).encode()).hexdigest()


def row_to_event(row: AuditEventRow) -> AuditEvent:
    return AuditEvent(
        id=row.id,
        occurred_at=row.occurred_at,
        actor_id=row.actor_id,
        actor_ip=row.actor_ip,
        action=row.action,
        resource_type=row.resource_type,
        resource_id=row.resource_id,
        region=Region(row.region) if row.region else None,
        decision=row.decision,
        details=row.details or {},
        prev_hash=row.prev_hash,
        hash=row.hash,
    )


async def append_event(session: AsyncSession, event: AuditEvent) -> AuditEvent:
    """Append ``event`` to the chain inside the caller's transaction and return it hashed."""
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": AUDIT_CHAIN_LOCK_KEY})
    head = (
        await session.execute(
            select(AuditEventRow.hash).order_by(AuditEventRow.seq.desc()).limit(1)
        )
    ).scalar_one_or_none()
    prev_hash = head or ""
    event.prev_hash = prev_hash
    event.hash = compute_hash(prev_hash, event)
    session.add(
        AuditEventRow(
            id=event.id,
            occurred_at=event.occurred_at,
            actor_id=event.actor_id,
            actor_ip=event.actor_ip,
            action=event.action,
            resource_type=event.resource_type,
            resource_id=event.resource_id,
            region=event.region.value if isinstance(event.region, Region) else event.region,
            decision=event.decision,
            details=event.details,
            prev_hash=prev_hash,
            hash=event.hash,
        )
    )
    await session.flush()
    return event


@dataclass
class ChainVerification:
    ok: bool
    checked: int
    broken_at: UUID | None = None


async def verify_chain(session: AsyncSession) -> ChainVerification:
    """Recompute every hash in sequence order; report the first row that does not match."""
    rows = (await session.execute(select(AuditEventRow).order_by(AuditEventRow.seq))).scalars()
    prev_hash = ""
    checked = 0
    for row in rows:
        event = row_to_event(row)
        if row.prev_hash != prev_hash or compute_hash(prev_hash, event) != row.hash:
            return ChainVerification(ok=False, checked=checked, broken_at=row.id)
        prev_hash = row.hash
        checked += 1
    return ChainVerification(ok=True, checked=checked)


class AuditLog:
    """Writes audit events in their own short transaction so a denied request (which rolls
    back the request transaction) still leaves its deny decision on record."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    async def record(
        self,
        *,
        actor_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        region: str | None = None,
        decision: str = "n/a",
        details: dict[str, Any] | None = None,
        actor_ip: str | None = None,
    ) -> AuditEvent:
        event = AuditEvent(
            occurred_at=utcnow(),
            actor_id=actor_id,
            actor_ip=actor_ip,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id),
            region=Region(region) if region in {r.value for r in Region} else None,
            decision=decision,
            details=details or {},
        )
        async with self._sessionmaker() as session, session.begin():
            await append_event(session, event)
        return event
