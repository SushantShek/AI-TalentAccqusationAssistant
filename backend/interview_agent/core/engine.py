"""Live interview engine (design doc sections 5, 8, 9, 10, 15).

One :class:`InterviewEngine` drives one conversation: it opens, walks the plan's topics
and ladders, applies the climb/hold/pivot rules from the answer scorer, redirects drift,
scaffolds clarifications, guards every sentence it speaks, nudges on silence, closes with
the recruiter's script and checkpoints after every turn so a replacement worker can resume.

Only the conversational reply is on the hot path. The answer scorer, drift detector and
clarification detector run concurrently with a per-sidecar timeout; a late result is
dropped. The disclosure guard checks each sentence before it is yielded for TTS.
"""

from __future__ import annotations

import asyncio
import random
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import structlog

from interview_agent.config import Settings, get_settings
from interview_agent.core import grading
from interview_agent.core.interfaces import AgentTurn
from interview_agent.core.levels import (
    GOOD_ANSWER_THRESHOLD,
    LEVEL_DESCRIPTIONS,
    MAX_CLARIFICATIONS_PER_QUESTION,
    MAX_LATERAL_PROBES_PER_LEVEL,
    MAX_WEAK_ANSWERS_PER_LADDER,
    DepthLevel,
    ExperienceBand,
    LadderAction,
    band_profile,
    ladder_action,
)
from interview_agent.core.models import (
    AnswerScore,
    Checkpoint,
    ClarificationVerdict,
    DisclosureTier,
    DisclosureVerdict,
    DriftLabel,
    DriftVerdict,
    IntegrityFlag,
    IntegrityFlagKind,
    InterviewPlan,
    InterviewState,
    Ladder,
    LineGrade,
    PlanItem,
    RecentTurn,
    Speaker,
    TopicGrade,
    TopicOrigin,
    TranscriptSegment,
    TurnEvaluation,
    utcnow,
)
from interview_agent.core.phrases import PhraseBank
from interview_agent.core.planner import TopicPlanner
from interview_agent.core.sidecars import (
    SIDECAR_TIMEOUT_MS,
    AnswerScorer,
    ClarificationDetector,
    DisclosureGuard,
    DriftDetector,
)
from interview_agent.core.state import InterviewStateMachine
from interview_agent.prompts import PROMPT_VERSION, SAFE_FALLBACK, render
from interview_agent.providers.base import LLMMessage, LLMProvider, LLMRequest

log = structlog.get_logger(__name__)

SILENCE_NUDGE_MS = 8000
RECENT_TURNS = 6
MAX_STATEMENTS_PER_TURN = 2
MAX_QUESTIONS_PER_TURN = 1
MAX_PROCESS_QUESTIONS = 3
#: Consecutive turns without a scorer verdict before the engine moves on anyway.
MAX_UNSCORED_STREAK = 2
#: Consecutive off-topic / adjacent redirects on one line of questioning before moving on.
MAX_REDIRECTS_PER_LADDER = 2
#: How long ``close()`` waits for answer scores that missed their turn budget.
LATE_SCORE_SETTLE_S = 5.0

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_QUESTION_START = re.compile(
    r"^(?:what|when|where|who|why|how|which|is|are|do|does|did|can|could|will|would|should)\b",
    re.IGNORECASE,
)
# Interviewer asks are often imperatives ("Walk me through ...") that end in a full stop.
_IMPERATIVE_ASK = re.compile(
    r"^(?:walk me through|talk me through|take me through|tell me|describe|explain|"
    r"could you|can you|would you|give me|suppose|imagine|say you)\b",
    re.IGNORECASE,
)


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(text.strip()) if s.strip()]


def is_question(sentence: str) -> bool:
    s = sentence.strip()
    return s.endswith("?") or bool(_IMPERATIVE_ASK.match(s))


def shape_turn(
    sentences: list[str],
    *,
    max_statements: int = MAX_STATEMENTS_PER_TURN,
    max_questions: int = MAX_QUESTIONS_PER_TURN,
) -> list[str]:
    """Keep at most ``max_statements`` statements and the last ``max_questions`` questions."""
    questions = [s for s in sentences if is_question(s)]
    if not questions and sentences:
        # Nothing reads as a question: the last sentence is the ask, keep it.
        questions, sentences = [sentences[-1]], sentences[:-1]
    statements = [s for s in sentences if not is_question(s)][:max_statements]
    kept_questions = questions[-max_questions:] if max_questions else []
    return [*statements, *kept_questions]


@dataclass
class _Reply:
    """What the engine decided to say, before the disclosure guard runs."""

    scripted: list[str] = field(default_factory=list)
    request: LLMRequest | None = None
    ensure_question: str | None = None
    evaluations: list[TurnEvaluation] = field(default_factory=list)
    flags: list[IntegrityFlag] = field(default_factory=list)
    topic_id: UUID | None = None
    ladder_id: UUID | None = None
    level: int | None = None
    should_end: bool = False
    shape: bool = True
    is_nudge: bool = False


class InterviewEngine:
    """Implements :class:`interview_agent.core.interfaces.LiveEngine`."""

    def __init__(
        self,
        plan: InterviewPlan,
        band: ExperienceBand,
        llm: LLMProvider,
        *,
        candidate_first_name: str,
        closing_script: str,
        language: str = "en",
        settings: Settings | None = None,
        checkpoint: Checkpoint | None = None,
        clock: Callable[[], int] | None = None,
    ) -> None:
        self.plan = plan
        self.band = band
        self.profile = band_profile(band)
        self.llm = llm
        self.candidate_first_name = candidate_first_name
        self.closing_script = closing_script
        self.language = language
        self.settings = settings or get_settings()
        self.phrases = PhraseBank(language, random.Random(plan.interview_id.int & 0xFFFF))
        sidecar_model = self.settings.llm_sidecar_model
        self.scorer: AnswerScorer = AnswerScorer(llm, sidecar_model)
        self.drift: DriftDetector = DriftDetector(llm, sidecar_model)
        self.clarifier: ClarificationDetector = ClarificationDetector(llm, sidecar_model)
        self.guard: DisclosureGuard = DisclosureGuard(llm, sidecar_model)
        self.sidecar_timeout_ms = getattr(self.settings, "sidecar_timeout_ms", SIDECAR_TIMEOUT_MS)
        self.guard_timeout_ms = getattr(self.settings, "guard_timeout_ms", self.sidecar_timeout_ms)
        self.use_llm_guard = True
        # Answer scores that missed the turn budget: still running, recorded when they land.
        self._late_scores: set[asyncio.Task[Any]] = set()
        self._late_evaluations: list[TurnEvaluation] = []
        self._planner = TopicPlanner(settings=self.settings)
        start_mono = time.monotonic()
        self._clock = clock or (lambda: int((time.monotonic() - start_mono) * 1000))

        if checkpoint is not None:
            self._cp = checkpoint.model_copy(deep=True)
            self._resumed = True
        else:
            self._cp = Checkpoint(
                interview_id=plan.interview_id,
                state=InterviewState.INTRO,
                plan_version=plan.version,
                level=self.profile.starting_level,
            )
            self._resumed = False
        self._sm = InterviewStateMachine(self._cp.state)

        self.segments: list[TranscriptSegment] = []
        self.evaluations: list[TurnEvaluation] = []
        self.flags: list[IntegrityFlag] = []
        self.probe_results: list[bool] = []
        self.unclear_questions: list[dict[str, Any]] = []
        self.live_line_grades: list[LineGrade] = []
        self.live_topic_grades: list[TopicGrade] = []
        self.last_turn: AgentTurn | None = None

        self._current_question: str = self._question_from_recent_turns()
        self._question_asked_at_ms: int = self._cp.elapsed_ms
        self._questioning_started_ms: int = 0 if self._resumed else -1
        self._adjacent_used = 0
        self._nudged = False
        self._holds_on_ladder = 0
        self._unscored_streak = 0
        self._redirects_on_ladder = 0
        self._process_questions = 0
        self._stop_requested = False
        self._system_prefix: str | None = None

    # ------------------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------------------
    @property
    def checkpoint(self) -> Checkpoint:
        return self._cp

    @property
    def state(self) -> InterviewState:
        return self._sm.state

    def restore_history(
        self,
        *,
        segments: list[TranscriptSegment] | None = None,
        evaluations: list[TurnEvaluation] | None = None,
        flags: list[IntegrityFlag] | None = None,
    ) -> None:
        """Re-attach persisted transcript and evaluations after resuming from a checkpoint."""
        if segments:
            self.segments = list(segments)
        if evaluations:
            self.evaluations = list(evaluations)
        if flags:
            self.flags = list(flags)

    async def start(self) -> AgentTurn:
        state = self._sm.state
        reply = _Reply(shape=False)
        if state is InterviewState.INTRO and not self._resumed:
            minutes = round(self.plan.minutes_questioning)
            reply.scripted = [self.phrases.opening(self.candidate_first_name, minutes)]
            self._current_question = "Are you ready to begin?"
        elif state in (InterviewState.INTRO, InterviewState.QUESTIONING):
            question = self._current_question or self._seed_for_position() or ""
            reply.scripted = [self.phrases.resume_after_pause(self.candidate_first_name, question)]
            item, ladder = self._position()
            reply.topic_id = item.topic_id if item else None
            reply.ladder_id = ladder.id if ladder else None
            reply.level = self._cp.level
        elif state is InterviewState.CLOSING:
            reply.scripted = [self.phrases.closing(self.candidate_first_name, self.closing_script)]
        else:
            reply.scripted = [self.phrases.goodbye(self.candidate_first_name)]
            reply.should_end = True
        self._resumed = False
        return await self._speak(reply)

    async def on_candidate_turn(self, segment: TranscriptSegment) -> AgentTurn:
        async for _ in self.stream_candidate_turn(segment):
            pass
        assert self.last_turn is not None
        return self.last_turn

    async def stream_candidate_turn(self, segment: TranscriptSegment) -> AsyncIterator[str]:
        """Yield guarded sentences one by one for TTS; ``last_turn`` is set when exhausted."""
        reply = await self._plan_reply(segment)
        async for sentence in self._render(reply):
            yield sentence

    async def on_silence(self, elapsed_ms: int) -> AgentTurn | None:
        if self._sm.state not in (InterviewState.INTRO, InterviewState.QUESTIONING):
            return None
        if elapsed_ms < SILENCE_NUDGE_MS or self._nudged:
            return None
        self._nudged = True
        item, ladder = self._position()
        reply = _Reply(
            scripted=[self.phrases.silence_nudge()],
            topic_id=item.topic_id if item else None,
            ladder_id=ladder.id if ladder else None,
            level=self._cp.level,
            shape=False,
            is_nudge=True,
        )
        return await self._speak(reply)

    async def close(self) -> AgentTurn:
        # Give a late answer score one more budget to land so the last turn carries it.
        await self._settle_late_scores()
        state = self._sm.state
        if state is InterviewState.ENDED:
            return await self._speak(
                _Reply(
                    scripted=[self.phrases.goodbye(self.candidate_first_name)],
                    should_end=True,
                    shape=False,
                )
            )
        if state is InterviewState.CLOSING:
            self._advance(InterviewState.ENDED)
            return await self._speak(
                _Reply(
                    scripted=[self.phrases.goodbye(self.candidate_first_name)],
                    should_end=True,
                    shape=False,
                )
            )
        if state is InterviewState.INTRO:
            self._advance(InterviewState.QUESTIONING)
        return await self._speak(self._closing_reply())

    # ------------------------------------------------------------------------------
    # Rendering: guard, record, checkpoint
    # ------------------------------------------------------------------------------
    async def _speak(self, reply: _Reply) -> AgentTurn:
        async for _ in self._render(reply):
            pass
        assert self.last_turn is not None
        return self.last_turn

    async def _render(self, reply: _Reply) -> AsyncIterator[str]:
        spoken: list[str] = []
        flags = list(reply.flags)
        last_block: DisclosureVerdict | None = None
        statements_left = MAX_STATEMENTS_PER_TURN
        questions_left = MAX_QUESTIONS_PER_TURN

        async def emit(sentence: str) -> str:
            nonlocal last_block
            verdict = await self._guard_sentence(sentence)
            if not verdict.allowed:
                last_block = verdict
                flags.append(
                    IntegrityFlag(
                        interview_id=self.plan.interview_id,
                        kind=IntegrityFlagKind.DISCLOSURE_BLOCKED,
                        start_ms=self._now(),
                        end_ms=self._now(),
                        confidence=0.9,
                        details={"reason": verdict.reason, "tier": DisclosureTier.C.value},
                    )
                )
                log.warning(
                    "engine.disclosure_blocked",
                    interview_id=str(self.plan.interview_id),
                    reason=verdict.reason,
                )
                sentence = verdict.replacement or SAFE_FALLBACK
            spoken.append(sentence)
            return sentence

        scripted = [s for part in reply.scripted for s in split_sentences(part)]
        if reply.shape:
            scripted = shape_turn(scripted)
        for sentence in scripted:
            if is_question(sentence):
                questions_left -= 1
            else:
                statements_left -= 1
            yield await emit(sentence)

        if reply.request is not None:
            async for sentence in self._stream_llm_sentences(reply.request):
                # Only a sentence that actually ends in "?" closes the turn. An imperative
                # lead-in ("Suppose a partition became hot.") reads as an ask to
                # ``is_question`` but is the set-up for the question that follows it; it
                # takes a statement slot and the stream continues.
                if sentence.rstrip().endswith("?"):
                    if questions_left <= 0:
                        continue
                    questions_left -= 1
                else:
                    if statements_left <= 0:
                        continue
                    statements_left -= 1
                yield await emit(sentence)
                if questions_left <= 0:
                    break

        if reply.ensure_question and not any(is_question(s) for s in spoken):
            yield await emit(reply.ensure_question)

        self._commit(reply, spoken, flags, last_block)

    async def _stream_llm_sentences(self, request: LLMRequest) -> AsyncIterator[str]:
        buffer = ""
        try:
            async for delta in self.llm.stream(request):
                buffer += delta
                while True:
                    m = _SENTENCE_SPLIT.search(buffer)
                    if not m:
                        break
                    sentence, buffer = buffer[: m.start()].strip(), buffer[m.end() :]
                    if sentence:
                        yield sentence
        except Exception as exc:
            log.warning(
                "engine.llm_stream_failed",
                interview_id=str(self.plan.interview_id),
                error=type(exc).__name__,
            )
        tail = buffer.strip()
        if tail and tail[-1] in ".!?":
            yield tail
        elif tail:
            # An unterminated tail means the stream was cut off (max_tokens or a dropped
            # connection); speaking a fragment reads badly, and ``ensure_question`` covers
            # the missing question.
            log.warning(
                "engine.llm_stream_truncated",
                interview_id=str(self.plan.interview_id),
                dropped=len(tail),
            )

    async def _guard_sentence(self, sentence: str) -> DisclosureVerdict:
        verdict = self.guard.guard_sentence(sentence)
        if not verdict.allowed or not self.use_llm_guard:
            return verdict
        try:
            return await asyncio.wait_for(
                self.guard.run(sentence), timeout=self.guard_timeout_ms / 1000
            )
        except TimeoutError:
            log.warning("engine.guard_timeout", interview_id=str(self.plan.interview_id))
        except Exception as exc:
            log.warning(
                "engine.guard_failed",
                interview_id=str(self.plan.interview_id),
                error=type(exc).__name__,
            )
        return verdict

    def _commit(
        self,
        reply: _Reply,
        spoken: list[str],
        flags: list[IntegrityFlag],
        last_block: DisclosureVerdict | None,
    ) -> None:
        text = " ".join(spoken).strip()
        now = self._now()
        self.segments.append(
            TranscriptSegment(
                interview_id=self.plan.interview_id,
                speaker=Speaker.AGENT,
                text=text,
                start_ms=now,
                end_ms=now,
            )
        )
        self.flags.extend(f for f in flags if f not in self.flags)
        self._push_recent(Speaker.AGENT, text)
        if not reply.is_nudge:
            # A nudge repeats the standing question; it does not become a new one.
            questions = [s for s in spoken if is_question(s)]
            if questions:
                self._current_question = questions[-1]
            self._question_asked_at_ms = now
            self._nudged = False
        self._write_checkpoint()
        self.last_turn = AgentTurn(
            text=text,
            state=self._sm.state,
            evaluations=list(reply.evaluations) + self._take_late_evaluations(),
            flags=flags,
            disclosure=last_block,
            checkpoint=self._cp.model_copy(deep=True),
            topic_id=reply.topic_id,
            ladder_id=reply.ladder_id,
            level=reply.level,
            should_end=reply.should_end or self._sm.state is InterviewState.ENDED,
        )
        log.info(
            "engine.turn",
            interview_id=str(self.plan.interview_id),
            state=self._sm.state.value,
            item=self._cp.item_index,
            ladder=self._cp.ladder_index,
            level=self._cp.level,
            flags=len(flags),
        )

    def _write_checkpoint(self) -> None:
        self._cp.state = self._sm.state
        self._cp.plan_version = self.plan.version
        self._cp.elapsed_ms = self._now()
        self._cp.recent_turns = self._cp.recent_turns[-RECENT_TURNS:]
        self._cp.updated_at = utcnow()

    def _push_recent(self, speaker: Speaker, text: str) -> None:
        self._cp.recent_turns.append(RecentTurn(speaker=speaker, text=text))
        self._cp.recent_turns = self._cp.recent_turns[-RECENT_TURNS:]

    # ------------------------------------------------------------------------------
    # Deciding what to say
    # ------------------------------------------------------------------------------
    async def _plan_reply(self, segment: TranscriptSegment) -> _Reply:
        self.segments.append(segment)
        self._push_recent(Speaker.CANDIDATE, segment.text)
        self._cp.elapsed_ms = max(self._cp.elapsed_ms, segment.end_ms, self._clock())
        state = self._sm.state

        if state is InterviewState.ENDED:
            return _Reply(
                scripted=[self.phrases.goodbye(self.candidate_first_name)],
                should_end=True,
                shape=False,
            )
        if state is InterviewState.CLOSING:
            return await self._closing_followup(segment)
        if state is InterviewState.INTRO:
            self._advance(InterviewState.QUESTIONING)
            now = self._now()
            self._questioning_started_ms = now
            self._cp.topic_started_ms = now
            self._cp.ladder_started_ms = now
            if self.guard.is_stop_request(segment.text):
                return self._stop_reply()
            return self._new_topic_reply(first=True)

        # QUESTIONING ------------------------------------------------------------
        item, ladder = self._position()
        if item is None or ladder is None:
            return self._closing_reply()
        if self.guard.is_stop_request(segment.text):
            return self._stop_reply()

        request_kind = self.guard.classify_request(segment.text)
        if request_kind.tier is DisclosureTier.C:
            return self._reply_at_position(
                [SAFE_FALLBACK, self._current_question], item, ladder, shape=False
            )
        if request_kind.tier is DisclosureTier.B:
            tier_b = self._tier_b_reply(request_kind.reason, item, ladder)
            if tier_b is not None:
                return tier_b

        score, drift, clarification = await self._run_sidecars(segment, item, ladder)

        asks_clarification = bool(clarification and clarification.is_clarification_request) or bool(
            score and score.needs_clarification and segment.text.rstrip().endswith("?")
        )
        if asks_clarification:
            kind = (
                clarification.kind if clarification and clarification.kind != "none" else "restate"
            )
            term = clarification.term if clarification else None
            return self._clarification_reply(kind, term, item, ladder)

        if drift is not None and drift.label is DriftLabel.OFF_TOPIC:
            return self._redirect_or_move_on(
                segment, item, ladder, adjacent=False, confidence=drift.confidence
            )
        if drift is not None and drift.label is DriftLabel.ADJACENT:
            if self._adjacent_used >= 1:
                return self._redirect_or_move_on(
                    segment, item, ladder, adjacent=True, confidence=drift.confidence
                )
            self._adjacent_used += 1
        self._redirects_on_ladder = 0

        if score is None:
            self._unscored_streak += 1
            if self._unscored_streak >= MAX_UNSCORED_STREAK:
                self._unscored_streak = 0
                return self._finish_ladder_reply(item)
            return self._follow_up_reply(
                item,
                ladder,
                hint=LadderAction.HOLD,
                instruction=(
                    "Ask one follow-up on the same point from a different angle, with a "
                    "concrete scenario."
                ),
            )
        self._unscored_streak = 0

        evaluation = TurnEvaluation(
            interview_id=self.plan.interview_id,
            segment_id=segment.id,
            topic_id=item.topic_id,
            ladder_id=ladder.id,
            level=self._cp.level,
            correctness=score.correctness,
            depth=score.depth,
            specificity=score.specificity,
            hedging=score.hedging,
            needs_clarification=False,
            evidence_quote=score.evidence_quote[:400],
            notes=score.notes or None,
            action=ladder_action(score.composite),
        )
        self.evaluations.append(evaluation)
        self._cp.scored_answers_on_ladder += 1
        reply = self._apply_ladder(evaluation, item, ladder)
        reply.evaluations.append(evaluation)
        return reply

    def _apply_ladder(self, evaluation: TurnEvaluation, item: PlanItem, ladder: Ladder) -> _Reply:
        composite = evaluation.composite
        action = evaluation.action
        level = self._cp.level

        if level >= DepthLevel.NEXT_BAND_PROBE:
            self.probe_results.append(composite >= GOOD_ANSWER_THRESHOLD)
            return self._finish_ladder_reply(item)

        if self._time_up(item, ladder):
            return self._finish_ladder_reply(item)

        if action is LadderAction.CLIMB:
            return self._climb(item, ladder, fast=True)

        if action is LadderAction.HOLD:
            self._holds_on_ladder += 1
            if self._cp.lateral_used < MAX_LATERAL_PROBES_PER_LEVEL:
                self._cp.lateral_used += 1
                return self._follow_up_reply(
                    item,
                    ladder,
                    hint=LadderAction.HOLD,
                    instruction=(
                        "The answer was partial. Ask one lateral probe at the same depth: a "
                        "different angle or a concrete scenario on the same point."
                    ),
                )
            if composite >= GOOD_ANSWER_THRESHOLD and level < ladder.max_level:
                return self._climb(item, ladder, fast=False)
            return self._finish_ladder_reply(item)

        # Weak answer.
        self._cp.weak_count += 1
        if self._cp.weak_count >= MAX_WEAK_ANSWERS_PER_LADDER:
            return self._finish_ladder_reply(item)
        if level == 2 and ladder.starting_level == 2:
            self._cp.level = 1
            self._cp.lateral_used = 0
            return self._follow_up_reply(
                item,
                ladder,
                hint=LadderAction.PIVOT,
                instruction=(
                    "Step back to the fundamentals: ask the candidate to define or describe "
                    "the concept itself in plain terms."
                ),
            )
        if self._cp.lateral_used < MAX_LATERAL_PROBES_PER_LEVEL:
            self._cp.lateral_used += 1
            return self._follow_up_reply(
                item,
                ladder,
                hint=LadderAction.PIVOT,
                instruction=(
                    "Give the candidate one more chance at the same depth with a bounded, "
                    "concrete scenario on the same point."
                ),
            )
        return self._finish_ladder_reply(item)

    def _climb(self, item: PlanItem, ladder: Ladder, *, fast: bool) -> _Reply:
        level = self._cp.level
        if level < ladder.max_level:
            self._cp.level = level + 1
            self._cp.lateral_used = 0
            return self._follow_up_reply(
                item,
                ladder,
                hint=LadderAction.CLIMB,
                instruction=(
                    "The answer was good. Acknowledge neutrally and ask the next question one "
                    f"step deeper on the same line: {LEVEL_DESCRIPTIONS[self._cp.level]}."
                ),
            )
        fast_climb = (
            fast
            and self._holds_on_ladder == 0
            and self._cp.weak_count == 0
            and ladder.max_level >= DepthLevel.EVALUATE
        )
        if fast_climb and ladder.next_band_probe and self.profile.next_band is not None:
            self._cp.level = DepthLevel.NEXT_BAND_PROBE
            self._cp.lateral_used = 0
            return self._reply_at_position(
                [self.phrases.acknowledgement(), ladder.next_band_probe], item, ladder
            )
        return self._finish_ladder_reply(item)

    def _finish_ladder_reply(self, item: PlanItem) -> _Reply:
        self._cp.ladder_index += 1
        self._reset_ladder_counters()
        if self._cp.ladder_index < len(item.ladders):
            ladder = item.ladders[self._cp.ladder_index]
            self._cp.level = ladder.starting_level
            return self._reply_at_position(
                [
                    self.phrases.acknowledgement(),
                    self.phrases.next_line(item.topic_name),
                    ladder.seed_question,
                ],
                item,
                ladder,
            )
        return self._finish_topic_reply()

    def _finish_topic_reply(self) -> _Reply:
        minutes_left = self._minutes_left()
        next_index = self._cp.item_index + 1
        try:
            self.plan = self._planner.replan(
                self.plan, item_index=next_index, minutes_left=minutes_left
            )
        except Exception as exc:  # pragma: no cover - replanning must never break the room
            log.warning(
                "engine.replan_failed",
                interview_id=str(self.plan.interview_id),
                error=type(exc).__name__,
            )
        self._cp.plan_version = self.plan.version
        self._cp.item_index = next_index
        self._cp.ladder_index = 0
        self._cp.topic_started_ms = self._now()
        self._reset_ladder_counters()
        self._adjacent_used = 0
        if next_index >= len(self.plan.active_items):
            return self._closing_reply()
        return self._new_topic_reply(first=False)

    def _new_topic_reply(self, *, first: bool) -> _Reply:
        item, ladder = self._position()
        if item is None or ladder is None:
            return self._closing_reply()
        self._cp.level = ladder.starting_level
        self._reset_ladder_counters()
        self._adjacent_used = 0
        claim = None
        quotes_resume = ladder.seed_question.lower().startswith("you mention")
        if (
            item.origin in (TopicOrigin.BOTH, TopicOrigin.RESUME)
            and ladder.context
            and not quotes_resume
        ):
            claim = _short(ladder.context, 70)
        transition = self.phrases.transition(item.topic_name, claim=claim)
        parts = (
            [transition, ladder.seed_question]
            if first
            else [self.phrases.acknowledgement(), transition, ladder.seed_question]
        )
        return self._reply_at_position(parts, item, ladder)

    def _closing_reply(self) -> _Reply:
        if self._sm.state is InterviewState.INTRO:
            self._advance(InterviewState.QUESTIONING)
        if self._sm.state is InterviewState.QUESTIONING:
            self._advance(InterviewState.CLOSING)
            self._compute_live_grades()
        return _Reply(
            scripted=[self.phrases.closing(self.candidate_first_name, self.closing_script)],
            shape=False,
        )

    def _stop_reply(self) -> _Reply:
        self._stop_requested = True
        if self._sm.state is InterviewState.INTRO:
            self._advance(InterviewState.QUESTIONING)
        if self._sm.state is InterviewState.QUESTIONING:
            self._advance(InterviewState.CLOSING)
            self._compute_live_grades()
        log.info("engine.stop_requested", interview_id=str(self.plan.interview_id))
        return _Reply(
            scripted=[self.phrases.stop_requested(self.candidate_first_name)], shape=False
        )

    async def _closing_followup(self, segment: TranscriptSegment) -> _Reply:
        text = segment.text.strip()
        request_kind = self.guard.classify_request(text)
        asks = (
            "?" in text or bool(_QUESTION_START.match(text))
        ) and self._process_questions < MAX_PROCESS_QUESTIONS
        if self._stop_requested or not asks:
            self._advance(InterviewState.ENDED)
            return _Reply(
                scripted=[self.phrases.goodbye(self.candidate_first_name)],
                should_end=True,
                shape=False,
            )
        self._process_questions += 1
        if request_kind.tier is DisclosureTier.C:
            return _Reply(
                scripted=[
                    SAFE_FALLBACK,
                    "Is there anything else about the process I can help with?",
                ],
                shape=False,
            )
        request = self._llm_request(
            purpose="closing_answer",
            instruction=render("closing_answer", question=text, closing_script=self.closing_script),
            topic="process",
            level=None,
            hint="",
        )
        return _Reply(
            request=request,
            ensure_question="Is there anything else about the process I can help with?",
        )

    # ------------------------------------------------------------------------------
    # Reply builders
    # ------------------------------------------------------------------------------
    def _reply_at_position(
        self, parts: list[str], item: PlanItem, ladder: Ladder, *, shape: bool = True
    ) -> _Reply:
        return _Reply(
            scripted=parts,
            topic_id=item.topic_id,
            ladder_id=ladder.id,
            level=self._cp.level,
            shape=shape,
        )

    def _follow_up_reply(
        self, item: PlanItem, ladder: Ladder, *, hint: LadderAction, instruction: str
    ) -> _Reply:
        subtopic = _subtopic_of(ladder)
        context_clause = (
            f"Resume context you may refer to: {_short(ladder.context, 160)}"
            if ladder.context
            else ""
        )
        prompt = render(
            "follow_up",
            topic=item.topic_name,
            subtopic_clause=f" (angle: {subtopic})" if subtopic else "",
            instruction=instruction,
            context_clause=context_clause,
        )
        request = self._llm_request(
            purpose="question",
            instruction=prompt,
            topic=item.topic_name,
            level=self._cp.level,
            hint=hint.value,
            subtopic=subtopic,
        )
        return _Reply(
            request=request,
            ensure_question=self._fallback_question(item, ladder),
            topic_id=item.topic_id,
            ladder_id=ladder.id,
            level=self._cp.level,
        )

    def _clarification_reply(
        self, kind: str, term: str | None, item: PlanItem, ladder: Ladder
    ) -> _Reply:
        if self._cp.clarifications_used >= MAX_CLARIFICATIONS_PER_QUESTION:
            self.unclear_questions.append(
                {
                    "topic_id": str(item.topic_id),
                    "ladder_id": str(ladder.id),
                    "level": self._cp.level,
                    "question": self._current_question,
                    "outcome": "not_understood_neutral",
                }
            )
            self._cp.clarifications_used = 0
            log.info(
                "engine.question_not_understood",
                interview_id=str(self.plan.interview_id),
                level=self._cp.level,
            )
            if self._cp.lateral_used < MAX_LATERAL_PROBES_PER_LEVEL:
                self._cp.lateral_used += 1
                reply = self._follow_up_reply(
                    item,
                    ladder,
                    hint=LadderAction.HOLD,
                    instruction=(
                        "The previous question was not understood after two clarifications. "
                        "Leave it and ask a different question at the same depth on this line."
                    ),
                )
                reply.scripted = [self.phrases.clarification_cap()]
                return reply
            return self._finish_ladder_reply(item)
        self._cp.clarifications_used += 1
        prompt = render(
            "clarification",
            question=self._current_question,
            kind=kind,
            term_clause=f" (term: {term})" if term else "",
        )
        request = self._llm_request(
            purpose="clarify",
            instruction=prompt,
            topic=item.topic_name,
            level=self._cp.level,
            hint="clarify",
        )
        return _Reply(
            scripted=[self.phrases.clarification(kind)],
            request=request,
            ensure_question=self._current_question,
            topic_id=item.topic_id,
            ladder_id=ladder.id,
            level=self._cp.level,
        )

    def _redirect_reply(
        self,
        segment: TranscriptSegment,
        item: PlanItem,
        ladder: Ladder,
        *,
        adjacent: bool,
        confidence: float,
    ) -> _Reply:
        flag = IntegrityFlag(
            interview_id=self.plan.interview_id,
            kind=IntegrityFlagKind.OFF_TOPIC_REDIRECT,
            start_ms=segment.start_ms,
            end_ms=segment.end_ms,
            confidence=max(0.0, min(1.0, confidence if not adjacent else confidence * 0.6)),
            details={
                "label": "adjacent" if adjacent else "off_topic",
                "topic_id": str(item.topic_id),
            },
        )
        reply = self._reply_at_position(
            [self.phrases.redirect(item.topic_name, adjacent=adjacent), self._current_question],
            item,
            ladder,
            shape=False,
        )
        reply.flags.append(flag)
        log.info("engine.redirect", interview_id=str(self.plan.interview_id), adjacent=adjacent)
        return reply

    def _redirect_or_move_on(
        self,
        segment: TranscriptSegment,
        item: PlanItem,
        ladder: Ladder,
        *,
        adjacent: bool,
        confidence: float,
    ) -> _Reply:
        """Redirect at most ``MAX_REDIRECTS_PER_LADDER`` times in a row on one line of
        questioning; after that the line is closed and the interview moves on, so a candidate
        who keeps answering something else never hears the same question repeated for the
        rest of the slot. The redirect flags stay on the record."""
        self._redirects_on_ladder += 1
        if self._redirects_on_ladder > MAX_REDIRECTS_PER_LADDER:
            log.info(
                "engine.redirect_limit",
                interview_id=str(self.plan.interview_id),
                topic=item.topic_name,
                ladder=ladder.title,
            )
            flag = IntegrityFlag(
                interview_id=self.plan.interview_id,
                kind=IntegrityFlagKind.OFF_TOPIC_REDIRECT,
                start_ms=segment.start_ms,
                end_ms=segment.end_ms,
                confidence=max(0.0, min(1.0, confidence if not adjacent else confidence * 0.6)),
                details={
                    "label": "adjacent" if adjacent else "off_topic",
                    "topic_id": str(item.topic_id),
                    "moved_on": True,
                },
            )
            reply = self._finish_ladder_reply(item)
            reply.flags.append(flag)
            return reply
        return self._redirect_reply(segment, item, ladder, adjacent=adjacent, confidence=confidence)

    def _tier_b_reply(self, reason: str, item: PlanItem, ladder: Ladder) -> _Reply | None:
        if reason == "time_left":
            minutes = max(0, round(self._minutes_left()))
            return self._reply_at_position(
                [self.phrases.time_left(minutes), self._current_question], item, ladder, shape=False
            )
        if reason == "repeat":
            return self._reply_at_position(
                [self.phrases.repeat(), self._current_question], item, ladder, shape=False
            )
        if reason == "skip":
            self.unclear_questions.append(
                {
                    "topic_id": str(item.topic_id),
                    "ladder_id": str(ladder.id),
                    "level": self._cp.level,
                    "question": self._current_question,
                    "outcome": "skipped_neutral",
                }
            )
            reply = self._finish_ladder_reply(item)
            reply.scripted = [self.phrases.skip(), *reply.scripted]
            return reply
        if reason == "topics":
            names = ", ".join(
                i.topic_name for i in self.plan.active_items[self._cp.item_index :][:4]
            )
            return self._reply_at_position(
                [f"The remaining areas we will touch on are {names}.", self._current_question],
                item,
                ladder,
                shape=False,
            )
        return None

    # ------------------------------------------------------------------------------
    # LLM requests
    # ------------------------------------------------------------------------------
    def system_prefix(self) -> str:
        """Cacheable prefix: persona, guardrails, band expectations, plan and resume summary."""
        if self._system_prefix is None:
            plan_lines = []
            for item in self.plan.active_items:
                angles = "; ".join(lad.title for lad in item.ladders) or "general"
                plan_lines.append(f"- {item.topic_name} ({item.origin.value}): {angles}")
            resume_lines = []
            for item in self.plan.active_items:
                for lad in item.ladders:
                    if lad.context:
                        resume_lines.append(f"- {item.topic_name}: {_short(lad.context, 200)}")
                        break
            self._system_prefix = render(
                "conversation_system",
                band=self.band,
                candidate_first_name=self.candidate_first_name,
                plan_summary="\n".join(plan_lines) or "- (no topics)",
                resume_summary="\n".join(resume_lines) or "- (no resume context)",
                language=self.language,
            )
        return self._system_prefix

    def _llm_request(
        self,
        *,
        purpose: str,
        instruction: str,
        topic: str,
        level: int | None,
        hint: str,
        subtopic: str | None = None,
    ) -> LLMRequest:
        messages = self._recent_messages(instruction, level=level, hint=hint)
        metadata = {
            "purpose": purpose,
            "prompt_version": PROMPT_VERSION,
            "topic": topic,
            "level": str(level) if level is not None else "",
            "hint": hint,
            "interview_id": str(self.plan.interview_id),
        }
        if subtopic:
            metadata["subtopic"] = subtopic
        return LLMRequest(
            model=self.settings.llm_conversation_model,
            system=self.system_prefix(),
            messages=messages,
            # Two short sentences plus one question; Sonnet needs headroom beyond ~200
            # tokens or the question is cut off and the templated fallback is asked instead.
            max_tokens=400,
            temperature=0.4,
            cache_system=True,
            metadata=metadata,
        )

    def _recent_messages(
        self, instruction: str, *, level: int | None, hint: str
    ) -> list[LLMMessage]:
        """Live suffix: last six turns, the ladder position and the sidecar hint."""
        messages: list[LLMMessage] = []
        for turn in self._cp.recent_turns[-RECENT_TURNS:]:
            role = "user" if turn.speaker is Speaker.CANDIDATE else "assistant"
            if messages and messages[-1].role == role:
                messages[-1] = LLMMessage(role=role, content=f"{messages[-1].content}\n{turn.text}")
            else:
                messages.append(LLMMessage(role=role, content=turn.text))
        if messages and messages[0].role == "assistant":
            messages.insert(0, LLMMessage(role="user", content="(interview in progress)"))
        position = ""
        if level is not None:
            position = (
                f"Ladder position: question {level} of 4 on this line. "
                f"Sidecar hint: {hint or 'none'}."
            )
        live = f"[Interviewer instructions]\n{instruction}\n{position}".strip()
        if messages and messages[-1].role == "user":
            messages[-1] = LLMMessage(role="user", content=f"{messages[-1].content}\n\n{live}")
        else:
            messages.append(LLMMessage(role="user", content=live))
        return messages

    # ------------------------------------------------------------------------------
    # Sidecars
    # ------------------------------------------------------------------------------
    async def _run_sidecars(
        self, segment: TranscriptSegment, item: PlanItem, ladder: Ladder
    ) -> tuple[AnswerScore | None, DriftVerdict | None, ClarificationVerdict | None]:
        question = self._current_question or ladder.seed_question
        subtopics = [lad.title for lad in item.ladders]
        coros: list[Awaitable[Any]] = [
            self.scorer.run(
                question=question,
                answer=segment.text,
                topic=item.topic_name,
                level=min(self._cp.level, 4),
                band=self.band,
            ),
            self.drift.run(
                question=question, answer=segment.text, topic=item.topic_name, subtopics=subtopics
            ),
            self.clarifier.run(question=question, answer=segment.text),
        ]
        tasks = [asyncio.ensure_future(c) for c in coros]
        done, pending = await asyncio.wait(tasks, timeout=self.sidecar_timeout_ms / 1000)
        for task in pending:
            if task is tasks[0]:
                self._keep_late_score(task, segment, item, ladder)
            else:
                task.cancel()
        if pending:
            log.warning(
                "engine.sidecar_timeout",
                interview_id=str(self.plan.interview_id),
                late=len(pending),
            )
        results: list[Any] = []
        for task in tasks:
            if task in done and not task.cancelled() and task.exception() is None:
                results.append(task.result())
            else:
                if task in done and not task.cancelled() and task.exception() is not None:
                    log.warning(
                        "engine.sidecar_failed",
                        interview_id=str(self.plan.interview_id),
                        error=type(task.exception()).__name__,
                    )
                results.append(None)
        score = results[0] if isinstance(results[0], AnswerScore) else None
        drift = results[1] if isinstance(results[1], DriftVerdict) else None
        clar = results[2] if isinstance(results[2], ClarificationVerdict) else None
        return score, drift, clar

    def _keep_late_score(
        self, task: asyncio.Task[Any], segment: TranscriptSegment, item: PlanItem, ladder: Ladder
    ) -> None:
        """A scorer that missed the budget still yields evidence.

        The conversation has moved on without it (no ladder change, see ``_unscored_streak``),
        but the evaluation is recorded when the score lands and published with the next turn,
        so the post-interview grader never sees a reached topic as unanswered."""
        interview_id = self.plan.interview_id
        level = self._cp.level

        def _done(finished: asyncio.Task[Any]) -> None:
            self._late_scores.discard(finished)
            if finished.cancelled():
                return
            if finished.exception() is not None:
                log.warning(
                    "engine.sidecar_failed",
                    interview_id=str(interview_id),
                    error=type(finished.exception()).__name__,
                    late=True,
                )
                return
            late = finished.result()
            if not isinstance(late, AnswerScore):
                return
            evaluation = TurnEvaluation(
                interview_id=interview_id,
                segment_id=segment.id,
                topic_id=item.topic_id,
                ladder_id=ladder.id,
                level=level,
                correctness=late.correctness,
                depth=late.depth,
                specificity=late.specificity,
                hedging=late.hedging,
                needs_clarification=False,
                evidence_quote=late.evidence_quote[:400],
                notes=late.notes or None,
                action=ladder_action(late.composite),
            )
            self.evaluations.append(evaluation)
            self._late_evaluations.append(evaluation)
            log.info(
                "engine.sidecar_late_score",
                interview_id=str(interview_id),
                segment_id=str(segment.id),
                topic=item.topic_name,
            )

        self._late_scores.add(task)
        task.add_done_callback(_done)

    def _take_late_evaluations(self) -> list[TurnEvaluation]:
        late, self._late_evaluations = self._late_evaluations, []
        return late

    async def _settle_late_scores(self) -> None:
        """At the end of the interview, wait a little for late scores still in flight (they
        are the last evidence the grader gets); drop what is still pending after that."""
        if not self._late_scores:
            return
        grace_s = max(self.sidecar_timeout_ms / 1000, LATE_SCORE_SETTLE_S)
        await asyncio.wait(set(self._late_scores), timeout=grace_s)
        await asyncio.sleep(0)  # let the done callbacks run
        for task in list(self._late_scores):
            task.cancel()
        self._late_scores.clear()

    # ------------------------------------------------------------------------------
    # Live grades
    # ------------------------------------------------------------------------------
    def _compute_live_grades(self) -> None:
        lines: list[LineGrade] = []
        topics: list[TopicGrade] = []
        covered = self.plan.active_items[: self._cp.item_index + 1]
        for item in covered:
            item_lines: list[LineGrade] = []
            for ladder in item.ladders:
                evs = [e for e in self.evaluations if e.ladder_id == ladder.id]
                if not evs:
                    continue
                item_lines.append(
                    grading.line_grade_from_evaluations(
                        evs,
                        interview_id=self.plan.interview_id,
                        topic_id=item.topic_id,
                        ladder_id=ladder.id,
                        ladder_title=ladder.title,
                    )
                )
            lines.extend(item_lines)
            topics.append(
                grading.topic_grade_from_lines(
                    item_lines,
                    interview_id=self.plan.interview_id,
                    topic_id=item.topic_id,
                    topic_name=item.topic_name,
                )
            )
        self.live_line_grades = lines
        self.live_topic_grades = topics

    def compute_live_grades(self) -> tuple[list[LineGrade], list[TopicGrade]]:
        self._compute_live_grades()
        return self.live_line_grades, self.live_topic_grades

    # ------------------------------------------------------------------------------
    # Position, time and small helpers
    # ------------------------------------------------------------------------------
    def _position(self) -> tuple[PlanItem | None, Ladder | None]:
        items = self.plan.active_items
        if self._cp.item_index >= len(items):
            return None, None
        item = items[self._cp.item_index]
        if not item.ladders:
            return item, None
        ladder = item.ladders[min(self._cp.ladder_index, len(item.ladders) - 1)]
        return item, ladder

    def _seed_for_position(self) -> str | None:
        _, ladder = self._position()
        return ladder.seed_question if ladder else None

    def _question_from_recent_turns(self) -> str:
        for turn in reversed(self._cp.recent_turns):
            if turn.speaker is Speaker.AGENT:
                questions = [s for s in split_sentences(turn.text) if is_question(s)]
                if questions:
                    return questions[-1]
        return ""

    def _reset_ladder_counters(self) -> None:
        self._cp.weak_count = 0
        self._cp.lateral_used = 0
        self._cp.clarifications_used = 0
        self._cp.scored_answers_on_ladder = 0
        self._cp.ladder_started_ms = self._now()
        self._holds_on_ladder = 0
        self._unscored_streak = 0
        self._redirects_on_ladder = 0

    def _advance(self, target: InterviewState) -> None:
        self._sm.advance(target)
        self._cp.state = target
        log.info("engine.state", interview_id=str(self.plan.interview_id), state=target.value)

    def _now(self) -> int:
        last_segment = self.segments[-1].end_ms if self.segments else 0
        return max(self._clock(), self._cp.elapsed_ms, last_segment)

    def _time_up(self, item: PlanItem, ladder: Ladder) -> bool:
        now = self._now()
        ladder_cap = ladder.minutes * 60_000
        topic_cap = item.minutes * 60_000
        if ladder_cap > 0 and now - self._cp.ladder_started_ms >= ladder_cap:
            log.info("engine.ladder_time_cap", interview_id=str(self.plan.interview_id))
            return True
        if topic_cap > 0 and now - self._cp.topic_started_ms >= topic_cap:
            log.info("engine.topic_time_cap", interview_id=str(self.plan.interview_id))
            return True
        return False

    def _minutes_left(self) -> float:
        started = self._questioning_started_ms if self._questioning_started_ms >= 0 else 0
        elapsed_min = max(0, self._now() - started) / 60_000
        return max(0.0, self.plan.minutes_questioning - elapsed_min)

    def _fallback_question(self, item: PlanItem, ladder: Ladder) -> str:
        sub = _subtopic_of(ladder) or item.topic_name
        level = self._cp.level
        if level <= 1:
            return f"In plain terms, what does {sub} mean in the context of {item.topic_name}?"
        if level == 2:
            return (
                f"How would you apply {sub} in a typical {item.topic_name} situation, "
                "and why that way?"
            )
        if level == 3:
            return (
                f"Where does that approach to {sub} stop working, and what are the "
                "trade-offs between the alternatives?"
            )
        return (
            f"Tell me about a time {sub} went wrong in production: what happened, "
            "and what changed afterwards?"
        )


def _subtopic_of(ladder: Ladder) -> str | None:
    if ":" in ladder.title:
        return ladder.title.split(":", 1)[1].strip() or None
    return ladder.title.strip() or None


def _short(text: str | None, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text.rstrip(".")
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:.") + "..."
