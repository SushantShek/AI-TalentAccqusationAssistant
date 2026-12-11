"""Authorization: the LocalAuthorizer rules table and its effect through the API."""

from __future__ import annotations

from uuid import uuid4

import pytest

from interview_agent.api.authz import LocalAuthorizer, ResourceRef
from interview_agent.core.models import Clearance, Principal, Role
from tests.api.conftest import (
    Flow,
    compliance_headers,
    dev_headers,
    recruiter_headers,
    reviewer_headers,
)

REQ = uuid4()


def principal(
    role: Role, *, regions=("ap-south-1",), bus=("Digital",), clearances=(), assigned=()
) -> Principal:  # type: ignore[no-untyped-def]
    return Principal(
        id="p-1",
        roles=[role],
        regions=list(regions),
        business_units=list(bus),
        clearances=[Clearance(c) for c in clearances],
        assigned_requisitions=list(assigned),
    )


def resource(kind: str, *, region: str = "ap-south-1", bu: str = "Digital", **attrs) -> ResourceRef:  # type: ignore[no-untyped-def]
    return ResourceRef(
        kind=kind, id="r-1", region=region, business_unit=bu, requisition_id=str(REQ), attrs=attrs
    )


decide = LocalAuthorizer.decide


@pytest.mark.parametrize(
    "action", ["create", "read", "update", "close", "upload_topic_sheet", "assign_reviewer"]
)
def test_recruiter_requisition_in_scope(action: str) -> None:
    assert decide(principal(Role.RECRUITER), resource("requisition"), action)


def test_recruiter_out_of_region_denied() -> None:
    assert not decide(
        principal(Role.RECRUITER), resource("requisition", region="eu-central-1"), "read"
    )
    assert not decide(principal(Role.RECRUITER), resource("interview", bu="Cloud"), "read")
    # Global region and "all" business units widen the scope.
    assert decide(
        principal(Role.RECRUITER, regions=("global",), bus=("all",)),
        resource("requisition", region="eu-central-1", bu="Cloud"),
        "read",
    )


def test_recruiter_pii_and_idv_clearances() -> None:
    plain = principal(Role.RECRUITER)
    assert not decide(plain, resource("transcript"), "read")
    assert not decide(plain, resource("recording"), "read")
    assert not decide(plain, resource("idv_check"), "read")
    cleared = principal(Role.RECRUITER, clearances=("pii", "idv"))
    assert decide(cleared, resource("transcript"), "read")
    assert decide(cleared, resource("recording"), "read")
    assert decide(cleared, resource("idv_check"), "read")
    # decide needs assignment or ownership on top of the idv clearance
    assert not decide(cleared, resource("idv_check"), "decide")
    assert decide(
        principal(Role.RECRUITER, clearances=("idv",), assigned=(REQ,)),
        resource("idv_check"),
        "decide",
    )
    owner = ResourceRef(
        kind="idv_check",
        id="x",
        region="ap-south-1",
        business_unit="Digital",
        requisition_id=str(REQ),
        owner_id="p-1",
    )
    assert decide(principal(Role.RECRUITER, clearances=("idv",)), owner, "decide")


def test_recruiter_reports_only_published() -> None:
    p = principal(Role.RECRUITER)
    assert decide(p, resource("report", status="published"), "read_published")
    assert not decide(p, resource("report", status="draft"), "read_draft")
    assert not decide(p, resource("report"), "override")
    assert not decide(p, resource("report"), "publish")


def test_reviewer_requires_assignment() -> None:
    unassigned = principal(Role.REVIEWER, clearances=("pii", "idv"))
    assigned = principal(Role.REVIEWER, clearances=("pii", "idv"), assigned=(REQ,))
    for kind, action in [
        ("interview", "read"),
        ("interview", "read_plan"),
        ("transcript", "read"),
        ("recording", "read"),
        ("report", "read_draft"),
        ("report", "override"),
        ("report", "publish"),
        ("idv_check", "read"),
    ]:
        assert not decide(unassigned, resource(kind), action), (kind, action)
        assert decide(assigned, resource(kind), action), (kind, action)
    # Reviewers never create or abort interviews, nor decide IDV.
    assert not decide(assigned, resource("interview"), "create")
    assert not decide(assigned, resource("interview"), "abort")
    assert not decide(assigned, resource("idv_check"), "decide")
    # Transcript needs no pii for an assigned reviewer; recording does.
    no_pii = principal(Role.REVIEWER, assigned=(REQ,))
    assert decide(no_pii, resource("transcript"), "read")
    assert not decide(no_pii, resource("recording"), "read")
    assert not decide(no_pii, resource("idv_check"), "read")
    assert not decide(assigned, resource("report", region="eu-central-1"), "read_draft")


def test_hiring_manager_rules() -> None:
    hm = principal(Role.HIRING_MANAGER, assigned=(REQ,))
    assert decide(hm, resource("requisition"), "read")
    assert decide(hm, resource("interview"), "read")
    assert decide(hm, resource("report"), "read_published")
    assert decide(hm, resource("report"), "comment")
    assert not decide(hm, resource("report"), "override")
    assert not decide(hm, resource("transcript"), "read")
    assert decide(
        principal(Role.HIRING_MANAGER, assigned=(REQ,), clearances=("pii",)),
        resource("transcript"),
        "read",
    )
    assert not decide(principal(Role.HIRING_MANAGER), resource("interview"), "read")


def test_admin_rules() -> None:
    admin = principal(Role.ADMIN, regions=("global",), bus=("all",))
    assert decide(admin, resource("user"), "read")
    assert decide(admin, resource("user"), "manage")
    assert decide(admin, resource("requisition"), "read")
    assert not decide(admin, resource("requisition"), "create")
    assert not decide(admin, resource("transcript"), "read")
    assert not decide(admin, resource("idv_check"), "read")
    assert decide(
        principal(Role.ADMIN, regions=("global",), bus=("all",), clearances=("pii",)),
        resource("transcript"),
        "read",
    )


def test_compliance_is_read_only() -> None:
    comp = principal(Role.COMPLIANCE, regions=("ap-south-1",), bus=())
    assert decide(comp, resource("audit_event"), "read")
    assert decide(comp, resource("idv_check"), "read")
    assert decide(comp, resource("report", status="published"), "read_published")
    assert not decide(comp, resource("report"), "read_draft")
    assert not decide(comp, resource("report"), "override")
    assert not decide(comp, resource("report"), "publish")
    assert not decide(comp, resource("requisition"), "create")
    assert not decide(comp, resource("interview"), "abort")
    assert not decide(comp, resource("transcript"), "read")
    assert decide(principal(Role.COMPLIANCE, clearances=("pii",)), resource("transcript"), "read")
    assert not decide(comp, resource("audit_event", region="eu-central-1"), "read")
    assert decide(
        principal(Role.COMPLIANCE, regions=("global",)),
        resource("audit_event", region="eu-central-1"),
        "read",
    )


def test_no_role_denied() -> None:
    nobody = Principal(
        id="n",
        regions=["global"],
        business_units=["all"],
        clearances=[Clearance.PII, Clearance.IDV],
    )
    assert not decide(nobody, resource("requisition"), "read")


# ---- through the API ---------------------------------------------------------------------------


async def test_api_region_scope_hides_rows(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    eu = recruiter_headers(region="eu-central-1")
    r = await client.get(f"/api/v1/requisitions/{flow.requisition_id}", headers=eu)
    assert r.status_code == 404  # row-level region filter runs before the policy check
    listing = await client.get("/api/v1/requisitions", headers=eu)
    assert listing.status_code == 200 and listing.json() == []
    wrong_bu = recruiter_headers(business_unit="Cloud")
    r = await client.get(f"/api/v1/requisitions/{flow.requisition_id}", headers=wrong_bu)
    assert r.status_code == 403


async def test_api_create_out_of_scope_denied(client) -> None:  # type: ignore[no-untyped-def]
    r = await client.post(
        "/api/v1/requisitions",
        json={
            "title": "Architect",
            "band": "architect",
            "business_unit": "Cloud",
            "region": "eu-central-1",
        },
        headers=recruiter_headers(),
    )
    assert r.status_code == 403


async def test_api_reviewer_unassigned_vs_assigned(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    unassigned = reviewer_headers()
    r = await client.get(f"/api/v1/interviews/{flow.interview_id}", headers=unassigned)
    assert r.status_code == 403
    assigned = reviewer_headers(flow.requisition_id)
    r = await client.get(f"/api/v1/interviews/{flow.interview_id}", headers=assigned)
    assert r.status_code == 200
    r = await client.post(f"/api/v1/interviews/{flow.interview_id}/abort", headers=assigned)
    assert r.status_code == 403


async def test_api_recording_needs_pii(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    no_pii = recruiter_headers(clearances=["idv"])
    r = await client.get(f"/api/v1/interviews/{flow.interview_id}/recording-url", headers=no_pii)
    assert r.status_code == 403
    r = await client.get(f"/api/v1/interviews/{flow.interview_id}/transcript", headers=no_pii)
    assert r.status_code == 403
    with_pii = recruiter_headers(clearances=["pii"])
    r = await client.get(f"/api/v1/interviews/{flow.interview_id}/transcript", headers=with_pii)
    assert r.status_code == 200
    r = await client.get(f"/api/v1/interviews/{flow.interview_id}/recording-url", headers=with_pii)
    assert r.status_code == 404  # allowed, but nothing recorded yet


async def test_api_compliance_audit_and_denials(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    comp = compliance_headers()
    r = await client.get("/api/v1/audit", headers=comp)
    assert r.status_code == 200 and len(r.json()) > 0
    r = await client.post(
        "/api/v1/requisitions",
        json={
            "title": "x",
            "band": "architect",
            "business_unit": "Digital",
            "region": "ap-south-1",
        },
        headers=comp,
    )
    assert r.status_code == 403
    recruiter = recruiter_headers()
    r = await client.get("/api/v1/audit", headers=recruiter)
    assert r.status_code == 403


async def test_every_decision_is_audited(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    denied = await client.get(f"/api/v1/interviews/{flow.interview_id}", headers=reviewer_headers())
    assert denied.status_code == 403
    events = await client.get(
        "/api/v1/audit",
        params={"actor_id": "reviewer-1", "action": "authz.*"},
        headers=compliance_headers(),
    )
    assert events.status_code == 200
    decisions = {(e["action"], e["decision"]) for e in events.json()}
    assert ("authz.interview.read", "deny") in decisions


async def test_dev_principal_without_roles(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    headers = dev_headers(id="nobody", regions=["global"], business_units=["all"])
    r = await client.get(f"/api/v1/interviews/{flow.interview_id}", headers=headers)
    assert r.status_code == 403
