"""Candidate API (``/candidate/v1``): one-time join, consent, browser events, status.

The join token is consumed by ``POST /join``; the candidate app then presents the same JWT
as a bearer token for the follow-up calls, which are accepted only after the join and until
the token expires. Nothing here exposes internal data (plan, grades, flags).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import (
    APIRouter,
    HTTPException,
    Request,
)

from interview_agent.api.auth import AuthError, decode_candidate_token, livekit_access_token
from interview_agent.api.deps import (
    CandidateCtx,
    CandidateCtxDep,
    DbDep,
    SettingsDep,
    client_ip,
    get_audit,
    get_live_bus,
)
from interview_agent.api.errors import ConflictError, NotFoundError
from interview_agent.api.live import build_live_status
from interview_agent.api.schemas import (
    CandidateAckOut,
    CandidateConsentIn,
    CandidateEventIn,
    CandidateJoinIn,
    CandidateJoinOut,
    CandidateRejoinIn,
    CandidateStatusOut,
)
from interview_agent.core.models import IntegrityFlag, IntegrityFlagKind, InterviewState, utcnow
from interview_agent.core.state import LIVE_STATES
from interview_agent.db.models import InterviewRow
from interview_agent.db.repositories.base import RegionScope
from interview_agent.db.repositories.candidates import CandidateRepository
from interview_agent.db.repositories.interviews import InterviewRepository, row_to_flag
from interview_agent.db.repositories.requisitions import RequisitionRepository

router = APIRouter(tags=["candidate"])

RECORDING_NOTICE = (
    "This interview is recorded (audio, video and transcript) so the hiring team can review "
    "it. An AI interviewer asks the questions; a human reviews the result."
)
DURATION_KEYS = ("duration_ms", "durationMs", "duration")
FOCUS_LOSS_EVENTS = ("visibility_hidden", "focus_lost")
FOCUS_BACK_EVENTS = ("visibility_visible", "focus_gained")


def first_name(full_name: str) -> str:
    return (full_name.split() or ["there"])[0]


def candidate_state(state: InterviewState) -> str:
    if state == InterviewState.SCHEDULED:
        return "not_started"
    if state in LIVE_STATES:
        return "in_progress"
    return "closed"


def _duration(details: dict[str, Any]) -> int | None:
    for key in DURATION_KEYS:
        value = details.get(key)
        if isinstance(value, int | float) and value >= 0:
            return int(value)
    return None


@router.post("/join", response_model=CandidateJoinOut)
async def join(
    body: CandidateJoinIn, request: Request, settings: SettingsDep, session: DbDep
) -> CandidateJoinOut:
    """Exchange the one-time link token for a LiveKit room token; SCHEDULED -> LOBBY."""
    claims = decode_candidate_token(body.token, settings)
    repo = InterviewRepository(session, RegionScope.unrestricted())
    token_row = await repo.get_join_token(claims.token_hash, for_update=True)
    if token_row is None or token_row.revoked or token_row.interview_id != claims.interview_id:
        raise AuthError("unknown join token")
    if token_row.used_at is not None:
        raise AuthError("join token already used")
    if token_row.expires_at < datetime.now(UTC):
        raise AuthError("join token expired")
    interview = await repo.get(claims.interview_id, for_update=True)
    if interview is None:
        raise NotFoundError("interview")
    state = InterviewState(interview.state)
    if state != InterviewState.SCHEDULED:
        raise ConflictError(f"interview is {state.value}")
    candidate = await CandidateRepository(session).get(interview.candidate_id)
    if candidate is None:
        raise NotFoundError("candidate")
    token_row.used_at = utcnow()
    await repo.transition(interview, InterviewState.LOBBY)
    room = interview.room_name or f"interview-{interview.id}"
    interview.room_name = room
    await session.flush()
    livekit_token = livekit_access_token(
        room=room,
        identity=f"candidate-{interview.id}",
        name=first_name(candidate.full_name),
        settings=settings,
    )
    await get_audit(request).record(
        actor_id=f"candidate-{interview.id}",
        actor_ip=client_ip(request),
        action="interview.join",
        resource_type="interview",
        resource_id=str(interview.id),
        region=interview.region,
        details={"room": room, "token_jti": claims.jti},
    )
    await _publish(request, interview)
    return CandidateJoinOut(
        interview_id=interview.id,
        room_name=room,
        livekit_url=settings.livekit_public_url or settings.livekit_url,
        livekit_token=livekit_token,
        candidate_first_name=first_name(candidate.full_name),
        minutes_total=settings.interview_minutes_total,
        recording_notice=RECORDING_NOTICE,
        state=InterviewState(interview.state),
    )


@router.post("/rejoin", response_model=CandidateJoinOut)
async def rejoin(
    body: CandidateRejoinIn, request: Request, settings: SettingsDep, session: DbDep
) -> CandidateJoinOut:
    """Re-mint a LiveKit token for a candidate whose connection dropped while the interview
    is live; the join token must already have been used and still be valid."""
    claims = decode_candidate_token(body.token, settings)
    repo = InterviewRepository(session, RegionScope.unrestricted())
    token_row = await repo.get_join_token(claims.token_hash)
    if token_row is None or token_row.revoked or token_row.used_at is None:
        raise AuthError("join first")
    if token_row.expires_at < datetime.now(UTC):
        raise AuthError("join token expired")
    interview = await repo.get(claims.interview_id)
    if interview is None:
        raise NotFoundError("interview")
    if InterviewState(interview.state) not in LIVE_STATES:
        raise ConflictError("interview is not live")
    candidate = await CandidateRepository(session).get(interview.candidate_id)
    if candidate is None:
        raise NotFoundError("candidate")
    room = interview.room_name or f"interview-{interview.id}"
    await get_audit(request).record(
        actor_id=f"candidate-{interview.id}",
        actor_ip=client_ip(request),
        action="interview.rejoin",
        resource_type="interview",
        resource_id=str(interview.id),
        region=interview.region,
    )
    return CandidateJoinOut(
        interview_id=interview.id,
        room_name=room,
        livekit_url=settings.livekit_public_url or settings.livekit_url,
        livekit_token=livekit_access_token(
            room=room,
            identity=f"candidate-{interview.id}",
            name=first_name(candidate.full_name),
            settings=settings,
        ),
        candidate_first_name=first_name(candidate.full_name),
        minutes_total=settings.interview_minutes_total,
        recording_notice=RECORDING_NOTICE,
        state=InterviewState(interview.state),
    )


async def _publish(request: Request, interview: InterviewRow) -> None:
    live = get_live_bus(request)
    await live.publish(build_live_status(interview, plan_items=None, flags=[]))


async def _own_interview(ctx: CandidateCtx, interview_id: UUID | None) -> InterviewRow:
    if interview_id is not None and interview_id != ctx.interview_id:
        raise HTTPException(status_code=403, detail="token is for another interview")
    interview = await InterviewRepository(ctx.session, RegionScope.unrestricted()).get(
        ctx.interview_id
    )
    if interview is None:
        raise NotFoundError("interview")
    return interview


async def _consent(
    ctx: CandidateCtx, body: CandidateConsentIn, interview_id: UUID | None
) -> CandidateAckOut:
    interview = await _own_interview(ctx, interview_id)
    interview.consent_recording = body.recording
    interview.consent_id_capture = body.id_capture
    interview.consent_at = utcnow()
    await ctx.session.flush()
    await ctx.record(
        "candidate.consent",
        region=interview.region,
        details={"recording": body.recording, "id_capture": body.id_capture},
    )
    return CandidateAckOut(ok=True)


async def _events(
    ctx: CandidateCtx, body: CandidateEventIn, interview_id: UUID | None
) -> CandidateAckOut:
    interview = await _own_interview(ctx, interview_id)
    repo = InterviewRepository(ctx.session, RegionScope.unrestricted())
    details = dict(body.details)
    flags: list[IntegrityFlag] = []
    if body.kind in FOCUS_LOSS_EVENTS:
        duration = _duration(details)
        if duration is not None:
            flags.append(
                IntegrityFlag(
                    interview_id=interview.id,
                    kind=IntegrityFlagKind.FOCUS_LOST,
                    start_ms=body.at_ms,
                    end_ms=body.at_ms + duration,
                    confidence=1.0,
                    details={"event": body.kind, "duration_ms": duration},
                )
            )
    elif body.kind in FOCUS_BACK_EVENTS:
        # Pair with the previous loss event that carried no duration.
        previous = await repo.last_candidate_event(interview.id, FOCUS_LOSS_EVENTS)
        if (
            previous is not None
            and _duration(previous.details or {}) is None
            and previous.at_ms <= body.at_ms
        ):
            flags.append(
                IntegrityFlag(
                    interview_id=interview.id,
                    kind=IntegrityFlagKind.FOCUS_LOST,
                    start_ms=previous.at_ms,
                    end_ms=body.at_ms,
                    confidence=1.0,
                    details={
                        "event": previous.kind,
                        "duration_ms": body.at_ms - previous.at_ms,
                        "paired": True,
                    },
                )
            )
            details["paired_event_id"] = str(previous.id)
    await repo.add_candidate_event(interview, body.kind, body.at_ms, details)
    created = await repo.add_flags(interview, flags)
    if created:
        all_flags = [row_to_flag(f) for f in await repo.list_flags(interview.id)]
        plan = await repo.latest_plan(interview.id)
        await ctx.live.publish(
            build_live_status(
                interview, plan_items=list(plan.items) if plan else None, flags=all_flags[-20:]
            )
        )
    await ctx.record(
        "candidate.event",
        region=interview.region,
        details={"kind": body.kind, "at_ms": body.at_ms, "flags_created": created},
    )
    return CandidateAckOut(ok=True, flags_created=created)


async def _status(ctx: CandidateCtx, interview_id: UUID | None) -> CandidateStatusOut:
    interview = await _own_interview(ctx, interview_id)
    return CandidateStatusOut(
        interview_id=interview.id,
        state=candidate_state(InterviewState(interview.state)),
    )


@router.post("/consent", response_model=CandidateAckOut)
async def consent(body: CandidateConsentIn, ctx: CandidateCtxDep) -> CandidateAckOut:
    return await _consent(ctx, body, None)


@router.post("/interviews/{interview_id}/consent", response_model=CandidateAckOut)
async def consent_for(
    interview_id: UUID, body: CandidateConsentIn, ctx: CandidateCtxDep
) -> CandidateAckOut:
    return await _consent(ctx, body, interview_id)


@router.post("/events", response_model=CandidateAckOut)
async def events(body: CandidateEventIn, ctx: CandidateCtxDep) -> CandidateAckOut:
    return await _events(ctx, body, None)


@router.post("/interviews/{interview_id}/events", response_model=CandidateAckOut)
async def events_for(
    interview_id: UUID, body: CandidateEventIn, ctx: CandidateCtxDep
) -> CandidateAckOut:
    return await _events(ctx, body, interview_id)


@router.get("/status", response_model=CandidateStatusOut)
async def status(ctx: CandidateCtxDep) -> CandidateStatusOut:
    return await _status(ctx, None)


@router.get("/interviews/{interview_id}/status", response_model=CandidateStatusOut)
async def status_for(interview_id: UUID, ctx: CandidateCtxDep) -> CandidateStatusOut:
    return await _status(ctx, interview_id)


__all__ = ["RequisitionRepository", "router"]
