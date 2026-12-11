"""Authentication: OIDC bearer tokens, dev principal header, candidate one-time tokens and
the service token. Also mints LiveKit access tokens for candidates.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import jwt
from jwt import PyJWK

from interview_agent.config import Settings
from interview_agent.core.models import Clearance, Principal, Role

CANDIDATE_TOKEN_TYPE = "candidate"
DEV_PRINCIPAL_HEADER = "X-Dev-Principal"
SERVICE_TOKEN_HEADER = "X-Service-Token"


class AuthError(Exception):
    """Raised for any authentication failure; the API maps it to 401."""

    def __init__(self, detail: str = "not authenticated") -> None:
        super().__init__(detail)
        self.detail = detail


# ---- OIDC --------------------------------------------------------------------------------


class JWKSCache:
    """Fetches the IdP's JWKS with httpx and caches it for ``ttl_seconds``."""

    def __init__(self, url: str, *, ttl_seconds: int = 600) -> None:
        self._url = url
        self._ttl = ttl_seconds
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at = 0.0

    async def get_key(self, kid: str | None) -> PyJWK:
        stale = time.monotonic() - self._fetched_at > self._ttl
        if stale or (kid and kid not in self._keys):
            await self._refresh()
        if kid is None:
            if len(self._keys) == 1:
                return next(iter(self._keys.values()))
            raise AuthError("token has no key id")
        try:
            return self._keys[kid]
        except KeyError as exc:
            raise AuthError("unknown signing key") from exc

    async def _refresh(self) -> None:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(self._url)
            response.raise_for_status()
            data = response.json()
        keys: dict[str, PyJWK] = {}
        for entry in data.get("keys", []):
            if entry.get("use", "sig") != "sig":
                continue
            try:
                keys[entry.get("kid", "")] = PyJWK.from_dict(entry)
            except Exception:  # unsupported key type
                continue
        self._keys = keys
        self._fetched_at = time.monotonic()


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    if isinstance(value, list | tuple | set):
        return [str(v) for v in value if v is not None]
    return [str(value)]


def principal_from_claims(claims: dict[str, Any]) -> Principal:
    """Map OIDC claims (Keycloak dev realm shape) to a Principal."""
    roles_raw = _as_list(claims.get("roles"))
    if not roles_raw:
        roles_raw = _as_list((claims.get("realm_access") or {}).get("roles"))
    roles = [Role(r) for r in roles_raw if r in Role.__members__.values()]
    regions = _as_list(claims.get("regions")) or _as_list(claims.get("region"))
    bus = _as_list(claims.get("business_units")) or _as_list(claims.get("business_unit"))
    clearances = [
        Clearance(c)
        for c in _as_list(claims.get("clearances") or claims.get("clearance"))
        if c in Clearance.__members__.values()
    ]
    assigned: list[UUID] = []
    for raw in _as_list(claims.get("assigned_requisitions")):
        try:
            assigned.append(UUID(raw))
        except ValueError:
            continue
    return Principal(
        id=str(claims["sub"]),
        email=claims.get("email"),
        roles=roles,
        regions=regions,
        business_units=bus,
        clearances=clearances,
        assigned_requisitions=assigned,
    )


class OIDCValidator:
    def __init__(self, settings: Settings, jwks: JWKSCache | None = None) -> None:
        self._issuer = settings.oidc_issuer
        self._audience = settings.oidc_audience
        self._jwks = jwks or JWKSCache(settings.jwks_url)

    async def validate(self, token: str) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthError("malformed token") from exc
        key = await self._jwks.get_key(header.get("kid"))
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key=key.key,
                algorithms=[header.get("alg", "RS256")],
                audience=self._audience,
                issuer=self._issuer,
                options={"require": ["exp", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise AuthError(f"invalid token: {exc.__class__.__name__}") from exc
        return claims


# ---- dev mode ----------------------------------------------------------------------------


def dev_mode_enabled(settings: Settings) -> bool:
    return settings.auth_mode == "dev" and settings.app_env in {"dev", "test"}


def principal_from_dev_header(raw: str) -> Principal:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AuthError("invalid dev principal header") from exc
    if not isinstance(data, dict) or "id" not in data:
        raise AuthError("dev principal needs an id")
    try:
        return Principal.model_validate(data)
    except ValueError as exc:
        raise AuthError(f"invalid dev principal: {exc}") from exc


# ---- service token -----------------------------------------------------------------------


def verify_service_token(presented: str | None, settings: Settings) -> bool:
    if not presented or not settings.service_token:
        return False
    return hmac.compare_digest(presented.encode(), settings.service_token.encode())


# ---- candidate tokens --------------------------------------------------------------------


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(slots=True)
class IssuedCandidateToken:
    token: str
    token_hash: str
    expires_at: datetime
    jti: str


def issue_candidate_token(
    interview_id: UUID, settings: Settings, *, ttl_seconds: int | None = None
) -> IssuedCandidateToken:
    """Interview-scoped HS256 JWT; the API stores only its sha256 and marks it used on join."""
    now = datetime.now(UTC)
    ttl = ttl_seconds if ttl_seconds is not None else settings.candidate_token_ttl_seconds
    expires_at = now + timedelta(seconds=ttl)
    jti = secrets.token_urlsafe(16)
    claims = {
        "typ": CANDIDATE_TOKEN_TYPE,
        "sub": f"candidate-{interview_id}",
        "iid": str(interview_id),
        "jti": jti,
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()) - 5,
        "exp": int(expires_at.timestamp()),
        "iss": settings.api_base_url,
    }
    token = jwt.encode(claims, settings.candidate_token_secret, algorithm="HS256")
    return IssuedCandidateToken(
        token=token, token_hash=hash_token(token), expires_at=expires_at, jti=jti
    )


@dataclass(slots=True)
class CandidateTokenClaims:
    interview_id: UUID
    jti: str
    token_hash: str
    expires_at: datetime


def decode_candidate_token(token: str, settings: Settings) -> CandidateTokenClaims:
    try:
        claims = jwt.decode(
            token,
            settings.candidate_token_secret,
            algorithms=["HS256"],
            options={"require": ["exp", "iid", "jti"]},
            leeway=5,
        )
    except jwt.PyJWTError as exc:
        raise AuthError("invalid candidate token") from exc
    if claims.get("typ") != CANDIDATE_TOKEN_TYPE:
        raise AuthError("invalid candidate token")
    try:
        interview_id = UUID(str(claims["iid"]))
    except ValueError as exc:
        raise AuthError("invalid candidate token") from exc
    return CandidateTokenClaims(
        interview_id=interview_id,
        jti=str(claims["jti"]),
        token_hash=hash_token(token),
        expires_at=datetime.fromtimestamp(int(claims["exp"]), tz=UTC),
    )


# ---- LiveKit -----------------------------------------------------------------------------


def livekit_access_token(
    *,
    room: str,
    identity: str,
    settings: Settings,
    name: str | None = None,
    ttl_seconds: int = 4 * 60 * 60,
    can_publish: bool = True,
    can_subscribe: bool = True,
) -> str:
    """LiveKit JWT (HS256) with the video grant for one room; see docs/PROTOCOL.md."""
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": settings.livekit_api_key,
        "sub": identity,
        "nbf": now - 5,
        "exp": now + ttl_seconds,
        "jti": secrets.token_urlsafe(8),
        "video": {
            "room": room,
            "roomJoin": True,
            "canPublish": can_publish,
            "canSubscribe": can_subscribe,
            "canPublishData": True,
        },
    }
    if name:
        claims["name"] = name
    return jwt.encode(claims, settings.livekit_api_secret, algorithm="HS256")
