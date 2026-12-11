"""Authorization: the rules table in docs/AUTHZ.md, evaluated by Cerbos or locally.

``CerbosAuthorizer`` asks the PDP at ``settings.cerbos_url``; ``LocalAuthorizer`` is the same
table in Python for tests and for dev when Cerbos is unreachable. Every decision is written
to the audit log by :class:`AuditedAuthorizer`.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from interview_agent.core.models import Clearance, Principal, Role

log = logging.getLogger(__name__)


def principal_uuid(principal_id: str) -> uuid.UUID:
    """Principal ids are OIDC subjects (strings). UUID-typed columns (``owner_id``,
    ``reviewer_id``, ``published_by``) store the id itself when it is a UUID (Keycloak
    subjects are) and a stable uuid5 of it otherwise (dev principals)."""
    try:
        return uuid.UUID(principal_id)
    except ValueError:
        return uuid.uuid5(uuid.NAMESPACE_URL, f"principal:{principal_id}")


@dataclass(slots=True)
class ResourceRef:
    """A resource as Cerbos sees it: kind, id and the common attributes."""

    kind: str
    id: str
    region: str
    business_unit: str = ""
    requisition_id: str = ""
    owner_id: str = ""
    attrs: dict[str, Any] = field(default_factory=dict)

    def cerbos_attrs(self) -> dict[str, Any]:
        base: dict[str, Any] = {
            "region": self.region,
            "business_unit": self.business_unit,
            "requisition_id": self.requisition_id,
            "owner_id": self.owner_id,
        }
        if self.kind in {"candidate", "transcript", "recording"}:
            base["contains_pii"] = True
        if self.kind == "idv_check":
            base["contains_idv"] = True
        base.update(self.attrs)
        return base


class Authorizer(Protocol):
    name: str

    async def check(self, principal: Principal, resource: ResourceRef, action: str) -> bool: ...


def principal_attrs(principal: Principal) -> dict[str, Any]:
    return {
        "regions": list(principal.regions),
        "business_units": list(principal.business_units),
        "clearances": [c.value for c in principal.clearances],
        "assigned_requisitions": [str(r) for r in principal.assigned_requisitions],
        "email": principal.email or "",
    }


# ---- local rules table --------------------------------------------------------------------

REQUISITION_ACTIONS = frozenset(
    {"create", "read", "update", "close", "upload_topic_sheet", "assign_reviewer"}
)
INTERVIEW_ACTIONS = frozenset(
    {"create", "read", "read_live", "read_plan", "edit_plan", "abort", "run_copilot"}
)


class LocalAuthorizer:
    """Python implementation of the AUTHZ.md rules table."""

    name = "local"

    async def check(self, principal: Principal, resource: ResourceRef, action: str) -> bool:
        return self.decide(principal, resource, action)

    @staticmethod
    def decide(principal: Principal, resource: ResourceRef, action: str) -> bool:
        p = principal
        r = resource
        region_ok = "global" in p.regions or r.region in p.regions
        # Resources that belong to no business unit (candidates before they are scheduled)
        # pass the BU check; the region check always applies.
        bu_ok = (
            "all" in p.business_units or not r.business_unit or r.business_unit in p.business_units
        )
        scope_ok = region_ok and bu_ok
        assigned = bool(r.requisition_id) and r.requisition_id in {
            str(x) for x in p.assigned_requisitions
        }
        owner = bool(r.owner_id) and r.owner_id in {p.id, str(principal_uuid(p.id))}
        pii = Clearance.PII in p.clearances
        idv = Clearance.IDV in p.clearances
        roles = set(p.roles)
        kind, act = r.kind, action

        if Role.RECRUITER in roles:
            if kind == "requisition" and act in REQUISITION_ACTIONS and scope_ok:
                return True
            if kind == "candidate" and act in {"create", "read", "upload_resume"} and scope_ok:
                return True
            if kind == "interview" and act in INTERVIEW_ACTIONS and scope_ok:
                return True
            if kind == "idv_check" and scope_ok and idv:
                if act == "read":
                    return True
                if act == "decide" and (assigned or owner):
                    return True
            if kind == "report" and act == "read_published" and scope_ok:
                return True
            if kind in {"transcript", "recording"} and act == "read" and scope_ok and pii:
                return True

        if Role.REVIEWER in roles and scope_ok and assigned:
            if kind == "interview" and act in {"read", "read_plan"}:
                return True
            if kind == "transcript" and act == "read":
                return True
            if kind == "recording" and act == "read" and pii:
                return True
            if kind == "report" and act in {"read_draft", "read_published", "override", "publish"}:
                return True
            if kind == "idv_check" and act == "read" and idv:
                return True

        if Role.INTERVIEWER in roles and scope_ok and assigned:
            # Runs the copilot interview for assigned requisitions; reads what it produced.
            if kind == "requisition" and act == "read":
                return True
            if kind == "interview" and act in {"read", "read_plan", "run_copilot"}:
                return True
            if kind == "transcript" and act == "read":
                return True
            if kind == "report" and act == "read_draft":
                return True

        if Role.HIRING_MANAGER in roles and scope_ok:
            if kind == "requisition" and act == "read":
                return True
            if assigned:
                if kind == "interview" and act == "read":
                    return True
                if kind == "report" and act in {"read_published", "comment"}:
                    return True
                if kind == "transcript" and act == "read" and pii:
                    return True

        if Role.ADMIN in roles:
            if kind == "user" and act in {"read", "manage"}:
                return True
            if kind == "requisition" and act == "read" and scope_ok:
                return True
            # No candidate PII by default: only with explicit clearances.
            if kind in {"transcript", "recording"} and act == "read" and scope_ok and pii:
                return True
            if kind == "idv_check" and act == "read" and scope_ok and idv:
                return True

        if Role.COMPLIANCE in roles and region_ok:
            if kind == "audit_event" and act == "read":
                return True
            if kind == "idv_check" and act == "read":
                return True
            if kind == "report" and act == "read_published":
                return True
            if kind in {"transcript", "recording"} and act == "read" and pii:
                return True

        return False


# ---- Cerbos ------------------------------------------------------------------------------


class CerbosAuthorizer:
    """Asks the Cerbos PDP; falls back to the local table in dev/test when it is unreachable
    and denies otherwise."""

    name = "cerbos"

    def __init__(
        self, url: str, *, fallback: LocalAuthorizer | None = None, timeout_secs: float = 2.0
    ) -> None:
        self._url = url
        self._timeout = timeout_secs
        self._fallback = fallback
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            from cerbos.sdk.client import AsyncCerbosClient

            self._client = AsyncCerbosClient(
                self._url, timeout_secs=self._timeout, raise_on_error=True
            )
        return self._client

    async def check(self, principal: Principal, resource: ResourceRef, action: str) -> bool:
        from cerbos.sdk.model import Principal as CerbosPrincipal
        from cerbos.sdk.model import Resource as CerbosResource

        cp = CerbosPrincipal(
            id=principal.id,
            roles={r.value for r in principal.roles},
            attr=principal_attrs(principal),
        )
        cr = CerbosResource(id=resource.id, kind=resource.kind, attr=resource.cerbos_attrs())
        try:
            allowed = await self._get_client().is_allowed(action, cp, cr)
            return bool(allowed)
        except Exception as exc:  # network / PDP failure
            if self._fallback is not None:
                log.warning("cerbos unreachable (%s); using local rules", type(exc).__name__)
                return await self._fallback.check(principal, resource, action)
            log.error("cerbos unreachable (%s); denying", type(exc).__name__)
            return False

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None


def build_authorizer(*, cerbos_url: str, app_env: str, mode: str = "cerbos") -> Authorizer:
    if mode == "local" or app_env == "test":
        return LocalAuthorizer()
    fallback = LocalAuthorizer() if app_env == "dev" else None
    return CerbosAuthorizer(cerbos_url, fallback=fallback)
