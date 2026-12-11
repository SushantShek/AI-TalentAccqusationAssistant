"""Authentication: dev header, service token, candidate one-time tokens, LiveKit token."""

from __future__ import annotations

import jwt
import pytest

from interview_agent.api.auth import (
    AuthError,
    decode_candidate_token,
    issue_candidate_token,
    livekit_access_token,
    principal_from_claims,
)
from interview_agent.config import Settings, get_settings
from tests.api.conftest import Flow, recruiter_headers, service_headers


async def test_missing_credentials_is_401(client) -> None:  # type: ignore[no-untyped-def]
    r = await client.get("/api/v1/me")
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


async def test_dev_header_yields_principal(client) -> None:  # type: ignore[no-untyped-def]
    r = await client.get("/api/v1/me", headers=recruiter_headers())
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == "recruiter-1"
    assert body["roles"] == ["recruiter"]
    assert body["regions"] == ["ap-south-1"]
    assert sorted(body["clearances"]) == ["idv", "pii"]


async def test_malformed_dev_header_is_401(client) -> None:  # type: ignore[no-untyped-def]
    r = await client.get("/api/v1/me", headers={"X-Dev-Principal": "not json"})
    assert r.status_code == 401


async def test_dev_header_rejected_outside_dev_mode(db) -> None:  # type: ignore[no-untyped-def]
    import httpx

    from interview_agent.api.main import create_app

    settings = get_settings().model_copy(update={"auth_mode": "oidc"})
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.get("/api/v1/me", headers=recruiter_headers())
    assert r.status_code == 401
    assert "not accepted" in r.json()["detail"]


async def test_service_token_constant_time_check(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    ok = await client.get(
        f"/agent/v1/interviews/{flow.interview_id}/context", headers=service_headers()
    )
    assert ok.status_code == 200, ok.text
    bad = await client.get(
        f"/agent/v1/interviews/{flow.interview_id}/context", headers={"X-Service-Token": "wrong"}
    )
    assert bad.status_code == 401
    bearer = await client.get(
        f"/agent/v1/interviews/{flow.interview_id}/context",
        headers={"Authorization": f"Bearer {service_headers()['X-Service-Token']}"},
    )
    assert bearer.status_code == 200
    # Console principals are not service identities.
    console = await client.get(
        f"/agent/v1/interviews/{flow.interview_id}/context", headers=recruiter_headers()
    )
    assert console.status_code == 401


async def test_candidate_token_is_one_time(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    first = await client.post("/candidate/v1/join", json={"token": flow.join_token})
    assert first.status_code == 200, first.text
    second = await client.post("/candidate/v1/join", json={"token": flow.join_token})
    assert second.status_code == 401
    assert "already used" in second.json()["detail"]


async def test_candidate_token_garbage_is_401(client) -> None:  # type: ignore[no-untyped-def]
    r = await client.post("/candidate/v1/join", json={"token": "nope"})
    assert r.status_code == 401
    forged = jwt.encode(
        {"typ": "candidate", "iid": "x", "jti": "1", "exp": 4_000_000_000},
        "other",
        algorithm="HS256",
    )
    r = await client.post("/candidate/v1/join", json={"token": forged})
    assert r.status_code == 401


async def test_candidate_token_expired(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    settings = get_settings()
    issued = issue_candidate_token(flow.interview["id"], settings, ttl_seconds=-120)
    with pytest.raises(AuthError):
        decode_candidate_token(issued.token, settings)
    r = await client.post("/candidate/v1/join", json={"token": issued.token})
    assert r.status_code == 401


async def test_follow_up_candidate_calls_need_join_first(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    headers = {"Authorization": f"Bearer {flow.join_token}"}
    before = await client.get("/candidate/v1/status", headers=headers)
    assert before.status_code == 401
    assert (
        await client.post("/candidate/v1/join", json={"token": flow.join_token})
    ).status_code == 200
    after = await client.get("/candidate/v1/status", headers=headers)
    assert after.status_code == 200
    assert after.json() == {"interview_id": flow.interview_id, "state": "in_progress"}


def test_livekit_token_claims() -> None:
    settings = Settings(livekit_api_key="devkey", livekit_api_secret="devsecret")
    token = livekit_access_token(
        room="interview-abc", identity="candidate-abc", settings=settings, name="Asha"
    )
    claims = jwt.decode(token, "devsecret", algorithms=["HS256"])
    assert claims["iss"] == "devkey"
    assert claims["sub"] == "candidate-abc"
    assert claims["name"] == "Asha"
    assert claims["video"] == {
        "room": "interview-abc",
        "roomJoin": True,
        "canPublish": True,
        "canSubscribe": True,
        "canPublishData": True,
    }
    assert claims["exp"] > claims["nbf"]


def test_principal_from_keycloak_claims() -> None:
    principal = principal_from_claims(
        {
            "sub": "4f3d",
            "email": "reviewer@interview.local",
            "realm_access": {"roles": ["reviewer", "offline_access"]},
            "region": "ap-south-1",
            "business_unit": "Digital",
            "clearances": ["pii"],
        }
    )
    assert principal.id == "4f3d"
    assert [r.value for r in principal.roles] == ["reviewer"]
    assert principal.regions == ["ap-south-1"]
    assert principal.business_units == ["Digital"]
    assert [c.value for c in principal.clearances] == ["pii"]
