"""FastAPI dependencies: settings, database session, principal, authorizer and providers.

Three request contexts exist, one per API group:

* :class:`Ctx` for the console API (OIDC/dev principal, Cerbos/local authorizer, region
  scope set on the Postgres session);
* :class:`ServiceCtx` for ``/agent/v1`` (service token, unrestricted scope);
* :class:`CandidateCtx` for ``/candidate/v1`` (interview-scoped one-time token).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from interview_agent.api.auth import (
    DEV_PRINCIPAL_HEADER,
    SERVICE_TOKEN_HEADER,
    AuthError,
    CandidateTokenClaims,
    OIDCValidator,
    decode_candidate_token,
    dev_mode_enabled,
    principal_from_claims,
    principal_from_dev_header,
    verify_service_token,
)
from interview_agent.api.authz import Authorizer, ResourceRef, principal_uuid
from interview_agent.api.errors import ForbiddenError, NotFoundError
from interview_agent.api.live import LiveBus
from interview_agent.config import Settings
from interview_agent.core.models import Principal
from interview_agent.db.audit import AuditLog
from interview_agent.db.models import InterviewRow, JoinTokenRow, RequisitionRow
from interview_agent.db.repositories.base import RegionScope
from interview_agent.db.repositories.users import UserRepository
from interview_agent.db.session import set_region_scope
from interview_agent.providers.base import LLMProvider, ObjectStore, WorkflowRunner, WorkflowStatus

SERVICE_ACTOR = "service:agent"


# ---- app-level singletons ------------------------------------------------------------------


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """One unit of work per request: committed when the handler returns, rolled back on
    error. Handlers may commit earlier (before handing work to in-process tasks); the
    session then autobegins a new transaction for whatever follows."""
    maker = request.app.state.sessionmaker
    async with maker() as session:
        try:
            yield session
        except BaseException:
            await session.rollback()
            raise
        else:
            await session.commit()


# scope="function": run get_db's teardown (the commit) as soon as the endpoint returns, i.e.
# BEFORE the response is sent. With the default request scope, newer FastAPI runs the teardown
# after the response, so a client that follows up immediately can read before the commit lands.
DbDep = Annotated[AsyncSession, Depends(get_db, scope="function")]


def get_audit(request: Request) -> AuditLog:
    audit: AuditLog = request.app.state.audit
    return audit


def get_authorizer(request: Request) -> Authorizer:
    authorizer: Authorizer = request.app.state.authorizer
    return authorizer


def get_object_store(request: Request) -> ObjectStore:
    store: ObjectStore = request.app.state.object_store
    return store


def get_workflow_runner(request: Request) -> WorkflowRunner:
    runner: WorkflowRunner = request.app.state.workflow_runner
    return runner


def get_live_bus(request: Request) -> LiveBus:
    bus: LiveBus = request.app.state.live
    return bus


def get_llm(request: Request) -> LLMProvider:
    llm: LLMProvider = request.app.state.llm
    return llm


def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


# ---- console principal -------------------------------------------------------------------


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header and header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


async def get_principal(request: Request, settings: SettingsDep, session: DbDep) -> Principal:
    dev_header = request.headers.get(DEV_PRINCIPAL_HEADER)
    if dev_header is not None:
        if not dev_mode_enabled(settings):
            raise AuthError("dev principal header not accepted")
        return principal_from_dev_header(dev_header)
    token = _bearer(request)
    if not token:
        raise AuthError("missing bearer token")
    validator: OIDCValidator = request.app.state.oidc
    claims = await validator.validate(token)
    principal = principal_from_claims(claims)
    users = UserRepository(session)
    row = await users.sync_from_claims(principal, display_name=claims.get("name"))
    return UserRepository.merge_into_principal(principal, row)


PrincipalDep = Annotated[Principal, Depends(get_principal)]


@dataclass(slots=True)
class Ctx:
    """Everything a console handler needs, with authorization and auditing built in."""

    request: Request
    settings: Settings
    session: AsyncSession
    principal: Principal
    scope: RegionScope
    audit: AuditLog
    authorizer: Authorizer
    store: ObjectStore
    runner: WorkflowRunner
    live: LiveBus
    llm: LLMProvider

    @property
    def ip(self) -> str | None:
        return client_ip(self.request)

    @property
    def actor_uuid(self) -> uuid.UUID:
        return principal_uuid(self.principal.id)

    async def rescope(self) -> None:
        """Re-apply the region scope; ``app.regions`` is transaction-local."""
        await set_region_scope(self.session, self.principal.regions)

    async def commit(self) -> None:
        """Commit mid-request (before handing work to in-process tasks) and re-scope."""
        await self.session.commit()
        await self.rescope()

    async def authorize(self, resource: ResourceRef, action: str) -> None:
        allowed = await self.authorizer.check(self.principal, resource, action)
        await self.audit.record(
            actor_id=self.principal.id,
            actor_ip=self.ip,
            action=f"authz.{resource.kind}.{action}",
            resource_type=resource.kind,
            resource_id=resource.id,
            region=resource.region,
            decision="allow" if allowed else "deny",
            details={
                "authorizer": self.authorizer.name,
                "roles": [r.value for r in self.principal.roles],
            },
        )
        if not allowed:
            raise ForbiddenError(f"{action} on {resource.kind} denied")

    async def is_allowed(self, resource: ResourceRef, action: str) -> bool:
        """Non-raising check used for list filtering; still audited."""
        try:
            await self.authorize(resource, action)
        except ForbiddenError:
            return False
        return True

    async def filter_allowed(self, items: list[tuple[ResourceRef, Any]], action: str) -> list[Any]:
        """Keep the items whose resource allows ``action``; one audit event summarises
        the list decision instead of one row per item."""
        kept: list[Any] = []
        denied = 0
        for resource, item in items:
            if await self.authorizer.check(self.principal, resource, action):
                kept.append(item)
            else:
                denied += 1
        kind = items[0][0].kind if items else "list"
        await self.audit.record(
            actor_id=self.principal.id,
            actor_ip=self.ip,
            action=f"authz.{kind}.{action}.list",
            resource_type=kind,
            resource_id="*",
            decision="allow" if kept or not items else "deny",
            details={"allowed": len(kept), "denied": denied, "authorizer": self.authorizer.name},
        )
        return kept

    async def record(
        self,
        action: str,
        resource: ResourceRef | None = None,
        *,
        resource_type: str | None = None,
        resource_id: str | None = None,
        region: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        await self.audit.record(
            actor_id=self.principal.id,
            actor_ip=self.ip,
            action=action,
            resource_type=resource.kind if resource else (resource_type or "system"),
            resource_id=resource.id if resource else (resource_id or "-"),
            region=resource.region if resource else region,
            details=details or {},
        )


async def get_ctx(
    request: Request, settings: SettingsDep, session: DbDep, principal: PrincipalDep
) -> Ctx:
    scope = RegionScope(principal.regions)
    await set_region_scope(session, principal.regions)
    return Ctx(
        request=request,
        settings=settings,
        session=session,
        principal=principal,
        scope=scope,
        audit=get_audit(request),
        authorizer=get_authorizer(request),
        store=get_object_store(request),
        runner=get_workflow_runner(request),
        live=get_live_bus(request),
        llm=get_llm(request),
    )


CtxDep = Annotated[Ctx, Depends(get_ctx)]


# ---- service (agent / worker) context ------------------------------------------------------


@dataclass(slots=True)
class ServiceCtx:
    request: Request
    settings: Settings
    session: AsyncSession
    audit: AuditLog
    store: ObjectStore
    runner: WorkflowRunner
    live: LiveBus
    actor: str = SERVICE_ACTOR

    @property
    def scope(self) -> RegionScope:
        return RegionScope.unrestricted()

    async def record(
        self,
        action: str,
        *,
        resource_type: str,
        resource_id: str,
        region: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        await self.audit.record(
            actor_id=self.actor,
            actor_ip=client_ip(self.request),
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            region=region,
            details=details or {},
        )


async def get_service_ctx(
    request: Request,
    settings: SettingsDep,
    session: DbDep,
    x_service_token: Annotated[str | None, Header(alias=SERVICE_TOKEN_HEADER)] = None,
) -> ServiceCtx:
    presented = x_service_token or _bearer(request)
    if not verify_service_token(presented, settings):
        raise AuthError("invalid service token")
    return ServiceCtx(
        request=request,
        settings=settings,
        session=session,
        audit=get_audit(request),
        store=get_object_store(request),
        runner=get_workflow_runner(request),
        live=get_live_bus(request),
    )


ServiceCtxDep = Annotated[ServiceCtx, Depends(get_service_ctx)]


# ---- candidate context -----------------------------------------------------------------------


@dataclass(slots=True)
class CandidateCtx:
    request: Request
    settings: Settings
    session: AsyncSession
    audit: AuditLog
    live: LiveBus
    claims: CandidateTokenClaims
    token_row: JoinTokenRow

    @property
    def interview_id(self) -> uuid.UUID:
        return self.claims.interview_id

    @property
    def actor(self) -> str:
        return f"candidate-{self.claims.interview_id}"

    async def record(
        self, action: str, *, region: str | None, details: dict[str, Any] | None = None
    ) -> None:
        await self.audit.record(
            actor_id=self.actor,
            actor_ip=client_ip(self.request),
            action=action,
            resource_type="interview",
            resource_id=str(self.interview_id),
            region=region,
            details=details or {},
        )


async def get_candidate_ctx(
    request: Request, settings: SettingsDep, session: DbDep
) -> CandidateCtx:
    """Authenticates follow-up candidate calls with the join token *after* it was used to join."""
    from interview_agent.db.repositories.interviews import InterviewRepository

    token = _bearer(request)
    if not token:
        raise AuthError("missing candidate token")
    claims = decode_candidate_token(token, settings)
    row = await InterviewRepository(session).get_join_token(claims.token_hash)
    if row is None or row.revoked:
        raise AuthError("unknown candidate token")
    if row.used_at is None:
        raise AuthError("candidate has not joined yet")
    if row.expires_at < datetime.now(UTC):
        raise AuthError("candidate token expired")
    return CandidateCtx(
        request=request,
        settings=settings,
        session=session,
        audit=get_audit(request),
        live=get_live_bus(request),
        claims=claims,
        token_row=row,
    )


CandidateCtxDep = Annotated[CandidateCtx, Depends(get_candidate_ctx)]


# ---- resource helpers -----------------------------------------------------------------------


def requisition_resource(row: RequisitionRow, **attrs: Any) -> ResourceRef:
    return ResourceRef(
        kind="requisition",
        id=str(row.id),
        region=row.region,
        business_unit=row.business_unit,
        requisition_id=str(row.id),
        owner_id=str(row.owner_id) if row.owner_id else "",
        attrs={"status": row.status, **attrs},
    )


def interview_resource(
    kind: str,
    interview: InterviewRow,
    requisition: RequisitionRow,
    resource_id: str | None = None,
    **attrs: Any,
) -> ResourceRef:
    return ResourceRef(
        kind=kind,
        id=resource_id or str(interview.id),
        region=interview.region,
        business_unit=requisition.business_unit,
        requisition_id=str(requisition.id),
        owner_id=str(requisition.owner_id) if requisition.owner_id else "",
        attrs={"state": interview.state, **attrs},
    )


async def load_interview_and_requisition(
    ctx: Ctx | ServiceCtx, interview_id: uuid.UUID, *, for_update: bool = False
) -> tuple[InterviewRow, RequisitionRow]:
    from interview_agent.db.repositories.interviews import InterviewRepository
    from interview_agent.db.repositories.requisitions import RequisitionRepository

    interview = await InterviewRepository(ctx.session, ctx.scope).get(
        interview_id, for_update=for_update
    )
    if interview is None:
        raise NotFoundError("interview")
    requisition = await RequisitionRepository(ctx.session, ctx.scope).get(interview.requisition_id)
    if requisition is None:
        raise NotFoundError("requisition")
    return interview, requisition


async def await_run(
    runner: WorkflowRunner, run_id: str, *, timeout_seconds: float = 15.0
) -> WorkflowStatus:
    """Poll a workflow run until it settles or the timeout passes (immediate for in-process)."""
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    while True:
        status = await runner.status(run_id)
        if status.state in {"succeeded", "failed"}:
            return status
        if asyncio.get_running_loop().time() >= deadline:
            return status
        await asyncio.sleep(0.25)
