"""Interviewer copilot (``/api/v1/interviews/{id}/copilot``): the ``copilot`` format.

A human interviewer (role ``interviewer``, assigned to the requisition, or the recruiter)
drives the interview from the console tab: start, ask one curated question at a time with
"follow up" or "new topic", record the candidate's answer (typed or transcribed server-side),
end. Everything lands in the same tables as the other formats, so the post-interview
fan-out, the review workflow and the audit trail are unchanged. See
:mod:`interview_agent.core.copilot`.
"""

from __future__ import annotations

import array
import io
import wave
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, UploadFile

from interview_agent.api.deps import (
    Ctx,
    CtxDep,
    await_run,
    interview_resource,
    load_interview_and_requisition,
)
from interview_agent.api.errors import ConflictError
from interview_agent.api.postflow import start_post_interview
from interview_agent.api.schemas import (
    CopilotAnswerIn,
    CopilotExchangeOut,
    CopilotNextIn,
    CopilotQuestionOut,
    CopilotResumeClaimOut,
    CopilotStateOut,
    CopilotTopicOut,
    CopilotTranscriptOut,
)
from interview_agent.config import get_settings
from interview_agent.core.copilot import CopilotSession, CurrentQuestion
from interview_agent.core.levels import ExperienceBand
from interview_agent.core.models import InterviewPlan, InterviewState
from interview_agent.core.modes import effective_interview_mode
from interview_agent.core.state import can_transition
from interview_agent.db.models import InterviewRow, RequisitionRow
from interview_agent.db.repositories.candidates import CandidateRepository
from interview_agent.db.repositories.interviews import InterviewRepository, row_to_plan
from interview_agent.providers import registry

router = APIRouter(prefix="/interviews/{interview_id}/copilot", tags=["copilot"])

STATE_KEY = "copilot"
AUDIO_FILE = File(...)
MAX_AUDIO_BYTES = 25 * 1024 * 1024


# ---- helpers --------------------------------------------------------------------------------


def _mode_of(interview: InterviewRow) -> str:
    return effective_interview_mode(interview.interview_mode, get_settings().interview_mode)


def _require_copilot(interview: InterviewRow) -> None:
    if _mode_of(interview) != "copilot":
        raise ConflictError("this interview does not use the copilot format")


def _state_of(interview: InterviewRow) -> dict[str, Any] | None:
    blob = interview.last_checkpoint or {}
    state = blob.get(STATE_KEY) if isinstance(blob, dict) else None
    return dict(state) if isinstance(state, dict) else None


def _store_state(interview: InterviewRow, state: dict[str, Any]) -> None:
    blob = (
        dict(interview.last_checkpoint or {}) if isinstance(interview.last_checkpoint, dict) else {}
    )
    blob[STATE_KEY] = state
    interview.last_checkpoint = blob


async def _plan_for(ctx: Ctx, interview: InterviewRow, *, generate: bool) -> InterviewPlan | None:
    repo = InterviewRepository(ctx.session, ctx.scope)
    row = await repo.latest_plan(interview.id)
    if row is None and generate:
        await ctx.session.commit()
        run_id = await ctx.runner.submit(
            "copilot.curate",
            {"interview_id": str(interview.id)},
            idempotency_key=f"copilot.curate:{interview.id}",
        )
        status = await await_run(ctx.runner, run_id, timeout_seconds=90.0)
        if status.state != "succeeded":
            raise HTTPException(
                status_code=503,
                detail=f"question list not ready: {status.state} {status.error or ''}".strip(),
            )
        await ctx.rescope()
        row = await repo.latest_plan(interview.id)
    return row_to_plan(row) if row is not None else None


def _session(interview: InterviewRow, plan: InterviewPlan) -> CopilotSession:
    settings = get_settings()
    return CopilotSession(
        plan,
        ExperienceBand(interview.band),
        registry.build_llm(settings),
        state=_state_of(interview),
        settings=settings,
    )


def _question_out(q: CurrentQuestion) -> CopilotQuestionOut:
    return CopilotQuestionOut(
        ladder_id=q.ladder_id,
        topic_id=q.topic_id,
        topic_name=q.topic_name,
        title=q.title,
        question=q.question,
        level=q.level,
        kind=q.kind,
        answer_guide=q.answer_guide,
        references=list(q.references),
    )


async def _resume_of(
    ctx: Ctx, interview: InterviewRow
) -> tuple[str, str, list[CopilotResumeClaimOut]]:
    """The parsed resume the planner used, for the interviewer's left-hand pane."""
    candidates = CandidateRepository(ctx.session)
    candidate = await candidates.get(interview.candidate_id)
    profile = await candidates.get_profile(interview.candidate_id)
    claims: list[CopilotResumeClaimOut] = []
    for raw in (profile.claims if profile is not None else None) or []:
        if not isinstance(raw, dict):
            continue
        claims.append(
            CopilotResumeClaimOut(
                kind=str(raw.get("kind", "")),
                text=str(raw.get("text", "")),
                technologies=[str(t) for t in raw.get("technologies", []) or []],
                years=raw.get("years"),
            )
        )
    return (
        candidate.full_name if candidate else "",
        (profile.summary if profile is not None else "") or "",
        claims,
    )


def _state_out(
    interview: InterviewRow,
    plan: InterviewPlan | None,
    session: CopilotSession | None,
    resume: tuple[str, str, list[CopilotResumeClaimOut]] = ("", "", []),
) -> CopilotStateOut:
    topics: list[CopilotTopicOut] = []
    if plan is not None:
        for item in sorted(plan.items, key=lambda i: i.order):
            questions = [
                CopilotQuestionOut(
                    ladder_id=lad.id,
                    topic_id=item.topic_id,
                    topic_name=item.topic_name,
                    title=lad.title,
                    question=lad.seed_question,
                    level=lad.starting_level,
                    answer_guide=lad.answer_guide,
                    references=list(lad.references),
                )
                for lad in item.ladders
            ]
            claims = [lad.context for lad in item.ladders if lad.context]
            topics.append(
                CopilotTopicOut(
                    topic_id=item.topic_id,
                    topic_name=item.topic_name,
                    origin=item.origin.value,
                    claims=list(dict.fromkeys(claims)),
                    questions=questions,
                    asked=session.asked_in_topic(item.topic_id) if session else 0,
                )
            )
    history = (
        [
            CopilotExchangeOut(
                question=_question_out(e.question),
                answer=e.answer,
                composite=e.composite,
                action=e.action,
                at_ms=e.at_ms,
            )
            for e in session.history
        ]
        if session
        else []
    )
    return CopilotStateOut(
        interview_id=interview.id,
        interview_mode="copilot",
        state=InterviewState(interview.state),
        ready=plan is not None,
        candidate_name=resume[0],
        resume_summary=resume[1],
        resume_claims=resume[2],
        topics=topics,
        current=_question_out(session.current) if session and session.current else None,
        awaiting_answer=bool(session and session.awaiting_answer),
        history=history,
        stt_provider=get_settings().stt_provider,
    )


async def _advance_to(ctx: Ctx, interview: InterviewRow, target: InterviewState) -> None:
    """Walk the state table to ``target`` (the copilot has no lobby / ID-check phases)."""
    repo = InterviewRepository(ctx.session, ctx.scope)
    path = [
        InterviewState.LOBBY,
        InterviewState.ID_CHECK,
        InterviewState.INTRO,
        InterviewState.QUESTIONING,
        InterviewState.CLOSING,
        InterviewState.ENDED,
    ]
    current = InterviewState(interview.state)
    if current == target:
        return
    if target not in path or (current in path and path.index(current) > path.index(target)):
        raise ConflictError(f"cannot move the interview from {current.value} to {target.value}")
    for step in path[: path.index(target) + 1]:
        current = InterviewState(interview.state)
        if current == step:
            continue
        if not can_transition(current, step):
            if current in path and path.index(current) > path.index(step):
                continue
            raise ConflictError(f"cannot move the interview from {current.value} to {step.value}")
        await repo.transition(interview, step)


async def _load(ctx: Ctx, interview_id: UUID, action: str) -> tuple[InterviewRow, RequisitionRow]:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("interview", interview, requisition), action)
    _require_copilot(interview)
    return interview, requisition


# ---- routes ---------------------------------------------------------------------------------


@router.get("", response_model=CopilotStateOut)
async def get_state(interview_id: UUID, ctx: CtxDep) -> CopilotStateOut:
    """The curated list, the current question and the exchanges so far."""
    interview, _ = await _load(ctx, interview_id, "read_plan")
    plan = await _plan_for(ctx, interview, generate=False)
    session = _session(interview, plan) if plan is not None else None
    return _state_out(interview, plan, session, await _resume_of(ctx, interview))


@router.post("/start", response_model=CopilotStateOut)
async def start(interview_id: UUID, ctx: CtxDep) -> CopilotStateOut:
    """Make sure the question list exists and put the interview into questioning."""
    interview, requisition = await _load(ctx, interview_id, "run_copilot")
    plan = await _plan_for(ctx, interview, generate=True)
    assert plan is not None
    await _advance_to(ctx, interview, InterviewState.QUESTIONING)
    session = _session(interview, plan)
    _store_state(interview, session.to_state())
    await ctx.record(
        "copilot.start",
        interview_resource("interview", interview, requisition),
        details={"topics": len(plan.items)},
    )
    return _state_out(interview, plan, session, await _resume_of(ctx, interview))


@router.post("/next", response_model=CopilotStateOut)
async def next_question(interview_id: UUID, body: CopilotNextIn, ctx: CtxDep) -> CopilotStateOut:
    """Hand the interviewer the next question: a follow-up on the current topic or a new one."""
    interview, requisition = await _load(ctx, interview_id, "run_copilot")
    if InterviewState(interview.state) != InterviewState.QUESTIONING:
        raise ConflictError("start the interview first")
    plan = await _plan_for(ctx, interview, generate=False)
    if plan is None:
        raise ConflictError("the question list is not ready")
    session = _session(interview, plan)
    question = await session.next(body.choice, body.topic_id)
    if question is None:
        raise ConflictError("every curated question has been asked; end the interview")
    _store_state(interview, session.to_state())
    await ctx.record(
        "copilot.next",
        interview_resource("interview", interview, requisition),
        details={
            "choice": body.choice,
            "topic_id": str(question.topic_id),
            "kind": question.kind,
            "level": question.level,
        },
    )
    return _state_out(interview, plan, session, await _resume_of(ctx, interview))


@router.post("/answer", response_model=CopilotStateOut)
async def record_answer(interview_id: UUID, body: CopilotAnswerIn, ctx: CtxDep) -> CopilotStateOut:
    """Store the candidate's answer to the current question and score it."""
    interview, requisition = await _load(ctx, interview_id, "run_copilot")
    if InterviewState(interview.state) != InterviewState.QUESTIONING:
        raise ConflictError("start the interview first")
    plan = await _plan_for(ctx, interview, generate=False)
    if plan is None:
        raise ConflictError("the question list is not ready")
    session = _session(interview, plan)
    if session.current is None:
        raise ConflictError("ask a question before recording an answer")
    segments, evaluation = await session.record_answer(body.text, interview.id)
    repo = InterviewRepository(ctx.session, ctx.scope)
    await repo.add_segments(interview, segments)
    if evaluation is not None:
        await repo.add_evaluations(interview, [evaluation])
    _store_state(interview, session.to_state())
    await ctx.record(
        "copilot.answer",
        interview_resource("interview", interview, requisition),
        details={
            "source": body.source,
            "chars": len(body.text),
            "scored": evaluation is not None,
            "action": evaluation.action.value if evaluation else None,
        },
    )
    return _state_out(interview, plan, session, await _resume_of(ctx, interview))


@router.post("/transcribe", response_model=CopilotTranscriptOut)
async def transcribe(
    interview_id: UUID, ctx: CtxDep, audio: UploadFile = AUDIO_FILE
) -> CopilotTranscriptOut:
    """Speech-to-text for a short WAV clip (PCM16) captured in the console: the candidate's
    answer from the interviewer's microphone or from the Teams window's audio."""
    interview, _ = await _load(ctx, interview_id, "run_copilot")
    raw = await audio.read()
    if len(raw) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="audio clip too large")
    try:
        pcm, sample_rate, duration_ms = _wav_to_pcm16_mono(raw)
    except (wave.Error, EOFError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"expected a PCM16 WAV clip: {exc}") from exc
    settings = get_settings()
    stt = registry.build_stt(settings)

    async def chunks() -> AsyncIterator[bytes]:
        yield pcm

    texts: list[str] = []
    confidences: list[float] = []
    try:
        async for event in stt.stream(
            chunks(), sample_rate=sample_rate, language=interview.language
        ):
            if event.is_final and event.text.strip():
                texts.append(event.text.strip())
                if event.confidence is not None:
                    confidences.append(event.confidence)
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"transcription failed: {type(exc).__name__}"
        ) from exc
    return CopilotTranscriptOut(
        text=" ".join(texts),
        confidence=(sum(confidences) / len(confidences)) if confidences else None,
        duration_ms=duration_ms,
        provider=settings.stt_provider,
    )


@router.post("/end", response_model=CopilotStateOut)
async def end(interview_id: UUID, ctx: CtxDep) -> CopilotStateOut:
    """Close the interview and start the post-interview fan-out (grading, report)."""
    interview, requisition = await _load(ctx, interview_id, "run_copilot")
    plan = await _plan_for(ctx, interview, generate=False)
    session = _session(interview, plan) if plan is not None else None
    if InterviewState(interview.state) not in {InterviewState.QUESTIONING, InterviewState.CLOSING}:
        raise ConflictError("the interview is not running")
    await _advance_to(ctx, interview, InterviewState.ENDED)
    await ctx.record(
        "copilot.end",
        interview_resource("interview", interview, requisition),
        details={"answers": sum(1 for e in session.history if e.answer) if session else 0},
    )
    await start_post_interview(ctx.session, ctx.runner, interview)
    await ctx.rescope()
    return _state_out(interview, plan, session, await _resume_of(ctx, interview))


# ---- audio ----------------------------------------------------------------------------------


def _wav_to_pcm16_mono(raw: bytes) -> tuple[bytes, int, int]:
    """PCM16 mono bytes, sample rate and duration from a WAV file (16-bit, 1 or 2 channels)."""
    with wave.open(io.BytesIO(raw), "rb") as wf:
        channels, width, rate, frames = (
            wf.getnchannels(),
            wf.getsampwidth(),
            wf.getframerate(),
            wf.getnframes(),
        )
        data = wf.readframes(frames)
    if width != 2:
        raise ValueError(f"unsupported sample width {width * 8} bit")
    if channels not in (1, 2):
        raise ValueError(f"unsupported channel count {channels}")
    if channels == 2:
        samples = array.array("h")
        samples.frombytes(data)
        mono = array.array(
            "h", ((samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples) - 1, 2))
        )
        data = mono.tobytes()
    duration_ms = int(len(data) / 2 / rate * 1000) if rate else 0
    return data, rate, duration_ms
